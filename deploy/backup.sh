#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p backups
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="$ROOT/backups/meetings-$STAMP.tar.gz"
TEMP_IN_CONTAINER="/tmp/meetings-backup-$STAMP.tar.gz"

docker compose exec -T web tar czf "$TEMP_IN_CONTAINER" -C /data meetings
docker compose cp "web:$TEMP_IN_CONTAINER" "$ARCHIVE"
docker compose exec -T web rm -f "$TEMP_IN_CONTAINER"
ls -1t "$ROOT"/backups/meetings-*.tar.gz 2>/dev/null | tail -n +15 | while IFS= read -r old; do rm -f -- "$old"; done
printf 'Backup created: %s\n' "$ARCHIVE"
