"""Qt graphics policy with no application, browser, network or live user data."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import v6_window as window


class GraphicsTests(TestCase):
    def setUp(self):
        self.timer = self.enterContext(patch.object(window, "QTimer")).return_value
        self.timer.isActive.return_value = False
        self.app = self.enterContext(patch.object(window, "QApplication"))
        self.app.topLevelWidgets.return_value = []
        self.cache = self.enterContext(patch.object(window, "QPixmapCache"))
        self.cache.cacheLimit.return_value = 10240
        self.host = Mock(_closing=False, _saving_page=False, _usage_page_ready=True)
        self.host.isVisible.return_value = False
        self.host.isMinimized.return_value = False
        self.page = self.host.page
        self.page.isVisible.return_value = False
        self.page.isLoading.return_value = False
        self.page.recentlyAudible.return_value = False
        self.policy = window._HiddenGraphics(self.host)

    def test_profile_size_and_isolation(self):
        profile = Mock()
        profile.httpCacheMaximumSize.return_value = 0
        for mode, mib in (("balanced", 8), ("economy", 4), ("constrained", 2)):
            window._limit_profile_cache(profile, mode)
            profile.setHttpCacheMaximumSize.assert_called_once_with(mib << 20)
            profile.reset_mock()
        profile.httpCacheMaximumSize.return_value = 1024
        window._limit_profile_cache(profile, "balanced")
        profile.httpCacheMaximumSize.return_value = 0
        profile.isOffTheRecord.return_value = False
        window._limit_profile_cache(profile, "constrained")
        profile.setHttpCacheMaximumSize.assert_not_called()
        profile.clearHttpCache.assert_not_called()

    def test_short_hide_and_late_timeout_do_nothing(self):
        self.timer.setSingleShot.assert_called_once_with(True)
        self.timer.setInterval.assert_called_once_with(60000)
        self.policy.visibility(False)
        self.timer.start.assert_called_once_with()
        self.host.isVisible.return_value = True
        self.policy.visibility(True)
        self.timer.stop.assert_called_once_with()
        self.policy.reduce()
        self.cache.setCacheLimit.assert_not_called()
        self.page.settings.assert_not_called()

    def test_hidden_reduces_and_restores_only_disposable_graphics(self):
        settings = self.page.settings.return_value
        animation = window.QWebEngineSettings.ImageAnimationPolicy
        settings.imageAnimationPolicy.return_value = animation.AnimateOnce
        self.policy.reduce()
        self.cache.setCacheLimit.assert_called_once_with(2048)
        settings.setImageAnimationPolicy.assert_called_once_with(animation.Disallow)
        self.cache.cacheLimit.return_value = 2048
        settings.imageAnimationPolicy.return_value = animation.Disallow
        self.policy.visibility(True)
        self.cache.setCacheLimit.assert_called_with(10240)
        settings.setImageAnimationPolicy.assert_called_with(animation.AnimateOnce)
        self.page.setLifecycleState.assert_not_called()
        self.page.runJavaScript.assert_not_called()
        self.page.load.assert_not_called()
        self.host.server.assert_not_called()

    def test_skip_save_startup_dialog_visibility_audio_and_close(self):
        self.host._saving_page = True
        self.policy.reduce()
        self.host._saving_page, self.host._usage_page_ready = False, False
        self.policy.reduce()
        self.host._usage_page_ready = True
        for check in (self.page.isVisible, self.page.isLoading, self.page.recentlyAudible):
            check.return_value = True
            self.policy.reduce()
            check.return_value = False
        dialog = Mock()
        dialog.isMinimized.return_value = False
        self.app.topLevelWidgets.return_value = [dialog]
        self.policy.reduce()
        self.host._closing = True
        self.policy.reduce()
        self.assertEqual(self.timer.start.call_count, 6)
        self.cache.setCacheLimit.assert_not_called()
        self.page.settings.assert_not_called()

    def test_preserve_tighter_limits_and_changes_from_other_owners(self):
        self.page.settings.return_value = SimpleNamespace()  # Qt before 6.8
        self.cache.cacheLimit.return_value = 512
        self.policy.reduce()
        self.policy.restore()
        self.cache.setCacheLimit.assert_not_called()
        self.cache.cacheLimit.return_value = 8192
        self.policy.reduce()
        self.cache.cacheLimit.return_value = 1024
        self.policy.restore()
        self.cache.setCacheLimit.assert_called_once_with(2048)
