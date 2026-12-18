#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

cat <<'EOF'
If started with ./start-all.sh, press Ctrl+C once in that same terminal.
The launcher stops only the MCP and ngrok child processes it started.

If MCP and the tunnel were started separately, stop each in its own terminal
with Ctrl+C. This script intentionally does not use broad pkill patterns and
never stops unrelated Python, ngrok, cloudflared, or port-8000 services.
EOF
