# CA firm accounting verification

**Release decision — hold production rollout.** The local accounting scenarios passed. Hosted configuration, external services, recovery after restart and CA review remain open.

## Live TallyPrime evidence

On 1 January 2027 the app posted synthetic entries to the explicitly approved company `Test` on loopback port 9000. Books began on 1 April 2026. All test vouchers use that date. No test company, ledger or voucher was deleted.

The original tag `CA48AE00F9` passed immediate readback. After the service became unavailable and returned, the open company named `Test` contained only two masters and no vouchers. The cause is unknown. Treat durability across a restart or a change of company data directory as unverified.

The retry used **CA0888AE42**. The starting Day Book count was zero. A separate process verified the following records through XML and the product's Day Book reader.

| References | Exercise | Result |
| --- | --- | --- |
| 01–02 | Sale and credit note with CGST and SGST legs | ₹118 each, reversed |
| 03–04 | Purchase and debit note with IGST leg | ₹59 each, reversed |
| 05–07 | Receipt, payment and party journal | ₹10.25 each, settled |
| 08–09 | Expense, supplier and TDS journal plus reversal | ₹10 each, reversed |
| 10–11 | Bank and cash contra transfers | ₹5 each way |
| 12 | Optional payment | ₹2.35, excluded from booked figures |

The readback compared references, dates, types, optional status, narration, ledger names and signed amounts. Retrying the sale left one copy. Eleven new tagged masters had the expected parent groups and zero reported closing balances. The 11 regular and one optional vouchers remain in the test history. Zero net balances do not remove the gross activity from reports.

The authenticated browser displayed 11 booked vouchers, ₹10.25 in, ₹10.25 out, zero net cash flow, and zero receivables and payables. The browser check also verified zero estimated cash with no opening amount entered and no page overflow at 1280, 390 and 320 pixels.

## Other verification

| Layer | Coverage |
| --- | --- |
| Python | 577 unittest cases across 36 suites, plus three standalone bank and OCR scripts. All 39 processes exited successfully. The two OCR diagnostics are informational. |
| Bank import | Eight local fixtures, 55 transactions, mock Tally posting. The scanned statement check compares 24 dates, directions and amounts with the source, including repeated withdrawals. |
| Isolated HTTP | 77 requests through a temporary account and database. Intake acceptance and replay, nine imports and reimports, contacts, overdue follow-up, TDS split, GST audit, e-way draft, GSTR-2B matching, MIS and Excel readback. |
| Close workflows | GST decision, income tax correction, audit evidence request and export compliance checklist. Each workflow reopens a scoped workspace and exports a pack. These use fixtures and do not submit returns. |
| Connector | Two Go tests cover exact paise and closed-company rejection. Windows x64 cross-build succeeded. Python connector, hosted job, credit, retry, refund and isolation paths used automated tests with simulated services. |

## Reproduce

From the repository root, with the project environment active, run the following checks. The verification command only reads Tally data. The script's separate write mode persists a new batch and should only be used with an authorised disposable company.

```sh
python scripts/run_tests.py
python scripts/ca_e2e.py
python scripts/ca_e2e.py --verify-test CA0888AE42
(cd connector_agent/go && go test ./...)
npm run build:ui
python scripts/check_launch_readiness.py
```

## Before client use

- Back up the intended test data directory, confirm the company identity and repeat readback after a controlled Tally restart and restore. Check the source of the earlier empty Day Book.
- Validate the installed Windows connector against a licensed staging company, including disconnects after import and before acknowledgement. Check the Day Book before retrying an uncertain posting.
- Reconcile tax and bill-wise reports with a CA using representative configurations, custom ledger groups, opening balances, inventory and multiple periods. MIS uses the returned Day Book period and estimates ageing by applying payments to the oldest party balances. It does not read individual bill allocations.
- Review current statutory rules and source documents independently. The tests verify software behavior and arithmetic, not statutory eligibility or portal acceptance. No live filings, payments or external communications were tested.
- Complete [the launch checklist](launch-checklist.md). The local readiness check reports missing hosting secrets, live payment setup, SMTP, support contact and operator identity. WhatsApp and inbound email capture are also unconfigured.
