"""Interactive Google consent for the selected AppContainer's official ACP login process."""
import re
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QPushButton, QVBoxLayout


class GoogleLogin(QDialog):
    def __init__(self, project, workdir, parent=None, *, route="workbench"):
        super().__init__(parent)
        self.setWindowTitle("Antigravity · Google 授权")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(workdir))
        self.status = QLabel("正在准备此工作树的 Google 授权…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.open_page = QPushButton("在浏览器打开 Google 授权页")
        self.open_page.setEnabled(False)
        self.open_page.clicked.connect(self.open_browser)
        layout.addWidget(self.open_page)
        self.code = QLineEdit()
        self.code.setEchoMode(QLineEdit.EchoMode.Password)
        self.code.setPlaceholderText("粘贴 Google 授权页提供的一次性授权码")
        self.code.setEnabled(False)
        layout.addWidget(self.code)
        self.submit = QPushButton("完成授权并连接")
        self.submit.setEnabled(False)
        self.submit.clicked.connect(self.send_code)
        self.code.textChanged.connect(lambda value: self.submit.setEnabled(bool(value.strip())))
        layout.addWidget(self.submit)
        cancel = QPushButton("关闭")
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)
        self.url = QUrl()
        self.buffer = b""
        self.expired = False
        self.proc = QProcess(self)
        from first_use import proxy_env
        network = proxy_env()
        environment = QProcessEnvironment.systemEnvironment()
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
            environment.remove(key)
            if key in network:
                environment.insert(key, network[key])
        if route == "system":
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
                environment.remove(key)
            environment.insert("NO_PROXY", "*")
        self.proc.setProcessEnvironment(environment)
        self.proc.setWorkingDirectory(workdir)
        self.proc.readyReadStandardOutput.connect(lambda: self.read_output(bytes(self.proc.readAllStandardOutput())))
        self.proc.readyReadStandardError.connect(lambda: self.read_output(bytes(self.proc.readAllStandardError())))
        self.proc.finished.connect(self.completed)
        self.proc.errorOccurred.connect(self.process_error)
        self.finished.connect(self.cleanup)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.expire)
        self.timer.start(300000)
        helper = Path(__file__).resolve().parents[1] / "协作核心/windows_project_scope.py"
        self.proc.start(str(Path(sys.executable).with_name("python.exe")), ["-I", str(helper), project, workdir, "--login"] + (["--local-relay"] if route == "local-relay" else []))

    def read_output(self, chunk):
        if self.url.isValid() or not chunk:
            return
        self.buffer = (self.buffer + chunk)[-32768:]
        found = re.search(rb"https://accounts\.google\.com/[^\s\x1b<>\x22]+(?=[\s\x1b])", self.buffer)
        if found:
            self.url = QUrl.fromEncoded(found.group())
            self.buffer = b""
            self.open_page.setEnabled(True)
            self.code.setEnabled(True)
            self.open_browser()

    def open_browser(self):
        opened = QDesktopServices.openUrl(self.url)
        self.status.setText("在 Google 页面授权，然后将一次性授权码粘贴到下方。" if opened else "浏览器打开失败，请检查默认浏览器后点上方按钮重试。")
        self.code.setFocus()

    def send_code(self):
        value = self.code.text().strip()
        if not value or not self.code.isEnabled():
            return
        self.code.clear()
        self.code.setEnabled(False)
        self.open_page.setEnabled(False)
        self.proc.write(value.encode() + b"\n")
        self.proc.closeWriteChannel()
        self.status.setText("正在由 Antigravity 验证授权码…")

    def completed(self, code, status):
        self.timer.stop()
        if code == 0 and status == QProcess.ExitStatus.NormalExit:
            self.accept()
        elif not self.expired:
            self.failure("Antigravity 未完成授权。请关闭窗口后重新发起授权。")

    def failure(self, message):
        self.code.clear()
        self.code.setEnabled(False)
        self.open_page.setEnabled(False)
        self.status.setText(message)

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.timer.stop()
            self.failure("工作树登录进程启动失败，请检查工作台运行环境。")

    def expire(self):
        self.expired = True
        self.failure("本次授权已过期，请关闭窗口后重新发起。")
        self.proc.kill()

    def cleanup(self):
        self.timer.stop()
        self.code.clear()
        self.url = QUrl()
        self.buffer = b""
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(2000)
