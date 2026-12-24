"""Native PySide6 Monthly Usage Calendar Heatmap & Multi-Series Bezier Chart Panel."""
from __future__ import annotations

import calendar
from datetime import datetime
import json
import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from call_ledger import CallLedger
from ledger_calendar import ZONE, build_calendar
from styles import UsageLineChart

METRIC_LABELS = {
    "input_tokens": "输入 Token",
    "output_tokens": "输出 Token",
    "reasoning_tokens": "推理 Token",
    "cache_read_tokens": "缓存读取 Token",
    "cache_write_tokens": "缓存写入 Token",
    "requests": "请求数",
    "duration_ms": "耗时 (ms)",
}
QUALITY_LABELS = {"actual": "实测", "estimated": "估算", "unknown": "未知"}
REVIEW_LABELS = {
    "accepted": "独立验收通过",
    "rejected": "独立验收退回",
    "inconclusive": "独立验收待定",
}
GROUP_LABELS = {
    "codex": "Codex",
    "opencode": "OpenCode",
    "workbuddy": "WorkBuddy",
    "antigravity": "Antigravity",
    "antigravity-app": "Antigravity 原生应用",
}

MODEL_PALETTE = [
    "#39d98a",
    "#58a6ff",
    "#3fb6b2",
    "#a78bfa",
    "#f2cc60",
    "#fb7185",
    "#38bdf8",
    "#f97316",
    "#8b949e",
]
LINE_STYLES = ("solid", "dash", "dot")

# (label, is_workday_makeup)
CN_HOLIDAYS: dict[str, tuple[str, bool]] = {
    "2025-01-01": ("元旦", False),
    "2025-01-28": ("除夕", False),
    "2025-01-29": ("春节", False),
    "2025-04-04": ("清明", False),
    "2025-05-01": ("劳动节", False),
    "2025-05-31": ("端午", False),
    "2025-10-01": ("国庆", False),
    "2025-10-06": ("中秋", False),
    "2026-01-01": ("元旦", False),
    "2026-02-16": ("除夕", False),
    "2026-02-17": ("春节", False),
    "2026-04-05": ("清明", False),
    "2026-05-01": ("劳动节", False),
    "2026-06-19": ("端午", False),
    "2026-09-25": ("中秋", False),
    "2026-10-01": ("国庆", False),
    "2026-10-02": ("国庆", False),
    "2026-10-03": ("国庆", False),
    "2026-10-10": ("调休班", True),
    "2027-01-01": ("元旦", False),
}


def _is_dark_theme(widget: QWidget | None) -> bool:
    """Detect whether the active QSS or palette is dark."""
    app = QApplication.instance()
    if app is not None:
        qss = app.styleSheet() or ""
        if "#131519" in qss or "#1e2128" in qss:
            return True
    if widget is not None:
        win = widget.window()
        if win is not None:
            qss = win.styleSheet() or ""
            if "#131519" in qss or "#1e2128" in qss:
                return True
        return widget.palette().color(QPalette.ColorRole.Window).lightness() < 128
    return False


def _blend_color(fg_hex: str, bg_hex: str, bg_ratio: float) -> QColor:
    """Blend fg_hex toward bg_hex by bg_ratio in [0, 1]."""
    fg = QColor(fg_hex)
    bg = QColor(bg_hex)
    t = max(0.0, min(1.0, bg_ratio))
    r = round(fg.red() + (bg.red() - fg.red()) * t)
    g = round(fg.green() + (bg.green() - fg.green()) * t)
    b = round(fg.blue() + (bg.blue() - fg.blue()) * t)
    return QColor(r, g, b)


def _qt_pen_style(style_name: str) -> Qt.PenStyle:
    if style_name == "dash":
        return Qt.PenStyle.DashLine
    if style_name == "dot":
        return Qt.PenStyle.DotLine
    return Qt.PenStyle.SolidLine


def _short_host(agent: str) -> str:
    head = (agent or "").split(" · ")[0].strip()
    return GROUP_LABELS.get(head.casefold(), head or "未知执行端")


