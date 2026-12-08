import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_process_proxy_and_gateway_preferences(self):
        self.assertFalse(first_use.network()["gateway"])
        self.assertFalse(first_use.gateway_disabled())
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
