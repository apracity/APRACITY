"""Source and bundled resources keep the same user-facing file contract."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from controllab import paths


ROOT = Path(__file__).resolve().parents[1]


class ApplicationPathsTests(unittest.TestCase):
    def test_source_resources_resolve_after_package_move(self):
        with patch.object(paths.sys, "frozen", False, create=True):
            self.assertEqual(paths.bundle_dir(), ROOT)
            for parts in (("assets", "control_lab_black_yellow.ico"),
                          ("docs", "protocol.md"),
                          ("examples", "open_loop_step.csv"),
                          ("resources", "telemetry", "clab_telemetry.c"),
                          ("resources", "telemetry", "clab_telemetry.h")):
                with self.subTest(resource=parts):
                    self.assertTrue(paths.resource_path(*parts).is_file())

    def test_frozen_resources_use_bundle_and_state_uses_user_directory(self):
        with tempfile.TemporaryDirectory(dir=ROOT/"verification") as directory:
            base = Path(directory)
            bundle, user = base/"bundle", base/"user"
            bundle.mkdir()
            with patch.object(paths.sys, "frozen", True, create=True), \
                 patch.object(paths.sys, "_MEIPASS", str(bundle), create=True), \
                 patch.dict(os.environ, {"LOCALAPPDATA": str(user)}):
                self.assertEqual(paths.resource_path("docs", "protocol.md"), bundle/"docs"/"protocol.md")
                self.assertEqual(paths.data_dir(), user/"ControlLab")
                self.assertTrue((user/"ControlLab").is_dir())
                self.assertFalse((bundle/"data").exists())

    def test_frozen_resource_fallback_uses_executable_directory(self):
        with patch.object(paths.sys, "frozen", True, create=True), \
             patch.object(paths.sys, "_MEIPASS", None, create=True), \
             patch.object(paths.sys, "executable", str(ROOT/"dist"/"ControlLab"/"ControlLab.exe")):
            self.assertEqual(paths.bundle_dir(), ROOT/"dist"/"ControlLab")


if __name__ == "__main__":
    unittest.main()
