#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

REMOTE="gdrive:Backupdata/inventory"
DB=""
IMG=""
BACKUP_FILE=""
FORCE=false
RESTORE_IMAGES=false
STAGE=""
DB_TMP=""

cleanup() {
  if [ -n "$DB_TMP" ]; then
    rm -f "$DB_TMP"
  fi
  if [ -n "$STAGE" ]; then
    rm -rf "$STAGE"
  fi
}
trap cleanup EXIT

usage() {
  cat <<'EOF'
Usage:
  ./scripts/restore.sh [options] <path-to-data-YYYY-MM-DD.db.gz>

Reverse of scripts/backup.sh:
  1. Verifies and decompresses a downloaded SQLite backup (.db.gz)
  2. Checks SQLite integrity (PRAGMA integrity_check)
  3. Saves a copy of any existing database and atomically replaces it
  4. Optionally downloads product images from Google Drive via rclone

Options:
  --db PATH          Destination SQLite file (default: config.toml / env / data/inventory_cache.sqlite3)
  --img PATH         Destination images directory (default: config.toml / env / data/product_images)
  --remote REMOTE    rclone remote path (default: gdrive:Backupdata/inventory)
  --restore-images   Also download product images from Google Drive using rclone copy
  --force            Overwrite an existing database without prompting (a .bak copy is still saved)
  -h, --help         Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --db)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: --db requires a path argument." >&2
        exit 1
      fi
      DB="$2"
      shift 2
      ;;
    --img)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: --img requires a path argument." >&2
        exit 1
      fi
      IMG="$2"
      shift 2
      ;;
    --remote)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: --remote requires a remote path argument." >&2
        exit 1
      fi
      REMOTE="$2"
      shift 2
      ;;
    --restore-images)
      RESTORE_IMAGES=true
      shift
      ;;
    --force)
      FORCE=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      if [ "$#" -gt 1 ]; then
        echo "ERROR: too many positional arguments." >&2
        usage >&2
        exit 1
      fi
      if [ "$#" -eq 1 ]; then
        BACKUP_FILE="$1"
      fi
      break
      ;;
    -*)
      echo "ERROR: unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      if [ -n "$BACKUP_FILE" ]; then
        echo "ERROR: unexpected extra argument: $1" >&2
        usage >&2
        exit 1
      fi
      BACKUP_FILE="$1"
      shift
      ;;
  esac
done

if [ -z "$BACKUP_FILE" ]; then
  echo "ERROR: missing backup file path (.db.gz)." >&2
  usage >&2
  exit 1
fi

if [ ! -f "$BACKUP_FILE" ]; then
  echo "ERROR: backup file not found: $BACKUP_FILE" >&2
  exit 1
fi

if ! command -v gzip >/dev/null 2>&1; then
  echo "ERROR: gzip is not installed." >&2
  exit 1
fi

find_python() {
  if [ -x "$PROJECT_ROOT/.venv/bin/python" ]; then
    printf '%s\n' "$PROJECT_ROOT/.venv/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    command -v python3
  fi
}

resolve_default_paths() {
  local python_bin
  python_bin="$(find_python || true)"

  if [ -n "$python_bin" ] && [ -f "$PROJECT_ROOT/config.py" ]; then
    local resolved
    resolved="$(
      "$python_bin" - "$PROJECT_ROOT" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
import config

db_path = config.resolve_database_path()
img_dir = config.resolve_product_images_dir(database_path=db_path)
print(db_path)
print(img_dir)
PY
    )"
    if [ -z "$DB" ]; then
      DB="$(printf '%s\n' "$resolved" | sed -n '1p')"
    fi
    if [ -z "$IMG" ]; then
      IMG="$(printf '%s\n' "$resolved" | sed -n '2p')"
    fi
  fi

  if [ -z "$DB" ]; then
    DB="$PROJECT_ROOT/data/inventory_cache.sqlite3"
  fi
  if [ -z "$IMG" ]; then
    IMG="$PROJECT_ROOT/data/product_images"
  fi
}

