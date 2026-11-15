#!/usr/bin/env bash
# Архив встреч из ./data/meetings в ./backups (последние 14 копий).
# Работает и при остановленном контейнере: данные лежат на хосте (bind ./data:/data).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p backups
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="backups/meetings-$STAMP.tar.gz"

tar czf "$ARCHIVE" -C data meetings
ls -1t backups/meetings-*.tar.gz 2>/dev/null | tail -n +15 | while IFS= read -r old; do rm -f -- "$old"; done
printf 'Backup created: %s\n' "$ROOT/$ARCHIVE"
