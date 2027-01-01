"""
TallyPrime / Tally.ERP 9 HTTP XML Client
Communicates with Tally's local XML server (default port 9000).
"""

import html
import re
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as _sax_escape
import defusedxml.ElementTree as ET
import requests

from posting_checks import balanced, money, valid_date


def _xml_escape(value: Any) -> str:
    """XML 1.0-safe escaping (uses &apos; instead of HTML's &#x27; for Tally compatibility)."""
    return _sax_escape(str(value or ""), {'"': "&quot;", "'": "&apos;"})


def sanitize_tally_xml(xml_text: str) -> str:
    """Cleans Tally XML output: strips illegal XML entities/control chars and escapes raw '&'."""
    if not xml_text:
        return ""
    # Strip ASCII control characters (keeps \t, \n, \r)
    xml_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml_text)
    # Strip illegal XML 1.0 numeric character references (e.g. &#4;, &#0;)
    xml_text = re.sub(r"&#(?:0?[0-8]|1[12]|1[4-9]|2[0-9]|3[01]);", "", xml_text)
    xml_text = re.sub(r"&#x(?:0?[0-8]|0?[bBcC]|0?[eE]|1[0-9a-fA-F]);", "", xml_text)
    # Escape any '&' that isn't already part of a valid XML entity
    xml_text = re.sub(
        r"&(?!(amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", xml_text
    )
    return xml_text


