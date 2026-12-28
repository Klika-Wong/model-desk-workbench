"""Release only a passive, reconstructible home page. Keep the server and tray alive."""
from __future__ import annotations
import json
from threading import Thread
from time import monotonic_ns
from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEnginePage

State = QWebEnginePage.LifecycleState


class RendererStandby(QObject):
    DELAY_MS = 10 * 60 * 1000
    HIGH_MS = 5 * 60 * 1000
    CRITICAL_MS = 3 * 60 * 1000
    CHECK_MS = 2 * 60 * 1000
    checked = Signal(int, int, bool)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.generation = 0
        self.pending_drafts = None
        self.asleep = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._deadline)
        self.checked.connect(self._checked)
        host.page.lifecycleStateChanged.connect(self._changed)

    def visibility(self, visible):
        self.generation += 1
        if visible or self.host._closing:
            self.timer.stop()
            if self.asleep and not self.host._closing:
                self.host.page.setLifecycleState(State.Active)
        elif not self.asleep and not self.timer.isActive():
            self._hidden_at = monotonic_ns()
            self._previous_delay = self.DELAY_MS
            self.timer.start(self.CHECK_MS)

    def _pressure_delay(self):
        # Use raw system pressure so a stale profile cannot count as another
        # low reading. Never sample the process tree on the GUI thread.
        try:
            pressure = self.host.server.app.state.service.resource_monitor.standby_pressure()
            if pressure == "critical":
                return self.CRITICAL_MS
            if pressure == "high":
                return self.HIGH_MS
        except (AttributeError, OSError, RuntimeError):
            pass
        return self.DELAY_MS

    def _deadline(self):
        if self.host._closing or self.asleep or self.host.isVisible():
            return
        elapsed = (monotonic_ns() - self._hidden_at) // 1_000_000
        if elapsed >= self.DELAY_MS:
            self.probe()
            return
        # Reuse the one-shot timer, with at most three system checks per hide.
        # Two consecutive readings must justify an earlier standby attempt.
        delay = self._pressure_delay()
        if elapsed >= max(delay, self._previous_delay):
            self.probe()
            return
        self._previous_delay = delay
        next_check = next(t for t in (self.CRITICAL_MS, self.HIGH_MS, self.DELAY_MS) if t > elapsed)
        self.timer.start(next_check - elapsed)

    def _changed(self, state):
        if state == State.Discarded:
            self.asleep = True
            self.timer.stop()
            self.host._invalidate_readiness()
        elif state == State.Active:
            # Qt automatically reloads the discarded page in its existing profile.
            self.asleep = False

    def restore_drafts(self, generation, complete):
        # Only the same ephemeral window and its exact local application URL.
        # Keep the backup until React acknowledges the complete transfer.
        h = self.host
        if self.pending_drafts is None:
            complete(True)
            return
        if h.page.url() != h._url or not h.profile.isOffTheRecord():
            complete(False)
            return

        def restored(ok):
            if h._closing or generation != h._readiness_generation:
                return
            if ok is True:
                self.pending_drafts = None
                h.view.setEnabled(True)
            complete(ok is True)

        # Use a quoted string literal, never interpolate a draft as script.
        literal = json.dumps(self.pending_drafts, ensure_ascii=True)
        h.page.runJavaScript(
            f"location.origin === 'http://127.0.0.1:{h.server.port}' && location.pathname === '/' && "
            f"window.__wbRestoreSessionDrafts?.({literal}) === true", restored)

    def _eligible(self):
        h = self.host
        return (not h._closing and not h.isVisible() and not self.asleep and not h._saving_page
                and h._usage_page_ready and not h._usage_pending and not h._activity_pending
                and not h._pending_dialogs and not h.usage_tray.in_flight
                and not h.page.isVisible() and not h.page.isLoading() and not h.page.recentlyAudible()
                and h.page.lifecycleState() == State.Active and h.page.recommendedState() != State.Active
                and not h.page.devToolsPage() and h.server.thread.is_alive()
                and not any(w.isVisible() and not w.isMinimized() for w in QApplication.topLevelWidgets()))

    def _quiet(self, epoch):
        service = self.host.server.app.state.service
        if not service.lock.acquire(blocking=False):
            return False
        try:
            if (service.project_epoch != epoch or service._starting or service.dialogue_cancellations
                    or service._desktop_exiting):
                return False
            feed = service.activity_feed(tray=True, details=True)
            return feed is not None and not feed['activity'] and not feed['items']
        finally:
            service.lock.release()

    def probe(self):
        if self.asleep or self.host._closing or self.host.isVisible():
            return
        self.timer.start(self.DELAY_MS)  # Retry a busy page only after another full delay.
        self.generation += 1
        generation = self.generation
        service = self.host.server.app.state.service
        epoch = service.project_epoch
        if not self._eligible() or not self._quiet(epoch):
            return

        # Reading active_run_ids may block on SQLite. Never wait for it on Qt.
        def verify():
            try:
                idle = not service.has_running()
            except Exception:
                idle = False
            try:
                self.checked.emit(generation, epoch, idle)
            except RuntimeError:
                pass  # host already destroyed
        Thread(target=verify, name="standby-check", daemon=True).start()

    def _checked(self, generation, epoch, idle):
        if not idle or generation != self.generation or not self._eligible() or not self._quiet(epoch):
            return
        revision = self.host._readiness_generation

        def commit(safe):
            if (generation != self.generation or revision != self.host._readiness_generation
                    or not self._eligible() or not self._quiet(epoch)):
                return
            if safe is True:
                self.host.page.setLifecycleState(State.Discarded)
                return
            if (not valid_packet(safe) or self.host.page.url() != self.host._url
                    or not self.host.profile.isOffTheRecord() or self.pending_drafts is not None):
                return
            self.pending_drafts = safe
            self.host.page.setLifecycleState(State.Discarded)
            if self.host.page.lifecycleState() == State.Discarded:
                self.host.view.setEnabled(False)
            else:
                self.pending_drafts = None
        self.host.page.runJavaScript(f"window.__wbMaySleep?.({epoch}, true)", commit)


def valid_packet(raw):
    if type(raw) is not str or not 0 < len(raw) <= 262144:
        return False
    try:
        rows = json.loads(raw)
        if not isinstance(rows, list) or not 0 < len(rows) <= 64:
            return False
        seen = set()
        for row in rows:
            if (not isinstance(row, list) or len(row) != 2 or not all(type(x) is str and x for x in row)
                    or row[0] in seen):
                return False
            key = json.loads(row[0])
            if (not isinstance(key, list) or len(key) != 3 or not all(type(x) is str for x in key)
                    or not key[0] or not key[1]):
                return False
            seen.add(row[0])
        return True
    except (ValueError, RecursionError):
        return False
