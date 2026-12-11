"""Exercise native session identity, streamed text, counters and rejection handling."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from cli_dialogue import NativeReply, run

GEMINI_FIXTURE = r'''
import json, sys
from pathlib import Path
args=sys.argv[1:]
resuming="--resume" in args
sid=args[args.index("--resume" if resuming else "--session-id")+1]
file=Path("session-id")
if resuming and file.read_text()!=sid:
    sys.exit(2)
file.write_text(sid)
prompt=sys.stdin.read()
for event in [
    {"type":"init","session_id":sid,"model":"fixture-model"},
    {"type":"message","role":"user","content":prompt},
    {"type":"message","role":"assistant","content":"resumed" if resuming else "started"},
    {"type":"result","status":"success","stats":{"input_tokens":8,"output_tokens":2,"cached":0}}
]:
    print(json.dumps(event),flush=True)
'''


class CliDialogueTests(unittest.TestCase):
    def test_gemini_cli_resumes_exact_uuid_in_separate_process(self):
        with tempfile.TemporaryDirectory() as folder, patch("harness_keys.settings_dir", return_value=Path(folder)), patch("cli_dialogue.executable", return_value=[sys.executable, "-c", GEMINI_FIXTURE]):
            ids=[];texts=[]
            for index in range(2):
                result=run(dict(host="gemini", model="fixture-model"), Path(folder), "user text",
                           lambda channel,text:texts.append(text), threading.Event(), read_only=True,
                           resume_id=ids[0] if ids else "", bind=ids.append, on_dispatch=None)
                self.assertTrue(result["ok"])
                self.assertEqual(result["requested_model"], "fixture-model")
                self.assertEqual(result["actual_model"], "")
                self.assertEqual(result["model_source"], "request_only")
                self.assertEqual(result["usage"],dict(input_tokens=8,output_tokens=2,cache_read_tokens=0))
            self.assertEqual(ids[0],ids[1])
            self.assertEqual(texts,["started","resumed"])

    def test_claude_edit_permission_is_scoped_to_writable_turns(self):
        for read_only in (True, False):
            with patch("cli_dialogue.executable", return_value=["claude"]), patch(
                    "v6_runner._spawn", side_effect=InterruptedError) as spawn:
                with self.assertRaises(InterruptedError):
                    run(dict(host="claude", model="ollama/test"), Path.cwd(), "test",
                        lambda *args: None, threading.Event(), read_only=read_only,
                        resume_id="", bind=None, on_dispatch=None)
                argv = spawn.call_args.args[0]
                if read_only:
                    self.assertIn("--strict-mcp-config", argv)
                    self.assertNotIn("--allowedTools", argv)
                else:
                    self.assertEqual(argv[argv.index("--allowedTools") + 1], "Edit(/**)")

    def test_claude_partial_not_counted_twice(self):
        sid=str(uuid.uuid4());text=[]
        reply=NativeReply("claude",sid,None,lambda _channel,chunk:text.append(chunk))
        reply.event(dict(type="system",subtype="init",session_id=sid,model="expected"))
        reply.event(dict(type="stream_event",session_id=sid,event={"delta":{"type":"thinking_delta","thinking":"private"}}))
        reply.event(dict(type="stream_event",session_id=sid,event={"delta":{"type":"text_delta","text":"ok"}}))
        reply.event(dict(type="assistant",session_id=sid,message={"content":[{"type":"text","text":"ok"}]}))
        reply.event(dict(type="result",session_id=sid,subtype="success",is_error=False,result="ok",usage={"input_tokens":2}))
        self.assertEqual(text,["ok"])
        self.assertNotIn("cache_write_tokens",reply.usage)
        for value in (0, 19, 19):
            reply.event(dict(type="result",session_id=sid,subtype="success",is_error=False,result="ok",
                             usage={"input_tokens":2,"cache_creation_input_tokens":value}))
            self.assertEqual(reply.usage["cache_write_tokens"], value)
        self.assertTrue(reply.ended)
        self.assertEqual(reply.usage,{"input_tokens":2,"cache_write_tokens":19})

    def test_session_mismatch_and_service_refusal(self):
        sid=str(uuid.uuid4());text=[]
        reply=NativeReply("gemini",sid,None,lambda _channel,chunk:text.append(chunk))
        with self.assertRaises(ValueError):
            reply.event(dict(type="init", session_id=str(uuid.uuid4())))
        reply.event(dict(type="init", session_id=sid))
        reply.event(dict(type="message",role="user",content="echo"))
        reply.event(dict(type="result",status="error",error={"message":"403 Forbidden"}))
        self.assertFalse(reply.ended)
        self.assertTrue(reply.error)
        self.assertEqual(text,[])

