# Gemini Local MCP

A local-first MCP gateway that exposes one explicitly configured Git workspace to Gemini Web and other MCP clients.

**For a complete, repeatable deployment, start with [Deployment Guide](docs/DEPLOYMENT.md).**
For errors and recovery steps, see [Troubleshooting](docs/TROUBLESHOOTING.md).

## Quick start

1. Install Python 3.10+, Git, ripgrep and ngrok Agent v3.
2. Clone this repository, create a virtual environment, and install the pinned dependencies:

   ```bash
   git clone https://github.com/weixin1263831586/Gemini-local-MCP.git
   cd Gemini-local-MCP
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   cp .env.example .env
   chmod 600 .env
   ```

3. Configure the ngrok Agent token locally with `ngrok config add-authtoken <YOUR_NGROK_AUTHTOKEN>`.
4. Configure Google OAuth for Gemini Web:

   ```bash
   bash ./configure-gemini-oauth.sh
   ```

5. Set `GEMINI_MCP_WORKSPACE` in `.env` to the absolute path of the one repository Gemini may access.
6. Start both processes:

   ```bash
   chmod +x start.sh start-tunnel.sh start-all.sh stop.sh
   ./start-all.sh
   ```

   `./start-all.sh` now detaches after the local listener is ready: output goes to `./start-all.log`, the launcher PID to `./run/start-all.pid`, and the command returns to your shell. Use `./stop.sh` to stop it and `./stop.sh --status` to inspect it. Use `./start-all.sh --foreground` for the old attached behaviour with Ctrl+C.

7. Add the exact `https://<ngrok-domain>/auth/callback` URI printed by the helper to the Google Cloud OAuth Web Client's **Authorized redirect URIs**.
8. Connect `https://<ngrok-domain>/mcp` as a custom MCP server in Gemini Web. Leave Gemini's downstream client credentials empty when the UI supports Dynamic Client Registration (DCR).

Do not copy secrets into chat, source control, shell command arguments, or Gemini's custom-app client ID/secret fields. The Google OAuth client credentials belong only in the local `.env` file.

## Authentication modes

- `static`: bearer-token authentication for MCP clients that can set an Authorization header. Requires `GEMINI_MCP_AUTH_TOKEN` with at least 32 characters.
- `google_oauth`: OAuth 2.1 authorization-code flow with PKCE, DCR, consent, refresh tokens, and an allowlist of verified Google email addresses. **This mode does not require `GEMINI_MCP_AUTH_TOKEN`.**

Gemini Web custom MCP connections should use `google_oauth`. Static mode is not a workaround for Gemini's OAuth requirements.

## Security boundaries

- The MCP server binds only to `127.0.0.1`; ngrok forwards to that loopback listener. Do not bind the MCP server to `0.0.0.0` or expose port 8001 directly.
- OAuth access is limited to verified accounts listed in `GEMINI_MCP_ALLOWED_GOOGLE_EMAILS`.
- `write_file` requires a separate `GEMINI_MCP_CONFIRM_TOKEN`. Existing-file replacements also require the SHA-256 observed during review; stale writes detected by the pre-write and immediate pre-replace checks are rejected; this is not an atomic lock against external writers.
- Optional convenience: `GEMINI_MCP_AUTO_CONFIRM_WRITES=true` accepts an omitted confirmation token as the configured write token, and `GEMINI_MCP_AUTO_CONFIRM_EXEC=true` does the same for the execution token. Both default to `false`. An explicitly wrong token is still rejected, and the shortcut only works while the matching `*_TOKEN` value is configured; authentication (OAuth allowlist or bearer token) remains the access boundary.
- Checks that execute project code (`pytest`, `pytest_collect`, `cargo_test`, `npm_test`) require a distinct `GEMINI_MCP_EXEC_CONFIRM_TOKEN`. Leave it empty to disable those checks.
- Workspace paths are relative only. Traversal, symlink components, sensitive files and generated directories are blocked.
- No arbitrary shell tool is exposed. `run_check` accepts only a fixed command catalog; pytest accepts relative test selectors, not arbitrary flags.
- kkagent integration is disabled unless explicitly enabled. When enabled, its remote service is a separate execution trust boundary and must be configured with its own least-privilege policy.
- This is a single-user development gateway, not a multi-tenant security boundary. Prefer a dedicated OS account and dedicated Git worktree.

