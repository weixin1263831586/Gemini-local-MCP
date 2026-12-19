# Deployment and Redeployment Guide

This guide deploys Gemini Local MCP on an Ubuntu workstation or server and connects it to Gemini Web using Google OAuth and an ngrok HTTPS tunnel. It is written for repeatable colleague onboarding and later host replacement.

## 1. Architecture and prerequisites

Request flow:

```text
Gemini Web custom MCP
  -> HTTPS ngrok public origin
  -> 127.0.0.1:8001/mcp (FastMCP)
  -> one configured local Git workspace
```

OAuth flow:

```text
Gemini DCR / PKCE client
  -> this server's OAuthProxy (/authorize, /register, /token)
  -> Google Accounts (/auth/callback)
  -> consent and token issuance
  -> Gemini calls /mcp with the issued access token
```

Required:

- Ubuntu 22.04/24.04 or a compatible Linux host.
- Python 3.10 or newer, Git, curl, OpenSSL and ripgrep.
- ngrok Agent v3 and an ngrok account with an assigned HTTPS dev domain.
- A Google Cloud project and OAuth Client ID of type **Web application**.
- A Google account that is included in the configured email allowlist.
- Network access from the host to Google OAuth endpoints and ngrok.

Use a dedicated Linux account and, preferably, a dedicated Git worktree. This gateway is intended for one trusted operator/workspace, not multi-tenant isolation.

## 2. Install system dependencies

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates python3 python3-venv python3-pip openssl ripgrep
python3 --version
git --version
rg --version
```

Install ngrok Agent v3 using the current official instructions:

https://ngrok.com/download

Configure the agent token interactively on the host:

```bash
ngrok config add-authtoken <YOUR_NGROK_AUTHTOKEN>
```

Replace the placeholder with your ngrok authtoken in the private terminal. Never commit the token, put it in a shared script, or paste it into a chat.

Start ngrok once to confirm the agent can authenticate, then stop it before proceeding:

```bash
ngrok version
ngrok config check
```

The free account's assigned dev domain is stable for that account. Find it in the ngrok dashboard under Domains. Do not use a rotating Quick Tunnel URL for a Google OAuth redirect URI.

## 3. Clone and install the application

```bash
mkdir -p ~/services
cd ~/services
git clone https://github.com/weixin1263831586/Gemini-local-MCP.git gemini-local-mcp
cd ~/services/gemini-local-mcp
git checkout fix/harden-gemini-local-mcp-20261218
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

If the team adopts a later stable release, use the approved branch or tag rather than copying a developer's uncommitted working directory.

## 4. Configure the workspace

Edit `.env` using a terminal editor:

```bash
nano .env
```

Set the absolute path of the one repository Gemini is allowed to access:

```dotenv
GEMINI_MCP_WORKSPACE=/home/your-user/path/to/your-git-worktree
PORT=8001
GEMINI_MCP_AUTH_MODE=google_oauth
GEMINI_MCP_CONFIRM_TOKEN=
GEMINI_MCP_EXEC_CONFIRM_TOKEN=
```

Keep `GEMINI_MCP_CONFIRM_TOKEN` empty for a read-only deployment. If controlled file writing is later required, generate a separate token and configure it locally. It must not equal any other authentication secret.

Keep `GEMINI_MCP_EXEC_CONFIRM_TOKEN` empty unless there is a reviewed need to run project code. If enabled, generate a separate 32-byte token with `openssl rand -hex 32`; it must differ from the HTTP and write-confirmation tokens. This token is required for pytest (including collection), cargo test and npm test. Static inspection commands do not require it.

The server binds to loopback only. Do not change the host to `0.0.0.0`.

## 5. Create the Google OAuth Web client

In Google Cloud Console:

1. Select the intended Cloud project.
2. Configure the OAuth consent screen / Google Auth Platform branding and audience as required by your organization.
3. Create an OAuth client with application type **Web application**.
4. Do not add the ngrok origin as an Authorized JavaScript origin; this is a server-side OAuth callback.
5. Keep the Client ID and Client Secret private. The setup helper asks for them without echoing the secret.

Official Google OAuth/MCP guidance:
- https://developers.google.com/connected-apps/mcp/oauth
- https://developers.google.com/connected-apps/mcp/dev-mode/usage

## 6. Configure OAuth with the guided helper

With the project virtual environment active:

```bash
cd ~/services/gemini-local-mcp
source .venv/bin/activate
bash ./configure-gemini-oauth.sh
```

