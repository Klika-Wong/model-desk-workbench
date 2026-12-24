"""Optional desktop software starts only after a saved opt-in."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import machine_status as machine


class HarnessStartupTest(unittest.TestCase):
    def test_missing_preference_does_not_launch_installed_app(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(machine, "settings_dir", return_value=Path(folder)), \
                patch.object(machine, "installed_harness", return_value=Path(folder)/"Harness.exe"), \
                patch.object(machine, "harness_running", return_value=False), \
                patch.object(machine.subprocess, "Popen") as launch:
            machine.start_harness()
            launch.assert_not_called()
            self.assertFalse(machine.harness_enabled())

    def test_explicit_preferences_and_running_instance(self):
        for enabled, running, expected in ((True, False, 1), (False, False, 0), (True, True, 0)):
            with self.subTest(enabled=enabled, running=running), tempfile.TemporaryDirectory() as folder, \
                    patch.object(machine, "settings_dir", return_value=Path(folder)), \
                    patch.object(machine, "installed_harness", return_value=Path(folder)/"Harness.exe"), \
                    patch.object(machine, "harness_running", return_value=running), \
                    patch.object(machine.subprocess, "Popen") as launch:
                (Path(folder)/"harness-startup.json").write_text(json.dumps({"enabled": enabled}))
                machine.start_harness()
                self.assertEqual(launch.call_count, expected)

    def test_invalid_preference_does_not_enable_startup(self):
        for content in ('{', '{}', '{"enabled": "true"}', '{"enabled": 1}'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as folder, \
                    patch.object(machine, "settings_dir", return_value=Path(folder)):
                (Path(folder)/"harness-startup.json").write_text(content)
                self.assertFalse(machine.harness_enabled())


if __name__ == "__main__":
    unittest.main()
