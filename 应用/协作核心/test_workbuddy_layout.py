import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import workbuddy_executor as wb


class WorkBuddyLayoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "install"
        self.root.mkdir()

    def package(self, payload, exe, version):
        (payload / exe).touch()
        resources = payload / "resources"
        cli = resources / "app.asar.unpacked/cli"
        (cli / "bin").mkdir(parents=True)
        (cli / "dist").mkdir()
        (cli / "bin/codebuddy").touch()
        (cli / "dist/codebuddy-lite-wb.mjs").touch()
        (cli / "product.json").write_text('{"productName":"WorkBuddy"}')
        pkg = json.dumps({"name": "@genie/workbuddy-desktop", "version": version}).encode()
        index = json.dumps({"files": {"package.json": {"size": len(pkg), "offset": "0"}}}).encode()
        (resources / "app.asar").write_bytes(struct.pack("<4I", 4, 8+len(index), 0, len(index)) + index + pkg)

    def record(self, version="5.12.3", state="healthy"):
        (self.root / "activation.record").write_text(f"WB-ACTIVATION-1\n1\n{state}\n{version}\n-\n0\n")

    def test_flat_install_and_environment(self):
        self.package(self.root, "WorkBuddy.exe", "5.8.2")
        with patch.dict("os.environ", {wb.HOME_ENV: str(self.root)}):
            self.assertEqual(wb.installation()["executable"], str(self.root / "WorkBuddy.exe"))

    def test_standard_install_is_discovered_without_configuration(self):
        self.package(self.root, "WorkBuddy.exe", "5.8.2")
        with patch.dict(os.environ, {wb.HOME_ENV: ""}), patch.object(
                wb, "_candidate_homes", return_value=[self.root.parent / "missing", self.root]):
            self.assertEqual(wb.installation_layout("").home, self.root.resolve())

    def test_active_version_wins_over_flat_and_newer_unused_versions(self):
        self.package(self.root, "WorkBuddy.exe", "5.8.2")
        for version in ("5.12.3", "5.13.0"):
            payload = self.root / "versions" / version
            payload.mkdir(parents=True)
            self.package(payload, "WorkBuddy-app.exe", version)
        self.record()
        info = wb.installation(self.root)
        self.assertEqual(info["version"], "5.12.3")
        self.assertEqual(Path(info["executable"]).parent, self.root / "versions/5.12.3")
        self.assertTrue(Path(info["cli"]).is_relative_to(Path(info["executable"]).parent))

    def test_invalid_record_or_missing_payload_does_not_use_a_stale_flat_install(self):
        self.package(self.root, "WorkBuddy.exe", "5.8.2")
        for version, state in [("../outside","healthy"), ("C:/outside","healthy"), ("5.12.3","unknown"), ("5.12.3","healthy")]:
            with self.subTest(version=version, state=state):
                self.record(version, state)
                self.assertFalse(wb.availability(self.root)["installed"])

    def test_version_must_match_asar(self):
        payload = self.root / "versions/5.12.3"
        payload.mkdir(parents=True)
        self.package(payload, "WorkBuddy-app.exe", "5.8.2")
        self.record()
        self.assertFalse(wb.availability(self.root)["installed"])

    def test_resolved_paths_must_stay_inside_installation(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        self.package(outside, "WorkBuddy-app.exe", "5.12.3")
        link = self.root / "versions/5.12.3"
        link.parent.mkdir()
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.record()
        self.assertFalse(wb.availability(self.root)["installed"])

    def test_v6_fallback_uses_the_selected_projects_install_and_profile(self):
        import threading
        import v6_runner

        config = {"home": str(self.root), "profile": str(self.root.parent / "profile")}
        executor = v6_runner.StreamingExecutor(lambda: config)
        with patch("stage_executors.discover_gateway", side_effect=OSError("offline")), \
                patch("stage_executors.run_workbuddy_fallback", return_value={"ok": True, "output": "test"}) as stage:
            result = executor({"host": "workbuddy", "model": "fixture", "effort": "high"},
                              self.root, "test", lambda *_: None, threading.Event())
        self.assertTrue(result["ok"])
        self.assertEqual(stage.call_args.kwargs["wb_home"], config["home"])
        self.assertEqual(stage.call_args.kwargs["wb_profile"], config["profile"])
