from __future__ import annotations
import fnmatch, hashlib, hmac, json, os, re, secrets, shlex, stat, subprocess, time, uuid
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any
from dotenv import load_dotenv
load_dotenv(Path(__file__).with_name(".env"), override=False)
from fastmcp import FastMCP
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.oauth_proxy import OAuthProxy
from fastmcp.server.auth.providers.google import GoogleTokenVerifier
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
try:
    from kkagent_adapter import register_kkagent_tools
except ImportError:
    register_kkagent_tools = None

APP_NAME = "Gemini Local Workspace"
WORKSPACE = Path(os.environ.get("GEMINI_MCP_WORKSPACE", ".")).expanduser().resolve()
AUTH_MODE = os.environ.get("GEMINI_MCP_AUTH_MODE", "static").strip().lower()
AUTH_TOKEN = os.environ.get("GEMINI_MCP_AUTH_TOKEN", "").strip()
CONFIRM_TOKEN = os.environ.get("GEMINI_MCP_CONFIRM_TOKEN", "").strip()
EXEC_CONFIRM_TOKEN = os.environ.get("GEMINI_MCP_EXEC_CONFIRM_TOKEN", "").strip()
# Optional convenience: when true, an empty confirmation token is accepted as the
# configured local token. Explicit wrong tokens are still rejected, and the OAuth
# allowlist remains the authentication boundary. Default is off (fail closed).
AUTO_CONFIRM_WRITES = os.environ.get("GEMINI_MCP_AUTO_CONFIRM_WRITES", "false").strip().lower() == "true"
AUTO_CONFIRM_EXEC = os.environ.get("GEMINI_MCP_AUTO_CONFIRM_EXEC", "false").strip().lower() == "true"
PORT = int(os.environ.get("PORT", "8001"))

def _positive_int(name: str, default: int, maximum: int) -> int:
    try: value = int(os.environ.get(name, str(default)))
    except ValueError as exc: raise RuntimeError(f"{name} must be an integer.") from exc
    if not 1 <= value <= maximum: raise RuntimeError(f"{name} must be between 1 and {maximum}.")
    return value

MAX_READ_BYTES = _positive_int("GEMINI_MCP_MAX_READ_BYTES", 300000, 10000000)
MAX_WRITE_BYTES = _positive_int("GEMINI_MCP_MAX_WRITE_BYTES", 200000, 2000000)
MAX_SEARCH_MATCHES = _positive_int("GEMINI_MCP_MAX_SEARCH_MATCHES", 200, 2000)
IGNORE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", "dist", "build", ".next"}
BLOCKED_DIRS = {".ssh", ".aws", ".gnupg"}
BLOCKED_NAMES = {".netrc", ".npmrc", ".pypirc", "id_rsa", "id_ed25519", "authorized_keys", "known_hosts", "credentials.json", "service-account.json", "secrets.json"}
BLOCKED_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".p8", ".secret", ".token"}
SENSITIVE_NAME = re.compile(r"(^|[._-])(secret|secrets|credential|credentials|token|tokens)([._-]|$)", re.IGNORECASE)
KKAGENT_ENABLED = (
    register_kkagent_tools is not None
    and os.environ.get("KKAGENT_ENABLED", "false").strip().lower() == "true"
)
CHECKS: dict[str, list[str]] = {
    "git_status": ["git", "status", "--short", "--branch"],
    "git_diff": ["git", "diff", "--no-ext-diff", "--"],
    "git_diff_cached": ["git", "diff", "--cached", "--no-ext-diff", "--"],
    "git_recent": ["git", "log", "-8", "--oneline", "--decorate"],
    "pytest": ["python3", "-m", "pytest", "-q"],
    "pytest_collect": ["python3", "-m", "pytest", "--collect-only", "-q"],
    "ruff_check": ["ruff", "check", "."],
    "cargo_test": ["cargo", "test"],
    "cargo_fmt_check": ["cargo", "fmt", "--all", "--", "--check"],
    "npm_test": ["npm", "test", "--", "--runInBand"],
}
# Static bearer credentials are required only by static mode. Gemini Web uses
# the OAuth proxy and must not depend on an unrelated static token being present.
if AUTH_MODE == "static":
    if len(AUTH_TOKEN) < 32:
        raise RuntimeError("GEMINI_MCP_AUTH_TOKEN is required in static mode (32+ chars); generate with openssl rand -hex 32.")
    if CONFIRM_TOKEN and hmac.compare_digest(CONFIRM_TOKEN, AUTH_TOKEN):
        raise RuntimeError("HTTP auth and write-confirmation tokens must be different.")
elif AUTH_MODE != "google_oauth":
    raise RuntimeError("GEMINI_MCP_AUTH_MODE must be 'static' or 'google_oauth'.")
if EXEC_CONFIRM_TOKEN:
    if len(EXEC_CONFIRM_TOKEN) < 32:
        raise RuntimeError("GEMINI_MCP_EXEC_CONFIRM_TOKEN must contain at least 32 characters.")
    if hmac.compare_digest(EXEC_CONFIRM_TOKEN, AUTH_TOKEN) or hmac.compare_digest(EXEC_CONFIRM_TOKEN, CONFIRM_TOKEN):
        raise RuntimeError("Execution confirmation token must differ from HTTP and write-confirmation tokens.")
if not WORKSPACE.is_dir(): raise RuntimeError(f"GEMINI_MCP_WORKSPACE is not a directory: {WORKSPACE}")
if not 1 <= PORT <= 65535: raise RuntimeError("PORT must be between 1 and 65535.")

