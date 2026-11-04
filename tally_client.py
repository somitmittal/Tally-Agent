"""
TallyPrime / Tally.ERP 9 HTTP XML Client
Communicates with Tally's local server (default port 9000).
"""

# SECURITY FIX: Replaced xml.etree.ElementTree with defusedxml to prevent XML External Entity (XXE) Injection.
import defusedxml.ElementTree as ET
from typing import Dict, List, Optional
import requests


class TallyClient:
    def __init__(self, host: str = "http://localhost", port: int = 9000, company: Optional[str] = None):
        self.endpoint = f"{host}:{port}"
        self.company = company

    def send_request(self, xml_payload: str, timeout: int = 300) -> str:
        """Sends an XML request to Tally via HTTP POST with a 5-minute timeout window."""
        headers = {"Content-Type": "text/xml;charset=utf-8"}
        try:
            response = requests.post(
                self.endpoint,
                data=xml_payload.encode("utf-8"),
                headers=headers,
                timeout=timeout
            )
            response.raise_for_status()
            return response.text
        except requests.exceptions.ConnectionError:
            raise ConnectionError(
                f"Cannot connect to Tally at {self.endpoint}. "
                "Ensure Tally is running, company is opened, and XML/ODBC Server is enabled on port 9000."
            )
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Tally communication error: {str(e)}")

    def fetch_master_ledgers(self) -> List[str]:
        """Queries Tally for all existing master ledger names."""
        company_tag = f"<SVCURRENTCOMPANY>{self.company}</SVCURRENTCOMPANY>" if self.company else ""
        request_xml = f"""<ENVELOPE>
    <HEADER>
        <TALLYREQUEST>Export Data</TALLYREQUEST>
    </HEADER>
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
        try:
            root = ET.fromstring(response_xml)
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

    def create_ledger(self, ledger_name: str, parent_group: str = "Sundry Creditors") -> Dict[str, str]:
        """Creates a new ledger master in Tally if missing."""
        company_tag = f"<SVCURRENTCOMPANY>{self.company}</SVCURRENTCOMPANY>" if self.company else ""
        request_xml = f"""<ENVELOPE>
    <HEADER>
        <TALLYREQUEST>Import Data</TALLYREQUEST>
    </HEADER>
    <BODY>
        <IMPORTDATA>
            <REQUESTDESC>
                <REPORTNAME>All Masters</REPORTNAME>
                <STATICVARIABLES>
                    {company_tag}
                </STATICVARIABLES>
            </REQUESTDESC>
            <REQUESTDATA>
                <TALLYMESSAGE xmlns:UDF="TallyUDF">
                    <LEDGER NAME="{ledger_name}" ACTION="Create">
                        <NAME>{ledger_name}</NAME>
                        <PARENT>{parent_group}</PARENT>
                        <ISBILLWISEON>Yes</ISBILLWISEON>
                    </LEDGER>
                </TALLYMESSAGE>
            </REQUESTDATA>
        </IMPORTDATA>
    </BODY>
</ENVELOPE>"""
        resp_xml = self.send_request(request_xml)
        root = ET.fromstring(resp_xml)
        created = root.findtext(".//CREATED", default="0")
        errors = root.findtext(".//ERRORS", default="0")

        if int(created) > 0 and int(errors) == 0:
            return {"status": "SUCCESS", "message": f"Ledger '{ledger_name}' created."}
        err_msg = root.findtext(".//LINEERROR", default="Failed to create ledger.")
        return {"status": "FAILED", "message": err_msg}

    def post_voucher(self, voucher_data: Dict, is_optional: bool = True) -> Dict[str, str]:
        optional_str = "Yes" if is_optional else "No"
        company_tag = f"<SVCURRENTCOMPANY>{self.company}</SVCURRENTCOMPANY>" if self.company else ""

        ledger_entries_xml = ""
        for entry in voucher_data["entries"]:
            amt = float(entry["amount"])
            is_deemed_positive = "Yes" if amt < 0 else "No"
            ledger_entries_xml += f"""
                    <ALLLEDGERENTRIES.LIST>
                        <LEDGERNAME>{entry['ledger']}</LEDGERNAME>
                        <ISDEEMEDPOSITIVE>{is_deemed_positive}</ISDEEMEDPOSITIVE>
                        <AMOUNT>{amt:.2f}</AMOUNT>
                    </ALLLEDGERENTRIES.LIST>"""

        voucher_xml = f"""<ENVELOPE>
    <HEADER>
        <TALLYREQUEST>Import Data</TALLYREQUEST>
    </HEADER>
    <BODY>
        <IMPORTDATA>
            <REQUESTDESC>
                <REPORTNAME>Vouchers</REPORTNAME>
                <STATICVARIABLES>
                    {company_tag}
                </STATICVARIABLES>
            </REQUESTDESC>
            <REQUESTDATA>
                <TALLYMESSAGE xmlns:UDF="TallyUDF">
                    <VOUCHER VCHTYPE="{voucher_data['voucher_type']}" ACTION="Create">
                        <DATE>{voucher_data['date']}</DATE>
                        <VOUCHERTYPENAME>{voucher_data['voucher_type']}</VOUCHERTYPENAME>
                        <PARTYLEDGERNAME>{voucher_data['party_ledger']}</PARTYLEDGERNAME>
                        <NARRATION>{voucher_data.get('narration', 'Imported via AI Bridge')}</NARRATION>
                        <ISOPTIONAL>{optional_str}</ISOPTIONAL>
                        {ledger_entries_xml}
                    </VOUCHER>
                </TALLYMESSAGE>
            </REQUESTDATA>
        </IMPORTDATA>
    </BODY>
</ENVELOPE>"""

        response_xml = self.send_request(voucher_xml)
        root = ET.fromstring(response_xml)

        created_str = root.findtext(".//CREATED", default="0")
        errors_str = root.findtext(".//ERRORS", default="0")

        created = int(created_str) if created_str.isdigit() else 0
        errors = int(errors_str) if errors_str.isdigit() else 0

        if created > 0 and errors == 0:
            return {"status": "SUCCESS", "message": "Voucher created successfully in Tally."}
        else:
            err_msg = root.findtext(".//LINEERROR") or root.findtext(".//ERROR") or "Tally rejected voucher."
            return {"status": "FAILED", "message": err_msg.strip()}
