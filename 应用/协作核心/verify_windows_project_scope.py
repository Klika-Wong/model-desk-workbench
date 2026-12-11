"""Explicit Windows integration check. All writes use unique temporary test files."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import uuid

import windows_project_scope as scope


def check_boundaries(owner, worktree, sibling):
    import ctypes as C
    import msvcrt
    from worktree_runner import project_workdirs
    if worktree not in project_workdirs(owner) or not scope.required(owner, worktree):
        raise ValueError("Select an enrolled linked checkout")
    common = subprocess.check_output(["git", "-C", str(owner), "rev-parse", "--path-format=absolute",
                                      "--git-common-dir"], text=True).strip()
    paths = [("parent", worktree.parent), ("sibling", sibling), ("shared-git", Path(common))]
    if any(p.is_relative_to(worktree) or not p.is_dir() for _, p in paths):
        raise ValueError("Invalid boundary fixture directory")
    identity = scope.identity(owner, worktree)
    sid = scope.profile("Workbench.Scope." + identity)
    home = scope.policy_file(owner, worktree).parent / "profile"
    exe = str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe")
    # cmd builtins are used only for this explicit test, never for host or model input.
    # Reject all shell expansion and quoting characters; allow only plain absolute paths.
    for p in [worktree, *[folder for _, folder in paths]]:
        if not all(ch.isalnum() or ch in "\\:/._-" for ch in str(p)):
            raise ValueError("This diagnostic requires plain paths without shell metacharacters")
    try:
        with ExitStack() as stack:
            handles = []
            for mode in ("rb","wb","wb"):
                stream = stack.enter_context(open(os.devnull, mode))
                os.set_inheritable(stream.fileno(), True)
                handles.append(msvcrt.get_osfhandle(stream.fileno()))
            def command(line):
                return scope.run_child(sid, worktree, [exe, "/D", "/Q", "/V:OFF", "/C", line], home, handles)
            def fixture(folder):
                p = folder / ("wb-scope-check-" + uuid.uuid4().hex + ".tmp")
                with p.open("xb") as f:
                    f.write(os.urandom(24))
                stack.callback(p.unlink, missing_ok=True)
                return p
            local = fixture(worktree)
            received = fixture(worktree)
            before = local.read_bytes()
            assert command("copy /b /y "+str(local)+" "+str(received)) == 0
            assert received.read_bytes() == before
            assert command("echo local>>"+str(local)) == 0 and local.read_bytes()!=before
            # Also read a pre-existing tracked source, without modifying it.
            tracked = subprocess.check_output(["git","-c","safe.directory="+worktree.as_posix(),
                "-c","core.fsmonitor=false","-C",str(worktree),"ls-files","-z"]).split(b"\0")
            sample = next(worktree / os.fsdecode(f) for f in tracked if f and
                all(chr(b).isalnum() or chr(b) in "/._-" for b in f) and len(f)<100 and
                (worktree / os.fsdecode(f)).is_file() and (worktree / os.fsdecode(f)).stat().st_size in range(1,65536))
            assert command("copy /b /y "+str(sample)+" "+str(received)) == 0
            assert hashlib.sha256(received.read_bytes()).digest() == hashlib.sha256(sample.read_bytes()).digest()
            print("worktree: existing source read, new file read/write passed")
            for label, folder in paths:
                external = fixture(folder)
                before = external.read_bytes()
                received.write_bytes(b"unchanged")
                assert command("copy /b /y "+str(external)+" "+str(received)) != 0
                assert received.read_bytes()!=before
                assert command("echo external>>"+str(external)) != 0 and external.read_bytes()==before
                print(label+": read/write denied")
    finally:
        scope.function(C.WinDLL("advapi32"), "FreeSid", C.c_void_p, C.c_void_p)(sid)


if __name__ == "__main__":
    check_boundaries(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))

