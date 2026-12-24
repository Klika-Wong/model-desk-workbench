"""Desktop Settings & Tools Panel: left category list, cross-category search, and right-hand panels."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import env_resolver
from memory_flow import MemoryFlow
import model_cards
import model_pool
import model_strength_switch as mss
from panels_feedback import FeedbackPanel
from project_connector import Exchange
import recovery_pack


class SettingsAndMorePanel(QWidget):
    """Left-category + cross-category search + right-panel desktop settings view."""

    def __init__(self, project_getter, on_brain_changed=None, parent=None, on_theme_toggle=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self.on_brain_changed = on_brain_changed
        self.on_theme_toggle = on_theme_toggle
        self._cat_meta: list[dict] = []
        # Bound project identity: candidates and selection must follow the
        # current project, never leak across a project switch.
        self._bound_project: str | None = None
        # Identity of the selected pool entry (id + account_ref), not just text.
        self._selected_candidate: dict | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left Category Sidebar + Right Panel Area inside QSplitter (resizable, never clips)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        side = QFrame()
        side.setObjectName("SettingsSide")
        side.setMinimumWidth(160)
        side.setMaximumWidth(280)
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(12, 16, 12, 12)
        side_lay.setSpacing(10)

        title_lbl = QLabel("设置与更多")
        title_lbl.setObjectName("CardTitle")
        side_lay.addWidget(title_lbl)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索设置项…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_search_changed)
        side_lay.addWidget(self.search_input)

        self.cat_list = QListWidget()
        self.cat_list.currentRowChanged.connect(self._on_category_selected)
        side_lay.addWidget(self.cat_list, 1)

        splitter.addWidget(side)

        # Right Panel Area
        right = QWidget()
        right.setMinimumWidth(0)
        r_lay = QVBoxLayout(right)
        r_lay.setContentsMargins(20, 16, 20, 16)
        r_lay.setSpacing(12)

        hdr = QHBoxLayout()
        self.cat_title = QLabel("模型与思考强度")
        self.cat_title.setObjectName("CardTitle")
        self.search_hint = QLabel("")
        self.search_hint.setObjectName("Muted")
        hdr.addWidget(self.cat_title)
        hdr.addStretch()
        hdr.addWidget(self.search_hint)
        r_lay.addLayout(hdr)

        self.empty_lbl = QLabel("未找到匹配的设置项，请尝试其他关键词。")
        self.empty_lbl.setObjectName("Muted")
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setVisible(False)
        r_lay.addWidget(self.empty_lbl)

        self.pages = QStackedWidget()
        r_lay.addWidget(self.pages, 1)
        splitter.addWidget(right)
        splitter.setSizes([200, 740])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        # Build the 5 categories
        self._build_models_page()
        self._build_env_memory_page()
        self._build_feedback_page()
        self._build_handoff_page()
        self._build_general_page()

        self.cat_list.setCurrentRow(0)
        self._sync_models(self.host_cb.currentText())

    def _add_category(self, name: str, widget: QWidget, rows: list[tuple[QWidget, str]]) -> None:
        item = QListWidgetItem(name)
        idx = self.pages.addWidget(widget)
        item.setData(Qt.ItemDataRole.UserRole, idx)
        self.cat_list.addItem(item)
        self._cat_meta.append({"name": name, "index": idx, "item": item, "rows": rows})

    def _make_card_row(self, title: str, desc: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        t = QLabel(title)
        t.setObjectName("CardTitle")
        d = QLabel(desc)
        d.setObjectName("Muted")
        d.setWordWrap(True)
        lay.addWidget(t)
        lay.addWidget(d)
        return card, lay

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        inner.setMinimumWidth(0)
        inner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(inner)
        return sc

    # ---------- Category 1: Models & Thinking Effort ----------
    def _build_models_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        switch_card, s_lay = self._make_card_row(
            "模型与思考强度切换",
            "支持一键快捷切换主脑（基于当前项目已启用候选），或下方自定义角色、宿主与思考强度。",
        )
        quick_row = QHBoxLayout()
        quick_row.addWidget(QLabel("主脑快捷切换："))
        self.brain_quick_buttons: dict[str, QPushButton] = {}
        for label, host_key in (
            ("Antigravity", "antigravity"),
            ("Gemini CLI", "gemini"),
            ("Gemini Desktop", "gemini-desktop"),
            ("Codex", "codex"),
            ("OpenCode", "opencode"),
        ):
            qbtn = QPushButton(label)
            qbtn.clicked.connect(lambda _checked=False, h=host_key: self._quick_switch_brain(h))
            quick_row.addWidget(qbtn)
            self.brain_quick_buttons[host_key] = qbtn
        quick_row.addStretch()
        s_lay.addLayout(quick_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.role_cb = QComboBox()
        self.role_cb.addItems(["主脑 (brain)", "执行端 (worker)"])
        self.host_cb = QComboBox()
        self.host_cb.addItems(["antigravity", "gemini", "gemini-desktop", "codex", "opencode", "workbuddy", "local", "api"])
        self.host_cb.currentTextChanged.connect(self._sync_models)
        self.model_cb = QComboBox()
        self.model_cb.setEditable(True)
        self.model_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.effort_cb = QComboBox()
        self.effort_cb.addItems(["medium", "high", "low", "default", "off", "xhigh"])
        for cb in (self.role_cb, self.host_cb, self.model_cb, self.effort_cb):
            cb.setMinimumWidth(0)
            cb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(QLabel("切换角色"), 0, 0)
        grid.addWidget(self.role_cb, 0, 1)
        grid.addWidget(QLabel("执行宿主"), 0, 2)
        grid.addWidget(self.host_cb, 0, 3)
        grid.addWidget(QLabel("目标型号"), 1, 0)
        grid.addWidget(self.model_cb, 1, 1)
        grid.addWidget(QLabel("思考强度"), 1, 2)
        grid.addWidget(self.effort_cb, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        s_lay.addLayout(grid)

        act_row = QHBoxLayout()
        sw_btn = QPushButton("应用切换")
        sw_btn.setObjectName("PrimaryBtn")
        sw_btn.clicked.connect(self._apply_switch)
        wb_btn = QPushButton("刷新 WorkBuddy 目录")
        wb_btn.clicked.connect(self._refresh_wb)
        act_row.addWidget(sw_btn)
        act_row.addWidget(wb_btn)
        act_row.addStretch()
        s_lay.addLayout(act_row)

        wb_note = QLabel("候选型号来自已保存的实际目录与模型卡；WorkBuddy 仅列出刷新保存的真实目录型号，不再预设固定型号。")
        wb_note.setObjectName("Muted")
        wb_note.setWordWrap(True)
        s_lay.addWidget(wb_note)
        lay.addWidget(switch_card)

        # Model cards + workflow settings: editable, validated, persisted.
        editor_card, ed_lay = self._make_card_row(
            "模型卡与工作流设置",
            "仅已保存目录与模型卡构成候选；禁用型号不进入候选，配置重开不丢。",
        )
        self.card_table = QTableWidget(0, 8)
        self.card_table.setHorizontalHeaderLabels([
            "启用", "ID", "执行端", "原生型号", "账户引用", "优先级", "额度状态", "额度来源/更新时间",
        ])
        self.card_table.horizontalHeader().setStretchLastSection(True)
        self.card_table.setMinimumHeight(150)
        ed_lay.addWidget(self.card_table)

        wf_grid = QGridLayout()
        wf_grid.setHorizontalSpacing(10)
        wf_grid.setVerticalSpacing(6)
        self.wf_enabled_cb = QCheckBox("启用工作流")
        self.wf_paid_cb = QCheckBox("允许付费型号")
        self.wf_enforce_budget_cb = QCheckBox("启用预算上限")
        self.wf_enforce_calls_cb = QCheckBox("启用调用次数上限")
        self.wf_scope_cb = QComboBox()
        self.wf_scope_cb.addItems(["all", "paid_only"])
        self.wf_task_budget = QDoubleSpinBox()
        self.wf_task_budget.setRange(0.0, 1_000_000.0)
        self.wf_task_budget.setDecimals(2)
        self.wf_daily_budget = QDoubleSpinBox()
        self.wf_daily_budget.setRange(0.0, 1_000_000.0)
        self.wf_daily_budget.setDecimals(2)
        self.wf_max_calls = QSpinBox()
        self.wf_max_calls.setRange(0, 1_000_000)
        wf_grid.addWidget(self.wf_enabled_cb, 0, 0)
        wf_grid.addWidget(self.wf_paid_cb, 0, 1)
        wf_grid.addWidget(self.wf_enforce_budget_cb, 0, 2)
        wf_grid.addWidget(self.wf_enforce_calls_cb, 0, 3)
        wf_grid.addWidget(QLabel("型号范围"), 1, 0)
        wf_grid.addWidget(self.wf_scope_cb, 1, 1)
        wf_grid.addWidget(QLabel("单任务预算"), 1, 2)
        wf_grid.addWidget(self.wf_task_budget, 1, 3)
        wf_grid.addWidget(QLabel("每日预算"), 2, 0)
        wf_grid.addWidget(self.wf_daily_budget, 2, 1)
        wf_grid.addWidget(QLabel("最大调用次数"), 2, 2)
        wf_grid.addWidget(self.wf_max_calls, 2, 3)
        wf_grid.setColumnStretch(1, 1)
        wf_grid.setColumnStretch(3, 1)
        ed_lay.addLayout(wf_grid)

        ed_act = QHBoxLayout()
        save_btn = QPushButton("保存模型卡与工作流")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._save_model_settings)
        self.model_settings_status = QLabel("")
        self.model_settings_status.setObjectName("Muted")
        ed_act.addWidget(save_btn)
        ed_act.addWidget(self.model_settings_status, 1)
        ed_lay.addLayout(ed_act)
        lay.addWidget(editor_card)

        log_card, l_lay = self._make_card_row(
            "切换方案与原生引导输出",
            "自动直切会生成命令参数；Antigravity 会生成冻结检查点 SHA-256 与手动切换步骤。",
        )
        self.sw_log = QPlainTextEdit()
        self.sw_log.setReadOnly(True)
        self.sw_log.setMinimumHeight(180)
        self.sw_log.setPlaceholderText("切换结果或原生手动引导步骤将显示在此…")
        l_lay.addWidget(self.sw_log, 1)
        lay.addWidget(log_card, 1)

        rows = [
            (switch_card, "模型 思考强度 主脑 执行端 antigravity codex opencode workbuddy local api 切换 刷新目录 候选"),
            (editor_card, "模型卡 工作流 账户 优先级 额度 启用 校验 保存 配置 持久化"),
            (log_card, "切换方案 原生手动引导 sha256 日志 输出"),
        ]
        self._add_category("模型与思考强度", self._wrap_scroll(page), rows)

    # ---------- Category 2: Environment & Memory Retention ----------
    def _build_env_memory_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        env_card, e_lay = self._make_card_row(
            "三级轻量环境解析",
            "按目录就近复用已有 Python 虚拟环境，闲置内存占用 0 MB，绝不重型克隆。",
        )
        self.env_lbl = QLabel("正在读取环境信息…")
        self.env_lbl.setWordWrap(True)
        e_lay.addWidget(self.env_lbl)
        lay.addWidget(env_card)

        mem_card, m_lay = self._make_card_row(
            "记忆保留与版本管理（需 60 秒单次授权）",
            "修改目录规则或记忆保留策略需经用户单次授权确认，用完即失效。",
        )
        mem_grid = QGridLayout()
        mem_grid.setHorizontalSpacing(10)
        mem_grid.setVerticalSpacing(8)
        mem_grid.addWidget(QLabel("记忆自动保留天数："), 0, 0)
        self.days_spin = QSpinBox()
        self.days_spin.setRange(1, 3650)
        self.days_spin.setValue(30)
        mem_grid.addWidget(self.days_spin, 0, 1)
        mem_grid.addWidget(QLabel("记忆版本管理方式："), 0, 2)
        self.vc_cb = QComboBox()
        self.vc_cb.addItems(["git", "snapshot", "none"])
        mem_grid.addWidget(self.vc_cb, 0, 3)
        mem_grid.setColumnStretch(1, 1)
        mem_grid.setColumnStretch(3, 1)
        m_lay.addLayout(mem_grid)

        mem_act = QHBoxLayout()
        save_mem_btn = QPushButton("保存记忆设置")
        save_mem_btn.setObjectName("PrimaryBtn")
        save_mem_btn.clicked.connect(self._save_mem_settings)
        mem_act.addStretch()
        mem_act.addWidget(save_mem_btn)
        m_lay.addLayout(mem_act)
        lay.addWidget(mem_card)
        lay.addStretch()

        rows = [
            (env_card, "环境 python 解释器 策略 轻量 就近复用 0mb"),
            (mem_card, "记忆 保留天数 版本管理 git snapshot 单次授权 规则 retention"),
        ]
        self._add_category("环境与记忆规则", self._wrap_scroll(page), rows)

    # ---------- Category 3: Feedback Inbox ----------
    def _build_feedback_page(self) -> None:
        self.fb_panel = FeedbackPanel(self.project_getter)
        rows = [(self.fb_panel, "反馈 收件箱 feedback 状态 triaged resolved closed 结案")]
        self._add_category("反馈收件箱", self.fb_panel, rows)

    # ---------- Category 4: Handoff & Clean Backup ----------
    def _build_handoff_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        handoff_card, h_lay = self._make_card_row(
            "交接摘要（SHA-256 可校验）",
            "由当前任务队列与白名单文件哈希自动生成，支持一键复制。",
        )
        h_top = QHBoxLayout()
        h_top.addStretch()
        h_pack_create = QPushButton("生成恢复包…")
        h_pack_create.setObjectName("create_recovery_pack_btn")
        h_pack_create.clicked.connect(self._create_recovery_pack)
        h_pack_verify = QPushButton("校验恢复包…")
        h_pack_verify.setObjectName("verify_recovery_pack_btn")
        h_pack_verify.clicked.connect(self._verify_recovery_pack)
        h_copy = QPushButton("复制交接摘要")
        h_copy.setObjectName("PrimaryBtn")
        h_copy.clicked.connect(self._copy_handoff)
        h_top.addWidget(h_pack_create)
        h_top.addWidget(h_pack_verify)
        h_top.addWidget(h_copy)
        h_lay.addLayout(h_top)

        self.handoff_box = QPlainTextEdit()
        self.handoff_box.setReadOnly(True)
        self.handoff_box.setMinimumHeight(200)
        h_lay.addWidget(self.handoff_box, 1)

        self.recovery_log = QPlainTextEdit()
        self.recovery_log.setObjectName("recovery_log")
        self.recovery_log.setReadOnly(True)
        self.recovery_log.setMaximumHeight(110)
        self.recovery_log.setPlaceholderText("恢复包生成 / 校验的 SHA-256 与结果将显示在此…")
        h_lay.addWidget(self.recovery_log)
        lay.addWidget(handoff_card, 1)

        backup_card, b_lay = self._make_card_row(
            "纯净备份白名单与隐私隔离",
            "GitHub 备份仅包含源码与文档目录；严禁上传 .workbench*、运行库、记忆索引及个人隐私目录。",
        )
        wl_lbl = QLabel("白名单：协作核心/ · 桌面程序/ · README.md   |   排除：.workbench* · .venv/ · *.sqlite3")
        wl_lbl.setObjectName("Muted")
        wl_lbl.setWordWrap(True)
        b_lay.addWidget(wl_lbl)
        lay.addWidget(backup_card)

        rows = [
            (handoff_card, "交接 摘要 复制 sha256 handoff 恢复包 recovery 校验 zip"),
            (backup_card, "备份 白名单 隐私 github .workbench"),
        ]
        self._add_category("交接与备份", self._wrap_scroll(page), rows)

    # ---------- Category 5: General & Appearance ----------
    def _build_general_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        theme_card, t_lay = self._make_card_row(
            "外观与主题",
            "支持浅色工作台与深色石墨主题切换，并自动持久化到本机配置。",
        )
        if self.on_theme_toggle is not None:
            t_btn = QPushButton("切换浅色 / 深色主题")
            t_btn.clicked.connect(self.on_theme_toggle)
            t_lay.addWidget(t_btn, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(theme_card)

        kbd_card, k_lay = self._make_card_row(
            "桌面快捷键",
            "Ctrl+K：命令面板与快速跳转   |   Ctrl+B：收起/展开侧边栏   |   Ctrl+`：展开/收起底部终端   |   Ctrl+,：打开设置",
        )
        lay.addWidget(kbd_card)

        pet_card, p_lay = self._make_card_row(
            "🐾 电子宠物空间（预留 · 未启用）",
            "已在导航与架构中预留独立席位，当前默认禁用，不干扰主线工程协作。",
        )
        lay.addWidget(pet_card)
        lay.addStretch()

        rows = [
            (theme_card, "外观 主题 浅色 深色 light dark"),
            (kbd_card, "快捷键 ctrl+k ctrl+b ctrl+` ctrl+, 命令面板 侧边栏 终端"),
            (pet_card, "电子宠物 预留 空间 pet"),
        ]
        self._add_category("通用与外观", self._wrap_scroll(page), rows)

    # ---------- Search & Category Navigation ----------
    def _on_category_selected(self, row: int) -> None:
        if row < 0:
            return
        item = self.cat_list.item(row)
        if item is None:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is not None:
            self.pages.setCurrentIndex(int(idx))
            self.cat_title.setText(item.text())

    def _on_search_changed(self, text: str) -> None:
        q = text.strip().lower()
        first_visible_row = -1
        match_count = 0

        for row_idx, meta in enumerate(self._cat_meta):
            cat_name_match = q in meta["name"].lower() if q else True
            row_hits = 0
            for w, kw in meta["rows"]:
                hit = (not q) or cat_name_match or (q in kw.lower())
                w.setVisible(hit)
                if hit:
                    row_hits += 1
            visible = (not q) or (row_hits > 0)
            meta["item"].setHidden(not visible)
            if visible:
                match_count += 1
                if first_visible_row < 0:
                    first_visible_row = row_idx

        if not q:
            self.search_hint.setText("")
            self.empty_lbl.setVisible(False)
            self.pages.setVisible(True)
            return

        if match_count == 0:
            self.search_hint.setText("0 个匹配分类")
            self.empty_lbl.setVisible(True)
            self.pages.setVisible(False)
        else:
            self.search_hint.setText(f"匹配 {match_count} 个分类")
            self.empty_lbl.setVisible(False)
            self.pages.setVisible(True)
            cur = self.cat_list.currentRow()
            cur_item = self.cat_list.item(cur) if cur >= 0 else None
            if cur_item is None or cur_item.isHidden():
                self.cat_list.setCurrentRow(first_visible_row)

    # ---------- Model Catalog & Unified Pool Candidates ----------
    def _project_key(self) -> str:
        proj = self.project_getter()
        return str(Path(proj).resolve()) if proj else ""

    def _effective_disabled(self, host: str, cards: list[dict], entries: list[dict]) -> set[str]:
        """Models disabled in any card or pool entry for this host are not candidates."""
        wanted = str(host).casefold()
        disabled: set[str] = set()
        for card in cards or []:
            if str(card.get("host", "")).casefold() != wanted or card.get("enabled") is not False:
                continue
            model = str(card.get("model") or "").strip()
            if model:
                disabled.add(model)
        for entry in entries or []:
            if str(entry.get("host", "")).casefold() != wanted or entry.get("enabled") is not False:
                continue
            model = str(entry.get("native_model") or "").strip()
            if model:
                disabled.add(model)
        return disabled

    def _candidate_entries(self, host: str) -> list[dict]:
        """Identity-bearing candidates. Each item carries model + pool entry id/account.

        WorkBuddy candidates require a saved real catalog; template cards are
        never treated as confirmed models. Any disabled card/entry for a model
        removes that model from the dropdown.
        """
        proj = self.project_getter()
        if not proj:
            return []
        wanted = str(host).casefold()
        project_key = str(Path(proj).resolve())
        try:
            store = model_cards.ModelCardsStore(proj)
            cards = store.list_cards()
            catalog = store.list_refreshed_workbuddy_models() if wanted == "workbuddy" else []
        except Exception:
            cards, catalog = [], []
        try:
            entries = model_pool.ModelPoolStore(proj).list_entries()
        except Exception:
            entries = []
        disabled = self._effective_disabled(host, cards, entries)

        ordered_models: list[str] = []
        if wanted == "workbuddy":
            # Only the actually saved directory; no template cards, no defaults.
            ordered_models = list(catalog)
        else:
            for card in cards:
                if str(card.get("host", "")).casefold() != wanted:
                    continue
                if card.get("id") in model_cards.SEED_CARD_IDS or not card.get("enabled", True):
                    continue
                model = str(card.get("model") or "").strip()
                if model and model not in ordered_models:
                    ordered_models.append(model)
            for entry in sorted(entries, key=lambda e: (-int(e.get("priority") or 0), str(e.get("id") or ""))):
                if str(entry.get("host", "")).casefold() != wanted or entry.get("enabled") is not True:
                    continue
                model = str(entry.get("native_model") or "").strip()
                if model and model not in ordered_models:
                    ordered_models.append(model)

        result: list[dict] = []
        for model in ordered_models:
            if model in disabled:
                continue
            matches = [
                e for e in entries
                if str(e.get("host", "")).casefold() == wanted
                and str(e.get("native_model") or "").strip() == model
                and e.get("enabled") is True
            ]
            if matches:
                for entry in sorted(matches, key=lambda e: (-int(e.get("priority") or 0), str(e.get("id") or ""))):
                    result.append({
                        "model": model, "entry_id": entry.get("id"),
                        "account_ref": entry.get("account_ref") or "unspecified",
                        "project": project_key,
                    })
            else:
                result.append({
                    "model": model, "entry_id": None,
                    "account_ref": "unspecified", "project": project_key,
                })
        return result

    def _catalog_models(self, host: str) -> list[str]:
        """Model strings of effective candidates (kept for callers that only need text)."""
        return [c["model"] for c in self._candidate_entries(host)]

    def _workbuddy_models(self) -> list[str]:
        """Only actually saved WorkBuddy catalog models that are still enabled."""
        return self._catalog_models("workbuddy")

    def _selected_identity(self) -> dict | None:
        idx = self.model_cb.currentIndex()
        if idx < 0:
            return None
        data = self.model_cb.itemData(idx, Qt.ItemDataRole.UserRole)
        return dict(data) if isinstance(data, dict) else None

    def _sync_models(self, host: str) -> None:
        self.model_cb.clear()
        self._selected_candidate = None
        for candidate in self._candidate_entries(host):
            self.model_cb.addItem(candidate["model"])
            self.model_cb.setItemData(self.model_cb.count() - 1, candidate, Qt.ItemDataRole.UserRole)
        if host == "opencode":
            self.effort_cb.setCurrentText("xhigh")
        elif host in ("gemini", "gemini-desktop"):
            self.effort_cb.setCurrentText("medium")
        elif host in ("workbuddy", "local"):
            self.effort_cb.setCurrentText("default")

    def _quick_switch_brain(self, host: str) -> None:
        """One-click brain switch using the first enabled project candidate for the host."""
        if self._bound_project != self._project_key():
            self.refresh_all()
        self.role_cb.setCurrentIndex(0)
        idx = self.host_cb.findText(host)
        if idx >= 0:
            self.host_cb.setCurrentIndex(idx)
        else:
            self.host_cb.setCurrentText(host)
        self._sync_models(host)
        if self.model_cb.count() == 0:
            self.sw_log.setPlainText(
                f"当前项目尚未启用 {host} 的有效候选型号，请先在下方启用模型卡或刷新目录后再切换主脑。"
            )
            return
        self.model_cb.setCurrentIndex(0)
        if host in ("antigravity", "codex", "opencode"):
            self.effort_cb.setCurrentText("high" if host != "opencode" else "xhigh")
        elif host in ("gemini", "gemini-desktop"):
            self.effort_cb.setCurrentText("medium")
        self._apply_switch()

    def _apply_switch(self) -> None:
        # F4: never apply a selection left over from another project.
        if self._bound_project != self._project_key():
            self.refresh_all()
        role = "brain" if "brain" in self.role_cb.currentText() else "worker"
        host = self.host_cb.currentText()
        model = self.model_cb.currentText().strip()
        effort = self.effort_cb.currentText()
        if not model:
            self.sw_log.setPlainText("请先选择或输入目标型号，方案未生成。")
            return
        proj = self.project_getter()
        if not proj:
            self.sw_log.setPlainText("无有效项目，方案未生成。")
            return
        try:
            entries = model_pool.ModelPoolStore(proj).list_entries()
            cards = model_cards.ModelCardsStore(proj).list_cards()
        except Exception as exc:
            self.sw_log.setPlainText(f"读取当前项目配置失败，方案未生成：{exc}")
            return
        # A disabled card/entry must not be resurrected by a manual edit.
        if model in self._effective_disabled(host, cards, entries):
            self.sw_log.setPlainText("该型号在当前项目已被禁用，方案未生成。")
            return
        # F4: the chosen model must belong to the current project's effective
        # candidate set. A stale model typed for another project is refused.
        allowed_models = {
            c["model"] for c in self._candidate_entries(host)
        }
        if model not in allowed_models:
            self.sw_log.setPlainText("所选型号不属于当前项目的有效候选，方案未生成。")
            return
        identity = self._selected_identity()
        if identity and identity.get("project") != self._project_key():
            identity = None
        try:
            ex = Exchange(proj)
            sha = hashlib.sha256(
                json.dumps(ex.handoff_snapshot(), ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            spec = mss.build_switch_spec(host, role, model, effort, checkpoint_sha256=sha)
        except Exception as exc:
            self.sw_log.setPlainText(f"当前宿主不支持该配置，方案未生成：{exc}")
            return

        lines = ["[1/3] 方案已生成（尚未在宿主生效）"]
        if spec.get("mode") == "manual_guided":
            lines.append("原生界面手动步骤：" + "；".join(f"{i+1}. {s}" for i, s in enumerate(spec.get("steps", []))))
        else:
            lines.append(f"自动直切参数方案：{host} · {model} · {effort}")

        # Persist with the selected candidate identity. Existing account,
        # priority and quota evidence must survive a repeated apply (F5).
        try:
            selected_id = identity.get("entry_id") if identity else None
            existing = next((e for e in entries if e.get("id") == selected_id), None) if selected_id else None
            if existing is None:
                existing = next((
                    e for e in entries
                    if str(e.get("host", "")).casefold() == str(host).casefold()
                    and str(e.get("native_model") or "").strip() == model
                ), None)
            card_store = model_cards.ModelCardsStore(proj)
            card_id = existing.get("id") if existing else f"selected-{host}"
            card = next((c for c in cards if c.get("id") == card_id), {})
            card_store.upsert_card({
                "id": card_id, "host": host, "model": model,
                "tier": card.get("tier") or "standard",
                "default_effort": effort, "enabled": True,
            })
            if existing:
                payload = dict(existing)
                payload["host"] = host
                payload["native_model"] = model
                payload["enabled"] = True
                capabilities = dict(existing.get("capabilities") or {})
                capabilities["effort_options"] = [effort]
                payload["capabilities"] = capabilities
                # account_ref / priority / quota_status / quota_source /
                # quota_updated_at stay exactly as recorded.
            else:
                payload = {
                    "id": f"selected-{host}", "host": host, "native_model": model,
                    "account_ref": "unspecified", "enabled": True, "priority": 0,
                    "capabilities": {"effort_options": [effort]},
                    "quota_status": "unknown", "quota_source": "unspecified", "quota_updated_at": "",
                }
            model_pool.ModelPoolStore(proj).upsert_entry(payload)
            self._selected_candidate = dict(identity) if identity else None
            self._load_model_settings()
            lines.append("[2/3] 配置已保存（本地模型卡与模型池，保留已有账户与额度证据）")
        except Exception as exc:
            lines.append(f"[2/3] 配置保存失败：{exc}")

        lines.append("[3/3] 宿主已确认：未确认（需真实宿主回执；本页不代表已生效）")
        self.sw_log.setPlainText("\n".join(lines))
        if role == "brain" and self.on_brain_changed:
            self.on_brain_changed(f"方案 · {model} · {effort}（未确认）")

    def _refresh_wb(self) -> None:
        try:
            store = model_cards.ModelCardsStore(self.project_getter())
            cfg = store.get_workbuddy_config()
            res = model_cards.refresh_workbuddy_catalog_standalone(cfg["home"], cfg["profile"])
            store.save_workbuddy_catalog(res)
            models = store.list_refreshed_workbuddy_models()
            self.sw_log.setPlainText(
                f"WorkBuddy 目录已刷新，共 {len(models)} 个真实保存型号：\n" + ("、".join(models) or "（目录为空）")
            )
            # Rebuild through the shared candidate path so disabled entries
            # cannot reappear after a refresh.
            self._sync_models("workbuddy")
        except Exception as exc:
            self.sw_log.setPlainText(f"刷新失败：{exc}")

    # ---------- Model card & workflow settings editor ----------
    def _load_model_settings(self) -> None:
        proj = self.project_getter()
        if not proj:
            self.card_table.setRowCount(0)
            return
        try:
            cards = model_cards.ModelCardsStore(proj).list_cards()
        except Exception:
            cards = []
        try:
            entries = {
                e.get("id"): e for e in model_pool.ModelPoolStore(proj).list_entries()
            }
        except Exception:
            entries = {}
        rows = []
        for card in cards:
            cid = str(card.get("id") or "")
            pool = entries.get(cid) or {}
            rows.append((
                bool(card.get("enabled", True)), cid, str(card.get("host") or ""),
                str(pool.get("native_model") or card.get("model") or ""),
                str(pool.get("account_ref") or "unspecified"), int(pool.get("priority") or 0),
                str(pool.get("quota_status") or "unknown"),
                f"{pool.get('quota_source') or 'unspecified'} @ {pool.get('quota_updated_at') or '未记录'}",
            ))
        for cid, pool in entries.items():
            if any(r[1] == cid for r in rows):
                continue
            rows.append((
                bool(pool.get("enabled", True)), cid, str(pool.get("host") or ""),
                str(pool.get("native_model") or ""), str(pool.get("account_ref") or "unspecified"),
                int(pool.get("priority") or 0), str(pool.get("quota_status") or "unknown"),
                f"{pool.get('quota_source') or 'unspecified'} @ {pool.get('quota_updated_at') or '未记录'}",
            ))
        self.card_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for col, value in enumerate(row):
                if col == 0:
                    item = QTableWidgetItem()
                    item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                    item.setCheckState(Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
                elif col == 5:
                    item = QTableWidgetItem(str(value))
                else:
                    item = QTableWidgetItem(str(value))
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.card_table.setItem(i, col, item)

    def _save_model_settings(self) -> None:
        proj = self.project_getter()
        if not proj:
            self.model_settings_status.setText("无有效项目，未保存")
            return
        updates = []
        for row in range(self.card_table.rowCount()):
            cells = [self.card_table.item(row, c) for c in range(self.card_table.columnCount())]
            if any(cell is None for cell in cells):
                continue
            cid = cells[1].text().strip()
            host = cells[2].text().strip()
            model = cells[3].text().strip()
            account = cells[4].text().strip()
            if not cid or not host or not model:
                self.model_settings_status.setText(f"第 {row+1} 行缺少 ID/执行端/型号，未保存")
                return
            if not account or any(tok in account.lower() for tok in ("token", "password", "cookie", "secret")):
                self.model_settings_status.setText(f"第 {row+1} 行账户引用不合法（不得为明文凭据），未保存")
                return
            try:
                priority = int(cells[5].text().strip())
            except ValueError:
                self.model_settings_status.setText(f"第 {row+1} 行优先级必须为整数，未保存")
                return
            updates.append((
                cid, host, model, account, priority,
                cells[0].checkState() == Qt.CheckState.Checked,
                cells[6].text().strip(), cells[7].text().strip(),
            ))
        workflow = {
            "enabled": self.wf_enabled_cb.isChecked(),
            "paid_allowed": self.wf_paid_cb.isChecked(),
            "enforce_paid_budget": self.wf_enforce_budget_cb.isChecked(),
            "enforce_model_call_limit": self.wf_enforce_calls_cb.isChecked(),
            "task_budget_cny": self.wf_task_budget.value(),
            "daily_budget_cny": self.wf_daily_budget.value(),
            "max_model_calls": self.wf_max_calls.value(),
            "model_scope": self.wf_scope_cb.currentText(),
        }
        try:
            store = model_cards.ModelCardsStore(proj)
            store.save_workflow_settings(workflow)
            pool = model_pool.ModelPoolStore(proj)
            for cid, host, model, account, priority, enabled, status, _ in updates:
                existing = next((e for e in pool.list_entries() if e.get("id") == cid), {})
                pool.upsert_entry({
                    "id": cid, "host": host, "native_model": model, "account_ref": account,
                    "enabled": enabled, "priority": priority,
                    "quota_status": status if status in ("available", "exhausted", "unknown") else "unknown",
                    "quota_source": existing.get("quota_source") or "manual",
                    "quota_updated_at": existing.get("quota_updated_at") or "",
                    "capabilities": existing.get("capabilities") or {},
                })
                try:
                    store.set_card_enabled(cid, enabled)
                except KeyError:
                    pass
            self.model_settings_status.setText(f"已保存 {len(updates)} 个条目与工作流设置")
            self._load_model_settings()
            self._sync_models(self.host_cb.currentText())
        except Exception as exc:
            self.model_settings_status.setText(f"保存失败：{exc}")

    def _save_mem_settings(self) -> None:
        ans = QMessageBox.question(self, "单次授权确认", "确认授予单次权限以修改记忆保留天数与版本管理方式？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            mf = MemoryFlow(self.project_getter())
            tok = mf.issue_grant("settings", ttl_seconds=60)["token"]
            mf.update_settings(
                {"retention_days": self.days_spin.value(), "version_control": self.vc_cb.currentText()},
                grant_token=tok,
            )
            QMessageBox.information(self, "已保存", "记忆规则已更新。")
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def _copy_handoff(self) -> None:
        QApplication.clipboard().setText(self.handoff_box.toPlainText())
        QMessageBox.information(self, "已复制", "交接摘要已复制到剪贴板。")

    # ---------- Recovery pack: explicit snapshot + read-only verification ----------
    def _recovery_folder(self) -> Path:
        return Path(self.project_getter()).resolve() / "工作台项目记录" / "交接包"

    def _detect_git_head(self) -> str:
        try:
            proc = subprocess.run(
                ["git", "-C", str(Path(self.project_getter()).resolve()), "rev-parse", "HEAD"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            return ""
        value = (proc.stdout or "").strip()
        return value if proc.returncode == 0 and re.fullmatch("[0-9a-f]{40}", value) else ""

    def _build_recovery_pack(self, files, git_head: str, output_name: str) -> dict:
        project = Path(self.project_getter()).resolve()
        folder = project / "工作台项目记录" / "交接包"
        folder.mkdir(parents=True, exist_ok=True)
        name = (output_name or "").strip()
        if not name:
            name = f"recovery-{datetime.now():%Y%m%d-%H%M%S}.zip"
        if Path(name).name != name or not name.lower().endswith(".zip"):
            raise ValueError("恢复包文件名必须是不含路径的 .zip 文件名")
        return recovery_pack.create_pack(
            project, list(files), folder / name, git_head=git_head)

    def _inspect_recovery_pack(self, path) -> dict:
        return recovery_pack.verify_pack(path)

    @staticmethod
    def _format_recovery_result(result: dict) -> str:
        return "\n".join([
            "恢复包校验通过" if result.get("ok") else "恢复包校验未通过",
            f"文件数：{result.get('files')}",
            f"SHA-256：{result.get('sha256')}",
            f"源提交：{result.get('source_git_head')}",
        ])

    def _open_recovery_create_dialog(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        dlg = QDialog(self)
        dlg.setObjectName("recovery_create_dialog")
        dlg.setWindowTitle("生成恢复包（源码快照）")
        dlg.resize(620, 460)
        d_lay = QVBoxLayout(dlg)
        d_lay.setContentsMargins(16, 16, 16, 16)
        d_lay.setSpacing(8)

        hint = QLabel(
            "每行填写一个项目相对路径。恢复包写入 工作台项目记录/交接包，"
            "只打包显式文件并立即校验哈希；不会提取、运行或恢复任何内容。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        d_lay.addWidget(hint)

        d_lay.addWidget(QLabel("打包文件（项目相对路径）："))
        files_edit = QPlainTextEdit()
        files_edit.setObjectName("recovery_files")
        files_edit.setPlaceholderText("每行一个相对路径，例如 README.md")
        default_file = Path(self.project_getter()) / "PROJECT_CONTEXT.md"
        if default_file.is_file():
            files_edit.setPlainText("PROJECT_CONTEXT.md")
        d_lay.addWidget(files_edit, 1)

        head_row = QHBoxLayout()
        head_row.addWidget(QLabel("源提交 SHA"))
        head_edit = QLineEdit(self._detect_git_head())
        head_edit.setObjectName("recovery_git_head")
        head_edit.setPlaceholderText("40 位 git commit SHA")
        head_row.addWidget(head_edit, 1)
        d_lay.addLayout(head_row)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("输出文件名"))
        name_edit = QLineEdit(f"recovery-{datetime.now():%Y%m%d-%H%M%S}.zip")
        name_edit.setObjectName("recovery_output_name")
        name_row.addWidget(name_edit, 1)
        browse_btn = QPushButton("选择位置…")
        browse_btn.setObjectName("recovery_output_browse_btn")

        def _browse():
            chosen, _ = QFileDialog.getSaveFileName(
                dlg, "恢复包文件名", str(self._recovery_folder() / name_edit.text().strip()),
                "Zip Files (*.zip)")
            if chosen:
                name_edit.setText(Path(chosen).name)

        browse_btn.clicked.connect(_browse)
        name_row.addWidget(browse_btn)
        d_lay.addLayout(name_row)

        status = QLabel("")
        status.setObjectName("recovery_create_status")
        status.setWordWrap(True)
        d_lay.addWidget(status)

        actions = QHBoxLayout()
        actions.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dlg.reject)
        generate_btn = QPushButton("生成并校验")
        generate_btn.setObjectName("recovery_generate_btn")
        generate_btn.setObjectName("PrimaryBtn")
        generate_btn.setObjectName("recovery_generate_btn")
        actions.addWidget(close_btn)
        actions.addWidget(generate_btn)
        d_lay.addLayout(actions)

        def _generate():
            files = [line.strip() for line in files_edit.toPlainText().splitlines() if line.strip()]
            if not files:
                status.setText("请至少填写一个项目相对路径。")
                return
            head = head_edit.text().strip()
            if not re.fullmatch("[0-9a-f]{40}", head):
                status.setText("源提交必须是完整的 40 位小写 git SHA。")
                return
            try:
                result = self._build_recovery_pack(files, head, name_edit.text())
            except Exception as exc:
                text = f"生成失败：{exc}"
                status.setText(text)
                self.recovery_log.setPlainText(text)
                return
            text = self._format_recovery_result(result)
            status.setText(text)
            self.recovery_log.setPlainText(text)

        generate_btn.clicked.connect(_generate)
        dlg.exec()

    def _open_recovery_verify_dialog(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        dlg = QDialog(self)
        dlg.setObjectName("recovery_verify_dialog")
        dlg.setWindowTitle("校验恢复包（只读）")
        dlg.resize(620, 340)
        d_lay = QVBoxLayout(dlg)
        d_lay.setContentsMargins(16, 16, 16, 16)
        d_lay.setSpacing(8)

        hint = QLabel("校验成员路径、大小与 SHA-256；不提取文件、不执行包内代码。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        d_lay.addWidget(hint)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("恢复包路径"))
        path_edit = QLineEdit()
        path_edit.setObjectName("recovery_pack_path")
        folder = self._recovery_folder()
        if folder.is_dir():
            packs = sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            if packs:
                path_edit.setText(str(packs[0]))
        path_row.addWidget(path_edit, 1)
        browse_btn = QPushButton("浏览…")
        browse_btn.setObjectName("recovery_pack_browse_btn")

        def _browse():
            chosen, _ = QFileDialog.getOpenFileName(
                dlg, "选择恢复包", str(folder), "Zip Files (*.zip)")
            if chosen:
                path_edit.setText(chosen)

        browse_btn.clicked.connect(_browse)
        path_row.addWidget(browse_btn)
        d_lay.addLayout(path_row)

        status = QLabel("")
        status.setObjectName("recovery_verify_status")
        status.setWordWrap(True)
        d_lay.addWidget(status)

        actions = QHBoxLayout()
        actions.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dlg.reject)
        verify_btn = QPushButton("校验")
        verify_btn.setObjectName("recovery_do_verify_btn")
        actions.addWidget(close_btn)
        actions.addWidget(verify_btn)
        d_lay.addLayout(actions)

        def _verify():
            raw = path_edit.text().strip()
            if not raw:
                status.setText("请先选择恢复包文件。")
                return
            try:
                result = self._inspect_recovery_pack(Path(raw))
            except Exception as exc:
                text = f"校验失败：{exc}"
                status.setText(text)
                self.recovery_log.setPlainText(text)
                return
            text = self._format_recovery_result(result)
            status.setText(text)
            self.recovery_log.setPlainText(text)

        verify_btn.clicked.connect(_verify)
        dlg.exec()

    def _create_recovery_pack(self) -> None:
        self._open_recovery_create_dialog()

    def _verify_recovery_pack(self) -> None:
        self._open_recovery_verify_dialog()

    def refresh_all(self) -> None:
        proj = self.project_getter()
        key = self._project_key()
        if key != self._bound_project:
            # F4: a different project invalidates the old selection entirely.
            self._bound_project = key
            self.model_cb.clear()
            self._selected_candidate = None
            self.sw_log.clear()
            self._sync_models(self.host_cb.currentText())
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
        try:
            wf = model_cards.ModelCardsStore(proj).get_workflow_settings()
            self.wf_enabled_cb.setChecked(bool(wf.get("enabled", True)))
            self.wf_paid_cb.setChecked(bool(wf.get("paid_allowed", True)))
            self.wf_enforce_budget_cb.setChecked(bool(wf.get("enforce_paid_budget", False)))
            self.wf_enforce_calls_cb.setChecked(bool(wf.get("enforce_model_call_limit", False)))
            self.wf_scope_cb.setCurrentText(str(wf.get("model_scope", "all")))
            self.wf_task_budget.setValue(float(wf.get("task_budget_cny", 0.0)))
            self.wf_daily_budget.setValue(float(wf.get("daily_budget_cny", 0.0)))
            self.wf_max_calls.setValue(int(wf.get("max_model_calls", 0)))
            self._load_model_settings()
        except Exception:
            pass
        self.fb_panel.refresh_all()
        try:
            snap = Exchange(proj).handoff_snapshot()
            self.handoff_box.setPlainText(snap["summary_text"] + f"\n\nSHA-256: {snap['sha256']}")
        except Exception:
            pass
