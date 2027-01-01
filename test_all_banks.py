#!/usr/bin/env python3
"""
Comprehensive Automated Test Suite: Bank Statement Ingestion for All Major Indian Banks
Tests CSV, Excel, Image across SBI, HDFC, ICICI, Axis, Kotak, PNB, and Bank of Baroda.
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

from pathlib import Path
from rich.console import Console
from rich.table import Table

from pipeline import run_pipeline, validate_voucher_balance
from ai_parser import UniversalAIParser
from mock_tally_server import MockTallyServer

console = Console()

TEST_CASES = [
    {
        "bank": "State Bank of India (SBI)",
        "file": "sample_data/sbi_statement.csv",
        "format": "CSV (NetBanking Metadata Header)",
        "expected_vouchers": 8,
    },
    {
        "bank": "HDFC Bank",
        "file": "sample_data/hdfc_statement.xlsx",
        "format": "Excel (.xlsx NetBanking)",
        "expected_vouchers": 5,
    },
    {
        "bank": "ICICI Bank",
        "file": "sample_data/icici_statement.xlsx",
        "format": "Excel (.xlsx Detailed Remarks)",
        "expected_vouchers": 4,
    },
    {
        "bank": "Axis Bank",
        "file": "sample_data/axis_statement.csv",
        "format": "CSV (DR/CR Split)",
        "expected_vouchers": 4,
    },
    {
        "bank": "Kotak Mahindra Bank",
        "file": "sample_data/kotak_statement.csv",
        "format": "CSV (Single Amount + Dr/Cr Suffix)",
        "expected_vouchers": 4,
    },
    {
        "bank": "Punjab National Bank (PNB)",
        "file": "sample_data/pnb_statement.csv",
        "format": "CSV (Retail Banking)",
        "expected_vouchers": 3,
    },
    {
        "bank": "Bank of Baroda (BOB)",
        "file": "sample_data/bob_statement.csv",
        "format": "CSV (Passbook Export)",
        "expected_vouchers": 3,
    },
    {
        "bank": "HDFC Bank (Passbook / Scan)",
        "file": "sample_data/hdfc_bank_statement.png",
        "format": "Image (PNG / Scanned Statement)",
        "expected_vouchers": 24,
    },
]

def run_tests():
    console.print("\n[bold cyan]====================================================================[/bold cyan]")
    console.print("[bold cyan] RUNNING COMPREHENSIVE TEST SUITE FOR ALL MAJOR INDIAN BANKS [/bold cyan]")
    console.print("[bold cyan]====================================================================[/bold cyan]\n")

    # Start mock Tally server on a test port
    mock_port = 9005
    mock_server = MockTallyServer(host="127.0.0.1", port=mock_port)
    mock_server.start()

    parser = UniversalAIParser()
    results = []

    for tc in TEST_CASES:
        bank = tc["bank"]
        file_path = tc["file"]
        fmt = tc["format"]
        exp_count = tc["expected_vouchers"]

        console.print(f"Testing [bold]{bank}[/bold] ({fmt})...", style="dim")
        try:
            # 1. Extraction test
            vouchers = parser.parse_file(file_path, ocr_engine="local")
            actual_count = len(vouchers)
            all_balanced = all(validate_voucher_balance(v) for v in vouchers)

            # 2. Pipeline ingestion test (against mock server)
            success = run_pipeline(
                file_path=file_path,
                host="http://127.0.0.1",
                port=mock_port,
                auto_approve=True,
                ocr_engine="local",
                edu_mode=True,
            )

            matches = actual_count == exp_count
            if file_path.endswith(".png"):
                # Signed movements and transaction dates transcribed from the scan.
                expected = [(404, 15000), (404, -9608), (404, 37300), (504, -10475),
                            (604, -10286.72), (704, 39700), (704, -30000), (704, -30000),
                            (704, -1700), (2004, 9500), (2804, -3020), (2904, 70000),
                            (2904, -59687), (305, 36958), (405, -9608), (405, 9700),
                            (405, -35436.20), (505, -10475), (705, -2500), (1405, -1500),
                            (1905, -1000), (2405, -2000), (2605, 8500), (2705, -6234)]
                actual = [(int(v["date"][6:] + v["date"][4:6]),
                           abs(v["entries"][0]["amount"]) * (1 if v["voucher_type"] == "Receipt" else -1))
                          for v in vouchers]
                matches = actual == expected and all(v["date"].startswith("2016") for v in vouchers)
            status = "PASS" if (matches and all_balanced and success) else "FAIL"
            results.append({
                "bank": bank,
                "format": fmt,
                "count": actual_count,
                "balanced": "100% Balanced" if all_balanced else "UNBALANCED",
                "status": status,
            })
        except Exception as e:
            results.append({
                "bank": bank,
                "format": fmt,
                "count": 0,
                "balanced": "Error",
                "status": f"FAIL ({e})",
            })

    mock_server.stop()

    table = Table(title="Indian Bank Statements: Comprehensive Test Matrix")
    table.add_column("Bank / Institution", style="bold")
    table.add_column("File Format / Rail", style="cyan")
    table.add_column("Extracted Vouchers", justify="center")
    table.add_column("Double-Entry Balance", justify="center")
    table.add_column("Tally Ingestion", justify="center")

    for r in results:
        status_style = "[bold green]PASS[/bold green]" if "PASS" in r["status"] else f"[bold red]{r['status']}[/bold red]"
        table.add_row(
            r["bank"],
            r["format"],
            str(r["count"]),
            f"[green]{r['balanced']}[/green]" if "Balanced" in r["balanced"] else f"[red]{r['balanced']}[/red]",
            status_style,
        )

    console.print(table)
    all_passed = all("PASS" in r["status"] for r in results)
    console.print(
        f"\n[bold green]✔ All {len(results)} bank formats verified and passed![/bold green]"
        if all_passed
        else "\n[bold red]✘ Some bank tests failed.[/bold red]"
    )
    return all_passed

if __name__ == "__main__":
    passed = run_tests()
    sys.exit(0 if passed else 1)
