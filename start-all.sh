#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
ROOT_DIR="$PWD"

usage() {
  cat <<'EOF'
Usage: ./start-all.sh [--reuse-existing]

Starts the local MCP server (unless explicitly reusing an existing /mcp
listener), waits for its TCP port, then starts the ngrok HTTPS endpoint.
Press Ctrl+C once to stop only the child processes started by this launcher.

--reuse-existing  Reuse an already-listening MCP /mcp endpoint without taking
                  ownership of or stopping that existing server.
EOF
}

REUSE_EXISTING=0
case "${1:-}" in
  "") ;;
  --reuse-existing) REUSE_EXISTING=1 ;;
  -h|--help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

if [[ ! -f "$ROOT_DIR/.env" ]]; then
  echo "Missing .env. Copy .env.example to .env and configure authentication/workspace first." >&2
  exit 2
fi

MCP_PORT="${PORT:-$(python3 - <<'PY'
import re
from pathlib import Path
port = "8001"
for line in Path(".env").read_text(encoding="utf-8").splitlines():
    match = re.match(r"""^\s*PORT\s*=\s*["']?(\d+)["']?\s*(?:#.*)?$""", line)
    if match:
        port = match.group(1)
print(port)
PY
)}"
if [[ ! "$MCP_PORT" =~ ^[0-9]+$ ]] || (( MCP_PORT < 1 || MCP_PORT > 65535 )); then
  echo "Invalid MCP port: $MCP_PORT" >&2
  exit 2
fi

if ! command -v ngrok >/dev/null 2>&1; then
  echo "ngrok Agent v3 is not installed. Install it from https://ngrok.com/download." >&2
  exit 2
fi

MCP_PID=""
TUNNEL_PID=""
cleanup() {
  local exit_code=$?
  trap - EXIT INT TERM
  if [[ -n "$TUNNEL_PID" ]] && kill -0 "$TUNNEL_PID" 2>/dev/null; then
    echo
    echo "Stopping ngrok process started by this launcher (PID $TUNNEL_PID)..."
    kill -TERM "$TUNNEL_PID" 2>/dev/null || true
    wait "$TUNNEL_PID" 2>/dev/null || true
  fi
  if [[ -n "$MCP_PID" ]] && kill -0 "$MCP_PID" 2>/dev/null; then
    echo "Stopping MCP process started by this launcher (PID $MCP_PID)..."
    kill -TERM "$MCP_PID" 2>/dev/null || true
    wait "$MCP_PID" 2>/dev/null || true
  fi
  exit "$exit_code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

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

if port_is_open; then
  if (( REUSE_EXISTING == 0 )); then
    echo "Port $MCP_PORT is already listening. Refusing to start a duplicate MCP server." >&2
    echo "Stop the existing MCP process with Ctrl+C in its current terminal, then run ./start-all.sh." >&2
    echo "Or use ./start-all.sh --reuse-existing to attach the tunnel without taking ownership of that server." >&2
    exit 2
  fi
  if ! python3 - "$MCP_PORT" <<'PY'
import sys, urllib.error, urllib.request
url = f"http://127.0.0.1:{sys.argv[1]}/mcp"
request = urllib.request.Request(url, headers={"Accept": "application/json, text/event-stream"})
try:
    with urllib.request.urlopen(request, timeout=3) as response:
        code = response.status
except urllib.error.HTTPError as error:
    code = error.code
except Exception:
    raise SystemExit(1)
# Auth/method negotiation errors are expected without credentials; 404 means
# this listener does not expose the MCP endpoint at the configured path.
raise SystemExit(0 if code != 404 else 1)
PY
  then
    echo "Port $MCP_PORT is occupied, but /mcp was not verified. Refusing to expose it." >&2
    exit 2
  fi
  echo "Reusing the existing local MCP endpoint on 127.0.0.1:$MCP_PORT (not owned by this launcher)."
else
  echo "Starting MCP server..."
  "$ROOT_DIR/start.sh" &
  MCP_PID=$!

  echo "Waiting for MCP listener on 127.0.0.1:$MCP_PORT..."
  READY=0
  for _ in $(seq 1 180); do
    if ! kill -0 "$MCP_PID" 2>/dev/null; then
      wait "$MCP_PID" || true
      echo "MCP server exited before opening port $MCP_PORT." >&2
      exit 1
    fi
    if port_is_open; then
      READY=1
      break
    fi
    sleep 1
  done
  if (( READY == 0 )); then
    echo "Timed out waiting for MCP listener on port $MCP_PORT." >&2
    exit 1
  fi
  echo "MCP listener is ready."
fi

echo "Starting HTTPS tunnel. ngrok will use the stable free dev domain assigned to your account."
"$ROOT_DIR/start-tunnel.sh" &
TUNNEL_PID=$!
wait "$TUNNEL_PID"
