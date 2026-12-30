#!/usr/bin/env bash
# Restore a backup.sh tarball into the bridge-data volume.
# Usage: restore.sh <bridge-data-*.tgz>
# Destructive to current /data — asks for typed confirmation.
# Restore with the SAME PLATFORM_* secrets as the backup was made
# under, or settings.json / job signatures will not unlock.
set -euo pipefail
cd "$(dirname "$0")/../.."
ARCHIVE="${1:-}"
[ -f "$ARCHIVE" ] || { echo "Usage: restore.sh <backup.tgz>" >&2; exit 1; }
tar tzf "$ARCHIVE" >/dev/null || { echo "Archive invalid; current data untouched." >&2; exit 1; }
if tar tzf "$ARCHIVE" | grep -qE '^(/|\.\./)|/\.\./'; then echo "Archive has unsafe paths; aborting." >&2; exit 1; fi
read -r -p "Type RESTORE to overwrite current /data: " confirm
[ "$confirm" = "RESTORE" ] || { echo "Aborted."; exit 1; }

COMPOSE="docker compose -f docker-compose.yml -f deploy/oracle-cloudflare/docker-compose.cloudflare.yml"
$COMPOSE stop app || true
VOLUME="$(docker volume ls -q | grep -E 'bridge-data$' | head -1)"
[ -n "$VOLUME" ] || { echo "bridge-data volume not found" >&2; exit 1; }
ABS="$(cd "$(dirname "$ARCHIVE")" && pwd)/$(basename "$ARCHIVE")"
docker run --rm -v "$VOLUME":/data -v "$ABS":/backup.tgz:ro alpine \
  sh -c 'rm -rf /data/* /data/.[!.]* 2>/dev/null; tar xzf /backup.tgz -C /data && mv /data/platform-backup.db /data/platform.db 2>/dev/null || true'
$COMPOSE up -d
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8080/api/health >/dev/null 2>&1; then
    echo "Restored and healthy. Sign in and verify balances/jobs."
    exit 0
  fi
  sleep 2
done
echo "Restore done but app unhealthy; check docker compose logs app" >&2
exit 1
