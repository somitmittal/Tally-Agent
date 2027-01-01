"""Run isolated accounting HTTP checks. --post-to-test writes to local Test ONLY."""
import argparse
import base64
from io import BytesIO
import json
import os
import re
import secrets
import sys
import tempfile
import threading
from collections import Counter
from decimal import Decimal
from http.server import ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import requests
from openpyxl import load_workbook


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def live(post, verify_tag=None):
    from live_tally_ca_audit import query_ledger_details, query_vouchers
    from tally_client import TallyClient

    client = TallyClient(host="http://127.0.0.1", company="Test")
    check(client.is_connected(timeout=3), "TallyPrime is unavailable on 127.0.0.1:9000")
    info = client.get_company_info()
    check(info["name"] == "Test" and info["books_from"] == "20260401",
          "Need the open educational Test company with books from April 2026")
    status = post("company/select", company="Test")["data"]
    check(status["company"] == "Test" and not status["is_demo"], "Wrong company or demo")
    before = query_vouchers(client)
    masters = query_ledger_details(client)
    check("Cash" in masters, "Could not read Test ledger masters")
    tag = verify_tag if verify_tag is not None else "CA" + secrets.token_hex(4).upper()
    check(re.fullmatch(r"CA[0-9A-F]{8}", tag), "Invalid audit tag")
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
    if verify_tag is None:
        check(not any(ledger(name) in masters for name in groups), "Test ledger already exists")
        for name, parent in groups.items():
            post("create_ledger", name=ledger(name), parent_group=parent)
    after_masters = query_ledger_details(client)
    for name, parent in groups.items():
        check(after_masters.get(ledger(name), {}).get("parent") == parent, f"Wrong group for {name}")
    print("Verified", len(groups), "tagged ledger groups", flush=True)

    def push(rows, optional=False):
        return post("push", company_name="Test", vouchers=rows, is_optional=optional,
                    auto_create_masters=False, edu_mode=True)

    if verify_tag is None:
        regular = push(vouchers[:-1])
        check(regular["success_count"] == len(vouchers)-1, regular["results"])
        check(push(vouchers[-1:], True)["success_count"] == 1, "Optional failed")
        retry = push(vouchers[:1])
        check(retry["results"][0].get("already_posted"), "Retry failed duplicate gate")
    actual = query_vouchers(client)
    tagged = [v for v in actual if v["narration"].startswith(tag)]
    print("Read back", len(tagged), "tagged entries", flush=True)
    check(len(tagged) == len(vouchers), "Unexpected tagged voucher count")
    if verify_tag is None:
        check(len(vouchers) == len(actual)-len(before), "Unexpected Day Book delta")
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
    # Check the separate Day Book path used for reported figures.
    client.fetch_master_ledgers()
    booked = [v for v in client.fetch_vouchers(limit=None, strict=True)
              if v["narration"].startswith(tag)]
    check(len(booked) == 11, "Expected only the 11 regular vouchers in MIS")
    from mis_analytics import compute_mis_analytics
    kpis = compute_mis_analytics(booked)["kpis"]
    check(kpis["total_inflow"] == kpis["total_outflow"] == 10.25
          and kpis["receivables_total"] == kpis["payables_total"] == 0, kpis)
    print("PASS Day Book and MIS", kpis)
    final = query_ledger_details(client)
    check(all(final[ledger(k)]["closing_balance"] == 0 for k in groups), "Nonzero test balance")
    print(f"PASS {tag} • 11 regular, 1 optional, no duplicates, zero net ledger balances")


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
            if path == "export/excel" and r.ok:
                return load_workbook(BytesIO(r.content))
            data = r.json()
            check(r.ok and data.get("success", True), (path, r.status_code, data.get("error"), data.get("results")))
            return data

        try:
            creds = dict(email="ca-e2e@example.com", password=secrets.token_hex(16))
            post("platform/signup", **creds)
            post("auth/email/login", **creds)
            if args.post_to_test or args.verify_test is not None:
                live(post, args.verify_test)
            else:
                desks(post)
        finally:
            server.shutdown()