check_sqlite_integrity() {
  local target_db="$1"
  if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "$target_db" 'PRAGMA integrity_check;'
    return
  fi

  local python_bin
  python_bin="$(find_python || true)"
  if [ -z "$python_bin" ]; then
    echo "ERROR: neither sqlite3 nor python3 is available to verify the database." >&2
    exit 1
  fi

  "$python_bin" - "$target_db" <<'PY'
import sqlite3
import sys
from contextlib import closing

with closing(sqlite3.connect(sys.argv[1])) as connection:
    rows = connection.execute("PRAGMA integrity_check;").fetchall()
print("\n".join(str(row[0]) for row in rows))
PY
}

resolve_default_paths

echo "=== $(date '+%F %T') Starting restore ==="
echo "Backup file : $BACKUP_FILE"
echo "Target DB   : $DB"
echo "Target IMG  : $IMG"

# 1. Validate the gzip archive before decompressing
if ! gzip -t "$BACKUP_FILE"; then
  echo "ERROR: backup archive is corrupted or not a valid gzip file: $BACKUP_FILE" >&2
  exit 1
fi

STAGE="$(mktemp -d)"

# 2. Decompress to staging area (keeps the original .gz file intact)
echo "Decompressing backup..."
gzip -dc "$BACKUP_FILE" > "$STAGE/data.db"

# 3. Verify SQLite database integrity
echo "Checking SQLite integrity..."
INTEGRITY="$(check_sqlite_integrity "$STAGE/data.db")"
if [ "$INTEGRITY" != "ok" ]; then
  echo "ERROR: restored database failed integrity check: $INTEGRITY" >&2
  exit 1
fi

# 4. Protect any existing database before overwriting
if [ -e "$DB" ]; then
  if [ "$FORCE" != true ]; then
    if [ -t 0 ]; then
      echo "WARNING: Make sure the Streamlit app is stopped before replacing the database."
      read -r -p "Database already exists at $DB. Overwrite (a backup copy will be kept)? [y/N] " REPLY
      case "$REPLY" in
        [yY]|[yY][eE][sS]) ;;
        *)
          echo "Restore cancelled."
          exit 0
          ;;
      esac
    else
      echo "ERROR: database already exists at $DB. Stop the app and re-run with --force to overwrite." >&2
      exit 1
    fi
  fi

  TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
  OLD_BACKUP="${DB}.bak-${TIMESTAMP}"
  cp -p "$DB" "$OLD_BACKUP"
  echo "Saved existing database copy to: $OLD_BACKUP"

  for suffix in -wal -shm; do
    if [ -f "${DB}${suffix}" ]; then
      mv -f "${DB}${suffix}" "${OLD_BACKUP}${suffix}"
      echo "Moved existing sidecar file to: ${OLD_BACKUP}${suffix}"
    fi
  done
fi

# 5. Move verified database into place atomically
mkdir -p "$(dirname "$DB")"
DB_TMP="${DB}.restore-$$.tmp"
cp "$STAGE/data.db" "$DB_TMP"
chmod 644 "$DB_TMP"
mv -f "$DB_TMP" "$DB"
DB_TMP=""
echo "Restored database to: $DB"

# 6. Restore product images (optional)
if [ "$RESTORE_IMAGES" = true ]; then
  if ! command -v rclone >/dev/null 2>&1; then
    echo "ERROR: rclone is not installed. Cannot restore images from $REMOTE/images" >&2
    exit 1
  fi
  mkdir -p "$IMG"
  echo "Restoring images from $REMOTE/images -> $IMG"
  rclone copy "$REMOTE/images" "$IMG" \
    --fast-list \
    --transfers 4 \
    --checkers 8 \
    --stats-one-line
else
  echo "Note: Product images were not modified."
  echo "      To also restore images from Drive, re-run with --restore-images or run:"
  echo "      rclone copy \"$REMOTE/images\" \"$IMG\" --fast-list --transfers 4 --checkers 8"
fi

echo "=== $(date '+%F %T') Restore done ==="
