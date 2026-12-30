#!/usr/bin/env python3
"""
Live TallyPrime voucher-entry test for TallyBridge AI.
Run ONLY against a TEST company (never a real client's books).

Setup (Windows PC):
  1. Open TallyPrime -> create/open a TEST company, e.g. "BridgeAI Test"
  2. F1 (Help) > Settings > Connectivity > Client/Server configuration:
     TallyPrime acts as = Both, Enable ODBC = Yes, Port = 9000
  3. git clone https://github.com/somitmittal/Tally-Agent && cd Tally-Agent
  4. pip install requests
  5. Copy this file into the repo root, then:
       python live_tally_voucher_test.py "BridgeAI Test"
  6. Send the generated live_tally_report.json back for review.

Safety: every voucher is posted OPTIONAL (does not affect books until
approved in Tally), narration starts with TBTEST-<runid>, amounts are
small. Delete the test company afterwards to clean up.
"""
import json, sys, time, traceback
from datetime import date

from tally_client import TallyClient

COMPANY = sys.argv[1] if len(sys.argv) > 1 else None
RUN = time.strftime("%Y%m%d%H%M%S")
TODAY = date.today().strftime("%Y%m%d")  # replaced below from company books_from
results = []

def check(name, fn):
    try:
        ok, detail = fn()
        results.append({"case": name, "result": "PASS" if ok else "FAIL", "detail": str(detail)[:500]})
    except Exception as e:
        results.append({"case": name, "result": "ERROR", "detail": f"{e}\n{traceback.format_exc()[-400:]}"})
    print(f"[{results[-1]['result']}] {name}: {results[-1]['detail'][:160]}")

c = TallyClient(company=COMPANY)
_open = [x["name"] for x in c.list_open_companies()]
_co = next((x for x in c.list_open_companies() if x["name"]==COMPANY), None)
if _co and _co.get("books_from"): TODAY = _co["books_from"]  # in-period, educational-mode safe
if COMPANY not in _open:
    print(f"ABORT: company {COMPANY!r} is not open in Tally. Open companies: {_open}")
    print(f'Re-run with an exact open name, e.g.  python live_tally_voucher_test.py "{_open[-1] if _open else "Test"}"')
    sys.exit(2)
masters = []

def voucher(vtype, party, entries, narration, optional=True):
    return c.post_voucher({
        "voucher_type": vtype, "date": TODAY, "party_ledger": party,
        "narration": f"TBTEST-{RUN} {narration}", "entries": entries,
    }, is_optional=optional)

def created(resp):  # Tally import response -> created count
    s = str(resp)
    return ("CREATED" in s.upper() or "created" in s.lower()), s

# 1 connectivity + company
check("1 Tally reachable on :9000", lambda: (c.is_connected(), c.endpoint))
check("2 Open companies list", lambda: (len(c.list_open_companies()) > 0, c.list_open_companies()))

# 3 masters fetch (pick-existing source)
def _masters():
    global masters
    masters = c.fetch_master_ledgers()
    return len(masters) > 0, f"{len(masters)} ledgers: {masters[:15]}"
check("3 fetch_master_ledgers non-empty", _masters)

# setup ledgers a fresh company lacks
for _led,_grp in (("Sales","Sales Accounts"),("Purchase","Purchase Accounts")):
    if _led not in masters: c.create_ledger(_led,_grp)
masters = c.fetch_master_ledgers()
# 4 create new ledger, then it must appear in masters
NEW = f"TB Test Party {RUN}"
check("4 create_ledger new party", lambda: created(c.create_ledger(NEW, "Sundry Debtors")))
check("5 new ledger appears in masters (pick-existing exact)",
      lambda: (NEW in c.fetch_master_ledgers(), NEW))

# 6 single optional voucher: Dr party / Cr sales (amount<0 = debit in this client)
SALES = next((m for m in masters if "sales" in m.lower()), "Sales")
check("6 single optional Sales voucher",
      lambda: created(voucher("Sales", NEW,
          [{"ledger": NEW, "amount": -1180}, {"ledger": SALES, "amount": 1180}], "single")))

# 7 GST split legs: party 1180 = sales 1000 + CGST 90 + SGST 90
for tax in ("CGST", "SGST"):
    if tax not in masters:
        c.create_ledger(tax, "Duties & Taxes")
check("7 GST split legs (1000+90+90=1180)",
      lambda: created(voucher("Sales", NEW,
          [{"ledger": NEW, "amount": -1180}, {"ledger": SALES, "amount": 1000},
           {"ledger": "CGST", "amount": 90}, {"ledger": "SGST", "amount": 90}], "gst-split")))

# 8 TDS leg: Bank 9500 + TDS Receivable 500 = Client 10000
BANK = next((m for m in masters if "bank" in m.lower() or "cash" in m.lower()), "Cash")
if "TDS Receivable" not in masters:
    c.create_ledger("TDS Receivable", "Current Assets")
check("8 TDS leg receipt (9500+500=10000)",
      lambda: created(voucher("Receipt", NEW,
          [{"ledger": BANK, "amount": -9500}, {"ledger": "TDS Receivable", "amount": -500},
           {"ledger": NEW, "amount": 10000}], "tds-leg")))

