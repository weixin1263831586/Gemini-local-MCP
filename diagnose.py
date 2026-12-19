#!/usr/bin/env python3
"""Secret-safe health checks for Gemini Local MCP and its ngrok tunnel."""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent


def read_env_file() -> dict[str, str]:
    values: dict[str, str] = {}
    path = ROOT / ".env"
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not match or match.group(1).startswith("#"):
            continue
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[match.group(1)] = value
    return values


def request_status(url: str, timeout: float = 5.0, headers: dict[str, str] | None = None) -> tuple[int | None, str]:
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers.get("content-type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("content-type", "")
    except Exception as exc:  # Report class only; exception text can contain URLs or secrets.
        return None, type(exc).__name__


def report(label: str, ok: bool, detail: str) -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}: {detail}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-only", action="store_true", help="skip public ngrok checks")
    args = parser.parse_args()

    env = read_env_file()
    port = int(os.environ.get("PORT", env.get("PORT", "8001")))
    mode = os.environ.get("GEMINI_MCP_AUTH_MODE", env.get("GEMINI_MCP_AUTH_MODE", "static")).strip().lower()
    workspace = Path(os.environ.get("GEMINI_MCP_WORKSPACE", env.get("GEMINI_MCP_WORKSPACE", "."))).expanduser()
    results: list[bool] = []

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            listening = True
    except OSError:
        listening = False
    results.append(report("MCP listener", listening, f"127.0.0.1:{port}" if listening else f"no listener on 127.0.0.1:{port}"))

    results.append(report("workspace", workspace.is_dir(), "configured directory exists" if workspace.is_dir() else "configured directory is missing"))
    results.append(report("auth mode", mode in {"static", "google_oauth"}, mode if mode in {"static", "google_oauth"} else "unsupported value"))

    if listening and mode == "google_oauth":
        metadata_url = f"http://127.0.0.1:{port}/.well-known/oauth-authorization-server"
        status, content_type = request_status(metadata_url)
        results.append(report("local OAuth discovery", status == 200 and "json" in content_type.lower(), f"HTTP {status}" if status else content_type))
        resource_url = f"http://127.0.0.1:{port}/.well-known/oauth-protected-resource/mcp"
        status, content_type = request_status(resource_url)
        results.append(report("local protected-resource metadata", status == 200 and "json" in content_type.lower(), f"HTTP {status}" if status else content_type))
        # The root protected-resource path is not the MCP resource path; /mcp is expected.
    elif mode == "static":
        print("[INFO] OAuth discovery checks skipped: static mode is not for Gemini Web custom MCP.")

    if not args.local_only and mode == "google_oauth":
        public_origin = os.environ.get("GEMINI_MCP_PUBLIC_BASE_URL", env.get("GEMINI_MCP_PUBLIC_BASE_URL", "")).strip().rstrip("/")
        if not public_origin:
            try:
                with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=2) as response:
                    tunnels = json.load(response).get("tunnels", [])
                public_origin = next((item.get("public_url", "") for item in tunnels if item.get("public_url", "").startswith("https://")), "")
            except Exception:
                public_origin = ""
        parsed = urlsplit(public_origin)
        if parsed.scheme == "https" and parsed.netloc:
            status, content_type = request_status(
                f"{public_origin}/.well-known/oauth-authorization-server",
                headers={"ngrok-skip-browser-warning": "true"},
            )
            results.append(report("public OAuth discovery", status == 200 and "json" in content_type.lower(), f"HTTP {status}" if status else content_type))
            status, content_type = request_status(
                f"{public_origin}/.well-known/oauth-protected-resource/mcp",
                headers={"ngrok-skip-browser-warning": "true"},
            )
            results.append(report("public protected-resource metadata", status == 200 and "json" in content_type.lower(), f"HTTP {status}" if status else content_type))
        else:
            results.append(report("ngrok public origin", False, "not found; start ngrok or set GEMINI_MCP_PUBLIC_BASE_URL"))
    elif not args.local_only and mode == "static":
        print("[INFO] Public OAuth checks skipped: static mode is not for Gemini Web custom MCP.")

    failed = sum(not item for item in results)
    print()
    print(f"Summary: {len(results) - failed}/{len(results)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
