# Troubleshooting Runbook

This runbook separates OAuth protocol failures from ordinary unauthenticated MCP probes and tunnel transport failures. Collect status codes and sanitized logs; never share secrets, authorization codes, complete callback URLs, or token values.

## 1. First-pass diagnostic

Keep the MCP and ngrok processes running. In a second terminal:

```bash
cd ~/services/gemini-local-mcp
source .venv/bin/activate
python3 diagnose.py
sudo ss -lntp | grep -E ':8001|:4040'
```

Expected listeners are the Python MCP process on `127.0.0.1:8001` and ngrok's local inspection API on `127.0.0.1:4040`. Your configured port may differ.

The MCP process may be running in a terminal rather than systemd. An empty `journalctl -u gemini-local-mcp` therefore does not prove the process is down. Read the terminal where `start-all.sh` was launched. Do not assume a service name or kill an unknown Python process.

## 2. Error reference

### Gemini says the authentication method is unsupported

Likely cause: the server is running in `static` bearer-token mode.

- Gemini Web custom MCP expects OAuth discovery and OAuth authorization.
- Set `GEMINI_MCP_AUTH_MODE=google_oauth` using `configure-gemini-oauth.sh`.
- Restart the MCP process after changing `.env`.
- Do not disable authentication or expose the port publicly.

### `Client Not Registered`

This means the OAuth authorization server did not recognize the downstream client ID in its registration state.

Check:

1. The server is running the intended deployment and not an older process on the same port.
2. `/.well-known/oauth-authorization-server` advertises the correct `registration_endpoint`.
3. The registration request to `POST /register` receives HTTP 201.
4. The same active OAuth server instance handles the subsequent authorization and token requests.
5. Avoid running two server processes or switching public origins during a single authorization attempt.

If Gemini retains stale connection state, remove the old custom app association in Gemini, reconnect to the same stable `/mcp` URL and let it register again. Do not manually invent client IDs or edit OAuth database state without evidence.

### Discovery returns 404

Use the exact paths:

- Authorization server: `/.well-known/oauth-authorization-server`
- Protected resource for this MCP endpoint: `/.well-known/oauth-protected-resource/mcp`

The bare `/.well-known/oauth-protected-resource` path is not the resource-specific URL observed for this `/mcp` deployment and may return 404. Do not treat that one path as proof of a broken OAuth server.

If the correct paths return 404, verify `GEMINI_MCP_AUTH_MODE=google_oauth`, inspect the startup line for `auth_mode=google_oauth`, and confirm the process on the configured port is the newly started process.

### `/mcp` returns 401 during curl or browser probing

An unauthenticated request to a protected MCP endpoint is expected to return 401. A 401 on a naked `GET /mcp` or `HEAD /mcp` does not mean OAuth is broken.

Check the resource metadata URL and then perform a real Gemini OAuth flow. Do not test with an empty or fabricated bearer token.

### `ERR_NGROK_3004`

This ngrok error indicates the gateway did not receive a valid complete response from its local upstream for that request. It is a transport/upstream symptom, not a diagnosis of which OAuth handler failed.

Check in order:

1. Confirm the MCP listener is still present on `127.0.0.1:<PORT>`.
2. Confirm ngrok is online and forwards to that exact port.
3. Run `python3 diagnose.py` and compare local versus public discovery.
4. Inspect the MCP process terminal for a Python traceback at the time of the failure.
5. Inspect ngrok request logs for the exact path and status at the same timestamp.
6. Retry the authorization only after local and public discovery are healthy.

Do not immediately rotate OAuth credentials, change redirect allowlists, restart the host, or kill all Python processes. Preserve the failing timestamp and sanitized traceback first.

A browser can display an error for one navigation while later MCP tool synchronization or calls succeed. Treat a successful authenticated tool call as stronger end-to-end evidence than a transient page error. The cause of a prior 3004 should still be identified from the corresponding upstream logs before claiming it was fixed.

### Google consent succeeds but Gemini tools do not appear

Look for the full protocol sequence:

- `POST /register` → normally 201.
- `GET /authorize` → redirect/consent flow.
- Google callback `/auth/callback` → successful completion, no unhandled exception.
- `POST /token` → successful token exchange.
- MCP initialize and `tools/list` → successful authenticated requests.

If the consent page returns 200 but the callback or token exchange fails, inspect the MCP terminal traceback. A successful consent-page response alone does not prove token issuance.

### Google callback URI mismatch

The Google Cloud Web OAuth client must contain the exact callback printed by the helper:

```text
https://<stable-public-domain>/auth/callback
```

Add it under **Authorized redirect URIs**, not Authorized JavaScript origins. Do not append `/mcp`, and do not use a different ngrok Quick Tunnel hostname.

### OAuth mode fails because a static token is missing

Google OAuth mode does not use the static bearer token. Current branch startup validation requires `GEMINI_MCP_AUTH_TOKEN` only when `GEMINI_MCP_AUTH_MODE=static`. Update to the hardened branch and restart. Do not insert a fake static token just to satisfy OAuth startup.

## 3. Log collection checklist

Collect only:

- Timestamp and timezone.
- `sudo ss -lntp` output for the configured MCP and ngrok ports.
- HTTP status and content type for the two correct discovery endpoints, locally and publicly.
- Sanitized MCP traceback with secrets and query parameters removed.
- ngrok request method, path and status; redact authorization codes, state values, client secrets and token values.
- The server startup line showing auth mode and endpoint (no environment dump).

Never share `.env`, Google Client Secret, ngrok authtoken, JWT signing key, static bearer token, write confirmation token, access/refresh token, authorization code, PKCE verifier, or full OAuth callback URL.

## 4. What constitutes success

A deployment is verified only when all of these are true:

1. Local and public OAuth discovery return valid JSON at the correct paths.
2. Gemini successfully registers its downstream client.
3. Google sign-in and callback complete.
4. Gemini obtains an access token and initializes the MCP session.
5. Gemini discovers tools and invokes at least `workspace_info` and `git_status`.
6. The workspace path and Git status match the host.
7. Read-only validation completes without changing files.

A saved custom app or visible tool list confirms association/discovery progress, but the real tool invocation is the end-to-end acceptance test.
