#!/usr/bin/env bash
set -euo pipefail
command -v cloudflared >/dev/null || { echo "cloudflared is required."; exit 2; }
echo "Starting a Quick Tunnel to 127.0.0.1:8001. Append /mcp to the generated URL."
echo "Quick Tunnel URLs are temporary. Stop with Ctrl+C."
exec cloudflared tunnel --url http://127.0.0.1:8001
