#!/usr/bin/env bash
# Bootstrap the hosted app on an Oracle Always Free Ubuntu VM.
# Idempotent: safe to re-run. Never prints secret values.
set -euo pipefail
cd "$(dirname "$0")/../.."

if [ ! -f .env ]; then
  echo "Missing .env — copy .env.example to .env and fill it first." >&2
  exit 1
fi
# Validate required names are present and non-placeholder (names only).
missing=0
for name in PLATFORM_ADMIN_TOKEN PLATFORM_JOB_SIGNING_SECRET \
            PLATFORM_SETTINGS_KEY CLOUDFLARE_TUNNEL_TOKEN; do
  value="$(grep -E "^${name}=" .env | tail -1 | cut -d= -f2- || true)"
  case "$value" in
    ""|change-me*|*example*) echo "Set $name in .env" >&2; missing=1 ;;
  esac
done
[ "$missing" -eq 0 ] || exit 1
chmod 600 .env || true

if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker (official convenience script)…"
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
  echo "Docker installed. Log out/in (or run: newgrp docker), then re-run."
  exit 0
fi

mkdir -p backups
docker compose -f docker-compose.yml \
  -f deploy/oracle-cloudflare/docker-compose.cloudflare.yml \
  up -d --build

echo "Waiting for health…"
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8080/api/health >/dev/null 2>&1; then
    echo "App healthy on loopback. Verify the public hostname next:"
    echo "  curl https://<your-host>/api/health"
    echo "Then: python3 scripts/check_launch_readiness.py"
    exit 0
  fi
  sleep 2
done
echo "App did not become healthy; check: docker compose logs app" >&2
exit 1
