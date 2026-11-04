"""
Updated pipeline.py with Auto-Ledger Provisioning & Pre-Flight Master Checks
"""

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Dict, List, Optional, Set

try:
    from rich.console import Console
    from rich.prompt import Confirm
    from rich.table import Table

    HAS_RICH = True
    console = Console()
except ImportError:
    HAS_RICH = False

from ai_parser import UniversalAIParser
from tally_client import TallyClient

SUPPORTED_EXTENSIONS = {
    ".xlsx",
    ".xls",
    ".csv",
    ".tsv",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".txt",
    ".json",
}


def log(msg: str, style: str = ""):
    if HAS_RICH:
        console.print(f"[{style}]{msg}[/{style}]" if style else msg)
    else:
        print(msg)


def infer_parent_group(
    ledger_name: str, voucher_type: str, is_party: bool = False
) -> str:
    """Infers the standard Tally parent group based on accounting context."""
    name_lower = ledger_name.lower()

    if is_party:
        if voucher_type.lower() in ["purchase", "payment"]:
            return "Sundry Creditors"
        elif voucher_type.lower() in ["sales", "receipt"]:
            return "Sundry Debtors"
        return "Sundry Creditors"

    # Line item classification
    if any(
        k in name_lower for k in ["cgst", "sgst", "igst", "tax", "vat", "gst", "tds"]
    ):
        return "Duties & Taxes"
    elif "purchase" in name_lower:
        return "Purchase Accounts"
    elif "sale" in name_lower:
        return "Sales Accounts"
    elif any(k in name_lower for k in ["bank", "hdfc", "icici", "sbi", "axis"]):
        return "Bank Accounts"
    elif "cash" in name_lower:
        return "Cash-in-Hand"
    elif any(
        k in name_lower
        for k in ["round", "discount", "freight", "expense", "rent", "fee"]
    ):
        return "Indirect Expenses"

    return (
        "Purchase Accounts"
        if voucher_type.lower() == "purchase"
        else "Indirect Expenses"
    )


def ensure_masters_exist(
    tally: TallyClient,
    vouchers: List[Dict],
    existing_masters: Set[str],
    auto_create: bool = True,
) -> Set[str]:
    """Identifies missing ledgers and creates them in Tally prior to voucher posting."""
    masters_lower = {m.lower(): m for m in existing_masters}

    for v in vouchers:
        v_type = v["voucher_type"]

        # 1. Party ledger check
        party = v["matched_party_ledger"]
        if party.lower() not in masters_lower:
            if auto_create:
                parent = infer_parent_group(party, v_type, is_party=True)
                log(
                    f"[*] Ledger '{party}' not found in Tally. Auto-creating under '{parent}'...",
                    "yellow",
                )
                res = tally.create_ledger(party, parent_group=parent)
                if res["status"] == "SUCCESS":
                    existing_masters.add(party)
                    masters_lower[party.lower()] = party
                else:
                    log(
                        f"[!] Could not auto-create ledger '{party}': {res['message']}",
                        "red",
                    )

        # 2. Line entries ledger check
        for entry in v["entries"]:
            ledger = entry["ledger"]
            if ledger.lower() not in masters_lower:
                if auto_create:
                    parent = infer_parent_group(ledger, v_type, is_party=False)
                    log(
                        f"[*] Ledger '{ledger}' not found in Tally. Auto-creating under '{parent}'...",
                        "yellow",
                    )
                    res = tally.create_ledger(ledger, parent_group=parent)
                    if res["status"] == "SUCCESS":
                        existing_masters.add(ledger)
                        masters_lower[ledger.lower()] = ledger
                    else:
                        log(
                            f"[!] Could not auto-create ledger '{ledger}': {res['message']}",
                            "red",
                        )

    return existing_masters


