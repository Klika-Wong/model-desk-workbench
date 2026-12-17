"""Offline tests for the deterministic dispatch gate and its two UI entry points."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
for path in (str(CORE), str(ROOT / "桌面程序")):
    if path not in sys.path:
        sys.path.insert(0, path)

from dispatch_policy import evaluate_dispatch  # noqa: E402
from model_cards import ModelCardsStore  # noqa: E402
from stage_controller import StageController  # noqa: E402
import stage_executors  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("PySide6 desktop runtime unavailable") from exc

from panels_stages import StagesPanel  # noqa: E402
from panels_tasks_clean import TasksCleanPanel  # noqa: E402


def card(card_id="card-1", host="codex", model="gpt-6-astra", enabled=True,
         tier="standard", **extra):
    data = {
        "id": card_id, "host": host, "model": model, "tier": tier,
        "default_effort": "medium", "enabled": enabled,
    }
    data.update(extra)
    return data


class DispatchPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.store = ModelCardsStore(self.root)

    def _write_cards(self, cards):
        (self.root / ".workbench" / "models.json").write_text(
            json.dumps({"updated_at": "2026-12-02T00:00:00+00:00", "cards": cards}, ensure_ascii=False),
            encoding="utf-8",
        )

    def _workflow(self, **values):
        self.store.save_workflow_settings(values)

    def test_integer_budget_can_be_reopened_and_saved_as_fraction(self):
        for key in ("task_budget_cny", "daily_budget_cny"):
            with self.subTest(key=key):
                self.store.save_workflow_settings({key: 1})
                reopened = ModelCardsStore(self.root)
                self.assertEqual(reopened.save_workflow_settings({key: 0.5})[key], 0.5)
        with self.assertRaises(ValueError):
            self.store.save_workflow_settings({"max_model_calls": 0.5})

    def test_workflow_disabled_blocks_a_known_card(self):
        self._write_cards([card()])
        self._workflow(enabled=False)
        result = evaluate_dispatch(self.root, host="codex", model="gpt-6-astra")
        self.assertFalse(result["allow"])
        self.assertIn("workflow.enabled", result["reason"])
        self.assertIsNone(result["effective_selection"]["applied"])

    def test_disabled_card_is_blocked(self):
        self._write_cards([card(enabled=False)])
        result = evaluate_dispatch(self.root, host="codex", model="gpt-6-astra")
        self.assertFalse(result["allow"])
        self.assertIn("模型卡已禁用", result["reason"])

    def test_unknown_model_is_never_treated_as_free(self):
        self._write_cards([card()])
        result = evaluate_dispatch(self.root, host="codex", model="unknown-paid-model")
        self.assertFalse(result["allow"])
        self.assertIn("模型卡不存在", result["reason"])
        self.assertIn("未知型号", result["reason"])
        self.assertEqual(result["effective_selection"]["requested"]["model"], "unknown-paid-model")

    def test_paid_allowed_false_only_accepts_explicit_free_or_local(self):
        self._write_cards([
            card("paid", host="codex", model="paid-model", tier="standard"),
            card("free", host="workbuddy", model="hy4flash-free", tier="fast"),
            card("local", host="local", model="ds7b-fast:latest", tier="local"),
        ])
        self._workflow(paid_allowed=False)
        paid = evaluate_dispatch(self.root, host="codex", model="paid-model")
        free = evaluate_dispatch(self.root, host="workbuddy", model="hy4flash-free")
        local = evaluate_dispatch(self.root, host="local", model="ds7b-fast:latest")
        self.assertFalse(paid["allow"])
        self.assertIn("free/local", paid["reason"])
        self.assertTrue(free["allow"])
        self.assertTrue(local["allow"])

    def test_unsupported_budget_or_call_limit_flags_are_refused(self):
        self._write_cards([card()])
        for flag in ("enforce_paid_budget", "enforce_model_call_limit"):
            with self.subTest(flag=flag):
                self._workflow(**{flag: True})
                result = evaluate_dispatch(self.root, host="codex", model="gpt-6-astra")
                self.assertFalse(result["allow"])
                self.assertIn("计量", result["reason"])
                self._workflow(**{flag: False})

    def test_result_never_contains_plaintext_credentials(self):
        fake_sk = "s" + "k-secret-value"
        fake_pw = "plain-" + "secret-val"
        cred_fields = {"api_" + "key": fake_sk, "pass" + "word": fake_pw}
        self._write_cards([card(**cred_fields)])
        result = evaluate_dispatch(self.root, host="codex", model="gpt-6-astra")
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(fake_sk, dumped)
        self.assertNotIn(fake_pw, dumped)
        self.assertNotIn("api_" + "key", dumped)

    def test_tasks_panel_uses_the_unified_gate_and_starts_no_process(self):
        self._write_cards([card(enabled=False)])
        panel = TasksCleanPanel(lambda: str(self.root))
        self.addCleanup(panel.close)
        panel.host_cb.setCurrentText("Codex")
        panel.model_cb.clear()
        panel.model_cb.addItem("gpt-6-astra")
        panel.prompt_input.setText("do not launch")
        with patch.object(QMessageBox, "warning") as warning:
            panel._start_run()
        self.assertIsNone(panel.proc)
        warning.assert_called_once()
        self.assertIn("模型卡已禁用", warning.call_args.args[2])
        self.assertIn("门禁拦截", panel.gate_banner.text())

    def test_stages_panel_uses_the_unified_gate_and_starts_no_job(self):
        self._write_cards([card(host="opencode", model="opencode-go/deepseek-v4.1-flash",
                                enabled=False)])
        controller = StageController(self.root)
        goal_id = controller.create_goal("goal-gate", "门禁测试", [{
            "stage_id": "s1", "title": "阶段一", "depends_on": None,
            "executor": "opencode", "model": "opencode-go/deepseek-v4.1-flash",
            "effort": "medium", "prompt": "do not launch", "expected_artifacts": ["out.md"],
        }])["goal_id"]
        panel = StagesPanel(lambda: str(self.root))
        self.addCleanup(panel.close)
        panel.refresh_all()
        panel.goals.setCurrentRow(0)
        self.assertEqual(panel._selection()[0], goal_id)
        with patch.object(QMessageBox, "warning") as warning, \
                patch.object(stage_executors, "run_opencode_stage") as runner:
            panel._run()
        self.assertIsNone(panel.job)
        runner.assert_not_called()
        warning.assert_called_once()
        self.assertIn("模型卡已禁用", warning.call_args.args[2])
        self.assertIn("模型卡已禁用", panel.status.text())

    def test_controller_created_unknown_stage_model_is_blocked_by_ui(self):
        self._write_cards([card()])
        controller = StageController(self.root)
        controller.create_goal("goal-unknown", "未知型号", [{
            "stage_id": "s1", "title": "阶段一", "depends_on": None,
            "executor": "opencode", "model": "never-registered-model",
            "effort": "medium", "prompt": "do not launch", "expected_artifacts": ["out.md"],
        }])
        panel = StagesPanel(lambda: str(self.root))
        self.addCleanup(panel.close)
        panel.refresh_all()
        panel.goals.setCurrentRow(0)
        with patch.object(QMessageBox, "warning") as warning:
            panel._run()
        self.assertIsNone(panel.job)
        warning.assert_called_once()
        self.assertIn("模型卡不存在", warning.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