class TallyClient:

    def __init__(
        self,
        host: str = "http://localhost",
        port: int = 9000,
        company: Optional[str] = None,
    ):
        self.endpoint = f"{host}:{port}"
        self.company = company

    def is_connected(self, timeout: int = 2) -> bool:
        """Quick connectivity probe to check if Tally XML server is reachable."""
        try:
            probe_xml = "<ENVELOPE><HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER><BODY><EXPORTDATA><REQUESTDESC><REPORTNAME>List of Accounts</REPORTNAME></REQUESTDESC></EXPORTDATA></BODY></ENVELOPE>"
            headers = {"Content-Type": "text/xml;charset=utf-8"}
            response = requests.post(
                self.endpoint,
                data=probe_xml.encode("utf-8"),
                headers=headers,
                timeout=timeout,
            )
            return (
                response.status_code == 200
                and any(tok in response.text for tok in ("<ENVELOPE", "<RESPONSE", "Tally"))
            )
        except Exception:
            return False

    def send_request(self, xml_payload: str, timeout: int = 300) -> str:
        headers = {"Content-Type": "text/xml;charset=utf-8"}
        try:
            response = requests.post(
                self.endpoint,
                data=xml_payload.encode("utf-8"),
                headers=headers,
                timeout=timeout,
            )
            response.raise_for_status()
            return response.text
        except requests.exceptions.ConnectionError:
            raise ConnectionError(
                f"Cannot connect to Tally at {self.endpoint}. "
                "Ensure Tally is running, company is open, and XML Server is enabled on port 9000."
            )
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Tally communication error: {str(e)}")

    def list_open_companies(self) -> List[Dict[str, str]]:
        """Returns all currently open companies in Tally with their financial year metadata."""
        tdl_request = """<ENVELOPE>
  <HEADER>
    <VERSION>1</VERSION>
    <TALLYREQUEST>Export</TALLYREQUEST>
    <TYPE>Collection</TYPE>
    <ID>CompanyColl</ID>
  </HEADER>
  <BODY>
    <DESC>
      <STATICVARIABLES>
        <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
      </STATICVARIABLES>
      <TDL>
        <TDLMESSAGE>
          <COLLECTION NAME="CompanyColl">
            <TYPE>Company</TYPE>
            <FETCH>NAME,STARTINGAT,ENDINGAT,BOOKSFROM</FETCH>
          </COLLECTION>
        </TDLMESSAGE>
      </TDL>
    </DESC>
  </BODY>
</ENVELOPE>"""
        companies: List[Dict[str, str]] = []
        seen = set()
        try:
            resp_xml = self.send_request(tdl_request)
            clean_resp = sanitize_tally_xml(resp_xml)
            root = ET.fromstring(clean_resp)
            for cmp_elem in root.findall(".//COMPANY"):
                name = (cmp_elem.get("NAME") or cmp_elem.findtext("NAME") or "").strip()
                if name and name not in seen:
                    seen.add(name)
                    books_from = cmp_elem.findtext("BOOKSFROM") or cmp_elem.findtext("STARTINGAT") or ""
                    ending_at = cmp_elem.findtext("ENDINGAT") or ""
                    year = books_from[:4] if len(books_from) >= 4 else ""
                    companies.append({
                        "name": name,
                        "books_from": books_from,
                        "ending_at": ending_at,
                        "year": year,
                    })
        except Exception:
            pass
        return companies

    def get_company_info(self) -> Dict[str, str]:
        """Queries Tally for active company name, financial year start, and books from dates."""
        companies = self.list_open_companies()
        for company in companies:
            if (not self.company and len(companies) == 1) or company["name"] == self.company:
                return company
        return {"name": "", "books_from": "", "ending_at": "", "year": ""}

    def fetch_master_ledgers(self, timeout: int = 15) -> List[str]:
        """Queries Tally for all existing master ledger names via TDL collection with fallback."""
        company_tag = (
            f"<SVCURRENTCOMPANY>{_xml_escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )
        ledgers = set()
        self.ledger_groups = {}

        # Primary approach: TDL Collection (comprehensive in TallyPrime & Tally.ERP 9)
        tdl_request = f"""<ENVELOPE>
  <HEADER>
    <VERSION>1</VERSION>
    <TALLYREQUEST>Export</TALLYREQUEST>
    <TYPE>Collection</TYPE>
    <ID>AllLedgersCollection</ID>
  </HEADER>
  <BODY>
    <DESC>
      <STATICVARIABLES>
        <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
        {company_tag}
      </STATICVARIABLES>
      <TDL>
        <TDLMESSAGE>
          <COLLECTION NAME="AllLedgersCollection">
            <TYPE>Ledger</TYPE>
            <FETCH>NAME,PARENT</FETCH>
          </COLLECTION>
        </TDLMESSAGE>
      </TDL>
    </DESC>
  </BODY>
</ENVELOPE>"""

        try:
            response_xml = self.send_request(tdl_request, timeout=timeout)
            clean_xml = sanitize_tally_xml(response_xml)
            root = ET.fromstring(clean_xml)
            for ledger in root.findall(".//LEDGER"):
                name = ledger.get("NAME") or ledger.findtext("NAME")
                if name:
                    ledgers.add(name.strip())
                    self.ledger_groups[name.strip()] = (ledger.findtext("PARENT") or "").strip()
        except Exception:
            pass

        # Fallback approach: List of Accounts report
        if not ledgers:
            request_xml = f"""<ENVELOPE>
    <HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER>
    <BODY>
        <EXPORTDATA>
            <REQUESTDESC>
                <REPORTNAME>List of Accounts</REPORTNAME>
                <STATICVARIABLES>
                    <ACCOUNTTYPE>All Ledgers</ACCOUNTTYPE>
                    {company_tag}
                </STATICVARIABLES>
            </REQUESTDESC>
        </EXPORTDATA>
    </BODY>
</ENVELOPE>"""
            try:
                response_xml = self.send_request(request_xml, timeout=timeout)
                clean_xml = sanitize_tally_xml(response_xml)
                root = ET.fromstring(clean_xml)
                for ledger in root.findall(".//LEDGER"):
                    name = ledger.get("NAME") or ledger.findtext("NAME")
                    if name:
                        ledgers.add(name.strip())
                for name_node in root.findall(".//DSPACCNAME"):
                    if name_node.text:
                        ledgers.add(name_node.text.strip())
            except Exception:
                pass

        return sorted(list(ledgers))

    def create_ledger(
        self, ledger_name: str, parent_group: str = "Sundry Creditors"
    ) -> Dict[str, str]:
        """Creates a ledger using clean schema defaults without F11 bill-wise conflicts."""
        if not str(self.company or "").strip():
            return {"status": "FAILED", "message": "Select a Tally company before writing."}
        company_tag = (
            f"<SVCURRENTCOMPANY>{_xml_escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )
        clean_name = _xml_escape(ledger_name)
        clean_parent = _xml_escape(parent_group)

        request_xml = f"""<ENVELOPE>
    <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
    <BODY>
        <IMPORTDATA>
            <REQUESTDESC>
                <REPORTNAME>All Masters</REPORTNAME>
                <STATICVARIABLES>{company_tag}</STATICVARIABLES>
            </REQUESTDESC>
            <REQUESTDATA>
                <TALLYMESSAGE xmlns:UDF="TallyUDF">
                    <LEDGER NAME="{clean_name}" ACTION="Create">
                        <NAME.LIST>
                            <NAME>{clean_name}</NAME>
                        </NAME.LIST>
                        <PARENT>{clean_parent}</PARENT>
                        <ISBILLWISEON>No</ISBILLWISEON>
                        <ISCOSTCENTRESON>No</ISCOSTCENTRESON>
                    </LEDGER>
                </TALLYMESSAGE>
            </REQUESTDATA>
        </IMPORTDATA>
    </BODY>
</ENVELOPE>"""

        try:
            resp_xml = self.send_request(request_xml)
            clean_resp = sanitize_tally_xml(resp_xml)
            root = ET.fromstring(clean_resp)
        except ConnectionError as ce:
            return {"status": "FAILED", "message": str(ce)}
        except Exception as e:
            return {"status": "FAILED", "message": f"Tally request failed: {e}"}

        created = int(root.findtext(".//CREATED", default="0") or 0)
        altered = int(root.findtext(".//ALTERED", default="0") or 0)
        combined = int(root.findtext(".//COMBINED", default="0") or 0)
        errors = int(root.findtext(".//ERRORS", default="0") or 0)

        # In Tally, ALTERED or COMBINED > 0 with ERRORS=0 means ledger already exists and is registered
        if errors == 0 and (created > 0 or altered > 0 or combined > 0):
            msg = (
                f"Ledger '{ledger_name}' created successfully."
                if created > 0
                else f"Ledger '{ledger_name}' registered (already exists in Tally)."
            )
            return {
                "status": "SUCCESS",
                "message": msg,
                "created": created > 0,
                "already_existed": created == 0,
            }

        line_errors = [e.text.strip() for e in root.findall(".//LINEERROR") if e.text]
        desc_errors = [e.text.strip() for e in root.findall(".//DESCRIPTION") if e.text]
        err_nodes = [e.text.strip() for e in root.findall(".//ERROR") if e.text]
        all_errs = line_errors + desc_errors + err_nodes
        err_msg = "; ".join(all_errs) if all_errs else "Failed to create ledger."
        return {"status": "FAILED", "message": err_msg.strip()}

    def delete_ledger(self, ledger_name: str) -> Dict[str, str]:
        """Delete a ledger via Tally import ACTION=Delete. Never raises:
        Tally refuses ledgers with transactions, and callers (push
        rollback) must report that orphan instead of crashing."""
        if not str(self.company or "").strip():
            return {"status": "FAILED", "message": "Select a Tally company before writing."}
        company_tag = (
            f"<SVCURRENTCOMPANY>{_xml_escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company else "")
        clean_name = _xml_escape(str(ledger_name or "").strip())
        if not clean_name:
            return {"status": "FAILED", "message": "Ledger name is blank."}
        request_xml = (
            "<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>"
            "<BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>All Masters</REPORTNAME>"
            f"<STATICVARIABLES>{company_tag}</STATICVARIABLES></REQUESTDESC>"
            "<REQUESTDATA><TALLYMESSAGE xmlns:UDF=\"TallyUDF\">"
            f'<LEDGER NAME="{clean_name}" ACTION="Delete">'
            f"<NAME.LIST><NAME>{clean_name}</NAME></NAME.LIST></LEDGER>"
            "</TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")
        try:
            root = ET.fromstring(sanitize_tally_xml(self.send_request(request_xml)))
        except Exception as e:
            return {"status": "FAILED",
                    "message": f"Could not delete ledger '{ledger_name}': {e}"}
        def _count(tag):
            try:
                return int(root.findtext(f".//{tag}", default="0") or 0)
            except Exception:
                return 0
        if _count("ERRORS") == 0 and _count("DELETED") > 0:
            return {"status": "SUCCESS", "message": f"Ledger '{ledger_name}' deleted."}
        errs = [e.text.strip() for e in root.findall(".//LINEERROR") if e.text]
        errs += [e.text.strip() for e in root.findall(".//DESCRIPTION") if e.text]
        return {"status": "FAILED",
                "message": "; ".join(errs) or f"Tally did not delete ledger '{ledger_name}'."}

    def post_voucher(
        self, voucher_data: Dict, is_optional: bool = True
    ) -> Dict[str, str]:
        if not valid_date(voucher_data.get("date")) or not balanced(voucher_data.get("entries")):
            return {"status": "FAILED", "message": "Invalid voucher date or unbalanced amounts."}
        if any(not str(e.get("ledger") or "").strip() for e in voucher_data["entries"]):
            return {"status": "FAILED", "message": "Missing ledger name."}
        optional_str = "Yes" if is_optional else "No"
        if not str(self.company or "").strip():
            return {"status": "FAILED", "message": "Select a Tally company before writing."}
        company_tag = (
            f"<SVCURRENTCOMPANY>{_xml_escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )

        clean_vtype = _xml_escape(voucher_data["voucher_type"])
        clean_date = _xml_escape(voucher_data["date"])
        clean_party = _xml_escape(voucher_data.get("party_ledger", ""))
        clean_narration = _xml_escape(
            voucher_data.get("narration", "Imported via AI Bridge")
        )
        clean_vnumber = _xml_escape(str(voucher_data.get("voucher_number", "")))
        clean_ref = _xml_escape(str(voucher_data.get("reference", "")))

        vnum_tag = f"\n                        <VOUCHERNUMBER>{clean_vnumber}</VOUCHERNUMBER>" if clean_vnumber else ""
        ref_tag = f"\n                        <REFERENCE>{clean_ref}</REFERENCE>" if clean_ref else ""

        # Strictly sort entries so Debits (amount < 0, ISDEEMEDPOSITIVE: Yes) ALWAYS precede Credits (amount > 0, ISDEEMEDPOSITIVE: No)
        sorted_entries = sorted(voucher_data["entries"], key=lambda e: float(e["amount"]))

        ledger_entries_xml = ""
        for entry in sorted_entries:
            amt = money(entry["amount"])
            is_deemed_positive = "Yes" if amt < 0 else "No"
            clean_entry_ledger = _xml_escape(entry["ledger"])

            # Attach On-Account bill allocation to party ledger to satisfy bill-wise tracking
            bill_alloc_xml = ""
            if clean_entry_ledger.lower().strip() == clean_party.lower().strip():
                bill_alloc_xml = f"""
                        <BILLALLOCATIONS.LIST>
                            <NAME>{clean_party}</NAME>
                            <BILLTYPE>On Account</BILLTYPE>
                            <AMOUNT>{amt:.2f}</AMOUNT>
                        </BILLALLOCATIONS.LIST>"""

            # Line-level narration ensures drilling into individual ledgers displays the exact transaction details
            ledger_entries_xml += f"""
                    <ALLLEDGERENTRIES.LIST>
                        <LEDGERNAME>{clean_entry_ledger}</LEDGERNAME>
                        <ISDEEMEDPOSITIVE>{is_deemed_positive}</ISDEEMEDPOSITIVE>
                        <AMOUNT>{amt:.2f}</AMOUNT>
                        <NARRATION>{clean_narration}</NARRATION>{bill_alloc_xml}
                    </ALLLEDGERENTRIES.LIST>"""

        voucher_xml = f"""<ENVELOPE>
    <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
    <BODY>
        <IMPORTDATA>
            <REQUESTDESC>
                <REPORTNAME>Vouchers</REPORTNAME>
                <STATICVARIABLES>{company_tag}</STATICVARIABLES>
            </REQUESTDESC>
            <REQUESTDATA>
                <TALLYMESSAGE xmlns:UDF="TallyUDF">
                    <VOUCHER VCHTYPE="{clean_vtype}" ACTION="Create" OBJVIEW="Accounting Voucher View">
                        <DATE>{clean_date}</DATE>
                        <EFFECTIVEDATE>{clean_date}</EFFECTIVEDATE>
                        <VOUCHERTYPENAME>{clean_vtype}</VOUCHERTYPENAME>{vnum_tag}{ref_tag}
                        <PARTYLEDGERNAME>{clean_party}</PARTYLEDGERNAME>
                        <PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>
                        <NARRATION>{clean_narration}</NARRATION>
                        <ISOPTIONAL>{optional_str}</ISOPTIONAL>
                        {ledger_entries_xml}
                    </VOUCHER>
                </TALLYMESSAGE>
            </REQUESTDATA>
        </IMPORTDATA>
    </BODY>
</ENVELOPE>"""

        try:
            resp_xml = self.send_request(voucher_xml)
            clean_resp = sanitize_tally_xml(resp_xml)
            root = ET.fromstring(clean_resp)
        except ConnectionError as ce:
            return {"status": "FAILED", "message": str(ce)}
        except Exception as e:
            return {"status": "FAILED", "message": f"Tally request failed: {e}"}

        created = int(root.findtext(".//CREATED", default="0") or 0)
        altered = int(root.findtext(".//ALTERED", default="0") or 0)
        errors = int(root.findtext(".//ERRORS", default="0") or 0)

        if (created == 1 and altered == 0 and errors == 0
                and not root.findall(".//LINEERROR") and not root.findall(".//ERROR")):
            return {
                "status": "SUCCESS",
                "message": "Voucher created successfully in Tally.",
            }
        else:
            line_errors = [e.text.strip() for e in root.findall(".//LINEERROR") if e.text]
            desc_errors = [e.text.strip() for e in root.findall(".//DESCRIPTION") if e.text]
            err_nodes = [e.text.strip() for e in root.findall(".//ERROR") if e.text]
            all_errs = line_errors + desc_errors + err_nodes
            err_msg = (
                "; ".join(all_errs)
                if all_errs
                else f"Tally rejected voucher (no LINEERROR returned; raw={resp_xml[:160].strip()})."
            )
            return {"status": "FAILED", "message": err_msg.strip()}

    def fetch_vouchers(self, limit: Optional[int] = 300, *, strict=False) -> List[Dict[str, Any]]:
        """
        Exports booked Day Book vouchers only. A limit of None reads the full returned period.
        Returns normalized voucher dicts; returns [] cleanly if Tally is offline or unsupported.
        """
        company_tag = (
            f"<SVCURRENTCOMPANY>{_xml_escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )
        xml_payload = f"""<ENVELOPE>
    <HEADER>
        <VERSION>1</VERSION>
        <TALLYREQUEST>Export</TALLYREQUEST>
        <TYPE>Data</TYPE>
        <ID>Day Book</ID>
    </HEADER>
    <BODY>
        <DESC>
            <STATICVARIABLES>
                <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
                {company_tag}
            </STATICVARIABLES>
        </DESC>
    </BODY>
</ENVELOPE>"""
        try:
            if not self.company:
                raise ValueError("Select a company before reading the Day Book.")
            resp = self.send_request(xml_payload, timeout=15)
            clean_resp = sanitize_tally_xml(resp)
            root = ET.fromstring(clean_resp)
            if root.find(".//LINEERROR") is not None or root.findtext(".//STATUS") == "0":
                raise ValueError("Tally could not export the Day Book.")
        except Exception:
            if strict:
                raise
            return []

        vouchers: List[Dict[str, Any]] = []
        for v_node in root.findall(".//VOUCHER"):
            if limit is not None and len(vouchers) >= limit:
                break
            if any((v_node.findtext(flag) or "").strip().lower() in ("yes", "true", "1")
                   for flag in ("ISOPTIONAL", "ISCANCELLED", "ISDELETED")):
                continue
            vtype = (v_node.findtext("VOUCHERTYPENAME") or v_node.get("VCHTYPE") or "").strip()
            vdate = (v_node.findtext("DATE") or "").strip()
            narration = (v_node.findtext("NARRATION") or "").strip()
            ref = (v_node.findtext("REFERENCE") or v_node.findtext("VOUCHERNUMBER") or "").strip()
            entries = []
            lines = v_node.findall("./ALLLEDGERENTRIES.LIST") or v_node.findall("./LEDGERENTRIES.LIST")
            for e_node in lines:
                lname = (e_node.findtext("LEDGERNAME") or "").strip()
                try:
                    amt = float(money((e_node.findtext("AMOUNT") or "").replace(",", "")))
                except ValueError:
                    if strict:
                        raise
                    continue
                if lname:
                    entries.append({"ledger": lname, "amount": amt,
                                    "parent_group": getattr(self, "ledger_groups", {}).get(lname, "")})
            if entries:
                vouchers.append({
                    "date": vdate,
                    "voucher_type": vtype or "Journal",
                    "party_ledger": (v_node.findtext("PARTYLEDGERNAME") or "").strip(),
                    "narration": narration,
                    "reference": ref,
                    "entries": entries,
                })
        return vouchers
