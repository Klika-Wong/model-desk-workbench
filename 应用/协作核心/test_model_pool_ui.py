"""Offscreen Qt checks for the unified pool UI. No real model or Gateway calls."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
for path in (str(CORE), str(ROOT / "桌面程序")):
    if path not in sys.path:
        sys.path.insert(0, path)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("PySide6 desktop runtime unavailable") from exc

from model_cards import ModelCardsStore  # noqa: E402
from model_pool import ModelPoolStore  # noqa: E402

# Synthetic placeholder only; it is not a credential.
SYNTHETIC_NOT_A_CREDENTIAL = "SYNTHETIC_NOT_A_CREDENTIAL"


def entry(entry_id, host="workbuddy", model="real-model", priority=0, enabled=True, account="acct-1",
          status="unknown", source="manual", updated="2026-12-02T00:00:00+00:00", capabilities=None):
    return {
        "id": entry_id, "host": host, "native_model": model, "account_ref": account,
        "enabled": enabled, "priority": priority,
        "capabilities": capabilities if capabilities is not None else {},
        "quota_status": status, "quota_source": source, "quota_updated_at": updated,
    }


class ModelPoolUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_dir = str(Path(self.tmp.name) / "settings")
        os.makedirs(self.settings_dir, exist_ok=True)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, self.settings_dir)
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()

    def _settings_panel(self):
        from panels_settings import SettingsAndMorePanel
        panel = SettingsAndMorePanel(lambda: str(self.project))
        panel.refresh_all()
        return panel

    def test_workbuddy_candidates_use_saved_catalog_not_forced_free_model(self):
        store = ModelCardsStore(self.project)
        store.save_workbuddy_catalog({
            "models": ["real-pro", "real-flash"], "thought_level": ["enabled", "high"],
        })
        panel = self._settings_panel()
        panel.host_cb.setCurrentText("workbuddy")
        models = [panel.model_cb.itemText(i) for i in range(panel.model_cb.count())]
        self.assertIn("real-pro", models)
        self.assertIn("real-flash", models)
        self.assertNotIn("hy4flash-free", models)
        self.assertNotEqual(panel.model_cb.currentText(), "hy4flash-free")
        panel.close()

    def test_settings_workflow_and_card_persist_across_reopen(self):
        panel = self._settings_panel()
        panel.wf_enabled_cb.setChecked(True)
        panel.wf_paid_cb.setChecked(False)
        panel.wf_scope_cb.setCurrentText("paid_only")
        panel.wf_task_budget.setValue(12.5)
        panel.wf_max_calls.setValue(7)
        panel.card_table.setRowCount(1)
        from PySide6.QtWidgets import QTableWidgetItem
        for col, value in enumerate(("enabled", "manual-1", "workbuddy", "real-model", "acct-9", "2", "unknown", "manual")):
            item = QTableWidgetItem(value)
            if col == 0:
                item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Checked)
            panel.card_table.setItem(0, col, item)
        panel._save_model_settings()
        self.assertIn("已保存", panel.model_settings_status.text())
        panel.close()

        reopened = self._settings_panel()
        self.assertFalse(reopened.wf_paid_cb.isChecked())
        self.assertEqual(reopened.wf_scope_cb.currentText(), "paid_only")
        self.assertEqual(reopened.wf_task_budget.value(), 12.5)
        self.assertEqual(reopened.wf_max_calls.value(), 7)
        entries = {e["id"]: e for e in ModelPoolStore(self.project).list_entries()}
        self.assertEqual(entries["manual-1"]["account_ref"], "acct-9")
        self.assertEqual(entries["manual-1"]["priority"], 2)
        reopened.close()

    def test_apply_switch_separates_plan_saved_and_host_confirmation(self):
        store = ModelCardsStore(self.project)
        store.save_workbuddy_catalog({"models": ["real-flash"], "thought_level": ["enabled", "high"]})
        panel = self._settings_panel()
        panel.host_cb.setCurrentText("workbuddy")
        panel.model_cb.setCurrentText("real-flash")
        panel._apply_switch()
        log = panel.sw_log.toPlainText()
        self.assertIn("方案已生成", log)
        self.assertIn("配置已保存", log)
        self.assertIn("宿主已确认：未确认", log)
        self.assertNotIn("宿主已生效", log)
        self.assertEqual(
            [e["native_model"] for e in ModelPoolStore(self.project).list_ordered_candidates("workbuddy")],
            ["real-flash"],
        )
        panel.close()

    def test_pool_panel_groups_by_host_persists_toggle_and_orders_priority(self):
        from panels_pool import CollaborationPoolPanel
        pool = ModelPoolStore(self.project)
        pool.upsert_entry(entry("wb-low", model="low-model", priority=1))
        pool.upsert_entry(entry("wb-high", model="high-model", priority=9))
        pool.upsert_entry(entry("cx", host="codex", model="codex-model", priority=5))
        panel = CollaborationPoolPanel(lambda: str(self.project))
        labels = {w.objectName(): w.text() for w in panel.findChildren(QLabel) if w.objectName().startswith("pool_entry_")}
        self.assertIn("high-model", labels["pool_entry_wb-high"])
        self.assertIn("P9", labels["pool_entry_wb-high"])
        self.assertIn("来源 manual", labels["pool_entry_wb-high"])
        workbuddy = [a for a in panel.actors if a["id"] == "workbuddy"][0]
        self.assertEqual(workbuddy["model"], "high-model")

        cb = next(w for w in panel.findChildren(QCheckBox) if w.objectName() == "pool_enable_wb-high")
        cb.setChecked(False)
        high = next(e for e in ModelPoolStore(self.project).list_entries() if e["id"] == "wb-high")
        self.assertFalse(high["enabled"])
        self.assertEqual(
            [e["id"] for e in ModelPoolStore(self.project).list_ordered_candidates("workbuddy")],
            ["wb-low"],
        )
        panel.close()

    def test_f1_disabled_card_and_pool_entry_stay_out_of_dropdown(self):
        """F1: a disabled card/entry vetoes the model even after refresh/reopen."""
        cards = ModelCardsStore(self.project)
        cards.save_workbuddy_catalog({"models": ["fixture-only-a", "fixture-ok"], "thought_level": []})
        cards.upsert_card({
            "id": "wb-disabled", "host": "workbuddy", "model": "fixture-only-a",
            "tier": "standard", "default_effort": "default", "enabled": False,
        })
        ModelPoolStore(self.project).upsert_entry(
            entry("pool-disabled", model="fixture-only-a", enabled=False,
                  account=SYNTHETIC_NOT_A_CREDENTIAL)
        )
        panel = self._settings_panel()
        panel.host_cb.setCurrentText("workbuddy")
        models = [panel.model_cb.itemText(i) for i in range(panel.model_cb.count())]
        self.assertNotIn("fixture-only-a", models)
        self.assertEqual(models, ["fixture-ok"])
        self.assertNotIn(
            "fixture-only-a",
            [e["native_model"] for e in ModelPoolStore(self.project).list_ordered_candidates("workbuddy")],
        )
        # Re-sync (refresh/reopen path) must not resurrect the disabled model.
        panel._sync_models("workbuddy")
        models_again = [panel.model_cb.itemText(i) for i in range(panel.model_cb.count())]
        self.assertNotIn("fixture-only-a", models_again)
        panel.close()

    def test_f2_empty_catalog_yields_exact_empty_candidate_set(self):
        """F2: a brand-new project with no saved WorkBuddy catalog shows nothing."""
        panel = self._settings_panel()
        panel.host_cb.setCurrentText("workbuddy")
        models = [panel.model_cb.itemText(i) for i in range(panel.model_cb.count())]
        self.assertEqual(set(models), set())
        self.assertFalse(any("deepseek" in m or "hy4flash" in m for m in models))
        self.assertEqual(panel.model_cb.currentText(), "")
        panel.close()

    def test_f4_project_switch_does_not_carry_stale_selection(self):
        """F4: A -> empty B -> A in one panel; B keeps nothing and saves nothing from A."""
        project_a = self.project
        project_a_cards = ModelCardsStore(project_a)
        project_a_cards.save_workbuddy_catalog({"models": ["a-only-model"], "thought_level": []})
        current = {"path": str(project_a)}
        from panels_settings import SettingsAndMorePanel
        panel = SettingsAndMorePanel(lambda: current["path"])
        panel.refresh_all()
        panel.host_cb.setCurrentText("workbuddy")
        self.assertIn("a-only-model", [panel.model_cb.itemText(i) for i in range(panel.model_cb.count())])

        project_b = Path(self.tmp.name) / "empty-b"
        project_b.mkdir()
        current["path"] = str(project_b)
        panel.refresh_all()
        self.assertEqual(panel.model_cb.count(), 0)
        self.assertEqual(panel.model_cb.currentText(), "")
        panel.model_cb.setCurrentText("a-only-model")
        panel._apply_switch()
        self.assertIn("方案未生成", panel.sw_log.toPlainText())
        self.assertEqual(ModelPoolStore(project_b).list_entries(), [])
        self.assertFalse((project_b / ".workbench" / "model_pool.json").exists())

        current["path"] = str(project_a)
        panel.refresh_all()
        self.assertIn("a-only-model", [panel.model_cb.itemText(i) for i in range(panel.model_cb.count())])
        panel.close()

    def test_f5_apply_preserves_account_priority_and_exhausted_quota(self):
        """F5: applying an existing entry keeps identity and quota evidence."""
        store = ModelCardsStore(self.project)
        store.save_workbuddy_catalog({"models": ["evidenced-model"], "thought_level": []})
        ModelPoolStore(self.project).upsert_entry(entry(
            "selected-workbuddy", model="evidenced-model", priority=9,
            account="fixture-account-a", status="exhausted",
            source="fixture-source", updated="2026-12-01T12:00:00+00:00",
        ))
        panel = self._settings_panel()
        panel.host_cb.setCurrentText("workbuddy")
        panel.model_cb.setCurrentText("evidenced-model")
        panel._apply_switch()
        self.assertIn("配置已保存", panel.sw_log.toPlainText())
        saved = next(e for e in ModelPoolStore(self.project).list_entries() if e["id"] == "selected-workbuddy")
        self.assertEqual(saved["account_ref"], "fixture-account-a")
        self.assertEqual(saved["priority"], 9)
        self.assertEqual(saved["quota_status"], "exhausted")
        self.assertEqual(saved["quota_source"], "fixture-source")
        self.assertEqual(saved["quota_updated_at"], "2026-12-01T12:00:00+00:00")
        self.assertEqual(saved["capabilities"]["effort_options"], ["default"])
        panel.close()

    def test_f3_nested_credential_caps_rejected_in_ui_saved_entry(self):
        """F3 via UI path: nested keys in capabilities never reach the pool file."""
        pool = ModelPoolStore(self.project)
        pool.upsert_entry(entry("clean", model="clean-model"))
        path = self.project / ".workbench" / "model_pool.json"
        original = path.read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            pool.upsert_entry(entry(
                "dirty", model="dirty-model",
                capabilities={"outer": [{"API_KEY": SYNTHETIC_NOT_A_CREDENTIAL}]},
            ))
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_gemini_hosts_and_one_click_brain_switch(self):
        from panels_settings import SettingsAndMorePanel
        import model_strength_switch as mss

        spec_cli = mss.build_switch_spec("gemini", "brain", "gemini-3.1-flash-lite", "medium")
        self.assertEqual(spec_cli["mode"], "auto_cli")
        self.assertEqual(spec_cli["cli_args"], ["-m", "gemini-3.1-flash-lite"])

        sha = "a" * 64
        spec_desk = mss.build_switch_spec("gemini-desktop", "brain", "manual", "medium", checkpoint_sha256=sha)
        self.assertEqual(spec_desk["mode"], "manual_guided")
        self.assertEqual(spec_desk["checkpoint_sha256"], sha)

        brain_labels = []
        panel = SettingsAndMorePanel(
            lambda: str(self.project),
            on_brain_changed=brain_labels.append,
        )
        hosts = [panel.host_cb.itemText(i) for i in range(panel.host_cb.count())]
        self.assertIn("gemini", hosts)
        self.assertIn("gemini-desktop", hosts)

        # 未启用候选时，快捷切换不会绕过候选门禁
        panel.brain_quick_buttons["gemini"].click()
        self.assertIn("尚未启用", panel.sw_log.toPlainText())
        self.assertEqual(brain_labels, [])

        # 启用候选后，一键快捷切换主脑成功生成并更新标签
        ModelCardsStore(self.project).upsert_card({
            "id": "g-cli", "host": "gemini", "model": "gemini-3.1-flash-lite", "enabled": True,
        })
        ModelCardsStore(self.project).upsert_card({
            "id": "g-desk", "host": "gemini-desktop", "model": "manual", "enabled": True,
        })
        panel.brain_quick_buttons["gemini"].click()
        self.assertIn("方案已生成", panel.sw_log.toPlainText())
        self.assertIn("gemini-3.1-flash-lite", brain_labels[-1])

        panel.brain_quick_buttons["gemini-desktop"].click()
        self.assertIn("Gemini Windows 桌面端", panel.sw_log.toPlainText())
        self.assertIn("manual", brain_labels[-1])
        panel.close()


if __name__ == "__main__":
    unittest.main()
