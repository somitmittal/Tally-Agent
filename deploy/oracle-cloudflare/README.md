# Hosting pack: Oracle Cloud Always Free + Cloudflare

Zero-spend hosting shape for the hosted app, ready to run once the
operator creates the accounts. Nothing here needs a paid plan, but
**account creation, domain, and KYC are operator steps** — no script
can do them for you, and Oracle may require a card for identity
verification even on Always Free (check current Oracle terms before
signing up; do not assume).

## Shape

```
Browser / connector agent
        │  HTTPS (Cloudflare edge TLS)
        ▼
Cloudflare Tunnel (cloudflared, outbound-only — no open inbound port)
        │  http://127.0.0.1:8080
        ▼
Oracle Always Free VM (Ampere A1 ARM or E2.1.Micro x86)
  docker compose: app (loopback only) + cloudflared
  /data volume: platform.db, settings.json, workspaces/, capture inbox
```

Why a tunnel: no public inbound port on the VM, no TLS cert to renew,
works even if the VM IP changes. Alternative (also fine): Cloudflare
DNS proxy + Caddy on the VM terminating TLS — see `Caddyfile.example`
and DEPLOY.md. Pick one; the tunnel is the lower-maintenance default.

## Operator steps (one time)

1. Create an Oracle Cloud account; create an Always Free VM
   (Ubuntu 24.04; Ampere A1 if capacity allows, else E2.1.Micro).
   Note: Always Free capacity/terms change — verify in the console.
2. Create a Cloudflare account, add your domain, create a Tunnel
   (Zero Trust → Networks → Tunnels), point a public hostname
   (e.g. `app.yourdomain.in`) at `http://127.0.0.1:8080`, and copy
   the tunnel token. The token is a secret: it goes in `.env` on the
   VM only, never in git.
3. SSH to the VM, clone this repo, then:

   ```bash
   cd Tally-Agent
   cp .env.example .env   # fill PLATFORM_* secrets + tunnel token
   bash deploy/oracle-cloudflare/bootstrap.sh
   ```

   `bootstrap.sh` installs Docker if missing, creates `/data`
   directories, validates required env (names only, never values),
   and starts `docker compose` with the Cloudflare override.
4. Verify: `curl https://app.yourdomain.in/api/health`, sign up,
   check `python3 scripts/check_launch_readiness.py` output, and
   run a backup + restore drill (below) before inviting anyone.

## Day-2

- Update: `git pull && docker compose -f docker-compose.yml -f deploy/oracle-cloudflare/docker-compose.cloudflare.yml up -d --build`
- Backup (consistent SQLite snapshot + files, keeps last 14):
  `bash deploy/oracle-cloudflare/backup.sh /path/to/backup-dir`
  Copy backups OFF the VM (object storage / another machine) — a
  backup on the same VM does not survive VM loss. Oracle Always Free
  includes some object storage; verify current allowance.
- Restore drill: `bash deploy/oracle-cloudflare/restore.sh <backup.tgz>`
  (stops the app, restores the volume, restarts, health-checks).
- Logs: `docker compose logs -f app` (never share logs containing
  tokens; the app does not log secrets by design).
- Cron example (daily 02:30 IST backup): see `crontab.example`.

## Honest limits

- Single VM + SQLite: fine for early hosted scale, a single point of
  failure. Move to Postgres + multi-instance before real scale
  (DEPLOY.md).
- Always Free VMs can be reclaimed/reduced under Oracle's idle/
  capacity policies — keep off-VM backups and a rebuild runbook
  (this file) so a lost VM is an hour, not the business.
- Cloudflare Tunnel free tier terms apply; large file uploads go
  through Cloudflare — check current upload-size limits for your
  plan before promising big batch uploads.
- Payments/SMTP/WhatsApp stay not-live until their keys/registration
  exist (docs/launch-checklist.md). Hosting alone does not make the
  product chargeable.
