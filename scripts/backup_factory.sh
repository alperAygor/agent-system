#!/usr/bin/env bash
# Hackathon Factory — backup and restore
set -euo pipefail

FACTORY_ROOT="${FACTORY_ROOT:-/opt/hackathon-factory}"
BACKUP_DIR="${FACTORY_ROOT}/backups"
STAMP=$(date +%Y%m%d_%H%M%S)
ARCHIVE="${BACKUP_DIR}/factory_${STAMP}.tar.gz"

usage() {
  echo "Usage: $0 [--restore ARCHIVE.tar.gz]"
  exit 1
}

do_backup() {
  mkdir -p "$BACKUP_DIR"
  echo "Creating backup: $ARCHIVE"
  tar czf "$ARCHIVE" \
    -C "$FACTORY_ROOT" \
    data/uploads \
    data/outputs \
    data/jobs \
    data/rag_index \
    data/knowledge \
    .env 2>/dev/null || tar czf "$ARCHIVE" \
    -C "$FACTORY_ROOT" \
    data/uploads data/outputs data/jobs data/rag_index data/knowledge
  echo "Backup complete: $ARCHIVE"
}

do_restore() {
  local archive="$1"
  [[ -f "$archive" ]] || { echo "Archive not found: $archive"; exit 1; }
  echo "WARNING: This will overwrite data/ directories under $FACTORY_ROOT"
  read -r -p "Type RESTORE to continue: " confirm
  [[ "$confirm" == "RESTORE" ]] || { echo "Aborted."; exit 1; }
  tar xzf "$archive" -C "$FACTORY_ROOT"
  echo "Restore complete from $archive"
}

if [[ "${1:-}" == "--restore" ]]; then
  [[ -n "${2:-}" ]] || usage
  do_restore "$2"
else
  do_backup
fi
