"""Real desktop dispatch with only the ACP peer replaced."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from v6_server import create_app, TaskProjectConflict


class TurnViewTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.p = Path(root.name).resolve()
        self.s = create_app(self.p, hosts_override={}).state.service
        self.addCleanup(self.s.shutdown)
        self.c = self.s.context(self.p)["agy"]
        self.c.scoped = True
        self.c.session = "s"
        self.c.state.update(phase="ready",model="fixture",models=[dict(id="fixture")],
                            messages=[dict(role="agent",text="old")])

    def read(self, **options):
        data = dict(project=str(self.p),session="s",action="state",topic="project",view="turn")
        return self.s.dispatch("POST","agy/agent",{},dict(data,**options))

    def begin(self):
        with patch("antigravity_acp.check_personal_route"), patch.object(self.c,"call") as call:
            answer=self.read(action="prompt",model="fixture",text="verify")
            self.assertEqual(call.call_count,1)
            self.assertEqual(answer["messages"],[dict(role="user",text="verify")])
            self.assertEqual(answer["previous_messages"],1)
            return answer["turn_id"]

    def test_omission_is_explicit_recoverable_and_scoped(self):
        turn=self.begin()
        for tool,status,count in (("short","completed",512),("large","completed",513),
                                  ("failed","failed",2000),("waiting","pending",2000)):
            self.c.update(dict(sessionUpdate="tool_call",toolCallId=tool,title=tool,status=status,
                               content=[dict(type="content",content=dict(text="测"*count))]))
        self.c.update(dict(sessionUpdate="agent_message_chunk",content=dict(text="完整答案"*1000)))
        self.c.state["permissions"]=[dict(id=9,detail="permission"*800)]
        full=self.read(view="full")
        current=self.read(turn_id=turn,wait_seconds=1)
        self.assertEqual(current["permissions"],full["permissions"])
        self.assertEqual(current["messages"][-1],full["messages"][-1])
        self.assertEqual(current["messages"][1]["detail"],"测"*512)
        self.assertEqual(current["messages"][2]["detail_chars"],513)
        self.assertTrue(current["messages"][2]["detail_omitted"])
        self.assertEqual(current["messages"][3:],full["messages"][4:])
        detail=self.read(view="tool",turn_id=turn,tool_id="large")
        self.assertEqual(detail["messages"],[full["messages"][3]])
        self.assertEqual(self.read(view="full"),full)

    def test_reject_wrong_view_or_binding(self):
        with self.assertRaises(ValueError):
            self.read()
        turn=self.begin()
        for args in (dict(view="other"),dict(view="tool",tool_id="x"),dict(tool_id="x"),
                     dict(view="tool",turn_id=turn,tool_id="absent"),
                     dict(view="tool",turn_id=turn,tool_id="x",wait_seconds=1)):
            with self.assertRaises(ValueError):
                self.read(**args)
        for args in (dict(session="bad"),dict(topic="bad"),dict(turn_id="other")):
            with self.assertRaises(TaskProjectConflict):
                self.read(**args)
        self.c._start_activity()
        with self.assertRaises(TaskProjectConflict):
            self.read(view="tool",turn_id=turn,tool_id="x")

