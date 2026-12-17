"""Independent unit tests for Ticket 1: env_resolver, model_strength_switch, and executor_bridge."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

CORE_DIR = Path(__file__).resolve().parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from env_resolver import EnvResolverError, plan_isolated_env, resolve_environment  # noqa: E402
from executor_bridge import (  # noqa: E402
    BridgeError,
    assign_brains,
    list_leases,
    record_brain_verdict,
    resolve_user_verdict,
)
from model_strength_switch import (  # noqa: E402
    StrengthSwitchError,
    build_switch_spec,
    discover_workbuddy_models,
    recommend_strength,
)
from project_connector import Exchange  # noqa: E402


class Ticket1StrengthAndBridgeTests(unittest.TestCase):
    def test_01_nearest_env_reuse_without_cloning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "e58"
            venv_py = root / ".venv" / "Scripts" / "python.exe"
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("stub", encoding="utf-8")
            sub = root / "网站测评" / "scripts"
            sub.mkdir(parents=True)

            res = resolve_environment(root, "网站测评/scripts")
            self.assertEqual(res["strategy"], "reuse_nearest")
            self.assertEqual(res["source_dir"], ".")
            self.assertEqual(res["ram_overhead_mb"], 0)
            self.assertFalse(res["disk_cloned"])
            self.assertTrue(res["python_executable"].endswith("python.exe"))

    def test_02_workbench_runtime_fallback_and_traversal_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "wb"
            rt_py = root / ".runtime" / "venv" / "Scripts" / "python.exe"
            rt_py.parent.mkdir(parents=True)
            rt_py.write_text("stub", encoding="utf-8")
            (root / "child").mkdir()

            res = resolve_environment(root, "child")
            self.assertEqual(res["strategy"], "workbench_runtime")
            with self.assertRaises(EnvResolverError):
                resolve_environment(root, "../escape")

    def test_03_plan_isolated_env_is_non_mutating(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "sci"
            (root / "exp1").mkdir(parents=True)
            plan = plan_isolated_env(root, "exp1")
            self.assertEqual(plan["strategy"], "isolated_hardlink")
            self.assertFalse(plan["executed"])
            self.assertFalse((root / "exp1" / ".venv").exists())

    def test_04_recommend_strength_covers_brain_and_worker(self):
        high = recommend_strength("brain", "架构定稿与分歧裁决", "high")
        self.assertEqual((high["tier"], high["effort"]), ("flagship", "high"))
        low = recommend_strength("worker", "状态巡检与机械核对", "low")
        self.assertEqual((low["tier"], low["effort"]), ("fast", "low"))
        mid = recommend_strength("brain", "常规模块复审", "low")
        self.assertEqual((mid["tier"], mid["effort"]), ("standard", "medium"))

    def test_05_codex_and_opencode_auto_cli_switch_specs(self):
        cx = build_switch_spec("codex", "brain", "gpt-6-astra", "high")
        self.assertEqual(cx["mode"], "auto_cli")
        self.assertIn('model_reasoning_effort="high"', cx["cli_args"])
        with self.assertRaises(StrengthSwitchError):
            build_switch_spec("codex", "worker", "gpt-6-astra", "off")

        oc = build_switch_spec("opencode", "worker", "opencode-go/deepseek-v4.1-flash", "medium")
        self.assertIn("opencode-go/deepseek-v4.1-flash#medium", oc["cli_args"])
        self.assertIn("--thinking", oc["cli_args"])

    def test_06_workbuddy_acp_switch_and_unsupported_low_refusal(self):
        wb_high = build_switch_spec("workbuddy", "worker", "deepseek-v4-pro", "high")
        self.assertEqual(wb_high["mode"], "auto_acp")
        self.assertIn({"configId": "thought_level", "value": "high"}, wb_high["acp_options"])
        with self.assertRaises(StrengthSwitchError):
            build_switch_spec("workbuddy", "worker", "deepseek-v4-pro", "low")
        with self.assertRaises(StrengthSwitchError):
            build_switch_spec("workbuddy", "worker", "deepseek-v4-pro", "off")

    def test_07_antigravity_manual_guided_requires_valid_sha256(self):
        with self.assertRaises(StrengthSwitchError):
            build_switch_spec("antigravity", "brain", "Gemini 4 Carbon", "medium", checkpoint_sha256="bad")
        sha = "a" * 64
        spec = build_switch_spec("antigravity", "brain", "Gemini 4 Carbon", "medium", checkpoint_sha256=sha)
        self.assertEqual(spec["mode"], "manual_guided")
        self.assertFalse(spec["confirmed"])
        self.assertEqual(len(spec["steps"]), 4)

    def test_08_discover_workbuddy_models_merges_slash_ids_and_latest_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "wb_prof"
            cache = prof / "cache"
            cache.mkdir(parents=True)
            c1 = cache / "acc-product-config-v3-100-old.json"
            c2 = cache / "acc-product-config-v3-200-new.json"
            c1.write_text("{}", encoding="utf-8")
            c2.write_text("{}", encoding="utf-8")

            raw = {
                "models": {"availableModels": [{"modelId": "deepseek-v4-pro"}, {"modelId": "bad space id"}]},
                "configOptions": [
                    {"id": "model", "options": [{"value": "hunyuan/hy4flash"}, {"value": "deepseek-v4-pro"}]},
                    {"id": "thought_level", "options": [{"value": "high"}, {"value": "enabled"}]},
                    {"id": "context_window", "options": [{"value": "300000"}]},
                ],
            }
            disc = discover_workbuddy_models(str(prof), raw)
            self.assertTrue(disc["acc_product_config_path"].endswith("acc-product-config-v3-200-new.json"))
            self.assertEqual(disc["models"], ["deepseek-v4-pro", "hunyuan/hy4flash"])
            self.assertEqual(disc["filtered_out"], ["bad space id"])
            self.assertEqual(disc["thought_level"], ["high", "enabled"])

    def _make_task_project(self, root: Path):
        proj = root / "proj"
        proj.mkdir()
        (proj / "doc.md").write_text("hello\n", encoding="utf-8")
        ex = Exchange(proj)
        task = ex.enqueue("title", "goal", ["doc.md"], ["cond"])
        claimed = ex.claim(task["id"], "worker-opencode")
        ex.submit(task["id"], claimed["claim"], "done")
        return proj, task["id"]

    def test_09_self_review_by_worker_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, tid = self._make_task_project(Path(tmp))
            assign_brains(proj, tid, {"id": "worker-opencode", "host": "opencode", "model": "m", "effort": "low"})
            with self.assertRaises(BridgeError):
                record_brain_verdict(proj, tid, "worker-opencode", "accepted", "self review attempt")

    def test_distinct_reviewers_can_submit_together(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, local
        import executor_bridge as bridge
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            project, tid = self._make_task_project(Path(tmp))
            def brain(name):
                return dict(id=name, host="codex", model="fixture", effort="low")
            assign_brains(project, tid, brain("primary"), brain("reviewer"))
            start, reads = Barrier(2), Barrier(2)
            thread = local()
            get = bridge.get_lease
            def synchronized_read(*args):
                lease = get(*args)
                if not getattr(thread, "read", False):
                    thread.read = True
                    reads.wait(4)
                return lease
            def submit(name, verdict):
                start.wait(4)
                return record_brain_verdict(project,tid,name,verdict,"fixture")
            with patch.object(bridge, "get_lease", synchronized_read), ThreadPoolExecutor(2) as pool:
                futures = [pool.submit(submit, name, verdict) for name, verdict in
                           (("primary","accepted"),("reviewer","blocked"))]
                for future in futures:
                    future.result(timeout=8)
            saved = get(project,tid)
            self.assertEqual(saved["status"], "awaiting_user_verdict")
            self.assertEqual((saved["verdict_a"]["verdict"], saved["verdict_b"]["verdict"]), ("accepted","blocked"))
            with self.assertRaises(BridgeError):
                record_brain_verdict(project,tid,"primary","blocked","retry")
            self.assertEqual(get(project,tid),saved)

    def test_reassign_cannot_interleave_with_review_commit(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Event
        from unittest.mock import patch
        from executor_bridge import get_lease

        with tempfile.TemporaryDirectory() as tmp:
            project, tid = self._make_task_project(Path(tmp))
            def brain(name):
                return dict(id=name, host="codex", model="fixture", effort="low")
            assign_brains(project, tid, brain("old"))
            writing, release, started = Event(), Event(), Event()
            connect = Exchange.connect
            def trace(sql):
                if sql.lstrip().startswith("UPDATE brain_leases") and "SET verdict_a=" in sql:
                    writing.set()
                    release.wait(4)
            @contextmanager
            def watched(ex):
                with connect(ex) as db:
                    db.set_trace_callback(trace)
                    yield db
            def replace():
                started.set()
                return assign_brains(project, tid, brain("new"))

            with patch.object(Exchange, "connect", watched), ThreadPoolExecutor(2) as pool:
                review = pool.submit(record_brain_verdict, project, tid, "old", "accepted", "fixture")
                try:
                    self.assertTrue(writing.wait(3))
                    replacement = pool.submit(replace)
                    self.assertTrue(started.wait(3))
                    from concurrent.futures import wait
                    self.assertFalse(wait([replacement], timeout=.2).done)
                finally:
                    release.set()
                self.assertEqual(review.result(timeout=4)["status"], "accepted")
                with self.assertRaises(BridgeError):
                    replacement.result(timeout=4)
            current = get_lease(project, tid)
            self.assertEqual(current["primary_brain"]["id"], current["verdict_a"]["brain_id"])



    def test_10_dual_brain_agreement_accepts(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, tid = self._make_task_project(Path(tmp))
            assign_brains(
                proj,
                tid,
                {"id": "brain-antigravity", "host": "antigravity", "model": "Gemini 4 Carbon", "effort": "medium"},
                {"id": "brain-codex", "host": "codex", "model": "gpt-6-astra", "effort": "high"},
            )
            r1 = record_brain_verdict(proj, tid, "brain-antigravity", "accepted", "diff clean")
            self.assertEqual(r1["status"], "partial_review")
            r2 = record_brain_verdict(proj, tid, "brain-codex", "accepted", "tests pass")
            self.assertEqual(r2["status"], "accepted")

    def test_11_dual_brain_disagreement_enters_awaiting_user_verdict_and_locks(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, tid = self._make_task_project(Path(tmp))
            assign_brains(
                proj,
                tid,
                {"id": "brain-a", "host": "antigravity", "model": "m1", "effort": "high"},
                {"id": "brain-b", "host": "codex", "model": "m2", "effort": "high"},
            )
            record_brain_verdict(proj, tid, "brain-a", "accepted", "looks ok")
            conflict = record_brain_verdict(proj, tid, "brain-b", "blocked", "edge case missing")
            self.assertEqual(conflict["status"], "awaiting_user_verdict")
            with self.assertRaises(BridgeError):
                record_brain_verdict(proj, tid, "brain-a", "blocked", "cannot overwrite")

            resolved = resolve_user_verdict(proj, tid, "blocked", "agree with brain-b")
            self.assertEqual(resolved["status"], "blocked")
            self.assertEqual(resolved["user_verdict"]["verdict"], "blocked")
            self.assertEqual(len(list_leases(proj)), 1)

    def test_12_duplicate_brain_ids_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, tid = self._make_task_project(Path(tmp))
            with self.assertRaises(BridgeError):
                assign_brains(
                    proj,
                    tid,
                    {"id": "same", "host": "codex", "model": "m", "effort": "low"},
                    {"id": "same", "host": "codex", "model": "m", "effort": "high"},
                )


if __name__ == "__main__":
    unittest.main()
