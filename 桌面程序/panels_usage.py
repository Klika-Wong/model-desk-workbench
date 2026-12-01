"""Native PySide6 Monthly Usage Calendar Heatmap Panel (connected directly to CallLedger)."""
from __future__ import annotations

import calendar
from datetime import date
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from call_ledger import CallLedger
from ledger_calendar import build_calendar


class UsageCalendarPanel(QWidget):
    """Clean 7-column monthly usage heatmap + on-demand daily hourly detail panel."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        today = date.today()
        self.year = today.year
        self.month = today.month
        self.selected_date: str | None = None
        self.day_map: dict[str, dict] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(14)

        # Month toolbar
        bar = QHBoxLayout()
        prev_btn = QPushButton("← 上一月")
        prev_btn.clicked.connect(lambda: self._shift_month(-1))
        cur_btn = QPushButton("本月")
        cur_btn.clicked.connect(self._jump_today)
        next_btn = QPushButton("下一月 →")
        next_btn.clicked.connect(lambda: self._shift_month(1))
        self.month_lbl = QLabel("")
        self.month_lbl.setObjectName("CardTitle")
        self.summary_lbl = QLabel("")
        self.summary_lbl.setObjectName("Muted")
        bar.addWidget(prev_btn)
        bar.addWidget(cur_btn)
        bar.addWidget(next_btn)
        bar.addSpacing(8)
        bar.addWidget(self.month_lbl)
        bar.addStretch()
        bar.addWidget(self.summary_lbl)
        lay.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left card: 7-column calendar grid
        cal_card = QFrame()
        cal_card.setObjectName("Card")
        cc_lay = QVBoxLayout(cal_card)
        cc_lay.setContentsMargins(14, 14, 14, 14)
        cc_lay.setSpacing(8)

        wd_row = QGridLayout()
        wd_row.setHorizontalSpacing(6)
        for i, wd in enumerate(("周一", "周二", "周三", "周四", "周五", "周六", "周日")):
            lbl = QLabel(wd)
            lbl.setObjectName("Muted")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            wd_row.addWidget(lbl, 0, i)
        cc_lay.addLayout(wd_row)

        self.grid_wrap = QWidget()
        self.grid = QGridLayout(self.grid_wrap)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        cc_lay.addWidget(self.grid_wrap, 1)

        legend = QLabel("图例：白色=无观测 · 灰=未知 · 浅蓝/中蓝/深蓝=实测用量递增（缺失≠0，不把额度换算为Token）")
        legend.setObjectName("Muted")
        cc_lay.addWidget(legend)
        splitter.addWidget(cal_card)

        # Right card: Selected date detail
        det_card = QFrame()
        det_card.setObjectName("Card")
        dc_lay = QVBoxLayout(det_card)
        dc_lay.setContentsMargins(16, 16, 16, 16)
        dc_lay.setSpacing(10)
        self.det_title = QLabel("选择日期查看明细")
        self.det_title.setObjectName("CardTitle")
        self.det_meta = QLabel("点击左侧日历中的任意一天，查看当天各模型实测 Token 与来源记录。")
        self.det_meta.setObjectName("Muted")
        self.det_meta.setWordWrap(True)
        self.det_list = QListWidget()
        dc_lay.addWidget(self.det_title)
        dc_lay.addWidget(self.det_meta)
        dc_lay.addWidget(self.det_list, 1)
        splitter.addWidget(det_card)

        splitter.setSizes([720, 320])
        lay.addWidget(splitter, 1)

    def _shift_month(self, delta: int) -> None:
        m = self.month + delta
        if m < 1:
            self.year -= 1
            self.month = 12
        elif m > 12:
            self.year += 1
            self.month = 1
        else:
            self.month = m
        self.refresh_all()

    def _jump_today(self) -> None:
        t = date.today()
        self.year, self.month = t.year, t.month
        self.refresh_all()

    def refresh_all(self) -> None:
        self.month_lbl.setText(f"{self.year}年{self.month:02d}月")
        _, last_day = calendar.monthrange(self.year, self.month)
        start_s = f"{self.year}-{self.month:02d}-01"
        end_s = f"{self.year}-{self.month:02d}-{last_day:02d}"

        self.day_map = {}
        total_calls = 0
        try:
            proj = self.project_getter()
            ledger = CallLedger(proj)
            with ledger.exchange.connect() as db:
                rows = db.execute("SELECT * FROM call_records ORDER BY recorded_at, id LIMIT 5000").fetchall()
            calls = []
            for r in rows:
                item = dict(r)
                for f in ("metadata", "result", "review"):
                    item[f] = json.loads(item[f]) if item.get(f) else None
                calls.append(item)
            total_calls = len(calls)
            cal_data = build_calendar(
                {"schema": 1, "project": proj, "calls": calls,
                 "granularity": "client_invocation", "coverage": "instrumented entries only"},
                start_s,
                end_s,
            )
            for d in cal_data.get("days") or []:
                self.day_map[d["date"]] = d
        except Exception:
            pass

        self.summary_lbl.setText(f"台账累计 {total_calls} 条记录 · 仅展示真实观测数据")
        self._render_grid(last_day)

    def _day_total_tokens(self, day_obj: dict) -> tuple[int | None, bool]:
        if not day_obj:
            return None, False
        entries = day_obj.get("entries") or []
        if not entries:
            return None, False
        total = 0
        has_actual = False
        for e in entries:
            val = e.get("value")
            if isinstance(val, (int, float)) and e.get("quality") == "actual":
                total += int(val)
                has_actual = True
        return (total if has_actual else None), True

    def _render_grid(self, last_day: int) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        first_wd, _ = calendar.monthrange(self.year, self.month)  # 0=Mon..6=Sun
        row, col = 0, first_wd
        for day_num in range(1, last_day + 1):
            ds = f"{self.year}-{self.month:02d}-{day_num:02d}"
            d_obj = self.day_map.get(ds)
            toks, has_any = self._day_total_tokens(d_obj)
            if toks is not None:
                val_txt = f"{toks:,}"
                level = "high" if toks >= 10000 else ("mid" if toks >= 1000 else "low")
            elif has_any:
                val_txt = "未知"
                level = "unknown"
            else:
                val_txt = "—"
                level = "none"

            btn = QPushButton(f"{day_num}\n{val_txt}")
            btn.setObjectName("CalCell")
            btn.setProperty("level", level)
            btn.setProperty("selected", "true" if ds == self.selected_date else "false")
            btn.clicked.connect(lambda _chk=False, d=ds: self._select_day(d))
            self.grid.addWidget(btn, row, col)
            col += 1
            if col == 7:
                col = 0
                row += 1

    def _select_day(self, ds: str) -> None:
        self.selected_date = ds
        _, last_day = calendar.monthrange(self.year, self.month)
        self._render_grid(last_day)
        self.det_title.setText(f"{ds} 明细")
        self.det_list.clear()
        d_obj = self.day_map.get(ds)
        entries = (d_obj or {}).get("entries") or []
        if not entries:
            self.det_meta.setText("该日期无观测记录（缺失不等于 0）。")
            return
        self.det_meta.setText(f"共 {len(entries)} 条分组观测记录：")
        for e in entries:
            model = e.get("model") or "未知模型"
            metric = e.get("metric") or "指标"
            val = e.get("value")
            qual = e.get("quality") or "unknown"
            self.det_list.addItem(f"{model} · {metric}: {val if val is not None else '未知'} ({qual})")
