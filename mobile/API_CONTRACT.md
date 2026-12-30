# Platform API contract (mobile)

**Status: implemented** in `../web/server.py` (`/api/mobile/v1/*`,
backed by `../platform/`). Auth is admin-provisioned email/password
(`POST /api/platform/users/{id}/password` in the admin console) or a
web-session exchange (`POST /api/mobile/v1/auth/session-token` with the
Google session cookie); both return the tokens below. Pairing codes are
the platform connector codes (`XXXX-XXXX-XXXX`, 15 min, single-use):
`POST /connectors/pair {code}` status-checks a code (the connector agent
consumes it), and `POST /connectors/pairing-codes` (or `/pair` with no
code) lets an owner/admin/member mint one. Uploads parse Local-only on
the server; approve enqueues a signed Tally job (idempotent) and the
voucher shows `processing` until the connector reports back.

Base URL is user-configurable in Settings (default
`https://api.bridgeai.example`, a placeholder). All paths are relative to it.

## Conventions
- JSON in/out. Errors: non-2xx with `{ "error": "human readable message" }`.
- Auth: `Authorization: Bearer <accessToken>` on every call after login.
- Workspace scoping: `X-Workspace-Id: <id>` header on every call after login.
  The server must enforce membership; state is per workspace, shared by its users.
- `401` = session expired; the app clears the token and returns to login.
- Client timeout 20 s; network failure is shown as offline/unreachable, never retried silently for writes.

## Endpoints
| Method & path | Request | Response |
|---|---|---|
| `POST /api/mobile/v1/auth/login` | `{email, password}` | `{accessToken, refreshToken?, user:{id,name,email}, workspaces:[{id,name,role,company}]}` |
| `GET /api/mobile/v1/me` | — | `{user, workspaces, workspaceId}` |
| `POST /api/mobile/v1/auth/logout` | — | `{ok:true}` (revoke token server-side) |
| `POST /api/mobile/v1/workspaces/:id/select` | — | workspace object |
| `GET /api/mobile/v1/billing/credits` | — | `{balance, usedThisMonth, plan: 'credits', paymentsLive}` (credits only — no trial, no admin approval) |
| `GET /api/mobile/v1/vouchers?status=pending\|completed\|rejected` | — | `{vouchers:[Voucher]}` |
| `POST /api/mobile/v1/uploads` | multipart, field `file` | `Voucher` (draft, status `pending` or `processing`) |
| `POST /api/mobile/v1/vouchers/:id/approve` | — | `Voucher` (queued/posted via connector) |
| `POST /api/mobile/v1/vouchers/:id/reject` | `{reason?}` | `Voucher` |
| `GET /api/mobile/v1/connectors` | — | `{connectors:[Connector]}` |
| `POST /api/mobile/v1/connectors/pair` | `{code}` (6 digits, short-lived) | `Connector` |
| `GET /api/mobile/v1/health` | — | `{ok:true, service:"…"}` |

`Voucher`: `{id, date, type, party, narration, amount, status, source,
confidence?, entries:[{ledger, debit, credit}], createdAt, tallyRef?, error?}`
— entries must balance (Σdebit = Σcredit); the app blocks approval otherwise.

`Connector`: `{id, name, company, status: online|offline|pairing|error,
lastSeenAt?, version?, detail?}`.

## Server obligations the client assumes
- Passwords/tokens: hashed passwords, short-lived access token + revocable
  refresh token, rate-limited login and pairing attempts, pairing codes
  single-use and expiring (≤10 min).
- Uploads: enforce type/size server-side (client caps at 25 MB), scan, and
  never trust the client MIME type. Credits are debited server-side only.
- Approve is idempotent per voucher id (double-tap / retry must not double-post).
- Demo data must never be reachable from a signed-in workspace, and vice versa.
