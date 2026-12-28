#!/usr/bin/env python3
"""
Main Ingestion Pipeline: Document -> AI Extraction -> Master Matching -> Review Staging -> Tally Commit
"""

import os
import sys

# Auto-reexec inside the workspace virtualenv if not already running in one
def _ensure_virtualenv():
    is_in_venv = (
        sys.prefix != getattr(sys, "base_prefix", sys.prefix)
        or os.environ.get("VIRTUAL_ENV") is not None
    )
    if not is_in_venv:
        current_dir = os.path.dirname(os.path.abspath(__file__))
        for venv_name in [".venv", "venv"]:
            venv_python = os.path.join(current_dir, venv_name, "bin", "python")
            if os.path.isfile(venv_python) and os.access(venv_python, os.X_OK):
                os.execv(venv_python, [venv_python] + sys.argv)

_ensure_virtualenv()

def load_dotenv(env_path=None):
    """Loads environment variables from .env file if present."""
    if env_path is None:
        env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("\"'")
                    if key and key not in os.environ:
                        os.environ[key] = val
    except Exception:
        pass

load_dotenv()

import argparse
import html
import json
import re
from pathlib import Path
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
    ".bmp",
    ".tiff",
    ".tif",
    ".gif",
    ".txt",
    ".json",
}
TALLY_BUILTIN_LEDGERS = {"Cash", "Profit & Loss A/c"}

STANDARD_TALLY_SYNONYMS = {
    "purchase": "Purchases",
    "purchases": "Purchases",
    "purchase account": "Purchases",
    "sales": "Sales Account",
    "tax": "Duties & Taxes",
    "gst": "Duties & Taxes",
    "cash": "Cash",
}


def log(msg: str, style: str = ""):
    if HAS_RICH:
        console.print(f"[{style}]{msg}[/{style}]" if style else msg)
    else:
        print(msg)


def validate_voucher_balance(voucher: dict) -> bool:
    """Verifies debits and credits balance strictly to 0 using exact Decimal arithmetic."""
    from decimal import Decimal, InvalidOperation

    entries = voucher.get("entries") or []
    if not entries:
        return False
    total = Decimal("0")
    for e in entries:
        try:
            amt = Decimal(str(e.get("amount", 0)))
        except (InvalidOperation, ValueError, TypeError):
            return False
        total += amt
    return total == Decimal("0")


def normalize_date(date_str: str) -> str:
    """Normalizes any date format (DD/MM/YYYY, DD-MM-YYYY, YYYYMMDD, YYYY-MM-DD) to YYYYMMDD."""
    if not date_str:
        return ""
    s = str(date_str).strip()
    if re.fullmatch(r"(?:19|20)\d{6}", s):
        return s
    if re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}", s):
        parts = re.split(r"[-/]", s[:10])
        return f"{parts[0]}{parts[1].zfill(2)}{parts[2].zfill(2)}"
    try:
        from dateutil import parser as dt_parser
        dt = dt_parser.parse(s, dayfirst=True)
        return dt.strftime("%Y%m%d")
    except Exception:
        digits = re.sub(r"[^\d]", "", s)
        if len(digits) == 8:
            if digits[4:].startswith("19") or digits[4:].startswith("20"):
                return f"{digits[4:]}{digits[2:4]}{digits[:2]}"
        return digits


def adjust_edu_mode_date(date_str: str, target_year: Optional[str] = None) -> str:
    """Adjusts date to 1st of month and active company year for Tally Educational Mode."""
    clean = normalize_date(date_str)
    if len(clean) == 8:
        yr = target_year if target_year else clean[:4]
        month = clean[4:6]
        day = clean[6:8]
        if day not in ["01", "02", "31"]:
            day = "01"
        return f"{yr}{month}{day}"
    return clean


