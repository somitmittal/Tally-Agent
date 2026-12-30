# Platform control plane — integration guide

New, self-contained modules. Nothing here edits `web/server.py`; the
coordinator wires it in with the hooks below. Stdlib only (SQLite).

## Modules

| File | What it owns |
|---|---|
| `platform/service.py` | Registry (users/workspaces, self-serve signup active immediately with starter credits — no approval, no trial), suspend/reactivate, append-only double-entry-ish credits ledger, usage metering, `require_access` enforcement, audit log, consent grants, connector pairing, signed job queue (claim/lease/complete/fail, company ACL, idempotency/replay), email verification + password reset tokens. |
| `platform/billing.py` | Plans + credit packs catalog and the honest checkout placeholder (`payments_not_live`, never grants credits). |
| `platform/mailer.py` | Verification/reset mail: SMTP when configured, otherwise an explicit development sink (`.eml` files, `email_sent=False`) — never a fake "sent". |
| `platform/http_api.py` | `ROUTES` spec, pure `dispatch(...)`, `PlatformHTTPMixin` for `BaseHTTPRequestHandler`. |
| `platform/consent.py` | Provider-bound cloud consent decisions (pure logic). |
| `platform/llm_keys.py` | LLM key slot: env or encrypted-at-rest `0600` settings file, masked status, stub/live test. Key never logged/returned. |
| `platform/db.py`, `security.py`, `errors.py` | SQLite schema (+ append-only triggers), hashing/HMAC, typed errors. |
| `connector_agent/` | Outbound-only local agent (see its README). |

> **Stdlib shadowing:** the package is named `platform`. `platform/__init__.py`
> re-exports the real stdlib `platform` module's names so `platform.system()`
> etc. keep working when the repo root is on `sys.path`. Don't remove that proxy
> without renaming the package.

## Coordinator hooks in `web/server.py` (not done here)

```python
import os
from platform.service import PlatformService
from platform.llm_keys import LLMKeySlot
from platform.http_api import dispatch

platform_service = PlatformService(
    os.environ.get("PLATFORM_DB_PATH", ".platform/platform.db"))
llm_key_slot = LLMKeySlot(
    os.environ.get("PLATFORM_SETTINGS_PATH", ".platform/settings.json"))
PLATFORM_ADMIN_TOKEN = os.environ.get("PLATFORM_ADMIN_TOKEN")  # required for admin routes

# In the request handler, before existing routing:
if self.path.startswith("/api/platform/"):
    headers = dict(self.headers.items())
    # SECURITY: X-User-Id must come from the authenticated session, never
    # from the client. Strip any client-supplied copy, then set it:
    headers = {k: v for k, v in headers.items() if k.lower() != "x-user-id"}
    user_id = current_session_user_id(self)  # coordinator's session lookup
    if user_id:
        headers["X-User-Id"] = user_id
    length = int(self.headers.get("Content-Length") or 0)
    body = self.rfile.read(length) if length else b""
    status, payload = dispatch(platform_service, llm_key_slot,
                               PLATFORM_ADMIN_TOKEN, self.command,
                               self.path, headers, body)
    # ... write JSON response with `status`, Cache-Control: no-store
```

Or mix `PlatformHTTPMixin` into the handler class, set
`platform_service` / `llm_key_slot` / `platform_admin_token` attributes,
and call `self.handle_platform(self.command)` — but only after applying
the same `X-User-Id` session rule above (the mixin reads raw headers).

## Enforcement hooks the coordinator must add to existing routes

1. **Every real/paid action:** `platform_service.charge_usage(workspace_id,
   metric, credits=N, idempotency_key=<stable per action>, user_id=...,
   company_id=...)` *before* doing the work, or at minimum
   `require_access(..., credits_needed=N, write=True)`. This is what makes
   suspension and empty balances real server-side.
2. **Every cloud egress path** (typed input, upload, batch, sample):
   `platform_service.require_consent(workspace_id, provider, destination_host,
   purpose, mode=user_selected_mode, is_demo=is_demo_workspace)` immediately
   before sending, with the provider/destination that path will *actually*
   use. Consent for one provider never covers another; demo never goes cloud;
   `auto` never picks cloud.
3. **LLM calls:** get the key via `llm_key_slot.resolve_key()` server-side
   only; never serialise it. Show users only `llm_key_slot.status()`
   (masked). No vendor names in user-facing copy — "Local / Cloud" only.
4. **Tally work for hosted users:** `enqueue_job(workspace_id, company_id,
   job_type, payload, idempotency_key, user_id=...)`; the customer's
   connector agent claims it outbound-only. Idempotency key must be stable
   per intended voucher batch so retries cannot double-post.