class AllowlistedGoogleTokenVerifier(GoogleTokenVerifier):
    """Verify Google identity tokens and restrict MCP access to configured accounts."""

    def __init__(self, allowed_emails: set[str]):
        super().__init__(required_scopes=["openid", "email"])
        self.allowed_emails = {email.casefold() for email in allowed_emails}

    async def verify_token(self, token: str) -> AccessToken | None:
        access = await super().verify_token(token)
        if access is None:
            return None
        user_data = access.claims.get("google_user_data") or {}
        email = str(user_data.get("email") or access.claims.get("email") or "").strip().casefold()
        verified = user_data.get("verified_email")
        if not email or email not in self.allowed_emails or verified is not True:
            return None
        return access


def _parse_allowed_google_emails(raw: str) -> set[str]:
    emails = {item.strip().casefold() for item in raw.split(",") if item.strip()}
    if not emails or any(not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", item) for item in emails):
        raise RuntimeError("GEMINI_MCP_ALLOWED_GOOGLE_EMAILS must contain one or more valid email addresses.")
    return emails


def _build_auth_provider():
    if AUTH_MODE == "static":
        if len(AUTH_TOKEN) < 32:
            raise RuntimeError("GEMINI_MCP_AUTH_TOKEN is required (32+ chars); generate with openssl rand -hex 32.")
        if CONFIRM_TOKEN and hmac.compare_digest(CONFIRM_TOKEN, AUTH_TOKEN):
            raise RuntimeError("HTTP auth and write-confirmation tokens must be different.")
        return StaticTokenVerifier(
            tokens={AUTH_TOKEN: {"client_id": "gemini-local-workspace", "scopes": ["workspace:access"]}},
            required_scopes=["workspace:access"],
        )

    if AUTH_MODE != "google_oauth":
        raise RuntimeError("GEMINI_MCP_AUTH_MODE must be 'static' or 'google_oauth'.")

    public_base_url = os.environ.get("GEMINI_MCP_PUBLIC_BASE_URL", "").strip().rstrip("/")
    parsed = urlsplit(public_base_url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise RuntimeError("GEMINI_MCP_PUBLIC_BASE_URL must be a stable HTTPS origin without a path, query, or fragment.")

    google_client_id = os.environ.get("GEMINI_MCP_GOOGLE_CLIENT_ID", "").strip()
    google_client_secret = os.environ.get("GEMINI_MCP_GOOGLE_CLIENT_SECRET", "").strip()
    if not google_client_id or not google_client_secret:
        raise RuntimeError("Google OAuth mode requires GEMINI_MCP_GOOGLE_CLIENT_ID and GEMINI_MCP_GOOGLE_CLIENT_SECRET.")

    signing_key = os.environ.get("GEMINI_MCP_JWT_SIGNING_KEY", "").strip()
    if len(signing_key) < 32:
        raise RuntimeError("GEMINI_MCP_JWT_SIGNING_KEY must contain at least 32 characters.")
    allowed_emails = _parse_allowed_google_emails(
        os.environ.get("GEMINI_MCP_ALLOWED_GOOGLE_EMAILS", "")
    )

    verifier = AllowlistedGoogleTokenVerifier(allowed_emails)
    # Gemini's official OAuth redirect URI families. Do not widen this allowlist.
    gemini_redirect_uris = [
        "https://oauth-redirect.googleusercontent.com/r/*",
        "https://oauth-redirect-sandbox.googleusercontent.com/r/*",
        "https://oauth-redirect-test.googleusercontent.com/r/*",
        "https://oauth-redirect.googleusercontent.com/a/*",
        "https://oauth-redirect-sandbox.googleusercontent.com/a/*",
        "https://oauth-redirect-test.googleusercontent.com/a/*",
    ]
    return OAuthProxy(
        upstream_authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
        upstream_token_endpoint="https://oauth2.googleapis.com/token",
        upstream_client_id=google_client_id,
        upstream_client_secret=google_client_secret,
        token_verifier=verifier,
        base_url=public_base_url,
        redirect_path="/auth/callback",
        allowed_client_redirect_uris=gemini_redirect_uris,
        valid_scopes=["openid", "email"],
        forward_pkce=True,
        extra_authorize_params={"access_type": "offline", "prompt": "consent"},
        jwt_signing_key=signing_key,
        require_authorization_consent=True,
    )


auth = _build_auth_provider()
mcp = FastMCP(APP_NAME, auth=auth, instructions=(
    "One local Git workspace only. HTTP bearer authentication is mandatory. "
    "Inspect with read-only tools first. Writes require a separate confirmation token. "
    "No arbitrary shell tool is exposed; run_check accepts only named checks."
))

def _inside_workspace(raw: str) -> Path:
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ValueError("Path must be a non-empty workspace-relative path.")
    supplied = Path(raw)
    if supplied.is_absolute(): raise ValueError("Absolute paths are not accepted.")
    current = WORKSPACE
    for part in supplied.parts:
        if part in ("", "."): continue
        if part == "..": raise ValueError("Path traversal is not allowed.")
        current = current / part
        if current.is_symlink(): raise PermissionError("Symlink paths are not accessible through MCP.")
    resolved = current.resolve(strict=False)
    try: resolved.relative_to(WORKSPACE)
    except ValueError as exc: raise ValueError("Path escapes the configured workspace.") from exc
    return resolved

def _is_sensitive(relative: Path) -> bool:
    for part in relative.parts:
        lower = part.lower()
        if lower in IGNORE_DIRS or lower in BLOCKED_DIRS or lower in BLOCKED_NAMES or lower.startswith(".env"):
            return True
        if Path(lower).suffix in BLOCKED_SUFFIXES or SENSITIVE_NAME.search(lower): return True
    return False

def _require_accessible(raw: str) -> Path:
    target = _inside_workspace(raw)
    if _is_sensitive(target.relative_to(WORKSPACE)):
        raise PermissionError("Sensitive or generated paths are blocked from MCP access.")
    return target

def _open_parent_directory(raw: str, *, create: bool = False) -> tuple[int, str]:
    """Open a workspace-relative parent using directory descriptors and O_NOFOLLOW."""
    _require_accessible(raw)
    supplied = Path(raw)
    name = supplied.name
    if name in ("", ".", ".."):
        raise ValueError("A file path inside the workspace is required.")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    fd = os.open(WORKSPACE, flags)
    try:
        for part in supplied.parts[:-1]:
            if part in ("", ".", ".."):
                raise ValueError("Invalid workspace path component.")
            try:
                next_fd = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, mode=0o755, dir_fd=fd)
                except FileExistsError:
                    # Another creator won the race; O_NOFOLLOW below still validates it.
                    pass
                next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, name
    except BaseException:
        os.close(fd)
        raise

def _rg_exclusion_globs() -> list[str]:
    """Return case-insensitive ripgrep globs matching the path access policy."""
    patterns = [
        "**/.env*", "**/.ssh/**", "**/.aws/**", "**/.gnupg/**",
        "**/*.pem", "**/*.key", "**/*.p12", "**/*.pfx", "**/*.p8",
        "**/*.secret", "**/*.token", "**/id_rsa", "**/id_ed25519",
        "**/authorized_keys", "**/known_hosts", "**/credentials.json",
        "**/service-account.json", "**/secrets.json", "**/.netrc",
        "**/.npmrc", "**/.pypirc", "**/*credential*", "**/*secret*",
        "**/*token*",
    ]
    patterns.extend(f"**/{name}/**" for name in sorted(IGNORE_DIRS | BLOCKED_DIRS))
    return patterns


def _git_sensitive_pathspecs() -> list[str]:
    """Git pathspec exclusions aligned with _is_sensitive, including root and nested paths."""
    patterns = [
        "*.env*", "*.ssh/**", "*.aws/**", "*.gnupg/**",
        "*.pem", "*.key", "*.p12", "*.pfx", "*.p8",
        "*.secret", "*.token", "*id_rsa", "*id_ed25519",
        "*authorized_keys", "*known_hosts", "*credentials.json",
        "*service-account.json", "*secrets.json", "*.netrc",
        "*.npmrc", "*.pypirc", "*credential*", "*secret*",
        "*token*",
    ]
    patterns.extend(f"*{name}/**" for name in sorted(IGNORE_DIRS | BLOCKED_DIRS))
    return [f":(exclude,icase){pattern}" for pattern in patterns]

def _token_matches(token: str, expected: str) -> bool:
    """Constant-time comparison that tolerates non-ASCII input without raising."""
    if not isinstance(token, str):
        return False
    try:
        return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    except (TypeError, ValueError):
        return False

def _require_write_confirmation(token: str) -> None:
    if not CONFIRM_TOKEN: raise PermissionError("Writes are disabled; configure GEMINI_MCP_CONFIRM_TOKEN.")
    if token and _token_matches(token, CONFIRM_TOKEN):
        return
    if not token and AUTO_CONFIRM_WRITES:
        return
    raise PermissionError("Write denied: confirmation token is missing or invalid.")

def _require_execution_confirmation(token: str) -> None:
    if not EXEC_CONFIRM_TOKEN:
        raise PermissionError("Code-executing checks are disabled; configure GEMINI_MCP_EXEC_CONFIRM_TOKEN.")
    if token and _token_matches(token, EXEC_CONFIRM_TOKEN):
        return
    if not token and AUTO_CONFIRM_EXEC:
        return
    raise PermissionError("Execution denied: confirmation token is missing or invalid.")

def _run_git(args: list[str], max_output: int = 80000) -> str:
    if not (WORKSPACE / ".git").exists(): raise RuntimeError("Configured workspace is not a Git repository.")
    proc = subprocess.run(["git", *args], cwd=WORKSPACE, capture_output=True, text=True, timeout=30, check=False)
    if proc.returncode: raise RuntimeError((proc.stderr or proc.stdout or "git failed").strip()[:4000])
    return proc.stdout if len(proc.stdout) <= max_output else proc.stdout[:max_output] + "\n...[truncated]"

@mcp.tool()
def workspace_info() -> dict[str, Any]:
    """Return configured workspace and enabled capabilities."""
    return {"workspace": str(WORKSPACE), "exists": WORKSPACE.is_dir(),
        "git_repository": (WORKSPACE / ".git").exists(), "write_enabled": bool(CONFIRM_TOKEN),
        "http_auth_enabled": True, "max_read_bytes": MAX_READ_BYTES, "max_write_bytes": MAX_WRITE_BYTES,
        "execution_enabled": bool(EXEC_CONFIRM_TOKEN),
        "auto_confirm_writes": AUTO_CONFIRM_WRITES,
        "auto_confirm_exec": AUTO_CONFIRM_EXEC,
        "execution_checks": ["pytest", "pytest_collect", "cargo_test", "npm_test"],
        "checks": sorted(CHECKS), "kkagent_enabled": KKAGENT_ENABLED}

@mcp.tool()
def list_files(path: str = ".", pattern: str = "*", limit: int = 300) -> dict[str, Any]:
    """List non-sensitive files below a workspace-relative directory."""
    base = _require_accessible(path)
    if not base.is_dir(): raise ValueError("Directory does not exist.")
    if not isinstance(pattern, str) or len(pattern) > 200 or "/" in pattern or "\\" in pattern:
        raise ValueError("pattern must be a filename glob of at most 200 characters.")
    limit = max(1, min(int(limit), 1000)); items = []; truncated = False
    for current, dirs, names in os.walk(base, followlinks=False):
        current_path = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".tox")
            and not (current_path / d).is_symlink()
            and not _is_sensitive((current_path / d).relative_to(WORKSPACE)))
        for name in sorted(names):
            p = current_path / name
            if p.is_symlink() or not p.is_file(): continue
            relpath = p.relative_to(WORKSPACE)
            if _is_sensitive(relpath): continue
            rel = relpath.as_posix()
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(rel, pattern):
                items.append(rel)
                if len(items) > limit: truncated = True; break
        if truncated: break
    return {"files": items[:limit], "count": min(len(items), limit), "truncated": truncated}

