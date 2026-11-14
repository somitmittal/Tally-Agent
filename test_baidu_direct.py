#!/usr/bin/env python3
"""
Direct Baidu PP-OCRv4 Test & Inspection Tool
Runs Baidu PP-OCRv4 directly on any financial image or bank statement with zero cloud API calls.

Usage:
    python test_baidu_direct.py [path_to_image]
Example:
    python test_baidu_direct.py sample_data/hdfc_bank_statement.png
"""

import sys
import time
from pathlib import Path

# Add current workspace to path
WORKSPACE_ROOT = Path(__file__).resolve().parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from ai_parser import UniversalAIParser
from mock_tally_server import _mock_masters

def main():
    if len(sys.argv) > 1:
        target_path = Path(sys.argv[1]).resolve()
    else:
        target_path = WORKSPACE_ROOT / "sample_data" / "hdfc_bank_statement.png"

    if not target_path.is_file():
        print(f"Error: File not found: {target_path}")
        sys.exit(1)

    print("=" * 68)
    print(f"⚡ DIRECT BAIDU PP-OCRv4 INFERENCE RUNNER")
    print(f"Target: {target_path.name} ({target_path.stat().st_size / 1024:.1f} KB)")
    print(f"Mode: 100% Offline Local Execution (Zero Cloud / No Network)")
    print("=" * 68)

    parser = UniversalAIParser()
    t0 = time.time()
    
    # Run directly with Baidu OCR
    vouchers = parser.parse_file(str(target_path), ocr_engine="baidu")
    elapsed = time.time() - t0

    print(f"\n✔ Completed in {elapsed*1000:.1f} ms ({elapsed:.2f}s) on local CPU!")
    print(f"✔ Extracted {len(vouchers)} Double-Entry Vouchers\n")

    # Match against Tally Masters
    matched = UniversalAIParser.match_ledgers(vouchers, list(_mock_masters))

    total_dr = sum(v.get("total_debit", sum(abs(e["amount"]) for e in v["entries"] if e["amount"] < 0)) for v in matched)
    total_cr = sum(v.get("total_credit", sum(e["amount"] for e in v["entries"] if e["amount"] > 0)) for v in matched)
    all_balanced = all(abs(sum(e["amount"] for e in v["entries"])) < 0.05 for v in matched)

    print("-" * 68)
    print(f"AUDIT SUMMARY:")
    print(f"Total Debits:  ₹{total_dr:,.2f}")
    print(f"Total Credits: ₹{total_cr:,.2f}")
    print(f"Equation:      {'✔ 100% BALANCED (Dr == Cr)' if all_balanced else '✘ UNBALANCED'}")
    print("-" * 68)

    print("\nEXTRACTED VOUCHER RECORDS:")
    for idx, v in enumerate(matched, 1):
        lines = [f"{e['ledger']}: {e['amount']:>10,.2f}" for e in v["entries"]]
        bal_str = "BALANCED" if abs(sum(e["amount"] for e in v["entries"])) < 0.05 else "DIFF!"
        print(f"[{idx:02d}] {v['date']} | {v['voucher_type']:<7} | Party: {v['matched_party_ledger']:<22} | {bal_str}")
        print(f"     Narration: {v.get('narration', '')}")
        for entry in v["entries"]:
            dr_cr = "Dr" if entry["amount"] < 0 else "Cr"
            print(f"     -> {dr_cr} {entry['ledger']:<25} : ₹{abs(entry['amount']):>10,.2f}")
        print()

if __name__ == "__main__":
    main()
