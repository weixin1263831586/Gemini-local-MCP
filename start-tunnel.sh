#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v cloudflared >/dev/null || { echo "cloudflared is required."; exit 2; }

# Read only the two non-secret tunnel settings with python-dotenv; never source .env.
TUNNEL_NAME="${CLOUDFLARE_TUNNEL_NAME:-}"
TUNNEL_CONFIG="${CLOUDFLARE_TUNNEL_CONFIG:-}"
if [[ -z "$TUNNEL_NAME" && -x .venv/bin/python && -f .env ]]; then
  TUNNEL_NAME="$(.venv/bin/python -c 'from dotenv import dotenv_values; print(dotenv_values(".env").get("CLOUDFLARE_TUNNEL_NAME") or "")')"
fi
if [[ -z "$TUNNEL_CONFIG" && -x .venv/bin/python && -f .env ]]; then
  TUNNEL_CONFIG="$(.venv/bin/python -c 'from dotenv import dotenv_values; print(dotenv_values(".env").get("CLOUDFLARE_TUNNEL_CONFIG") or "")')"
fi

if [[ -n "$TUNNEL_NAME" ]]; then
  TUNNEL_CONFIG="${TUNNEL_CONFIG:-$HOME/.cloudflared/config.yml}"
  TUNNEL_CONFIG="${TUNNEL_CONFIG/#\~/$HOME}"
  [[ -f "$TUNNEL_CONFIG" ]] || {
    echo "Named tunnel config not found: $TUNNEL_CONFIG"
    echo "Create it under ~/.cloudflared/config.yml or set CLOUDFLARE_TUNNEL_CONFIG."
    exit 2
  }
  echo "Starting named Cloudflare Tunnel: $TUNNEL_NAME"
  exec cloudflared tunnel --config "$TUNNEL_CONFIG" run "$TUNNEL_NAME"
fi

echo "Starting a temporary Quick Tunnel to 127.0.0.1:8001. Append /mcp to the generated URL."
echo "Quick Tunnel URLs change after restart; use a named tunnel for OAuth callbacks."
echo "Stop with Ctrl+C."
exec cloudflared tunnel --url http://127.0.0.1:8001
