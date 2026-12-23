#!/usr/bin/env bash
# Архив встреч из ./data/meetings в ./backups (последние 14 копий).
# Работает и при остановленном контейнере: данные лежат на хосте (bind ./data:/data).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p backups
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="backups/meetings-$STAMP.tar.gz"

# Встречи пишет контейнер под root (файлы 600), поэтому от обычного пользователя
# tar читает не всё и молча отдаёт пустой архив: падаем на sudo, если он есть.
if ! tar czf "$ARCHIVE" -C data meetings 2>/dev/null; then
    rm -f -- "$ARCHIVE"
    if ! command -v sudo >/dev/null; then
        printf 'Backup failed: нет доступа к data/meetings и нет sudo\n' >&2
        exit 1
    fi
    sudo tar czf "$ARCHIVE" -C data meetings
    sudo chown "$(id -u):$(id -g)" "$ARCHIVE"
fi

SIZE="$(stat -c %s "$ARCHIVE")"
if [ "$SIZE" -lt 100 ]; then
    rm -f -- "$ARCHIVE"
    printf 'Backup failed: архив пустой, проверь права на data/meetings\n' >&2
    exit 1
fi

ls -1t backups/meetings-*.tar.gz 2>/dev/null | tail -n +15 | while IFS= read -r old; do rm -f -- "$old"; done
printf 'Backup created: %s (%s байт)\n' "$ROOT/$ARCHIVE" "$SIZE"
