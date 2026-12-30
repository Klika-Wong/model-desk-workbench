"""Run on an empty disposable Windows runner without client credentials."""
import os, sys, time, subprocess, pathlib, re, json, tempfile
root = pathlib.Path.cwd()
core = root / "应用/协作核心"
files = sorted(core.glob("test_*.py"))
group = sys.argv[1]
if group == 'integration':
    selected = [core/"test_v6_backend.py"]
    for d in ("应用/桌面程序","应用/前端v6/tests","工具/接续验收"):
        selected.extend(sorted((root/d).glob("test_*.py")))
else:
    selected = [p for p in files if p.name != "test_v6_backend.py"][int(group=="core-b")::2]
failed = False
def run(name, args, timeout=240):
    global failed
    start = time.monotonic()
    env = os.environ.copy()
    env["PYTHONPATH"]=str(core)
    env["TEMP"]=env["TMP"]=str(pathlib.Path(env["RUNNER_TEMP"]).resolve())
    proc = subprocess.Popen([sys.executable,"-X","utf8",*args],env=env,
                            stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    try:
        out = proc.communicate(timeout=timeout)[0].decode("utf8","replace")
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill","/T","/F","/PID",str(proc.pid)],capture_output=True)
        print("TIMEOUT",name,timeout,flush=True)
        failed=True
        return
    test = "-m" in args
    total = re.findall(r"^Ran (\d+) tests?",out,re.M)
    stats = re.findall(r"^(?:OK|FAILED)(?: \([^\n]*\))?",out,re.M)
    ok = proc.returncode==0 and (not test or bool(total and int(total[-1])))
    print("RESULT",name, total[-1] if total else "-", stats[-1] if stats else "-",round(time.monotonic()-start,1),proc.returncode,flush=True)
    for line in out.splitlines():
        if line.startswith(("ERROR: ","FAIL: ")) or " ... skipped " in line:
            print(line[:200])
    if not ok:
        failed=True
        for line in out.splitlines()[-85:]:
            if re.match(r"^(?:[\w.]+: |\w*(?:Error|Exception)|  File |    self\.assert)",line):
                print(line.replace(str(root),"<root>")[:300])
for p in selected:
    if p.name not in ["test_antigravity_switch.py","test_gateway_stream_cancel.py","test_gemini_turn_model.py","test_guardian_meter.py","test_remote_cancellation.py","test_report_integration_independent.py","test_roots_concurrency.py","test_scoped_file_read.py","test_shell_alignment.py","test_task_benefit.py","test_task_dialogue.py","test_usage_import.py","test_workspace_hub.py","test_worktree_and_desktop.py","test_desktop_chat_ticket.py","test_gateway_boundaries.py","test_gemini_transport.py","test_ledger_route.py","test_network_concurrency.py","test_pipeline_lifecycle.py","test_project_onboarding.py","test_rc_ledger.py","test_shared_memory.py","test_usage_pipeline_independent.py","test_workbuddy_layout.py"]: continue
    run(p.name,["-m","unittest","discover","-v","-s",str(p.parent),"-p",p.name],1200 if p.name=="test_v6_backend.py" else 240)
if group=="integration":
    for script,flags in [("应用/协作核心/model_guide.py",["--check"]),("工具/接续验收/verify_stdio.py",[]),("应用/协作核心/verify_resource_lifecycle.py",[]),("应用/协作核心/verify_v6_workflow.py",[])]:
        run(script,[script,*flags],420)
sys.exit(int(failed))
