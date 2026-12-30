"""#30 macOS offline regression. See docs/testing/macos-baseline.md.

Use an audited checkout and a dedicated venv. No package installation, login,
network or desktop actions. Each record is one summary, never a traceback.
"""
import argparse
import ast
import importlib.util
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path.cwd()
CORE = ROOT / "应用/协作核心"
UI = ROOT / "应用/前端v6"
DESKTOP = ROOT / "应用/桌面程序"
SELF = Path(__file__).resolve()
QT = set("""
context_archive_ui d03_desktop_readiness desktop_save_close desktop_shutdown desktop_stages
dispatch_policy first_use_layout history_settings legacy_gemini_stop mixed_shells model_pool_ui
p1_backlog_ui shell_alignment single_run v5_web_close
""".split())
PORT = set("""
gateway_stream_cancel network_concurrency network_diagnostics pool_concurrency v2_routes_integration
""".split())
OMIT = {
    "install_retry": "installer",
    "antigravity_acp.offscreen_usage_tray_read_lease_and_idle_revoke": "qt",
    "call_ledger_ui.http_readonly_endpoint_and_origin": "port",
    "context_audit_ui.http_query_origin_and_read_only_behavior": "port",
    "desktop_fault_log.native_fault_leaves_trace_without_console": "crash",
    "first_use.desktop_gateway_hands_port_to_standalone": "port",
    "launcher_concurrency.two_desktop_entries_restore_one_window": "qt",
    "launcher_concurrency.foreign_owner_and_concurrent_gateway_starts": "port",
    "ledger_calendar_acceptance.real_http_ledger_snapshot_and_parameter_errors": "port",
    "mcp_center.http_discovery": "port",
    "merge_receipt_recovery.receipt_restored_in_new_service_process": "port",
    "project_brief.http_bound_project_and_utf8": "port",
    "project_onboarding.two_stdio_clients_reach_selected_desktop": "port",
    "startup_lifetime.DesktopTests": "qt",
    "task_creation.SingleRunPanelClosureTests": "qt",
    "task_creation.http_create_retry_invalid_fields_and_cross_origin": "port",
    "v6_backend.real_terminal_stdout_stderr_cwd_and_process_tree_kill": "shell",
    "v6_backend.http_run_controls_review_pool_and_terminal_contract": "shell",
    "v6_backend.live_http_sse_and_clean_server_shutdown": "port",
    "v6_backend.server_initializes_without_console_streams": "port",
    "workbench_ui_and_recovery.handoff_snapshot_and_ui_server_roundtrip": "port",
    "workbuddy_gateway.prebound_gateway_port_has_one_owner_and_can_be_reused": "port",
    "workbuddy_gateway.slow_stream_and_truncated_response": "port",
    "workbuddy_gateway.tools_and_stream": "port",
    "workspace_tree.git_diff_and_http_endpoints": "port",
}


def cases(path):
    """Static inventory also counts methods behind unavailable module imports."""
    tree = ast.parse(path.read_bytes())
    mod = path.stem.removeprefix("test_")
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not fn.name.startswith("test_"):
                continue
            key = mod + "." + fn.name[5:]
            why = OMIT.get(key) or OMIT.get(mod + "." + cls.name) or OMIT.get(mod)
            if path.parent != CORE or mod in QT:
                why = "qt"
            if mod in PORT:
                why = "port"
            yield f"{cls.name}.{fn.name}", why