def desks(post):
    from ecosystem_phase2 import DEMO_FILES

    as_of = "2026-12-23"
    samples = ROOT / "sample_data"
    client = "Sharma Traders (Demo)"

    def encoded(name):
        return base64.b64encode((samples / "phase2" / name).read_bytes()).decode()

    gate = json.loads((samples / "intake_gate_demo.json").read_text())
    for variant, blocked in [(gate, True), (gate["clean_bundle"], False)]:
        args = dict(profile=gate["profile"], documents=variant["documents"], vouchers=variant["vouchers"])
        report = post("intake/evaluate", **args)
        check(bool(report["summary"]["errors"]) == blocked, report["summary"])
    post("intake/accept", **args)
    check(post("intake/evaluate", **args)["summary"]["errors"], "Repeated intake went undetected")

    for kind, name, company, direction in DEMO_FILES:
        upload = dict(kind=kind, filename=name, file_data=encoded(name),
                      client=company, direction=direction, as_of=as_of)
        preview = post("phase2/import/preview", **upload)
        check(preview["summary"]["accepted"] > 0, name)
        post("phase2/import/commit", **upload)
        check(post("phase2/import/commit", **upload)["import"]["added"] == 0, name)
    queue = post("phase2/queue", as_of=as_of)
    check(queue["summary"]["total_at_stake"] == 3105500, queue["summary"])
    item = next(i for i in queue["items"] if i["counterparty"] == "BigRetail Ltd"
                and i["source"] == "receivable")
    post("phase2/timeline/add", event=dict(item_id=item["id"], event_type="promise",
         event_date="2026-12-05", promise_date="2026-12-15", amount_promised=500000,
         current_status="chasing"))
    due = post("phase2/followups", as_of=as_of)["followups"]
    check(any(row["item_id"] == item["id"] for row in due), "Missing follow-up")
    for what in ("queue", "contacts", "timeline", "followups"):
        check(post("phase2/export", what=what, as_of=as_of)["csv"].strip(), what)
    print("PASS intake, duplicate checks, nine imports, contacts, collections and CSV exports")

    purchase = dict(voucher_type="Purchase", date="20260401", reference="QA-1",
                    narration="Professional fees", party_ledger="Consultant",
                    entries=[dict(ledger="Professional fees", amount=-100000),
                             dict(ledger="Consultant", amount=100000)])
    check(post("tds/detect", vouchers=[purchase])["count"] == 1, "Missing TDS candidate")
    split = post("tds/apply", voucher=purchase, section_code="194J_PROF", custom_rate=10)["voucher"]
    check(split["tds_applied"]["amount"] == 10000, "Unexpected split")
    check(post("validate", vouchers=[split])["all_balanced"], "Unbalanced TDS")
    check(post("tds/detect", vouchers=[split])["count"] == 0, "Duplicate TDS")
    post("gst/audit", vouchers=[purchase])
    check(post("eway/check", vouchers=[purchase])["items"], "Missing e-way review")
    check(post("eway/json", voucher=purchase)["eway_json"], "Empty e-way JSON")
    check(post("mis/analytics", vouchers=[split], include_tally=False)["sources"]["staged_count"] == 1,
          "MIS source count")
    book = post("export/excel", vouchers=[split])
    check(book.active.max_row >= 3, "Empty voucher workbook")
    recon = post("gst/reconcile", gstr2b_data=encoded("gstr2b_sharma.json"),
                 gstr2b_filename="gstr2b.json", books_filename="books.csv",
                 books_data=encoded("purchase_register_sharma.csv"))
    check(recon["summary"]["gstr2b_count"] and recon["summary"]["books_count"], recon["summary"])
    exported = post("gst/reconcile/export", rows=recon["rows"])
    book = load_workbook(BytesIO(base64.b64decode(exported["file_data"])))
    check(book.active.max_row == 1 + len(recon["rows"]), "Reconciliation workbook mismatch")
    print("PASS TDS, GST audit, e-way draft, MIS, GSTR-2B reconciliation and Excel exports")

    for n in range(3, 7):
        path = f"phase{n}/"
        data = json.loads(next((samples / f"phase{n}").glob("*demo.json")).read_text())
        post(path+"import/preview", dataset=data)
        result = post(path+"import/commit", dataset=data, as_of=as_of)
        saved = post(path+"workspaces")["workspaces"]
        check(len(saved) == len(result["workspaces"]) > 0, path+"workspace count")
        scope = dict(client=client, fy="2026-27")
        if n == 3:
            scope = dict(client=client, period="2026-11")
            check(post(path+"import/commit", dataset=data)["import"]["added"] == 0, "Duplicate ITC")
            decision = post(path+"decision/record", decision=dict(
                **scope, entry_id="sharma-ims-pending", decision="pending",
                note="goods in transit", decided_by="QA reviewer"))
            check(decision["decision"]["ims_action_to_take"] == "pending", "IMS decision")
        elif n == 4:
            ws = post(path+"workspace", **scope, as_of=as_of)["workspaces"][0]
            row = next(r for r in ws["receivables"] if r["deductor"] == "BigRetail Ltd")
            post(path+"action", action=dict(**scope, kind="correction", id=row["id"],
                 status="filed_by_deductor", follow_up_due="2027-01-15"))
        elif n == 5:
            post(path+"action", action=dict(**scope, type="pbc_status",
                 item="Gratuity actuarial report", status="requested"))
        else:
            scope = dict(client=saved[0]["client"], fy=saved[0]["fy"], iec=saved[0]["iec"])
            post(path+"action", action=dict(**scope, type="checklist", key="iec_updated", done=True))
        response = post(path+"workspace", **scope, as_of=as_of)
        reviewed = response.get("workspaces", [response])
        check(len(reviewed) == 1 and reviewed[0]["client"] == scope["client"], path+"scope")
        if n == 4:
            check(any(r["lifecycle"] == "correction_filed_by_deductor" for r in reviewed[0]["receivables"]),
                  "TDS correction not persisted")
        pack = post(path+"export", **scope, as_of=as_of, **({"what": "json"} if n < 5 else {}))
        check(pack.get("json") or pack.get("content"), path+"empty export")
        print("PASS", path, "review, persistence and export", pack["filename"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-test", metavar="TAG", help="Read an existing tagged Test run without writing to Tally")
    mode.add_argument("--post-to-test", action="store_true", help="Persist tagged masters and vouchers in Test")
    with tempfile.TemporaryDirectory() as temp:
        run(parser.parse_args(), temp)
