#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -f .env ]]; then echo "Missing .env; copy .env.example and configure it."; exit 2; fi
if [[ ! -d .venv ]]; then python3 -m venv .venv; fi
source .venv/bin/activate
python -m pip install -r requirements.txt
# server.py loads .env with python-dotenv; never source it as shell code.
exec python server.py