def worker(module, only):
    """Discover one file. Count a failing subtest once per parent method."""
    status = {}
    problems = {}
    refused = set()

    def audit(event, args):
        if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto",
                     "socket.gethostbyname", "socket.gethostbyaddr", "os.system"}:
            refused.add(event)
            raise PermissionError("offline baseline")

    sys.addaudithook(audit)

    class Results(unittest.TestResult):
        def startTest(self, test):
            super().startTest(test)
            status[test.id()] = "interrupted"

        def addSuccess(self, test):
            status[test.id()] = "passed"

        def addSkip(self, test, reason):
            status[test.id()] = "skipped"

        def issue(self, test, err):
            key = test.id()
            if status.get(key) == "errors":
                return
            status[key] = "failed" if issubclass(err[0], AssertionError) else "errors"
            tb = err[2]
            line = 0
            while tb:
                if Path(tb.tb_frame.f_code.co_filename).stem == module:
                    line = tb.tb_lineno
                tb = tb.tb_next
            problems[key] = [err[0].__name__, line]
            if isinstance(err[1], ModuleNotFoundError):
                problems[key].append(err[1].name)

        addError = addFailure = issue

        def addUnexpectedSuccess(self, test):
            status[test.id()] = "failed"
            problems[test.id()] = ["UnexpectedSuccess", 0]

        def addExpectedFailure(self, test, err):
            status[test.id()] = "skipped"

        def addSubTest(self, test, subtest, err):
            if err:
                self.issue(test, err)

    def flatten(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                yield from flatten(item)
            else:
                yield item

    wanted = set(only)
    suite = unittest.defaultTestLoader.discover(str(CORE), pattern=module + ".py")
    found = list(flatten(suite))
    selected = [t for t in found if t.id().removeprefix(module + ".") in wanted]
    if {t.id() for t in selected} != {module + "." + name for name in wanted} or len(selected) != len(wanted):
        missing = sorted(wanted.difference(t.id().removeprefix(module + ".") for t in selected))
        result = dict(collection_error=True, missing=missing)
        for error in unittest.defaultTestLoader.errors:
            match = re.search(r"No module named '([a-zA-Z0-9_.]+)'", error)
            if match:
                result["dependency"] = match[1]
        print("WB30 " + json.dumps(result))
        return 2
    unittest.TestSuite(selected).run(Results())
    missing = wanted.difference(t.removeprefix(module + ".") for t in status)
    result = dict(Counter(status.values()), problems=problems, refused=sorted(refused),
                  skipped_ids=[k for k, v in status.items() if v == "skipped"], missing=sorted(missing))
    print("WB30 " + json.dumps(result))
    return int(bool(missing or problems or refused or result.get("interrupted")))


PROFILE = """
(version 1)
(allow default)
(deny network* file-write* process-exec)
(deny file-read-data (subpath "/Users") (subpath "/Volumes") (subpath "/Applications")
 (subpath "/private/var/folders"))
(allow file-read-data (subpath (param "ROOT")) (subpath (param "VENV"))
 (literal (param "SCRIPT")) (subpath (param "TMP")))
(allow file-write* (subpath (param "TMP")) (literal "/dev/null"))
(allow process-exec (subpath "/Library/Frameworks/Python.framework")
 (literal "/usr/local/bin/node") (literal "/bin/sh") (literal "/bin/bash") (literal "/usr/bin/git")
 (literal "/Library/Developer/CommandLineTools/usr/bin/git")
 (subpath "/Library/Developer/CommandLineTools/usr/libexec/git-core")
 (subpath (param "ESBUILD")))
"""


def run(cmd, tmp, cwd=ROOT):
    import psutil
    env = dict(HOME=str(tmp), USERPROFILE=str(tmp), LOCALAPPDATA=str(tmp / "local"),
               APPDATA=str(tmp / "roaming"), TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp),
               PATH="/Library/Developer/CommandLineTools/usr/bin:/usr/local/bin:/usr/bin:/bin",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", LANG="en_US.UTF-8",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="file", RUN_MCP_STDIO="1", npm_config_cache=str(tmp / "npm"),
               npm_config_offline="true", npm_config_update_notifier="false",
               GOMAXPROCS="1", RAYON_NUM_THREADS="1", UV_THREADPOOL_SIZE="1",
               NODE_OPTIONS="--max-old-space-size=240 --v8-pool-size=1")
    args = ["/usr/bin/sandbox-exec", "-p", PROFILE]
    for k, v in dict(ROOT=ROOT, VENV=Path(sys.prefix).resolve(), TMP=tmp, SCRIPT=SELF,
                     ESBUILD=UI / "node_modules/@esbuild").items():
        args.extend(["-D", f"{k}={v}"])
    start = time.monotonic()
    proc = subprocess.Popen(args + cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    target = psutil.Process(proc.pid)
    # Leave headroom for the supervisor and sample only our own job tree.
    peak = 0
    limit = None
    while True:
        try:
            data, _ = proc.communicate(timeout=0.04)
            break
        except subprocess.TimeoutExpired:
            try:
                rss = sum(p.memory_info().rss for p in [target, *target.children(recursive=True)])
                peak = max(peak, rss // (1024 * 1024))
            except psutil.NoSuchProcess:
                pass
            if peak >= 251 or time.monotonic() - start > 100:
                limit = "rss" if peak >= 251 else "timeout"
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                data, _ = proc.communicate()
                break
    info = dict(seconds=round(time.monotonic() - start, 3), code=proc.returncode, peak_mib=peak)
    if limit:
        info["limit"] = limit
        info["code"] = proc.returncode or (124 if limit == "timeout" else 137)
    return info, data.decode("utf8", "replace")


def execute(name, path, tmp, method):
    py = [sys.executable, "-B", "-X", "utf8"]
    if name.startswith("test_"):
        inventory = dict(cases(path))
        if method:
            inventory = {k: v for k, v in inventory.items() if k == method or k.endswith("." + method)}
            if len(inventory) != 1:
                raise SystemExit("Specify one known method")
        omit = {k: v for k, v in inventory.items() if v}
        selected = sorted(set(inventory) - omit.keys())
        row = dict(total=len(inventory), omitted=omit)
        if not selected:
            return row
        entry = ("import runpy,sys; w = runpy.run_path(sys.argv[1])['worker']; "
                 "raise SystemExit(w(sys.argv[2],sys.argv[3:]))")
        info, data = run(py + ["-I", "-c", entry, SELF, name, *selected], tmp)
        row.update(info)
        try:
            records = [line[5:] for line in data.splitlines() if line.startswith("WB30 ")]
            row.update(json.loads(records[-1]))
        except (ValueError, IndexError):
            row["collection_error"] = True
        counted = sum(row.get(k, 0) for k in ("passed", "failed", "errors", "skipped"))
        if len(selected) != counted or row.get("collection_error") or row.get("missing"):
            row["incomplete"] = True
        return row

    if path.suffix == ".py":
        cmd = py + [path] + (["--check"] if name == "guide" else [])
        info, data = run(cmd, tmp)
        if name == "verify_room_meter":
            counts = re.search(r"Native meter cases (\d+) errors (\d+) failures (\d+)", data)
            if counts:
                info["repeat"] = list(map(int, counts.groups()))
            else:
                info["incomplete"] = True
        if name == "verify_room_cache":
            match = re.search(r"PASS (\d+) packaged cabin files", data)
            if match:
                info["packaged_files"] = int(match[1])
        return info

    if name in ("contract", "types", "bundle"):
        # Run the package scripts directly to save memory. Keep dist read-only.
        folder = tmp / "ui"
        (tmp / "文档").symlink_to(UI.parent / "文档", target_is_directory=True)
        shutil.copytree(UI, folder, ignore=shutil.ignore_patterns("dist", "node_modules", ".claude"))
        (folder / "node_modules").symlink_to(UI / "node_modules", target_is_directory=True)
        cmd = {
            "contract": ["node", "tests/run-contract.mjs"],
            "types": ["node", "--jitless", "--single-threaded", "node_modules/typescript/bin/tsc", "-b"],
            "bundle": ["node", "--no-opt", "--single-threaded", "node_modules/vite/bin/vite.js",
                       "build", "--configLoader", "runner"],
        }[name]
        info, data = run(cmd, tmp, folder)
        if name == "contract":
            for k, label in (("total", "tests"), ("passed", "pass"), ("failed", "fail"), ("skipped", "skipped")):
                match = re.search(r"^# " + label + r" (\d+)\s*$", data, re.M)
                if match:
                    info[k] = int(match[1])
            if not info.get("total") or info.get("total") != info.get("passed"):
                info["incomplete"] = True
        return info
    return run(["node", "--expose-gc", path], tmp, UI)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True, help="Private scratch directory outside checkout")
    parser.add_argument("names", nargs="*", help="Module stem, test_module.test_method, or step name")
    args = parser.parse_args()
    if (sys.platform != "darwin" or sys.prefix == sys.base_prefix
            or not (CORE / "test_v6_backend.py").is_file()):
        parser.error("Requires macOS, isolated Python venv and repository root")
    if not Path("/usr/bin/sandbox-exec").is_file() or not importlib.util.find_spec("psutil"):
        parser.error("Requires sandbox-exec and psutil")
    if importlib.util.find_spec("PySide6"):
        parser.error("Use a venv without PySide6 to prevent desktop tests")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    scratch = args.work.resolve()
    if scratch.is_relative_to(ROOT):
        parser.error("Keep scratch outside repository")
    scratch.mkdir(parents=True, exist_ok=True)
    steps = {"test_v6_backend": CORE / "test_v6_backend.py", "guide": CORE / "model_guide.py",
             "contract": UI, "types": UI, "bundle": UI}
    for directory in (CORE, DESKTOP, UI / "tests"):
        for path in sorted(directory.glob("test_*.py")):
            if path.stem in steps and steps[path.stem] != path:
                parser.error("Duplicate module names across test directories")
            steps[path.stem] = path
    for path in sorted((UI / "tests").glob("room-*.test.mjs")):
        steps[path.name.split(".")[0]] = path
    for name in ("verify_room_cache", "verify_room_meter", "verify_rooms_data"):
        steps[name] = UI / "tests" / (name + ".py")
    steps["verify_canvas_history"] = UI / "tests/verify_canvas_history.mjs"
    steps["verify_resource_lifecycle"] = CORE / "verify_resource_lifecycle.py"
    steps["benchmark"] = ROOT / "工具/性能基准/任务与采集.py"
    bad = False
    for item in args.names or steps:
        name, _, method = item.partition(".")
        if name not in steps or (method and not name.startswith("test_")):
            parser.error("Unknown step")
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            row = execute(name, steps[name], Path(folder), method)
            print(json.dumps(dict(name=item, **row)), flush=True)
            bad |= bool(row.get("code") or row.get("incomplete")
                        or (args.names and row.get("code") is None))
    return int(bad)


if __name__ == "__main__":
    raise SystemExit(main())
