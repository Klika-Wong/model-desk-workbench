import os,sys,subprocess,shutil,stat,uuid,tempfile,json,ctypes as C
from pathlib import Path
import win32security as sec
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / '应用' / '协作核心'))
from windows_project_scope import identity,policy_file,profile,function,owner_policy
def grant(path,sid,mask):
    subprocess.run(["icacls",str(path),"/grant","*"+sid+":"+mask],check=True,stdout=subprocess.DEVNULL)
def literal(s):
    return '@"'+str(s).replace('"','""')+'"'
def plan(root,owner,paths,artifact):
    ident=identity(owner,root)
    sid=profile("Workbench.Scope."+ident)
    import ctypes.wintypes as W
    string=W.LPWSTR()
    adv=C.WinDLL("advapi32",use_last_error=True);k=C.WinDLL("kernel32",use_last_error=True)
    if not function(adv,"ConvertSidToStringSidW",W.BOOL,C.c_void_p,C.POINTER(W.LPWSTR))(sid,C.byref(string)):
        raise C.WinError(C.get_last_error())
    try: sidtext=string.value
    finally:
        function(k,"LocalFree",C.c_void_p,C.c_void_p)(C.cast(string,C.c_void_p))
        function(adv,"FreeSid",C.c_void_p,C.c_void_p)(sid)
    existing,dirs=set(),{root}
    for rel in paths:
        path=root/rel
        if not path.is_relative_to(root) or any(p.casefold()==".git" for p in rel.parts): raise ValueError("out of scope")
        st=path.lstat()
        if st.st_nlink!=1 or not stat.S_ISREG(st.st_mode) or st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("multi-link or special file in source manifest")
        existing.add(path)
        dirs.update(p for p in path.parents if p.is_relative_to(root))
    items=["D"+("" if p==root else str(p.relative_to(root))) for p in sorted(dirs,key=lambda p:len(p.parts))]
    items+=["F"+str(p.relative_to(root)) for p in sorted(existing)]
    constants='class ApprovedScope {public const string Root='+literal(root)+'; public const string Sid='+literal(sidtext)+'; public static readonly string[] Items={'+','.join(literal(p) for p in items)+'};}'
    cs=artifact/"Targets.cs";cs.write_text(constants,"utf-8-sig")
    exe=artifact/"SetWorktreeAccess.exe"
    compiler=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(compiler),"/nologo","/target:winexe","/out:"+str(exe),str(Path(__file__).with_name("SetProjectScope.cs")),str(cs)],check=True)
    return exe,sidtext,len(dirs),len(existing)
def enroll(owner,root):
    from worktree_runner import project_workdirs
    assert root in project_workdirs(owner) and (root/".git").is_file()
    out=subprocess.run(["git","-c","safe.directory="+root.as_posix(),"-c","core.fsmonitor=false","-C",str(root),"ls-files","--cached","-z"],capture_output=True,check=True).stdout
    paths=[Path(s.decode("utf-8")) for s in out.split(b"\0") if s]
    artifact=Path(tempfile.mkdtemp(prefix="wb-enroll-source-"))
    exe,sid,dirs,files=plan(root,owner,paths,artifact)
    print("immutable helper",exe,"eligible source files",files,"directories",dirs,flush=True)
    policy=policy_file(owner,root)
    policy.parent.mkdir(parents=True,exist_ok=True)
    binary=policy.parent/"bin"/"agy.exe";binary.parent.mkdir(exist_ok=True)
    if binary.exists():raise FileExistsError("pilot runtime already provisioned")
    shutil.copyfile(Path(os.environ["LOCALAPPDATA"])/"agy/bin/agy.exe",binary)
    grant(binary.parent,sid,"(OI)(CI)(RX)")
    home=policy.parent/"profile";home.mkdir()
    for name in ["roaming","local","temp"]: (home/name).mkdir()
    grant(home,sid,"(OI)(CI)(M)")
    # Activate the closed-by-default launch path before the filesystem grant.
    policy.write_text("Windows AppContainer pilot\n",encoding="utf8")
    marker=owner_policy(owner)
    marker.parent.mkdir(parents=True,exist_ok=True)
    marker.touch(exist_ok=True)
    return exe


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description="Prepare a project-specific AppContainer runtime and a fixed-manifest ACL helper. Run the resulting helper only after reviewing the source list.")
    parser.add_argument("project",type=Path)
    parser.add_argument("workdir",type=Path)
    opts=parser.parse_args()
    enroll(opts.project.resolve(strict=True),opts.workdir.resolve(strict=True))
