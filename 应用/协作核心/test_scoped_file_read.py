import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from antigravity_acp import AntigravityChat


@unittest.skipUnless(os.name=="nt", "Windows AppContainer")
class IsolatedReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.owner = self.base / "project"
        self.checkout = self.base / "preview"
        self.owner.mkdir()
        self.checkout.mkdir()
        self.file = self.base / "note.txt"
        self.file.write_bytes(b"first\nsecond\n")
        self.chat = AntigravityChat(self.owner)
        self.chat.workdir = str(self.checkout)
        self.chat.session = "native-test"
        self.chat.scoped = True
        self.chat.state["phase"] = "running"
        sender = patch.object(self.chat,"send")
        self.send = sender.start()
        self.addCleanup(sender.stop)

    def request(self,path=None):
        self.chat.incoming(dict(id=7,method="fs/read_text_file",params=dict(
            sessionId=self.chat.session,path=str(path or self.file),line=2,limit=1)))

    def test_native_project_files_need_no_click(self):
        source = self.checkout / "example.txt"
        source.write_text("fixture")
        self.chat.project_token = object()  # dispatcher fixture only
        def ask(kind, paths, raw=None):
            self.send.reset_mock()
            self.chat.incoming(dict(id=9,method="session/request_permission",params=dict(
                sessionId=self.chat.session,toolCall=dict(kind=kind,locations=[{"path":str(p)} for p in paths],
                rawInput=raw),options=[dict(optionId="once",name="Allow",kind="allow_once")])))
        for kind in ("read","edit"):
            ask(kind,[source])
            self.send.assert_called_once_with(id=9,result={"outcome":{"outcome":"selected","optionId":"once"}})
            self.assertFalse(self.chat.state["permissions"])
        for kind,paths,raw in (("execute",[source],None),("edit",[source,self.file],None),
                               ("read",[source],{"command":"example"}),("edit",[],None)):
            ask(kind,paths,raw)
            self.send.assert_not_called()
            self.assertTrue(self.chat.state["permissions"])
            self.chat.state["permissions"].clear()

    def test_single_use(self):
        self.request()
        self.send.assert_not_called()
        request, = self.chat.snapshot()["permissions"]
        args=dict(session=self.chat.session,id=7,receipt=request["receipt"],choice="read_once")
        with self.assertRaises(ValueError):
            self.chat.action("permission",dict(args,receipt="stale"))
        self.send.assert_not_called()
        self.chat.action("permission",args)
        self.send.assert_called_once_with(id=7,result={"content":"second\n"})
        with self.assertRaises(ValueError):
            self.chat.action("permission",args)

    def test_changed_file_and_explicit_denial(self):
        self.request()
        req, = self.chat.snapshot()["permissions"]
        self.file.write_text("different length\n",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.chat.action("permission",dict(session=self.chat.session,id=7,receipt=req["receipt"],choice="read_once"))
        self.assertIn("error",self.send.call_args.kwargs)
        self.request()
        req, = self.chat.snapshot()["permissions"]
        self.chat.action("permission",dict(session=self.chat.session,id=7,receipt=req["receipt"],choice="deny"))
        self.assertIn("error",self.send.call_args.kwargs)

    def test_protected_files_and_restart(self):
        hidden=self.owner/".git"
        hidden.mkdir()
        marker=hidden/"marker"
        marker.write_text("fixture")
        self.request(marker)
        self.assertFalse(self.chat.snapshot()["permissions"])
        alias=self.owner/"linked"
        os.link(self.file,alias)
        self.request(alias)
        self.assertFalse(self.chat.snapshot()["permissions"])
        alias.unlink()
        self.request()
        req, = self.chat.snapshot()["permissions"]
        self.chat.stop()
        self.assertFalse(self.chat.snapshot()["permissions"])
        with self.assertRaises(ValueError):
            self.chat.action("permission",dict(session="native-test",id=7,receipt=req["receipt"],choice="read_once"))

