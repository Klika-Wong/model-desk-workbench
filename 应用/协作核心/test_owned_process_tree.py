import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import v6_runner


@unittest.skipUnless(os.name == "nt", "Windows directory handle regression")
class DirectoryHandleTests(unittest.TestCase):
    def exercise_tree(self, stop):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / "work"
            work.mkdir()
            child_script = root / "child.py"
            child_script.write_text(
                "from pathlib import Path\nimport time,sys\n"
                "root=Path(sys.argv[1]); (root/'ready').touch()\n"
                "deadline=time.monotonic()+12\n"
                "while not (root/'release').exists() and time.monotonic()<deadline: time.sleep(.02)\n")
            wrapper = ("import subprocess,sys,time; from pathlib import Path; "
                       "p=subprocess.Popen([sys.executable,sys.argv[1],sys.argv[2]]); "
                       "root=Path(sys.argv[2]); "
                       "exec(\"while not (root/'ready').exists(): time.sleep(.01)\"); "
                       "print('ready',flush=True); time.sleep(float(sys.argv[3]))")
            proc = v6_runner._spawn([sys.executable, "-c", wrapper, str(child_script), str(root),
                                     "10" if stop else "0"], work, dict(os.environ))
            try:
                self.assertEqual(proc.stdout.readline().strip(), "ready")
                if stop:
                    v6_runner.kill_process_tree(proc)
                else:
                    self.assertEqual(proc.wait(timeout=3), 0)
                deadline = time.monotonic() + 2
                while True:
                    try:
                        work.rename(root / "released")
                        break
                    except PermissionError:
                        if time.monotonic() >= deadline:
                            self.fail("The descendant still holds the working directory")
                        time.sleep(.02)
                self.assertEqual(proc.stdout.read(), "")
            finally:
                (root / "release").touch()
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=3)
                proc.stdout.read()
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    stream.close()

    def test_parent_exits_before_child(self):
        self.exercise_tree(False)

    def test_explicit_stop(self):
        self.exercise_tree(True)

    def test_concurrent_task_survives_other_tree_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            other = v6_runner._spawn([sys.executable, "-c", "import time; time.sleep(15)"],
                                     Path(folder), dict(os.environ))
            try:
                self.exercise_tree(True)
                self.assertIsNone(other.poll())
            finally:
                v6_runner.kill_process_tree(other)
                for stream in (other.stdin, other.stdout, other.stderr):
                    stream.close()


if __name__ == "__main__":
    unittest.main()