def _read_workspace_bytes(raw: str) -> tuple[str, bytes]:
    """Read one bounded regular UTF-8 file via directory-descriptor opens."""
    parent_fd, name = _open_parent_directory(raw)
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NONBLOCK", 0)
        fd = os.open(name, flags, dir_fd=parent_fd)
        try:
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("Target must be a regular file.")
            if metadata.st_size > MAX_READ_BYTES:
                raise ValueError(f"File is {metadata.st_size} bytes; limit is {MAX_READ_BYTES}.")
            with os.fdopen(fd, "rb") as handle:
                data = handle.read(MAX_READ_BYTES + 1)
            if len(data) > MAX_READ_BYTES:
                raise ValueError(f"File exceeds {MAX_READ_BYTES} bytes.")
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
    finally:
        os.close(parent_fd)
    if b"\x00" in data:
        raise ValueError("Binary file is not supported.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("File is not valid UTF-8 text.") from exc
    return text, data

@mcp.tool()
def read_file(path: str, start_line: int = 1, end_line: int = 400) -> dict[str, Any]:
    """Read a bounded UTF-8 text file; returns the full-content sha256 for expected writes."""
    text, data = _read_workspace_bytes(path)
    lines = text.splitlines()
    start = max(1, int(start_line))
    requested_end = max(start, int(end_line))
    end = min(requested_end, start + 999, len(lines))
    return {"path": Path(path).as_posix(), "total_lines": len(lines),
        "sha256": hashlib.sha256(data).hexdigest(),
        "start_line": start, "end_line": end,
        "content": "\n".join(f"{i}: {lines[i-1]}" for i in range(start, end+1))}

@mcp.tool()
def search_text(query: str, path: str = ".", glob: str = "*", case_insensitive: bool = False, limit: int = 100) -> dict[str, Any]:
    """Search with ripgrep while excluding secrets, symlinks and generated trees."""
    if not isinstance(query, str) or not query or len(query) > 500: raise ValueError("query must contain 1-500 characters.")
    if not isinstance(glob, str) or len(glob) > 200: raise ValueError("glob is too long.")
    base = _require_accessible(path)
    if not base.exists(): raise ValueError("Search path does not exist.")
    limit = max(1, min(int(limit), MAX_SEARCH_MATCHES))
    cmd = ["rg", "--line-number", "--no-heading", "--color", "never", "--no-messages",
        "--no-follow", "--max-columns", "500", "--max-columns-preview", "--glob", glob]
    for item in _rg_exclusion_globs():
        cmd += ["--iglob", f"!{item}"]
    if case_insensitive: cmd.append("--ignore-case")
    cmd += ["--max-count", "100", "--", query, str(base)]
    try: proc = subprocess.run(cmd, cwd=WORKSPACE, capture_output=True, text=True, timeout=30, check=False)
    except FileNotFoundError as exc: raise RuntimeError("ripgrep (rg) is required for search_text.") from exc
    except subprocess.TimeoutExpired as exc: raise TimeoutError("Search exceeded 30 seconds.") from exc
    if proc.returncode not in (0, 1): raise RuntimeError((proc.stderr or "rg failed").strip()[:4000])
    lines = proc.stdout.splitlines()
    return {"matches": lines[:limit], "count": min(len(lines), limit), "truncated": len(lines) > limit}

@mcp.tool()
def git_status() -> str:
    """Return a path-redacted Git status summary. Use workspace_review_manifest for visible file names."""
    raw = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=WORKSPACE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False,
    )
    if raw.returncode:
        raise RuntimeError((raw.stderr or raw.stdout).decode("utf-8", "replace")[:4000])
    entries = [entry for entry in raw.stdout.split(b"\x00") if entry]
    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], max_output=4096).strip()
    untracked = sum(1 for entry in entries if entry[:2] == b"??")
    return (
        f"## {branch}\\n"
        f"changed_entries: {len(entries)}\\n"
        f"untracked_entries: {untracked}\\n"
        "paths: redacted; call workspace_review_manifest for policy-filtered paths"
    )

