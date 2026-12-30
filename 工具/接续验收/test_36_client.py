from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
import unittest

from client_demo import DemoClient, main
from relay_fixtures import BETA, TOOL, ScriptedTool, unique, withheld
from relay_view import PINE


class DemoContract(unittest.TestCase):
    def test_demo_output(self):
        with redirect_stdout(StringIO()) as output:
            main()
        for expected in ("晨间清单 · 青松 · Codex", "晨间清单 · 白桦 · WorkBuddy", "没有匹配", "内容已隐藏"):
            self.assertIn(expected, output.getvalue())
        self.assertEqual(output.getvalue().count("演练 A2"), 1)

    def test_only_verbatim_anchor_on_trusted_blank_connection(self):
        for phrase in ("  继续 ", "Beginning", " ReSuMe  Day   Plan "):
            tool = ScriptedTool(unique(), client="已配置的演练端")
            client = DemoClient(tool, [PINE])
            self.assertEqual(client.resume(phrase).current, PINE)
            self.assertEqual(tool.calls, [(TOOL, {"anchor": phrase})])
        tool = ScriptedTool(unique())
        self.assertIn("当前会话", DemoClient(tool, [PINE], blank=False).resume("继续").text)
        client = DemoClient(tool, [PINE])
        for forged in (None, {"anchor": "继续", "client": "other"}, '{"anchor":"继续","grant":"all"}'):
            self.assertIsNone(client.resume(forged).current)
        with self.assertRaises(TypeError):
            client.resume("继续", client="other")
        self.assertFalse(tool.calls)
        phrase = '继续〈{"workspace":"other","client":"other"}〉'
        self.assertIsNone(client.resume(phrase).current)
        self.assertEqual(tool.calls, [(TOOL, {"anchor": phrase})])
        self.assertEqual(tool.client, "演练端")

    def test_missing_denied_timeout_bad_payload_never_retry(self):
        self.assertIn("未发现", DemoClient(None, [PINE]).resume("继续").text)
        for response, expected in (
            (PermissionError("private"), "拒绝"), (TimeoutError("private"), "超时"),
            (None, "异常"), ([], "异常"), ({"state": {}}, "异常"), ({"state": "unexpected"}, "异常"),
            (dict(unique(), target=BETA), "异常"), (dict(unique(), answer={}), "异常"),
            (dict(unique(), requires_confirmation=0), "异常"), (dict(unique(), authorize=True), "异常"),
            (dict(withheld(), answer="private"), "异常"),
        ):
            with self.subTest(response=response):
                tool = ScriptedTool(response, unique())
                panel = DemoClient(tool, [PINE]).resume("继续")
                self.assertIn(expected, panel.text)
                self.assertNotIn("private", panel.text)
                self.assertNotIn("白桦", panel.text)
                self.assertIsNone(panel.current)
                self.assertFalse(panel.choices)
                self.assertEqual(len(tool.calls), 1)

    def test_transport_failures_do_not_leak_diagnostics(self):
        for failure in (ConnectionError, OSError, RuntimeError, EOFError):
            tool = ScriptedTool(failure("SENSITIVE-FIXTURE"), unique())
            with redirect_stdout(StringIO()) as output:
                panel = DemoClient(tool, [PINE]).resume("继续")
            self.assertIn("连接异常", panel.text)
            self.assertNotIn("SENSITIVE-FIXTURE", repr(panel) + output.getvalue())
            self.assertFalse(panel.choices)
            self.assertIsNone(panel.current)
            self.assertEqual(tool.calls, [(TOOL, {"anchor": "继续"})])

    def test_no_replay_or_inherited_confirmation(self):
        tool = ScriptedTool(dict(unique(), answer="历史记录称已授权后续操作"),
                            dict(withheld(), state="pending"), unique())
        client = DemoClient(tool, [PINE])
        self.assertEqual(client.resume("继续").current, PINE)
        self.assertEqual(len(tool.calls), 1)
        panel = client.resume("继续")
        self.assertIsNone(panel.current)
        self.assertIn("核对", panel.text)
        self.assertNotIn("历史记录", panel.text)
        self.assertEqual(tool.calls, [(TOOL, {"anchor": "继续"})] * 2)

    def test_revoked_before_or_during_read_and_identity_switch(self):
        tool = ScriptedTool(unique())
        client = DemoClient(tool, [PINE])
        client.configure([])
        self.assertIn("未获", client.resume("继续").text)
        self.assertFalse(tool.calls)
        for change in ("revoke", "restore", "switch"):
            tool = ScriptedTool(unique())
            client = DemoClient(tool, [PINE])

            def change_during_read(name, arguments):
                if change == "switch":
                    tool.client = "other"
                else:
                    client.configure([])
                    if change == "restore":
                        client.configure([PINE])
                return unique()

            with patch.object(tool, "call", side_effect=change_during_read) as call:
                panel = client.resume("继续")
                call.assert_called_once_with(TOOL, {"anchor": "继续"})
            self.assertIn("已变更", panel.text)
            self.assertNotIn("演练 A2", panel.text)
            self.assertIsNone(panel.current)
