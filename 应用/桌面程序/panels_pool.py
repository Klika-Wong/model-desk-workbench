"""Collaboration Interaction Pool Panel (v5): live agent topology + execution audit + pet slot reserve."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from call_ledger import CallLedger
from model_pool import ModelPoolStore
from project_connector import Exchange
from stage_controller import StageController


SCENE_W = 820.0
SCENE_H = 500.0
CARD_W = 176.0
CARD_H = 92.0

STATE_LABELS = {
    "thinking": "✨ 思考中",
    "speaking": "🔥 正在输出",
    "reviewing": "🛡 独立复审中",
    "done": "👍 已交付",
    "waiting": "💤 待机",
}

ACTIVE_STATES = {"thinking", "speaking", "reviewing"}


def _is_dark() -> bool:
    app = QApplication.instance()
    if app is not None:
        prop = app.property("wb_theme")
        if isinstance(prop, str) and prop:
            return prop.lower() == "dark"
    val = QSettings("PersonalWorkbench", "DesktopV5").value("theme", "light")
    return str(val or "light").lower() == "dark"

DEFAULT_ACTORS = [
    {
        "id": "ag",
        "code": "BRN-01",
        "name": "Antigravity",
        "model": "Gemini 4 Carbon",
        "role": "主脑 · 独立验收",
        "color": "#3fb6b2",
        "pet": "🦊",
        "state": "waiting",
        "summary": "独立验收与全局架构裁决（不直接改业务代码）",
    },
    {
        "id": "codex",
        "code": "CDX-01",
        "name": "Codex",
        "model": "gpt-6-astra",
        "role": "执行端 · 代码实现",
        "color": "#39d98a",
        "pet": "🐺",
        "state": "waiting",
        "summary": "隔离 Worktree 代码实现与单测执行",
    },
    {
        "id": "opencode",
        "code": "OC-01",
        "name": "OpenCode",
        "model": "opencode-go/deepseek-v4.1-flash",
        "role": "执行端 · 风险初筛",
        "color": "#8b949e",
        "pet": "🦉",
        "state": "waiting",
        "summary": "只读扫描、基线核查与轻量执行",
    },
    {
        "id": "workbuddy",
        "code": "WB-01",
        "name": "WorkBuddy",
        "model": "",
        "role": "执行端 · ACP 通道",
        "color": "#58a6ff",
        "pet": "🐳",
        "state": "waiting",
        "summary": "ACP 通道 · 型号以模型池实际候选为准",
    },
    {
        "id": "local",
        "code": "SRV-7B",
        "name": "Local 7B",
        "model": "ds7b-fast:latest",
        "role": "本地辅助 · 错误分类",
        "color": "#a78bfa",
        "pet": "🐱",
        "state": "waiting",
        "summary": "本地轻量待命（0 云端费用）",
    },
]


class PetReserveWidget(QFrame):
    """Reserved architectural slot for future desktop pet / companion layer (disabled by default)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.enabled_state = False
        self.preview_enabled = False
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        self.title_lbl = QLabel("🐾 桌宠 / 伴侣槽位：未启用（预留）")
        self.title_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #475467; background: transparent;")
        self.desc_lbl = QLabel("零后台动画定时器 · 保留透明置顶与工位挂点接口")
        self.desc_lbl.setObjectName("Muted")
        self.desc_lbl.setStyleSheet("font-size: 11.5px;")
        lay.addWidget(self.title_lbl)
        lay.addWidget(self.desc_lbl, 1)