class CalendarDayCell(QPushButton):
    """Custom-painted calendar cell with holiday badge, stacked model gradient, and chip."""

    def __init__(self, day_num: int, date_str: str, parent=None):
        super().__init__(parent)
        self.day_num = day_num
        self.date_str = date_str
        self.badge_text = ""
        self.badge_is_work = False
        self.is_weekend = False
        self.is_today = False
        self.chip_text = "—"
        self.state = "none"  # "actual" | "zero" | "estimated" | "unknown" | "none"
        self.shares: list[tuple[str, float]] = []  # [(hex_color, fraction), ...]
        self.intensity: float = 0.0  # 0.0..1.0 GitHub-style concentration
        self._hovered = False
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def text(self) -> str:
        return f"{self.day_num}\n{self.chip_text}"

    def set_cell_data(
        self,
        *,
        badge_text: str,
        badge_is_work: bool,
        is_weekend: bool,
        is_today: bool,
        chip_text: str,
        state: str,
        shares: list[tuple[str, float]],
        intensity: float = 0.0,
    ) -> None:
        self.badge_text = badge_text
        self.badge_is_work = badge_is_work
        self.is_weekend = is_weekend
        self.is_today = is_today
        self.chip_text = chip_text
        self.state = state
        self.shares = shares
        self.intensity = max(0.0, min(1.0, float(intensity)))
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = _is_dark_theme(self)
        selected = str(self.property("selected") or "").lower() == "true"

        card_bg = "#1e2128" if dark else "#ffffff"
        blend_target = "#1e2128" if dark else "#f2f4f8"
        weekend_bg = "#21252e" if dark else "#edf0f5"
        weekend_line = "#313643" if dark else "#d5dbe5"
        unknown_bg = "#272b34" if dark else "#edeff3"
        line_col = "#2d313c" if dark else "#dfe3ea"
        hover_col = "#7aa2f7" if dark else "#8f98a8"
        brand_col = "#7aa2f7" if dark else "#2b5fd9"
        text_col = "#e6e9f0" if dark else "#1d2129"
        muted_col = "#9da5b4" if dark else "#5e6778"
        chip_bg = QColor(15, 18, 24, 200) if dark else QColor(255, 255, 255, 218)
        chip_fg = QColor("#f1f4f9" if dark else "#1d2129")

        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = 8.0

        # Background fill: GitHub-style intensity (more usage = deeper color) + smooth multi-model blend
        if self.state == "actual" and self.shares:
            # Quantize into 4 clear visual tiers like GitHub contribution squares
            if self.intensity >= 0.75:
                tier = 1.0
            elif self.intensity >= 0.45:
                tier = 0.70
            elif self.intensity >= 0.18:
                tier = 0.42
            else:
                tier = 0.20
            blend_ratio = max(0.14, 0.84 - tier * 0.64)
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            pos = 0.0
            active_shares = [(c, f) for c, f in self.shares if f > 0]
            for idx, (col_hex, frac) in enumerate(active_shares):
                c1 = _blend_color(col_hex, blend_target, blend_ratio)
                start = max(0.0, min(1.0, pos))
                pos += frac
                end = max(0.0, min(1.0, pos))
                grad.setColorAt(start, c1)
                if idx + 1 < len(active_shares) and end < 1.0:
                    c2 = _blend_color(active_shares[idx + 1][0], blend_target, blend_ratio)
                    mid = _blend_color(c1.name(), c2.name(), 0.5)
                    grad.setColorAt(max(start, end - 0.10), c1)
                    grad.setColorAt(end, mid)
                    grad.setColorAt(min(1.0, end + 0.10), c2)
                else:
                    grad.setColorAt(1.0, c1)
            painter.setBrush(QBrush(grad))
        elif self.state in ("estimated", "unknown"):
            painter.setBrush(QColor(unknown_bg))
        elif self.is_weekend:
            painter.setBrush(QColor(weekend_bg))
        else:
            painter.setBrush(QColor(card_bg))

        # Border
        if selected:
            pen = QPen(QColor(brand_col), 2.0)
        elif self.state == "zero":
            pen = QPen(QColor("#6e7687" if dark else "#8f98a8"), 1.2, Qt.PenStyle.DashLine)
        elif self._hovered:
            pen = QPen(QColor(hover_col), 1.3)
        elif self.is_weekend:
            pen = QPen(QColor(weekend_line), 1.0)
        else:
            pen = QPen(QColor(line_col), 1.0)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, radius, radius)

        # Diagonal hatch overlay for estimated-only days
        if self.state == "estimated":
            clip_path = QPainterPath()
            clip_path.addRoundedRect(rect, radius, radius)
            painter.save()
            painter.setClipPath(clip_path)
            hatch_pen = QPen(QColor(127, 139, 154, 40), 1.5)
            painter.setPen(hatch_pen)
            step = 8.0
            h = rect.height()
            x = rect.left() - h
            while x < rect.right() + h:
                painter.drawLine(QPointF(x, rect.bottom()), QPointF(x + h, rect.top()))
                x += step
            painter.restore()

        # Top row: day number (left) + weekend/holiday badge (right)
        pad_x = 7.0
        pad_y = 5.0
        day_font = QFont(self.font())
        day_font.setPixelSize(12)
        day_font.setWeight(QFont.Weight.Bold)
        painter.setFont(day_font)
        painter.setPen(QColor(muted_col if self.state in ("estimated", "unknown") else text_col))
        day_rect = QRectF(rect.left() + pad_x, rect.top() + pad_y, 24.0, 16.0)
        painter.drawText(day_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(self.day_num))

        if self.is_today:
            fm = painter.fontMetrics()
            dw = fm.horizontalAdvance(str(self.day_num))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(brand_col))
            painter.drawRoundedRect(QRectF(day_rect.left(), day_rect.bottom() + 1.0, max(10.0, dw), 2.5), 1.2, 1.2)

        if self.badge_text:
            badge_font = QFont(self.font())
            badge_font.setPixelSize(10)
            badge_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(badge_font)
            bfm = painter.fontMetrics()
            bw = min(rect.width() - 34.0, bfm.horizontalAdvance(self.badge_text) + 8.0)
            if bw > 14.0:
                brect = QRectF(rect.right() - pad_x - bw, rect.top() + pad_y, bw, 15.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(chip_bg)
                painter.drawRoundedRect(brect, 4.0, 4.0)
                if self.badge_is_work:
                    bcol = "#9da5b4" if dark else "#475467"
                elif self.badge_text == "周末":
                    bcol = "#9da5b4" if dark else "#5e6778"
                else:
                    bcol = "#f5c451" if dark else "#d97706"
                painter.setPen(QColor(bcol))
                elided = bfm.elidedText(self.badge_text, Qt.TextElideMode.ElideRight, int(bw - 4))
                painter.drawText(brect, Qt.AlignmentFlag.AlignCenter, elided)

        # Bottom-right chip
        if self.chip_text:
            chip_font = QFont(self.font())
            chip_font.setPixelSize(10)
            chip_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(chip_font)
            cfm = painter.fontMetrics()
            cw = min(rect.width() - pad_x * 2, cfm.horizontalAdvance(self.chip_text) + 10.0)
            crect = QRectF(rect.right() - pad_x - cw, rect.bottom() - pad_y - 16.0, cw, 16.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(chip_bg)
            painter.drawRoundedRect(crect, 5.0, 5.0)
            painter.setPen(chip_fg if self.state != "none" else QColor(muted_col))
            elided_chip = cfm.elidedText(self.chip_text, Qt.TextElideMode.ElideRight, int(cw - 4))
            painter.drawText(crect, Qt.AlignmentFlag.AlignCenter, elided_chip)


class HourlyUsageChart(UsageLineChart):
    """24-hour multi-series smooth Catmull-Rom Bezier chart with 8px stroker hit-testing."""

    hourSelected = Signal(int)
    seriesDoubleClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.multi_series: list[dict] = []
        self.metric_label = ""
        self.selected_hour: int | None = None
        self.hovered_series_idx: int | None = None
        self._hit_items: list[tuple[int, QPainterPath, list[QPointF]]] = []
        self._plot_area = QRectF()
        self.setMouseTracking(True)
        self.setMinimumHeight(255)

    def set_series(self, series, title):
        """Legacy 1-series compatibility adapter."""
        self.series = list(series)
        self.title = title
        self.multi_series = []
        self.hovered_series_idx = None
        if self.series:
            hours = {}
            for idx, (label, val) in enumerate(self.series[:24]):
                if val is not None:
                    hours[idx] = {"value": val, "quality": "actual", "observations": []}
            self.multi_series = [{
                "group": ("default", "default"),
                "label": title or "用量",
                "color": "#3366cc",
                "style": "solid",
                "hours": hours,
            }]
        self.update()

    def set_hourly_series(
        self,
        series_list: list[dict],
        title: str = "",
        metric_label: str = "",
        selected_date: str | None = None,
    ) -> None:
        self.multi_series = list(series_list)
        self.title = title
        self.metric_label = metric_label
        if selected_date is not None:
            self.selected_date = selected_date
        self.hovered_series_idx = None
        self.update()

    def set_selected_hour(self, hour: int | None) -> None:
        self.selected_hour = hour
        self.update()

    @staticmethod
    def _catmull_rom_path(pts: list[QPointF], top: float, bottom: float) -> QPainterPath:
        path = QPainterPath()
        if not pts:
            return path
        path.moveTo(pts[0])
        if len(pts) == 1:
            return path
        if len(pts) == 2:
            path.lineTo(pts[1])
            return path
        for i in range(len(pts) - 1):
            p0 = pts[i - 1] if i > 0 else pts[i]
            p1 = pts[i]
            p2 = pts[i + 1]
            p3 = pts[i + 2] if i + 2 < len(pts) else p2
            c1x = p1.x() + (p2.x() - p0.x()) / 6.0
            c1y = max(top, min(bottom, p1.y() + (p2.y() - p0.y()) / 6.0))
            c2x = p2.x() - (p3.x() - p1.x()) / 6.0
            c2y = max(top, min(bottom, p2.y() - (p3.y() - p1.y()) / 6.0))
            path.cubicTo(QPointF(c1x, c1y), QPointF(c2x, c2y), p2)
        return path

    def _hit_test(self, pos: QPointF) -> int | None:
        for idx, hit_path, pts in reversed(self._hit_items):
            if not hit_path.isEmpty() and hit_path.contains(pos):
                return idx
            for pt in pts:
                if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= 7.0:
                    return idx
        return None

    def _hour_at_x(self, x: float) -> int | None:
        area = self._plot_area
        if area.width() <= 0 or not (area.left() - 12 <= x <= area.right() + 12):
            return None
        ratio = max(0.0, min(1.0, (x - area.left()) / area.width()))
        return int(round(ratio * 23))

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        hit = self._hit_test(pos)
        if hit != self.hovered_series_idx:
            self.hovered_series_idx = hit
            self.update()

        hour = self._hour_at_x(pos.x())
        if hour is not None and self._plot_area.top() - 8 <= pos.y() <= self._plot_area.bottom() + 8:
            lines = []
            for idx, ser in enumerate(self.multi_series):
                rec = ser["hours"].get(hour)
                if rec is None:
                    continue
                val = rec.get("value")
                qual = QUALITY_LABELS.get(rec.get("quality", "unknown"), "未知")
                val_txt = f"{val:,}" if val is not None else "未知"
                prefix = "▶ " if idx == hit else "• "
                lines.append(f"{prefix}{ser['label']}：{val_txt}（{qual}）")
            if lines:
                tip = f"{hour:02d}:00\n" + "\n".join(lines)
                QToolTip.showText(event.globalPosition().toPoint(), tip, self)
            else:
                QToolTip.hideText()
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self.hovered_series_idx is not None:
            self.hovered_series_idx = None
            self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._plot_area.contains(pos):
                hour = self._hour_at_x(pos.x())
                if hour is not None:
                    self.selected_hour = hour
                    self.update()
                    self.hourSelected.emit(hour)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        hit = self._hit_test(event.position())
        if hit is not None:
            self.seriesDoubleClicked.emit(hit)
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = _is_dark_theme(self)

        title_col = QColor("#e6e9f0" if dark else "#1d2129")
        grid_col = QColor("#2d313c" if dark else "#e4e7ec")
        axis_col = QColor("#6e7687" if dark else "#8f98a8")
        card_col = QColor("#1e2128" if dark else "#ffffff")
        brand_col = QColor("#7aa2f7" if dark else "#2b5fd9")

        area = QRectF(self.rect()).adjusted(62.0, 34.0, -20.0, -30.0)
        self._plot_area = area
        self._hit_items = []

        tfont = QFont(self.font())
        tfont.setPixelSize(12)
        tfont.setWeight(QFont.Weight.DemiBold)
        painter.setFont(tfont)
        painter.setPen(title_col)
        painter.drawText(QRectF(14.0, 6.0, self.width() - 28.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title)

        all_vals = [
            rec["value"]
            for ser in self.multi_series
            for rec in ser.get("hours", {}).values()
            if rec.get("value") is not None
        ]
        if not all_vals:
            painter.setPen(axis_col)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "当日选中型号暂无实测或估算记录（缺失不等于 0）")
            return

        max_val = max(1, max(all_vals))
        afont = QFont(self.font())
        afont.setPixelSize(11)
        painter.setFont(afont)

        # Horizontal grid & Y labels
        for step in range(5):
            y = area.top() + area.height() * step / 4.0
            painter.setPen(QPen(grid_col, 1.0))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            label = f"{max_val * (4 - step) / 4:,.0f}"
            painter.setPen(axis_col)
            painter.drawText(QRectF(0.0, y - 9.0, area.left() - 8.0, 18.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)

        def x_for(h: int) -> float:
            return area.left() + area.width() * h / 23.0

        def y_for(v: float) -> float:
            return area.bottom() - area.height() * max(0.0, v) / max_val

        # X labels (00:00 .. 22:00)
        painter.setPen(axis_col)
        for h in range(0, 24, 2):
            x = x_for(h)
            painter.drawText(QRectF(x - 22.0, area.bottom() + 6.0, 44.0, 18.0), Qt.AlignmentFlag.AlignCenter, f"{h}:00")

        # Selected hour guide line
        if self.selected_hour is not None and 0 <= self.selected_hour <= 23:
            sx = x_for(self.selected_hour)
            painter.setPen(QPen(brand_col, 1.0, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(sx, area.top()), QPointF(sx, area.bottom()))

        stroker = QPainterPathStroker()
        stroker.setWidth(8.0)

        for idx, ser in enumerate(self.multi_series):
            color = QColor(ser.get("color", "#3366cc"))
            dimmed = self.hovered_series_idx is not None and self.hovered_series_idx != idx
            hot = self.hovered_series_idx == idx
            alpha = 36 if dimmed else 242
            draw_col = QColor(color.red(), color.green(), color.blue(), alpha)

            hours = ser.get("hours", {})
            full_path = QPainterPath()
            all_pts: list[QPointF] = []
            seg: list[QPointF] = []

            def flush_segment() -> None:
                if not seg:
                    return
                if len(seg) >= 2:
                    sub = self._catmull_rom_path(seg, area.top(), area.bottom())
                    full_path.addPath(sub)
                all_pts.extend(seg)
                seg.clear()

            for h in range(24):
                rec = hours.get(h)
                if rec is None or rec.get("value") is None:
                    flush_segment()
                else:
                    seg.append(QPointF(x_for(h), y_for(rec["value"])))
            flush_segment()

            if not full_path.isEmpty():
                pen_width = 3.2 if hot else 2.2
                pen = QPen(draw_col, pen_width, _qt_pen_style(ser.get("style", "solid")))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(full_path)

            hit_path = stroker.createStroke(full_path) if not full_path.isEmpty() else QPainterPath()
            self._hit_items.append((idx, hit_path, all_pts))

            # Point markers
            for h in range(24):
                rec = hours.get(h)
                if rec is None:
                    continue
                val = rec.get("value")
                qual = rec.get("quality", "unknown")
                px = x_for(h)
                if val is not None:
                    py = y_for(val)
                    r = 5.0 if (h == self.selected_hour or hot) else 3.2
                    if qual == "estimated":
                        painter.setBrush(card_col)
                        painter.setPen(QPen(draw_col, 1.5, Qt.PenStyle.DotLine))
                    else:
                        painter.setBrush(draw_col)
                        painter.setPen(QPen(card_col, 1.4))
                    painter.drawEllipse(QPointF(px, py), r, r)
                else:
                    faint_col = QColor(axis_col.red(), axis_col.green(), axis_col.blue(), alpha)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(faint_col, 1.2, Qt.PenStyle.DotLine))
                    painter.drawEllipse(QPointF(px, area.bottom()), 3.2, 3.2)


class UsageCalendarPanel(QWidget):
    """7-column monthly usage heatmap + 24h smooth multi-series chart + ledger sub-tab."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        today = datetime.now(ZONE).date()
        self.year = today.year
        self.month = today.month
        self.selected_date: str | None = None
        self.day_map: dict[str, dict] = {}
        self.raw_calls: list[dict] = []
        self.groups: list[dict] = []
        self.selected_groups: set[tuple[str, str]] = set()
        self._group_styles: dict[tuple[str, str], tuple[str, str]] = {}
        self._chart_series: list[dict] = []
        self._sub_mode = "hours"  # "hours" | "ledger"
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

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
        self.summary_lbl.setWordWrap(True)
        bar.addWidget(prev_btn)
        bar.addWidget(cur_btn)
        bar.addWidget(next_btn)
        bar.addSpacing(8)
        bar.addWidget(self.month_lbl)
        bar.addStretch()
        lay.addLayout(bar)

        # Filters row
        filters = QHBoxLayout()
        filters.setSpacing(10)
        self.group_cb = QComboBox()
        self.group_cb.setAccessibleName("执行端与型号")
        self.metric_cb = QComboBox()
        self.metric_cb.setAccessibleName("统计指标")

        self.model_dropdown_btn = QPushButton("选择执行端与型号 ▼")
        self.model_dropdown_btn.setMinimumWidth(230)
        self.model_dropdown_btn.clicked.connect(self._toggle_model_popover)
        self._build_model_popover()

        filters.addWidget(QLabel("执行端 / 型号"))
        filters.addWidget(self.model_dropdown_btn)
        filters.addSpacing(8)
        filters.addWidget(QLabel("查看"))
        self.metric_strip = QHBoxLayout()
        self.metric_strip.setSpacing(6)
        filters.addLayout(self.metric_strip, 1)
        filters.addWidget(self.group_cb)
        filters.addWidget(self.metric_cb)
        self.group_cb.hide()
        self.metric_cb.hide()
        lay.addLayout(filters)
        lay.addWidget(self.summary_lbl)

        self.group_cb.currentIndexChanged.connect(self._on_group_cb_changed)
        self.metric_cb.currentIndexChanged.connect(self._render_selection)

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

        self.cal_legend_lbl = QLabel("— 无观测   ·   0 实测为零   ·   * 含估算或未知   ·   垂直渐变按各型号实测占比混合")
        self.cal_legend_lbl.setObjectName("Muted")
        self.cal_legend_lbl.setWordWrap(True)
        cc_lay.addWidget(self.cal_legend_lbl)
        splitter.addWidget(cal_card)

        # Right card: Selected date 24h chart & detail sub-tabs
        det_card = QFrame()
        det_card.setObjectName("Card")
        dc_lay = QVBoxLayout(det_card)
        dc_lay.setContentsMargins(14, 14, 14, 14)
        dc_lay.setSpacing(8)

        self.det_title = QLabel("选择日期查看明细")
        self.det_title.setObjectName("CardTitle")
        self.det_meta = QLabel("选择一天查看当前选中型号的 24 小时分时用量与调用台账。")
        self.det_meta.setObjectName("Muted")
        self.det_meta.setWordWrap(True)

        self.chart = HourlyUsageChart()
        self.chart.hourSelected.connect(self._on_chart_hour_selected)
        self.chart.seriesDoubleClicked.connect(self._open_series_modal)

        self.model_legend_lbl = QLabel("")
        self.model_legend_lbl.setObjectName("Muted")
        self.model_legend_lbl.setWordWrap(True)

        # Sub-tab toggle below chart
        sub_row = QHBoxLayout()
        sub_row.setSpacing(6)
        self.sub_tab_group = QButtonGroup(self)
        self.sub_tab_group.setExclusive(True)
        self.btn_sub_hours = QPushButton("逐时汇总")
        self.btn_sub_hours.setCheckable(True)
        self.btn_sub_hours.setChecked(True)
        self.btn_sub_hours.setObjectName("SegBtn")
        self.btn_sub_ledger = QPushButton("当日调用台账（原生计数与独立验收分离）")
        self.btn_sub_ledger.setCheckable(True)
        self.btn_sub_ledger.setObjectName("SegBtn")
        self.sub_tab_group.addButton(self.btn_sub_hours, 0)
        self.sub_tab_group.addButton(self.btn_sub_ledger, 1)
        self.btn_sub_hours.clicked.connect(lambda: self._set_sub_mode("hours"))
        self.btn_sub_ledger.clicked.connect(lambda: self._set_sub_mode("ledger"))
        sub_row.addWidget(self.btn_sub_hours)
        sub_row.addWidget(self.btn_sub_ledger)
        sub_row.addStretch()

        self.det_list = QListWidget()
        dc_lay.addWidget(self.det_title)
        dc_lay.addWidget(self.det_meta)
        dc_lay.addWidget(self.chart, 1)
        dc_lay.addWidget(self.model_legend_lbl)
        dc_lay.addLayout(sub_row)
        dc_lay.addWidget(self.det_list, 1)
        splitter.addWidget(det_card)

        splitter.setSizes([660, 400])
        lay.addWidget(splitter, 1)

    def _build_model_popover(self) -> None:
        self.model_popover = QFrame(self, Qt.WindowType.Popup)
        self.model_popover.setObjectName("Card")
        self.model_popover.setMinimumWidth(560)
        pop_lay = QVBoxLayout(self.model_popover)
        pop_lay.setContentsMargins(12, 12, 12, 12)
        pop_lay.setSpacing(8)

        head = QHBoxLayout()
        head_lbl = QLabel("选择执行端与型号（至少保留 1 个）")
        head_lbl.setObjectName("CardTitle")
        all_btn = QPushButton("全选")
        all_btn.clicked.connect(self._select_all_groups)
        head.addWidget(head_lbl)
        head.addStretch()
        head.addWidget(all_btn)
        pop_lay.addLayout(head)

        self.model_grid = QGridLayout()
        self.model_grid.setSpacing(6)
        pop_lay.addLayout(self.model_grid)

        foot = QHBoxLayout()
        hint = QLabel("颜色与线型（实线/虚线/点线）在图表中固定对应各型号")
        hint.setObjectName("Muted")
        done_btn = QPushButton("完成")
        done_btn.setObjectName("PrimaryBtn")
        done_btn.clicked.connect(self.model_popover.hide)
        foot.addWidget(hint, 1)
        foot.addWidget(done_btn)
        pop_lay.addLayout(foot)

    def _toggle_model_popover(self) -> None:
        if self.model_popover.isVisible():
            self.model_popover.hide()
            return
        pos = self.model_dropdown_btn.mapToGlobal(self.model_dropdown_btn.rect().bottomLeft())
        self.model_popover.move(pos.x(), pos.y() + 4)
        self.model_popover.show()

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
        t = datetime.now(ZONE).date()
        self.year, self.month = t.year, t.month
        self.refresh_all()

    def _style_for_group(self, group_key: tuple[str, str], index: int) -> tuple[str, str]:
        if group_key not in self._group_styles:
            color = MODEL_PALETTE[index % len(MODEL_PALETTE)]
            line_style = LINE_STYLES[index % len(LINE_STYLES)]
            self._group_styles[group_key] = (color, line_style)
        return self._group_styles[group_key]

    def refresh_all(self) -> None:
        self.month_lbl.setText(f"{self.year}年{self.month:02d}月")
        _, last_day = calendar.monthrange(self.year, self.month)
        start_s = f"{self.year}-{self.month:02d}-01"
        end_s = f"{self.year}-{self.month:02d}-{last_day:02d}"

        self.day_map = {}
        self.raw_calls = []
        groups = []
        group_before = self.group_cb.currentData()
        try:
            proj = self.project_getter()
            ledger = CallLedger(proj)
            with ledger.exchange.connect() as db:
                rows = db.execute("SELECT * FROM call_records ORDER BY recorded_at DESC, id DESC LIMIT 5000").fetchall()
                record_count = db.execute("SELECT COUNT(*) FROM call_records").fetchone()[0]
            calls = []
            for r in rows:
                item = dict(r)
                for f in ("metadata", "result", "review"):
                    item[f] = json.loads(item[f]) if item.get(f) else None
                calls.append(item)
            self.raw_calls = calls
            cal_data = build_calendar(
                {
                    "schema": 1,
                    "project": proj,
                    "calls": calls,
                    "granularity": "client_invocation",
                    "coverage": "instrumented entries only",
                },
                start_s,
                end_s,
            )
            for d in cal_data.get("days") or []:
                self.day_map[d["date"]] = d
            groups = cal_data["groups"]
            summary = f"台账 {record_count:,} 条 · 新加坡时间"
            if record_count > len(calls):
                summary += f" · 日历覆盖最近 {len(calls):,} 条"
            if not groups:
                summary += " · 本月无可定位的观测"
        except Exception as exc:
            summary = f"读取用量失败（{type(exc).__name__}）"

        self.groups = groups
        for idx, g in enumerate(groups):
            self._style_for_group((g["model"], g["agent"]), idx)

        available_keys = {(g["model"], g["agent"]) for g in groups}
        self.selected_groups = self.selected_groups & available_keys
        if not self.selected_groups and groups:
            self.selected_groups = {(g["model"], g["agent"]) for g in groups}

        self.summary_lbl.setText(summary)
        self.group_cb.blockSignals(True)
        self.group_cb.clear()
        for group in groups:
            self.group_cb.addItem(f"{group['model']} · {group['agent']}", (group["model"], group["agent"]))
        match = self.group_cb.findData(group_before)
        if match >= 0:
            self.group_cb.setCurrentIndex(match)
        self.group_cb.blockSignals(False)

        self._render_model_popover()
        self._refresh_metrics()

    def _on_group_cb_changed(self) -> None:
        key = self.group_cb.currentData()
        if key is not None:
            self.selected_groups = {key}
            self._render_model_popover()
        self._refresh_metrics()

    def _select_all_groups(self) -> None:
        if not self.groups:
            return
        self.selected_groups = {(g["model"], g["agent"]) for g in self.groups}
        self._render_model_popover()
        self._refresh_metrics()

    def _toggle_group_key(self, key: tuple[str, str], checked: bool) -> None:
        if not checked and len(self.selected_groups) <= 1:
            self._render_model_popover()
            return
        if checked:
            self.selected_groups.add(key)
        else:
            self.selected_groups.discard(key)
        self._render_model_popover()
        self._refresh_metrics()

    def _render_model_popover(self) -> None:
        while self.model_grid.count():
            item = self.model_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        total = len(self.groups)
        selected_count = len(self.selected_groups)
        if total == 0:
            self.model_dropdown_btn.setText("暂无可用型号")
            self.model_grid.addWidget(QLabel("本月无可定位的执行端与型号"), 0, 0)
            return

        self.model_dropdown_btn.setText(f"已选 {selected_count} / {total} 个型号 ▼")
        for idx, g in enumerate(self.groups):
            key = (g["model"], g["agent"])
            color, lstyle = self._style_for_group(key, idx)
            host = _short_host(g["agent"])
            style_cn = {"solid": "实线", "dash": "虚线", "dot": "点线"}[lstyle]
            cb = QCheckBox(f"● {host} · {g['model']} ({style_cn})")
            cb.setChecked(key in self.selected_groups)
            cb.setEnabled(not (key in self.selected_groups and selected_count <= 1))
            cb.setStyleSheet(f"QCheckBox {{ color: {color}; font-weight: 600; padding: 4px; }}")
            cb.setToolTip(g.get("source_detail") or g["agent"])
            cb.toggled.connect(lambda chk, k=key: self._toggle_group_key(k, chk))
            self.model_grid.addWidget(cb, idx // 3, idx % 3)

    def _render_metric_buttons(self) -> None:
        while self.metric_strip.count():
            item = self.metric_strip.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for index in range(self.metric_cb.count()):
            button = QPushButton(self.metric_cb.itemText(index))
            button.setCheckable(True)
            button.setObjectName("UsageMetricCard")
            button.setChecked(index == self.metric_cb.currentIndex())
            button.clicked.connect(lambda _checked=False, row=index: self.metric_cb.setCurrentIndex(row))
            self.metric_strip.addWidget(button)

    def _active_groups(self) -> list[tuple[str, str]]:
        if self.selected_groups:
            return [
                (g["model"], g["agent"])
                for g in self.groups
                if (g["model"], g["agent"]) in self.selected_groups
            ]
        cur = self.group_cb.currentData()
        return [cur] if cur else []

    def _entries(self, day: dict | None, metric: str | None = None) -> list[dict]:
        active = set(self._active_groups())
        if not active:
            return []
        return [
            row
            for row in (day or {}).get("hours", [])
            if (row["model"], row["agent"]) in active and (metric is None or row["metric"] == metric)
        ]

    def _refresh_metrics(self) -> None:
        before = self.metric_cb.currentData()
        metrics = {row["metric"] for day in self.day_map.values() for row in self._entries(day)}
        self.metric_cb.blockSignals(True)
        self.metric_cb.clear()
        for metric in sorted(metrics, key=lambda m: (m != "output_tokens", m)):
            self.metric_cb.addItem(METRIC_LABELS.get(metric, metric), metric)
        match = self.metric_cb.findData(before)
        if match >= 0:
            self.metric_cb.setCurrentIndex(match)
        self.metric_cb.blockSignals(False)
        self._render_metric_buttons()
        self._render_selection()

    def _render_selection(self) -> None:
        _, last_day = calendar.monthrange(self.year, self.month)
        if self.selected_date not in self.day_map:
            self.selected_date = None
        self._render_grid(last_day)
        self._show_day_detail()

    def _render_grid(self, last_day: int) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        today_str = datetime.now(ZONE).date().isoformat()
        metric = self.metric_cb.currentData()
        metric_name = self.metric_cb.currentText()
        active_groups = self._active_groups()

        first_wd, _ = calendar.monthrange(self.year, self.month)  # 0=Mon..6=Sun
        day_totals: dict[int, float] = {}
        for day_num in range(1, last_day + 1):
            ds = f"{self.year}-{self.month:02d}-{day_num:02d}"
            ents = self._entries(self.day_map.get(ds), metric)
            day_totals[day_num] = sum(e["value"] for e in ents if e["quality"] == "actual" and e["value"] is not None)
        max_actual = max(day_totals.values() or [1.0]) or 1.0

        row, col = 0, first_wd
        for day_num in range(1, last_day + 1):
            ds = f"{self.year}-{self.month:02d}-{day_num:02d}"
            d_obj = self.day_map.get(ds)
            entries = self._entries(d_obj, metric)

            actual_entries = [e for e in entries if e["quality"] == "actual" and e["value"] is not None]
            estimated_entries = [e for e in entries if e["quality"] == "estimated" and e["value"] is not None]
            has_unknown = any(e["quality"] == "unknown" or e["value"] is None for e in entries)

            actual_total = sum(e["value"] for e in actual_entries)
            shares: list[tuple[str, float]] = []
            if actual_entries and actual_total > 0:
                for g_idx, g_key in enumerate(active_groups):
                    g_val = sum(
                        e["value"]
                        for e in actual_entries
                        if (e["model"], e["agent"]) == g_key
                    )
                    if g_val > 0:
                        color, _ = self._style_for_group(g_key, g_idx)
                        shares.append((color, g_val / actual_total))

            if actual_entries:
                chip_txt = f"{actual_total:,}" + ("*" if (estimated_entries or has_unknown) else "")
                state = "actual" if actual_total > 0 else "zero"
                level = "high" if actual_total >= 10000 else ("mid" if actual_total >= 1000 else "low")
            elif estimated_entries:
                chip_txt = "估算*"
                state = "estimated"
                level = "unknown"
            elif entries:
                chip_txt = "未知"
                state = "unknown"
                level = "unknown"
            else:
                chip_txt = "—"
                state = "none"
                level = "none"

            is_weekend = col >= 5
            fest = CN_HOLIDAYS.get(ds)
            if fest:
                badge_txt, badge_work = fest
            elif is_weekend:
                badge_txt, badge_work = "周末", False
            else:
                badge_txt, badge_work = "", False

            cell = CalendarDayCell(day_num, ds)
            cell.setObjectName("CalCell")
            cell.setProperty("level", level)
            cell.setProperty("selected", "true" if ds == self.selected_date else "false")
            cell.setAccessibleName(f"{ds} {metric_name} {chip_txt}")
            cell.set_cell_data(
                badge_text=badge_txt,
                badge_is_work=badge_work,
                is_weekend=is_weekend,
                is_today=(ds == today_str),
                chip_text=chip_txt,
                state=state,
                shares=shares,
                intensity=(actual_total / max_actual) if actual_total > 0 else 0.0,
            )
            status_desc = (
                "实测为 0" if state == "zero"
                else f"实测合计 {actual_total:,}" if state == "actual"
                else "仅含估算（不混入实测）" if state == "estimated"
                else "未知（不等于 0）" if state == "unknown"
                else "无观测（缺失 ≠ 0）"
            )
            cell.setToolTip(f"{ds}{(' · ' + badge_txt) if badge_txt else ''}\n{metric_name or '指标'}：{status_desc}")
            cell.clicked.connect(lambda _chk=False, d=ds: self._select_day(d))
            self.grid.addWidget(cell, row, col)
            col += 1
            if col == 7:
                col = 0
                row += 1

    def _select_day(self, ds: str) -> None:
        self.selected_date = ds
        self.chart.set_selected_hour(None)
        for index in range(self.grid.count()):
            button = self.grid.itemAt(index).widget()
            if button is None:
                continue
            button.setProperty("selected", "true" if button.accessibleName().startswith(ds + " ") else "false")
            button.style().unpolish(button)
            button.style().polish(button)
        self._show_day_detail()

    def _set_sub_mode(self, mode: str) -> None:
        self._sub_mode = mode
        self._populate_detail_list()

    def _on_chart_hour_selected(self, hour: int) -> None:
        if self._sub_mode != "hours":
            return
        prefix = f"{hour:02d}:00"
        for idx in range(self.det_list.count()):
            item = self.det_list.item(idx)
            if item.text().startswith(prefix):
                self.det_list.setCurrentRow(idx)
                self.det_list.scrollToItem(item)
                break

    def _open_series_modal(self, series_idx: int) -> None:
        if not (0 <= series_idx < len(self._chart_series)):
            return
        ser = self._chart_series[series_idx]
        ds = self.selected_date or "未选择日期"
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{ser['label']} · {ds} 逐时明细")
        dlg.resize(460, 380)
        vlay = QVBoxLayout(dlg)

        hours = ser.get("hours", {})
        actual_vals = [r["value"] for r in hours.values() if r.get("quality") == "actual" and r.get("value") is not None]
        est_cnt = sum(1 for r in hours.values() if r.get("quality") == "estimated")
        unk_cnt = sum(1 for r in hours.values() if r.get("quality") == "unknown" or r.get("value") is None)
        summary = f"{ds} · {self.metric_cb.currentText()} · 实测合计 {sum(actual_vals):,}"
        if est_cnt:
            summary += f" · 估算 {est_cnt} 条"
        if unk_cnt:
            summary += f" · 未知 {unk_cnt} 条"
        info = QLabel(summary)
        info.setWordWrap(True)
        vlay.addWidget(info)

        lst = QListWidget()
        for h in sorted(hours):
            rec = hours[h]
            val = rec.get("value")
            qual = QUALITY_LABELS.get(rec.get("quality", "unknown"), "未知")
            item = QListWidgetItem(f"{h:02d}:00  ·  {val:,}" if val is not None else f"{h:02d}:00  ·  未知")
            item.setText(f"{item.text()}  [{qual}]")
            obs_tip = "\n".join(o.get("detail", "") for o in rec.get("observations", []))
            if obs_tip:
                item.setToolTip(obs_tip)
            lst.addItem(item)
        if lst.count() == 0:
            lst.addItem("该型号当日无观测记录（缺失不等于 0）")
        vlay.addWidget(lst, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(dlg.reject)
        btns.accepted.connect(dlg.accept)
        vlay.addWidget(btns)
        dlg.exec()

    def _build_chart_series_for_day(self, ds: str | None) -> list[dict]:
        metric = self.metric_cb.currentData()
        active_groups = self._active_groups()
        d_obj = self.day_map.get(ds) if ds else None
        entries = self._entries(d_obj, metric) if d_obj else []
        out = []
        for idx, g_key in enumerate(active_groups):
            color, lstyle = self._style_for_group(g_key, idx)
            hours_map: dict[int, dict] = {}
            for e in entries:
                if (e["model"], e["agent"]) != g_key:
                    continue
                h = e["hour"]
                val = e.get("value")
                qual = e.get("quality", "unknown")
                if h not in hours_map:
                    hours_map[h] = {
                        "value": val,
                        "quality": qual,
                        "observations": list(e.get("observations", [])),
                    }
                else:
                    prev = hours_map[h]
                    prev["observations"].extend(e.get("observations", []))
                    if prev["quality"] == "actual" and qual == "actual" and prev["value"] is not None and val is not None:
                        prev["value"] += val
                    elif val is not None and prev["value"] is None:
                        prev["value"] = val
                        prev["quality"] = qual
            out.append({
                "group": g_key,
                "label": f"{_short_host(g_key[1])} · {g_key[0]}",
                "color": color,
                "style": lstyle,
                "hours": hours_map,
            })
        return out

    def _show_day_detail(self) -> None:
        ds = self.selected_date
        self._chart_series = self._build_chart_series_for_day(ds)
        metric_text = self.metric_cb.currentText() or "用量"
        self.chart.set_hourly_series(
            self._chart_series,
            title=f"24 小时分时用量 · {ds or '未选择日期'} · {metric_text}",
            metric_label=metric_text,
            selected_date=ds,
        )

        legend_parts = []
        style_sym = {"solid": "━━", "dash": "╍╍", "dot": "··"}
        for ser in self._chart_series:
            sym = style_sym.get(ser["style"], "━━")
            legend_parts.append(f"<span style='color:{ser['color']};font-weight:700'>{sym}</span> {ser['label']}")
        self.model_legend_lbl.setText("  |  ".join(legend_parts) if legend_parts else "")

        if ds is None:
            self.det_title.setText("选择日期查看明细")
            self.det_meta.setText("选择一天查看当前选中型号的 24 小时平滑曲线与调用台账。")
            self.det_list.clear()
            return

        self.det_title.setText(f"{ds} 明细")
        entries = self._entries(self.day_map.get(ds), self.metric_cb.currentData())
        if not entries:
            self.det_meta.setText("该日期无观测记录（缺失不等于 0）。")
        else:
            self.det_meta.setText(
                f"{metric_text} · 共 {len(entries)} 条观测 · 悬停曲线可高亮单型号，双击查看该型号逐时弹窗。"
            )
        self._populate_detail_list()

    def _populate_detail_list(self) -> None:
        self.det_list.clear()
        ds = self.selected_date
        if ds is None:
            return
        metric = self.metric_cb.currentData()
        if self._sub_mode == "hours":
            entries = self._entries(self.day_map.get(ds), metric)
            for e in entries:
                model = e.get("model") or "未知模型"
                val = e.get("value")
                qual = e.get("quality") or "unknown"
                val_str = f"{val:,}" if val is not None else "未知"
                item = QListWidgetItem(
                    f"{e['hour']:02d}:00 · {_short_host(e.get('agent', ''))} · {model} · {val_str} · {QUALITY_LABELS.get(qual, qual)}"
                )
                item.setToolTip("\n".join(o["detail"] for o in e.get("observations", [])))
                self.det_list.addItem(item)
            return

        # Daily call ledger (native counts separated from independent review)
        selected_models = {g[0] for g in self._active_groups()}
        day_calls = []
        for call in self.raw_calls:
            rec_at = call.get("recorded_at") or ""
            try:
                ts = datetime.fromisoformat(rec_at[:-1] + "+00:00" if rec_at.endswith("Z") else rec_at)
                if ts.utcoffset() is None:
                    continue
                local_dt = ts.astimezone(ZONE)
            except ValueError:
                continue
            if local_dt.date().isoformat() != ds:
                continue
            meta = call.get("metadata") or {}
            if selected_models and meta.get("model") not in selected_models:
                continue
            day_calls.append((local_dt, call))

        day_calls.sort(key=lambda pair: pair[0], reverse=True)
        if not day_calls:
            self.det_list.addItem("当日无匹配选中型号的调用台账记录。")
            return

        for local_dt, call in day_calls:
            meta = call.get("metadata") or {}
            result = call.get("result")
            review = call.get("review")
            agent_name = GROUP_LABELS.get((meta.get("agent") or "").casefold(), meta.get("agent") or "未知")
            model_name = meta.get("model") or "未知型号"

            if result is None:
                native_txt = "原生计数：执行中（无终态结果）"
            else:
                obs = [o for o in (result.get("observations") or []) if metric is None or o.get("metric") == metric]
                if not obs:
                    native_txt = f"原生计数：无 {METRIC_LABELS.get(metric, metric or '该指标')} 观测"
                else:
                    parts = []
                    for o in obs:
                        ov = o.get("value")
                        oq = QUALITY_LABELS.get(o.get("quality", "unknown"), "未知")
                        parts.append(f"{oq} {ov:,}" if ov is not None else oq)
                    native_txt = f"原生计数（{result.get('outcome', '')}）：" + " / ".join(parts)

            if review:
                verdict_txt = REVIEW_LABELS.get(review.get("verdict", ""), review.get("verdict", "已复审"))
                review_txt = f"独立验收：{verdict_txt}"
            else:
                review_txt = "独立验收：未复审（不等于通过）"

            item = QListWidgetItem(
                f"{local_dt.strftime('%H:%M:%S')} · {agent_name} · {model_name} | {native_txt} | {review_txt}"
            )
            item.setToolTip(
                f"Call ID: {call.get('id')}\nTask: {meta.get('task_id')} ({meta.get('phase')})\n"
                f"{native_txt}\n{review_txt}"
            )
            self.det_list.addItem(item)
