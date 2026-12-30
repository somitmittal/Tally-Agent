#!/usr/bin/env bash
# Consistent backup: SQLite online snapshot + /data tarball.
# Usage: backup.sh [backup-dir]   (keeps the newest 14)
# Copy the result OFF this VM — same-VM backups die with the VM.
set -euo pipefail
cd "$(dirname "$0")/../.."
DEST="${1:-$PWD/backups}"
mkdir -p "$DEST"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="$DEST/bridge-data-$STAMP.tgz"

docker compose exec -T app python -c "
import sqlite3
src = sqlite3.connect('/data/platform.db')
dst = sqlite3.connect('/data/platform-backup.db')
src.backup(dst); dst.close(); src.close()"
# Tar the named volume via a throwaway container (no host path guessing).
VOLUME="$(docker volume ls -q | grep -E 'bridge-data$' | head -1)"
[ -n "$VOLUME" ] || { echo "bridge-data volume not found" >&2; exit 1; }
docker run --rm -v "$VOLUME":/data:ro -v "$DEST":/backup alpine \
  tar czf "/backup/bridge-data-$STAMP.tgz" -C /data .
docker compose exec -T app rm -f /data/platform-backup.db || true
chmod 600 "$OUT" || true
# Retention: newest 14.
ls -1t "$DEST"/bridge-data-*.tgz 2>/dev/null | tail -n +15 | \
  while read -r old; do rm -f "$old"; done
echo "Backup written: $OUT"
echo "Now copy it off this VM (object storage / another machine)."
