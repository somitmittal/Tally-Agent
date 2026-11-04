"""
Mock Tally HTTP XML Server
Simulates TallyPrime's Port 9000 XML Gateway for testing without a live Tally instance.
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
# SECURITY FIX: Replaced xml.etree.ElementTree with defusedxml.ElementTree
import defusedxml.ElementTree as ET
import threading
import sys
from typing import List, Set


DEFAULT_MOCK_LEDGERS = [
    "Cash",
    "HDFC Bank Current A/c",
    "Purchase Account",
    "Sales Account",
    "Tata Consultancy Services"
]

class MockTallyHandler(BaseHTTPRequestHandler):
    masters: Set[str] = set(DEFAULT_MOCK_LEDGERS)
    received_vouchers: List[dict] = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        # SECURITY FIX: Limit payload size to prevent Denial of Service (DoS) attacks
        # Practical limit: 200 MB to comfortably handle massive year-end XML syncs
        if content_length > 200 * 1024 * 1024:
            self.send_response(413)
            self.end_headers()
            self.wfile.write(b"<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Payload too large.</LINEERROR></RESPONSE>")
            return

        body = self.rfile.read(content_length).decode("utf-8")

        try:
            root = ET.fromstring(body)
        except Exception as e:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(f"<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Invalid XML: {e}</LINEERROR></RESPONSE>".encode("utf-8"))
            return

        tally_request = root.findtext(".//TALLYREQUEST", default="")

        if tally_request == "Export Data":
            self.handle_export(root)
        elif tally_request == "Import Data":
            self.handle_import(root)
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Unknown request</LINEERROR></RESPONSE>")

    def handle_export(self, root):
        ledger_nodes = "".join([f'<LEDGER NAME="{l}"><NAME>{l}</NAME></LEDGER>' for l in sorted(self.masters)])
        resp = f"<ENVELOPE><HEADER><TALLYRESULT>SUCCESS</TALLYRESULT></HEADER><BODY><EXPORTDATA>{ledger_nodes}</EXPORTDATA></BODY></ENVELOPE>"
        self.send_response(200)
        self.send_header("Content-Type", "text/xml;charset=utf-8")
        self.end_headers()
        self.wfile.write(resp.encode("utf-8"))

    def handle_import(self, root):
        voucher_node = root.find(".//VOUCHER")
        if voucher_node is not None:
            entries = voucher_node.findall(".//ALLLEDGERENTRIES.LIST")
            total_amount = sum(float(e.findtext("AMOUNT", default="0.0")) for e in entries)
            if abs(total_amount) > 0.05:
                self._send_error(f"Voucher totals do not match! Net sum is {total_amount:.2f}")
                return
            resp = "<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>"
            self.send_response(200)
            self.send_header("Content-Type", "text/xml;charset=utf-8")
            self.end_headers()
            self.wfile.write(resp.encode("utf-8"))
            return
        self._send_error("No actionable payload in request.")

    def _send_error(self, message: str):
        self.send_response(200)
        self.send_header("Content-Type", "text/xml;charset=utf-8")
        self.end_headers()
        resp = f"<RESPONSE><CREATED>0</CREATED><ERRORS>1</ERRORS><LINEERROR>{message}</LINEERROR></RESPONSE>"
        self.wfile.write(resp.encode("utf-8"))

class MockTallyServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 9000):
        self.server = HTTPServer((host, port), MockTallyHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    server = HTTPServer(("127.0.0.1", port), MockTallyHandler)
    print(f"Mock Tally server active at http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