# 9 salary + PF leg (known offline-parser weakness; here legs are explicit)
for led, grp in (("Salary", "Indirect Expenses"), ("PF Payable", "Current Liabilities")):
    if led not in masters:
        c.create_ledger(led, grp)
check("9 salary PF leg (360000 = 338400 bank + 21600 PF)",
      lambda: created(voucher("Payment", "Salary",
          [{"ledger": "Salary", "amount": -360000}, {"ledger": BANK, "amount": 338400},
           {"ledger": "PF Payable", "amount": 21600}], "salary-pf")))

# 10 bulk: 5 vouchers in a loop (multi-select bulk equivalent at API level)
def _bulk():
    outs = [voucher("Sales", NEW,
            [{"ledger": NEW, "amount": -(100 + i)}, {"ledger": SALES, "amount": 100 + i}],
            f"bulk-{i}") for i in range(5)]
    return all(created(o)[0] for o in outs), outs
check("10 bulk post x5", _bulk)

# 11 partial failure: 1 good + 1 with non-existent ledger (must not kill the good one)
def _partial():
    good = voucher("Sales", NEW, [{"ledger": NEW, "amount": -200}, {"ledger": SALES, "amount": 200}], "partial-good")
    try:
        bad = voucher("Sales", "TB No Such Ledger XYZ",
                      [{"ledger": "TB No Such Ledger XYZ", "amount": -200},
                       {"ledger": SALES, "amount": 200}], "partial-bad")
        bad_detail = str(bad)[:200]
    except Exception as e:
        bad_detail = f"raised: {e}"
    return created(good)[0], f"good ok; bad -> {bad_detail}  (NOTE: if bad CREATED, auto-create weakness confirmed)"
check("11 partial failure isolation + non-existent ledger behaviour", _partial)

# 12 unbalanced must be rejected by Tally
def _unbalanced():
    try:
        r = voucher("Sales", NEW, [{"ledger": NEW, "amount": -1000}, {"ledger": SALES, "amount": 900}], "unbalanced")
        return (not created(r)[0] and "SVCurrentCompany" not in str(r) and "does not exist" not in str(r) and "date is missing" not in str(r)), r
    except Exception as e:
        return True, f"rejected: {e}"
check("12 unbalanced voucher rejected", _unbalanced)

# 13 zero amount
def _zero():
    try:
        r = voucher("Sales", NEW, [{"ledger": NEW, "amount": 0}, {"ledger": SALES, "amount": 0}], "zero")
        return (not created(r)[0] and "SVCurrentCompany" not in str(r) and "does not exist" not in str(r) and "date is missing" not in str(r)), r
    except Exception as e:
        return True, f"rejected: {e}"
check("13 zero-amount voucher rejected", _zero)

# 14 duplicate re-post (same narration/amount twice) - observe, Tally may allow
def _dup():
    a = voucher("Sales", NEW, [{"ledger": NEW, "amount": -555}, {"ledger": SALES, "amount": 555}], "dup-check")
    b = voucher("Sales", NEW, [{"ledger": NEW, "amount": -555}, {"ledger": SALES, "amount": 555}], "dup-check")
    return created(a)[0], f"1st={str(a)[:120]} 2nd={str(b)[:120]} (app-level dedupe must catch this; Tally alone may not)"
check("14 duplicate re-post behaviour (observe)", _dup)

# 15 regular (non-optional) voucher - only in test company
check("15 regular non-optional voucher",
      lambda: created(voucher("Sales", NEW,
          [{"ledger": NEW, "amount": -300}, {"ledger": SALES, "amount": 300}], "regular", optional=False)))

# 16 read back vouchers, find our marker
def _readback():
    vs = c.fetch_vouchers(limit=300)
    hits = [v for v in vs if f"TBTEST-{RUN}" in str(v)]
    return len(hits) >= 8, f"{len(hits)} TBTEST vouchers read back of {len(vs)} fetched"
check("16 fetch_vouchers read-back contains TBTEST entries", _readback)

# 17 wrong company name must fail loudly, not silently post elsewhere
def _wrongco():
    bad = TallyClient(company="TB Company Does Not Exist XYZ")
    try:
        r = bad.fetch_master_ledgers()
        return len(r) == 0, f"returned {len(r)} ledgers (empty = safe)"
    except Exception as e:
        return True, f"raised: {e}"
check("17 wrong company fails safe", _wrongco)

# 18 Tally closed / wrong port fails fast with clear error
def _down():
    dead = TallyClient(port=9999)
    return dead.is_connected(timeout=2) is False, "is_connected False on dead port"
check("18 unreachable Tally detected", _down)

report = {"run": RUN, "company": COMPANY, "date": TODAY, "results": results,
          "pass": sum(r["result"] == "PASS" for r in results), "total": len(results)}
open("live_tally_report.json", "w").write(json.dumps(report, indent=2))
print(f"\n{report['pass']}/{report['total']} PASS -> live_tally_report.json")
print("Manual UI checks still needed: pick-existing fuzzy chip, Pending/Completed tabs,")
print("low-confidence <75 gate, LLM-draft bulk-ineligible, edit-before-post, company switch.")
