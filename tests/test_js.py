"""Runs the plain-node front-end tests (tests/js/app_test.mjs); skipped if node is not installed."""
import shutil
import subprocess
import unittest
from pathlib import Path

NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class AppJsTests(unittest.TestCase):
    def test_tlx_retry_and_quiz_submit_failure(self):
        r = subprocess.run([NODE, str(Path(__file__).parent / "js" / "app_test.mjs")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_dashboard_draws_live_and_replay(self):
        r = subprocess.run([NODE, str(Path(__file__).parent / "js" / "dashboard_test.mjs")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_researcher_panel_pin_toggle_and_log(self):
        r = subprocess.run([NODE, str(Path(__file__).parent / "js" / "panel_test.mjs")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
