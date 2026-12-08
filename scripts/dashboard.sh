#!/bin/bash
#
# Local live dashboard of the orchestrator runs (read-only, 127.0.0.1 only).
#
# Usage: dashboard.sh start | stop | status | url | report <run-id>
#   start   starts the server in the background (idempotent), prints its URL
#   stop    stops it
#   status  prints "running <url>" (exit 0) or "stopped" (exit 1)
#   url     prints the URL of a running server (exit 1 when stopped)
#   report  renders <STATE_DIR>/runs/<run-id>/test-report.md to test-report.html, prints its path
# Port: DASHBOARD_PORT of the profile (default 4777); the next free port is used when it is taken.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

export REPO_ROOT FACTORY_ROOT STATE_DIR="${STATE_DIR:-.claude/state/orchestrating-epic-tickets}"
RUN_DIR="$REPO_ROOT/.claude/drupal-factory"
PID_FILE="$RUN_DIR/dashboard.pid"
URL_FILE="$RUN_DIR/dashboard.url"
LOG_FILE="$RUN_DIR/.logs/dashboard.log"
PORT="${DASHBOARD_PORT:-4777}"

running() { [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; }

case "${1:-}" in
  start)
    if running; then echo "$(cat "$URL_FILE")"; exit 0; fi
    mkdir -p "$RUN_DIR/.logs"
    for offset in 0 1 2 3 4 5 6 7 8 9; do
      candidate=$((PORT + offset))
      if python3 -I - "$candidate" <<'PY'
import socket, sys
s = socket.socket()
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
PY
      then
        nohup python3 -I "$(dirname "${BASH_SOURCE[0]}")/dashboard.py" serve --port "$candidate" >"$LOG_FILE" 2>&1 &
        echo $! >"$PID_FILE"
        echo "http://127.0.0.1:$candidate" >"$URL_FILE"
        for _ in 1 2 3 4 5 6 7 8 9 10; do
          if python3 -I -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$candidate/api/runs', timeout=1)" 2>/dev/null; then
            cat "$URL_FILE"; exit 0
          fi
          sleep 0.3
        done
        echo "ERROR: the dashboard did not answer; see $LOG_FILE" >&2; exit 3
      fi
    done
    echo "ERROR: no free port between $PORT and $((PORT + 9))" >&2; exit 3 ;;
  stop)
    if running; then kill "$(cat "$PID_FILE")" 2>/dev/null; rm -f "$PID_FILE" "$URL_FILE"; echo "stopped"; else rm -f "$PID_FILE" "$URL_FILE"; echo "not running"; fi ;;
  status)
    if running; then echo "running $(cat "$URL_FILE")"; else echo "stopped"; exit 1; fi ;;
  url)
    if running; then cat "$URL_FILE"; else exit 1; fi ;;
  report)
    shift
    exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/dashboard.py" report "$@" ;;
  *)
    sed -n '3,12p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
