import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import server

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
    def test_write_requires_separate_confirmation(self):
        with patch.object(server, "CONFIRM_TOKEN", "write-secret"):
            with self.assertRaises(PermissionError): server._require_write_confirmation("wrong")
            server._require_write_confirmation("write-secret")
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

if __name__ == "__main__": unittest.main()
