"""Conservative scheduling and request scoping for V6 development stages."""
import os
import re
import uuid
import json
import hashlib
from pathlib import Path
from task_policy import artifact, task_root
from v6_store import dependencies
import worktree_runner as trees

def active():
    return os.environ.get("WORKBENCH_STAGE_AUTO","1")!="0"

def contract(stage, marker):
    return marker in (line.strip() for line in stage["prompt"].splitlines()[:3])

def peer(run, first):
    """Only independently declared, new file outputs in clean worktrees."""
    limits=run.get("execution_policy",{})
    if (not active() or not run.get("isolate_worktree") or not run.get("auto_start")
        or any(limits.get(k) for k in ("read_only","explicit_inputs","process_isolation"))
        or run.get("allow_failover") or not run.get("worktree_path")
        or any(s["state"] not in ("ready","waiting") for s in run["stages"])):
        return
    from memory_guard import admit
    try:admit(384)
    except (ValueError,OSError):return
    ready=[s for s in run["stages"] if s["state"]=="ready"]
    if len(ready)<2 or ready[0]["stage_id"]!=first["stage_id"]:return
    seen=set()
    for s in ready[:2]:
        if (s["host"]!="codex" or dependencies(s) or s.get("attempt")!=1
            or not contract(s,"[独立产物]") or not s["expected_artifacts"]):return
        for rel in s["expected_artifacts"]:
            path=Path(rel)
            if (path.as_posix()!=rel or any(not re.fullmatch(r"[\w-][\w.-]{0,126}",part)
                or Path(part).is_reserved() for part in path.parts)
                or rel.casefold() in seen or os.path.lexists(Path(run["worktree_path"])/rel)
                or not (Path(run["worktree_path"])/path.parent).is_dir()):return
            artifact(Path(run["worktree_path"]),rel)
            seen.add(rel.casefold())
    return ready[1]

def route_text(stage, text):
    # No inference from natural language. Unmarked/ambiguous material remains intact.
    if not active():return text
    tags=re.findall(r'(?m)^\[stage:([\w-]{1,64})\][ \t]*\r?$',text)
    if not tags or len(tags)!=len(set(tags)) or len(tags)!=text.count('[stage:'):return text
    selected=set(re.findall(r'\[stage:([\w-]{1,64})\]',stage["prompt"]))
    if not selected or not selected.issubset(tags) or not (selected-{'all'}):return text
    parts=re.split(r'(?m)(?=^\[stage:[\w-]{1,64}\][ \t]*\r?$)',text)
    if len(parts)!=len(tags)+1:return text
    return parts[0]+''.join(chunk for tag,chunk in zip(tags,parts[1:]) if tag in selected or tag=='all')

def predecessor(run,s):
    limits=run.get('execution_policy',{})
    if (not active() or s["host"]!="codex" or len(dependencies(s))!=1 or s.get('attempt')!=1
        or run.get("allow_failover") or not run.get("isolate_worktree") or not s["expected_artifacts"]
        or any(limits.get(k) for k in ("read_only","explicit_inputs","process_isolation"))):return
    prev=next((p for p in run["stages"] if p["stage_id"] in dependencies(s)),None)
    if (not prev or prev["state"]!="accepted" or prev.get("lane") or not prev.get("acceptance_receipt")
        or prev.get('recovery_log') or prev.get('attempt')!=1
        or not contract(s,"[沿用上游会话]")
        or any(s[k]!=prev[k] for k in ("host","model","effort","expected_artifacts","context_block_ids"))
        or sum(prev["stage_id"] in dependencies(x) for x in run["stages"])!=1):return
    from artifact_acceptance import inspect_artifacts
    try:
        if inspect_artifacts(Path(run["worktree_path"]),s["expected_artifacts"])!=prev["acceptance_receipt"].get("artifacts"):return
    except (OSError,ValueError):return
    return prev

def clean_at(folder,base):
    return (trees._git(folder,'rev-parse','HEAD').stdout.strip()==base and
            not trees._git(folder,'status','--porcelain','--untracked-files=all').stdout)

