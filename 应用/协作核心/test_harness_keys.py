"""Exercise per-client bindings with isolated user settings and synthetic credentials."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import cli_dialogue
import gemini_launcher
import harness_keys as keys
from v6_server import WorkbenchService


class HarnessKeyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP") if name in os.environ}
        env["LOCALAPPDATA"] = str(self.root)
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(patch.object(keys, "_has_google_reference", return_value=False))
        self.secret = uuid4().hex
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.service = WorkbenchService(self.root, hosts_override={})
        self.addCleanup(self.service.shutdown)
        self.proxy = {"HTTPS_PROXY": "http://127.0.0.1:7897", "NO_PROXY": "localhost", "PATH": env.get("PATH", "")}

    def request(self, method, body=None):
        return self.service.dispatch(method, "network/harness-keys", {}, body or {})

    def test_auto_reference_tracks_selected_source_and_does_not_modify_parent(self):
        with patch.dict(os.environ, {"GOOGLE_API_KEY": self.secret}):
            status = self.request("POST", dict(host="gemini", mode="auto", source="GOOGLE_API_KEY"))
            self.assertNotIn(self.secret, json.dumps(status))
            self.assertNotIn(self.secret, keys._path("gemini").read_text(encoding="utf8"))
            replacement = uuid4().hex
            os.environ["GOOGLE_API_KEY"] = replacement
            base = dict(self.proxy, GOOGLE_GENAI_USE_VERTEXAI="true", GOOGLE_GEMINI_BASE_URL="http://localhost:1")
            child = keys.launch_env("gemini", base)
            self.assertEqual(child["GEMINI_API_KEY"], replacement)
            self.assertEqual(child["GEMINI_CLI_AUTH_OVERRIDE"], "gemini-api-key")
            self.assertEqual(child["GOOGLE_GEMINI_BASE_URL"], "https://generativelanguage.googleapis.com")
            self.assertNotIn("GOOGLE_GENAI_USE_VERTEXAI", child)
            self.assertNotIn("GEMINI_API_KEY", os.environ)
            self.assertEqual(child["HTTPS_PROXY"], self.proxy["HTTPS_PROXY"])
            self.assertEqual(keys.launch_env("claude", base), base)
        with self.assertRaisesRegex(ValueError, "来源不可用"):
            keys.launch_env("gemini", self.proxy)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_manual_binding_is_sealed_and_readable_after_another_service_starts(self):
        original = dict(self.proxy, ANTHROPIC_CUSTOM_HEADERS="example", ANTHROPIC_AUTH_TOKEN="other")
        status = self.request("POST", dict(host="claude", mode="manual", key=self.secret))
        self.assertNotIn(self.secret, json.dumps(status))
        self.assertNotIn("sealed", json.dumps(status))
        manual = next(h for h in status["hosts"] if h["id"]=="claude")
        self.assertEqual(manual["mode"], "manual")
        self.assertNotIn(self.secret, keys._path("claude").read_text(encoding="utf8"))
        import subprocess
        # The child receives a digest for comparison, never the synthetic key.
        import hashlib
        checked = subprocess.run([sys.executable, "-B", "-c",
            "import hashlib,harness_keys as k,sys; key=k.launch_env('claude',{})['ANTHROPIC_API_KEY'];"
            "sys.exit(hashlib.sha256(key.encode()).hexdigest()!=sys.argv[1])",
            hashlib.sha256(self.secret.encode()).hexdigest()], cwd=Path(keys.__file__).parent,
            capture_output=True, timeout=10)
        self.assertEqual(checked.returncode, 0)
        child = keys.launch_env("claude", original)
        self.assertEqual(child["ANTHROPIC_BASE_URL"], "https://api.anthropic.com")
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", child)
        self.assertNotIn("ANTHROPIC_CUSTOM_HEADERS", child)
        self.assertEqual(child["HTTPS_PROXY"], self.proxy["HTTPS_PROXY"])
        self.assertEqual(keys.launch_env("gemini", original), original)
        self.request("POST", dict(host="claude", mode="off"))
        self.assertFalse(keys._path("claude").exists())
        self.assertEqual(keys.launch_env("claude", original), original)

    def test_invalid_sources_or_secrets_leave_state_intact(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.secret}):
            self.request("POST", dict(host="claude", mode="auto", source="ANTHROPIC_API_KEY"))
            before = self.request("GET")
            for data in [dict(host="claude", mode="auto", source="GEMINI_API_KEY"),
                         dict(host="gemini", mode="manual", key=self.secret+"\n"),
                         dict(host="../claude", mode="off")]:
                with self.assertRaises(ValueError) as error:
                    self.request("POST", data)
                self.assertNotIn(self.secret, str(error.exception))
                self.assertEqual(self.request("GET"), before)

    def test_chat_launch_scopes_cloud_key_and_keeps_local_ollama(self):
        class Captured(Exception):
            pass
        captured = []
        def spawn(args, cwd, env):
            captured.append((args, env))
            raise Captured
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.secret}), \
             patch("first_use.proxy_env", return_value=self.proxy), \
             patch.object(cli_dialogue, "executable", return_value=["host"]), \
             patch("v6_runner._spawn", side_effect=spawn):
            self.request("POST", dict(host="claude", mode="auto", source="ANTHROPIC_API_KEY"))
            for model in ("sonnet", "ollama/model:latest"):
                with self.assertRaises(Captured):
                    cli_dialogue.run(dict(host="claude", model=model), self.root, "test", lambda *args: None,
                                     threading.Event(), read_only=True, resume_id="", bind=None, on_dispatch=None)
        (cloud_args, cloud), (local_args, local) = captured
        self.assertNotIn(self.secret, str(cloud_args + local_args))
        self.assertEqual(cloud["ANTHROPIC_API_KEY"], self.secret)
        self.assertEqual(local["ANTHROPIC_BASE_URL"], "http://127.0.0.1:11434")
        self.assertNotIn(self.secret, str(local))
        self.assertIn("127.0.0.1", local["NO_PROXY"])

    def test_interactive_gemini_launch_uses_child_environment(self):
        if os.name != "nt":
            # Simulate only this launcher's Windows console API, not the whole interpreter.
            self.enterContext(patch.object(gemini_launcher, "os", SimpleNamespace(name="nt")))
            self.enterContext(patch.object(gemini_launcher, "subprocess",
                                           SimpleNamespace(CREATE_NEW_CONSOLE=0x10, Popen=None)))
        with patch.dict(os.environ, {"GEMINI_API_KEY": self.secret}), \
             patch.object(gemini_launcher.shutil, "which", return_value="gemini.exe"), \
             patch.object(gemini_launcher.subprocess, "Popen") as spawn, \
             patch("first_use.proxy_env", return_value=self.proxy):
            self.request("POST", dict(host="gemini", mode="auto", source="GEMINI_API_KEY"))
            spawn.return_value.pid = 123
            result = gemini_launcher.launch(self.root)
            self.assertEqual(result["pid"], 123)
            self.assertNotIn(self.secret, str(result))
            self.assertNotIn(self.secret, str(spawn.call_args.args))
            self.assertEqual(spawn.call_args.kwargs["env"]["GEMINI_API_KEY"], self.secret)
            self.assertEqual(spawn.call_args.kwargs["creationflags"], gemini_launcher.subprocess.CREATE_NEW_CONSOLE)

    def test_bound_key_is_hidden_in_streamed_reply_diagnostics_and_result(self):
        from v6_runner import StreamingExecutor, _spawn
        fixture = """
