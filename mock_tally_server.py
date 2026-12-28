"""
Mock Tally HTTP XML Server
Simulates TallyPrime / Tally.ERP 9 XML Gateway for testing without live Tally instance.
Supports both background TCP socket listening and in-process direct mocking for CI/sandboxed environments.
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
import html
import defusedxml.ElementTree as ET
import threading
import sys
from typing import List, Set, Optional
import requests

try:
    from workspace_state import current_workspace_dir, current_workspace_id, mock_enabled, set_mock_enabled
except Exception:  # pragma: no cover
    current_workspace_dir = lambda: None
    current_workspace_id = lambda: None
    mock_enabled = lambda: False
    set_mock_enabled = lambda v: None


DEFAULT_MOCK_LEDGERS = [
    "Cash",
    "Profit & Loss A/c",
    "Purchase Account",
    "Sales Account",
    "Duties & Taxes",
    "Tata Consultancy Services",
    "HDFC Bank Current A/c",
    "State Bank of India",
    "ICICI Bank",
    "Axis Bank",
    "Kotak Mahindra Bank",
    "Punjab National Bank",
    "Bank of Baroda",
]

# Per-workspace in-memory master state: each demo visitor workspace has
# its own masters/vouchers; one visitor's reset never wipes another's.
_mock_by_ws: dict = {}
_mock_lock = threading.Lock()


def _mock_bucket():
    key = current_workspace_id() or "__default__"
    with _mock_lock:
        return _mock_by_ws.setdefault(
            key, {"masters": set(DEFAULT_MOCK_LEDGERS), "vouchers": []})


class _MastersView:
    """Live view of the bound workspace's mock masters (back-compat)."""
    def __iter__(self): return iter(_mock_bucket()["masters"])
    def __contains__(self, x): return x in _mock_bucket()["masters"]
    def __len__(self): return len(_mock_bucket()["masters"])
    def add(self, x): _mock_bucket()["masters"].add(x)
    def discard(self, x): _mock_bucket()["masters"].discard(x)


_mock_masters = _MastersView()
_orig_requests_post = requests.post
_in_process_active = False


def reset_mock_state():
    """Reset only the bound workspace's mock masters/vouchers."""
    bucket = _mock_bucket()
    bucket["masters"] = set(DEFAULT_MOCK_LEDGERS)
    bucket["vouchers"] = []


def process_mock_xml(xml_payload: str) -> str:
    """
    Processes an incoming Tally XML request and returns the standard Tally XML response.
    Handles company export, ledger collection export, ledger creation, and voucher posting.
    """
    if not xml_payload or not xml_payload.strip():
        return "<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Empty XML payload</LINEERROR></RESPONSE>"

    try:
        root = ET.fromstring(xml_payload)
    except Exception as e:
        return f"<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Invalid XML: {e}</LINEERROR></RESPONSE>"

    tally_request = root.findtext(".//TALLYREQUEST", default="").strip()
    req_type = root.findtext(".//TYPE", default="").strip()
    req_id = root.findtext(".//ID", default="").strip()
    report_name = root.findtext(".//REPORTNAME", default="").strip()

    # 1. Company Info Export (TDL Collection CompanyColl or TYPE Company)
    if req_id == "CompanyColl" or req_type == "Company" or "Company" in xml_payload and tally_request in ["Export", "Export Data"]:
        if "<TYPE>Company</TYPE>" in xml_payload or req_id == "CompanyColl":
            return (
                "<ENVELOPE>\n"
                "  <HEADER><TALLYRESULT>SUCCESS</TALLYRESULT></HEADER>\n"
                "  <BODY>\n"
                "    <EXPORTDATA>\n"
                '      <COMPANY NAME="Test">\n'
                "        <NAME>Test</NAME>\n"
                "        <BOOKSFROM>20260401</BOOKSFROM>\n"
                "        <STARTINGAT>20260401</STARTINGAT>\n"
                "        <ENDINGAT>20270331</ENDINGAT>\n"
                "      </COMPANY>\n"
                "    </EXPORTDATA>\n"
                "  </BODY>\n"
                "</ENVELOPE>"
            )

    # 2. Master Ledgers Export
    if tally_request in ["Export Data", "Export"]:
        ledger_nodes = "".join([
            f'<LEDGER NAME="{html.escape(l)}"><NAME>{html.escape(l)}</NAME></LEDGER>'
            for l in sorted(_mock_masters)
        ])
        return (
            f"<ENVELOPE>"
            f"<HEADER><TALLYRESULT>SUCCESS</TALLYRESULT></HEADER>"
            f"<BODY><EXPORTDATA>{ledger_nodes}</EXPORTDATA></BODY>"
            f"</ENVELOPE>"
        )

    # 3. Import Data (Ledger or Voucher)
    if tally_request == "Import Data":
        # Master Ledger Creation
        ledger_node = root.find(".//LEDGER")
        if ledger_node is not None:
            name = (
                ledger_node.get("NAME")
                or ledger_node.findtext(".//NAME.LIST/NAME")
                or ledger_node.findtext("NAME")
            )
            if name:
                name = name.strip()
                if (ledger_node.get("ACTION") or "").strip().lower() == "delete":
                    if name in _mock_masters:
                        _mock_masters.discard(name)
                        return "<RESPONSE><DELETED>1</DELETED><ERRORS>0</ERRORS></RESPONSE>"
                    return ("<RESPONSE><DELETED>0</DELETED><ERRORS>1</ERRORS>"
                            "<LINEERROR>Ledger does not exist!</LINEERROR></RESPONSE>")
                if name in _mock_masters:
                    return "<RESPONSE><CREATED>0</CREATED><ALTERED>1</ALTERED><ERRORS>0</ERRORS></RESPONSE>"
                _mock_masters.add(name)
                return "<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>"

        # Voucher Posting
        voucher_node = root.find(".//VOUCHER")
        if voucher_node is not None:
            entries = voucher_node.findall(".//ALLLEDGERENTRIES.LIST")
            total_amount = sum(float(e.findtext("AMOUNT", default="0.0")) for e in entries)
            if abs(total_amount) > 0.05:
                return (
                    f"<RESPONSE><CREATED>0</CREATED><ERRORS>1</ERRORS>"
                    f"<LINEERROR>Voucher totals do not match! Net sum is {total_amount:.2f}</LINEERROR></RESPONSE>"
                )

            for e in entries:
                l_name = e.findtext("LEDGERNAME", default="").strip()
                if (
                    l_name
                    and l_name not in _mock_masters
                    and l_name != "Cash"
                    and l_name != "Profit & Loss A/c"
                ):
                    return (
                        f"<RESPONSE><CREATED>0</CREATED><ERRORS>1</ERRORS>"
                        f"<LINEERROR>Ledger '{l_name}' does not exist!</LINEERROR></RESPONSE>"
                    )

            _mock_bucket()["vouchers"].append(voucher_node)
            return "<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>"

        return "<RESPONSE><CREATED>0</CREATED><ERRORS>1</ERRORS><LINEERROR>No actionable payload in request.</LINEERROR></RESPONSE>"

    return "<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Unknown request</LINEERROR></RESPONSE>"


class MockTallyHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length > 200 * 1024 * 1024:
            self.send_response(413)
            self.end_headers()
            self.wfile.write(b"<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Payload too large.</LINEERROR></RESPONSE>")
            return

        body = self.rfile.read(content_length).decode("utf-8")
        resp_xml = process_mock_xml(body)

        self.send_response(200)
        self.send_header("Content-Type", "text/xml;charset=utf-8")
        self.end_headers()
        self.wfile.write(resp_xml.encode("utf-8"))


def install_in_process_mock(target_hosts=("127.0.0.1", "localhost")):
    """
    Patches requests.post to intercept Tally XML calls in-process.
    Enables instant, 100% reliable mock testing without opening TCP sockets.
    """
    global _in_process_active
    if _in_process_active:
        return

    def intercepted_post(url, *args, **kwargs):
        # Per-workspace gate: when a workspace is bound, only the demo
        # workspace (mock enabled) is intercepted; real workspaces always
        # reach the real Tally even while a demo session is active.
        if any(h in url for h in target_hosts) and mock_enabled():
            data = kwargs.get("data", "")
            if isinstance(data, bytes):
                data = data.decode("utf-8", errors="ignore")
            resp_xml = process_mock_xml(data)

            mock_resp = requests.Response()
            mock_resp.status_code = 200
            mock_resp._content = resp_xml.encode("utf-8")
            mock_resp.encoding = "utf-8"
            mock_resp.url = url
            return mock_resp
        return _orig_requests_post(url, *args, **kwargs)

    requests.post = intercepted_post
    _in_process_active = True


def uninstall_in_process_mock():
    """Restores the original requests.post method."""
    global _in_process_active
    requests.post = _orig_requests_post
    _in_process_active = False


class MockTallyServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 9000, in_process: bool = True):
        self.host = host
        self.port = port
        self.in_process = in_process
        self.server = None
        self.thread = None

    def start(self):
        set_mock_enabled(True)
        reset_mock_state()
        if self.in_process:
            install_in_process_mock()
        try:
            self.server = HTTPServer((self.host, self.port), MockTallyHandler)
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()
        except Exception:
            # If socket binding is restricted (e.g. sandbox), in-process mock handles calls seamlessly
            pass

    def stop(self):
        if self.in_process:
            uninstall_in_process_mock()
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    server = HTTPServer(("127.0.0.1", port), MockTallyHandler)
    print(f"Mock Tally server active at http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