@mcp.tool()
def git_diff(staged: bool = False, path: str = "") -> str:
    """Return bounded diff, excluding sensitive file patterns."""
    cmd = ["diff", "--no-ext-diff", "--no-renames"]
    if staged: cmd.append("--cached")
    cmd.append("--")
    if path: cmd.append(_require_accessible(path).relative_to(WORKSPACE).as_posix())
    cmd += _git_sensitive_pathspecs()
    return _run_git(cmd, max_output=120000)

@mcp.tool()
def workspace_audit(
    include_diffs: bool = True,
    include_untracked: bool = True,
    reference_queries: list[str] | None = None,
    max_diff_chars: int = 60000,
) -> dict[str, Any]:
    """Return a bounded audit with before/after consistency evidence.

    The fingerprint is a best-effort consistency check, not an atomic filesystem
    snapshot. A mismatch means the result must be treated as mixed-state evidence.
    """
    if not isinstance(include_diffs, bool) or not isinstance(include_untracked, bool):
        raise ValueError("include_diffs and include_untracked must be booleans.")
    if not isinstance(max_diff_chars, int) or isinstance(max_diff_chars, bool):
        raise ValueError("max_diff_chars must be an integer.")
    max_diff_chars = max(10000, min(max_diff_chars, 120000))
    queries = reference_queries or []
    if not isinstance(queries, list) or len(queries) > 10:
        raise ValueError("reference_queries must contain at most 10 strings.")
    for query in queries:
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ValueError("Each reference query must contain 1-200 characters.")

    def git_bytes(args: list[str], *, limit: int = 16 * 1024 * 1024) -> bytes:
        proc = subprocess.run(
            ["git", *args], cwd=WORKSPACE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=30, check=False,
        )
        if proc.returncode:
            message = (proc.stderr or proc.stdout).decode("utf-8", "replace")
            raise RuntimeError((message or "git command failed").strip()[:4000])
        if len(proc.stdout) > limit:
            raise RuntimeError(f"Git audit input exceeded the {limit}-byte safety limit.")
        return proc.stdout

    sensitive_specs = _git_sensitive_pathspecs()

    def capture_diff(staged: bool) -> dict[str, Any]:
        args = ["diff", "--no-ext-diff", "--no-renames", "--binary"]
        if staged:
            args.append("--cached")
        args += ["--", *sensitive_specs]
        raw = git_bytes(args, limit=32 * 1024 * 1024)
        decoded = raw.decode("utf-8", "replace")
        return {
            "content": decoded[:max_diff_chars],
            "bytes_total": len(raw),
            "chars_total": len(decoded),
            "bytes_returned": len(decoded[:max_diff_chars].encode("utf-8")),
            "chars_returned": min(len(decoded), max_diff_chars),
            "truncated": len(decoded) > max_diff_chars,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }

    def snapshot() -> dict[str, Any]:
        head_proc = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=WORKSPACE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False,
        )
        head = (
            head_proc.stdout.decode("ascii", "replace").strip()
            if head_proc.returncode == 0 else "UNBORN"
        )
        branch_proc = subprocess.run(
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=WORKSPACE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False,
        )
        branch_name = (
            branch_proc.stdout.decode("utf-8", "replace").strip()
            if branch_proc.returncode == 0 else "DETACHED"
        )
        status_raw = git_bytes(
            ["status", "--porcelain=v1", "-z", "--untracked-files=all"], limit=8 * 1024 * 1024
        )
        status_entries = [entry for entry in status_raw.split(b"\x00") if entry]
        untracked_status_count = sum(1 for entry in status_entries if entry[:2] == b"??")
        staged_raw = git_bytes(["diff", "--cached", "--no-ext-diff", "--no-renames", "--binary", "--", *sensitive_specs], limit=32 * 1024 * 1024)
        unstaged_raw = git_bytes(["diff", "--no-ext-diff", "--no-renames", "--binary", "--", *sensitive_specs], limit=32 * 1024 * 1024)
        untracked_raw = git_bytes(
            ["ls-files", "--others", "--exclude-standard", "-z"], limit=8 * 1024 * 1024
        )
        visible = []
        skipped_sensitive = 0
        skipped_unavailable = 0
        metadata = []
        for raw_path in untracked_raw.split(b"\x00"):
            if not raw_path:
                continue
            path_text = raw_path.decode("utf-8", "surrogateescape")
            relative = Path(path_text)
            try:
                if relative.is_absolute() or _is_sensitive(relative):
                    skipped_sensitive += 1
                    continue
                target = _require_accessible(path_text)
                info = target.lstat()
                if not stat.S_ISREG(info.st_mode):
                    skipped_unavailable += 1
                    continue
                visible.append(relative.as_posix())
                metadata.append((relative.as_posix(), info.st_size, info.st_mtime_ns, info.st_ino))
            except (OSError, ValueError, PermissionError):
                skipped_unavailable += 1
        payload = {
            "head": head,
            "branch": branch_name,
            "status_sha256": hashlib.sha256(status_raw).hexdigest(),
            "changed_entries": len(status_entries),
            "untracked_status_entries": untracked_status_count,
            "staged_sha256": hashlib.sha256(staged_raw).hexdigest(),
            "unstaged_sha256": hashlib.sha256(unstaged_raw).hexdigest(),
            "untracked_metadata": metadata,
        }
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return {
            "head": head,
            "branch": branch_name,
            "fingerprint": fingerprint,
            "status_sha256": payload["status_sha256"],
            "status_summary": {
                "changed_entries": payload["changed_entries"],
                "untracked_entries": payload["untracked_status_entries"],
            },
            "untracked_files": visible,
            "untracked_count": len(visible),
            "untracked_sensitive_skipped": skipped_sensitive,
            "untracked_unavailable_skipped": skipped_unavailable,
        }

    audit_id = uuid.uuid4().hex
    started_at = time.time()
    before = snapshot()
    staged = capture_diff(True) if include_diffs else None
    unstaged = capture_diff(False) if include_diffs else None
    searches = []
    for query in queries:
        searches.append({
            "query": query,
            "result": search_text(query=query, limit=MAX_SEARCH_MATCHES),
        })
    after = snapshot()
    finished_at = time.time()
    consistent = before["fingerprint"] == after["fingerprint"]

    result: dict[str, Any] = {
        "schema_version": 2,
        "audit_id": audit_id,
        "started_at_unix": started_at,
        "finished_at_unix": finished_at,
        "duration_ms": round((finished_at - started_at) * 1000),
        "workspace": str(WORKSPACE),
        "branch_before": before["branch"],
        "branch_after": after["branch"],
        "head_before": before["head"],
        "head_after": after["head"],
        "snapshot_fingerprint_before": before["fingerprint"],
        "snapshot_fingerprint_after": after["fingerprint"],
        "snapshot_consistent": consistent,
        "consistency_guarantee": "best_effort_before_after_fingerprint_not_atomic",
        "status": (
            f"HEAD {before['head']}\\n"
            f"changed_entries: {before['status_summary']['changed_entries']}\\n"
            f"untracked_entries: {before['status_summary']['untracked_entries']}"
        ),
        "untracked_files": before["untracked_files"][:2000] if include_untracked else [],
        "untracked_count": before["untracked_count"] if include_untracked else 0,
        "untracked_returned_count": min(before["untracked_count"], 2000) if include_untracked else 0,
        "untracked_truncated": bool(include_untracked and before["untracked_count"] > 2000),
        "untracked_sensitive_skipped": before["untracked_sensitive_skipped"] if include_untracked else 0,
        "untracked_unavailable_skipped": before["untracked_unavailable_skipped"] if include_untracked else 0,
        "reference_searches": searches,
        "read_only": True,
        "coverage": {
            "staged_diff": "included" if include_diffs else "not_requested",
            "unstaged_diff": "included" if include_diffs else "not_requested",
            "untracked_paths": "included" if include_untracked else "not_requested",
            "reference_searches": "included" if queries else "not_requested",
            "untracked_path_limit": 2000,
            "git_capture_limit_bytes": 32 * 1024 * 1024,
        },
        "warnings": [] if consistent else [
            "Workspace state changed during the audit; treat returned sections as mixed-state evidence and rerun."
        ],
    }
    if include_diffs and staged is not None and unstaged is not None:
        result["staged_diff"] = staged["content"]
        result["unstaged_diff"] = unstaged["content"]
        result["diff_metadata"] = {
            "staged": {key: value for key, value in staged.items() if key != "content"},
            "unstaged": {key: value for key, value in unstaged.items() if key != "content"},
        }
        result["diffs_truncated"] = staged["truncated"] or unstaged["truncated"]
    return result


