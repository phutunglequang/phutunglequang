#!/bin/bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_FILE="$PROJECT_ROOT/log/backup.log"
MAX_WAIT_SECONDS=300   # Give up waiting for the network after 5 minutes

cd "$PROJECT_ROOT"

# Wait for an internet connection, then run the backup (runs in the background)
run_backup_when_online() {
  local waited=0
  until curl -s --head --max-time 5 https://www.google.com > /dev/null; do
    if [ "$waited" -ge "$MAX_WAIT_SECONDS" ]; then
      echo "$(date '+%F %T') No internet after ${MAX_WAIT_SECONDS}s, skipping backup." >> "$LOG_FILE"
      return
    fi
    sleep 10
    waited=$((waited + 10))
  done
  "$SCRIPT_DIR/backup.sh" >> "$LOG_FILE" 2>&1
}

run_backup_when_online &

# Start the Streamlit app immediately, without waiting for the backup
# If you use a virtual environment, activate it first, for example:
source "$PROJECT_ROOT/.venv/bin/activate"
exec streamlit run app.py --server.headless true   # replace app.py with your entry file
