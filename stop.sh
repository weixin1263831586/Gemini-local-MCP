#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
ROOT_DIR="$PWD"
RUN_DIR="$ROOT_DIR/run"
PID_FILE="$RUN_DIR/start-all.pid"

usage() {
  cat <<'EOF'
Usage: ./stop.sh [--status]

Stops the background launcher started by ./start-all.sh and the MCP server and
ngrok tunnel that launcher owns. It reads ./run/start-all.pid, verifies the
recorded PID still belongs to start-all.sh, then sends a single SIGTERM to that
launcher, which stops its own children. It never uses broad pkill/killall
patterns and never stops unrelated Python, ngrok, cloudflared or port-8000
services.

--status, -s   Report the recorded launcher and local listener state only.
EOF
}

STATUS_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --status|-s) STATUS_ONLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

MCP_PORT="${PORT:-$(python3 - <<'PY'
import re
from pathlib import Path
port = "8001"
env_file = Path(".env")
if env_file.is_file():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        match = re.match(r"""^\s*PORT\s*=\s*["']?(\d+)["']?\s*(?:#.*)?$""", line)
        if match:
            port = match.group(1)
print(port)
PY
)}"

port_is_open() {
  python3 - "$MCP_PORT" <<'PY'
import socket, sys
try:
    with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=1):
        raise SystemExit(0)
except OSError:
    raise SystemExit(1)
PY
}

recorded_launcher() {
  [[ -f "$PID_FILE" ]] || return 1
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q 'start-all\.sh' || return 1
  printf '%s\n' "$pid"
}

if (( STATUS_ONLY == 1 )); then
  if launcher="$(recorded_launcher)"; then
    echo "background launcher: running (PID $launcher)"
  else
    echo "background launcher: not running"
  fi
  if port_is_open; then
    echo "local listener 127.0.0.1:$MCP_PORT: open"
  else
    echo "local listener 127.0.0.1:$MCP_PORT: closed"
  fi
  exit 0
fi

if ! launcher="$(recorded_launcher)"; then
  if [[ -f "$PID_FILE" ]]; then
    echo "Removing stale PID file ($PID_FILE)."
    rm -f "$PID_FILE"
  fi
  echo "No background launcher is running."
  if port_is_open; then
    echo "Port $MCP_PORT is still listening, but it was not started by a recorded ./start-all.sh."
    echo "If it runs in a foreground terminal, press Ctrl+C in that terminal."
  fi
  exit 0
fi

echo "Stopping background launcher (PID $launcher)..."
kill -TERM "$launcher" 2>/dev/null || true

STOPPED=0
for _ in $(seq 1 40); do
  if ! kill -0 "$launcher" 2>/dev/null && ! port_is_open; then
    STOPPED=1
    break
  fi
  sleep 1
done

if (( STOPPED == 1 )); then
  rm -f "$PID_FILE"
  echo "Stopped. Port $MCP_PORT is free."
else
  echo "Launcher PID $launcher did not exit within 40s." >&2
  echo "Inspect it with: ps -o pid,ppid,cmd -p $launcher ; ./stop.sh --status" >&2
  exit 1
fi
