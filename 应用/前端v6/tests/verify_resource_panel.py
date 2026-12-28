"""Real Qt renderer, loopback API and isolated project cache. Pass the built dist directory."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
import verify_project_navigation as ui
from PySide6.QtCore import QSettings

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "桌面程序"))
import v6_window
from usage_tray import UsageTray


def wait_for(condition, message, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        ui.wait(60)
    raise AssertionError(message)


def open_monitor():
    ui.js("""document.querySelector('.workspace-tabs button[aria-label="本机运行"]').click()""")
    ui.until("document.querySelector('.resource-panel')?.offsetHeight > 0")
    ui.until("document.querySelectorAll('.resource-panel tbody tr').length === 5")
    assert ui.js("document.querySelector('.resource-panel').textContent.includes('自适应策略')")
    assert ui.js("document.querySelector('.resource-header').textContent.includes('系统可用')")
    assert ui.js("document.querySelector('.resource-action button').textContent === '释放闲置项目'")


def check(window, base):
    ui.view = window.view
    ui.until("""!!document.querySelector('.workspace-tabs button[aria-label="本机运行"]')""")
    assert window.page.renderProcessPid() > 0, "No live Qt WebEngine renderer"
    service = window.server.app.state.service
    monitor = service.resource_monitor
    original = service.dispatch
    samples, releases = [], []

    def observe(method, path, query, data):
        result = original(method, path, query, data)
        if method == "GET" and path == "machine/resources":
            samples.append(result["workbench"])
        if method == "POST" and path == "machine/reclaim":
            releases.append(result["reclaimed"])
        return result

    current = service.context()
    idle, pinned = base / "IdleFixture", base / "SubscribedFixture"
    idle.mkdir()
    pinned.mkdir()
    with ExitStack() as checks:
        checks.enter_context(patch.object(service, "dispatch", observe))
        sample = checks.enter_context(patch.object(monitor, "snapshot", wraps=monitor.snapshot))
        policy = monitor.policy()
        if policy["profile"] == "constrained":
            # This one service needs to retain a candidate until the manual click.
            checks.enter_context(patch.object(monitor, "policy", return_value=dict(
                policy, profile="balanced", poll_multiplier=1, sample_interval_ms=3000)))
            print("Fixture uses a balanced retention policy. Process readings remain live.", flush=True)
        protected = service.context(pinned)
        bus = protected["bus"]
        checks.callback(bus.unsubscribe, bus.subscribe())
        service.context(idle)
        open_monitor()
        assert samples and sample.call_count
        interval = max(3000, samples[-1]["sample_interval_ms"])
        wait_for(lambda: samples[-1]["groups"]["renderer"]["count"] >= 1,
                 "Renderer not attributed to the Qt renderer group", 2 * interval / 1000 + 5)
        ui.until("""[...document.querySelectorAll('.resource-panel tbody tr')].some(
            row=>row.cells[0].textContent==='界面渲染' && Number(row.cells[1].textContent)>=1)""")
        assert samples[-1]["groups"]["host"]["count"] == 1
        assert samples[-1]["cache"]["protected"] >= 2
        assert samples[-1]["cache"]["idle"] >= 1
        assert ui.js("""!/(IdleFixture|SubscribedFixture)/.test(document.querySelector('.resource-panel').textContent)""")
        for width in (1440, 980):
            window.resize(width, 760)
            ui.wait(140)
            assert ui.js("""[...document.querySelectorAll('.resource-panel, .resource-columns, .resource-cache')]
                .every(el=>el.clientWidth>0 && el.scrollWidth<=el.clientWidth+1)"""), width
        print("PASS: live Qt renderer, process groups, system headroom and responsive panel", flush=True)

        previous = samples[-1]["cache"]["reclaimed"]
        ui.until("document.querySelector('.resource-action button')?.disabled === false")
        ui.js("document.querySelector('.resource-action button').click()")
        ui.until("document.querySelector('.resource-action [role=status]')?.textContent.includes('本次释放')")
        assert releases == [1], "Expected exactly one successful manual reclamation"
        assert ui.js("document.querySelector('.resource-action [role=status]').textContent.trim().endsWith('1')")
        ui.until(f"""[...document.querySelectorAll('.resource-cache dl div')].some(
            el=>el.querySelector('dt').textContent==='累计释放' && Number(el.querySelector('dd').textContent)==={previous+1})""")
        ui.until("document.querySelector('.resource-action button').disabled")
        with service.lock:
            assert str(idle) not in service.projects
            assert service.projects.get(str(pinned)) is protected
            assert service.projects.get(str(service.active_project)) is current
        print("PASS: idle cache released once, active and subscribed contexts retained", flush=True)

        # Establish periodic sampling before checking that leaving and hiding stop it.
        count = len(samples)
        wait_for(lambda: len(samples) > count, "No periodic resources read", interval / 1000 + 5)
        interval = max(3000, samples[-1]["sample_interval_ms"])

        def assert_paused():
            ui.wait(250)  # let any pre-existing request drain
            before = (len(samples), sample.call_count)
            ui.wait(interval + 850)
            assert (len(samples), sample.call_count) == before, "Heavy sampling continued off screen"

        ui.js("""document.querySelector('[data-workspace="0"]').click()""")
        ui.until("!document.querySelector('.machine-panel')")
        assert_paused()
        count = len(samples)
        open_monitor()
        assert len(samples) > count
        interval = max(3000, samples[-1]["sample_interval_ms"])
        window.hide()
        wait_for(lambda: not window.page.isVisible(), "WebEngine page did not hide")
        assert_paused()
        count = len(samples)
        window.usage_tray.restore()
        wait_for(lambda: window.isVisible() and window.page.isVisible() and len(samples) > count,
                 "No fresh resource sample after tray restore")
        ui.until("document.querySelector('.resource-panel')?.offsetHeight > 0")
        assert window.server.thread.is_alive() and releases == [1]
        print("PASS: sampling stops on navigation and hide, resumes on re-entry and restore", flush=True)


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    assert (dist / "index.html").is_file(), "Pass a built V6 dist directory"
    app = ui.QApplication([])
    with tempfile.TemporaryDirectory(prefix="workbench-resources-") as folder, ExitStack() as stack:
        base = Path(folder).resolve()
        project = base / "CurrentFixture"
        project.mkdir()
        settings = QSettings(str(base / "preferences.ini"), QSettings.Format.IniFormat)
        for module in ("display_preferences", "connection_settings"):
            stack.enter_context(patch(module + ".QSettings", return_value=settings))
        stack.enter_context(patch("connection_settings.health.preference", return_value=base / "disabled"))
        stack.enter_context(patch("workspace_hub.import_desktop_projects"))
        stack.enter_context(patch("machine_status.harness_state", return_value=dict(
            enabled=False, installed=False, running=False)))
        stack.enter_context(patch("network_monitor.snapshot", return_value=dict(
            download=None, upload=None, proxy="direct", port=0, events=[])))
        stack.enter_context(patch.object(UsageTray, "refresh"))
        stack.enter_context(patch.object(v6_window.WorkbenchV6Window, "_connect_projects"))
        stack.enter_context(patch.object(v6_window, "ServerHandle", side_effect=lambda path, **kw:
            ui.ServerHandle(path, dist_dir=dist, hosts_override={}, sessions_root=base / "sessions",
                            **(kw | {"desktop_chat": False}))))
        window = v6_window.WorkbenchV6Window(project)
        window.show()
        try:
            check(window, base)
        finally:
            window.close()
            try:
                wait_for(lambda: not window.isVisible() and not window.server.thread.is_alive(),
                         "Desktop service did not exit", 18)
            finally:
                window.server.stop()
