"""End-to-end HTTP integration tests for v2 routes, UI static modules, and check_workbench."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

CORE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CORE_DIR.parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

import check_workbench  # noqa: E402
from project_connector import Exchange  # noqa: E402
from workbench_ui import create_ui_server  # noqa: E402


def _http(url: str, data: dict | None = None):
    opener = build_opener(ProxyHandler({}))
    if data is None:
        req = Request(url, method="GET")
    else:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = Request(url, data=raw, headers={"Content-Type": "application/json"}, method="POST")
    with opener.open(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _http_raw(url: str) -> bytes:
    opener = build_opener(ProxyHandler({}))
    with opener.open(url, timeout=5) as resp:
        return resp.read()


class V2RoutesEndToEndTests(unittest.TestCase):
    def test_full_v2_routes_static_modules_and_check_workbench(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "c_workbench"
            proj.mkdir()
            (proj / "PROJECT_CONTEXT.md").write_text("# Test project\n\nFixture context.",encoding="utf8")
            legacy = proj / "工作台新界面"
            legacy.mkdir()
            # This marker is the legacy health command's documented page contract.
            (legacy/"index.html").write_text('<main id="taskDetailPanel"></main>',encoding="utf8")

            ex = Exchange(proj)
            task = ex.enqueue("t-v2", "goal", ["PROJECT_CONTEXT.md"], ["cond"])
            claimed = ex.claim(task["id"], "worker-wb")
            ex.submit(task["id"], claimed["claim"], "submitted")

            server = create_ui_server(ex, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_port
            base = f"http://127.0.0.1:{port}"
            try:
                # 1. Existing check_workbench health check must pass 100%
                chk = check_workbench.check(proj, port)
                self.assertTrue(chk["ok"])

                # Exercise the built frontend now shipped from the authenticated V6 asset route.
                from starlette.testclient import TestClient
                from v6_server import create_app
                with TestClient(create_app(proj, auth_nonce="fixture"),base_url="http://127.0.0.1") as desktop:
                    page = desktop.get("/",headers={"x-wb-nonce":"fixture"})
                    self.assertEqual(page.status_code,200)
                    urls = re.findall(r'(?:src|href)="([^"]*assets/[^"]+)"',page.text)
                    self.assertTrue(any(url.endswith(".js") for url in urls), "build the V6 frontend first")
                    self.assertTrue(any(url.endswith(".css") for url in urls))
                    for url in urls:
                        response = desktop.get(url)
                        self.assertEqual(response.status_code,200)
                        self.assertGreater(len(response.content),100)

                # 3. Overview endpoint
                st, ov = _http(f"{base}/api/workbench/v2/overview")
                self.assertEqual(st, 200)
                self.assertIn("deepseek-v4-pro", ov["catalog"]["workbuddy"])
                self.assertIn("hy4flash", ov["catalog"]["workbuddy"])
                self.assertEqual(ov["env"]["ram_overhead_mb"], 0)

                # 4. Model & effort switching (auto + manual + unsupported refusal)
                st, sw_cx = _http(f"{base}/api/workbench/v2/switch", {
                    "host": "codex", "role": "brain", "model": "gpt-6-astra", "effort": "high"
                })
                self.assertEqual(st, 200)
                self.assertFalse(sw_cx["manual_guided"])

                st, sw_ag = _http(f"{base}/api/workbench/v2/switch", {
                    "host": "antigravity", "role": "brain", "model": "Gemini 4 Carbon", "effort": "medium"
                })
                self.assertTrue(sw_ag["manual_guided"])
                st, sw_ag_ok = _http(f"{base}/api/workbench/v2/switch", {
                    "host": "antigravity", "role": "brain", "model": "Gemini 4 Carbon", "effort": "medium",
                    "confirm_manual": True, "checkpoint_sha256": sw_ag["checkpoint_sha256"]
                })
                self.assertFalse(sw_ag_ok["manual_guided"])

                with self.assertRaises(HTTPError) as ctx:
                    _http(f"{base}/api/workbench/v2/switch", {
                        "host": "workbuddy", "role": "worker", "model": "deepseek-v4-pro", "effort": "low"
                    })
                self.assertEqual(ctx.exception.code, 400)

                # 5. Dual-brain assignment, conflict, and user verdict resolution
                st, ls = _http(f"{base}/api/workbench/v2/leases", {
                    "task_id": task["id"], "action": "assign",
                    "primary_brain": "brain-antigravity", "reviewer_brain": "brain-codex"
                })
                self.assertEqual(ls["lease"]["mode"], "dual")
                _http(f"{base}/api/workbench/v2/leases", {
                    "task_id": task["id"], "action": "verdict", "brain_id": "brain-antigravity",
                    "verdict": "accepted", "evidence": "ok"
                })
                _, conflict = _http(f"{base}/api/workbench/v2/leases", {
                    "task_id": task["id"], "action": "verdict", "brain_id": "brain-codex",
                    "verdict": "blocked", "evidence": "needs tweak"
                })
                self.assertEqual(conflict["lease"]["status"], "awaiting_user_verdict")
                _, resolved = _http(f"{base}/api/workbench/v2/leases", {
                    "task_id": task["id"], "action": "user_resolve", "approve": True
                })
                self.assertEqual(resolved["lease"]["status"], "accepted")

                # 6. Flowing memory + single-use grant + isolated pool import
                _, pool = _http(f"{base}/api/workbench/v2/pool")
                first_folder = pool["tree"]["children"][0]
                first_item_path = first_folder["children"][0]["path"]
                _, imp = _http(f"{base}/api/workbench/v2/pool/import", {"paths": [first_item_path]})
                self.assertEqual(imp["imported"]["count"], 1)

                _, grant = _http(f"{base}/api/workbench/v2/memory", {"action": "issue_grant"})
                _, upd = _http(f"{base}/api/workbench/v2/memory", {
                    "action": "update_settings", "grant_token": grant["token"],
                    "retention_days": 60, "version_control": "git"
                })
                self.assertEqual(upd["settings"]["retention_days"], 60)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
