# Deploying Bridge AI (hosted)

## Architecture

```
 Mobile app ──Bearer token──┐
 Web browser ──session──────┤
 Admin console ──admin token┤   ┌──────────────────────────────┐
                            └──▶│  web/server.py (this repo)   │
                                │  /            web app        │
                                │  /admin       admin console  │
                                │  /api/platform/*  control    │
                                │  /api/mobile/v1/* mobile API │
                                │  platform/ SQLite: users,    │
                                │  workspaces, credits ledger, │
                                │  ledger, consent, job queue  │
                                └──────────────┬───────────────┘
                                  signed jobs  │  ▲ heartbeat/claim
                                  (outbound    ▼  │  (agent-initiated)
                                   only)  ┌──────────────────────┐
                                          │ connector_agent on   │
                                          │ customer's Tally PC  │
                                          │ --executor tally     │
                                          └──────────┬───────────┘
                                                     │ localhost:9000 XML
                                                     ▼
                                                TallyPrime
```

The server never connects inbound to a customer machine. The connector
agent pairs with a one-time code, then polls outbound over HTTPS,
verifies each job's HMAC signature + company ACL, posts OPTIONAL
vouchers to local TallyPrime, and reports back. Other accounting
systems are covered by `connectors/` (live APIs where they exist,
honest file import/export where they do not).

## Quick start (Docker)

```bash
cp .env.example .env   # fill in the three PLATFORM_* secrets
docker compose up -d --build
curl http://127.0.0.1:8080/api/health
```

Customers onboard themselves: email/password (or Google) signup is
active immediately with 100 starter credits (one grant per mailbox;
disposable domains refused, hashed IP/device caps) — no admin
approval, no trial. Parsing/review are included; 1 credit is charged
only per voucher posted to Tally. Open `https://your-host/admin` (unlock with
`PLATFORM_ADMIN_TOKEN`) only to view, grant credits, or
suspend/reactivate. Each customer then:

1. Signs up on the web and signs in immediately.
2. Registers the company name exactly as it appears in Tally
   (account menu → Connect Tally) and mints a pairing code there —
   or an admin mints one from the console.
3. Downloads the connector bundle from `/connector`, unzips it
   somewhere permanent and double-clicks `install-connector.bat`
   (one-click, unsigned: creates a venv, installs requests+defusedxml,
   Desktop/Start Menu + Startup auto-start shortcuts, prompts for the
   server address + pairing code, pairs and starts). Manual pairing
   still works:

   ```bash
   python -m connector_agent --server https://your-host pair --code XXXX-XXXX-XXXX --name "Office PC"
   python -m connector_agent --server https://your-host run --executor tally
   ```

   Then Connect Tally → **Sync masters from Tally** so review matches
   real ledgers (auto-create missing ledgers is off by default).
   Queued jobs can be cancelled while queued (refund) and expire
   after 72 hours queued (refund).

4. Cloud AI (optional): save the key in the admin console key slot or
   via env, enable that provider's consent env (see `.env.example`),
   and record a provider-bound consent grant per workspace
   (`POST /api/platform/workspaces/{id}/consent` with
   `{provider, destination, purposes:["document_parse","ai_entry"]}`).
   Without all three, nothing leaves the server. Users only see
   "Local / Cloud".

## TLS / reverse proxy (required)

Terminate TLS in front of the app; the compose file binds loopback only.

Caddy example:

```
app.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

nginx must forward `X-Forwarded-Proto: https` and `X-Forwarded-For`.
Forwarded headers also (correctly) disable local-admin mode — a
tunnelled/proxied install never treats remote users as local admins.
Set `ALLOWED_ORIGINS` to your public origin. HSTS, CSP, `nosniff`,
frame denial and `no-store` on API JSON are sent by the app itself.

## Data, backup, restore

Everything durable lives in the `/data` volume:

- `platform.db` — users, workspaces, credits ledger (append-only),
  usage, audit, consent, agents, job queue, mobile tokens/passwords.
- `settings.json` — encrypted Cloud AI key slot (needs
  `PLATFORM_SETTINGS_KEY` to unlock; back the key up separately).
- `workspaces/` — per-workspace state, uploads, mobile vouchers,
  completed-voucher registries.

Backup (consistent SQLite snapshot + files):

```bash
docker compose exec app python -c "
import sqlite3; src=sqlite3.connect('/data/platform.db');
dst=sqlite3.connect('/data/platform-backup.db'); src.backup(dst); dst.close()"
docker run --rm -v bridge-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/bridge-data-$(date +%F).tgz -C /data .
```

Restore by stopping the app, replacing the volume contents, and
starting again with the same `PLATFORM_*` secrets (changing
`PLATFORM_JOB_SIGNING_SECRET` invalidates outstanding job signatures —
intended kill switch; agents keep working for new jobs after re-pair
only if their signing key was derived from the old secret, so plan a
re-pair window when rotating it).

## Enforcement summary

- Registered hosted workspaces: `charge_usage` gates parse (1/file),
  batch (1/file), push (1/voucher, idempotent on voucher fingerprints),
  AI entry/copilot (1/call), mobile upload/approve (1 each). Suspended
  workspace/user, viewer writes, or an empty credit balance on a paid
  action → blocked server-side before work. Credits are the only
  meter: no trial, no approval gate.
- Fail-closed default: hosted protections apply unless
  `TALLYBRIDGE_LOCAL=1` is explicitly set (local launchers do this on
  loopback). Loopback bind/peer alone never grants local-admin, demo
  auth is off unless `ALLOW_DEMO_AUTH=1`, and an unregistered or
  suspended hosted account is blocked from parse/push/AI entry — there
  is no legacy free path. Only demo and explicit local mode are exempt
  from credits/consent grants.
- Self-serve signup (`POST /api/platform/signup`, front-door form):
  active user + workspace + 100 starter credits immediately
  (anti-farming: one grant per canonical mailbox, disposable domains
  refused, hashed IP/device caps; a withheld grant still creates the
  workspace — parsing is included, posting needs credits),
  PBKDF2-hashed password, per-IP + per-email rate limits. Email
  verification (48h) and password reset (1h) tokens are hashed at
  rest, expiring and single-use; reset revokes mobile tokens and web
  sessions. Mail is SMTP when configured, otherwise an honest
  development sink that reports no email sent (see `.env.example`) —
  configure SMTP before hosting real users, or resets cannot reach
  them.
- Mobile tokens: 1-hour access + 30-day rotating refresh, revocable,
  hashed at rest; login rate-limited.

## Known gaps (honest list)

- No payment gateway: plans/credit packs and checkout UI exist as an
  honest placeholder (`payments_not_live`, HTTP 501, nothing charged
  or granted); credits beyond the starter grant are admin-granted
  until a provider webhook calls `grant_credits(kind="purchase")`.
- Cloud AI key slot: a key saved in the admin console is now also the
  key the AI entry/copilot path (`llm_intent`) uses for that provider
  when the provider env var is unset (env still wins). Consent gates
  (provider/generic cloud env + user tick + workspace grant) unchanged.
- Windows connector: a downloadable unsigned developer bundle
  (`/connector`, `/api/connector/download`, SHA-256 published) with a
  one-click install script (venv + shortcuts + auto-start) plus the
  pairing wizard; the signed installer/tray UI
  (`connector_agent/installer/` scaffolding) is not shipped yet, and
  every surface says so.
- Connector adapters (Odoo/Zoho/QuickBooks/Xero) are live-capable and
  mock-tested; each still needs a first real-account smoke test.
- Single-process SQLite: fine for early hosted scale; move the job
  queue/ledger to Postgres before multi-instance deployment.
