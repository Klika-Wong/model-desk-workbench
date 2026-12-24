"""Offline acceptance for shared hosts, real terminal and dispatch limits."""
import asyncio
from pathlib import Path
import io
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

import httpx
import stage_executors as adapters
from task_policy import Attempt, policy
from v6_runner import TerminalManager, StreamingExecutor, _local_reply


class Boundaries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name).resolve()
        self.cancel = threading.Event()
        self.attempt = Attempt(policy(dict(seconds=1, output_kib=16)), self.cwd)

    def local(self, response):
        original = httpx.AsyncClient
        transport = httpx.MockTransport(lambda request: response)
        with patch.object(httpx, "AsyncClient", side_effect=lambda **kw: original(transport=transport, **kw)):
            return asyncio.run(_local_reply("fixture", "fixture", self.cancel, self.attempt))

    def test_local_valid_and_excess_text(self):
        result = self.local(httpx.Response(200, json={"response": "sample", "eval_count": 2}))
        self.assertEqual(result["usage"]["output_tokens"], 2)
        result = self.local(httpx.Response(200, json={"response": "字"*5600}))
        self.assertTrue(result["result_unknown"])
        self.assertEqual(self.attempt.reason, "output_limit")

    def test_local_excess_metadata(self):
        result = self.local(httpx.Response(200, json={"extra": "a"*99000}))
        self.assertTrue(result["result_unknown"])
        self.assertEqual(self.attempt.reason, "output_limit")

    def slow(self, cancel):
        event = self.cancel
        class Slow(httpx.AsyncByteStream):
            closed = False
            async def __aiter__(self):
                if cancel:
                    event.set()
                await asyncio.sleep(5)
                yield b"{}"

            async def aclose(self):
                self.closed = True

        stream = Slow()
        start = time.monotonic()
        result = self.local(httpx.Response(200, stream=stream))
        self.assertTrue(stream.closed)
        self.assertLess(time.monotonic()-start, 3)
        return result

    def test_local_timeout(self):
        self.assertTrue(self.slow(False)["result_unknown"])
        self.assertEqual(self.attempt.reason, "timeout")

    def test_local_cancel(self):
        self.assertTrue(self.slow(True)["cancelled"])
        self.assertFalse(self.attempt.reason)

    def test_gateway_single_deadline_no_replay(self):
        for operation, reason in (("timeout", "timeout"), ("output", "output_limit")):
            self.attempt.reason = ""
            client = Mock()
            def prompt(*args, **kwargs):
                if operation == "timeout":
                    raise TimeoutError()
                client.chunks.append("字"*5600)
            client.prompt.side_effect = prompt
            with self.attempt.bind(), patch.object(adapters, "discover_gateway", return_value=("fixture",None)), \
                    patch.object(adapters, "WorkbuddyGatewayAcp", return_value=client), \
                    patch.object(adapters, "run_workbuddy_fallback") as fallback:
                start = time.monotonic()
                result = StreamingExecutor()._workbuddy(dict(model="fixture",effort="default"),
                    self.cwd, "fixture", lambda *_: None, self.cancel)
                self.assertTrue(result["result_unknown"])
                self.assertEqual(self.attempt.reason, reason)
                deadline = client.prompt.call_args.kwargs["deadline"]
                self.assertEqual(client.connect.call_args.kwargs["deadline"], deadline)
                self.assertLess(deadline - start, 1.2)
                fallback.assert_not_called()
                client.close.assert_called_once()

    def test_gateway_wire_and_acp_envelope_are_bounded(self):
        client = adapters.WorkbuddyGatewayAcp("http://localhost", "")
        client.output_budget = self.attempt
        client.wire_remaining = 50
        with self.assertRaises(adapters.StageInterrupted):
            client._read_response(io.BytesIO(b"z"*2000), line=True)
        self.assertEqual(self.attempt.reason, "output_limit")
        self.attempt.reason = ""
        lines = adapters._read_lines(io.StringIO("z"*150000), budget=self.attempt)
        self.assertIsNone(lines.get(timeout=2))
        self.assertEqual(self.attempt.reason, "output_limit")

    def test_terminal_forbids_fake_readonly_and_bad_values(self):
        term = TerminalManager(self.cwd)
        for value in ({"read_only": True}, {"seconds": 0}, {"cpu_percent": True}, []):
            with self.assertRaises(ValueError):
                term.execute("sample", "Get-Location", value)
        self.assertFalse(term.sessions)

    @unittest.skipUnless(os.name == "nt", "Windows Job")
    def test_terminal_timeout_and_reuse(self):
        term = TerminalManager(self.cwd)
        self.addCleanup(term.shutdown)
        term.execute("sample", "Start-Sleep -Seconds 6", {"seconds": 1, "cpu_percent": 25})
        term.wait("sample")
        stats = term.bus.history[-1]["data"]["execution_stats"][0]
        self.assertTrue(stats["timeout"])
        self.assertEqual(stats["cpu_percent"], 25)
        term.execute("sample", "Set-Location ..")
        term.wait("sample")
        self.assertEqual(term.status("sample")["cwd"], str(self.cwd))
        self.assertIn("下次从项目根目录", str(term.bus.history))
        self.assertEqual(term.bus.history[-1]["data"]["exit_code"], 0)

    @unittest.skipUnless(os.name == "nt", "Windows Job")
    def test_terminal_output_cap(self):
        term = TerminalManager(self.cwd)
        self.addCleanup(term.shutdown)
        term.execute("sample", "Write-Output ('a' * 64000)", {"output_kib": 16})
        term.wait("sample")
        self.assertNotEqual(term.bus.history[-1]["data"]["exit_code"], 0)
        self.assertIn("输出达到上限", str(term.bus.history))
        self.assertNotIn("a"*17000, str(term.bus.history))

    @unittest.skipUnless(os.name == "nt", "Windows AppContainer")
    def test_container_snapshot_does_not_expose_original_or_sibling(self):
        a = self.cwd / "alpha"
        b = self.cwd / "beta"
        a.mkdir()
        b.mkdir()
        (a / "说明.md").write_text("ALLOWED_SAMPLE\n")
        other = b / "other.txt"
        other.write_text("SIBLING_SAMPLE")
        term = TerminalManager(a)
        self.addCleanup(term.shutdown)
        def execute(command, input_file="说明.md"):
            term.bus.history.clear()
            term.execute("sample", command, {"seconds":10}, shell="isolated_cmd",input_file=input_file)
            state = term.wait("sample", 15)
            self.assertFalse(Path(state["proc"].task_attempt.cwd).exists())
            return ("".join(m["data"].get("text","") for m in term.bus.history),
                    term.bus.history[-1]["data"]["exit_code"])
        with patch.dict(os.environ, {"WORKBENCH_FIXTURE_ONLY":"ENV_SAMPLE"}):
            output, code = execute('type input.txt & if defined WORKBENCH_FIXTURE_ONLY echo ENV_SAMPLE')
            self.assertEqual(code,0,output)
            self.assertIn("ALLOWED_SAMPLE",output)
            self.assertNotIn("ENV_SAMPLE",output)
        output, code = execute(f'cmd /d /c type "{other}"')
        self.assertNotEqual(code, 0,output)
        self.assertNotIn("SIBLING_SAMPLE", output)
        output, code = execute(f'echo CHANGED > "{a / "说明.md"}"')
        self.assertNotEqual(code, 0,output)
        self.assertEqual((a/"说明.md").read_text(),"ALLOWED_SAMPLE\n")
        output, code = execute("echo CHANGED > input.txt")
        self.assertNotEqual(code, 0,output)
        output, code = execute("type input.txt","")
        self.assertNotEqual(code,0)
        self.assertNotIn("ALLOWED_SAMPLE",output)

    @unittest.skipUnless(os.name == "nt", "Windows AppContainer")
    def test_container_no_silent_fallback(self):
        term = TerminalManager(self.cwd)
        for field in [{"shell":"other"}, {"shell":None}, {"input_file":"file.txt"},
                      {"shell":"isolated_cmd","input_file":"../file.txt"},
                      {"shell":"isolated_cmd","input_file":".workbench/file.txt"}]:
            with self.assertRaises(ValueError):
                term.execute("t","echo test",**field)
        with patch("v6_runner._spawn",side_effect=OSError("not available")) as spawn:
            with self.assertRaises(OSError):
                term.execute("t","echo test",shell="isolated_cmd")
            self.assertEqual(spawn.call_count,1)
            self.assertIn("isolated_terminal.py",spawn.call_args.args[0][5])

    @unittest.skipUnless(os.name == "nt", "Windows AppContainer")
    def test_snapshot_rejects_oversize_and_hardlink(self):
        term = TerminalManager(self.cwd)
        big=self.cwd/"large"
        big.write_bytes(b"x"*(1024*1024+1))
        with self.assertRaises(ValueError):
            term.execute("s","type input.txt",shell="isolated_cmd",input_file="large")
        big.write_text("sample")
        (self.cwd/"link").hardlink_to(big)
        with self.assertRaises(ValueError):
            term.execute("s","type input.txt",shell="isolated_cmd",input_file="link")

    def test_native_workbuddy_output_stops_before_next_chunk(self):
        import workbuddy_native_stage as native
        client=Mock()
        received=[]
        def request(method, params, **kwargs):
            if method=="session/prompt":
                for i in range(5):
                    received.append(i)
                    kwargs["event"]({"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":"z"*9000}})
                return {"stopReason":"end_turn"}
            return {"sessionId":"sample"}
        client.request.side_effect=request
        with self.attempt.bind(), patch.object(native.wb,"installation",return_value={}), \
                patch.object(native.host,"create_client",return_value=client):
            result=native.run_workbuddy_native_stage(self.cwd,{"model":"fixture","prompt":"sample"},None,
                                                      call_id="fixture",ledger=object())
        self.assertEqual(received,[0,1])
        self.assertEqual(self.attempt.reason,"output_limit")
        self.assertTrue(result["result_unknown"])
        client.close.assert_called_once()

    def test_confirmed_tool_pairs_only(self):
        from cli_dialogue import NativeReply
        for host in ("claude","gemini"):
            budget = Attempt(policy({}), self.cwd)
            reply = NativeReply(host,"fixture",None,lambda *_:None)
            def pair(name,i,failed=False):
                if host=="claude":
                    reply.event(dict(type="assistant",message={"content":[dict(type="tool_use",name=name,id=i)]}))
                    reply.event(dict(type="user",message={"content":[dict(type="tool_result",tool_use_id=i,is_error=failed)]}))
                else:
                    reply.event(dict(type="tool_use",tool_id=i,tool_name=name))
                    reply.event(dict(type="tool_result",tool_id=i,status="error" if failed else "success"))
            with budget.bind():
                pair("Read","not-initialized")
                reply.event(dict(type="init",session_id="fixture"))
                pair("Bash","failed",True)
                pair("unrecognized","ignore")
                pair("Read" if host=="claude" else "read_file","first")
                pair("Edit" if host=="claude" else "replace","second")
            result={"ok":True}
            budget.finish(result,False)
            self.assertEqual(result["tool_steps"],["读取文件","编辑文件"])
            self.assertFalse(budget.pending_tools)

    @unittest.skipUnless(os.name == "nt", "Windows AppContainer")
    def test_isolated_cancel_timeout_and_cleanup(self):
        import isolated_terminal as broker
        import sys
        import v6_runner
        original = v6_runner._spawn
        # A deterministic idle broker exercises timeout and cancellation even
        # on systems where AppContainer has no sleep utility.
        owned = []
        class Profile(broker.ContainerProfile):
            def __init__(self):
                super().__init__()
                owned.append(self)
        def idle(args, cwd, **kw):
            return original([sys.executable, "-I", "-c", "import time;time.sleep(6)"], cwd, **kw)
        term = TerminalManager(self.cwd)
        self.addCleanup(term.shutdown)
        with patch.object(broker, "ContainerProfile", Profile), patch.object(v6_runner, "_spawn", side_effect=idle):
            for cancel in (False, True):
                term.execute("sample", "echo sample", {"seconds": 1}, shell="isolated_cmd")
                if cancel:
                    term.kill("sample")
                state = term.wait("sample")
                self.assertIsNone(owned[-1].name)
                self.assertFalse(Path(state["proc"].task_attempt.cwd).exists())
                self.assertNotEqual(term.bus.history[-1]["data"]["exit_code"], 0)
                if not cancel:
                    self.assertTrue(state["proc"].task_stats["timeout"])
        term.execute("sample", "echo AFTER_CLEANUP", shell="isolated_cmd")
        term.wait("sample")
        self.assertIn("AFTER_CLEANUP", str(term.bus.history))
        self.assertEqual(term.bus.history[-1]["data"]["exit_code"], 0)
