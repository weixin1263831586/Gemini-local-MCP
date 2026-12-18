#!/usr/bin/env bash
set -euo pipefail
command -v cloudflared >/dev/null || {
  echo "cloudflared is required. Install it from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
  exit 2
}
echo "Starting a temporary Cloudflare Quick Tunnel to localhost:8001."
echo "Copy the https://*.trycloudflare.com URL and append /mcp in Gemini."
echo "Keep this terminal open. Stop with Ctrl+C."
cloudflared tunnel --url http://127.0.0.1:8001