@mcp.tool()
def workspace_review_manifest(max_files: int = 500) -> dict[str, Any]:
    """Inventory every visible staged, unstaged and untracked file for a review.

    Returns metadata and content hashes, not file contents. Use read_file for
    bounded source inspection. Sensitive paths are counted but never disclosed.
    """
    if not isinstance(max_files, int) or isinstance(max_files, bool):
        raise ValueError("max_files must be an integer.")
    max_files = max(1, min(max_files, 1000))

    def names(args: list[str]) -> list[str]:
        proc = subprocess.run(
            ["git", *args], cwd=WORKSPACE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=30, check=False,
        )
        if proc.returncode:
            raise RuntimeError((proc.stderr or proc.stdout).decode("utf-8", "replace")[:4000])
        if len(proc.stdout) > 8 * 1024 * 1024:
            raise RuntimeError("Review manifest input exceeded the 8 MiB safety limit.")
        return [
            item.decode("utf-8", "surrogateescape")
            for item in proc.stdout.split(b"\x00") if item
        ]

    specs = _git_sensitive_pathspecs()
    staged = set(names(["diff", "--cached", "--name-only", "-z", "--no-renames", "--", *specs]))
    unstaged = set(names(["diff", "--name-only", "-z", "--no-renames", "--", *specs]))
    deleted = set(names(["diff", "--cached", "--name-only", "--diff-filter=D", "-z", "--no-renames", "--", *specs]))
    deleted.update(names(["diff", "--name-only", "--diff-filter=D", "-z", "--no-renames", "--", *specs]))
    untracked = set(names(["ls-files", "--others", "--exclude-standard", "-z"]))
    all_paths = sorted(staged | unstaged | untracked | deleted)
    entries = []
    sensitive_skipped = 0
    unavailable_skipped = 0
    oversized = 0
    for raw in all_paths:
        relative = Path(raw)
        try:
            if relative.is_absolute() or _is_sensitive(relative):
                sensitive_skipped += 1
                continue
            target = _require_accessible(raw)
            if raw in deleted and not target.exists():
                entries.append({
                    "path": relative.as_posix(), "staged": raw in staged,
                    "unstaged": raw in unstaged, "untracked": raw in untracked,
                    "deleted": True, "size_bytes": None, "mtime_ns": None,
                    "sha256": None, "hash_omitted": False,
                })
                continue
            parent_fd, name = _open_parent_directory(raw)
            try:
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                fd = os.open(name, flags, dir_fd=parent_fd)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode):
                        unavailable_skipped += 1
                        continue
                    digest = None
                    if info.st_size <= 2 * 1024 * 1024:
                        hasher = hashlib.sha256()
                        with os.fdopen(fd, "rb") as handle:
                            fd = -1
                            for chunk in iter(lambda: handle.read(65536), b""):
                                hasher.update(chunk)
                        digest = hasher.hexdigest()
                    else:
                        oversized += 1
                    entries.append({
                        "path": relative.as_posix(),
                        "staged": raw in staged,
                        "unstaged": raw in unstaged,
                        "untracked": raw in untracked,
                        "deleted": raw in deleted,
                        "size_bytes": info.st_size,
                        "mtime_ns": info.st_mtime_ns,
                        "sha256": digest,
                        "hash_omitted": info.st_size > 2 * 1024 * 1024,
                    })
                finally:
                    if fd >= 0:
                        os.close(fd)
            finally:
                os.close(parent_fd)
        except (OSError, ValueError, PermissionError):
            unavailable_skipped += 1

    visible_total = len(entries)
    returned = entries[:max_files]
    return {
        "schema_version": 1,
        "files": returned,
        "visible_changed_file_count": visible_total,
        "returned_file_count": len(returned),
        "truncated": visible_total > max_files,
        "sensitive_paths_skipped": sensitive_skipped,
        "unavailable_paths_skipped": unavailable_skipped,
        "hash_omitted_oversized_files": oversized,
        "read_only": True,
        "coverage": "visible_git_changed_files; sensitive and inaccessible paths are excluded",
    }

