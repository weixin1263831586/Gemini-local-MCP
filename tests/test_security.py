import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server


class WorkspaceSecurityTests(unittest.TestCase):
    def test_path_inside_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(server, "WORKSPACE", Path(d).resolve()):
                self.assertEqual(server._inside_workspace("src/main.py"),
                                 (Path(d) / "src/main.py").resolve())

    def test_reject_parent_escape(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(server, "WORKSPACE", Path(d).resolve()):
                with self.assertRaises(ValueError):
                    server._inside_workspace("../outside.txt")

    def test_write_requires_confirmation(self):
        with patch.object(server, "CONFIRM_TOKEN", "expected"):
            with self.assertRaises(PermissionError):
                server._require_write_confirmation("wrong")
            server._require_write_confirmation("expected")

    def test_check_catalog_has_no_shell(self):
        for command in server.CHECKS.values():
            self.assertNotIn("shell", command)
            self.assertNotIn("bash", command)


if __name__ == "__main__":
    unittest.main()