Enter:

- Stable public HTTPS origin, for example `https://your-assigned-name.ngrok-free.dev` (origin only; no path and no trailing slash).
- Google OAuth Web Client ID.
- Google OAuth Web Client Secret (input is hidden).
- Comma-separated allowed Google account email addresses.

The helper:

- Backs up the existing `.env`.
- Sets `GEMINI_MCP_AUTH_MODE=google_oauth`.
- Writes the upstream Google OAuth credentials and verified-email allowlist.
- Generates a persistent JWT signing key.
- Sets `.env` permissions to mode 600.

**Important distinction:** Google Client ID/Secret are upstream credentials used by this server to authenticate users with Google. They are not Gemini's downstream MCP client credentials. In Gemini's custom-app connection screen, leave client ID/secret empty when DCR is supported. Do not paste the Google Client Secret into Gemini.

After the helper prints the callback URI, open Google Cloud Console → APIs & Services / Google Auth Platform → Clients → your Web application client → Authorized redirect URIs. Add the exact URI:

```text
https://your-assigned-name.ngrok-free.dev/auth/callback
```

Save the Google Cloud client. The URI must match exactly, including scheme, hostname and path. Do not add `/mcp` to this callback.

Verify file permissions and ensure no secret file is tracked:

```bash
stat -c '%a %n' .env
git check-ignore .env
```

Expected permission is `600`; `.env` should be ignored by Git.

## 7. Start MCP and ngrok

Make launcher scripts executable:

```bash
chmod +x start.sh start-tunnel.sh start-all.sh stop.sh
```

Start both processes in one persistent terminal or terminal multiplexer:

```bash
./start-all.sh
```

`./start-all.sh` detaches by default: it starts the MCP process, waits for the local listener, then starts ngrok and returns to your shell. Output is appended to `./start-all.log`, the launcher PID is recorded in `./run/start-all.pid`, and `./stop.sh` stops exactly that launcher (the launcher stops its own MCP and ngrok children). `./stop.sh --status` reports whether the recorded launcher and local listener are alive.

Use `./start-all.sh --foreground` to keep the previous attached behaviour, where Ctrl+C in that terminal stops only the child processes started by the launcher.

Do not launch a second MCP process on the same port. If an existing MCP process is intentionally managed elsewhere, verify it first and use:

```bash
./start-all.sh --reuse-existing
```

Reuse mode does not own or stop the existing MCP process. Do not use broad commands such as `pkill python` or `killall ngrok`.

## 8. Validate server and tunnel before connecting Gemini

Open a second terminal on the host:

```bash
cd ~/services/gemini-local-mcp
source .venv/bin/activate
python3 diagnose.py
```

For local-only validation:

```bash
python3 diagnose.py --local-only
```

In Google OAuth mode, the expected endpoints are:

| Endpoint | Expected result |
|---|---|
| `http://127.0.0.1:8001/.well-known/oauth-authorization-server` | HTTP 200 JSON |
| `http://127.0.0.1:8001/.well-known/oauth-protected-resource/mcp` | HTTP 200 JSON |
| `https://<domain>/.well-known/oauth-authorization-server` | HTTP 200 JSON |
| `https://<domain>/.well-known/oauth-protected-resource/mcp` | HTTP 200 JSON |
| `https://<domain>/mcp` without a token | Usually HTTP 401; this is expected |

The protected-resource metadata URL includes the MCP resource path `/mcp`. A request to the bare `/.well-known/oauth-protected-resource` path may return 404 and is not, by itself, a deployment failure.

An unauthenticated `GET` or `HEAD /mcp` returning 401 is also not proof of failure. The meaningful checks are OAuth discovery, DCR, authorization, callback, token exchange and a real authenticated MCP tool call.

The OAuth authorization-server metadata should advertise the authorization, token and registration endpoints and PKCE S256 support.

## 9. Connect Gemini Web

In the Gemini Web account that supports custom MCP apps / Developer Mode:

1. Open the custom app / MCP connection workflow.
2. Add the MCP server URL: `https://<your-ngrok-domain>/mcp`.
3. Use OAuth / automatic registration. Do not configure a static bearer token.
4. If the form offers client ID and client secret fields for the downstream MCP client, leave them empty when DCR is available.
5. Complete Google's sign-in using an account included in `GEMINI_MCP_ALLOWED_GOOGLE_EMAILS`.
6. Review the application consent screen and approve the requested access.
7. Save and associate the custom app with a Gemini conversation.