class StationCardItem(QGraphicsObject):
    """Draggable, clickable agent station card inside the topology scene."""

    clicked = Signal(str)
    moved = Signal(str, float, float)

    def __init__(self, actor: dict, selected: bool = False):
        super().__init__()
        self.actor = dict(actor)
        self.actor_id = actor["id"]
        self.selected_flag = selected
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setZValue(3)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, CARD_W, CARD_H)

    def set_selected_flag(self, selected: bool) -> None:
        if self.selected_flag != selected:
            self.selected_flag = selected
            self.update()

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.boundingRect().adjusted(1, 1, -1, -1)
        dark = _is_dark()

        if dark:
            border_color = QColor("#7aa2f7") if self.selected_flag else QColor("#434959")
            bg_color = QColor("#25314d") if self.selected_flag else QColor("#1e2128")
            code_col = QColor("#9da5b4")
            active_txt = QColor("#e6e9f0")
            idle_txt = QColor("#9da5b4")
            name_col = QColor("#e6e9f0")
            divider_col = QColor("#2d313c")
        else:
            border_color = QColor("#2b5fd9") if self.selected_flag else QColor("#c5ccd8")
            bg_color = QColor("#f4f8ff") if self.selected_flag else QColor("#ffffff")
            code_col = QColor("#5e6778")
            active_txt = QColor("#1d2129")
            idle_txt = QColor("#667085")
            name_col = QColor("#1d2129")
            divider_col = QColor("#dfe3ea")

        painter.setBrush(QBrush(bg_color))
        painter.setPen(QPen(border_color, 2.0 if self.selected_flag else 1.2))
        painter.drawRoundedRect(rect, 10, 10)

        # Top ID + state row
        code_font = QFont("Consolas", 8)
        code_font.setBold(True)
        painter.setFont(code_font)
        painter.setPen(code_col)
        painter.drawText(QRectF(10, 7, 56, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.actor["code"])

        state_lbl = STATE_LABELS.get(self.actor.get("state", "waiting"), "💤 待机")
        st_font = QFont("Microsoft YaHei UI", 8)
        painter.setFont(st_font)
        painter.setPen(active_txt if self.actor.get("state") in ACTIVE_STATES else idle_txt)
        painter.drawText(QRectF(66, 7, CARD_W - 76, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, state_lbl)

        # Avatar square
        av_rect = QRectF(10, 28, 28, 28)
        painter.setBrush(QBrush(QColor(self.actor.get("color", "#3366cc"))))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(av_rect, 7, 7)

        av_font = QFont("Segoe UI", 9)
        av_font.setBold(True)
        painter.setFont(av_font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(av_rect, Qt.AlignmentFlag.AlignCenter, self.actor["name"][:2].upper())

        # Name + model
        name_font = QFont("Microsoft YaHei UI", 9)
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(name_col)
        painter.drawText(QRectF(45, 27, CARD_W - 55, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.actor["name"])

        model_font = QFont("Consolas", 8)
        painter.setFont(model_font)
        painter.setPen(idle_txt)
        model_elided = painter.fontMetrics().elidedText(self.actor.get("model", ""), Qt.TextElideMode.ElideRight, int(CARD_W - 55))
        painter.drawText(QRectF(45, 43, CARD_W - 55, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, model_elided)

        # Dashed divider + summary
        painter.setPen(QPen(divider_col, 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(10, 62), QPointF(CARD_W - 10, 62))

        sum_font = QFont("Microsoft YaHei UI", 8)
        painter.setFont(sum_font)
        painter.setPen(code_col)
        summary_elided = painter.fontMetrics().elidedText(self.actor.get("summary", ""), Qt.TextElideMode.ElideRight, int(CARD_W - 20))
        painter.drawText(QRectF(10, 66, CARD_W - 20, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, summary_elided)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and isinstance(value, QPointF):
            nx = max(12.0, min(SCENE_W - CARD_W - 12.0, value.x()))
            ny = max(44.0, min(SCENE_H - CARD_H - 12.0, value.y()))
            return QPointF(nx, ny)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and isinstance(value, QPointF):
            self.moved.emit(self.actor_id, value.x(), value.y())
        return super().itemChange(change, value)

    def mousePressEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.clicked.emit(self.actor_id)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)


class CollaborationPoolPanel(QWidget):
    """Collaboration Interaction Pool: Zone topology (left) + Execution Audit & Handoff Feed (right)."""

    def __init__(self, project_getter: Callable[[], str | Path], parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self.actors: list[dict] = [dict(a, enabled=True) for a in DEFAULT_ACTORS]
        self.turns: list[dict] = []
        self.pinned_pos: dict[str, tuple[float, float]] = {}
        self.selected_actor_id: str = "ag"
        self.active_turn_idx: int = -1
        self.station_items: dict[str, StationCardItem] = {}
        self.link_items: list[QGraphicsPathItem] = []
        self._actor_chips: dict[str, QPushButton] = {}
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # Top filter & control bar
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("参与模型："))

        self.chips_layout = QHBoxLayout()
        self.chips_layout.setSpacing(6)
        for actor in self.actors:
            btn = QPushButton(actor["name"])
            btn.setCheckable(True)
            btn.setChecked(True)
            btn.clicked.connect(lambda checked, aid=actor["id"]: self._toggle_actor(aid, checked))
            self._actor_chips[actor["id"]] = btn
            self.chips_layout.addWidget(btn)
        top.addLayout(self.chips_layout)
        top.addStretch()

        self.auto_zone_cb = QCheckBox("按真实状态自动归位")
        self.auto_zone_cb.setChecked(True)
        self.auto_zone_cb.toggled.connect(self._on_auto_zone_toggled)
        top.addWidget(self.auto_zone_cb)

        self.refresh_btn = QPushButton("刷新协作状态")
        self.refresh_btn.clicked.connect(self.refresh_all)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        # Main resizable horizontal splitter (no locked widths!)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left side: Topology card
        left_card = QFrame()
        left_card.setObjectName("Card")
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(12, 10, 12, 12)
        l_lay.setSpacing(8)

        bar = QHBoxLayout()
        bar_title = QLabel("实时协作工位拓扑")
        bar_title.setObjectName("CardTitle")
        bar_hint = QLabel("点击工位查看读取审计与原生计量 · 拖拽工位可固定站位")
        bar_hint.setObjectName("Muted")
        self.round_status_lbl = QLabel("待命")
        self.round_status_lbl.setObjectName("StatusPill")
        bar.addWidget(bar_title)
        bar.addWidget(bar_hint, 1)
        bar.addWidget(self.round_status_lbl)
        l_lay.addLayout(bar)

        self.scene = QGraphicsScene(0, 0, SCENE_W, SCENE_H, self)
        self.view = QGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setMinimumHeight(420)
        l_lay.addWidget(self.view, 1)

        # Reserved pet slot hook (off by default, zero timers)
        self.pet_slot = PetReserveWidget(left_card)
        l_lay.addWidget(self.pet_slot)

        self.splitter.addWidget(left_card)

        # Right side: Selected model execution audit + Handoff stream
        right_panel = QWidget()
        r_lay = QVBoxLayout(right_panel)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(10)

        audit_card = QFrame()
        audit_card.setObjectName("Card")
        a_lay = QVBoxLayout(audit_card)
        a_lay.setContentsMargins(14, 12, 14, 12)
        a_lay.setSpacing(6)

        a_head = QHBoxLayout()
        self.audit_title = QLabel("选择模型查看执行审计")
        self.audit_title.setObjectName("CardTitle")
        self.audit_state_lbl = QLabel("💤 待机")
        self.audit_state_lbl.setObjectName("StatusPill")
        a_head.addWidget(self.audit_title, 1)
        a_head.addWidget(self.audit_state_lbl)
        a_lay.addLayout(a_head)

        self.audit_detail = QLabel()
        self.audit_detail.setWordWrap(True)
        self.audit_detail.setTextFormat(Qt.TextFormat.RichText)
        self.audit_detail.setStyleSheet("font-size: 12.5px; line-height: 1.5; background: transparent;")
        a_lay.addWidget(self.audit_detail)
        r_lay.addWidget(audit_card)

        feed_card = QFrame()
        feed_card.setObjectName("Card")
        f_lay = QVBoxLayout(feed_card)
        f_lay.setContentsMargins(14, 12, 14, 12)
        f_lay.setSpacing(8)
        f_head = QHBoxLayout()
        f_title = QLabel("模型交互与交接流")
        f_title.setObjectName("CardTitle")
        self.turn_count_lbl = QLabel("0 条记录")
        self.turn_count_lbl.setObjectName("Muted")
        f_head.addWidget(f_title)
        f_head.addStretch()
        f_head.addWidget(self.turn_count_lbl)
        f_lay.addLayout(f_head)

        self.turn_list = QListWidget()
        self.turn_list.currentRowChanged.connect(self._on_turn_selected)
        f_lay.addWidget(self.turn_list, 1)
        r_lay.addWidget(feed_card, 1)

        self.splitter.addWidget(right_panel)
        self.splitter.setSizes([720, 360])
        root.addWidget(self.splitter, 1)

        # Unified model pool: per-host columns with persisted enable toggles.
        pool_card = QFrame()
        pool_card.setObjectName("Card")
        pool_lay = QVBoxLayout(pool_card)
        pool_lay.setContentsMargins(12, 10, 12, 12)
        pool_lay.setSpacing(8)
        p_head = QHBoxLayout()
        p_title = QLabel("统一模型池（账户 / 订阅 / 候选优先级）")
        p_title.setObjectName("CardTitle")
        self.pool_status_lbl = QLabel("0 个候选")
        self.pool_status_lbl.setObjectName("Muted")
        p_head.addWidget(p_title)
        p_head.addStretch()
        p_head.addWidget(self.pool_status_lbl)
        pool_lay.addLayout(p_head)
        self.pool_columns = QHBoxLayout()
        self.pool_columns.setSpacing(10)
        pool_lay.addLayout(self.pool_columns)
        pool_card.setMaximumHeight(240)
        root.addWidget(pool_card)

    def _toggle_actor(self, actor_id: str, checked: bool) -> None:
        enabled_count = sum(1 for a in self.actors if a["enabled"])
        if not checked and enabled_count <= 1:
            self._actor_chips[actor_id].setChecked(True)
            return
        for actor in self.actors:
            if actor["id"] == actor_id:
                actor["enabled"] = checked
                break
        self._render_topology()

    def _on_auto_zone_toggled(self, checked: bool) -> None:
        if checked:
            self.pinned_pos.clear()
        self._render_topology()

    def _load_project_snapshot(self) -> None:
        """Populate actor states, audits, and handoff turns from Exchange, CallLedger, ModelPoolStore, and StageController."""
        for actor, default in zip(self.actors, DEFAULT_ACTORS):
            actor["model"] = default["model"]
            actor["state"] = "waiting"
            actor["summary"] = default["summary"]
            actor["context_reads"] = []
            actor["ledger_summary"] = "暂无本轮原生计量记录"
            actor["verdict"] = "待核验 / 暂无独立验收结论"
            actor["route"] = None

        project = self.project_getter()
        if not project:
            self.turns = []
            return

        # 1. Load candidates from the unified pool (no forced WorkBuddy model).
        for actor, default in zip(self.actors, DEFAULT_ACTORS):
            actor["model"] = "" if actor["id"] == "workbuddy" else default["model"]
        try:
            candidates = ModelPoolStore(project).list_ordered_candidates()
            by_host: dict[str, list[dict]] = {}
            for entry in candidates:
                by_host.setdefault(str(entry.get("host", "")).casefold(), []).append(entry)
            for actor in self.actors:
                host_key = actor["id"]
                ordered = by_host.get(host_key) or []
                if ordered:
                    actor["model"] = ordered[0].get("native_model") or actor["model"]
        except Exception:
            pass

        # 2. Load Exchange tasks & context_reads
        turns: list[dict] = []
        active_tasks = 0
        try:
            ex = Exchange(project)
            tasks = ex.list_tasks(limit=20)
            for t in tasks:
                full = ex.get(t["id"])
                state = full.get("state", "queued")
                worker = (full.get("worker") or "").casefold()
                target_id = self._match_actor_id(worker)
                ctx = ex.context_status(t["id"])
                reads = [f"{r['source']} ({r['bytes']}B, {r['sha256'][:8]})" for r in ctx.get("loaded", [])]

                if target_id:
                    actor = self._actor_by_id(target_id)
                    if reads and not actor["context_reads"]:
                        actor["context_reads"] = reads
                    if state == "running":
                        actor["state"] = "speaking"
                        actor["summary"] = f"执行任务：{full['body']['title']}"
                        active_tasks += 1
                    elif state == "review":
                        actor["state"] = "done"
                        actor["summary"] = f"已提交待审：{full['body']['title']}"
                        active_tasks += 1
                    elif state == "accepted" and actor["state"] == "waiting":
                        actor["state"] = "done"
                        actor["summary"] = f"已验收：{full['body']['title']}"

                if full.get("review"):
                    rev = full["review"]
                    verdict_txt = f"{rev.get('verdict', '')} — {rev.get('independent_evidence', '')}".strip(" —")
                    if target_id:
                        self._actor_by_id(target_id)["verdict"] = verdict_txt
                    turns.append({
                        "from": "ag",
                        "to": target_id or "codex",
                        "kind": f"独立验收 ({rev.get('verdict', '')})",
                        "time": "",
                        "text": f"[{full['body']['title']}] {verdict_txt}",
                    })
                elif state in ("running", "review"):
                    turns.append({
                        "from": target_id or "codex",
                        "to": "ag",
                        "kind": "任务推进" if state == "running" else "等待复审",
                        "time": "",
                        "text": f"[{full['body']['title']}] {(full.get('result') or {}).get('summary') or full['body']['goal']}",
                    })
        except Exception:
            pass

        # 3. Load CallLedger native observations
        try:
            ledger_page = CallLedger(project).page(limit=30)
            for call in ledger_page.get("calls", []):
                meta = call.get("metadata") or {}
                aid = self._match_actor_id(f"{meta.get('agent', '')} {meta.get('executor', '')} {meta.get('model', '')}")
                if not aid:
                    continue
                actor = self._actor_by_id(aid)
                res = call.get("result") or {}
                obs = res.get("observations") or []
                if obs and actor["ledger_summary"] == "暂无本轮原生计量记录":
                    parts = []
                    for o in obs:
                        val = "未知" if o["quality"] == "unknown" else f"{o['value']} ({o['quality']})"
                        parts.append(f"{o['metric']}: {val}")
                    dur = res.get("duration_ms")
                    if dur is not None:
                        parts.append(f"耗时: {int(dur)}ms")
                    actor["ledger_summary"] = " · ".join(parts)
                rev = call.get("review")
                if rev and actor["verdict"].startswith("待核验"):
                    actor["verdict"] = f"{rev.get('verdict')} (sha256:{rev.get('evidence_digest', '')[:12]})"
                if actor["route"] is None:
                    actor["route"] = self._extract_route(call)
        except Exception:
            pass

        # 4. Load StageController goals for handoff visibility
        try:
            ctrl = StageController(project)
            for g in ctrl.list_goals():
                goal = ctrl.get_goal(g["goal_id"])
                for st in goal.get("stages", []):
                    aid = self._match_actor_id(st.get("executor", ""))
                    if st["state"] == "in_flight" and aid:
                        self._actor_by_id(aid)["state"] = "speaking"
                        self._actor_by_id(aid)["summary"] = f"阶段执行：{st['title']}"
                        active_tasks += 1
                    elif st["state"] == "submitted":
                        turns.append({
                            "from": aid or "opencode",
                            "to": "ag",
                            "kind": "阶段交接待审",
                            "time": "",
                            "text": f"[{goal['title']} / {st['title']}] 已提交等待非执行者独立验收",
                        })
        except Exception:
            pass

        self.turns = turns
        self.round_status_lbl.setText(f"{active_tasks} 项活跃协作" if active_tasks else "当前待命 · 0 活跃")

    @staticmethod
    def _extract_route(call: dict) -> dict | None:
        """Read the fixed routing contract where it is actually persisted.

        requested_config / applied_config / logical_call_id / failover_attempts
        may live in ledger metadata or result. Missing fields are reported as
        unknown, never invented, and no model is called.
        """
        meta = call.get("metadata") or {}
        result = call.get("result") or {}
        sources = (meta, result)
        requested = next((s.get("requested_config") for s in sources if isinstance(s.get("requested_config"), dict)), None)
        applied = next((s.get("applied_config") for s in sources if isinstance(s.get("applied_config"), dict)), None)
        logical_id = next((s.get("logical_call_id") for s in sources if isinstance(s.get("logical_call_id"), str)), None)
        attempts = next((s.get("failover_attempts") for s in sources if isinstance(s.get("failover_attempts"), list)), None)
        if requested is None and applied is None and attempts is None and logical_id is None:
            return None
        return {
            "requested_config": requested,
            "applied_config": applied,
            "logical_call_id": logical_id,
            "attempt": meta.get("attempt"),
            "failover_attempts": attempts or [],
        }

    @staticmethod
    def _config_text(config: dict | None) -> str:
        if not isinstance(config, dict):
            return "未提供（未知）"
        fields = ("host", "model", "effort", "account_ref")
        return " · ".join(f"{k}={config.get(k, '未知')}" for k in fields)

    def _match_actor_id(self, text: str) -> str | None:
        t = (text or "").casefold()
        if "codex" in t or "gpt-" in t:
            return "codex"
        if "opencode" in t:
            return "opencode"
        if "workbuddy" in t or "hy4flash" in t:
            return "workbuddy"
        if "local" in t or "7b" in t or "ds7b" in t:
            return "local"
        if "antigravity" in t or "brain" in t or "gemini" in t:
            return "ag"
        return None

    def _actor_by_id(self, actor_id: str) -> dict:
        for actor in self.actors:
            if actor["id"] == actor_id:
                return actor
        return self.actors[0]

    def refresh_theme(self) -> None:
        dark = _is_dark()
        for actor in self.actors:
            btn = self._actor_chips.get(actor["id"])
            if btn is None:
                continue
            if dark:
                btn.setStyleSheet(
                    f"QPushButton {{ padding: 4px 10px; min-height: 28px; border-radius: 14px; font-size: 12px; "
                    f"background-color: #1e2128; color: #9da5b4; border: 1px solid #2d313c; }}"
                    f"QPushButton:checked {{ border: 1.5px solid {actor['color']}; background-color: #25314d; color: #e6e9f0; font-weight: 600; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ padding: 4px 10px; min-height: 28px; border-radius: 14px; font-size: 12px; "
                    f"background-color: #ffffff; color: #5e6778; border: 1px solid #dfe3ea; }}"
                    f"QPushButton:checked {{ border: 1.5px solid {actor['color']}; background-color: #e9f0ff; color: #1d2129; font-weight: 600; }}"
                )
        if dark:
            self.view.setStyleSheet("border: 1px solid #2d313c; border-radius: 8px; background: #161920;")
        else:
            self.view.setStyleSheet("border: 1px solid #e4e7ec; border-radius: 8px; background: #fafbfc;")
        self._render_topology()

    def refresh_all(self) -> None:
        self._load_project_snapshot()
        self._render_pool_columns()
        self.refresh_theme()
        self._render_audit()
        self._render_turns()

    def _render_pool_columns(self) -> None:
        """Show persisted pool entries grouped by host with enable toggles."""
        while self.pool_columns.count():
            item = self.pool_columns.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        project = self.project_getter()
        entries: list[dict] = []
        if project:
            try:
                entries = ModelPoolStore(project).list_entries()
            except Exception:
                entries = []
        by_host: dict[str, list[dict]] = {}
        for entry in entries:
            by_host.setdefault(str(entry.get("host") or "unknown"), []).append(entry)
        enabled_count = 0
        for host in sorted(by_host):
            host_box = QFrame()
            host_box.setObjectName("Card")
            host_lay = QVBoxLayout(host_box)
            host_lay.setContentsMargins(8, 6, 8, 6)
            host_lay.setSpacing(4)
            host_lay.addWidget(QLabel(f"{host}（{len(by_host[host])} 项）"))
            for entry in sorted(by_host[host], key=lambda e: (-int(e.get("priority") or 0), str(e.get("id") or ""))):
                row = QWidget()
                row_lay = QHBoxLayout(row)
                row_lay.setContentsMargins(0, 0, 0, 0)
                row_lay.setSpacing(6)
                cb = QCheckBox()
                cb.setChecked(bool(entry.get("enabled", True)))
                cb.setToolTip("启用该候选（持久化）")
                cb.setObjectName(f"pool_enable_{entry.get('id')}")
                cb.toggled.connect(lambda checked, eid=entry.get("id"): self._toggle_pool_entry(eid, checked))
                row_lay.addWidget(cb)
                detail = (
                    f"P{int(entry.get('priority') or 0)} · {entry.get('native_model') or '?'} · "
                    f"{entry.get('account_ref') or 'unspecified'}\n"
                    f"额度 {entry.get('quota_status') or 'unknown'} · "
                    f"来源 {entry.get('quota_source') or 'unspecified'} @ {entry.get('quota_updated_at') or '未记录'}"
                )
                lbl = QLabel(detail)
                lbl.setWordWrap(True)
                lbl.setObjectName(f"pool_entry_{entry.get('id')}")
                row_lay.addWidget(lbl, 1)
                if entry.get("enabled", True):
                    enabled_count += 1
                host_lay.addWidget(row)
            host_lay.addStretch()
            self.pool_columns.addWidget(host_box)
        self.pool_status_lbl.setText(f"{enabled_count}/{len(entries)} 个启用候选")

    def _toggle_pool_entry(self, entry_id, checked: bool) -> None:
        project = self.project_getter()
        if not project or not entry_id:
            return
        try:
            ModelPoolStore(project).set_enabled(entry_id, bool(checked))
        except Exception:
            pass
        self._load_project_snapshot()
        self._render_pool_columns()
        self._render_audit()
        self._render_turns()

    def _compute_slots(self, enabled_actors: list[dict]) -> dict[str, tuple[float, float]]:
        auto = self.auto_zone_cb.isChecked()
        work_list = []
        rest_list = []
        for actor in enabled_actors:
            if actor["id"] in self.pinned_pos:
                continue
            is_work = (not auto) or (actor["state"] in ACTIVE_STATES)
            (work_list if is_work else rest_list).append(actor)

        slots: dict[str, tuple[float, float]] = {}
        # Work Zone (left 56%: x in [24, 440]) non-overlapping 2-column grid
        work_coords = [
            (36.0, 62.0),
            (238.0, 62.0),
            (36.0, 178.0),
            (238.0, 178.0),
            (137.0, 294.0),
        ]
        for idx, actor in enumerate(work_list):
            slots[actor["id"]] = work_coords[idx] if idx < len(work_coords) else (36.0, 62.0 + idx * 102.0)

        # Lounge Zone (right 44%: x in [480, 800]) non-overlapping vertical/grid stack
        rest_coords = [
            (552.0, 62.0),
            (552.0, 166.0),
            (552.0, 270.0),
            (552.0, 374.0),
            (480.0, 374.0),
        ]
        for idx, actor in enumerate(rest_list):
            slots[actor["id"]] = rest_coords[idx] if idx < len(rest_coords) else (552.0, 62.0 + idx * 102.0)

        return slots

    def _render_topology(self) -> None:
        self.scene.clear()
        self.station_items.clear()
        self.link_items.clear()

        # Draw Work Zone & Lounge Zone backgrounds
        work_w = SCENE_W * 0.55 - 18
        rest_x = SCENE_W * 0.55 + 8
        rest_w = SCENE_W - rest_x - 14

        dark = _is_dark()
        work_border = QColor("#48639c" if dark else "#9db8f7")
        work_fill = QColor(122, 162, 247, 20) if dark else QColor(43, 95, 217, 12)
        work_lbl_col = QColor("#a6c1ff" if dark else "#1e47a8")
        rest_border = QColor("#434959" if dark else "#c5ccd8")
        rest_fill = QColor(30, 33, 40, 210) if dark else QColor(244, 246, 249, 200)
        rest_lbl_col = QColor("#9da5b4" if dark else "#475467")

        work_rect = self.scene.addRect(
            14, 14, work_w, SCENE_H - 28,
            QPen(work_border, 1.3, Qt.PenStyle.DashLine),
            QBrush(work_fill),
        )
        work_rect.setZValue(0)
        work_lbl = self.scene.addSimpleText("⚡ 工作区（思考中 / 正在输出 / 独立复审）")
        work_lbl.setPos(24, 22)
        work_lbl.setBrush(QBrush(work_lbl_col))
        lbl_font = QFont("Microsoft YaHei UI", 9)
        lbl_font.setBold(True)
        work_lbl.setFont(lbl_font)
        work_lbl.setZValue(1)

        rest_rect = self.scene.addRect(
            rest_x, 14, rest_w, SCENE_H - 28,
            QPen(rest_border, 1.3, Qt.PenStyle.DashLine),
            QBrush(rest_fill),
        )
        rest_rect.setZValue(0)
        rest_lbl = self.scene.addSimpleText("☕ 待机 · 摸鱼角（待机 / 已交付）")
        rest_lbl.setPos(rest_x + 12, 22)
        rest_lbl.setBrush(QBrush(rest_lbl_col))
        rest_lbl.setFont(lbl_font)
        rest_lbl.setZValue(1)

        enabled = [a for a in self.actors if a["enabled"]]
        auto_slots = self._compute_slots(enabled)
        for actor in enabled:
            pos = self.pinned_pos.get(actor["id"]) or auto_slots.get(actor["id"], (36.0, 62.0))
            item = StationCardItem(actor, selected=(actor["id"] == self.selected_actor_id))
            item.setPos(pos[0], pos[1])
            item.clicked.connect(self._on_station_clicked)
            item.moved.connect(self._on_station_moved)
            self.scene.addItem(item)
            self.station_items[actor["id"]] = item

        self._redraw_links()

    def _redraw_links(self) -> None:
        for item in self.link_items:
            if item.scene() is self.scene:
                self.scene.removeItem(item)
        self.link_items.clear()

        for idx, turn in enumerate(self.turns):
            src = self.station_items.get(turn["from"])
            dst = self.station_items.get(turn["to"])
            if not src or not dst or src is dst:
                continue
            p1 = src.pos() + QPointF(CARD_W / 2, CARD_H / 2)
            p2 = dst.pos() + QPointF(CARD_W / 2, CARD_H / 2)
            ctrl = QPointF((p1.x() + p2.x()) / 2, min(p1.y(), p2.y()) - 38.0)

            path = QPainterPath(p1)
            path.quadTo(ctrl, p2)

            is_hot = idx == self.active_turn_idx
            color = QColor("#2b5fd9") if is_hot else QColor("#98a2b3")
            pen = QPen(color, 2.2 if is_hot else 1.4, Qt.PenStyle.DashLine if is_hot else Qt.PenStyle.SolidLine)
            link_item = self.scene.addPath(path, pen)
            link_item.setZValue(2)
            self.link_items.append(link_item)

            # Arrowhead near target
            angle = math.atan2(p2.y() - ctrl.y(), p2.x() - ctrl.x())
            tip = QPointF(p2.x() - 14 * math.cos(angle), p2.y() - 14 * math.sin(angle))
            arrow = QPolygonF([
                tip,
                QPointF(tip.x() - 8 * math.cos(angle - 0.45), tip.y() - 8 * math.sin(angle - 0.45)),
                QPointF(tip.x() - 8 * math.cos(angle + 0.45), tip.y() - 8 * math.sin(angle + 0.45)),
            ])
            arr_path = QPainterPath()
            arr_path.addPolygon(arrow)
            arr_item = self.scene.addPath(arr_path, QPen(color, 1), QBrush(color))
            arr_item.setZValue(2)
            self.link_items.append(arr_item)

    def _on_station_clicked(self, actor_id: str) -> None:
        self.selected_actor_id = actor_id
        for aid, item in self.station_items.items():
            item.set_selected_flag(aid == actor_id)
        self._render_audit()

    def _on_station_moved(self, actor_id: str, x: float, y: float) -> None:
        self.pinned_pos[actor_id] = (x, y)
        self._redraw_links()

    def _render_audit(self) -> None:
        actor = self._actor_by_id(self.selected_actor_id)
        self.audit_title.setText(f"{actor['name']} · {actor['role']}")
        self.audit_state_lbl.setText(STATE_LABELS.get(actor.get("state", "waiting"), "💤 待机"))

        reads = actor.get("context_reads") or ["暂无本轮上下文读取记录"]
        reads_html = "<br>".join(f"<code>{r}</code>" for r in reads[:6])

        route = actor.get("route")
        if route:
            chain = route.get("failover_attempts") or []
            if chain:
                failover_html = "<br>".join(
                    "#{attempt} · {entry_id} · {host}/{model} · {account_ref} · {outcome} · {failure_kind}: {reason}".format(
                        attempt=item.get("attempt", "?"), entry_id=item.get("entry_id", "未知"),
                        host=item.get("host", "未知"), model=item.get("model", "未知"),
                        account_ref=item.get("account_ref", "未知"), outcome=item.get("outcome", "未知"),
                        failure_kind=item.get("failure_kind", "未知"), reason=item.get("reason", "未提供"),
                    ) for item in chain[:10]
                )
            else:
                failover_html = "无转移 · 直接命中（未记录 failover_attempts）"
            route_html = (
                f"<p style='margin:6px 0 2px'><b>请求配置：</b><code>{self._config_text(route.get('requested_config'))}</code></p>"
                f"<p style='margin:2px 0'><b>实际应用：</b><code>{self._config_text(route.get('applied_config'))}</code></p>"
                f"<p style='margin:2px 0'><b>逻辑调用 / 尝试：</b>"
                f"<code>{route.get('logical_call_id') or '未知'} / #{route.get('attempt') or '?'}</code></p>"
                f"<p style='margin:2px 0'><b>转移原因链：</b><br>{failover_html}</p>"
            )
        else:
            route_html = ("<p style='margin:6px 0 2px'><b>路由对比：</b>最近调用未记录 requested/applied 配置"
                          "（由运行记录写入后显示；未知字段如实展示）</p>")

        self.audit_detail.setText(
            f"<div>{actor['summary']}</div>"
            f"<p style='margin:6px 0 2px'><b>当前型号：</b><code>{actor['model'] or '未提供（未知）'}</code></p>"
            f"{route_html}"
            f"<p style='margin:4px 0 2px'><b>读取审计：</b><br>{reads_html}</p>"
            f"<p style='margin:4px 0 2px'><b>原生计量：</b>{actor.get('ledger_summary', '暂无')}</p>"
            f"<p style='margin:4px 0 0'><b>独立验收结论：</b><b>{actor.get('verdict', '待核验')}</b></p>"
        )

    def _render_turns(self) -> None:
        self.turn_list.clear()
        self.turn_count_lbl.setText(f"{len(self.turns)} 条记录")
        if not self.turns:
            empty = QListWidgetItem("暂无跨模型交接记录（执行任务或阶段提交后将自动汇总）")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.turn_list.addItem(empty)
            return
        for t in self.turns:
            fa = self._actor_by_id(t["from"])["name"]
            ta = self._actor_by_id(t["to"])["name"]
            item = QListWidgetItem(f"{fa} → {ta} [{t['kind']}]\n{t['text']}")
            self.turn_list.addItem(item)

    def _on_turn_selected(self, row: int) -> None:
        if 0 <= row < len(self.turns):
            self.active_turn_idx = row
            self._on_station_clicked(self.turns[row]["to"])
            self._redraw_links()
