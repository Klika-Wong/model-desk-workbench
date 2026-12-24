"""Regression checks for batched base reads and long PowerShell requests."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from v6_runner import FLAGS, TerminalManager, _diff_blobs


class BatchReads(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_exact_blob_bytes_and_missing_paths(self):
        def git(*args):
            return subprocess.run(["git","-C",str(self.root),*args],capture_output=True,
                                  creationflags=FLAGS, check=True).stdout
        git("init","-q")
        git("config","core.autocrlf","false")
        files = {"中 文.txt":b"test\r\nno newline","zero":b"","blob":b"\0abc\n", "big":b"x"*4194305,
                 "more":b"x"*3000}
        for name, value in files.items():
            (self.root/name).write_bytes(value)
        git("add",".")
        git("-c","user.name=Test","-c","user.email=test@example.invalid","-c","commit.gpgSign=false","commit","-qm","sample")
        base = git("rev-parse","HEAD").decode().strip()
        for names in ([],["zero"],["missing"],["中 文.txt"],["missing"]+list(files)+["added"]):
            self.assertEqual(list(_diff_blobs(self.root,base,names)),[files.get(p) for p in names])

    def test_bad_batch_never_accepted_as_empty(self):
        for raw in (b"bad",b"abc blob 5\nx\n",b"abc blob 0\n\njunk"):
            with patch("subprocess.run",return_value=subprocess.CompletedProcess([],0,raw,b"")):
                with self.assertRaises(ValueError):
                    list(_diff_blobs(self.root,"a"*40,["path"]))

    @unittest.skipUnless(os.name == "nt","Windows terminal")
    def test_long_script_one_launch_unicode_exit_and_cwd(self):
        t = TerminalManager(self.root)
        self.addCleanup(t.shutdown)
        (self.root/"inside").mkdir()
        prefix = "#"+("中文🚲"*8000)+"\n"
        t.execute("case",prefix+"Set-Location inside\nAdd-Content count.txt once\nWrite-Output '测量完成'")
        t.wait("case")
        self.assertEqual(t.bus.history[-1]["data"]["exit_code"],0)
        self.assertIn("测量完成",str(t.bus.history))
        self.assertEqual(t.status("case")["cwd"],str(self.root/"inside"))
        self.assertEqual((self.root/"inside/count.txt").read_text().strip(),"once")
        t.execute("case",prefix+"throw 'fixture failure'")
        t.wait("case")
        self.assertNotEqual(t.bus.history[-1]["data"]["exit_code"],0)

