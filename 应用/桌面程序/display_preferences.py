"""Local, shared reading size for the V6 desktop and its settings panels."""
import json
import os
import sys
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEngineScript


SIZES = (12, 13, 15, 17, 19)
DEFAULT = 13


FONT_FAMILIES = {
    "cjk": ("Microsoft YaHei UI", "Microsoft YaHei", "DengXian", "SimSun", "SimHei", "KaiTi", "FangSong", "微软雅黑", "等线", "宋体", "楷体"),
    "latin": ("Segoe UI", "Arial", "Calibri", "Verdana", "Georgia", "Times New Roman", "Consolas"),
}

def available_fonts(role):
    installed = set(QFontDatabase.families())
    return [name for name in FONT_FAMILIES[role] if name in installed]

LOW_MEMORY_KEY = "appearance/lowMemoryRendering"


def low_memory_rendering(settings=None):
    prefs = settings if settings is not None else QSettings("PersonalWorkbench", "DesktopV5")
    return prefs.value(LOW_MEMORY_KEY, sys.platform != "win32", type=bool)


def room_graphics_args():
    """Keep explicit user settings and Qt overrides ahead of the Windows V6 default."""
    if sys.platform != "win32" or any(os.environ.get(k) for k in
            ("QSG_RHI_BACKEND", "QT_QUICK_BACKEND", "QTWEBENGINE_CHROMIUM_FLAGS")):
        return []
    if any(arg in sys.argv for arg in ("-platform", "-rhi", "--webEngineArgs", "--native", "--v5-web")):
        return []
    if low_memory_rendering():
        return []
    return ["-rhi", "d3d11", "--webEngineArgs", "--force-gpu-mem-available-mb=96",
            "--force-gpu-mem-discardable-limit-mb=24", "--num-raster-threads=2"]


class ReadingSize(QObject):
    appearance_changed = Signal()
    changed = Signal(int)

    def __init__(self, view, settings=None):
        super().__init__(view)
        self.view = view
        self.preferences = settings if settings is not None else QSettings("PersonalWorkbench", "DesktopV5")
        try:
            saved = int(self.preferences.value("appearance/readingSize", DEFAULT))
        except (ValueError, TypeError, OverflowError):
            saved = DEFAULT
        self.value = saved if saved in SIZES else DEFAULT
        self.language = "en" if self.preferences.value("appearance/language") == "en" else "zh-CN"
        self.fonts = {}
        for role in FONT_FAMILIES:
            saved_font = self.preferences.value("appearance/" + role + "Font", "")
            self.fonts[role] = saved_font if saved_font in available_fonts(role) else ""
        self._apply()
        for key, action in (("Ctrl++", lambda: self.step(1)), ("Ctrl+=", lambda: self.step(1)),
                            ("Ctrl+-", lambda: self.step(-1)), ("Ctrl+0", lambda: self.set(DEFAULT))):
            shortcut = QShortcut(QKeySequence(key), view)
            shortcut.activated.connect(action)

    def step(self, delta):
        index = max(0, min(len(SIZES)-1, SIZES.index(self.value)+delta))
        self.set(SIZES[index])

    def set(self, size):
        if size not in SIZES or size == self.value:
            return
        self.value = size
        self.preferences.setValue("appearance/readingSize", size)
        self._apply()
        self.changed.emit(size)

    def set_language(self, language):
        if language not in ("en", "zh-CN") or language == self.language:
            return
        self.language = language
        self.preferences.setValue("appearance/language", language)
        self._apply()
        self.appearance_changed.emit()

    def set_font(self, role, family):
        if role not in FONT_FAMILIES or (family and family not in available_fonts(role)) or family == self.fonts[role]:
            return
        self.fonts[role] = family
        self.preferences.setValue("appearance/" + role + "Font", family)
        self._apply()
        self.appearance_changed.emit()

    def _apply(self):
        page = self.view.page()
        source = f"document.documentElement.style.fontSize='{100*self.value/DEFAULT:.5f}%';"
        language = json.dumps(self.language)
        source += f"const el=document.documentElement, previous=el.lang;el.lang={language};"
        for role, family in self.fonts.items():
            prop = "--wb-" + role
            if family:
                source += f"el.style.setProperty('{prop}',{json.dumps(json.dumps(family))});"
            else:
                source += f"el.style.removeProperty('{prop}');"
        source += "if(previous!==el.lang)window.dispatchEvent(new Event('workbench:appearance'));"
        source = "(()=>{" + source + "})();"
        scripts = page.scripts()
        for old in scripts.find("workbench-reading-size"):
            scripts.remove(old)
        script = QWebEngineScript()
        script.setName("workbench-reading-size")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setSourceCode(source)
        scripts.insert(script)
        page.runJavaScript("if(document.documentElement){" + source + "}")
