"""Run the production installer in temporary roots with controlled interruption points."""
import io
import tarfile
import zipfile
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[2]


class InstallRetryTest(unittest.TestCase):

    def test_portable_validation_and_retries(self):
        source = (REPO / "start-workbench.ps1").read_text("utf8").split("function Find-Python312")[0]
        for failure in ("existing", "checksum", "extract", "invalid_new"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / ".agents").mkdir()
                (root / ".agents/workbench.json").write_text('{"python":"unused","ui":"unused"}')
                target = root / ".runtime/python-3.12.16-x64"
                target.mkdir(parents=True)
                (target / "python.exe").write_text("broken")
                archive = io.BytesIO()
                with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
                    info = tarfile.TarInfo("python/python.exe")
                    info.size = 5
                    bundle.addfile(info, io.BytesIO(b"fresh"))
                payload = archive.getvalue()

                class Handler(BaseHTTPRequestHandler):
                    def do_GET(self):
                        body = b"bad archive" if failure == "checksum" and not (root / "retry").exists() else payload
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    def log_message(self, *args):
                        pass

                server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                script = re.sub(r"\$uri = 'https://[^']+'",
                                "$uri = 'http://127.0.0.1:%d/archive'" % server.server_port, source)
                script = script.replace("67d952ecde2c1e0b8d1ccc2912944e44399a7b6d67e5d23184d63c8ae6e8f4fa",
                                        hashlib.sha256(payload).hexdigest())
                script += r"""
function Test-PortableRuntime($exe) {
    return (Test-Path -LiteralPath $exe) -and (Get-Content -Raw -LiteralPath $exe) -eq 'fresh'
}
function Invoke-Checked($program, [string[]]$arguments) {
    if ($arguments[0] -eq '-V') { return }
    if ('FAILURE' -eq 'extract' -and !(Test-Path 'retry')) { throw 'injected extraction failure' }
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw 'tar failed' }
    if ('FAILURE' -eq 'invalid_new' -and !(Test-Path 'retry')) {
        Set-Content -LiteralPath (Join-Path $arguments[3] 'python/python.exe') -Value 'broken'
    }
}
try {
    $result = Get-PortablePython
    if ((Get-Content -LiteralPath $result -Raw) -ne 'fresh') { throw 'returned broken interpreter' }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
""".replace("FAILURE", failure)
                path = root / "prepare.ps1"
                path.write_text(script, "utf-8-sig")
                args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)]
                try:
                    first = subprocess.run(args, cwd=root, capture_output=True, timeout=15)
                    if failure == "existing":
                        self.assertEqual(first.returncode, 0, first.stderr)
                    else:
                        self.assertNotEqual(first.returncode, 0)
                        self.assertEqual((target / "python.exe").read_text(), "broken")
                    (root / "retry").touch()
                    retried = subprocess.run(args, cwd=root, capture_output=True, timeout=15)
                    self.assertEqual(retried.returncode, 0, retried.stderr)
                    self.assertEqual((target / "python.exe").read_text(), "fresh")
                    preserved = list((root / ".runtime").glob("python-incomplete-*/python.exe"))
                    self.assertEqual(len(preserved), 1)
                    self.assertEqual(preserved[0].read_text(), "broken")
                    self.assertEqual(list((root / ".runtime").glob("python-download-*")), [])
                finally:
                    server.shutdown()
                    server.server_close()
    def test_interrupted_phases(self):
        source = (REPO / "start-workbench.ps1").read_text("utf8")
        for phase in ("download", "extract", "dependencies"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / ".agents").mkdir()
                (root / ".runtime").mkdir()
                (root / ".runtime/python-download-user-notes").mkdir()
                (root / ".runtime/python-download-user-notes/keep").touch()
                (root / ".agents/workbench.json").write_text(json.dumps({
                    "python": ".runtime/venv/Scripts/python.cmd", "ui": "ui"}))
                (root / ".runtime/requirements.lock").write_text("fixture==1")
                if phase == "extract":
                    damaged = root / ".runtime/python-3.12.16-x64"
                    damaged.mkdir()
                    (damaged / "previous-file").write_text("preserve incomplete installation")
                archive = io.BytesIO()
                with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
                    content = b"controlled portable interpreter fixture"
                    info = tarfile.TarInfo("python/python.exe")
                    info.size = len(content)
                    bundle.addfile(info, io.BytesIO(content))
                payload = archive.getvalue()
                wheel = root / "fixture-1.0-py3-none-any.whl"
                with zipfile.ZipFile(wheel, "w") as package:
                    package.writestr("fixture.py", "VALUE = 1")
                    package.writestr("fixture-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: fixture\nVersion: 1.0\n")
                    package.writestr("fixture-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
                    package.writestr("fixture-1.0.dist-info/RECORD", "")
                # Installation commands write controlled partial files. The production
                # lock, staging, publication, retry and completion stamp run unchanged.
                hooks = r"""
function Test-PortableRuntime($exe) { return Test-Path -LiteralPath $exe -PathType Leaf }
function Find-Python312 { return Get-PortablePython }
function Test-Runtime { return Test-Path -LiteralPath '.runtime/venv/complete' }
function Test-Frontend { return $true }
function Pause-Fixture($phase) {
    if ($phase -eq 'PHASE' -and !(Test-Path -LiteralPath 'retry')) {
        Set-Content -LiteralPath 'paused' -Value $phase
        Start-Sleep -Seconds 30
    }
}
function Invoke-Checked($program, [string[]]$arguments) {
    if ($arguments[0] -eq '-xf') {
        & $program @arguments
        if ($LASTEXITCODE -ne 0) { throw 'tar failed' }
        $target = Join-Path $arguments[3] 'python'
        [void][IO.Directory]::CreateDirectory($target)

        Pause-Fixture 'extract'
    } elseif ($arguments[0] -eq '-V') {
        return
    } elseif ($arguments[1] -eq 'venv') {
        & 'BASE_PYTHON' -m venv .runtime/venv
        if ($LASTEXITCODE -ne 0) { throw 'venv failed' }
        Set-Content -LiteralPath '.runtime/venv/Scripts/python.cmd' -Value 'fixture'
    } elseif ($arguments[1] -eq 'pip') {
        if ('PHASE' -eq 'dependencies' -and (Test-Path 'retry') -and
            !($arguments -contains '--force-reinstall')) { throw 'damaged runtime requires reinstall' }
        Set-Content -LiteralPath '.runtime/venv/partial' -Value 'partial dependency'
        $pip = Start-Process -FilePath (Join-Path $PSScriptRoot '.runtime/venv/Scripts/python.exe') -ArgumentList @('-m','pip','install','--no-index','--disable-pip-version-check','WHEEL_URL') -WindowStyle Hidden -PassThru
        Set-Content -LiteralPath 'pip.pid' -Value $pip.Id
        $pip.WaitForExit()
        if ($pip.ExitCode -ne 0) { throw 'pip failed' }
        & '.runtime/venv/Scripts/python.exe' -c 'import fixture; assert fixture.VALUE == 1'
        if ($LASTEXITCODE -ne 0) { throw 'import failed' }
        Set-Content -LiteralPath '.runtime/venv/complete' -Value 'installed'
    } else { throw 'Unexpected fixture invocation' }
}
""".replace("PHASE", phase).replace("BASE_PYTHON", sys.executable)
                # Use a real HTTP transfer, pausing after the first bytes are received.
                class Download(BaseHTTPRequestHandler):
                    def do_GET(self):
                        content = wheel.read_bytes() if self.path.endswith(".whl") else payload
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(content)))
                        self.end_headers()
                        self.wfile.write(content[:len(content)//2])
                        self.wfile.flush()
                        if (phase == "download" or phase == "dependencies" and self.path.endswith(".whl")) and not (root / "retry").exists():
                            (root / "paused").write_text("download")
                            release.wait(20)
                        try:
                            self.wfile.write(content[len(content)//2:])
                        except OSError:
                            pass
                    def log_message(self, *args):
                        pass

                release = threading.Event()
                server = ThreadingHTTPServer(("127.0.0.1", 0), Download)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                hooks = hooks.replace("WHEEL_URL", f"http://127.0.0.1:{server.server_port}/fixture-1.0-py3-none-any.whl")
                script = re.sub(r"\$uri = 'https://[^']+'",
                                "$uri = 'http://127.0.0.1:%d/python.tar.gz'" % server.server_port, source)
                script = script.replace("67d952ecde2c1e0b8d1ccc2912944e44399a7b6d67e5d23184d63c8ae6e8f4fa",
                                        hashlib.sha256(payload).hexdigest())
                marker = chr(10) + "try {" + chr(10) + "    $lockPath"
                script = script.replace(marker, chr(10) + hooks + marker)
                (root / "start-workbench.ps1").write_text(script, "utf-8-sig")
                args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(root / "start-workbench.ps1"), "-PrepareOnly"]
                process = subprocess.Popen(args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 12
                    while not (root / "paused").exists():
                        if process.poll() is not None:
                            self.fail(process.communicate()[0].decode(errors="replace"))
                        self.assertLess(time.monotonic(), deadline, "phase did not start")
                        time.sleep(.03)
                    contender = subprocess.run(args, cwd=root, capture_output=True, timeout=5)
                    self.assertNotEqual(contender.returncode, 0)
                    self.assertIn(b"Another launch is preparing", contender.stderr)
                    self.assertIsNone(process.poll())
                    if phase == "dependencies":
                        pip_pid = (root / "pip.pid").read_text().strip()
                        subprocess.run(["taskkill", "/PID", pip_pid, "/T", "/F"], check=True, capture_output=True)
                    else:
                        process.kill()
                    process.communicate(timeout=5)
                    self.assertFalse((root / ".runtime/venv/requirements.sha256").exists())
                    (root / "retry").touch()
                    release.set()
                    retried = subprocess.run(args, cwd=root, capture_output=True, timeout=60)
                    self.assertEqual(retried.returncode, 0, retried.stdout + retried.stderr)
                    self.assertTrue((root / ".runtime/venv/complete").exists())
                    expected = hashlib.sha256((root / ".runtime/requirements.lock").read_bytes()).hexdigest()
                    self.assertEqual((root / ".runtime/venv/requirements.sha256").read_text().strip(), expected)
                    self.assertEqual(list((root / ".runtime").glob("python-download-" + "[a-f0-9]" * 32)), [])
                    self.assertTrue((root / ".runtime/python-download-user-notes/keep").exists())
                    if phase == "extract":
                        preserved = list((root / ".runtime").glob("python-incomplete-*/previous-file"))
                        self.assertEqual(len(preserved), 1)
                        self.assertEqual(preserved[0].read_text(), "preserve incomplete installation")
                finally:
                    release.set()
                    if process.poll() is None:
                        process.kill()
                    process.communicate()
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()
