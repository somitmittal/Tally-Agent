"""
TallyPrime / Tally.ERP 9 HTTP XML Client
Communicates with Tally's local XML server (default port 9000).
"""

import html
import re
from typing import Dict, List, Optional
import defusedxml.ElementTree as ET
import requests


def sanitize_tally_xml(xml_text: str) -> str:
    """Cleans Tally XML output: escapes raw '&' and removes control characters."""
    if not xml_text:
        return ""
    # Strip ASCII control characters (keeps \t, \n, \r)
    xml_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml_text)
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
            return response.status_code == 200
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

    def fetch_master_ledgers(self) -> List[str]:
        """Queries Tally for all existing master ledger names with robust XML cleaning."""
        company_tag = (
            f"<SVCURRENTCOMPANY>{html.escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )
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

        response_xml = self.send_request(request_xml)
        clean_xml = sanitize_tally_xml(response_xml)

        try:
            root = ET.fromstring(clean_xml)
        except ET.ParseError as pe:
            raise ValueError(f"Failed to parse Tally XML response: {pe}")

        ledgers = set()
        for ledger in root.findall(".//LEDGER"):
            name = ledger.get("NAME") or ledger.findtext("NAME")
            if name:
                ledgers.add(name.strip())

        for name_node in root.findall(".//DSPACCNAME"):
            if name_node.text:
                ledgers.add(name_node.text.strip())

        return sorted(list(ledgers))

    def create_ledger(
        self, ledger_name: str, parent_group: str = "Sundry Creditors"
    ) -> Dict[str, str]:
        """Creates a ledger using clean schema defaults without F11 bill-wise conflicts."""
        company_tag = (
            f"<SVCURRENTCOMPANY>{html.escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )
        clean_name = html.escape(ledger_name)
        clean_parent = html.escape(parent_group)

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
            }

        line_errors = [e.text.strip() for e in root.findall(".//LINEERROR") if e.text]
        desc_errors = [e.text.strip() for e in root.findall(".//DESCRIPTION") if e.text]
        err_nodes = [e.text.strip() for e in root.findall(".//ERROR") if e.text]
        all_errs = line_errors + desc_errors + err_nodes
        err_msg = "; ".join(all_errs) if all_errs else "Failed to create ledger."
        return {"status": "FAILED", "message": err_msg.strip()}

    def post_voucher(
        self, voucher_data: Dict, is_optional: bool = True
    ) -> Dict[str, str]:
        optional_str = "Yes" if is_optional else "No"
        company_tag = (
            f"<SVCURRENTCOMPANY>{html.escape(self.company)}</SVCURRENTCOMPANY>"
            if self.company
            else ""
        )

        clean_vtype = html.escape(voucher_data["voucher_type"])
        clean_date = html.escape(voucher_data["date"])
        clean_party = html.escape(voucher_data["party_ledger"])
        clean_narration = html.escape(
            voucher_data.get("narration", "Imported via AI Bridge")
        )

        ledger_entries_xml = ""
        for entry in voucher_data["entries"]:
            amt = float(entry["amount"])
            is_deemed_positive = "Yes" if amt < 0 else "No"
            clean_entry_ledger = html.escape(entry["ledger"])

            # Attach On-Account bill allocation to party ledger to satisfy bill-wise tracking
            bill_alloc_xml = ""
            if clean_entry_ledger.lower().strip() == clean_party.lower().strip():
                bill_alloc_xml = f"""
                        <BILLALLOCATIONS.LIST>
                            <NAME>{clean_party}</NAME>
                            <BILLTYPE>On Account</BILLTYPE>
                            <AMOUNT>{amt:.2f}</AMOUNT>
                        </BILLALLOCATIONS.LIST>"""

            ledger_entries_xml += f"""
                    <ALLLEDGERENTRIES.LIST>
                        <LEDGERNAME>{clean_entry_ledger}</LEDGERNAME>
                        <ISDEEMEDPOSITIVE>{is_deemed_positive}</ISDEEMEDPOSITIVE>
                        <AMOUNT>{amt:.2f}</AMOUNT>{bill_alloc_xml}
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
                        <VOUCHERTYPENAME>{clean_vtype}</VOUCHERTYPENAME>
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

        if (created > 0 or altered > 0) and errors == 0:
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
                else "Tally rejected voucher (check date bounds or educational mode restriction)."
            )
            return {"status": "FAILED", "message": err_msg.strip()}
