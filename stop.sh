#!/usr/bin/env bash
set -euo pipefail
pkill -f 'python server.py' || true
pkill -f 'cloudflared tunnel --url http://127.0.0.1:8001' || true
echo "Stopped local MCP server/tunnel processes (if running)."
