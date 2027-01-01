"""Run isolated accounting HTTP checks. --post-to-test writes to local Test ONLY."""
import argparse
import json
import os
import secrets
import sys
import tempfile
import threading
from collections import Counter
from decimal import Decimal
from http.server import ThreadingHTTPServer
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def live(post):
    from live_tally_ca_audit import query_ledger_details, query_vouchers
    from tally_client import TallyClient

    client = TallyClient(host="http://127.0.0.1", company="Test")
    info = client.get_company_info()
    check(info["name"] == "Test" and info["books_from"] == "20260401",
          "Need the open educational Test company with books from April 2026")
    status = post("company/select", company="Test")["data"]
    check(status["company"] == "Test" and not status["is_demo"], "Wrong company or demo")
    before = query_vouchers(client)
    masters = query_ledger_details(client)
    check("Cash" in masters, "Could not read Test ledger masters")
    tag = "CA" + secrets.token_hex(4).upper()
    print("Live Test run", tag, "starting vouchers", len(before), flush=True)
    groups = {"Customer": "Sundry Debtors", "Supplier": "Sundry Creditors",
              "Sales": "Sales Accounts", "Purchase": "Purchase Accounts",
              "Bank": "Bank Accounts", "Expense": "Indirect Expenses",
              "CGST": "Duties & Taxes", "SGST": "Duties & Taxes",
              "IGST": "Duties & Taxes", "TDS": "Duties & Taxes"}

    def ledger(name):
        return f"{tag} {name}"

    vouchers = []

    def add(kind, party, **lines):
        ref = f"{tag}-{len(vouchers)+1:02}"
        vouchers.append(dict(date="20260401", voucher_type=kind, reference=ref,
                             party_ledger=ledger(party), narration=f"{ref} {kind} A&B <QA>",
                             entries=[dict(ledger=ledger(k), amount=v) for k, v in lines.items()]))

    add("Sales", "Customer", Customer=-118, Sales=100, CGST=9, SGST=9)
    add("Credit Note", "Customer", Customer=118, Sales=-100, CGST=-9, SGST=-9)
    add("Purchase", "Supplier", Supplier=59, Purchase=-50, IGST=-9)
    add("Debit Note", "Supplier", Supplier=-59, Purchase=50, IGST=9)
    add("Receipt", "Customer", Bank=-10.25, Customer=10.25)
    add("Payment", "Supplier", Bank=10.25, Supplier=-10.25)
    add("Journal", "Supplier", Customer=-10.25, Supplier=10.25)
    add("Journal", "Supplier", Expense=-10, TDS=1, Supplier=9)
    add("Journal", "Supplier", Expense=10, TDS=-1, Supplier=-9)
    # Use a dedicated cash ledger, leaving the system Cash ledger untouched.
    groups["Till"] = "Cash-in-Hand"
    add("Contra", "Bank", Till=-5, Bank=5)
    add("Contra", "Bank", Till=5, Bank=-5)
    add("Payment", "Expense", Expense=-2.35, Bank=2.35)
    validation = post("validate", vouchers=vouchers)
    check(validation["all_balanced"] and validation["total_debit"] == validation["total_credit"],
          "Validation mismatch")
    for name, parent in groups.items():
        check(ledger(name) not in masters, "Test ledger already exists")
        post("create_ledger", name=ledger(name), parent_group=parent)
    after_masters = query_ledger_details(client)
    for name, parent in groups.items():
        check(after_masters.get(ledger(name), {}).get("parent") == parent, f"Wrong group for {name}")
    print("Verified", len(groups), "tagged ledger groups", flush=True)

    def push(rows, optional=False):
        return post("push", company_name="Test", vouchers=rows, is_optional=optional,
                    auto_create_masters=False, edu_mode=True)

    regular = push(vouchers[:-1])
    check(regular["success_count"] == len(vouchers)-1, regular["results"])
    check(push(vouchers[-1:], True)["success_count"] == 1, "Optional failed")
    retry = push(vouchers[:1])
    check(retry["results"][0].get("already_posted"), "Retry failed duplicate gate")
    actual = query_vouchers(client)
    tagged = [v for v in actual if v["narration"].startswith(tag)]
    print("Read back", len(tagged), "tagged entries", flush=True)
    check(len(tagged) == len(vouchers) == len(actual)-len(before), "Unexpected Day Book delta")
    for i, expected in enumerate(vouchers):
        matches = [v for v in tagged if v["narration"] == expected["narration"]]
        check(len(matches) == 1, f"Narration mismatch {expected['reference']}")
        row = matches[0]
        for key in ("date", "voucher_type", "reference"):
            check(row[key] == expected[key], (key, row[key], expected[key]))
        check(row["is_optional"].lower() == ("yes" if i == len(vouchers)-1 else "no"), row)
        def legs(v):
            return Counter((e["ledger"], Decimal(str(e["amount"]))) for e in v["entries"])
        check(legs(row) == legs(expected), (row, expected))
    final = query_ledger_details(client)
    check(all(final[ledger(k)]["closing_balance"] == 0 for k in groups), "Nonzero test balance")
    print(f"PASS {tag} • 11 regular, 1 optional, duplicate suppressed, zero net ledger balances")


def run(args, tmp):
    os.environ.update(TALLYBRIDGE_LOCAL="1", TALLYBRIDGE_HOSTED="0",
                      PLATFORM_MAIL_MODE="none", PLATFORM_DB_PATH=tmp+"/platform.db",
                      PLATFORM_SETTINGS_PATH=tmp+"/settings.json",
                      TALLYBRIDGE_WORKSPACES_DIR=tmp+"/workspaces",
                      PLATFORM_ADMIN_TOKEN=secrets.token_hex(24),
                      PLATFORM_JOB_SIGNING_SECRET=secrets.token_hex(24))
    from web.server import TallyApiHandler
    with ThreadingHTTPServer(("127.0.0.1", 0), TallyApiHandler) as server, requests.Session() as session:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}/api/"
        session.trust_env = False

        def post(path, **body):
            r = session.post(base + path, json=body, timeout=120)
            data = r.json()
            check(r.ok and data.get("success", True), (path, r.status_code, data.get("error"), data.get("results")))
            return data

        try:
            creds = dict(email="ca-e2e@example.com", password=secrets.token_hex(16))
            post("platform/signup", **creds)
            post("auth/email/login", **creds)
            if args.post_to_test:
                live(post)
            else:
                desks(post)
        finally:
            server.shutdown()


def desks(post):
    as_of = "2026-12-23"
    for n in range(3, 7):
        path = f"phase{n}/"
        fixture = next((ROOT/"sample_data"/f"phase{n}").glob("*demo.json"))
        data = json.loads(fixture.read_text())
        print(n, list(data)[:10], flush=True)
        post(path+"import/preview", dataset=data)
        result = post(path+"import/commit", dataset=data, as_of=as_of)
        print(n, list(result), flush=True)
        saved = post(path+"workspaces")
        print(n, str(saved)[:230], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--post-to-test", action="store_true", help="Persist tagged masters and vouchers in Test")
    with tempfile.TemporaryDirectory() as temp:
        run(parser.parse_args(), temp)
