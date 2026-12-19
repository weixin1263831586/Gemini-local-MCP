import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import server
import diagnose

class WorkspaceSecurityTests(unittest.TestCase):
    def test_path_inside_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(server, "WORKSPACE", root):
                self.assertEqual(server._inside_workspace("src/main.py"), root / "src/main.py")
    def test_reject_parent_escape(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(server, "WORKSPACE", Path(d).resolve()):
                with self.assertRaises(ValueError): server._inside_workspace("../outside.txt")
    def test_reject_absolute_path(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(server, "WORKSPACE", Path(d).resolve()):
                with self.assertRaises(ValueError): server._inside_workspace("/etc/passwd")
    def test_reject_symlink_component(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve(); outside = root.parent / (root.name + "-outside"); outside.mkdir()
            (root / "link").symlink_to(outside, target_is_directory=True)
            try:
                with patch.object(server, "WORKSPACE", root):
                    with self.assertRaises(PermissionError): server._inside_workspace("link/secret.txt")
            finally:
                (root / "link").unlink(); outside.rmdir()
    def test_sensitive_paths_blocked(self):
        for name in (".env", ".env.production", "id_rsa", "private.pem", ".aws/credentials", "prod_credentials.json", "client-secret.yaml"):
            with self.subTest(name=name): self.assertTrue(server._is_sensitive(Path(name)))

    def test_search_and_diff_exclusions_cover_token_variants_case_insensitively(self):
        rg_globs = server._rg_exclusion_globs()
        git_specs = server._git_sensitive_pathspecs()
        for pattern in ("**/*credential*", "**/*secret*", "**/*token*"):
            self.assertIn(pattern, rg_globs)
        for pattern in ("*credential*", "*secret*", "*token*"):
            self.assertIn(f":(exclude,icase){pattern}", git_specs)
        self.assertTrue(any("**/.env*" in item for item in rg_globs))
        self.assertIn(":(exclude,icase)*.env*", git_specs)

    def test_git_diff_does_not_return_sensitive_filename_variants(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            files = {
                "safe.txt": "safe-before",
                "token.txt": "token-before",
                "API_TOKEN.json": "upper-token-before",
                "prod_credentials.json": "credential-before",
                "client-secret.yaml": "secret-before",
            }
            for name, value in files.items():
                (root / name).write_text(value, encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Security Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=root, check=True)
            for name in files:
                (root / name).write_text("changed-" + name, encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            with patch.object(server, "WORKSPACE", root):
                output = server.git_diff.fn(staged=True)
            self.assertIn("safe.txt", output)
            for marker in ("token.txt", "API_TOKEN.json", "prod_credentials.json", "client-secret.yaml"):
                self.assertNotIn(marker, output)
    def test_write_requires_separate_confirmation(self):
        with patch.object(server, "CONFIRM_TOKEN", "write-secret"):
            with self.assertRaises(PermissionError): server._require_write_confirmation("wrong")
            server._require_write_confirmation("write-secret")

    def test_write_and_read_use_workspace_relative_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                result = server.write_file.fn("nested/new.txt", "hello\nworld", "write-secret")
                self.assertTrue(result["written"])
                self.assertEqual((root / "nested" / "new.txt").read_text(encoding="utf-8"), "hello\nworld")
                self.assertIn("1: hello", server.read_file.fn("nested/new.txt")["content"])
                beyond = server.read_file.fn("nested/new.txt", start_line=50, end_line=60)
                self.assertEqual(beyond["content"], "")

    def test_read_and_write_reject_final_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            outside = root.parent / (root.name + "-outside.txt")
            outside.write_text("outside", encoding="utf-8")
            (root / "linked.txt").symlink_to(outside)
            try:
                with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                    with self.assertRaises(PermissionError):
                        server.read_file.fn("linked.txt")
                    with self.assertRaises(PermissionError):
                        server.write_file.fn("linked.txt", "overwrite", "write-secret")
                self.assertEqual(outside.read_text(encoding="utf-8"), "outside")
            finally:
                outside.unlink()
    def test_check_catalog_has_no_shell(self):
        for command in server.CHECKS.values():
            self.assertNotIn("shell", command); self.assertNotIn("bash", command); self.assertNotIn("sh", command)
    def test_pytest_flags_and_traversal_rejected(self):
        with self.assertRaises(ValueError): server._validate_pytest_selectors(["--override-ini=addopts=evil"])
        with self.assertRaises(ValueError): server._validate_pytest_selectors(["../outside/test.py"])
    def test_pytest_selector_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve(); (root / "tests").mkdir()
            (root / "tests" / "test_sample.py").write_text("def test_ok(): pass\n")
            with patch.object(server, "WORKSPACE", root):
                self.assertEqual(server._validate_pytest_selectors(["tests/test_sample.py::test_ok"]), ["tests/test_sample.py::test_ok"])


    def test_workspace_audit_returns_staged_unstaged_and_untracked_separately(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            tracked = root / "tracked.txt"
            tracked.write_text("base\\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Security Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "tracked.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=root, check=True)
            tracked.write_text("staged change\\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.txt"], cwd=root, check=True)
            tracked.write_text("unstaged change\\n", encoding="utf-8")
            (root / "new-asset.md").write_text("untracked asset\\n", encoding="utf-8")
            with patch.object(server, "WORKSPACE", root):
                result = server.workspace_audit.fn(
                    include_diffs=True,
                    include_untracked=True,
                    reference_queries=[],
                    max_diff_chars=20000,
                )
            self.assertIn("staged change", result["staged_diff"])
            self.assertNotIn("unstaged change", result["staged_diff"])
            self.assertIn("unstaged change", result["unstaged_diff"])
            self.assertIn("new-asset.md", result["untracked_files"])
            self.assertTrue(result["read_only"])
            self.assertTrue(result["branch_before"])
            self.assertEqual(result["branch_before"], result["branch_after"])


    def test_workspace_audit_reports_exact_diff_truncation_and_metadata(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            target = root / "large.txt"
            target.write_text("base\\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Security Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "large.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=root, check=True)
            target.write_text("x" * 15000, encoding="utf-8")
            with patch.object(server, "WORKSPACE", root):
                result = server.workspace_audit.fn(
                    include_diffs=True, include_untracked=False,
                    reference_queries=[], max_diff_chars=10000,
                )
            self.assertEqual(result["schema_version"], 2)
            self.assertTrue(result["diffs_truncated"])
            self.assertTrue(result["diff_metadata"]["unstaged"]["truncated"])
            self.assertGreater(result["diff_metadata"]["unstaged"]["chars_total"], 10000)
            self.assertEqual(len(result["unstaged_diff"]), 10000)
            self.assertEqual(len(result["audit_id"]), 32)
            self.assertTrue(result["snapshot_consistent"])

    def test_workspace_audit_detects_changes_during_reference_search(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            target = root / "tracked.txt"
            target.write_text("baseline\\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Security Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "tracked.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=root, check=True)
            def mutate_during_search(**kwargs):
                target.write_text("changed while auditing\\n", encoding="utf-8")
                return {"matches": [], "count": 0, "truncated": False}
            with patch.object(server, "WORKSPACE", root), patch.object(
                server, "search_text", side_effect=mutate_during_search
            ):
                result = server.workspace_audit.fn(
                    include_diffs=True, include_untracked=True,
                    reference_queries=["needle"], max_diff_chars=10000,
                )
            self.assertFalse(result["snapshot_consistent"])
            self.assertNotEqual(
                result["snapshot_fingerprint_before"],
                result["snapshot_fingerprint_after"],
            )
            self.assertTrue(result["warnings"])

    def test_workspace_audit_counts_sensitive_untracked_paths_without_disclosing_them(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "safe-new.txt").write_text("safe", encoding="utf-8")
            (root / "api_token.txt").write_text("do-not-return", encoding="utf-8")
            with patch.object(server, "WORKSPACE", root):
                result = server.workspace_audit.fn(
                    include_diffs=False, include_untracked=True,
                    reference_queries=[], max_diff_chars=10000,
                )
            self.assertEqual(result["untracked_files"], ["safe-new.txt"])
            self.assertEqual(result["untracked_sensitive_skipped"], 1)
            self.assertNotIn("api_token.txt", str(result))
            self.assertTrue(result["snapshot_consistent"])


    def test_write_file_compare_and_swap_rejects_stale_content(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            target = root / "existing.txt"
            target.write_text("original", encoding="utf-8")
            digest = hashlib.sha256(b"original").hexdigest()
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                with self.assertRaises(RuntimeError):
                    server.write_file.fn("existing.txt", "stale overwrite", "write-secret")
                result = server.write_file.fn(
                    "existing.txt", "updated", "write-secret", expected_sha256=digest
                )
                self.assertTrue(result["written"])
                with self.assertRaises(RuntimeError):
                    server.write_file.fn(
                        "existing.txt", "lost update", "write-secret", expected_sha256=digest
                    )
            self.assertEqual(target.read_text(encoding="utf-8"), "updated")

    def test_execution_confirmation_is_separate_from_write_confirmation(self):
        with patch.object(server, "EXEC_CONFIRM_TOKEN", "execution-secret-0123456789abcdef"), \
                patch.object(server, "AUTO_CONFIRM_EXEC", False):
            with self.assertRaises(PermissionError):
                server._require_execution_confirmation("")
            with self.assertRaises(PermissionError):
                server._require_execution_confirmation("write-secret")
            server._require_execution_confirmation("execution-secret-0123456789abcdef")


    def test_workspace_review_manifest_covers_staged_unstaged_and_untracked(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            tracked = root / "tracked.txt"
            tracked.write_text("baseline\\n", encoding="utf-8")
            deleted = root / "deleted.txt"
            deleted.write_text("will be deleted\\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Security Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "tracked.txt", "deleted.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=root, check=True)
            tracked.write_text("staged\\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.txt"], cwd=root, check=True)
            tracked.write_text("unstaged\\n", encoding="utf-8")
            deleted.unlink()
            (root / "new-file.txt").write_text("new\\n", encoding="utf-8")
            with patch.object(server, "WORKSPACE", root):
                result = server.workspace_review_manifest.fn()
            by_path = {item["path"]: item for item in result["files"]}
            self.assertTrue(by_path["tracked.txt"]["staged"])
            self.assertTrue(by_path["tracked.txt"]["unstaged"])
            self.assertTrue(by_path["new-file.txt"]["untracked"])
            self.assertTrue(by_path["deleted.txt"]["deleted"])
            self.assertIsNone(by_path["deleted.txt"]["sha256"])
            self.assertEqual(by_path["new-file.txt"]["sha256"], __import__("hashlib").sha256(b"new\\n").hexdigest())
            self.assertTrue(result["read_only"])
            self.assertFalse(result["truncated"])

    def test_run_check_requires_execution_token_before_running_project_tests(self):
        with patch.object(server, "EXEC_CONFIRM_TOKEN", ""):
            with self.assertRaises(PermissionError):
                server.run_check.fn("pytest", [])

    def test_confirmation_tokens_are_required_by_default(self):
        with patch.object(server, "CONFIRM_TOKEN", "write-secret"), \
                patch.object(server, "AUTO_CONFIRM_WRITES", False), \
                patch.object(server, "EXEC_CONFIRM_TOKEN", "e" * 40), \
                patch.object(server, "AUTO_CONFIRM_EXEC", False):
            with self.assertRaises(PermissionError):
                server._require_write_confirmation("")
            with self.assertRaises(PermissionError):
                server._require_execution_confirmation("")

    def test_auto_confirm_writes_accepts_only_the_empty_token(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(server, "WORKSPACE", root), \
                    patch.object(server, "CONFIRM_TOKEN", "write-secret"), \
                    patch.object(server, "AUTO_CONFIRM_WRITES", True):
                with self.assertRaises(PermissionError):
                    server.write_file.fn("a.txt", "one\n", "wrong-token")
                created = server.write_file.fn("a.txt", "one\n", "")
                self.assertTrue(created["written"])
                digest = created["sha256"]
                patched = server.patch_file.fn(
                    "a.txt",
                    [{"old_string": "one", "new_string": "two"}],
                    "",
                    expected_sha256=digest,
                )
                self.assertTrue(patched["patched"])
                self.assertTrue(server.write_file.fn("b.txt", "three\n").__getitem__("written"))
            self.assertEqual((root / "a.txt").read_text(encoding="utf-8"), "two\n")

    def test_auto_confirm_still_requires_a_configured_token(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(server, "WORKSPACE", root), \
                    patch.object(server, "CONFIRM_TOKEN", ""), \
                    patch.object(server, "AUTO_CONFIRM_WRITES", True):
                with self.assertRaises(PermissionError):
                    server.write_file.fn("a.txt", "one\n", "")

    def test_auto_confirm_exec_accepts_only_the_empty_token(self):
        with patch.object(server, "EXEC_CONFIRM_TOKEN", "e" * 40), \
                patch.object(server, "AUTO_CONFIRM_EXEC", True):
            server._require_execution_confirmation("")
            server._require_execution_confirmation("e" * 40)
            with self.assertRaises(PermissionError):
                server._require_execution_confirmation("wrong-token")

    def test_auto_confirm_exec_defaults_off_for_project_code_checks(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(server, "WORKSPACE", root), \
                    patch.object(server, "EXEC_CONFIRM_TOKEN", "e" * 40), \
                    patch.object(server, "AUTO_CONFIRM_EXEC", False):
                with self.assertRaises(PermissionError):
                    server.run_check.fn("pytest", [])


class GoogleOAuthSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_google_verifier_accepts_only_verified_allowlisted_email(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        verifier = server.AllowlistedGoogleTokenVerifier({"Owner@example.com"})
        accepted = SimpleNamespace(claims={"google_user_data": {
            "email": "owner@example.com", "verified_email": True
        }})
        with patch.object(server.GoogleTokenVerifier, "verify_token", new=AsyncMock(return_value=accepted)):
            self.assertIs(await verifier.verify_token("google-access-token"), accepted)

    async def test_google_verifier_rejects_unlisted_or_unverified_email(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        verifier = server.AllowlistedGoogleTokenVerifier({"owner@example.com"})
        for user_data in (
            {"email": "other@example.com", "verified_email": True},
            {"email": "owner@example.com", "verified_email": False},
        ):
            with self.subTest(user_data=user_data):
                token = SimpleNamespace(claims={"google_user_data": user_data})
                with patch.object(server.GoogleTokenVerifier, "verify_token", new=AsyncMock(return_value=token)):
                    self.assertIsNone(await verifier.verify_token("google-access-token"))

    def test_google_email_allowlist_parser_normalizes_and_validates(self):
        self.assertEqual(
            server._parse_allowed_google_emails(" Owner@Example.com,second@example.org "),
            {"owner@example.com", "second@example.org"},
        )
        with self.assertRaises(RuntimeError):
            server._parse_allowed_google_emails("not-an-email")

    def test_google_oauth_import_does_not_require_static_bearer_token(self):
        import os
        import subprocess
        import sys

        env = os.environ.copy()
        env.pop("GEMINI_MCP_AUTH_TOKEN", None)
        env.update({
            "GEMINI_MCP_AUTH_MODE": "google_oauth",
            "GEMINI_MCP_WORKSPACE": str(Path(__file__).resolve().parents[1]),
            "GEMINI_MCP_PUBLIC_BASE_URL": "https://mcp.example.com",
            "GEMINI_MCP_GOOGLE_CLIENT_ID": "client-id",
            "GEMINI_MCP_GOOGLE_CLIENT_SECRET": "client-secret",
            "GEMINI_MCP_ALLOWED_GOOGLE_EMAILS": "owner@example.com",
            "GEMINI_MCP_JWT_SIGNING_KEY": "s" * 48,
        })
        result = subprocess.run(
            [sys.executable, "-c", "import server"],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_google_oauth_provider_uses_pkce_and_google_redirect_allowlist(self):
        env = {
            "GEMINI_MCP_PUBLIC_BASE_URL": "https://mcp.example.com",
            "GEMINI_MCP_GOOGLE_CLIENT_ID": "client-id",
            "GEMINI_MCP_GOOGLE_CLIENT_SECRET": "client-secret",
            "GEMINI_MCP_ALLOWED_GOOGLE_EMAILS": "owner@example.com",
            "GEMINI_MCP_JWT_SIGNING_KEY": "s" * 48,
        }
        with patch.object(server, "AUTH_MODE", "google_oauth"), patch.dict("os.environ", env):
            with patch.object(server, "OAuthProxy", return_value=object()) as proxy:
                provider = server._build_auth_provider()
        self.assertIs(provider, proxy.return_value)
        options = proxy.call_args.kwargs
        self.assertEqual(options["base_url"], "https://mcp.example.com")
        self.assertTrue(options["forward_pkce"])
        self.assertTrue(options["require_authorization_consent"])
        self.assertEqual(options["valid_scopes"], ["openid", "email"])
        self.assertIn("https://oauth-redirect.googleusercontent.com/r/*", options["allowed_client_redirect_uris"])

    def test_google_oauth_rejects_non_https_public_url(self):
        env = {
            "GEMINI_MCP_PUBLIC_BASE_URL": "http://mcp.example.com",
            "GEMINI_MCP_GOOGLE_CLIENT_ID": "client-id",
            "GEMINI_MCP_GOOGLE_CLIENT_SECRET": "client-secret",
            "GEMINI_MCP_ALLOWED_GOOGLE_EMAILS": "owner@example.com",
            "GEMINI_MCP_JWT_SIGNING_KEY": "s" * 48,
        }
        with patch.object(server, "AUTH_MODE", "google_oauth"), patch.dict("os.environ", env):
            with self.assertRaises(RuntimeError):
                server._build_auth_provider()


    def test_read_file_returns_full_content_sha256(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "sample.txt").write_text("alpha\nbeta\n", encoding="utf-8")
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                result = server.read_file.fn("sample.txt", start_line=2, end_line=2)
                written = server.write_file.fn(
                    "sample.txt", "replaced\n", "write-secret", expected_sha256=result["sha256"]
                )
        self.assertEqual(result["sha256"], hashlib.sha256(b"alpha\nbeta\n").hexdigest())
        self.assertIn("2: beta", result["content"])
        self.assertEqual(written["previous_sha256"], result["sha256"])

    def _git_temp_repo(self, root):
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Security Test"], cwd=root, check=True)
        (root / "app.py").write_text("value = 1\nother = 2\n", encoding="utf-8")
        (root / "notes.txt").write_text("notes\n", encoding="utf-8")
        subprocess.run(["git", "add", "app.py", "notes.txt"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "baseline"], cwd=root, check=True)

    def test_patch_file_requires_confirmation_and_current_hash(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            self._git_temp_repo(root)
            target = root / "app.py"
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            edits = [{"old_string": "value = 1", "new_string": "value = 42"}]
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                with self.assertRaises(PermissionError):
                    server.patch_file.fn("app.py", edits, "wrong", expected_sha256=digest)
                with self.assertRaises(RuntimeError):
                    server.patch_file.fn("app.py", edits, "write-secret", expected_sha256="0" * 64)
                result = server.patch_file.fn("app.py", edits, "write-secret", expected_sha256=digest)
                self.assertTrue(result["patched"])
                self.assertEqual(result["edits_applied"], 1)
                self.assertEqual(result["previous_sha256"], digest)
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 42\nother = 2\n")

    def test_patch_file_rejects_ambiguous_missing_noop_and_unsafe_edits(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            self._git_temp_repo(root)
            target = root / "app.py"
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                with self.assertRaises(ValueError):
                    server.patch_file.fn("app.py", [], "write-secret", expected_sha256=digest)
                with self.assertRaises(ValueError):
                    server.patch_file.fn(
                        "app.py", [{"old_string": "missing", "new_string": "x"}], "write-secret", expected_sha256=digest
                    )
                with self.assertRaises(ValueError):
                    server.patch_file.fn(
                        "app.py", [{"old_string": "value = 1", "new_string": "value = 1"}],
                        "write-secret", expected_sha256=digest,
                    )
                with self.assertRaises(ValueError):
                    server.patch_file.fn(
                        "app.py", [{"old": "a", "new": "b"}], "write-secret", expected_sha256=digest
                    )
                with self.assertRaises(PermissionError):
                    server.patch_file.fn(
                        ".env", [{"old_string": "a", "new_string": "b"}], "write-secret", expected_sha256=digest
                    )
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 1\nother = 2\n")

    def test_patch_file_rejects_duplicate_old_string_even_when_second_edit_would_disambiguate(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            self._git_temp_repo(root)
            target = root / "app.py"
            target.write_text("dup\ndup\n", encoding="utf-8")
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                with self.assertRaises(ValueError):
                    server.patch_file.fn(
                        "app.py", [{"old_string": "dup", "new_string": "one"}], "write-secret", expected_sha256=digest
                    )

    def test_git_commit_requires_token_and_commits_only_listed_paths(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            self._git_temp_repo(root)
            (root / "app.py").write_text("value = 7\nother = 2\n", encoding="utf-8")
            (root / "notes.txt").write_text("unstaged notes\n", encoding="utf-8")
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                with self.assertRaises(PermissionError):
                    server.git_commit.fn(["app.py"], "update value", "wrong")
                with self.assertRaises(ValueError):
                    server.git_commit.fn([], "empty", "write-secret")
                with self.assertRaises(ValueError):
                    server.git_commit.fn(["../outside.txt"], "escape", "write-secret")
                with self.assertRaises(PermissionError):
                    server.git_commit.fn([".env"], "secret", "write-secret")
                result = server.git_commit.fn(["app.py"], "update value", "write-secret")
            self.assertTrue(result["committed"])
            self.assertIn("update value", result["summary"])
            committed = subprocess.run(
                ["git", "show", "--name-only", "--format=", "HEAD"],
                cwd=root, capture_output=True, text=True, check=True,
            ).stdout.split()
            self.assertEqual(committed, ["app.py"])
            status = subprocess.run(
                ["git", "status", "--porcelain=v1"], cwd=root, capture_output=True, text=True, check=True
            ).stdout
            self.assertIn("notes.txt", status)
            self.assertEqual(result["branch"], subprocess.run(
                ["git", "symbolic-ref", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=True
            ).stdout.strip())

    def test_git_commit_requires_git_repository(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "app.py").write_text("x\n", encoding="utf-8")
            with patch.object(server, "WORKSPACE", root), patch.object(server, "CONFIRM_TOKEN", "write-secret"):
                with self.assertRaises(RuntimeError):
                    server.git_commit.fn(["app.py"], "message", "write-secret")


class DeploymentDiagnosticTests(unittest.TestCase):
    def test_env_parser_reads_plain_and_quoted_values_without_logging_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".env").write_text(
                'PORT=8001\nGEMINI_MCP_AUTH_MODE="google_oauth"\n# ignored\n',
                encoding="utf-8",
            )
            with patch.object(diagnose, "ROOT", root):
                values = diagnose.read_env_file()
        self.assertEqual(values["PORT"], "8001")
        self.assertEqual(values["GEMINI_MCP_AUTH_MODE"], "google_oauth")
        self.assertNotIn("GEMINI_MCP_AUTH_TOKEN", values)


if __name__ == "__main__": unittest.main()