def prior_turn(db,task,prior,model,scope,blocks):
    # Cross-stage reuse is narrower than retrying the very same stage.
    if not active() or task.partition(':')[0]!=prior.partition(':')[0] or task==prior:return
    row=db.execute("""SELECT seq,status,native,receipt,model,scope,context_metrics,usage
        FROM task_dialogue_turns WHERE task=? AND host='codex' AND role='implement'
        AND status!='not_sent' ORDER BY seq DESC LIMIT 1""",(prior,)).fetchone()
    if not row or row['status']!='completed' or not row['native'] or row['model']!=model or row['scope']!=scope:return
    if db.execute("SELECT 1 FROM task_dialogue_turns WHERE native=? AND seq>? LIMIT 1",
                  (row['native'],row['seq'])).fetchone():return
    old=json.loads(row['receipt'])
    current={k:hashlib.sha256(v.encode()).hexdigest() for k,v in blocks.items()
             if not k.startswith("upstream/") and k!="goal"}
    if {k:v for k,v in old.items() if k!="goal"}!=current:return
    from v6_runner import codex_usage_before_resume
    usage=json.loads(row['usage'])
    totals=codex_usage_before_resume(row['native'])
    if not all(type(usage.get(k)) is int and usage[k]==totals.get(k)
               for k in ('input_tokens','output_tokens')):return
    return row

def make_lane(project,run):
    dest=task_root(project,run,executing=True)
    base=run.get("base_commit")
    if not base or not clean_at(dest,base):return
    lane_id="lane-"+uuid.uuid4().hex[:18]
    data=trees.create_task_worktree(project,lane_id)
    lane=dict(run_id=lane_id,worktree_path=data["path"],worktree_branch=data["branch"],isolate_worktree=True)
    source=task_root(project,lane,executing=True)
    if not clean_at(source,base):raise ValueError("并发分支基线已变化，请核对 "+lane_id)
    return lane

def publish(project,run,stage,lane,cancel):
    """Copy declared new files only. Never replace a file or automatically merge a branch."""
    src=task_root(project,lane,executing=True)
    dest=task_root(project,run,executing=True)
    base=run['base_commit']
    files=stage['expected_artifacts']
    if trees._git(src,'rev-parse','HEAD').stdout.strip()!=base or trees._git(dest,'rev-parse','HEAD').stdout.strip()!=base:
        raise ValueError('并行开发期间基线改变')
    changed=trees._git(src,'diff','--name-only','-z',base).stdout
    new=set(trees._git(src,'ls-files','--others','-z').stdout.split('\0'))-{''}
    if changed or new!=set(files):raise ValueError('独立分支改动超出声明或缺少产物')
    paths=[(artifact(src,f),artifact(dest,f)) for f in files]
    if (any(a.is_symlink() or not a.is_file() or a.stat().st_size>2_000_000 or os.path.lexists(b) for a,b in paths)
            or any(trees._git(dest,'check-ignore','--',f,check=False).returncode!=1 for f in files)):
        raise ValueError('产物冲突、异常或过大，请手动验收')
    for source,target in paths:
        if cancel.is_set():raise ValueError('停止汇入独立产物')
        content=source.read_bytes()
        with target.open('xb') as f:f.write(content)
        if target.read_bytes()!=content:raise ValueError('写入后内容不一致')

def release_copy(project,run,stage,lane):
    """Only remove our duplicate regular files. Git must refuse any dirty checkout."""
    src=task_root(project,lane,executing=True)
    dest=task_root(project,run,executing=True)
    base=run['base_commit']
    paths=[(artifact(src,f),artifact(dest,f)) for f in stage["expected_artifacts"]]
    if trees._git(src,'rev-parse','HEAD').stdout.strip()!=base:return False
    if set(trees._git(src,'ls-files','--others','-z').stdout.split('\0'))-{''}!=set(stage["expected_artifacts"]):return False
    for a,b in paths:
        if not a.is_file() or not b.is_file() or a.is_symlink() or b.is_symlink() or a.read_bytes()!=b.read_bytes():return False
    for a,b in paths:
        if a.read_bytes()!=b.read_bytes():return False
        a.unlink()
    trees.discard_worktree(project,lane["run_id"],merged=True,merged_into=base,expected_commit=base)
    return True