## MCP tools

Read-only tools include `workspace_info`, `list_files`, `read_file`, `search_text`, `git_status`, `git_diff`, `workspace_audit`, and `workspace_review_manifest`. The audit returns a best-effort before/after fingerprint, exact diff truncation metadata, untracked-path coverage and warnings; it is not an atomic filesystem snapshot. The review manifest inventories staged, unstaged and untracked files with bounded metadata and SHA-256 values, but does not replace reading and reviewing the source itself. `read_file` returns `sha256` for the complete file content so any readable file can be rewritten with a valid `expected_sha256`.

Controlled execution uses `run_check`. Project-code execution checks require the separate execution token; static inspection checks do not. `write_file` is separately gated and uses optimistic SHA-256 precondition for existing files: first read the target, calculate its SHA-256, then pass it as `expected_sha256`. For a new file, omit the expected hash or pass `missing`. A stale hash detected by the pre-write and immediate pre-replace checks is rejected. This optimistic check narrows the race window but is not an atomic lock against external writers.

`patch_file` applies one to fifty exact-string replacements to an existing file with the same write confirmation, the same `expected_sha256` precondition, and the same atomic replacement path as `write_file`. Each `old_string` must match exactly once; ambiguous, missing or no-op edits are rejected and nothing is written.

`git_commit` stages only the listed workspace-relative paths and creates one local commit with the supplied message. It requires the write confirmation token, refuses sensitive or escaping paths, never pushes, and returns the new commit id, branch and stat summary.

## Validation

Run unit tests:

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
```

Check the deployment without exposing credentials:

```bash
python3 diagnose.py
```

The diagnostic reports HTTP status codes and endpoint reachability only; it never prints OAuth secrets, tokens, or authorization URLs.

## Further documentation

- [Deployment Guide](docs/DEPLOYMENT.md) — new host setup, Google Cloud OAuth, ngrok, Gemini connection, update and redeployment.
- [Troubleshooting](docs/TROUBLESHOOTING.md) — DCR, OAuth discovery, consent, callback, token exchange, 401 and ngrok errors.


## One-call read-only workspace audit

Gemini clients may ask for separate approvals when a task requires several MCP tools. For common repository reviews, use the composite `workspace_audit` tool: it performs a bounded, read-only status check, returns staged and unstaged diffs separately, lists untracked paths without reading their contents, and can optionally search for source references. This reduces the approval flow to one tool permission while keeping each operation explicit.

Example request:

```text
Call workspace_audit with include_diffs=true, include_untracked=true,
reference_queries=["system-events.js"], and max_diff_chars=60000.
Only inspect information. Do not modify, stage, commit, or delete anything.
```

The tool does not grant permissions or bypass the Gemini client's approval controls. The user still decides whether to allow it once or always. It does not invoke write tools or arbitrary shell commands.


## Review and repair workflow

For a defensible review, call `workspace_review_manifest` first and inspect every returned changed file. Then call `workspace_audit` to obtain staged/unstaged diffs and reference searches. Treat `snapshot_consistent=false`, any truncation flag, skipped sensitive paths, inaccessible files, or manifest truncation as explicit coverage gaps. Re-run the audit if the workspace changes while it is being inspected.

For a repair, read the complete target file section and capture its current SHA-256 before proposing a replacement. The local write confirmation and expected hash are both required for replacing an existing file. Re-run the relevant review and checks after writing. Do not infer that a write or test succeeded from a model-generated plan; rely on the returned tool result and exit code.

## Execution and task boundaries

The MCP gateway does not claim an atomic snapshot or a full agent runtime. It exposes bounded inspection, a structured review inventory, guarded file writes, and a fixed check catalog. Each check returns an execution ID, timestamps, duration, command, exit code and bounded output; each write returns an operation ID and resulting content hash. These are per-operation evidence records, not a durable local event store.

The optional kkagent bridge exposes task delegation, progress, result retrieval, continuation, cancellation and task listing through a separately configured service. Long-running task persistence and the remote approval/runtime guarantees belong to that service and must be verified independently. The local HTTP adapter does not assume the `write_plan` capability that kkagent documents for its tunnel mode. Keep the bridge disabled unless that separate trust boundary has been reviewed.
