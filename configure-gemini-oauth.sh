#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$ROOT/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  if [[ ! -f "$ROOT/.env.example" ]]; then
    echo "Missing .env.example; cannot initialize configuration." >&2
    exit 1
  fi
  cp "$ROOT/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi

command -v python3 >/dev/null || { echo "python3 is required." >&2; exit 1; }
command -v openssl >/dev/null || { echo "openssl is required." >&2; exit 1; }
python3 -c 'import dotenv' >/dev/null 2>&1 || {
  echo "python-dotenv is required. Activate the project venv and install requirements.txt first." >&2
  exit 1
}

echo "Configure Gemini Web OAuth for Gemini Local MCP."
echo "Use a Google Cloud OAuth client of type Web application."
echo

read -r -p "Stable public HTTPS origin (e.g. https://example.ngrok-free.dev): " PUBLIC_URL
read -r -p "Google OAuth Web Client ID: " GOOGLE_CLIENT_ID
read -r -s -p "Google OAuth Web Client Secret: " GOOGLE_CLIENT_SECRET
echo
read -r -p "Allowed Google account email(s), comma-separated: " ALLOWED_EMAILS

if [[ "$PUBLIC_URL" != https://* || "$PUBLIC_URL" == */ || "$PUBLIC_URL" == *\?* || "$PUBLIC_URL" == *\#* ]]; then
  echo "PUBLIC_URL must be an HTTPS origin without a trailing slash, path, query, or fragment." >&2
  exit 1
fi
if [[ -z "$GOOGLE_CLIENT_ID" || -z "$GOOGLE_CLIENT_SECRET" || -z "$ALLOWED_EMAILS" ]]; then
  echo "Client ID, client secret, and allowed email list are required." >&2
  exit 1
fi

JWT_SIGNING_KEY="$(openssl rand -hex 32)"
BACKUP="$ENV_FILE.bak.$(date +%Y%m%d%H%M%S)"
cp -p "$ENV_FILE" "$BACKUP"

python3 - "$ENV_FILE" "$PUBLIC_URL" "$GOOGLE_CLIENT_ID" "$GOOGLE_CLIENT_SECRET" "$ALLOWED_EMAILS" "$JWT_SIGNING_KEY" <<'PY'
import sys
from dotenv import set_key

path, public_url, client_id, client_secret, emails, signing_key = sys.argv[1:]
values = {
    "GEMINI_MCP_AUTH_MODE": "google_oauth",
    "GEMINI_MCP_PUBLIC_BASE_URL": public_url,
    "GEMINI_MCP_GOOGLE_CLIENT_ID": client_id,
    "GEMINI_MCP_GOOGLE_CLIENT_SECRET": client_secret,
    "GEMINI_MCP_ALLOWED_GOOGLE_EMAILS": emails,
    "GEMINI_MCP_JWT_SIGNING_KEY": signing_key,
}
for key, value in values.items():
    set_key(path, key, value, quote_mode="always")
PY

chmod 600 "$ENV_FILE"
unset GOOGLE_CLIENT_SECRET JWT_SIGNING_KEY

echo
echo "OAuth configuration written to .env (permissions: 600)."
echo "Backup: $BACKUP"
echo
echo "In Google Cloud Console, add this exact Authorized redirect URI to the Web OAuth client:"
echo "  $PUBLIC_URL/auth/callback"
echo
echo "Keep GEMINI_MCP_CONFIRM_TOKEN separate from OAuth credentials."
echo "Restart the MCP server and verify OAuth discovery before reconnecting Gemini."