def infer_parent_group(
    ledger_name: str, voucher_type: str, is_party: bool = False
) -> str:
    name_lower = ledger_name.lower().strip()
    vtype_lower = voucher_type.lower().strip()

    # Bank charges, fees & statutory levies
    if any(k in name_lower for k in ["bank charges", "bank fee", "sms charges", "sms chgs", "annual fee"]):
        return "Indirect Expenses"

    # Bank interest / Interest income
    if any(k in name_lower for k in ["bank interest", "interest received", "credit interest", "int.pd"]):
        return "Indirect Incomes"

    # Receivables / Prepaid / Advance Tax (must run BEFORE generic 'tds'/'tax' -> Duties & Taxes)
    if any(
        k in name_lower
        for k in ["tds receivable", "tcs receivable", "advance tax", "input gst", "input cgst", "input sgst", "input igst", "prepaid", "security deposit"]
    ):
        return "Current Assets"

    # Duties & Taxes
    if any(
        k in name_lower
        for k in ["cgst", "sgst", "igst", "tax", "vat", "gst", "tds", "tcs", "duty", "duties", "cess", "rcm", "excise", "customs"]
    ):
        return "Duties & Taxes"

    # Capital & Drawings
    if any(k in name_lower for k in ["capital", "drawings", "proprietor", "partner equity", "share capital"]):
        return "Capital Account"

    # Fixed Assets
    if any(
        k in name_lower
        for k in ["laptop", "computer", "machinery", "machine", "furniture", "fixture", "vehicle", "equipment", "plant", "building", "fixed asset", "office equipment"]
    ):
        return "Fixed Assets"

    # Direct Expenses
    if any(
        k in name_lower
        for k in ["freight", "carriage inward", "loading", "unloading", "power & fuel", "power and fuel", "direct expense", "wages"]
    ):
        return "Direct Expenses"

    # Round Off
    if any(k in name_lower for k in ["round off", "roundoff", "rounding off", "rounding"]):
        return "Indirect Expenses"

    # Interest expense (must run BEFORE generic 'loan' -> Loans (Liability))
    if any(k in name_lower for k in ["interest on loan", "interest paid", "interest expense", "int on loan"]):
        return "Indirect Expenses"

    # Returns & Commission (must run BEFORE is_party fallback)
    if "sales return" in name_lower:
        return "Sales Accounts"
    if "purchase return" in name_lower:
        return "Purchase Accounts"
    if "commission received" in name_lower:
        return "Indirect Incomes"

    # Loans & Financial Liabilities (evaluated before generic bank name match)
    if any(k in name_lower for k in ["emi", "loan", "bajaj finance", "hdb financial", "tata capital", "financial"]):
        return "Loans (Liability)"

    # Cash / ATM / CDM matching
    if any(k in name_lower for k in ["cash", "atm", "nwd", "atw", "cdm", "mat"]):
        return "Cash-in-Hand"

    # Major Indian Banks (Public, Private, Regional & Foreign)
    indian_banks = [
        "hdfc", "icici", "sbi", "state bank", "axis", "kotak", "pnb",
        "punjab national", "bob", "bank of baroda", "canara", "indusind",
        "yes bank", "idfc", "federal bank", "union bank", "indian bank",
        "central bank", "uco bank", "bank of india", "bandhan", "rbl",
        "dbs", "citi", "hsbc", "standard chartered", "bank"
    ]
    if any(k in name_lower for k in indian_banks):
        return "Bank Accounts"

    # Common Indian Expense Heads
    expense_kws = [
        "salary", "rent", "bill", "billpay", "electricity", "office", "charges", "fee",
        "airtel", "jio", "vodafone", "vi", "fuel", "petrol", "diesel", "hpcl", "bpcl",
        "iocl", "swiggy", "zomato", "amazon", "flipkart", "uber", "ola", "pos ", "sms chgs"
    ]

    # Common Indian Income Heads
    income_kws = ["interest received", "dividend", "income", "refund", "cashback", "int.pd", "int.coll"]

    if is_party:
        if vtype_lower in ["purchase"]:
            return "Sundry Creditors"
        elif vtype_lower in ["sales", "sale"]:
            return "Sundry Debtors"
        elif vtype_lower in ["payment"]:
            if any(k in name_lower for k in expense_kws):
                return "Indirect Expenses"
            return "Sundry Creditors"
        elif vtype_lower in ["receipt"]:
            if any(k in name_lower for k in income_kws + ["salary"]):
                return "Indirect Incomes"
            return "Sundry Debtors"
        elif vtype_lower in ["contra"]:
            return "Cash-in-Hand"
        return "Sundry Creditors"

    # Non-party line items
    if "purchase" in name_lower:
        return "Purchase Accounts"
    elif "sale" in name_lower:
        return "Sales Accounts"
    elif any(k in name_lower for k in ["salary", "salaries", "wages", "payroll"]):
        return "Indirect Expenses"
    elif any(k in name_lower for k in income_kws):
        return "Indirect Incomes"
    elif any(k in name_lower for k in expense_kws):
        return "Indirect Expenses"
    elif vtype_lower in ["sales", "receipt"]:
        return "Indirect Incomes"
    return "Indirect Expenses"


