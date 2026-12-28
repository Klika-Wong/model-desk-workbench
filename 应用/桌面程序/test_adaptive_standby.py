"""Synthetic deadlines and real system-memory policy; no Qt window or real process data."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject

from renderer_standby import RendererStandby
from workbench_resources import ResourceMonitor


class AdaptiveStandbyTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.probe = Mock()
        self.probe.physical.return_value = (16384, 8192)
        self.monitor = ResourceMonitor(1, _probe=self.probe, _clock=lambda: self.now)
        self.host = QObject()
        self.host.isVisible = Mock(return_value=False)
        self.host._closing = False
        self.host.page = Mock()
        self.service = SimpleNamespace(resource_monitor=self.monitor, project_epoch=1)
        self.host.server = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(service=self.service)))
        clock = patch('renderer_standby.monotonic_ns', side_effect=lambda: self.now * 1_000_000_000)
        clock.start()
        self.addCleanup(clock.stop)
        with patch('renderer_standby.QTimer') as timer:
            self.standby = RendererStandby(self.host)
        self.timer = timer.return_value
        self.timer.isActive.return_value = False
        self.standby.probe = Mock()
        self.standby.visibility(False)
        self.timer.start.assert_called_once_with(120000)

    def step(self, second, free_mb, wait=None, total_mb=16384):
        self.now = second
        self.probe.physical.return_value = (total_mb, free_mb)
        self.timer.start.reset_mock()
        self.standby._deadline()
        if wait:
            self.standby.probe.assert_not_called()
            self.timer.start.assert_called_once_with(wait * 1000)
        else:
            self.standby.probe.assert_called_once_with()
            self.timer.start.assert_not_called()
        self.probe.children.assert_not_called()
        self.probe.process.assert_not_called()

    def test_normal_and_elevated_wait_ten_minutes(self):
        self.step(120, 8192, 60)
        self.step(180, 2900, 120)
        self.step(300, 2400, 300)
        self.step(600, 1800)
        self.assertEqual(self.probe.physical.call_count, 3)

    def test_high_five_minutes(self):
        self.step(120, 1500, 60)
        self.step(180, 1800, 120)
        self.step(300, 1300)

    def test_critical_three_minutes_even_on_small_host(self):
        self.step(120, 800, 60, 8192)
        self.step(180, 500, total_mb=8192)

    def test_high_threshold_scales_with_installed_memory(self):
        self.step(120, 3400, 60, 65536)
        self.step(180, 3200, 120, 65536)
        self.step(300, 3600, total_mb=65536)

    def test_late_pressure_and_late_timeout_do_not_restart_deadline(self):
        self.step(127, 8200, 53)
        self.step(195, 500, 105)
        self.step(302, 500)

    def test_unknown_after_critical_falls_back_to_ten_minutes(self):
        self.step(120, 500, 60)
        self.probe.physical.side_effect = OSError
        self.step(180, 0, 120)
        self.step(300, 0, 300)
        self.step(600, 0)

    def test_single_critical_dip_never_counts_twice(self):
        self.step(120, 500, 60)
        self.step(180, 8192, 120)
        self.step(300, 8192, 300)
        self.step(600, 8192)

    def test_recovery_with_monitor_hysteresis(self):
        self.step(120, 1700, 60)
        self.step(180, 8000, 120)
        self.step(300, 8200, 300)
        self.step(600, 8200)

    def test_momentary_drop_at_deadline_does_not_discard(self):
        self.step(120, 8200, 60)
        self.step(180, 7800, 120)
        self.step(300, 500, 300)
        self.step(600, 6800)

    def test_short_hide_and_duplicate_notifications(self):
        self.now = 43
        self.timer.isActive.return_value = True
        self.standby.visibility(False)
        self.timer.start.assert_called_once_with(120000)
        self.now = 90
        self.host.isVisible.return_value = True
        self.standby.visibility(True)
        self.timer.stop.assert_called_once_with()
        self.standby._deadline()
        self.probe.physical.assert_not_called()
        self.standby.probe.assert_not_called()

    def test_busy_attempt_retries_only_after_full_delay(self):
        self.standby._eligible = Mock(return_value=False)
        self.timer.start.reset_mock()
        RendererStandby.probe(self.standby)
        self.timer.start.assert_called_once_with(600000)
        self.probe.physical.assert_not_called()

    def test_restoring_resets_pressure_and_elapsed_time(self):
        self.step(120, 600, 60)
        self.standby.visibility(True)
        self.now = 400
        self.standby.visibility(False)
        self.step(520, 500, 60)
        self.step(580, 600)
