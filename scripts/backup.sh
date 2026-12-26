#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
echo "Script directory: $SCRIPT_DIR"
echo "Project root: $PROJECT_ROOT"

DB="$PROJECT_ROOT/data/inventory_cache.sqlite3"   # SQLite database file
IMG="$PROJECT_ROOT/data/product_images"           # Product images directory
REMOTE="gdrive:Backupdata/inventory"              # Destination path on Google Drive

if [ ! -f "$DB" ]; then
  echo "ERROR: database file not found: $DB" >&2
  exit 1
fi

if [ ! -d "$IMG" ]; then
  echo "ERROR: image directory not found: $IMG" >&2
  # exit 1
fi

KEEP_DAYS=30
TODAY="$(date +%F)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

echo "=== $(date '+%F %T') Starting backup ==="

# 1. Database: create a consistent copy, verify it, compress it, then upload
sqlite3 "$DB" ".timeout 10000" ".backup '$STAGE/data.db'"

# Verify that the backup copy is not corrupted
if [ "$(sqlite3 "$STAGE/data.db" 'PRAGMA integrity_check;')" != "ok" ]; then
  echo "ERROR: backup copy failed the integrity check"
  exit 1
fi

gzip "$STAGE/data.db"
rclone copyto "$STAGE/data.db.gz" "$REMOTE/db/data-$TODAY.db.gz"

# 2. Images: keep a single mirror copy, uploading only new or changed files
rclone sync "$IMG" "$REMOTE/images" \
  --fast-list \
  --transfers 4 \
  --checkers 8 \
  --stats-one-line

# 3. Clean up backups older than KEEP_DAYS days
#    ("|| true" prevents failure if the folder does not exist yet)
rclone delete "$REMOTE/db" --min-age "${KEEP_DAYS}d" || true

echo "=== $(date '+%F %T') Done ==="