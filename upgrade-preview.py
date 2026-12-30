import sys, os, tempfile, json
from pathlib import Path
from zipfile import ZipFile
import subprocess, hashlib
if len(sys.argv)==3:
    root=Path(sys.argv[1])
    import native_relay as relay
    from project_connector import Exchange
    from task_dialogue import Turn
    from v6_store import V6Store
    assert relay.registry().is_relative_to(root)
    project=root/"临时项目"
    phase=sys.argv[2]
    if phase=="create":
        project.mkdir()
        (project/"demo.txt").write_text("sample")
        task=Exchange(project).enqueue("晨间清单","check",["demo.txt"],["ok"])["id"]
        (root/"task").write_text(task)
    task=(root/"task").read_text()
    store=V6Store(project)
    data=dict(project=str(project),task_id=task,source="codex",client="workbuddy")
    def manage(act):
        cur=relay.manage(store,dict(data,action="status"))
        return relay.manage(store,dict(data,action=act,revision=cur["revision"]))
    def read(anchor="继续"):
        return relay.resume("workbuddy",anchor)
    if phase=="create":
        t=Turn(store,task,"codex","model","下一步",{})
        t.bind("fixture")
        t.visible("handoff proof")
        t.finish("completed")
        assert read()["state"]=="none"
        manage("share")
        assert read()["items"][0]["answer"]=="handoff proof"
        manage("archive")
        assert read()["state"]=="none"
    if phase=="upgrade":
        assert read()["state"]=="none"
        manage("restore")
        assert read("继续〈晨间清单〉")["items"][0]["answer"]=="handoff proof"
        assert relay.resume("antigravity","继续")["state"]=="none"
    if phase=="restart":
        assert read("resume 晨间清单")["items"][0]["answer"]=="handoff proof"
        manage("revoke")
        assert read()["state"]=="none"
    if phase=="rollback":
        assert read()["state"]=="none"
    print(phase,"PASS",flush=True)
else:
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp).resolve()
        versions=[]
        for index,path in enumerate(sys.argv[1:3]):
            with ZipFile(path) as z:
                assert z.testzip() is None
                assert all('..' not in Path(n).parts and not Path(n).is_absolute() for n in z.namelist())
                z.extractall(folder)
                package=folder / z.namelist()[0].split("/")[0]
                assert (package/"启动工作台.cmd").is_file() and (package/"应用/前端v6/dist/index.html").is_file()
                if index:
                    assert json.loads((package/"应用/前端v6/package.json").read_text(encoding="utf8"))["version"]=="6.1.0-preview.3"
                    entries={e.split(b"\t",1)[1].decode():e.split(b"\t",1)[0].split()[-1].decode() for e in subprocess.check_output(["git","ls-tree","-r","-z",sys.argv[3]]).split(b"\0") if e}
                    assert set(entries)=={n.split("/",1)[1] for n in z.namelist() if not n.endswith("/")}
                    for name,oid in entries.items():
                        b=(package/name).read_bytes()
                        assert hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest()==oid,name
                    print("ZIP verified",len(entries),flush=True)
                versions.append(package)
        for index,phase in enumerate(("create","upgrade","restart","rollback")):
            package=versions[int(index in (1,2))]
            env=dict(os.environ,PYTHONPATH=str(package/"应用/协作核心"))
            for key in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","CODEX_HOME","XDG_CONFIG_HOME"):
                env[key]=str(folder)
            subprocess.run([sys.executable,__file__,folder,phase],cwd=folder,env=env,check=True,timeout=90)