The custom app should synchronize and expose the server's tools. A tool approval prompt is a Gemini permission setting, separate from Google OAuth sign-in. Choose one-time permission while validating; grant persistent permission only if that matches your organization's policy.

## 10. End-to-end acceptance test

In Gemini Web, ask:

```text
请调用 workspace_info，检查当前 MCP 服务连接的工作区信息。
然后调用 git_status，返回当前工作区的 Git 分支和修改状态。
只读取信息，不要修改任何文件。
```

Acceptance criteria:

- Gemini explicitly invokes `workspace_info` and `git_status`; it does not merely answer from model knowledge.
- The returned workspace path matches `GEMINI_MCP_WORKSPACE`.
- The returned branch and dirty-file list match the real Git worktree.
- No write, staging, checkout, reset or cleanup operation occurs.

Next, validate `list_files`, `read_file`, `search_text`, and both staged and unstaged `git_diff`. Start a code review with `workspace_review_manifest` so staged, unstaged and untracked changed files are inventoried separately. Then call `workspace_audit` with explicit `include_diffs`, `include_untracked`, `reference_queries`, and `max_diff_chars` arguments.

The audit returns `schema_version=2`, an `audit_id`, HEAD and before/after fingerprints, diff byte/character counts, exact truncation flags, untracked coverage counts, and warnings. `snapshot_consistent=true` means the before/after fingerprints matched; it is a best-effort consistency check, not an atomic filesystem snapshot. A false value, truncation, skipped path, or manifest limit is a review coverage gap and requires follow-up. Sensitive path names are not returned in the audit status summary.

For an existing-file replacement, first inspect the file and pass the exact SHA-256 as `expected_sha256` to `write_file`; stale writes detected by the pre-write and immediate pre-replace checks are rejected. This optimistic check narrows the race window but is not an atomic lock against external writers. New files may omit the expected hash. Code-executing checks require the separate execution token. These gates do not bypass Gemini's client-side tool approval. Only enable write or execution capability after the read-only workflow is trusted.

Each `run_check` response includes an `execution_id`, start/end timestamps, duration, exact command, exit code, pass/fail result and bounded output. Each successful `write_file` response includes an `operation_id`, previous hash and resulting SHA-256. These are per-operation receipts; they are not a durable local task database. If kkagent is enabled, its delegate/progress/result/continue/cancel/list tools provide the long-running task lifecycle through the separate kkagent service. Verify that service's own approval mode, persistence and workspace isolation independently.

## 11. Update and redeploy

Before updating, preserve the current `.env` and note the deployed branch and commit:

```bash
cd ~/services/gemini-local-mcp
git status --short --branch
git rev-parse HEAD
cp -p .env .env.backup.$(date +%Y%m%d%H%M%S)
```

Stop the launcher with `./stop.sh` (or Ctrl+C in its terminal if it was started with `--foreground`). Then:

```bash
git fetch origin
git checkout fix/harden-gemini-local-mcp-20261218
git pull --ff-only origin fix/harden-gemini-local-mcp-20261218
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m compileall -q server.py diagnose.py tests
python -m unittest discover -s tests -v
python3 diagnose.py --local-only
./start-all.sh
```

Do not overwrite a modified `.env`. The update procedure should not require re-running the OAuth helper if the public domain and Google OAuth client remain unchanged. Keep the same JWT signing key: rotating it invalidates previously issued server-side tokens and requires clients to authorize again.

If moving to a new host or changing the ngrok domain, configure the new ngrok agent, update the public origin through the helper, add the newly printed `/auth/callback` URI to Google Cloud, and reconnect the Gemini custom app. Keep the old deployment available until the new one passes the end-to-end acceptance test.

## 12. Operational notes

- `./start-all.sh` runs detached by default and records its PID in `./run/start-all.pid`; follow `./start-all.log` for output and use `./stop.sh` to stop. For boot-time unattended use, configure a reviewed systemd unit or process supervisor instead; do not run duplicate launchers.
- Keep `.env` mode 600 and backups equally restricted.
- Never put OAuth credentials, ngrok tokens, JWT signing keys, bearer tokens or authorization codes in Git, issue reports, screenshots or chat logs.
- Limit the Google email allowlist to named operators.
- Leave writes disabled unless there is a clear operational need.
- Use a dedicated worktree so Gemini cannot accidentally operate on a developer's active, dirty worktree.
- Recheck the ngrok assigned domain and Google redirect URI after account/domain changes.