def resolve_ledger_name(ledger_name: str, existing_masters: Set[str]) -> str:
    clean_lower = ledger_name.lower().strip()
    masters_lookup = {m.lower().strip(): m for m in existing_masters}

    if clean_lower in masters_lookup:
        return masters_lookup[clean_lower]

    for builtin in TALLY_BUILTIN_LEDGERS:
        if clean_lower == builtin.lower():
            return builtin

    if clean_lower in STANDARD_TALLY_SYNONYMS:
        syn = STANDARD_TALLY_SYNONYMS[clean_lower].lower()
        if syn in masters_lookup:
            return masters_lookup[syn]

    for m_low, m_orig in masters_lookup.items():
        if len(clean_lower) >= 4 and (clean_lower in m_low or m_low in clean_lower):
            conflict = (
                any(k in clean_lower for k in ["card", "bill", "pay", "emi", "fee", "tax", "charge"])
                and "bank" in m_low
                and not any(k in m_low for k in ["card", "bill", "pay", "emi", "fee", "tax", "charge"])
            )
            if not conflict:
                return m_orig

    return ledger_name.strip()


def ensure_masters_exist(
    tally: TallyClient, vouchers: List[Dict], existing_masters: Set[str]
) -> Set[str]:
    all_known_masters = set(existing_masters).union(TALLY_BUILTIN_LEDGERS)
    masters_lower = {m.lower().strip(): m for m in all_known_masters}

    for v in vouchers:
        v_type = v["voucher_type"]

        # 1. Resolve Party Ledger
        party = resolve_ledger_name(
            v["matched_party_ledger"], all_known_masters
        )
        v["matched_party_ledger"] = party

        if party.lower() not in masters_lower:
            parent = infer_parent_group(party, v_type, is_party=True)
            log(
                f"[*] Ledger '{party}' not found in Tally. Auto-creating under '{parent}'...",
                "yellow",
            )
            res = tally.create_ledger(party, parent_group=parent)
            if (
                res["status"] == "SUCCESS"
                or "already exists" in res["message"].lower()
                or "duplicate" in res["message"].lower()
            ):
                all_known_masters.add(party)
                masters_lower[party.lower()] = party
                log(f"✔ Ledger '{party}' registered.", "green")
            else:
                log(
                    f"[!] Could not auto-create ledger '{party}': {res['message']}",
                    "red",
                )
                if "cannot connect" in res["message"].lower():
                    break

        # 2. Resolve Line Items
        for entry in v["entries"]:
            is_entry_party = entry["ledger"].lower().strip() == party.lower()
            if is_entry_party:
                entry["ledger"] = party
                continue

            resolved_item = resolve_ledger_name(
                entry["ledger"], all_known_masters
            )
            entry["ledger"] = resolved_item

            if resolved_item.lower() not in masters_lower:
                parent = infer_parent_group(
                    resolved_item, v_type, is_party=False
                )
                log(
                    f"[*] Ledger '{resolved_item}' not found in Tally. Auto-creating under '{parent}'...",
                    "yellow",
                )
                res = tally.create_ledger(resolved_item, parent_group=parent)
                if (
                    res["status"] == "SUCCESS"
                    or "already exists" in res["message"].lower()
                    or "duplicate" in res["message"].lower()
                ):
                    all_known_masters.add(resolved_item)
                    masters_lower[resolved_item.lower()] = resolved_item
                    log(f"✔ Ledger '{resolved_item}' registered.", "green")
                else:
                    log(
                        f"[!] Could not auto-create ledger '{resolved_item}': {res['message']}",
                        "red",
                    )
                    if "cannot connect" in res["message"].lower():
                        break

    return all_known_masters


