"""Desktop rendering policy without changing a live Qt graphics backend."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings
from PySide6.QtQuick import QSGRendererInterface
import display_preferences
import v6_window


class RenderMemoryTests(unittest.TestCase):
    def test_default_and_saved_user_choice(self):
        with tempfile.TemporaryDirectory() as td:
            name = str(Path(td) / "ui.ini")
            prefs = QSettings(name, QSettings.Format.IniFormat)
            self.assertEqual(display_preferences.low_memory_rendering(prefs), sys.platform != "win32")
            for value in (False, True):
                prefs.setValue(display_preferences.LOW_MEMORY_KEY, value)
                prefs.sync()
                self.assertIs(display_preferences.low_memory_rendering(
                    QSettings(name, QSettings.Format.IniFormat)), value)

    def test_room_graphics_respects_overrides(self):
        with patch.object(sys, "platform", "win32"), patch.object(sys, "argv", ["launch.py"]), \
                patch.dict(os.environ, {}, clear=True), patch.object(display_preferences, "low_memory_rendering", return_value=False) as low:
            self.assertIn("d3d11", display_preferences.room_graphics_args())
            low.return_value = True
            self.assertEqual([], display_preferences.room_graphics_args())
            low.return_value = False
            os.environ["QT_QUICK_BACKEND"] = "software"
            self.assertEqual([], display_preferences.room_graphics_args())

    def configure(self, *, enabled=True, environ=None, args=(), backend="", platform="win32"):
        fake = Mock()
        fake.sceneGraphBackend.return_value = backend
        with patch.object(sys, "platform", platform), patch.object(sys, "argv", ["main.py", *args]), \
                patch.dict(os.environ, environ or {}, clear=True), \
                patch("display_preferences.low_memory_rendering", return_value=enabled), \
                patch("PySide6.QtQuick.QQuickWindow", fake):
            before = dict(os.environ)
            v6_window._configure_rendering()
            self.assertEqual(dict(os.environ), before)
        return fake.setGraphicsApi

    def test_default_does_not_modify_child_environment(self):
        self.configure().assert_called_once_with(QSGRendererInterface.GraphicsApi.Software)

    def test_respect_system_and_existing_backend(self):
        self.configure(platform="linux").assert_not_called()
        self.configure(enabled=False).assert_not_called()
        self.configure(backend="software").assert_not_called()
        self.configure(args=["--webEngineArgs"]).assert_not_called()
        for k in ("QT_QUICK_BACKEND", "QSG_RHI_BACKEND", "QTWEBENGINE_CHROMIUM_FLAGS"):
            self.configure(environ={k: "explicit"}).assert_not_called()
