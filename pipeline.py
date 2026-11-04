"""
Main Ingestion Pipeline: Document -> AI Extraction -> Master Matching -> Review Staging -> Tally Commit
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

try:
    from rich.console import Console
    from rich.table import Table
    from rich.prompt import Confirm
    HAS_RICH = True
    console = Console()
except ImportError:
    HAS_RICH = False

from ai_parser import UniversalAIParser
from tally_client import TallyClient

SUPPORTED_EXTENSIONS = {".xlsx", ".xls", ".csv", ".tsv", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".json"}


def log(msg: str, style: str = ""):
    if HAS_RICH:
        console.print(f"[{style}]{msg}[/{style}]" if style else msg)
    else:
        print(msg)


def validate_voucher_balance(voucher: dict) -> bool:
    """Verifies that sum of amounts across debits and credits is 0 within 0.05 tolerance."""
    total = sum(float(e["amount"]) for e in voucher["entries"])
    return abs(total) < 0.05


def run_pipeline(
    file_path: str,
    company_name: Optional[str] = None,
    host: str = "http://localhost",
    port: int = 9000,
    push_as_optional: bool = True,
    auto_approve: bool = False,
    mock_data_path: Optional[str] = None,
    max_pdf_pages: int = 150
) -> bool:
    resolved_path = Path(file_path).resolve()
    if not resolved_path.is_file():
        log(f"Error: File not found or invalid path '{resolved_path}'.", "red")
        return False

    ext = resolved_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        log(f"Error: Unsupported file format '{ext}'.", "red")
        log(f"Supported formats: {', '.join(sorted(SUPPORTED_EXTENSIONS))}", "yellow")
        return False

    tally = TallyClient(host=host, port=port, company=company_name)

    # 1. Fetch Masters from Tally
    log("\n[1/5] Connecting to Tally to query master ledgers...", "cyan")
    try:
        tally_ledgers = tally.fetch_master_ledgers()
        log(f"✔ Retrieved {len(tally_ledgers)} master ledgers from Tally.", "green")
    except Exception as e:
        log(f"Warning: Could not fetch Tally ledgers ({e}). Using raw document ledger names.", "yellow")
        tally_ledgers = []

    # 2. Extract Document Data via AI
    log(f"\n[2/5] Processing '{resolved_path.name}' ({ext}) with AI Engine...", "cyan")
    parser = UniversalAIParser()

    mock_data = None
    if mock_data_path:
        mock_path_resolved = Path(mock_data_path).resolve()
        if mock_path_resolved.is_file():
            with open(mock_path_resolved, "r", encoding="utf-8") as mf:
                mock_data = json.load(mf)

    try:
        extracted_vouchers = parser.parse_file(str(resolved_path), mock_data=mock_data, max_pdf_pages=max_pdf_pages)
    except Exception as e:
        log(f"Extraction failed: {e}", "red")
        return False

    if not extracted_vouchers:
        log("No accounting vouchers were recognized in the provided document.", "yellow")
        return False

    # 3. Match against Tally Ledgers
    log(f"\n[3/5] Matching {len(extracted_vouchers)} voucher(s) against Tally masters...", "cyan")
    processed_vouchers = parser.match_ledgers(extracted_vouchers, tally_ledgers)

    # 4. Review Staging
    log("\n=======================================================", "yellow")
    log("     STAGING: REVIEW PARSED VOUCHERS FOR APPROVAL      ", "bold yellow")
    log("=======================================================\n", "yellow")

    has_balance_errors = False
    has_unmatched_records = False

    if HAS_RICH:
        table = Table(title=f"Extracted Records from {resolved_path.name}")
        table.add_column("Date", style="dim")
        table.add_column("Type")
        table.add_column("Party Ledger")
        table.add_column("Match %")
        table.add_column("Line Items Breakdown")
        table.add_column("Balance Check")

        for v in processed_vouchers:
            conf_style = "green" if v.get("party_confidence", 0) >= 70 else "red"
            party_disp = f"[{conf_style}]{v['matched_party_ledger']}[/]"

            lines = []
            for e in v["entries"]:
                item_status = "✔" if not e.get("needs_review") else "⚠ NEW"
                lines.append(f"{e['ledger']}: {e['amount']:,.2f} [{item_status}]")
                if e.get("needs_review"):
                    has_unmatched_records = True

            is_balanced = validate_voucher_balance(v)
            if not is_balanced:
                has_balance_errors = True
                balance_disp = "[bold red]FAIL (Unbalanced)[/bold red]"
            else:
                balance_disp = "[green]BALANCED[/green]"

            table.add_row(
                v["date"],
                v["voucher_type"],
                party_disp,
                f"[{conf_style}]{v.get('party_confidence', 100)}%[/]",
                "\n".join(lines),
                balance_disp
            )
        console.print(table)
    else:
        for i, v in enumerate(processed_vouchers, 1):
            is_balanced = validate_voucher_balance(v)
            if not is_balanced:
                has_balance_errors = True
            print(f"[{i}] {v['date']} | {v['voucher_type']} | Party: {v['matched_party_ledger']} ({v.get('party_confidence', 100)}%)")
            for e in v["entries"]:
                print(f"    - {e['ledger']}: {e['amount']:,.2f}")
            print(f"    Status: {'BALANCED' if is_balanced else 'UNBALANCED'}")

    if has_balance_errors:
        log("\n[!] Caution: One or more vouchers are not balanced (Debits != Credits). Tally will reject these.", "red")
    if has_unmatched_records:
        log("\n[*] Notice: Some ledgers have low confidence matches and may need creation in Tally.", "yellow")

    # 5. User Approval
    if not auto_approve:
        if HAS_RICH:
            prompt_str = f"\nApprove and commit {len(processed_vouchers)} voucher(s) into Tally as {'[bold]Optional[/bold]' if push_as_optional else '[bold]Regular[/bold]'} vouchers?"
            if not Confirm.ask(prompt_str):
                log("Import cancelled by user.", "red")
                return False
        else:
            ans = input(f"\nApprove and push {len(processed_vouchers)} voucher(s) into Tally? (y/N): ")
            if ans.lower() != 'y':
                log("Import cancelled by user.", "red")
                return False

    # 6. Push to Tally
    log("\n[4/5] Ingesting approved vouchers into Tally...", "cyan")
    success_count = 0
    for v in processed_vouchers:
        voucher_payload = {
            "date": v["date"],
            "voucher_type": v["voucher_type"],
            "party_ledger": v["matched_party_ledger"],
            "narration": v["narration"],
            "entries": [{"ledger": e["ledger"], "amount": e["amount"]} for e in v["entries"]]
        }
        res = tally.post_voucher(voucher_payload, is_optional=push_as_optional)
        if res["status"] == "SUCCESS":
            success_count += 1
            log(f"✔ Successfully posted voucher: {v['matched_party_ledger']} on {v['date']}", "green")
        else:
            log(f"✘ Failed to post voucher for {v['matched_party_ledger']}: {res['message']}", "red")

    log(f"\n[5/5] Ingestion Complete: {success_count}/{len(processed_vouchers)} vouchers posted to Tally.", "bold green")
    return success_count > 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Universal AI Voucher Ingestion Engine for Tally")
    parser.add_argument("--file", required=True, help="Input document path (Excel, CSV, PDF, Image, TXT)")
    parser.add_argument("--company", required=False, default=None, help="Tally Company Name")
    parser.add_argument("--host", default="http://localhost", help="Tally Host URL (default: http://localhost)")
    parser.add_argument("--port", type=int, default=9000, help="Tally Port (default: 9000)")
    parser.add_argument("--direct-commit", action="store_true", help="Post as regular vouchers instead of optional vouchers")
    parser.add_argument("--auto-approve", action="store_true", help="Automatically approve without interactive prompt")
    parser.add_argument("--mock-data", help="Path to JSON mock data file for offline testing")
    parser.add_argument("--max-pdf-pages", type=int, default=150, help="Maximum number of PDF pages to process (default: 150)")
    args = parser.parse_args()

    success = run_pipeline(
        file_path=args.file,
        company_name=args.company,
        host=args.host,
        port=args.port,
        push_as_optional=not args.direct_commit,
        auto_approve=args.auto_approve,
        mock_data_path=args.mock_data,
        max_pdf_pages=args.max_pdf_pages
    )
    sys.exit(0 if success else 1)
