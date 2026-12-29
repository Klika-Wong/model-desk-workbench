import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import first_use
from shared_memory import import_selected
from v6_store import V6Store


class FirstUseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "项目 A"
        self.project.mkdir()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root / "local"),
            CODEX_HOME=str(self.root / "codex"), CLAUDE_CONFIG_DIR=str(self.root / "claude"),
            OPENCODE_CONFIG_DIR=str(self.root / "opencode")))
        self.enterContext(patch.object(Path, "home", return_value=self.root))

    def test_windows_guidance_keeps_powershell_quotes_and_console_python(self):
        with patch("first_use.os") as platform, patch.object(sys, "executable", str(self.root / "pythonw.exe")):
            platform.name = "nt"
            text = first_use.guidance(self.root / "A'B", ["Claude Code"])
        self.assertIn("PowerShell", text)
        self.assertIn("\n& '", text)
        self.assertIn("python.exe' -X utf8", text)
        self.assertIn("A''B' inspect", text)
        self.assertIn("A''B' connect", text)

    def test_owner_selects_global_and_registered_sources(self):
        notes = self.root / "notes"
        notes.mkdir()
        (notes / "decision.md").write_text("# Decision\nUse SQLite.", encoding="utf8")
        (notes / "settings.json").write_text("{}", encoding="utf8")
        global_file = self.root / "claude/CLAUDE.md"
        global_file.parent.mkdir()
        global_file.write_text("# Preference\nUse short titles.", encoding="utf8")
        first_use.register(self.project, "My AI", "", str(notes))
        sources = first_use.user_files(self.project)
        self.assertEqual({p.name for _, p in sources.values()}, {"decision.md", "CLAUDE.md"})
        self.assertFalse(first_use.custom(self.root))
        store = V6Store(self.project, hosts_override={})
        with self.assertRaises(ValueError):
            import_selected(store, list(sources))
        report = import_selected(store, list(sources), owner_sources=True)
        self.assertEqual((report["review"],report["errors"]), (2, []))
        self.assertEqual(import_selected(store,list(sources),owner_sources=True)["duplicate"], 2)
        (notes / "decision.md").unlink()
        with self.assertRaises(ValueError):
            import_selected(store, list(sources), owner_sources=True)

    def test_damaged_network_settings_can_be_repaired(self):
        path = first_use.settings_dir() / "network.json"
        path.parent.mkdir(parents=True)
        (path.parent / "magpie-key.dpapi").touch()
        for damaged in (b"{", b"[]", b'{"gateway": "yes"}', b"\xff"):
            path.write_bytes(damaged)
            settings, warning = first_use.network_state()
            self.assertTrue(warning)
            self.assertFalse(settings["gateway"])
            self.assertTrue(first_use.gateway_disabled())
            self.assertEqual(path.read_bytes(), damaged)
        first_use.save_network("direct", 1234, False)
        self.assertEqual(next(path.parent.glob("network.invalid-*.bak")).read_bytes(), damaged)
        self.assertEqual(first_use.network_state(), (dict(mode="direct", port=1234, gateway=False), ""))

    def test_windows_exceptions_merge_with_environment(self):
        first_use.save_network("system", 7897, False)
        if os.name != "nt":
            self.enterContext(patch.object(first_use, "os", SimpleNamespace(name="nt", environ=os.environ)))
            self.enterContext(patch.dict(sys.modules, winreg=MagicMock()))
        rules = dict(ProxyEnable=1, ProxyOverride="intranet.example;*.corp.example;<local>;10.*")
        with patch("winreg.OpenKey"), patch("winreg.QueryValueEx", side_effect=lambda key, name: (rules[name], 1)), \
                patch("urllib.request.getproxies", return_value={"http":"http://proxy.example", "no":"env.example"}):
            env = first_use.proxy_env()
            self.assertEqual(env["NO_PROXY"], "env.example,intranet.example,.corp.example,127.0.0.1,localhost,::1")
            with patch("urllib.request.getproxies", return_value={"no": "env.example"}), \
                    patch("urllib.request.getproxies_registry", return_value={"https": "http://proxy.example"}, create=True):
                self.assertEqual(first_use.proxy_env()["HTTPS_PROXY"], "http://proxy.example")
            first_use.save_network("local", 7890, False)
            self.assertNotIn("intranet.example", first_use.proxy_env()["NO_PROXY"])

    @unittest.skipUnless(os.name == "nt", "Windows WorkBuddy gateway")
    def test_desktop_gateway_hands_port_to_standalone(self):
        import workbuddy_gateway as gateway
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.enterContext(patch.object(gateway, "PORT", port))
        first_use.save_network("system", 7890, True)
        def launch(standalone):
            script = ("import sys,workbuddy_gateway as gw; gw.PORT=int(sys.argv[1]); "
                      "gw.relay_key=lambda: None; gw.serve(standalone=sys.argv[2]=='True')")
            proc = subprocess.Popen([sys.executable, "-B", "-c", script, str(port), str(standalone)],
                                    cwd=Path(__file__).parent, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            def cleanup():
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=10)
            self.addCleanup(cleanup)
            for _ in range(100):
                if proc.poll() is not None:
                    self.fail("gateway exited before binding")
                with socket.socket() as probe:
                    probe.settimeout(.05)
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        return proc
                time.sleep(.05)
            self.fail("no listener")
        desktop = launch(False)
        first_use.save_network("system", 7890, False)
        self.assertEqual(gateway.stop_desktop_gateway(), "")
        self.assertEqual(desktop.wait(timeout=10), 0)
        standalone = launch(True)
        self.assertIn("其他实例", gateway.stop_desktop_gateway())
        self.assertIsNone(standalone.poll())

    def test_process_proxy_and_gateway_preferences(self):
        self.assertFalse(first_use.network()["gateway"])
        self.assertFalse(first_use.gateway_disabled())
        self.assertEqual(first_use.proxy_env()["HTTPS_PROXY"],"http://127.0.0.1:7897")
        first_use.save_network("system", 7897, False)
        with patch("urllib.request.getproxies", return_value={"https":"http://proxy.test:1234"}):
            self.assertEqual(first_use.proxy_env()["HTTPS_PROXY"], "http://proxy.test:1234")
        first_use.save_network("local", 18888, True)
        env = first_use.proxy_env()
        self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:18888")
        self.assertIn("127.0.0.1",env["NO_PROXY"])
        first_use.save_network("direct", 18888, False)
        self.assertTrue(first_use.gateway_disabled())
        self.assertNotIn("HTTPS_PROXY",first_use.proxy_env())
        self.assertEqual(first_use.proxy_env()["NO_PROXY"],"*")
        with self.assertRaises(ValueError):
            first_use.save_network("local", 0, False)
        self.assertEqual(first_use.network()["mode"], "direct")
