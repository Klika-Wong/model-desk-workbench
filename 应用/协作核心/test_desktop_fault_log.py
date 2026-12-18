"""Desktop native-fault diagnostics in isolated child processes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class DesktopFaultLogTests(unittest.TestCase):
    def child(self, folder, code):
        setup = "import sys,os,ctypes; "
        if os.name == "nt":
            setup += "ctypes.windll.kernel32.SetErrorMode(3); "
        setup += f"sys.path[:0]=[{str(ROOT)!r},{str(ROOT / '应用/协作核心')!r}]; "
        setup += "import launch; path=launch.enable_desktop_fault_log(); "
        return subprocess.run([sys.executable, "-B", "-c", setup + code],
            env=os.environ | {"LOCALAPPDATA": str(folder)}, capture_output=True, timeout=15)

    def test_native_fault_leaves_trace_without_console(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.child(folder, "sys.stderr=None; import faulthandler; faulthandler._sigsegv()")
            self.assertNotEqual(result.returncode, 0)
            logs = list((Path(folder) / "PersonalWorkbench/logs").glob("desktop-fault-*.log"))
            self.assertEqual(len(logs), 1)
            text = logs[0].read_text(encoding="utf8")
            self.assertIn('<string>', text)
            self.assertTrue('access violation' in text or 'Segmentation fault' in text, text)

    def test_repeated_enable_and_two_instances_keep_separate_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            for _ in range(2):
                result = self.child(folder, "assert path == launch.enable_desktop_fault_log(); "
                    "import faulthandler; faulthandler.dump_traceback(file=launch._fault_log)")
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            logs = list((Path(folder) / "PersonalWorkbench/logs").glob("desktop-fault-*.log"))
            self.assertEqual(len(logs), 2)
            self.assertTrue(all('<string>' in log.read_text(encoding="utf8") for log in logs))

    def test_unwritable_log_directory_does_not_break_startup(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "PersonalWorkbench").write_text("fixture", encoding="utf8")
            result = self.child(folder, "assert path is None")
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


if __name__ == "__main__":
    unittest.main()
