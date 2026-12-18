#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v ngrok >/dev/null 2>&1; then
  echo "ngrok Agent v3 is required for the no-custom-domain setup." >&2
  echo "Install it from https://ngrok.com/download, then configure your account token with:" >&2
  echo "  ngrok config add-authtoken <YOUR_NGROK_AUTHTOKEN>" >&2
  exit 2
fi

# Read only non-secret settings. Never source .env as shell code.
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
NGROK_DOMAIN="${NGROK_DOMAIN:-$(python3 - <<'PY'
import re
from pathlib import Path
domain = ""
env_file = Path(".env")
if env_file.is_file():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        match = re.match(r"""^\s*NGROK_DOMAIN\s*=\s*["']?([A-Za-z0-9.-]+)["']?\s*(?:#.*)?$""", line)
        if match:
            domain = match.group(1)
print(domain)
PY
)}"

if [[ ! "$MCP_PORT" =~ ^[0-9]+$ ]] || (( MCP_PORT < 1 || MCP_PORT > 65535 )); then
  echo "Invalid MCP port: $MCP_PORT" >&2
  exit 2
fi

if [[ -n "$NGROK_DOMAIN" ]]; then
  if [[ ! "$NGROK_DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]]; then
    echo "NGROK_DOMAIN must be a hostname only (without scheme or path)." >&2
    exit 2
  fi
  echo "Starting ngrok HTTPS endpoint on https://$NGROK_DOMAIN -> 127.0.0.1:$MCP_PORT"
  exec ngrok http "127.0.0.1:$MCP_PORT" --url "https://$NGROK_DOMAIN"
fi

echo "Starting ngrok HTTPS endpoint on your account's assigned free dev domain."
echo "Upstream: 127.0.0.1:$MCP_PORT ; MCP URL ends with /mcp"
exec ngrok http "127.0.0.1:$MCP_PORT"