def run_pipeline(
    file_path: str,
    company_name: Optional[str] = None,
    host: str = "http://localhost",
    port: int = 9000,
    push_as_optional: bool = True,
    auto_approve: bool = False,
    mock_data_path: Optional[str] = None,
    max_pdf_pages: int = 150,
) -> bool:
    resolved_path = Path(file_path).resolve()
    if not resolved_path.is_file():
        log(f"Error: File not found '{resolved_path}'.", "red")
        return False

    tally = TallyClient(host=host, port=port, company=company_name)

    # 1. Fetch Masters from Tally
    log("\n[1/5] Connecting to Tally to query master ledgers...", "cyan")
    try:
        tally_ledgers = tally.fetch_master_ledgers()
        log(
            f"✔ Retrieved {len(tally_ledgers)} master ledgers from Tally.",
            "green",
        )
    except Exception as e:
        log(
            f"Warning: Could not fetch Tally ledgers ({e}). Proceeding without fuzzy matching.",
            "yellow",
        )
        tally_ledgers = []

    # 2. Extract Document Data
    log(
        f"\n[2/5] Processing '{resolved_path.name}' with AI Engine...", "cyan"
    )
    parser = UniversalAIParser()

    mock_data = None
    if mock_data_path:
        with open(Path(mock_data_path).resolve(), "r", encoding="utf-8") as f:
            mock_data = json.load(f)

    extracted_vouchers = parser.parse_file(
        str(resolved_path), mock_data=mock_data, max_pdf_pages=max_pdf_pages
    )

    # 3. Match against Tally Ledgers
    log(
        f"\n[3/5] Matching {len(extracted_vouchers)} voucher(s) against Tally masters...",
        "cyan",
    )
    processed_vouchers = parser.match_ledgers(
        extracted_vouchers, tally_ledgers
    )

    # 4. Review Staging
    log("\n--- STAGING: REVIEW TRANSACTIONS FOR APPROVAL ---\n", "bold yellow")
    for idx, v in enumerate(processed_vouchers, 1):
        print(
            f"[{idx}] Date: {v['date']} | Type: {v['voucher_type']} | Party: {v['matched_party_ledger']}"
        )
        for e in v["entries"]:
            print(f"      - {e['ledger']}: {e['amount']:,.2f}")

    if not auto_approve:
        if HAS_RICH:
            if not Confirm.ask(
                f"\nApprove and commit {len(processed_vouchers)} voucher(s) to Tally?"
            ):
                return False
        else:
            if (
                input(
                    f"\nApprove and commit {len(processed_vouchers)} voucher(s) to Tally? (y/N): "
                ).lower()
                != "y"
            ):
                return False

    # 5. Pre-flight check: Auto-provision any missing ledgers in Tally
    log("\n[4/5] Verifying and provisioning missing masters in Tally...", "cyan")
    active_masters = set(tally_ledgers)
    ensure_masters_exist(
        tally, processed_vouchers, active_masters, auto_create=True
    )

    # 6. Push to Tally
    log("\n[5/5] Ingesting approved vouchers into Tally...", "cyan")
    success_count = 0
    for v in processed_vouchers:
        payload = {
            "date": v["date"],
            "voucher_type": v["voucher_type"],
            "party_ledger": v["matched_party_ledger"],
            "narration": v["narration"],
            "entries": [
                {"ledger": e["ledger"], "amount": e["amount"]}
                for e in v["entries"]
            ],
        }
        res = tally.post_voucher(payload, is_optional=push_as_optional)
        if res["status"] == "SUCCESS":
            success_count += 1
            log(
                f"✔ Ingested: {v['matched_party_ledger']} on {v['date']}",
                "green",
            )
        else:
            log(
                f"✘ Failed to post voucher for {v['matched_party_ledger']}: {res['message']}",
                "red",
            )

    log(
        f"\nIngestion Complete: {success_count}/{len(processed_vouchers)} vouchers posted to Tally.",
        "bold green" if success_count > 0 else "bold red",
    )
    return success_count > 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--file", required=True)
    p.add_argument("--host", default="http://localhost")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--auto-approve", action="store_true")
    p.add_argument("--mock-data")
    p.add_argument("--max-pdf-pages", type=int, default=150)
    args = p.parse_args()

    run_pipeline(
        file_path=args.file,
        host=args.host,
        port=args.port,
        auto_approve=args.auto_approve,
        mock_data_path=args.mock_data,
        max_pdf_pages=args.max_pdf_pages,
    )
