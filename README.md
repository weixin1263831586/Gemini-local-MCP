# Gemini Local MCP

A small, local-first MCP server for connecting **Gemini Apps Developer Mode** to one local Git workspace.

It exposes:
- `workspace_info`
- `list_files`
- `read_file`
- `search_text` (requires `rg`)
- `git_status`
- `git_diff`
- `write_file` (requires a local confirmation token)
- `run_check` (fixed command catalog; no arbitrary shell)
- Optional `kkagent_*` task tools when the local kkagent MCP endpoint is enabled

## Important compatibility note

Gemini's custom MCP app feature is currently documented by Google as limited to personal Google Accounts in the US, English UI, age 18+, with History enabled. If the custom-app option is missing or the connection is rejected, this may be account/region eligibility rather than a server defect.

Google setup guide:
https://developers.google.com/connected-apps/mcp/dev-mode/usage

## 1. Requirements

- Python 3.11+
- `git`
- `ripgrep` (`rg`) for `search_text`
- `cloudflared` for public HTTPS tunneling
- Your target repository already cloned locally

## 2. Configure

```bash
unzip gemini-local-mcp.zip
cd gemini-local-mcp
cp .env.example .env
```

Edit `.env`:
- `GEMINI_MCP_WORKSPACE`: absolute path of the one repository to expose.
- `GEMINI_MCP_CONFIRM_TOKEN`: random write approval token.

Generate a token:
```bash
openssl rand -hex 24
```

Keep this token private. To disable writes, leave it empty.

## 3. Start local MCP

```bash
chmod +x start.sh start-tunnel.sh stop.sh
./start.sh
```

The MCP endpoint listens only on `127.0.0.1:8001/mcp`.

In another terminal:
```bash
./start-tunnel.sh
```

Copy the generated `https://xxxx.trycloudflare.com` hostname and append `/mcp`.

Do not expose port 8000 directly on your router or bind the MCP server to `0.0.0.0`.

## 4. Connect from Gemini

1. Open Gemini web.
2. Open Settings > Gemini Apps Developer Mode (or https://gemini.google.com/devmode).
3. Choose `+ Create new`.
4. Enter `https://xxxx.trycloudflare.com/mcp`.
5. Connect and inspect the available tool schemas.
6. Test with `@Gemini Local Workspace list the top-level files in my workspace`.

For first validation, test only read-only tools. Then test Git status/diff.

## 5. Test write access

The local confirmation token is required by `write_file`. Provide it to Gemini only when you intentionally authorize a write operation, for example:

> I authorize one write_file operation for README-test.md with this confirmation token: `<TOKEN>`. Do not run any other write operation.

The token is not a substitute for a proper OAuth identity layer. The temporary Cloudflare Quick Tunnel URL is a bearer-like capability: anyone who obtains it can call read-only tools and attempt to use write tools. The write token reduces accidental writes but does not provide strong per-user authentication. Sensitive filenames such as `.env`, private keys and common credential JSON files are blocked from listing/reading/searching; Git diff also excludes common secret-file patterns. This is still a validation build, not a hardened multi-user production gateway. Use a dedicated test worktree and rotate the URL/token after testing.

## 6. Available checks

`run_check` accepts only these names:
- `git_status`
- `git_diff`
- `git_diff_cached`
- `git_recent`
- `pytest`
- `pytest_collect`
- `ruff_check`
- `cargo_test`
- `cargo_fmt_check`
- `npm_test`

`extra_args` is supported only for pytest, e.g. `["tests/test_example.py", "-q"]`.
No generic `exec`, `bash`, or arbitrary shell tool is exposed.

## 7. Local tests

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
```

## 8. Optional kkagent bridge

First validate direct Gemini tools. To add the existing kkagent task lifecycle to the same Gemini MCP endpoint:

Terminal A (same machine):
```bash
export KKAGENT_MCP_HTTP_TOKEN="$(openssl rand -hex 32)"
kkagent mcp serve --http
```

Terminal B: put the exact same token in `.env` as `KKAGENT_MCP_HTTP_TOKEN`, keep `KKAGENT_MCP_URL=http://127.0.0.1:8788/mcp`, and restart `./start.sh`.

The gateway then exposes `kkagent_delegate`, `kkagent_get_progress`, `kkagent_get_result`, `kkagent_continue_task`, `kkagent_cancel`, and `kkagent_list_tasks`. These tools delegate work to kkagent's own configured model; they are optional and may consume a separate model/API quota. Gemini direct tools remain the path where Gemini itself performs the reasoning and individual tool calls.

Do not publish kkagent's port 8788 directly. Only the outer gateway on 127.0.0.1:8001 should be tunneled. The local kkagent service is authenticated with its bearer token.

## Troubleshooting

- `rg: command not found`: install ripgrep.
- Gemini cannot connect: verify the tunnel is still running and the URL ends in `/mcp`.
- Tool schemas are stale: use Sync schema in Developer Mode.
- `401/403`: this starter has no OAuth provider; remove any stale manual OAuth configuration from the test connection.
- `-32602`: inspect the Event Log request and compare arguments with Tool Schemas.