@mcp.tool()
def write_file(
    path: str,
    content: str,
    confirmation_token: str = "",
    expected_sha256: str = "",
) -> dict[str, Any]:
    """Atomically create/replace one UTF-8 file with an optimistic SHA-256 stale-write check."""
    _require_write_confirmation(confirmation_token)
    _require_accessible(path)
    if Path(path).name in ("", ".", ".."):
        raise ValueError("Target must be a file path inside the workspace.")
    if not isinstance(content, str):
        raise ValueError("content must be text.")
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        raise ValueError(f"Content exceeds {MAX_WRITE_BYTES} bytes.")

    parent_fd, name = _open_parent_directory(path, create=True)
    temporary = f".gemini-mcp-{secrets.token_hex(12)}"
    try:
        def current_digest() -> tuple[str | None, int]:
            try:
                current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None, 0
            if not stat.S_ISREG(current.st_mode):
                raise ValueError("Target must be a regular file; symlinks are not accepted.")
            read_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            read_fd = os.open(name, read_flags, dir_fd=parent_fd)
            try:
                metadata = os.fstat(read_fd)
                if not stat.S_ISREG(metadata.st_mode):
                    raise ValueError("Target must remain a regular file.")
                digest = hashlib.sha256()
                with os.fdopen(read_fd, "rb") as handle:
                    read_fd = -1
                    for chunk in iter(lambda: handle.read(65536), b""):
                        digest.update(chunk)
                return digest.hexdigest(), stat.S_IMODE(metadata.st_mode)
            finally:
                if read_fd >= 0:
                    os.close(read_fd)

        initial_digest, initial_mode = current_digest()
        if initial_digest is not None:
            if not expected_sha256 or not hmac.compare_digest(expected_sha256, initial_digest):
                raise RuntimeError("Existing file changed or expected_sha256 is missing; read it again before writing.")
            mode = initial_mode
        else:
            if expected_sha256 not in ("", "missing"):
                raise RuntimeError("Target does not exist; expected_sha256 must be empty or 'missing'.")
            mode = 0o666

        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(temporary, flags, mode, dir_fd=parent_fd)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            try:
                os.unlink(temporary, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
            raise

        # Optimistic SHA-256 precondition immediately before rename to prevent lost updates.
        latest_digest, _ = current_digest()
        if latest_digest != initial_digest:
            raise RuntimeError("Target changed while the write was being prepared; refusing to overwrite it.")
        os.replace(temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        os.close(parent_fd)

    return {
        "operation_id": uuid.uuid4().hex,
        "written": True,
        "path": Path(path).as_posix(),
        "bytes": len(encoded),
        "previous_sha256": initial_digest,
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }

@mcp.tool()
def patch_file(
    path: str,
    edits: list[dict[str, str]],
    confirmation_token: str = "",
    expected_sha256: str = "",
) -> dict[str, Any]:
    """Apply exact-string replacements to an existing UTF-8 file with a stale-write check.

    Each old_string must match exactly once in the current content. The result is
    written atomically through the same guarded path as write_file.
    """
    _require_write_confirmation(confirmation_token)
    _require_accessible(path)
    if not isinstance(edits, list) or not 1 <= len(edits) <= 50:
        raise ValueError("edits must contain between 1 and 50 replacement objects.")
    text, data = _read_workspace_bytes(path)
    current_digest = hashlib.sha256(data).hexdigest()
    if not expected_sha256 or not hmac.compare_digest(expected_sha256, current_digest):
        raise RuntimeError("Existing file changed or expected_sha256 is missing; read it again before patching.")
    updated = text
    for index, edit in enumerate(edits):
        if not isinstance(edit, dict) or set(edit) != {"old_string", "new_string"}:
            raise ValueError(f"edits[{index}] must contain exactly old_string and new_string.")
        old = edit["old_string"]
        new = edit["new_string"]
        if not isinstance(old, str) or not isinstance(new, str):
            raise ValueError(f"edits[{index}] values must be strings.")
        if not old:
            raise ValueError(f"edits[{index}].old_string must not be empty.")
        matches = updated.count(old)
        if matches != 1:
            raise ValueError(f"edits[{index}].old_string matched {matches} times; exactly one match is required.")
        updated = updated.replace(old, new, 1)
    if updated == text:
        raise ValueError("Patch produced no change.")
    result = write_file.fn(path, updated, confirmation_token, expected_sha256=current_digest)
    result["patched"] = True
    result["edits_applied"] = len(edits)
    return result

@mcp.tool()
def git_commit(
    paths: list[str],
    message: str,
    confirmation_token: str = "",
) -> dict[str, Any]:
    """Stage only the listed workspace-relative paths and create one local commit (never pushes)."""
    _require_write_confirmation(confirmation_token)
    if not isinstance(paths, list) or not 1 <= len(paths) <= 200:
        raise ValueError("paths must contain between 1 and 200 workspace-relative paths.")
    if not isinstance(message, str) or not message.strip() or len(message) > 2000:
        raise ValueError("message must contain 1-2000 characters.")
    if "\x00" in message:
        raise ValueError("message contains an invalid character.")
    if not (WORKSPACE / ".git").exists():
        raise RuntimeError("Configured workspace is not a Git repository.")
    cleaned: list[str] = []
    for raw in paths:
        if not isinstance(raw, str):
            raise ValueError("Every path must be a string.")
        _require_accessible(raw)
        relative = Path(raw).as_posix()
        if relative in ("", ".") or Path(relative).name in ("", ".", ".."):
            raise ValueError("Paths must name files or directories inside the workspace.")
        if relative not in cleaned:
            cleaned.append(relative)
    _run_git(["add", "--", *cleaned])
    _run_git(["commit", "-m", message, "--", *cleaned])
    commit = _run_git(["rev-parse", "HEAD"]).strip()
    try:
        branch = _run_git(["symbolic-ref", "--quiet", "--short", "HEAD"]).strip()
    except RuntimeError:
        branch = "DETACHED"
    summary = _run_git(["show", "--stat", "--oneline", "--no-color", "HEAD"])
    return {"committed": True, "commit": commit, "branch": branch,
        "paths": cleaned, "message": message, "summary": summary}

_PYTEST_SELECTOR = re.compile(r"^[A-Za-z0-9_./:-]+$")
def _validate_pytest_selectors(extra_args: list[str]) -> list[str]:
    if len(extra_args) > 20: raise ValueError("At most 20 pytest selectors are allowed.")
    result = []
    for arg in extra_args:
        if not isinstance(arg, str) or not arg or len(arg) > 200 or arg.startswith("-") or not _PYTEST_SELECTOR.fullmatch(arg):
            raise ValueError("Only relative pytest file/node selectors are accepted; flags are blocked.")
        file_part = arg.split("::", 1)[0]
        if file_part in ("", ".") or Path(file_part).is_absolute() or ".." in Path(file_part).parts:
            raise ValueError("Pytest selectors must remain inside the workspace.")
        _inside_workspace(file_part); result.append(arg)
    return result

@mcp.tool()
def run_check(
    check_name: str,
    extra_args: list[str] | None = None,
    execution_confirmation_token: str = "",
) -> dict[str, Any]:
    """Run one fixed check; checks that execute project code require a separate local token."""
    if check_name not in CHECKS: raise ValueError(f"Unknown check. Allowed: {', '.join(sorted(CHECKS))}")
    if check_name in {"pytest", "pytest_collect", "cargo_test", "npm_test"}:
        _require_execution_confirmation(execution_confirmation_token)
    execution_id = uuid.uuid4().hex
    started_at = time.time()
    args = extra_args or []
    if not isinstance(args, list): raise ValueError("extra_args must be a list.")
    if check_name in {"pytest", "pytest_collect"}: args = _validate_pytest_selectors(args)
    elif args: raise ValueError("Extra arguments are supported only as pytest selectors.")
    if check_name == "git_status":
        output = git_status()
        finished_at = time.time()
        return {
            "execution_id": execution_id, "started_at_unix": started_at,
            "finished_at_unix": finished_at, "duration_ms": round((finished_at - started_at) * 1000),
            "check": check_name, "command": "git status --porcelain=v1 -z (path-redacted summary)",
            "exit_code": 0, "passed": True, "stdout": output, "stderr": "",
        }
    cmd = CHECKS[check_name] + args
    if check_name in {"git_diff", "git_diff_cached"}:
        cmd += _git_sensitive_pathspecs()
    try: proc = subprocess.run(cmd, cwd=WORKSPACE, capture_output=True, text=True, timeout=1800, check=False)
    except subprocess.TimeoutExpired as exc: raise TimeoutError(f"{check_name} exceeded 30 minutes.") from exc
    except FileNotFoundError as exc: raise RuntimeError(f"Required executable is missing: {cmd[0]}") from exc
    finished_at = time.time()
    return {
        "execution_id": execution_id, "started_at_unix": started_at,
        "finished_at_unix": finished_at, "duration_ms": round((finished_at - started_at) * 1000),
        "check": check_name, "command": shlex.join(cmd), "exit_code": proc.returncode,
        "passed": proc.returncode == 0, "stdout": proc.stdout[-60000:], "stderr": proc.stderr[-30000:],
    }

if KKAGENT_ENABLED:
    if not os.environ.get("KKAGENT_MCP_URL", "").strip() or not os.environ.get("KKAGENT_MCP_HTTP_TOKEN", "").strip():
        raise RuntimeError("KKAGENT_ENABLED=true requires KKAGENT_MCP_URL and KKAGENT_MCP_HTTP_TOKEN.")
    register_kkagent_tools(mcp, workspace=WORKSPACE)

if __name__ == "__main__":
    print(f"Starting {APP_NAME}: auth_mode={AUTH_MODE}, endpoint=http://127.0.0.1:{PORT}/mcp", flush=True)
    if AUTO_CONFIRM_WRITES:
        print("WARNING: GEMINI_MCP_AUTO_CONFIRM_WRITES=true — write/commit calls without a confirmation token are accepted from every authenticated client.", flush=True)
    if AUTO_CONFIRM_EXEC:
        print("WARNING: GEMINI_MCP_AUTO_CONFIRM_EXEC=true — code-executing checks without an execution token are accepted from every authenticated client.", flush=True)
    if AUTH_MODE == "static":
        print("WARNING: static bearer authentication does not expose OAuth discovery and cannot be used by Gemini custom MCP connections. Run bash ./configure-gemini-oauth.sh, then restart.", flush=True)
    mcp.run(transport="http", host="127.0.0.1", port=PORT, path="/mcp")
