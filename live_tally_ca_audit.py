#!/usr/bin/env python3
"""
Senior CA / QA Automation End-to-End Live TallyPrime Audit Suite.

Runs production regular-voucher tests against a dedicated TEST company
(NEVER a production company). Does NOT modify production code.

Usage:
    ./venv/bin/python live_tally_ca_audit.py "Test"

Outputs:
    live_tally_report.json
"""

from __future__ import annotations

import html
import json
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

from pipeline import infer_parent_group, normalize_date, resolve_ledger_name, validate_voucher_balance
from tally_client import TallyClient, sanitize_tally_xml
import voucher_selection as vs
from web.server import TallyApiHandler

RUN_ID = time.strftime("%Y%m%d%H%M%S")
REPORT_PATH = Path(__file__).parent / "live_tally_report.json"


def d2(val: Any) -> Decimal:
    return Decimal(str(val or "0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def parse_tally_amount(raw: str) -> Decimal:
    if not raw or not raw.strip():
        return Decimal("0.00")
    s = raw.strip().replace(",", "")
    try:
        return Decimal(s).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal("0.00")


def query_ledger_details(client: TallyClient) -> Dict[str, Dict[str, Any]]:
    """Fetch {ledger_name: {parent, closing_balance}} directly from Tally XML."""
    company_tag = f"<SVCURRENTCOMPANY>{html.escape(client.company)}</SVCURRENTCOMPANY>" if client.company else ""
    xml = f"""<ENVELOPE>
  <HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE><ID>AuditLedgers</ID></HEADER>
  <BODY><DESC>
    <STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{company_tag}</STATICVARIABLES>
    <TDL><TDLMESSAGE><COLLECTION NAME="AuditLedgers">
      <TYPE>Ledger</TYPE>
      <FETCH>NAME,PARENT,CLOSINGBALANCE</FETCH>
    </COLLECTION></TDLMESSAGE></TDL>
  </DESC></BODY>
</ENVELOPE>"""
    resp = client.send_request(xml, timeout=30)
    root = ET.fromstring(sanitize_tally_xml(resp))
    out: Dict[str, Dict[str, Any]] = {}
    for led in root.findall(".//LEDGER"):
        name = (led.get("NAME") or led.findtext("NAME") or "").strip()
        if not name:
            continue
        parent = (led.findtext("PARENT") or "").strip()
        bal = parse_tally_amount(led.findtext("CLOSINGBALANCE") or "0")
        out[name] = {"parent": parent, "closing_balance": bal}
    return out


def query_vouchers(client: TallyClient, from_date: str = "20260401", to_date: str = "20270331") -> List[Dict[str, Any]]:
    """Fetch ALL vouchers in period directly from Tally XML Collection (includes Regular + Optional)."""
    company_tag = f"<SVCURRENTCOMPANY>{html.escape(client.company)}</SVCURRENTCOMPANY>" if client.company else ""
    xml = f"""<ENVELOPE>
  <HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE><ID>AuditVouchers</ID></HEADER>
  <BODY><DESC>
    <STATICVARIABLES>
      <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
      <SVFROMDATE>{from_date}</SVFROMDATE>
      <SVTODATE>{to_date}</SVTODATE>
      {company_tag}
    </STATICVARIABLES>
    <TDL><TDLMESSAGE><COLLECTION NAME="AuditVouchers">
      <TYPE>Voucher</TYPE>
      <FETCH>DATE,VOUCHERTYPENAME,VOUCHERNUMBER,REFERENCE,PARTYLEDGERNAME,NARRATION,ISOPTIONAL,ALLLEDGERENTRIES.LIST</FETCH>
    </COLLECTION></TDLMESSAGE></TDL>
  </DESC></BODY>
</ENVELOPE>"""
    resp = client.send_request(xml, timeout=60)
    root = ET.fromstring(sanitize_tally_xml(resp))
    vouchers: List[Dict[str, Any]] = []
    for vn in root.findall(".//VOUCHER"):
        vtype = (vn.findtext("VOUCHERTYPENAME") or vn.get("VCHTYPE") or "").strip()
        vdate = (vn.findtext("DATE") or "").strip()
        if not vtype and not vdate:
            continue
        entries = []
        for en in vn.findall(".//ALLLEDGERENTRIES.LIST"):
            lname = (en.findtext("LEDGERNAME") or "").strip()
            amt = parse_tally_amount(en.findtext("AMOUNT") or "0")
            is_pos = (en.findtext("ISDEEMEDPOSITIVE") or "").strip()
            entries.append({"ledger": lname, "amount": amt, "is_deemed_positive": is_pos})
        vouchers.append({
            "date": vdate,
            "voucher_type": vtype,
            "reference": (vn.findtext("REFERENCE") or "").strip(),
            "party_ledger": (vn.findtext("PARTYLEDGERNAME") or "").strip(),
            "narration": (vn.findtext("NARRATION") or "").strip(),
            "is_optional": (vn.findtext("ISOPTIONAL") or "").strip(),
            "entries": entries,
        })
    return vouchers


def call_push_handler(company: str, vouchers: List[Dict[str, Any]], auto_create: bool = True,
                      is_optional: bool = False, registry_path: Optional[Path] = None) -> Dict[str, Any]:
    handler = object.__new__(TallyApiHandler)
    handler.headers = {}
    captured: Dict[str, Any] = {}
    handler._send_json = lambda data, status=200, extra_headers=None: captured.update({"_http_status": status, **data})
    handler._send_error = lambda msg, status=400: captured.update({"_http_status": status, "success": False, "error": msg})
    body = {
        "vouchers": vouchers,
        "company_name": company,
        "auto_create_masters": auto_create,
        "is_optional": is_optional,
        "edu_mode": False,
    }
    from web import server as _srv
    prev_local = getattr(_srv._REQ, "local_mode", False)
    _srv._REQ.local_mode = True
    try:
        if registry_path is not None:
            with patch.object(vs, "REGISTRY_PATH", registry_path), \
                 patch("web.server.load_completed_registry", lambda path=None: vs.load_completed_registry(registry_path)), \
                 patch("web.server.record_completed", lambda fps, path=None: vs.record_completed(fps, registry_path)):
                handler._handle_push_to_tally(body)
        else:
            handler._handle_push_to_tally(body)
    finally:
        _srv._REQ.local_mode = prev_local
    return captured


def main():
    company = sys.argv[1] if len(sys.argv) > 1 else None
    if not company:
        print("ABORT: Explicit test company name required. Usage: python live_tally_ca_audit.py \"Test\"")
        sys.exit(2)

    client = TallyClient(company=company)
    open_cos = client.list_open_companies()
    open_names = [c["name"] for c in open_cos]
    if company not in open_names:
        print(f"ABORT: Company {company!r} is NOT open in Tally. Open companies: {open_names}")
        sys.exit(2)

    co_info = next(c for c in open_cos if c["name"] == company)
    books_from = co_info.get("books_from") or "20260401"
    other_companies = [n for n in open_names if n != company]

    report: Dict[str, Any] = {
        "run_id": RUN_ID,
        "company": company,
        "books_from": books_from,
        "other_open_companies": other_companies,
        "cases": [],
        "findings": [],
        "reconciliation": {},
    }

    def record(section: str, name: str, status: str, detail: str, **extra):
        entry = {"section": section, "case": name, "status": status, "detail": detail, **extra}
        report["cases"].append(entry)
        print(f"[{status:4s}] [{section}] {name}: {detail[:180]}")

    def finding(severity: str, title: str, file_ref: str, detail: str):
        report["findings"].append({"severity": severity, "title": title, "file_ref": file_ref, "detail": detail})

    # Snapshot other open companies BEFORE run (isolation check)
    other_before = {co: len(query_vouchers(TallyClient(company=co))) for co in other_companies}
    vouchers_before = query_vouchers(client)
    ledgers_before = query_ledger_details(client)
    base_vcount = len(vouchers_before)

    print(f"=== TallyBridge AI Live CA Audit | Run TBTEST-{RUN_ID} | Company: {company} ===")
    print(f"Initial Day Book count: {base_vcount} | Ledgers: {len(ledgers_before)} | Other open companies: {other_companies}")

    # =========================================================================
    # SECTION 1: Connectivity, Company Isolation & Existing Masters
    # =========================================================================
    record("1", "Tally reachable on :9000", "PASS" if client.is_connected() else "FAIL", client.endpoint)
    live_masters = client.fetch_master_ledgers()
    record("1", "fetch_master_ledgers non-empty", "PASS" if len(live_masters) > 0 else "FAIL",
           f"{len(live_masters)} ledgers fetched")

    # Case/whitespace normalization check
    existing_sample = next((m for m in live_masters if m.lower() == "cash"), live_masters[0])
    resolved = resolve_ledger_name(f"  {existing_sample.upper()}  ", live_masters)
    record("1", "Case/whitespace ledger normalization",
           "PASS" if resolved == existing_sample else "FAIL",
           f"'  {existing_sample.upper()}  ' -> '{resolved}'")

    # =========================================================================
    # SECTION 2: Ledger Auto-Creation & Parent Group Integrity
    # =========================================================================
    pfx = f"TBA{RUN_ID[-6:]}"
    group_specs = [
        (f"{pfx} Customer", "Sales", True, "Sundry Debtors"),
        (f"{pfx} Vendor", "Purchase", True, "Sundry Creditors"),
        (f"{pfx} Sales", "Sales", False, "Sales Accounts"),
        (f"{pfx} Purchase", "Purchase", False, "Purchase Accounts"),
        (f"{pfx} Freight", "Payment", False, "Direct Expenses"),
        (f"{pfx} Rent", "Payment", False, "Indirect Expenses"),
        (f"{pfx} Software", "Payment", False, "Indirect Expenses"),
        (f"{pfx} Bank Charges", "Payment", False, "Indirect Expenses"),
        (f"{pfx} HDFC Bank", "Contra", False, "Bank Accounts"),
        (f"{pfx} ICICI Bank", "Contra", False, "Bank Accounts"),
        (f"{pfx} CGST", "Sales", False, "Duties & Taxes"),
        (f"{pfx} SGST", "Sales", False, "Duties & Taxes"),
        (f"{pfx} IGST", "Sales", False, "Duties & Taxes"),
        (f"{pfx} TDS Payable", "Journal", False, "Duties & Taxes"),
        (f"{pfx} TDS Receivable", "Receipt", False, "Current Assets"),
        (f"{pfx} Laptop", "Journal", False, "Fixed Assets"),
        (f"{pfx} Loan", "Receipt", False, "Loans (Liability)"),
        (f"{pfx} Capital", "Receipt", False, "Capital Account"),
        (f"{pfx} Round Off", "Sales", False, "Indirect Expenses"),
    ]

    # Check infer_parent_group() accuracy vs expected accounting group
    for lname, vtype, is_party, expected_grp in group_specs:
        inferred = infer_parent_group(lname, vtype, is_party=is_party)
        ok = inferred.lower() == expected_grp.lower()
        status = "PASS" if ok else "FAIL"
        record("2-infer", f"infer_parent_group({lname})", status,
               f"inferred='{inferred}' expected='{expected_grp}'",
               inferred=inferred, expected=expected_grp)
        if not ok:
            finding("Major", f"infer_parent_group misclassifies '{lname}'",
                    "pipeline.py:147",
                    f"Returned '{inferred}' instead of '{expected_grp}' for vtype='{vtype}', is_party={is_party}.")

    # Create test ledgers under expected accounting groups & verify actual <PARENT> in Tally
    for lname, _, _, expected_grp in group_specs:
        res = client.create_ledger(lname, parent_group=expected_grp)
        if res.get("status") != "SUCCESS":
            record("2-create", f"create_ledger({lname})", "FAIL", str(res))

    ledgers_after_create = query_ledger_details(client)
    for lname, _, _, expected_grp in group_specs:
        actual = ledgers_after_create.get(lname, {}).get("parent", "<MISSING>")
        ok = actual.lower() == expected_grp.lower()
        record("2-verify", f"Tally parent group: {lname}", "PASS" if ok else "FAIL",
               f"actual='{actual}' expected='{expected_grp}'")

    # Negative case: invalid parent group
    bad_led = f"{pfx} BadGroup"
    bad_res = client.create_ledger(bad_led, parent_group="TB_INVALID_GROUP_XYZ")
    ledgers_after_bad = query_ledger_details(client)
    bad_ok = bad_res.get("status") != "SUCCESS" and bad_led not in ledgers_after_bad
    record("2-neg", "Invalid parent group rejected cleanly", "PASS" if bad_ok else "FAIL",
           f"resp={bad_res} exists_in_tally={bad_led in ledgers_after_bad}")

    # =========================================================================
    # SECTION 3: All Voucher Types & Double-Entry Correctness (REGULAR POST)
    # =========================================================================
    # Expected ledger deltas (Tally sign convention: Dr < 0, Cr > 0)
    expected_deltas: Dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    L_CUST = f"{pfx} Customer"
    L_VEND = f"{pfx} Vendor"
    L_SALES = f"{pfx} Sales"
    L_PUR = f"{pfx} Purchase"
    L_FREIGHT = f"{pfx} Freight"
    L_RENT = f"{pfx} Rent"
    L_SW = f"{pfx} Software"
    L_BCHG = f"{pfx} Bank Charges"
    L_HDFC = f"{pfx} HDFC Bank"
    L_ICICI = f"{pfx} ICICI Bank"
    L_CASH = "Cash"
    L_CGST = f"{pfx} CGST"
    L_SGST = f"{pfx} SGST"
    L_IGST = f"{pfx} IGST"
    L_TDSP = f"{pfx} TDS Payable"
    L_TDSR = f"{pfx} TDS Receivable"
    L_LAP = f"{pfx} Laptop"
    L_LOAN = f"{pfx} Loan"
    L_CAP = f"{pfx} Capital"
    L_RO = f"{pfx} Round Off"

    regular_batch = [
        # 1. Payment: Dr Vendor + Bank Charges, Cr HDFC Bank
        {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-PAY-1",
         "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} Payment vendor + bank charges",
         "entries": [
             {"ledger": L_VEND, "amount": -1000.00, "parent_group": "Sundry Creditors"},
             {"ledger": L_BCHG, "amount": -17.70, "parent_group": "Indirect Expenses"},
             {"ledger": L_HDFC, "amount": 1017.70, "parent_group": "Bank Accounts"},
         ]},
        # 2. Receipt: Dr HDFC Bank + TDS Receivable, Cr Customer
        {"voucher_type": "Receipt", "date": "20260401", "reference": f"{pfx}-RCP-1",
         "party_ledger": L_CUST, "narration": f"TBTEST-{RUN_ID} Receipt with TDS split",
         "entries": [
             {"ledger": L_HDFC, "amount": -9500.00, "parent_group": "Bank Accounts"},
             {"ledger": L_TDSR, "amount": -500.00, "parent_group": "Current Assets"},
             {"ledger": L_CUST, "amount": 10000.00, "parent_group": "Sundry Debtors"},
         ]},
        # 3. Contra: Cash deposit (Dr Bank, Cr Cash)
        {"voucher_type": "Contra", "date": "20260401", "reference": f"{pfx}-CNT-1",
         "party_ledger": L_HDFC, "narration": f"TBTEST-{RUN_ID} Contra cash deposit",
         "entries": [
             {"ledger": L_HDFC, "amount": -5000.00, "parent_group": "Bank Accounts"},
             {"ledger": L_CASH, "amount": 5000.00, "parent_group": "Cash-in-Hand"},
         ]},
        # 4. Contra: Cash withdrawal (Dr Cash, Cr Bank)
        {"voucher_type": "Contra", "date": "20260401", "reference": f"{pfx}-CNT-2",
         "party_ledger": L_CASH, "narration": f"TBTEST-{RUN_ID} Contra cash withdrawal",
         "entries": [
             {"ledger": L_CASH, "amount": -2000.00, "parent_group": "Cash-in-Hand"},
             {"ledger": L_HDFC, "amount": 2000.00, "parent_group": "Bank Accounts"},
         ]},
        # 5. Contra: Bank A -> Bank B transfer
        {"voucher_type": "Contra", "date": "20260402", "reference": f"{pfx}-CNT-3",
         "party_ledger": L_ICICI, "narration": f"TBTEST-{RUN_ID} Contra bank transfer",
         "entries": [
             {"ledger": L_ICICI, "amount": -3000.00, "parent_group": "Bank Accounts"},
             {"ledger": L_HDFC, "amount": 3000.00, "parent_group": "Bank Accounts"},
         ]},
        # 6. Sales: Intra-state GST + Round Off (0.49)
        {"voucher_type": "Sales", "date": "20260401", "reference": f"{pfx}-SLS-1",
         "party_ledger": L_CUST, "narration": f"TBTEST-{RUN_ID} Sales intra-state GST + roundoff",
         "entries": [
             {"ledger": L_CUST, "amount": -11800.00, "parent_group": "Sundry Debtors"},
             {"ledger": L_SALES, "amount": 9999.51, "parent_group": "Sales Accounts"},
             {"ledger": L_CGST, "amount": 900.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_SGST, "amount": 900.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_RO, "amount": 0.49, "parent_group": "Indirect Expenses"},
         ]},
        # 7. Sales: Inter-state IGST + paise precision (1234.56 + 111.11 + 111.11 = 1456.78)
        {"voucher_type": "Sales", "date": "20260402", "reference": f"{pfx}-SLS-2",
         "party_ledger": L_CUST, "narration": f"TBTEST-{RUN_ID} Sales IGST paise precision",
         "entries": [
             {"ledger": L_CUST, "amount": -1456.78, "parent_group": "Sundry Debtors"},
             {"ledger": L_SALES, "amount": 1234.56, "parent_group": "Sales Accounts"},
             {"ledger": L_IGST, "amount": 222.22, "parent_group": "Duties & Taxes"},
         ]},
        # 8. Purchase: Intra-state GST
        {"voucher_type": "Purchase", "date": "20260401", "reference": f"{pfx}-PUR-1",
         "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} Purchase intra-state GST",
         "entries": [
             {"ledger": L_PUR, "amount": -2000.00, "parent_group": "Purchase Accounts"},
             {"ledger": L_CGST, "amount": -180.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_SGST, "amount": -180.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_VEND, "amount": 2360.00, "parent_group": "Sundry Creditors"},
         ]},
        # 9. Purchase: Inter-state IGST
        {"voucher_type": "Purchase", "date": "20260402", "reference": f"{pfx}-PUR-2",
         "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} Purchase inter-state IGST",
         "entries": [
             {"ledger": L_PUR, "amount": -1500.00, "parent_group": "Purchase Accounts"},
             {"ledger": L_IGST, "amount": -270.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_VEND, "amount": 1770.00, "parent_group": "Sundry Creditors"},
         ]},
        # 10. Journal: Multi-leg accrual (3 Dr, 2 Cr) + TDS Payable
        {"voucher_type": "Journal", "date": "20260402", "reference": f"{pfx}-JRN-1",
         "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} Journal multi-leg accrual + TDS",
         "entries": [
             {"ledger": L_RENT, "amount": -1000.00, "parent_group": "Indirect Expenses"},
             {"ledger": L_SW, "amount": -500.00, "parent_group": "Indirect Expenses"},
             {"ledger": L_FREIGHT, "amount": -250.00, "parent_group": "Direct Expenses"},
             {"ledger": L_VEND, "amount": 1575.00, "parent_group": "Sundry Creditors"},
             {"ledger": L_TDSP, "amount": 175.00, "parent_group": "Duties & Taxes"},
         ]},
        # 11. Journal: Fixed Asset purchase on credit
        {"voucher_type": "Journal", "date": "20260402", "reference": f"{pfx}-JRN-2",
         "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} Journal laptop fixed asset",
         "entries": [
             {"ledger": L_LAP, "amount": -50000.00, "parent_group": "Fixed Assets"},
             {"ledger": L_VEND, "amount": 50000.00, "parent_group": "Sundry Creditors"},
         ]},
        # 12. Credit Note: Sales return (reverses Sales + GST)
        {"voucher_type": "Credit Note", "date": "20260402", "reference": f"{pfx}-CN-1",
         "party_ledger": L_CUST, "narration": f"TBTEST-{RUN_ID} Credit Note sales return",
         "entries": [
             {"ledger": L_SALES, "amount": -500.00, "parent_group": "Sales Accounts"},
             {"ledger": L_CGST, "amount": -45.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_SGST, "amount": -45.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_CUST, "amount": 590.00, "parent_group": "Sundry Debtors"},
         ]},
        # 13. Debit Note: Purchase return (reverses Purchase + GST)
        {"voucher_type": "Debit Note", "date": "20260402", "reference": f"{pfx}-DN-1",
         "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} Debit Note purchase return",
         "entries": [
             {"ledger": L_VEND, "amount": -236.00, "parent_group": "Sundry Creditors"},
             {"ledger": L_PUR, "amount": 200.00, "parent_group": "Purchase Accounts"},
             {"ledger": L_CGST, "amount": 18.00, "parent_group": "Duties & Taxes"},
             {"ledger": L_SGST, "amount": 18.00, "parent_group": "Duties & Taxes"},
         ]},
        # 14. Receipt: Capital & Loan inflow
        {"voucher_type": "Receipt", "date": "20260401", "reference": f"{pfx}-RCP-2",
         "party_ledger": L_CAP, "narration": f"TBTEST-{RUN_ID} Capital & Loan inflow",
         "entries": [
             {"ledger": L_HDFC, "amount": -100000.00, "parent_group": "Bank Accounts"},
             {"ledger": L_CAP, "amount": 60000.00, "parent_group": "Capital Account"},
             {"ledger": L_LOAN, "amount": 40000.00, "parent_group": "Loans (Liability)"},
         ]},
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_reg = Path(tmpdir) / ".completed_vouchers.json"
        push_res = call_push_handler(company, regular_batch, auto_create=True, is_optional=False, registry_path=tmp_reg)
        record("3", "Post 14 regular vouchers batch",
               "PASS" if push_res.get("success_count") == 14 and push_res.get("failure_count") == 0 else "FAIL",
               f"success={push_res.get('success_count')} fail={push_res.get('failure_count')}",
               failures=[r for r in push_res.get("results", []) if r.get("status") != "SUCCESS"])

        # Add expected deltas ONLY for succeeded vouchers
        for i, r in enumerate(push_res.get("results", [])):
            if r.get("status") == "SUCCESS":
                for e in regular_batch[i]["entries"]:
                    expected_deltas[e["ledger"]] += d2(e["amount"])

        # Read back every posted voucher from Tally and verify fields + Dr==Cr
        vouchers_after_s3 = query_vouchers(client)
        tb_hits = [v for v in vouchers_after_s3 if f"TBTEST-{RUN_ID}" in v["narration"]]
        all_bal_ok = all(sum(e["amount"] for e in v["entries"]) == Decimal("0.00") for v in tb_hits)
        all_reg_ok = all(v["is_optional"].lower() != "yes" for v in tb_hits)
        record("3", "Read-back verification (count, regular, Dr==Cr)",
               "PASS" if len(tb_hits) == 14 and all_bal_ok and all_reg_ok else "FAIL",
               f"found={len(tb_hits)}/14 all_balanced={all_bal_ok} all_regular={all_reg_ok}")

        # Paise precision check on SLS-2
        sls2 = next((v for v in tb_hits if f"{pfx}-SLS-2" in v["reference"] or "paise precision" in v["narration"]), None)
        sls2_ok = False
        if sls2:
            amts = sorted(str(e["amount"]) for e in sls2["entries"])
            sls2_ok = amts == ["-1456.78", "1234.56", "222.22"]
        record("3-prec", "Paise precision round-trip (1234.56+222.22=1456.78)",
               "PASS" if sls2_ok else "FAIL",
               str(sls2["entries"] if sls2 else "NOT FOUND"))

        # =====================================================================
        # SECTION 4: Debit/Credit Mismatches, Precision & Posting Gates
        # =====================================================================
        before_s4 = len(query_vouchers(client))
        gate_cases = [
            ("Unbalanced (diff 10.00)", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-1",
             "narration": f"TBTEST-{RUN_ID} bad-unbal", "entries": [{"ledger": L_VEND, "amount": -1000}, {"ledger": L_HDFC, "amount": 990}]}),
            ("Tolerance boundary (diff 0.50)", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-2",
             "narration": f"TBTEST-{RUN_ID} bad-050", "entries": [{"ledger": L_VEND, "amount": -100.50}, {"ledger": L_HDFC, "amount": 100.00}]}),
            ("Tolerance boundary (diff 0.05)", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-3",
             "narration": f"TBTEST-{RUN_ID} bad-005", "entries": [{"ledger": L_VEND, "amount": -100.05}, {"ledger": L_HDFC, "amount": 100.00}]}),
            ("Zero amount (0/0)", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-4",
             "narration": f"TBTEST-{RUN_ID} bad-zero", "entries": [{"ledger": L_VEND, "amount": 0}, {"ledger": L_HDFC, "amount": 0}]}),
            ("Single-leg (Dr only)", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-5",
             "narration": f"TBTEST-{RUN_ID} bad-1leg", "entries": [{"ledger": L_VEND, "amount": -100}]}),
            ("Blank ledger name", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-6",
             "narration": f"TBTEST-{RUN_ID} bad-blank", "entries": [{"ledger": "", "amount": -100}, {"ledger": L_HDFC, "amount": 100}]}),
            ("Low confidence (60%)", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-7",
             "confidence": 60, "narration": f"TBTEST-{RUN_ID} bad-conf", "entries": [{"ledger": L_VEND, "amount": -100}, {"ledger": L_HDFC, "amount": 100}]}),
            ("Compliance error flag", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-8",
             "compliance_flags": [{"severity": "error", "message": "Duplicate GSTIN"}],
             "narration": f"TBTEST-{RUN_ID} bad-comp", "entries": [{"ledger": L_VEND, "amount": -100}, {"ledger": L_HDFC, "amount": 100}]}),
            ("Bulk ineligible draft", {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-BAD-9",
             "bulk_eligible": False, "narration": f"TBTEST-{RUN_ID} bad-bulk", "entries": [{"ledger": L_VEND, "amount": -100}, {"ledger": L_HDFC, "amount": 100}]}),
        ]
        for label, gv in gate_cases:
            reasons = vs.eligibility_reasons(gv, bulk=True, company=company)
            record("4-gate", f"eligibility_reasons blocks {label}",
                   "PASS" if len(reasons) > 0 else "FAIL", "; ".join(reasons) or "NOT BLOCKED!")

        # Tolerance 0.03 check (should observe whether allowed by validate_voucher_balance & rejected by Tally)
        tol_003 = {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-TOL-003",
                   "party_ledger": L_VEND,
                   "narration": f"TBTEST-{RUN_ID} tol-003", "entries": [{"ledger": L_VEND, "amount": -100.03}, {"ledger": L_HDFC, "amount": 100.00}]}
        app_allows_003 = validate_voucher_balance(tol_003)
        tally_res_003 = client.post_voucher(tol_003, is_optional=False)
        record("4-tol", "Tolerance 0.03 behavior (app vs Tally)", "PASS",
               f"app_allows={app_allows_003}, tally={tally_res_003}")
        if tally_res_003.get("status") == "SUCCESS":
            for e in tol_003["entries"]:
                expected_deltas[e["ledger"]] += d2(e["amount"])
            finding("Minor", "App allows ₹0.03 imbalance while Tally accepts/rejects",
                    "pipeline.py:106 / voucher_selection.py:94",
                    f"validate_voucher_balance allows abs(total) < 0.05; Tally returned: {tally_res_003}")

        # Verify blocked gate cases post ZERO entries via _handle_push_to_tally
        bad_push_payload = [{**gv, "party_ledger": gv.get("party_ledger", L_VEND)} for _, gv in gate_cases]
        bad_push = call_push_handler(company, bad_push_payload, auto_create=False, is_optional=False, registry_path=tmp_reg)
        after_s4 = len(query_vouchers(client))
        expected_s4 = before_s4 + (1 if tally_res_003.get("status") == "SUCCESS" else 0)
        record("4-zero", "Blocked invalid batch creates ZERO entries in Tally",
               "PASS" if after_s4 == expected_s4 and bad_push.get("success_count", 0) == 0 else "FAIL",
               f"before={before_s4} after={after_s4} expected={expected_s4} push_ok={bad_push.get('success_count')}")
        if bad_push.get("success_count", 0) > 0:
            finding("Blocker", "_handle_push_to_tally posted invalid/gated vouchers!",
                    "web/server.py", f"push_res={bad_push}")

        # =====================================================================
        # SECTION 5: Atomicity, Special Characters, Mixed Batch & Fix-and-Retry
        # =====================================================================
        before_s5 = len(query_vouchers(client))
        # Direct non-existent ledger bypass auto_create
        no_led_res = client.post_voucher({
            "voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-NOLED",
            "party_ledger": "TB_NON_EXISTENT_999", "narration": f"TBTEST-{RUN_ID} noled",
            "entries": [{"ledger": "TB_NON_EXISTENT_999", "amount": -50}, {"ledger": L_HDFC, "amount": 50}],
        }, is_optional=False)
        after_noled = len(query_vouchers(client))
        record("5-atom", "Non-existent ledger rejected, Day Book unchanged",
               "PASS" if no_led_res.get("status") != "SUCCESS" and after_noled == before_s5 else "FAIL",
               f"resp={no_led_res} before={before_s5} after={after_noled}")

        # Special characters in narration
        spec_nar = f"TBTEST-{RUN_ID} A&B <Test> \"Q\" 'S' ₹999"
        spec_v = {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-SPEC",
                  "party_ledger": L_VEND, "narration": spec_nar,
                  "entries": [{"ledger": L_VEND, "amount": -100.00, "parent_group": "Sundry Creditors"},
                              {"ledger": L_HDFC, "amount": 100.00, "parent_group": "Bank Accounts"}]}
        spec_res = call_push_handler(company, [spec_v], auto_create=False, is_optional=False, registry_path=tmp_reg)
        spec_ok = spec_res.get("success_count") == 1
        if spec_ok:
            for e in spec_v["entries"]:
                expected_deltas[e["ledger"]] += d2(e["amount"])
        read_spec = next((v for v in query_vouchers(client) if f"{pfx}-SPEC" in v["reference"]), None)
        roundtrip_ok = bool(read_spec and "A&B" in read_spec["narration"] and "<Test>" in read_spec["narration"])
        record("5-xml", "Special chars (&, <, >, \", ', ₹) round-trip",
               "PASS" if spec_ok and roundtrip_ok else "FAIL",
               f"posted={spec_ok} read_narration={read_spec['narration'] if read_spec else 'MISSING'}")

        # Mixed batch: 2 valid + 1 unbalanced + 1 orphan-ledger fail (bad date)
        mixed_before = len(query_vouchers(client))
        orphan_name = f"{pfx} OrphanFail"
        mixed_batch = [
            {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-MX-1",
             "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} mx-1",
             "entries": [{"ledger": L_VEND, "amount": -110.00}, {"ledger": L_HDFC, "amount": 110.00}]},
            {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-MX-2",
             "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} mx-2",
             "entries": [{"ledger": L_VEND, "amount": -120.00}, {"ledger": L_HDFC, "amount": 120.00}]},
            {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-MX-UNBAL",
             "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} mx-unbal",
             "entries": [{"ledger": L_VEND, "amount": -130.00}, {"ledger": L_HDFC, "amount": 120.00}]},
            {"voucher_type": "Payment", "date": "20180602", "reference": f"{pfx}-MX-BADDATE",
             "party_ledger": orphan_name, "narration": f"TBTEST-{RUN_ID} mx-baddate",
             "entries": [{"ledger": orphan_name, "amount": -140.00, "parent_group": "Indirect Expenses"},
                         {"ledger": L_HDFC, "amount": 140.00, "parent_group": "Bank Accounts"}]},
        ]
        mx_res = call_push_handler(company, mixed_batch, auto_create=True, is_optional=False, registry_path=tmp_reg)
        mixed_after = len(query_vouchers(client))
        orphan_exists = orphan_name in query_ledger_details(client)
        if mx_res.get("success_count") == 2:
            for mv in mixed_batch[:2]:
                for e in mv["entries"]:
                    expected_deltas[e["ledger"]] += d2(e["amount"])
        record("5-mix", "Mixed batch (2 valid, 1 unbal skipped, 1 bad-date failed, 0 orphan)",
               "PASS" if mx_res.get("success_count") == 2 and mx_res.get("failure_count") == 1
                          and mx_res.get("skipped_count") == 1
                          and mixed_after == mixed_before + 2 and not orphan_exists else "FAIL",
               f"ok={mx_res.get('success_count')} fail={mx_res.get('failure_count')} "
               f"skip={mx_res.get('skipped_count')} db_delta={mixed_after - mixed_before} orphan_exists={orphan_exists}")

        # Fix-and-retry: fix bad date on MX-BADDATE -> retry entire mixed batch (MX-1/MX-2 must be skipped!)
        mixed_batch[3]["date"] = "20260401"
        mixed_batch[2]["entries"][1]["amount"] = 130.00
        retry_before = len(query_vouchers(client))
        rt_res = call_push_handler(company, mixed_batch, auto_create=True, is_optional=False, registry_path=tmp_reg)
        retry_after = len(query_vouchers(client))
        for mv in mixed_batch[2:]:
            if rt_res.get("success_count", 0) == 2:
                for e in mv["entries"]:
                    expected_deltas[e["ledger"]] += d2(e["amount"])
        record("5-retry", "Fix-and-retry posts only fixed (2), skips succeeded (2)",
               "PASS" if rt_res.get("success_count") == 2 and retry_after == retry_before + 2 else "FAIL",
               f"ok={rt_res.get('success_count')} skip={rt_res.get('skipped_count')} db_delta={retry_after - retry_before}")

        # =====================================================================
        # SECTION 6: Duplicate Prevention / Idempotency
        # =====================================================================
        dup_v = {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-DUP-1",
                 "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} dup-1",
                 "entries": [{"ledger": L_VEND, "amount": -555.00}, {"ledger": L_HDFC, "amount": 555.00}]}
        dup_before = len(query_vouchers(client))
        d1 = call_push_handler(company, [dup_v], auto_create=False, is_optional=False, registry_path=tmp_reg)
        if d1.get("success_count") == 1:
            for e in dup_v["entries"]:
                expected_deltas[e["ledger"]] += d2(e["amount"])
        d2_res = call_push_handler(company, [dup_v], auto_create=False, is_optional=False, registry_path=tmp_reg)
        dup_after = len(query_vouchers(client))
        record("6-dup", "Re-posting identical voucher blocked (only 1 in Tally)",
               "PASS" if d1.get("success_count") == 1 and d2_res.get("success_count") == 0 and dup_after == dup_before + 1 else "FAIL",
               f"1st={d1.get('success_count')} 2nd={d2_res.get('success_count')} skipped={d2_res.get('skipped_count')} db_delta={dup_after - dup_before}")

        # Distinct vouchers same amount & same date (different ref) MUST both post
        same_amt_a = {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-SAME-A",
                      "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} same-a",
                      "entries": [{"ledger": L_VEND, "amount": -222.00}, {"ledger": L_HDFC, "amount": 222.00}]}
        same_amt_b = {"voucher_type": "Payment", "date": "20260401", "reference": f"{pfx}-SAME-B",
                      "party_ledger": L_VEND, "narration": f"TBTEST-{RUN_ID} same-b",
                      "entries": [{"ledger": L_VEND, "amount": -222.00}, {"ledger": L_HDFC, "amount": 222.00}]}
        sa_res = call_push_handler(company, [same_amt_a, same_amt_b], auto_create=False, is_optional=False, registry_path=tmp_reg)
        if sa_res.get("success_count") == 2:
            for mv in (same_amt_a, same_amt_b):
                for e in mv["entries"]:
                    expected_deltas[e["ledger"]] += d2(e["amount"])
        record("6-distinct", "Distinct vouchers same amount & date both post",
               "PASS" if sa_res.get("success_count") == 2 else "FAIL",
               f"ok={sa_res.get('success_count')}/2")

        # Fingerprint updates when entry ledger changes (ignores stale party_ledger)
        fp_orig = vs.fingerprint(same_amt_a, company)
        edited = {**same_amt_a, "entries": [{"ledger": L_RENT, "amount": -222.00}, {"ledger": L_HDFC, "amount": 222.00}]}
        fp_edit = vs.fingerprint(edited, company)
        record("6-fp", "Fingerprint updates when entry ledger edited",
               "PASS" if fp_orig != fp_edit else "FAIL",
               f"orig != edit: {fp_orig != fp_edit}")

    # =========================================================================
    # SECTION 7: Date Format Normalization
    # =========================================================================
    date_cases = [
        ("2026-05-01", "20260501"),
        ("02-05-2026", "20260502"),
        ("01/05/2026", "20260501"),
        ("20260502", "20260502"),
        ("02/01/2026", "20260102"),  # DD/MM/YYYY -> 2 Jan 2026 (NOT 1 Feb)
        ("01/02/2026", "20260201"),  # DD/MM/YYYY -> 1 Feb 2026 (NOT 2 Jan)
    ]
    for raw, exp in date_cases:
        got = normalize_date(raw)
        record("7-date", f"normalize_date({raw!r})", "PASS" if got == exp else "FAIL",
               f"got={got} expected={exp}")

    # =========================================================================
    # SECTION 8: Post-Run Books Reconciliation & Company Isolation
    # =========================================================================
    ledgers_after = query_ledger_details(client)
    recon_rows = []
    all_recon_ok = True
    total_delta = Decimal("0.00")
    for lname, exp_delta in sorted(expected_deltas.items()):
        before_bal = ledgers_before.get(lname, {}).get("closing_balance", Decimal("0.00"))
        after_bal = ledgers_after.get(lname, {}).get("closing_balance", Decimal("0.00"))
        actual_delta = (after_bal - before_bal).quantize(Decimal("0.01"))
        total_delta += actual_delta
        match = actual_delta == exp_delta
        if not match:
            all_recon_ok = False
        recon_rows.append({
            "ledger": lname,
            "parent": ledgers_after.get(lname, {}).get("parent", ""),
            "before": str(before_bal),
            "after": str(after_bal),
            "expected_delta": str(exp_delta),
            "actual_delta": str(actual_delta),
            "diff": str(actual_delta - exp_delta),
            "match": match,
        })

    record("8-tb", "Trial Balance delta strictly 0.00", "PASS" if total_delta == Decimal("0.00") else "FAIL",
           f"sum(actual_delta)={total_delta}")
    record("8-recon", "Every test ledger reconciled to the paisa",
           "PASS" if all_recon_ok else "FAIL",
           f"{sum(1 for r in recon_rows if r['match'])}/{len(recon_rows)} ledgers match exact expected delta")

    # Company isolation check
    other_after = {co: len(query_vouchers(TallyClient(company=co))) for co in other_companies}
    iso_ok = other_before == other_after
    record("8-iso", "Zero leakage into other open companies",
           "PASS" if iso_ok else "FAIL",
           f"before={other_before} after={other_after}")

    report["reconciliation"] = {
        "total_delta": str(total_delta),
        "all_ledgers_matched": all_recon_ok,
        "ledgers": recon_rows,
    }
    report["summary"] = {
        "total_cases": len(report["cases"]),
        "passed": sum(1 for x in report["cases"] if x["status"] == "PASS"),
        "failed": sum(1 for x in report["cases"] if x["status"] == "FAIL"),
        "errors": sum(1 for x in report["cases"] if x["status"] == "ERROR"),
        "findings_count": len(report["findings"]),
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n=== SUMMARY: {report['summary']} | Report written to {REPORT_PATH} ===")


if __name__ == "__main__":
    main()
