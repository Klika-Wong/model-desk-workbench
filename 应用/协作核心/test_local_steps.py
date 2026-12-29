from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from dispatch_policy import choose_plan, step_route
from executor_bridge import BridgeError, Step, run_local_step
from project_connector import Exchange


SEARCH = Step("find", "file_search", "locate defect", ("sample.py",), "line", "one hit", "read")
CHECK = Step("check", "test", "test change", ("sample.py",), "suite", "all pass", "execute", ("find",))
BASE = dict(verified=True, accepted=True, evidence="accepted sample", unit="USD", cost="1", latency_ms=100,
            handoff_tokens=0, handoff_rate="0.001", handoff_ms=0)
HYBRID = dict(BASE, cost="0.6", latency_ms=75, handoff_tokens=100, handoff_ms=20)


class PlanTests(unittest.TestCase):
    def test_verified_savings_and_missing_evidence(self):
        steps = [SEARCH, CHECK]
        self.assertEqual(choose_plan(steps, BASE, HYBRID)["savings"], "0.300")
        self.assertEqual(choose_plan(steps, BASE, HYBRID, simple=True)["plan"], "single")
        self.assertEqual(choose_plan([SEARCH], None, None)["plan"], "single")
        self.assertEqual(choose_plan([CHECK, SEARCH], BASE, HYBRID)["plan"], "single")
        model = replace(SEARCH, kind="edit", permission="write")
        self.assertEqual(choose_plan([model, CHECK], BASE, HYBRID)["plan"], "single")
        for plan in [None, {}, dict(HYBRID, accepted=False), dict(HYBRID, cost="0.95"), dict(HYBRID, handoff_tokens=400),
                     dict(HYBRID, handoff_ms=26), dict(HYBRID, handoff_rate=None), dict(HYBRID, verified=False),
                     dict(HYBRID, unit="credit"), dict(HYBRID, latency_ms=False), dict(HYBRID, evidence=None)]:
            self.assertEqual(choose_plan(steps, BASE, plan)["plan"], "single")


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "sample.py"
        self.file.write_text("answer = 42\n")
        self.ex = Exchange(self.root)
        self.task = self.ex.enqueue("fix", "check", ["sample.py"], ["ok"])["id"]
        self.claim = self.ex.claim(self.task, "worker")["claim"]

    def run_step(self, step, program):
        return run_local_step(self.root, self.task, self.claim, step,
                              approved={(self.root, self.task, step): program})

    def test_only_authorized_operations(self):
        self.assertEqual(step_route("edit"), "model")
        self.assertEqual(step_route("run command"), "hold")
        fake = Mock()
        for step in [CHECK, replace(SEARCH, inputs=("other.py",)), replace(SEARCH, kind="edit")]:
            with self.assertRaises(BridgeError):
                self.run_step(step, fake)
        for claim, approved in [("wrong", {(self.root, self.task, SEARCH): fake}), (self.claim, {})]:
            with self.assertRaises(BridgeError):
                run_local_step(self.root, self.task, claim, SEARCH, approved=approved)
        fake.assert_not_called()

    def test_deterministic_programs_without_model(self):
        import difflib
        with patch("socket.socket.connect", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
            actions = {
                "file_search": lambda: [i for i, line in enumerate(self.file.read_text().splitlines()) if "answer" in line],
                "log_stats": lambda: len(self.file.read_text().splitlines()),
                "git_diff": lambda: list(difflib.unified_diff(["answer = 0"], self.file.read_text().splitlines())),
                "test": lambda: self.file.read_text().strip() == "answer = 42"}
            for kind, program in actions.items():
                step = replace(SEARCH, step_id=kind, kind=kind)
                result = self.run_step(step, lambda: dict(ok=True, evidence=program()))
                self.assertEqual(result["status"], "succeeded")
                self.assertTrue(result["evidence"])
        with self.ex.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM local_steps").fetchone()[0], 4)

    def test_error_uncertain_and_failed_never_replay(self):
        for i, value in enumerate([None, dict(ok=False), dict(ok=True), TimeoutError()]):
            step = replace(CHECK, step_id=str(i), depends_on=())
            program = Mock(side_effect=[value])
            if isinstance(value, Exception):
                with self.assertRaises(TimeoutError):
                    self.run_step(step, program)
            else:
                self.assertIn(self.run_step(step, program)["status"], ("unknown", "failed"))
            with self.assertRaises(BridgeError):
                self.run_step(step, program)
            program.assert_called_once()

    def test_concurrent_reservation_and_dependency(self):
        program = Mock(return_value=dict(ok=True, evidence=1))

        def attempt():
            try:
                return self.run_step(SEARCH, program)["status"]
            except BridgeError:
                return "refused"

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))
        self.assertCountEqual(results, ["refused", "succeeded"])
        program.assert_called_once()
        self.assertEqual(self.run_step(CHECK, program)["status"], "succeeded")