import json, os, sys
key = os.environ['GEMINI_API_KEY']
parts = [key[:5], key[5:]]
if '--session-id' in sys.argv:
    sid = sys.argv[sys.argv.index('--session-id')+1]
    print(json.dumps(dict(type='init', session_id=sid, model='test-model')))
print('diagnostic ' + key, file=sys.stderr)
for text in parts:
    print(json.dumps(dict(type='message', role='assistant', content=text)))
print(json.dumps(dict(type='result', status='success', stats={})))
"""
        captured = []
        def emit(channel, text):
            captured.append((channel,text))
        def spawn(args, cwd, env):
            return _spawn([sys.executable, "-c", fixture, *args[1:]], cwd, env)
        with patch.dict(os.environ, {"GEMINI_API_KEY": self.secret}), \
             patch("first_use.proxy_env", return_value=self.proxy), \
             patch("stage_executors._opencode_proxy_env", return_value=self.proxy), \
             patch("cli_dialogue.executable", side_effect=lambda host: ["gemini"]), \
             patch("v6_runner.shutil.which", return_value="gemini"), \
             patch("v6_runner._spawn", side_effect=spawn):
            self.request("POST", dict(host="gemini", mode="auto", source="GEMINI_API_KEY"))
            for prepared in (True, False):
                captured.clear()
                result = StreamingExecutor()(dict(host="gemini", model="test-model", effort="default"),
                    self.root, "test", emit, threading.Event(), prepared_context=prepared)
                self.assertTrue(result["ok"])
                self.assertFalse(self.secret in "".join(chunk for _, chunk in captured))
                self.assertFalse(self.secret in json.dumps(result))



    def test_auto_environment_source_is_only_forwarded_to_selected_client(self):
        from first_use import proxy_env
        from v6_runner import _spawn
        with patch.dict(os.environ, {"GOOGLE_API_KEY": self.secret}):
            self.request("POST", dict(host="gemini", mode="auto", source="GOOGLE_API_KEY"))
            base = proxy_env()
            self.assertNotIn("GOOGLE_API_KEY", base)
            self.assertFalse(self.secret in str(keys.launch_env("claude", base)))
            self.assertEqual(keys.launch_env("gemini", base)["GEMINI_API_KEY"], self.secret)
            with patch("v6_runner.TaskProcess") as popen:
                _spawn([sys.executable, "--version"], self.root)
            self.assertFalse(self.secret in str(popen.call_args.kwargs["env"]))
            self.request("POST", dict(host="gemini", mode="off"))
            self.assertEqual(proxy_env().get("GOOGLE_API_KEY"), self.secret)



    def test_catalog_and_stage_apply_the_gemini_binding_safely(self):
        import subprocess
        from types import SimpleNamespace
        import stage_executors
        invocations = []
        def run(args, **kwargs):
            supplied = kwargs["env"]
            invocations.append(supplied.get("GEMINI_API_KEY"))
            if "--list-models" in args:
                out = "test-model (test)\n" + self.secret + " (diagnostic)\n"
            else:
                out = json.dumps({"response": "reply " + self.secret})
            return subprocess.CompletedProcess(args, 0, out, "")
        with patch.dict(os.environ, {"GEMINI_API_KEY": self.secret}), \
             patch("v6_server.shutil.which", return_value=sys.executable), \
             patch("subprocess.run", side_effect=run), patch("stage_executors.run_task", side_effect=run), \
             patch("first_use.proxy_env", return_value=self.proxy), \
             patch("stage_executors.prepare_stage_prompt", return_value=("sample", {})):
            self.request("POST", dict(host="gemini", mode="auto", source="GEMINI_API_KEY"))
            catalog = self.service.catalog(SimpleNamespace(project=self.root), "gemini", preview=True)
            self.assertFalse(self.secret in str(catalog))
            self.assertEqual(catalog["models"], ["test-model"])
            stage = stage_executors.run_gemini_stage(self.root, {"model":"test-model"}, None,
                ledger=object(), executable=sys.executable)
            self.assertTrue(stage["ok"])
            self.assertFalse(self.secret in str(stage))
            self.assertEqual(invocations, [self.secret] * 3)



@unittest.skipUnless(os.name == "nt", "Windows Credential Manager metadata")
class ReferenceDiscoveryTests(unittest.TestCase):
    def test_known_target_metadata_and_missing_reference(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as folder, \
             patch.dict(os.environ, {"SYSTEMROOT": folder}, clear=True), \
             patch("harness_keys.subprocess.run") as command:
            for metadata, code, present in (
                (b"    Target: LegacyGeneric:target=gemini-api:api-key\r\n", 0, True),
                (b"    * NONE *\r\n", 0, False),
                (b"    Target: LegacyGeneric:target=gemini-api:api-key-old\r\n", 0, False),
                (b"", 1, False),
            ):
                with self.subTest(code=code, present=present):
                    command.return_value = CompletedProcess([], code, metadata, b"")
                    self.assertEqual(keys._has_google_reference(), present)
                    self.assertEqual(command.call_args.args[0],
                                     [str(Path(folder) / "System32/cmdkey.exe"), "/list:" + keys.GOOGLE_KEYRING])



if __name__ == "__main__":
    unittest.main()
