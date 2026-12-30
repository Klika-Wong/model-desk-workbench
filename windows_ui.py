import sys, os, pathlib, time, subprocess, re
from pathlib import Path
os.environ["PYTHONPATH"]=os.pathsep.join(str(p.resolve()) for p in [Path("../协作核心"), Path("../桌面程序"), Path("tests")])
os.environ["TMP"]=os.environ["TEMP"]=os.environ["RUNNER_TEMP"]
scripts=[]
for p in sorted(Path("tests").glob("verify*.py")):
    if p.stem in ("verify_renderer_standby","verify_scoped_file_approval"): continue
    args={"verify_project_cycles":["4"], "verify_idle_window":["--smoke"]}.get(p.stem,[])
    scripts.append([sys.executable,str(p),"dist",*args])
    if p.stem=="verify_canvas_navigation":
        scripts.extend([[sys.executable,str(p),"dist",x] for x in ["revision","leave","overlay","navigation"]])
    if p.stem=="verify_idle_window":
        scripts.append([sys.executable,str(p),"dist","--standby"])
if sys.argv[1]=="nodes":
    scripts=[["node",str(p)] for p in sorted(Path("tests").glob("*.test.mjs")) if p.name!="contract.test.mjs"]
    scripts.extend([["node","--expose-gc","tests/verify_canvas_history.mjs"],["node","--test","tests/verify_d02_review_panel.mjs"]])
else:
    scripts=scripts[int(sys.argv[1])::5]
error=False
for cmd in scripts:
    start=time.monotonic()
    env=os.environ.copy()
    if any("verify_session_save" in str(x) for x in cmd): env["QT_QPA_PLATFORM"]="windows"
    p=subprocess.Popen(cmd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    try:
        log=p.communicate(timeout=220)[0].decode("utf8","replace")
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill","/F","/T","/PID",str(p.pid)],capture_output=True)
        error=True
        print("TIMEOUT",cmd[1:],flush=True)
        continue
    print("VERIFY",cmd[1:],p.returncode,round(time.monotonic()-start,1),flush=True)
    if p.returncode:
        error=True
        for line in log.splitlines()[-55:]:
            if re.match(r"^(?:  File |AssertionError|ModuleNotFoundError|NameError|TypeError|IndexError|TimeoutError|ImportError|FileNotFoundError|RuntimeError|Error |not ok|ReferenceError)",line):
                if not re.search("nonce|token|password|secret|key=|cookie|auth",line,re.I):
                    print(line[:160])
    else:
        for line in log.splitlines():
            if re.match(r"^# (?:tests|pass|skip|fail)",line): print(line[:80])
sys.exit(int(error))
