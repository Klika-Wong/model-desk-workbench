"""Clean Settings & Tools Panel housing low-frequency controls (Models, Env/Retention, Feedback, Handoff)."""
from __future__ import annotations

import hashlib
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import env_resolver
from memory_flow import MemoryFlow
import model_cards
import model_strength_switch as mss
from panels_feedback import FeedbackPanel
from project_connector import Exchange


class SettingsAndMorePanel(QWidget):
    """Tucks all engineering/admin controls cleanly into 4 organized tabs."""

    def __init__(self, project_getter, on_brain_changed=None, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self.on_brain_changed = on_brain_changed
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)

        self.tabs = QTabWidget()

        # Tab 1: Models & Strength Switch
        t1 = QWidget()
        t1_lay = QVBoxLayout(t1)
        t1_lay.setContentsMargins(16, 16, 16, 16)
        t1_lay.setSpacing(12)

        row = QHBoxLayout()
        self.role_cb = QComboBox()
        self.role_cb.addItems(["主脑 (brain)", "执行端 (worker)"])
        self.host_cb = QComboBox()
        self.host_cb.addItems(["antigravity", "codex", "opencode", "workbuddy", "api"])
        self.host_cb.currentTextChanged.connect(self._sync_models)
        self.model_cb = QComboBox()
        self.model_cb.setEditable(True)
        self.effort_cb = QComboBox()
        self.effort_cb.addItems(["medium", "high", "low", "default", "off", "xhigh"])
        sw_btn = QPushButton("应用切换")
        sw_btn.setObjectName("PrimaryBtn")
        sw_btn.clicked.connect(self._apply_switch)
        wb_btn = QPushButton("刷新 WorkBuddy 目录")
        wb_btn.clicked.connect(self._refresh_wb)
        row.addWidget(self.role_cb)
        row.addWidget(self.host_cb)
        row.addWidget(self.model_cb, 1)
        row.addWidget(self.effort_cb)
        row.addWidget(sw_btn)
        row.addWidget(wb_btn)
        t1_lay.addLayout(row)

        self.sw_log = QPlainTextEdit()
        self.sw_log.setReadOnly(True)
        self.sw_log.setPlaceholderText("切换结果或原生手动引导步骤将显示在此…")
        t1_lay.addWidget(self.sw_log, 1)
        self.tabs.addTab(t1, "模型与思考强度")

        # Tab 2: Environment & Memory Retention
        t2 = QWidget()
        t2_lay = QVBoxLayout(t2)
        t2_lay.setContentsMargins(16, 16, 16, 16)
        t2_lay.setSpacing(14)

        self.env_lbl = QLabel("正在读取环境信息…")
        self.env_lbl.setWordWrap(True)
        t2_lay.addWidget(self.env_lbl)

        mem_row = QHBoxLayout()
        mem_row.addWidget(QLabel("记忆自动保留天数："))
        self.days_spin = QSpinBox()
        self.days_spin.setRange(1, 3650)
        self.days_spin.setValue(30)
        mem_row.addWidget(self.days_spin)
        mem_row.addSpacing(12)
        mem_row.addWidget(QLabel("记忆版本管理方式："))
        self.vc_cb = QComboBox()
        self.vc_cb.addItems(["git", "snapshot", "none"])
        mem_row.addWidget(self.vc_cb)
        save_mem_btn = QPushButton("保存记忆设置")
        save_mem_btn.setObjectName("PrimaryBtn")
        save_mem_btn.clicked.connect(self._save_mem_settings)
        mem_row.addStretch()
        mem_row.addWidget(save_mem_btn)
        t2_lay.addLayout(mem_row)
        t2_lay.addStretch()
        self.tabs.addTab(t2, "环境与记忆规则")

        # Tab 3: Feedback Inbox (migrated 20 items)
        self.fb_panel = FeedbackPanel(self.project_getter)
        self.tabs.addTab(self.fb_panel, "反馈收件箱")

        # Tab 4: Handoff Export
        t4 = QWidget()
        t4_lay = QVBoxLayout(t4)
        t4_lay.setContentsMargins(16, 16, 16, 16)
        t4_lay.setSpacing(10)
        h_top = QHBoxLayout()
        h_top.addWidget(QLabel("交接摘要（自动由任务与文件哈希生成）"))
        h_copy = QPushButton("复制交接摘要")
        h_copy.setObjectName("PrimaryBtn")
        h_copy.clicked.connect(self._copy_handoff)
        h_top.addStretch()
        h_top.addWidget(h_copy)
        t4_lay.addLayout(h_top)
        self.handoff_box = QPlainTextEdit()
        self.handoff_box.setReadOnly(True)
        t4_lay.addWidget(self.handoff_box, 1)
        self.tabs.addTab(t4, "交接导出")

        lay.addWidget(self.tabs, 1)
        self._sync_models("antigravity")

    def _sync_models(self, host: str) -> None:
        self.model_cb.clear()
        cat = {
            "antigravity": ["Gemini 4 Neon", "Gemini 4 Carbon", "Gemini 4 Hydrogen", "Claude Opus 5.5"],
            "codex": ["gpt-6-astra", "gpt-5.6-sol", "gpt-5.6-terra"],
            "opencode": ["opencode-go/deepseek-v4.1-flash"],
            "workbuddy": ["deepseek-v4-pro", "hy4flash", "hy4flash-free", "deepseek-v4.1-flash"],
            "api": ["deepseek-reasoner", "ds7b-fast:latest"],
        }
        self.model_cb.addItems(cat.get(host, []))

    def _apply_switch(self) -> None:
        role = "brain" if "brain" in self.role_cb.currentText() else "worker"
        host = self.host_cb.currentText()
        model = self.model_cb.currentText().strip()
        effort = self.effort_cb.currentText()
        try:
            ex = Exchange(self.project_getter())
            sha = hashlib.sha256(
                json.dumps(ex.handoff_snapshot(), ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            spec = mss.build_switch_spec(host, role, model, effort, checkpoint_sha256=sha)
            if spec.get("mode") == "manual_guided":
                self.sw_log.setPlainText("请按以下步骤在原生界面完成切换：\n" + "\n".join(f"{i+1}. {s}" for i, s in enumerate(spec["steps"])))
            else:
                self.sw_log.setPlainText(f"已更新 {role} 配置：{host} · {model}（思考档次：{effort}）")
            if role == "brain" and self.on_brain_changed:
                self.on_brain_changed(f"{model} · {effort}")
        except Exception as exc:
            self.sw_log.setPlainText(f"当前宿主不支持该配置：{exc}")

    def _refresh_wb(self) -> None:
        try:
            store = model_cards.ModelCardsStore(self.project_getter())
            cfg = store.get_workbuddy_config()
            res = model_cards.refresh_workbuddy_catalog_standalone(cfg["home"], cfg["profile"])
            store.save_workbuddy_catalog(res)
            self.sw_log.setPlainText(f"WorkBuddy 目录已刷新，共 {len(res['models'])} 个可用模型：\n" + "、".join(res["models"]))
            if self.host_cb.currentText() == "workbuddy" and res["models"]:
                self.model_cb.clear()
                self.model_cb.addItems(res["models"])
        except Exception as exc:
            self.sw_log.setPlainText(f"刷新失败：{exc}")

    def _save_mem_settings(self) -> None:
        ans = QMessageBox.question(self, "单次授权确认", "确认授予单次权限以修改记忆保留天数与版本管理方式？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            mf = MemoryFlow(self.project_getter())
            tok = mf.issue_grant("settings", ttl_seconds=60)["token"]
            mf.update_settings({"retention_days": self.days_spin.value(), "version_control": self.vc_cb.currentText()}, grant_token=tok)
            QMessageBox.information(self, "已保存", "记忆规则已更新。")
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def _copy_handoff(self) -> None:
        QApplication.clipboard().setText(self.handoff_box.toPlainText())
        QMessageBox.information(self, "已复制", "交接摘要已复制到剪贴板。")

    def refresh_all(self) -> None:
        proj = self.project_getter()
        try:
            env = env_resolver.resolve_environment(proj, "")
            self.env_lbl.setText(
                f"当前环境策略：{env['strategy']}（闲置内存占用 0 MB，就近复用无需克隆）\n"
                f"Python 解释器：{env['python_executable']}"
            )
        except Exception:
            pass
        try:
            st = MemoryFlow(proj).get_settings()
            self.days_spin.setValue(st["retention_days"])
            self.vc_cb.setCurrentText(st["version_control"])
        except Exception:
            pass
        self.fb_panel.refresh_all()
        try:
            snap = Exchange(proj).handoff_snapshot()
            self.handoff_box.setPlainText(snap["summary_text"] + f"\n\nSHA-256: {snap['sha256']}")
        except Exception:
            pass