def run_pipeline(
    file_path: str,
    company_name: Optional[str] = None,
    host: str = "http://localhost",
    port: int = 9000,
    push_as_optional: bool = True,
    auto_approve: bool = False,
    mock: bool = False,
    dry_run: bool = False,
    edu_mode: bool = False,
    mock_data_path: Optional[str] = None,
    max_pdf_pages: int = 150,
    pdf_password: Optional[str] = None,
    ocr_engine: str = "auto",
) -> bool:
    resolved_path = Path(file_path).resolve()
    if not resolved_path.is_file():
        log(f"Error: File not found '{resolved_path}'.", "red")
        return False

    ext = resolved_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        log(f"Error: Unsupported file format '{ext}'.", "red")
        log(f"Supported formats: {', '.join(sorted(SUPPORTED_EXTENSIONS))}", "yellow")
        return False

    mock_server_instance = None
    if mock:
        from mock_tally_server import MockTallyServer, install_in_process_mock

        try:
            install_in_process_mock()
            mock_server_instance = MockTallyServer(host="127.0.0.1", port=port, in_process=True)
            mock_server_instance.start()
            host = "http://127.0.0.1"
            log(f"✔ Started Mock Tally XML Server at {host}:{port}", "green")
        except OSError:
            host = "http://127.0.0.1"
            log(f"Connecting to existing server at {host}:{port}...", "dim")

    tally = TallyClient(host=host, port=port, company=company_name)
    tally_online = False
    company_info = {}

    # 1. Fetch Masters from Tally
    log(
        "\n[1/5] Connecting to Tally XML Gateway to fetch master ledgers...",
        "cyan",
    )
    try:
        tally_ledgers = tally.fetch_master_ledgers()
        company_info = tally.get_company_info()
        log(
            f"✔ Retrieved {len(tally_ledgers)} master ledgers from Tally ({company_info.get('name') or 'Active Company'}).",
            "green",
        )
        tally_online = True
    except Exception as e:
        log(
            f"Notice: Could not connect to Tally XML Gateway ({e}).",
            "yellow",
        )
        if not dry_run and not mock:
            log("Proceeding in offline preview mode with built-in accounting heads.", "dim")
        tally_ledgers = []

    # 2. Extract Document Data
    log(f"\n[2/5] Processing '{resolved_path.name}' with AI Engine...", "cyan")
    try:
        parser = UniversalAIParser()
    except Exception as e:
        log(f"✘ Failed to initialize AI parser: {e}", "bold red")
        return False

    mock_data = None
    if mock_data_path:
        with open(Path(mock_data_path).resolve(), "r", encoding="utf-8") as mf:
            mock_data = json.load(mf)

    try:
        extracted_vouchers = parser.parse_file(
            str(resolved_path),
            mock_data=mock_data,
            max_pdf_pages=max_pdf_pages,
            pdf_password=pdf_password,
            ocr_engine=ocr_engine,
        )
    except Exception as e:
        log(f"✘ Extraction failed: {e}", "bold red")
        return False

    if not extracted_vouchers:
        log("No vouchers found in document.", "yellow")
        return False

    # 3. Match against Tally Masters
    log(
        f"\n[3/5] Matching {len(extracted_vouchers)} voucher(s) against Tally masters...",
        "cyan",
    )
    processed_vouchers = parser.match_ledgers(
        extracted_vouchers, tally_ledgers
    )
    # Ensure chronological statement ordering (oldest first)
    try:
        processed_vouchers.sort(key=lambda v: normalize_date(v.get("date", "")))
    except Exception:
        pass

    # 4. Review Staging
    log(
        "\n--- STAGING: REVIEW TRANSACTIONS FOR APPROVAL ---\n", "bold yellow"
    )
    if HAS_RICH:
        table = Table(title=f"Extracted Records from {resolved_path.name}")
        table.add_column("Date", style="cyan")
        table.add_column("Type", style="magenta")
        table.add_column("Party Ledger", style="bold")
        table.add_column("Line Items Breakdown")
        table.add_column("Balance Check", justify="center")

        for v in processed_vouchers:
            lines = [f"{e['ledger']}: {e['amount']:>10,.2f}" for e in v["entries"]]
            is_balanced = validate_voucher_balance(v)
            bal_str = "[bold green]BALANCED[/bold green]" if is_balanced else "[bold red]UNBALANCED[/bold red]"
            table.add_row(
                str(v["date"]),
                str(v["voucher_type"]),
                str(v["matched_party_ledger"]),
                "\n".join(lines),
                bal_str,
            )
        console.print(table)
    else:
        for idx, v in enumerate(processed_vouchers, 1):
            is_balanced = validate_voucher_balance(v)
            bal_str = "BALANCED" if is_balanced else "UNBALANCED"
            print(
                f"[{idx}] Date: {v['date']} | Type: {v['voucher_type']} | Party: {v['matched_party_ledger']} | {bal_str}"
            )
            for e in v["entries"]:
                print(f"      - {e['ledger']}: {e['amount']:,.2f}")

    # 5. Dry-Run or Approval Check
    if dry_run:
        log("\n[DRY RUN] Document extraction and balance validation complete.", "bold green")
        log("No changes committed to Tally.", "green")
        return True

    # If Tally is not online, handle gracefully
    if not tally_online:
        is_interactive = not auto_approve and sys.stdin.isatty()
        if is_interactive:
            log(f"\n[!] Tally XML Gateway is offline ({host}:{port}).", "yellow")
            prompt = "Would you like to start Mock Tally Server to test full ingestion? [y/N]: "
            start_mock = False
            if HAS_RICH:
                start_mock = Confirm.ask(prompt)
            else:
                start_mock = input(prompt).strip().lower() == "y"

            if start_mock:
                from mock_tally_server import MockTallyServer

                try:
                    mock_server_instance = MockTallyServer(host="127.0.0.1", port=port)
                    mock_server_instance.start()
                    host = "http://127.0.0.1"
                    tally = TallyClient(host=host, port=port, company=company_name)
                    tally_online = True
                    log(f"✔ Mock Tally Server active on {host}:{port}.", "green")
                except Exception as me:
                    log(f"✘ Could not start mock server: {me}", "red")
                    return False
            else:
                log("Dry-run preview complete. Ensure Tally XML Server is running to post vouchers.", "dim")
                return True
        else:
            log(f"\n✘ Cannot commit vouchers: Tally is unreachable at {tally.endpoint}.", "bold red")
            log("Tip: Run with --mock to test against mock server, or --dry-run for offline extraction.", "yellow")
            return False

    if not auto_approve:
        opt_mode = "Optional" if push_as_optional else "Regular"
        prompt = f"\nApprove and commit {len(processed_vouchers)} voucher(s) to Tally as {opt_mode} vouchers?"
        if HAS_RICH:
            if not Confirm.ask(prompt):
                log("Commit cancelled by user.", "yellow")
                return False
        else:
            if input(f"{prompt} (y/N): ").lower() != "y":
                log("Commit cancelled by user.", "yellow")
                return False

    # 6. Pre-flight check: Auto-provision missing ledgers
    log("\n[4/5] Verifying and provisioning missing masters in Tally...", "cyan")
    active_masters = set(tally_ledgers)
    ensure_masters_exist(tally, processed_vouchers, active_masters)

    # 7. Ingest into Tally
    log("\n[5/5] Ingesting approved vouchers into Tally...", "cyan")
    company_year = company_info.get("year")
    success_count = 0
    for idx, v in enumerate(processed_vouchers, 1):
        v_date = v["date"]
        if edu_mode:
            v_date = adjust_edu_mode_date(v_date, target_year=company_year)
        else:
            v_date = normalize_date(v_date)

        v_ref = v.get("reference") or v.get("ref_no") or v.get("chq_no") or f"TXN-{idx:04d}"

        payload = {
            "date": v_date,
            "voucher_type": v["voucher_type"],
            "party_ledger": v["matched_party_ledger"],
            "narration": v["narration"],
            "voucher_number": str(idx),
            "reference": str(v_ref),
            "entries": [
                {"ledger": e["ledger"], "amount": e["amount"]}
                for e in v["entries"]
            ],
        }
        res = tally.post_voucher(payload, is_optional=push_as_optional)

        # Auto-fallback: If date was rejected by Tally (Educational Mode or Out of Range)
        if res["status"] != "SUCCESS":
            err_msg = res.get("message", "").lower()
            if any(k in err_msg for k in ["date", "educational", "bounds", "out of range", "range"]):
                fallback_year = company_year
                edu_date = adjust_edu_mode_date(v_date, target_year=fallback_year)
                if edu_date != v_date:
                    log(
                        f"[*] Date {v_date} rejected by Tally ({res['message']}). Retrying with adjusted date ({edu_date})...",
                        "yellow",
                    )
                    payload["date"] = edu_date
                    retry_res = tally.post_voucher(payload, is_optional=push_as_optional)
                    if retry_res["status"] == "SUCCESS":
                        res = retry_res
                        v_date = edu_date

        if res["status"] == "SUCCESS":
            success_count += 1
            log(
                f"✔ Ingested: {v['matched_party_ledger']} on {v_date}",
                "green",
            )
        else:
            log(
                f"✘ Failed to post voucher for {v['matched_party_ledger']}: {res['message']}",
                "red",
            )
            if not edu_mode and any(
                k in res["message"].lower() for k in ["date", "educational", "bounds", "range"]
            ):
                log(
                    "  [Tip] Tally Educational Mode only permits voucher dates on the 1st, 2nd, or 31st within the financial year.\n"
                    "        Add '--edu-mode' to automatically adjust dates to the active company period.",
                    "yellow",
                )

    log(
        f"\nIngestion Complete: {success_count}/{len(processed_vouchers)} vouchers posted to Tally.",
        "bold green" if success_count > 0 else "bold red",
    )
    if mock_server_instance:
        mock_server_instance.stop()
    return success_count > 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Tally AI Ingestion Bridge: Extract accounting transactions and commit to Tally"
    )
    parser.add_argument("--file", required=True, help="Input document path (Excel, CSV, PDF, Image, TXT)")
    parser.add_argument("--company", default=None, help="Target Tally company name")
    parser.add_argument("--host", default="http://localhost", help="Tally host URL (default: http://localhost)")
    parser.add_argument("--port", type=int, default=9000, help="Tally port (default: 9000)")
    parser.add_argument("--direct-commit", action="store_true", help="Post as regular vouchers instead of optional vouchers")
    parser.add_argument("--auto-approve", action="store_true", help="Auto-approve without interactive prompt")
    parser.add_argument("--mock", action="store_true", help="Run with built-in Mock Tally server for testing without live Tally")
    parser.add_argument("--dry-run", action="store_true", help="Extract and review vouchers without posting to Tally")
    parser.add_argument("--edu-mode", action="store_true", help="Snap voucher dates to 1st of month for Tally Educational Mode compatibility")
    parser.add_argument("--mock-data", help="Path to JSON mock data file for offline testing")
    parser.add_argument("--max-pdf-pages", type=int, default=150, help="Maximum number of PDF pages to process (default: 150)")
    parser.add_argument("--pdf-password", default=None, help="Password for encrypted/protected PDF bank statements")
    parser.add_argument("--ocr-engine", choices=["auto", "baidu", "llm"], default="auto", help="OCR engine: 'baidu' (100%% offline PP-OCRv4), 'llm' (cloud multimodal), or 'auto'")
    parser.add_argument("--use-baidu", action="store_true", help="Process directly with offline Baidu PP-OCRv4 engine")
    args = parser.parse_args()

    chosen_engine = "baidu" if args.use_baidu else args.ocr_engine

    success = run_pipeline(
        file_path=args.file,
        company_name=args.company,
        host=args.host,
        port=args.port,
        push_as_optional=not args.direct_commit,
        auto_approve=args.auto_approve,
        mock=args.mock,
        dry_run=args.dry_run,
        edu_mode=args.edu_mode,
        mock_data_path=args.mock_data,
        max_pdf_pages=args.max_pdf_pages,
        pdf_password=args.pdf_password,
        ocr_engine=chosen_engine,
    )
    sys.exit(0 if success else 1)