5. **Demo isolation:** demo workspaces must not be registered here as real
   workspaces, must not be charged, and must never receive pairing codes.

## Environment

| Var | Purpose |
|---|---|
| `PLATFORM_DB_PATH` | SQLite file (back this up; WAL mode). |
| `PLATFORM_JOB_SIGNING_SECRET` | **Required in production.** Keys per-agent job HMACs. Unset = ephemeral (dev only; signatures break on restart, health route flags it). Rotating it invalidates outstanding job signatures. |
| `PLATFORM_ADMIN_TOKEN` | Required for admin routes; unset = admin routes 503 (fail closed). |
| `PLATFORM_MAIL_MODE` / `SMTP_*` | Mail delivery for verification/reset links. `smtp` (with `SMTP_HOST`/`SMTP_PORT`/`SMTP_USER`/`SMTP_PASSWORD`/`SMTP_FROM`, `SMTP_TLS=1` or `SMTP_SSL=1`) really sends; default `dev_sink` writes `0600` `.eml` files to `PLATFORM_MAIL_SINK_DIR` (default beside the DB) and reports no email sent; `none` sends/stores nothing. `PLATFORM_DEV_MAIL_PREVIEW=1` (development only) also returns the link in API responses — never enable hosted. `PLATFORM_PUBLIC_BASE_URL` prefixes links. |
| `TALLYBRIDGE_LOCAL` / `ALLOW_DEMO_AUTH` | Explicit local-mode / hosted-demo opt-ins. Both off by default (fail-closed); see `DEPLOY.md`. |
| `PLATFORM_SETTINGS_PATH` / `PLATFORM_SETTINGS_KEY` | LLM settings file + master secret for encrypting a saved key. Prefer injecting the LLM key itself via env (`OPENROUTER_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `BRIDGE_LLM_API_KEY`) and skipping the file in hosted deployments. |
| `BRIDGE_SERVER_URL`, `BRIDGE_AGENT_STATE`, `BRIDGE_TALLY_URL` | Connector agent (customer machine). |

## Behaviour notes / limits (honest scope)

- Credits only: signup grants 100 starter credits (one grant per
  canonical mailbox; disposable domains refused; hashed IP/device
  caps — a withheld grant still creates the workspace). Parsing,
  review and AI drafting are included; the only charge is 1 credit
  per voucher posted to Tally, held when queued and refunded on
  fail/cancel/72h queue expiry. An empty balance blocks posting
  (402 `insufficient_credits`), never parsing/review. Admins
  grant/suspend/view; checkout is a placeholder
  (`payments_not_live`) until a payment provider is wired. The
  proposed Firm allowance is concrete (2,000 credits/month,
  24,000/year at ~₹7,000/year, rollover, never expire) so buyers can
  do the maths, labelled proposed until confirmed in writing.
  Support contact comes from `SUPPORT_EMAIL` and operator identity
  from `OPERATOR_NAME`/`OPERATOR_ADDRESS`/`GRIEVANCE_EMAIL`, else
  explicit placeholders naming exactly what is unpublished. No
  SOC/ISO certification is held or claimed.
- Credits are integers. Ledger is append-only (DB triggers block
  UPDATE/DELETE) with balanced debit/credit pairs per transaction;
  corrections are new `refund`/`adjustment` transactions, never edits.
- Pairing codes: one-time, hashed at rest, default 15-minute expiry,
  scoped to named companies. Agent tokens hashed at rest; shown once.
- Jobs: lease (default 120s) + attempts/backoff; expired-lease jobs are
  reclaimable, final-attempt expiry dead-letters. Queued jobs can be
  cancelled by a member (credit refunded; claimed jobs cannot) and
  expire after 72h queued (refund), swept on list/get/claim/heartbeat.
  `tally.masters` sync jobs are free, deduped per company, auto-queued
  on pairing (skipped when the cache is <24h old; user postings claim
  before sync), and their result is cached in `masters_cache` for
  review matching, with `stale`/`pending_sync` flags for the UI.
  Retryable failures back off 5s then 10s with a user-safe message;
  job errors and refund memos never contain URLs/IPs/ports/XML jargon,
  and ledger usage rows read as a posting hold, not "posted".
  Complete/fail replays are idempotent; a different result for a
  completed job conflicts.
- SQLite single-file is right for this stage; a multi-process hosted
  deployment should move the same schema to Postgres. `BEGIN IMMEDIATE`
  already serialises writers if two processes share the file.
- No payment collection here: checkout attempts are audited and
  refused honestly; `grant_credits(kind="purchase")` records a
  purchase only after a real payment flow confirms it.
- The LLM settings-file encryption is a local-app vault (PBKDF2 +
  authenticated HMAC keystream), not a KMS. Hosted: use env/secret manager.
