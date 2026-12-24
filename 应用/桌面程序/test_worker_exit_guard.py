"""Offscreen shutdown regression, with a final join even if the assertion fails."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ShutdownTest(unittest.TestCase):
    def test_active_worker_defers_quit_and_keeps_gui_responsive(self):
        child = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker"],
                               env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(child.returncode, 0)
        result = json.loads(child.stdout.strip().splitlines()[-1])
        self.assertFalse(result["running_at_exit"])
        self.assertGreater(result["ticks"], 1)


if __name__ == "__main__" and sys.argv[-1] == "--worker":
    from PySide6.QtCore import QThread, QTimer
    from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget
    from main import WorkerExitGuard

    class MemoryQueryJob(QThread):
        def run(self):
            self.msleep(400)

    app = QApplication([])
    window = QStackedWidget()
    panel = QWidget()
    window.addWidget(panel)
    job = MemoryQueryJob(panel)
    guard = WorkerExitGuard(app)
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(25)
    window.show()
    job.start()
    QTimer.singleShot(40, app.quit)
    app.exec()
    result = dict(running_at_exit=job.isRunning(), ticks=len(ticks))
    job.wait()
    app.removeEventFilter(guard)
    print(json.dumps(result))
elif __name__ == "__main__":
    unittest.main()
