# TallyBridge connectors

One normalised voucher schema, many accounting systems. Every adapter implements
`test_connection()`, `list_companies()`, `fetch_masters()`, `push_vouchers(vouchers)`,
`fetch_vouchers(date_from, date_to)` and returns `NormalisedVoucher` / `Master` /
`Company` / `PushResult` objects (`connectors/schema.py`). Vouchers must balance
(Dr = Cr within ₹0.01) and carry a deterministic `idempotency_key` (`tb-<hash>`,
derived from content if not supplied) so retries never double-post.

## Honest status

| Connector | Status | How it connects |
|---|---|---|
| Odoo (`odoo`) | live_capable | Real JSON-RPC (default) or XML-RPC (`protocol="xmlrpc"`); database + username + API key |
| Zoho Books (`zoho_books`) | live_capable | Real OAuth REST; access token, or refresh_token + client id/secret (auto-refresh); data-centre domains configurable |
| QuickBooks Online (`quickbooks_online`) | live_capable | Real OAuth REST; Bearer token + realm id, sandbox selectable; native `requestid` idempotency |
| Xero (`xero`) | live_capable | Real OAuth REST; Bearer token + tenant id; native `Idempotency-Key` header |
| Busy (`busy`) | file_import | **No public API.** XML voucher import file (CSV optional); parse XML/CSV exports |
| Marg (`marg`) | file_import | **No public API.** CSV import template; map columns in Marg's import wizard once |
| Vyapar (`vyapar`) | file_import | **No public API.** Excel (.xlsx)/CSV import template |
| Excel / CSV (`excel_csv`) | file_import | Generic voucher-line template, CSV or .xlsx auto-detected |
| Bank statement (`bank_statement_csv`) | file_import | Parses bank CSV (metadata rows skipped) → payment/receipt vs suspense ledger; read-only |
| GST portal (`gst_portal_export`) | file_import | Imports portal-downloaded GSTR-2B / GSTR-1 JSON or CSV; read-only, no portal API claimed |

No adapter is a `stub`. `live_capable` means the real API calls are implemented and
mock-transport tested — they still need the user's own credentials and a first
real-account smoke test (account/party ids from `fetch_masters()` should populate
`ledger_id`/`party_id` before pushing invoices/bills).

## Usage

```python
from connectors import create_connector, list_connectors, NormalisedVoucher, VoucherLine

print(list_connectors())  # metadata incl. credential slots + env vars, for UI/docs

odoo = create_connector("odoo", {"base_url": "https://acme.odoo.com", "database": "acme",
                                 "username": "a@b.c", "api_key": "..."})   # or ODOO_* env vars
print(odoo.test_connection(), odoo.list_companies())
masters = odoo.fetch_masters()
results = odoo.push_vouchers([NormalisedVoucher(...)])   # duplicate-safe

busy = create_connector("busy", {"output_path": "busy-import.xml"})
print(busy.template())          # sample import file
busy.push_vouchers(vouchers)    # writes the file; user imports it in Busy

gst = create_connector("gst_portal_export", {"input_path": "gstr2b.json"})
purchases = gst.fetch_vouchers()
```

Credentials come from the config dict or the documented env var per slot
(`describe()` / `list_connectors()` lists them). Secrets are never logged, never in
`repr()`, and are redacted from every error message (`connectors/errors.py`).
HTTP errors map to typed errors: `AuthenticationError`, `PermissionDeniedError`,
`NotFoundError`, `ValidationError`, `RateLimitError` (retryable, `retry_after`),
`ServerError` / `NetworkError` (retryable).

File-import `push_vouchers` returns `status="exported"` with the file path — it does
not claim anything was posted. Re-import protection: the idempotency key is written
into every export row/voucher so duplicates are spot-able before importing.

## Tests

`python3 -m unittest test_connectors` — 16 tests, mock transport only
(`connectors/transport.py: MockTransport` fails loudly on unplanned endpoints),
no real credentials, no network, no spend.
