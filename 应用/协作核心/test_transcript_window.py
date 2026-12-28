"""Bounded desktop transcript without changing tool or full snapshots."""
import tempfile
import unittest
from antigravity_acp import AntigravityChat
from transcript_window import MAX_ROWS, SOFT_CHARS


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.chat = AntigravityChat(tmp.name)
        self.rows = self.chat.state["messages"]
        self.rows.extend({"role":"agent", "text":str(i)} for i in range(73))

    def read(self, **query):
        query.setdefault("history_id",self.chat.setup_id)
        return self.chat.snapshot(view="window", cursor=query)

    def test_older_newer_and_tail(self):
        tail=self.read()
        self.assertEqual(tail["messages"],self.rows[-MAX_ROWS:])
        all_rows=list(tail["messages"])
        page=tail
        while page["history"]["start"]:
            page=self.read(before=str(page["history"]["start"]))
            all_rows[:0]=page["messages"]
        self.assertEqual(all_rows,self.rows)
        forward=list(page["messages"])
        while page["history"]["end"]<len(self.rows):
            page=self.read(after=str(page["history"]["end"]))
            forward.extend(page["messages"])
        self.assertEqual(forward,self.rows)
        self.assertEqual(self.chat.snapshot()["messages"],self.rows)
        tail["messages"][0]["text"]="edited"
        self.assertNotIn("edited",[r["text"] for r in self.rows])

    def test_replacement_and_updates(self):
        version=self.read()["history"]["version"]
        self.chat.state["permissions"]=[dict(id=1)]
        stable=self.read(version=version)
        self.assertTrue(stable["history"]["unchanged"])
        self.assertEqual(stable["messages"],[])
        self.assertEqual(stable["permissions"],[dict(id=1)])
        self.rows[-1]["text"]="xx"
        self.assertFalse(self.read(version=version)["history"]["unchanged"])
        self.assertEqual(self.read(before="1000",history_id="old")["messages"],self.rows[-MAX_ROWS:])
        self.assertFalse(self.read(version=version,history_id="old")["history"]["unchanged"])
        for params in [dict(before="-1"),dict(before="1",after="2"),dict(after="74"),dict(before="")]:
            with self.assertRaises(ValueError):
                self.read(**params)

    def test_forward_page_remains_stable_on_poll(self):
        self.rows[:]=[dict(role="agent",text="x"* (size*1024)) for size in (30,45,55,20,70)]
        for start in ("2","4"):
            page=self.read(after=start)["history"]
            query={"version":page["version"]}
            if page["end"] < page["total"]:
                query["before"]=str(page["end"])
            result=self.read(**query)
            self.assertTrue(result["history"]["unchanged"])
            self.assertEqual(result["messages"],[])

    def test_long_messages_and_tool(self):
        self.rows.extend([dict(role="tool",text="step",detail="a"*SOFT_CHARS),
                          dict(role="agent",text="💡"* (SOFT_CHARS+1))])
        self.assertEqual(self.read()["messages"],self.rows[-1:])
        self.assertEqual(self.read(before="74")["messages"],self.rows[-2:-1])
        self.assertEqual(self.read(after="73")["messages"],self.rows[-2:-1])
        self.assertEqual(self.chat.action("close",{"session":"","view":"window"})["messages"],self.rows[-1:])
        self.assertEqual(self.chat.action("close",{"session":""})["messages"],self.rows)
