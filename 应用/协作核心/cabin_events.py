"""Read-only event translation per project and multi-project routing. No model calls and no writes."""
import collections
import contextlib
import datetime
import json
import re
import secrets
import os
import shutil
import subprocess
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

FRESH = 180
ERRORS = (ValueError, KeyError, OSError, TypeError, AttributeError, OverflowError, sqlite3.Error)
LEGS = {"codex":"Codex", "opencode":"OpenCode", "workbuddy":"WorkBuddy", "claude":"Claude Code",
        "gemini":"Gemini", "ollama":"Ollama","antigravity":"Antigravity"}
IMAGE = {".jpg",".jpeg",".webp",".png",".bmp",".gif",".svg",".avif"}
CODE = {".js",".jsx",".ts",".tsx",".py",".ps1",".cpp",".h",".go",".cs",".java",".rs",".vue",
        ".css",".html",".sql",".c",".kt",".swift",".sh",".cjs",".mjs",".lua",".php",".rb",".svelte"}
LABEL = {"image":"读图","code":"写代码","edit":"改文件","read":"读文件","command":"运行命令",
         "search":"检索","review":"复核","work":"执行中","tool":"调用工具","start":"开始任务",
         "idle":"休息","unknown":"状态待确认","end":"任务结束","stop":"已中断","error":"执行失败",
         "submitted":"待验收","blocked":"已阻塞","returned":"已退回","pending_recovery":"待恢复"}
FINISHED = {"image":"已读图","code":"已改代码","edit":"已改文件","read":"已读文件","command":"命令结束",
            "search":"检索结束","review":"复核结束","tool":"工具结束"}
def stamp(x):
    if isinstance(x,(float,int)):
        return int(x/1000 if x>1e11 else x)
    if isinstance(x,str) and x:
        try:return int(datetime.datetime.fromisoformat(x.replace("Z","+00:00")).timestamp())
        except (ValueError,OverflowError):pass
    return 0

def clean(s,limit=64):
    if not isinstance(s,str):return ""
    if re.search(r"(?i)https?://|[\\/]users[\\/]|[a-z]:[\\/]|@|(?:sk-|ghp_|github_pat_|eyJ|bearer |password|cookie|api[_ -]?key|private key|token=|secret|密码|密钥|令牌)|[a-zA-Z0-9_=-]{32,}",s):
        return ""
    return re.sub(r"[\x00-\x1f\x7f<>]"," ",s).strip()[:limit]

def leaf(path):
    if not isinstance(path,str):return ""
    if path.lower().startswith("file:///"):
        path=unquote(urlsplit(path).path)
    if "://" in path:return ""
    name=path.replace("\\","/").rsplit("/",1)[-1]
    if name.startswith(".") or Path(name).suffix.lower() in {".env",".pem",".key",".pfx",".kdbx"}:return ""
    return clean(name)

def kind_of(name,path=""):
    name=str(name).lower().split(".")[-1]
    ext=Path(path).suffix.lower()
    if name in {"view_image","imageview","read_image","viewimage","open_image"}:return "image"
    if name in {"read","read_file","readfile"}:return "image" if ext in IMAGE else "read"
    if name in {"apply_patch","filechange","write_file","edit","patch","write","multiedit","edit_file"}:
        return "code" if ext in CODE else "edit"
    if name in {"exec_command","commandexecution","shell","bash","powershell","execute","run_command"}:return "command"
    if name in {"search","grep","glob","websearch","web_search"}:return "search"
    if name in {"review","code_review"}:return "review"
    return "tool"

def target(args):
    if isinstance(args,dict):
        return leaf(args.get("filePath") or args.get("path") or args.get("file_path"))
    return ""

def event(kind,at,item="",failed=False):
    return dict(kind=kind,at=at,target=item,failed=failed,
                text=(LABEL.get(kind,"执行")+"失败" if failed else FINISHED.get(kind,LABEL[kind])))
def agent(host,model,effort,at,phase,action,items,source,task=""):
    level=str(effort or "").lower()
    return dict(host=LEGS.get(str(host).lower(),clean(host,24) or "工作台"),
                model=clean(model) or "型号未知",provider="",effort=level if level in
                {"low","medium","high","xhigh","minimal","max","none","default","auto"} else "",
                source=source,stamp=at,phase=phase,action=action,label=LABEL[action],
                items=items[:8],task=clean(task),levels=[],modalities=[],window=None)

def sql(path):
    if not path.is_file() or path.is_symlink():raise FileNotFoundError
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.25)
    db.execute("pragma query_only=on")
    return contextlib.closing(db)

def scope(project):
    p=project.resolve().as_posix().rstrip("/")
    return (p,"//?/"+p)

class Tail:
    """Only cache the reduced event state. Never keep raw lines, arguments or outputs."""
    def __init__(self):
        self.offset=0
        self.file_id=None
        self.reset()

    def reset(self):
        self.started=None
        self.turn=None
        self.at=0
        self.pending={}
        self.completed=collections.deque(maxlen=48)
        self.items=collections.deque(maxlen=24)
        self.skip=False

    def add(self,kind,at,item="",failed=False,handle=None):
        last=self.items[0] if self.items else {}
        if handle:
            if handle in self.completed:return
            self.completed.append(handle)
        elif last.get("kind")==kind and last.get("target")==item and at-last["at"]<=1 and failed==last.get("failed"):return
        self.items.appendleft(dict(event(kind,at,item,failed),seq=self.offset))

    def ingest(self,raw):
        # Filter the framing fields before decoding anything. Skip messages, reasoning, and tool output.
        if len(raw)>1500000:return
        prefix=raw[:520]
        if b'"event_msg"' not in prefix and b'"response_item"' not in prefix:return
        if not re.search(rb'"type"\s*:\s*"(?:task_started|task_complete|turn_aborted|task_aborted|turn_completed|item_started|item_completed|function_call|custom_tool_call|function_call_output|custom_tool_call_output|exec_command_begin|exec_command_end|patch_apply_begin|patch_apply_end)"',prefix):return
        if re.search(rb'"type"\s*:\s*"(?:Reasoning|AgentMessage|UserMessage|reasoning|message)"',prefix):return
        # Output payloads are deliberately ignored. Extract only their call handle and timestamp.
        if re.search(rb'"type"\s*:\s*"(?:custom_tool_call_output|function_call_output)"',prefix):
            cid=re.search(rb'"call_id"\s*:\s*"([\w-]+)"',prefix)
            if cid:self.pending.pop(cid[1].decode("ascii"),None)
            return
        doc=json.loads(raw)
        p=doc["payload"];typ=p["type"];at=stamp(doc["timestamp"])
        if at<=0 or at<self.at:return
        if doc["type"]=="event_msg":
            if typ=="task_started":
                self.turn=p.get("turn_id")
                self.started=True;self.pending.clear();self.at=at;self.add("start",at);return
            if self.turn and p.get("turn_id") and self.turn!=p["turn_id"]:return
            if typ in {"task_complete","turn_completed","task_aborted","turn_aborted"}:
                self.started=False;self.pending.clear();self.at=at
                self.add("end" if typ in {"task_complete","turn_completed"} else "stop",at);return
            if typ in {"item_completed","item_started"}:
                a=p["item"];name=a.get("type")
                if name not in {"ImageView","FileChange","CommandExecution","McpToolCall","WebSearch"}:return
                if name=="McpToolCall":name=a.get("tool")
                handle=a.get("id")
                begin=typ=="item_started"
            elif typ in {"exec_command_begin","exec_command_end","patch_apply_begin","patch_apply_end"}:
                a=p;name="exec_command" if typ.startswith("exec") else "apply_patch"
                handle=p.get("call_id");begin=typ.endswith("begin")
            else:return
            item=target(a)
            # Only allow file leaves and enumerated actions, never command text or tool payloads.
            if a.get("type")=="McpToolCall":
                args=a.get("arguments")
                if isinstance(args,str) and len(args)<4096:
                    with contextlib.suppress(ValueError):args=json.loads(args)
                if kind_of(name) in {"read","edit","image"}:item=target(args)
            if name in ("CommandExecution","exec_command"):
                parsed=a.get("parsed_cmd")
                if isinstance(parsed,list) and len(parsed)==1 and isinstance(parsed[0],dict):
                    op=parsed[0].get("type")
                    if op=="read":
                        name="read_file";item=target(parsed[0])
                    elif op=="search":name="search"
            changes=a.get("changes")
            if isinstance(changes,dict) and changes:
                names=[leaf(k) for k in changes]
                item=next((n for n in names if Path(n).suffix.lower() in CODE),names[0])
            kind=kind_of(name,item)
            if begin:
                if handle:self.pending[handle]=(kind,item,at)
                self.started=True
            else:
                self.pending.pop(handle,None)
                failed=a.get("exit_code") not in (0,None) or a.get("status") in ("failed","declined","error","cancelled") or a.get("success") is False
                self.add(kind,at,item,failed,handle)
            self.at=at
        elif typ in ("function_call","custom_tool_call"):
            name=p.get("name")
            if not name or not p.get("call_id"):return
            # Nested wrappers do not prove any specific action. Do not interpret scripts or prompts.
            path=""
            if name in {"view_image","read_image","read_file","write_file","edit_file"}:
                args=p.get("arguments","")
                if isinstance(args,str) and len(args)<4096:
                    with contextlib.suppress(ValueError):path=target(json.loads(args))
            self.pending[p["call_id"]]=(kind_of(name,path),path,at)
            if len(self.pending)>24:self.pending.pop(next(iter(self.pending)))
            self.at=at

    def prior_boundary(self,f,end):
        # The start of a long turn can precede the recent event window (large images).
        # Search only for line headers. No previous chat or reasoning payload is decoded.
        floor=max(0,end-64*1024*1024)
        boundary=re.compile(rb'"type"\s*:\s*"(task_started|task_complete|turn_completed|task_aborted|turn_aborted)"')
        while end>floor:
            pos=max(floor,end-1024*1024)
            f.seek(pos)
            chunk=f.read(end-pos+320)
            j=len(chunk)
            while True:
                j=chunk.rfind(b'"event_msg"',0,j)
                if j<0:break
                begin=chunk.rfind(b'\n',max(0,j-150),j)+1
                if begin==0 and pos!=0:continue
                if not chunk[begin:j].startswith(b'{"timestamp"'):continue
                m=boundary.search(chunk[j:j+180])
                if m:
                    self.started=m[1]==b"task_started"
                    return
            end=pos
    def read(self,path,now):
        st=path.stat()
        if self.file_id!=st.st_ino or self.offset>st.st_size:
            self.offset=0;self.file_id=st.st_ino;self.reset()
        if st.st_size>self.offset:
            with path.open("rb") as f:
                cutoff=None
                if st.st_size-self.offset>4*1024*1024:
                    self.reset();self.offset=st.st_size-4*1024*1024;self.skip=True;cutoff=self.offset
                f.seek(self.offset)
                while f.tell()<st.st_size:
                    raw=f.readline(min(1500001,st.st_size-f.tell()))
                    if not raw.endswith(b"\n"):
                        if len(raw)>1500000:self.skip=True;self.offset=f.tell();continue
                        break
                    self.offset=f.tell()
                    if not self.skip:
                        with contextlib.suppress(*ERRORS):self.ingest(raw)
                    self.skip=False
                if cutoff and self.started is None:self.prior_boundary(f,cutoff)
        phase="idle" if self.started is False else "unknown"
        act=phase;task=""
        if self.started and -10<=now-self.at<=FRESH:
            phase="busy"
            act,task,_=next((x for x in reversed(self.pending.values()) if now-x[2]<=FRESH),("work","",self.at))
        items=list(self.items)
        # Frequent terminal commands should not erase recent image and edit receipts.
        keep=items[:4]+[x for x in items[4:] if x["kind"] in ("code","edit","image")][:4]
        return (phase,act,keep,task)

def project_filter(project):
    """Match only this project and its descendants, including extended Windows paths."""
    base=project.resolve()
    key=os.path.normcase(str(base))
    def match(value):
        if not isinstance(value,str):return 0
        value=value.replace("\\","/").removeprefix("//?/")
        normalized=os.path.normcase(os.path.normpath(value))
        if normalized==key:return 1
        if not normalized.startswith(key+os.sep):return 0
        if normalized[len(key)+1:].split(os.sep)[0] in {".git",".tmp","node_modules"}:return 0
        try:return int(Path(value).resolve().is_relative_to(base))
        except (ValueError,RuntimeError,OSError):return 0
    return match

def archived_state(path):
    """Never unpack a transcript to disk or pass it to the page."""
    node=shutil.which("node")
    if not node or path.stat().st_size>64*1024*1024:raise ValueError
    with path.open("rb") as stream:
        out=subprocess.run([node,str(Path(__file__).with_name("cabin_archive.cjs"))],
            stdin=stream,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,
            timeout=3,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    last=json.loads(out.stdout)
    if not last or last["type"]=="task_started":return 0,"unknown",[]
    at=stamp(last["time"])
    return at,"idle",[event("end" if last["type"] in ("task_complete","turn_completed") else "stop",at)]

class Monitor:
    def __init__(self,project,home):
        self.project=project
        self.home=home
        self.root=project/".workbench-connector"
        self.ids={};self.tails={};self.lock=threading.Lock()
        self.sources={}
        self.catalog={};self.catalog_stamp=None
        self.match=project_filter(project)
        self.archives={}

    def put(self,key,r):
        # Random per-reader handles keep native session IDs out of the browser.
        if key not in self.ids:self.ids[key]=secrets.token_hex(6)
        r["key"]=self.ids[key]
        self.agents.append(r)

    def native_catalog(self):
        file=self.home/".codex/models_cache.json"
        try:
            changed=file.stat().st_mtime_ns
            if changed==self.catalog_stamp:return
            with file.open(encoding="utf-8-sig") as h:models=json.load(h)["models"]
            allowed={"text":"文字","image":"图片","audio":"音频","video":"视频"}
            self.catalog={m["slug"]:dict(window=m.get("context_window") if type(m.get("context_window")) is int else None,
                modalities=[allowed[s] for s in m.get("input_modalities",[]) if s in allowed]) for m in models}
            self.catalog_stamp=changed
        except ERRORS:self.catalog={};self.catalog_stamp=None

    def codex(self):
        self.native_catalog()
        with sql(self.home/".codex/state_5.sqlite") as db:
            db.create_function("in_room",1,self.match,deterministic=True)
            edge_cols={x[1] for x in db.execute("pragma table_info(thread_spawn_edges)")}
            parent="null"
            if {"parent_thread_id","child_thread_id"}<=edge_cols:
                parent="""(select p.id from thread_spawn_edges e join threads p on p.id=e.parent_thread_id
                          where e.child_thread_id=t.id and in_room(p.cwd) limit 1)"""
            rows=db.execute(f"""select id,model,reasoning_effort,rollout_path,updated_at,model_provider,
              thread_source,case when thread_source='subagent' then {parent} end
              from threads t where in_room(cwd) and archived=0
              and ((thread_source='user' and agent_role is null and attached_thread_parent_id is null) or thread_source='subagent')
              and model not like 'codex-auto-review%' order by updated_at desc limit 32""").fetchall()
        base=(self.home/".codex/sessions").resolve()
        keep=set();missed=0
        seen=collections.Counter()
        for sid,name,eff,path,updated,provider,role,parent_id in rows:
            seen[role]+=1
            if seen[role]>(2 if role=="subagent" else 3) and self.now-stamp(updated)>FRESH:continue
            def publish(row):
                row["child"]=role=="subagent"
                if parent_id is not None:self.parents[("codex",sid)]=("codex",parent_id)
                self.put(("codex",sid),row)
            try:
                # SQLite can contain both DOS and extended Win32 absolute paths.
                path=Path(str(Path(path).resolve()).removeprefix("\\\\?\\")).resolve()
                if not path.is_relative_to(base) or not path.name.startswith("rollout-"):
                    raise ValueError
                if path.suffix==".jsonl" and not path.is_file():path=path.with_suffix(".jsonl.zst").resolve()
                if not path.is_relative_to(base):raise ValueError
                if path.name.endswith(".jsonl.zst"):
                    st=path.stat()
                    key=(sid,path,st.st_mtime_ns,st.st_size)
                    if key not in self.archives:
                        try:self.archives[key]=archived_state(path)
                        except (subprocess.SubprocessError,*ERRORS):self.archives[key]=(0,'unknown',[])
                    at,phase,events=self.archives[key]
                    if phase=="unknown":missed+=1
                    row=agent("Codex",name,eff,at,phase,phase,events,"Codex 归档")
                    row["provider"]=clean(provider,20)
                    if provider=="openai":row.update(self.catalog.get(name,{}))
                    publish(row)
                    continue
                if path.suffix!=".jsonl":
                    raise ValueError
                key=(sid,path)
                tail=self.tails.setdefault(key,Tail());keep.add(key)
                phase,act,items,task=tail.read(path,self.now)
                row=agent("Codex",name,eff,tail.at,phase,act,items,"Codex 事件",task)
                row['trail']=list(tail.items)
                row["provider"]=clean(provider,20)
                if provider=="openai":row.update(self.catalog.get(name,{}))
                publish(row)
            except ERRORS:
                missed+=1
                publish(agent("Codex",name,eff,stamp(updated),"unknown","unknown",[],"Codex 记录不可用"))
        self.tails={k:v for k,v in self.tails.items() if k in keep}
        return "部分不可读" if missed else "已连接"

    def opencode(self):
        with sql(self.home/".local/share/opencode/opencode.db") as db:
            db.create_function("in_room",1,self.match,deterministic=True)
            rows=db.execute("""select id,json_extract(model,'$.id'),json_extract(model,'$.variant'),
                time_busy,time_idle,idle_outcome,parent_id from session_v2
                where in_room(directory)
                and time_archived is null and json_valid(model)
                order by time_updated desc limit 32""").fetchall()
            for i,(sid,model,eff,busy,idle,outcome,parent_id) in enumerate(rows):
                if i>=2 and (busy or 0)<=(idle or 0):continue
                tools=db.execute("""select json_extract(data,'$.name'),json_extract(data,'$.state.status'),
                     coalesce(json_extract(data,'$.state.input.filePath'),json_extract(data,'$.state.input.path'),
                     json_extract(data,'$.state.input.file_path')),time_updated from session_part
                     where session_id=? and type='tool' and json_valid(data)
                     order by time_updated desc limit 8""",(sid,)).fetchall()
                at=max(stamp(idle),stamp(busy),stamp(tools[0][3]) if tools else 0)
                items=[];task=""
                phase="idle" if idle and idle>=(busy or 0) else "unknown"
                act=phase
                if phase=="idle":items.append(event("error" if outcome=="failed" else "end",stamp(idle)))
                if (busy or 0)>(idle or 0) and -10<=self.now-at<=FRESH:
                    phase="busy";act="work"
                for name,status,path,updated in tools:
                    item=leaf(path);kind=kind_of(name,item)
                    if status=="running" and phase=="busy" and updated>=busy and self.now-stamp(updated)<=FRESH and act=="work":
                        act=kind;task=item
                    if status in ("completed","error","failed"):
                        items.append(event(kind,stamp(updated),item,status!="completed"))
                row=agent("OpenCode",model,eff,at,phase,act,items,"OpenCode 工具",task)
                row["child"]=parent_id is not None
                if parent_id is not None:self.parents[("oc",sid)]=("oc",parent_id)
                self.put(("oc",sid),row)
        return "已连接"

    def activity(self,source,action,title,model,host,ts,reviewer=""):
        name=clean(host,38)
        self.activities.append(dict(source=source,action=action,title=clean(title,130),
            model=clean(model),host=LEGS.get(name.lower(),name),at=stamp(ts),reviewer=clean(reviewer,48)))

    def verdict(self,source,state,title,model,ts,reason="",ref="",reviewer="",host="",clock="记录时间"):
        name=clean(host,38)
        self.reviews.append(dict(source=source,state=state,title=clean(title,130) or clean(ref) or "未命名阶段",
            model=clean(model) or "型号未记录",host=LEGS.get(name.lower(),name),at=stamp(ts),
            reason=clean(reason,480),ref=clean(ref,46),reviewer=clean(reviewer,48),clock=clock))

    def stage(self,src,sid,state,host,model,eff,title,ts,reason,ref,reviewer=""):
        if state in ("rejected","submitted","pending_recovery","blocked","failed"):
            self.verdict(src,state,title,model,ts,reason if state=="rejected" else "",ref,reviewer,host,"阶段记录时间")
        if state=="accepted":
            self.activity(src,"验收通过",title,model,host,ts,reviewer)
        if state in ("running","reviewing","executing","in_flight"):
            at=stamp(ts);valid=-10<=self.now-at<=FRESH
            act=("review" if state=="reviewing" else "work") if valid else "unknown"
            self.put((src,sid),agent(host,model,eff,at,"busy" if valid else "unknown",act,[],src,title))

    def v6(self):
        with sql(self.root/"v6_workbench.sqlite3") as db:
            for run,sid,state,host,model,eff,title,updated,notes,reviewer in db.execute("""
                 select s.run_id,s.stage_id,s.state,
                 coalesce(json_extract(s.data,'$.applied_config.host'),json_extract(s.data,'$.host')),
                 coalesce(json_extract(s.data,'$.applied_config.model'),json_extract(s.data,'$.model')),
                 coalesce(json_extract(s.data,'$.applied_config.effort'),json_extract(s.data,'$.effort')),
                 json_extract(s.data,'$.title'),
                 coalesce(json_extract(s.data,'$.reviewed_at'),json_extract(s.data,'$.updated_at'),json_extract(r.data,'$.updated_at')),
                 case when s.state='rejected' then coalesce(json_extract(s.data,'$.verdict_notes'),json_extract(s.data,'$.review.reason')) end,
                 case when s.state in ('accepted','rejected') then coalesce(json_extract(s.data,'$.reviewed_by'),
                 json_extract(s.data,'$.review.reviewer'),json_extract(s.data,'$.reviewer')) end
                 from v6_stages s join v6_runs r on r.run_id=s.run_id
                 where json_valid(s.data) and json_valid(r.data) and
                 s.state in ('running','reviewing','rejected','submitted','pending_recovery','failed','accepted','blocked')"""):
                if state=="reviewing":host,model,eff="工作台","复审型号待确认",""
                self.stage("V6 阶段",(run,sid),state,host,model,eff,title,updated,notes,sid,reviewer)
            # Do not retrieve questions, answers, native conversation IDs, receipts or step content.
            cols={c[1] for c in db.execute("pragma table_info(task_dialogue_turns)")}
            if {"host","role","model","status","activity_at"}<=cols:
                model_col="coalesce(nullif(actual_model,''),model)" if "actual_model" in cols else "model"
                for host,role,model,status,at in db.execute(f"""select host,role,{model_col},status,activity_at
                     from task_dialogue_turns where status in ('completed','failed','reconciled')
                     order by activity_at desc limit 30"""):
                    name={"chat":"对话回合","review":"复核回合"}.get(role,"任务回合")
                    self.activity("V6 回合",name+{"completed":"完成","failed":"失败","reconciled":"已核对"}[status],
                                  "",model,host,at)
        return "已连接"

    def workflow(self):
        with sql(self.root/"stage_workflow.sqlite3") as db:
            reviewer_col="s.reviewer" if "reviewer" in {c[1] for c in db.execute("pragma table_info(stages)")} else "null"
            for goal,sid,state,host,model,eff,title,ts,reason,status,reviewer in db.execute(f"""
                 select s.goal_id,s.stage_id,s.state,s.executor,s.model,s.effort,s.title,s.updated_at,
                 case when d.status='rejected' or s.state='rejected' then s.notes end,d.status,{reviewer_col} from stages s
                 left join dispatches d on d.dispatch_id=s.active_dispatch_id and d.stage_id=s.stage_id and d.goal_id=s.goal_id"""):
                if status=="rejected" and state=="failed":state="rejected"
                self.stage("阶段验收",(goal,sid),state,host,model,eff,title,ts,reason,sid,reviewer if state in ("accepted","rejected") else "")
        return "已连接"

    def exchange(self):
        with sql(self.root/"exchange.sqlite3") as db:
            # Keep ledger decisions apart from current stage rejections. A digest is not a reason.
            for ref,phase,model,host,ts,title,by,why,reviewed_at in db.execute("""
                select json_extract(c.metadata,'$.task_id'),json_extract(c.metadata,'$.phase'),
                coalesce(json_extract(c.result,'$.applied_config.model'),json_extract(c.metadata,'$.model')),
                coalesce(json_extract(c.result,'$.applied_config.host'),json_extract(c.metadata,'$.executor')),
                c.recorded_at,json_extract(t.body,'$.title'),
                coalesce(json_extract(c.review,'$.reviewed_by'),json_extract(c.review,'$.reviewer')),
                coalesce(json_extract(c.review,'$.reason'),json_extract(c.review,'$.notes')),
                json_extract(c.review,'$.reviewed_at')
                from call_records c left join tasks t on t.id=json_extract(c.metadata,'$.task_id')
                where json_valid(c.review) and json_valid(c.metadata) and json_valid(c.result)
                  and json_extract(c.review,'$.verdict')='rejected'
                order by c.recorded_at desc limit 30"""):
                part={"repair":"修复","implement":"实现","review":"复核"}.get(phase,"调用")
                self.verdict("调用台账","history",(clean(title,110) or clean(ref) or "未命名任务")+" · "+part,
                             model,reviewed_at or ts,why,ref,by,host,"裁决时间" if reviewed_at else "调用记录时间")
            cols={c[1] for c in db.execute("pragma table_info(tasks)")}
            worker="t.worker" if "worker" in cols else "null"
            review="case when json_valid(t.review) then t.review end" if "review" in cols else "null"
            clock={"at","id"}<={c[1] for c in db.execute("pragma table_info(history_task_clock)")}
            join="left join history_task_clock h on h.id=t.id" if clock else ""
            at="h.at" if clock else "null"
            for ref,state,title,ts,host,by,why in db.execute(f"""
                select t.id,t.state,json_extract(t.body,'$.title'),{at},{worker},
                  coalesce(json_extract({review},'$.reviewed_by'),json_extract({review},'$.reviewer')),
                  case when t.state='rejected' then coalesce(json_extract({review},'$.reason'),json_extract({review},'$.notes')) end
                from tasks t {join} where t.state in ('blocked','review','rejected','accepted') and json_valid(t.body)
                order by 4 desc limit 40"""):
                if state=="accepted":
                    self.activity("协作队列","验收通过",title,"",host,ts,by)
                else:
                    self.verdict("协作队列",{"blocked":"blocked","review":"submitted","rejected":"rejected"}[state],
                                 title,"",ts,why,ref,by if state=="rejected" else "",host,"任务记录时间")
            # Skip platform probes, calibration and calls with no explicit phase.
            for phase,host,model,ts,outcome,title,ref in db.execute("""
                select json_extract(c.metadata,'$.phase'),json_extract(c.metadata,'$.executor'),
                       coalesce(json_extract(c.result,'$.applied_config.model'),json_extract(c.metadata,'$.model')),
                       c.recorded_at,json_extract(c.result,'$.outcome'),json_extract(t.body,'$.title'),json_extract(c.metadata,'$.task_id')
                from call_records c left join tasks t on t.id=json_extract(c.metadata,'$.task_id')
                where json_valid(c.metadata) and json_valid(c.result)
                  and json_extract(c.metadata,'$.phase') in ('plan','implement','review','repair')
                  and json_extract(c.result,'$.outcome') in ('completed','failed')
                  and (case when json_valid(c.review) then coalesce(json_extract(c.review,'$.verdict'),'') else '' end)<>'rejected'
                order by c.recorded_at desc limit 32"""):
                part={"plan":"规划","implement":"实现","review":"复核","repair":"修复"}[phase]
                self.activity("调用台账",part+("调用结束" if outcome=="completed" else "调用失败"),title or ref,model,host,ts)
        return "已连接"

    def snapshot(self,now=None,*,external=False):
        with self.lock:
            self.now=int(time.time() if now is None else now)
            self.agents=[];self.reviews=[];self.activities=[];self.parents={}
            readers = [("V6",self.v6), ("阶段验收",self.workflow)]
            if external:
                readers.extend([("Codex",self.codex),("OpenCode",self.opencode),("调用台账",self.exchange)])
            self.sources = {}
            for title,fn in readers:
                try:self.sources[title]=fn()
                except FileNotFoundError:self.sources[title]="无本地库"
                except ERRORS:self.sources[title]="未读到"
            if not self.agents:
                finished=[a for a in self.activities if a.get("model") and a["model"]!="型号未记录" and a["source"] in ("V6 回合","V6 阶段","阶段验收")]
                if finished:
                    last=max(finished,key=lambda a:a["at"])
                    self.put(("rest",last["host"],last["model"]),agent(last["host"],last["model"],"",last["at"],"idle","idle",[],last["source"]))
            self.agents.sort(key=lambda r:(r["phase"]=="busy",r["stamp"]),reverse=True)
            self.reviews.sort(key=lambda r:r["at"],reverse=True)
            return dict(agents=self.agents,reviews=self.reviews,sources=dict(self.sources),at=self.now,
                        activities=sorted(self.activities,key=lambda a:a['at'],reverse=True)[:80])

class Fleet:
    """One page of registered workspace roots, never raw client input."""
    def __init__(self,roots,home,external):
        self.monitors=[Monitor(p,home) for p in roots]
        self.external=external
        self.lock=threading.Lock()
        self.handles={}
        self.receipt_rooms={}

    def snapshot(self,now=None):
        with self.lock:
            t=int(time.time() if now is None else now)
            rooms=[]
            native={}
            for i,m in enumerate(self.monitors):
                ref=f"{i+1:02d}"
                frame={"id":ref,"path":str(m.project),"agents":[],"reviews":[],"activities":[],"sources":{},"issue":""}
                rooms.append(frame)
                try:
                    if not m.project.is_dir():
                        frame["issue"]="项目目录不可用"
                        continue
                    if self.root_is_unsafe(m.root):
                        frame["issue"]="记录目录不可用"
                        continue
                    state=m.snapshot(t,external=self.external)
                    frame["sources"]=state["sources"]
                    frame["reviews"]=state["reviews"]
                    frame["activities"]=state["activities"]
                    handles={v:k for k,v in m.ids.items()}
                    for row in state["agents"]:
                        k=handles[row["key"]]
                        if k[0] in ("codex","oc"):
                            # A single native session that changes directories keeps its identity.
                            # Concurrent sessions of the same model never share an identity.
                            if k in native:
                                older,old=native[k]
                                if old["stamp"]>row["stamp"]:continue
                                older["agents"].remove(old)
                            native[k]=(frame,row)
                            if k not in self.handles:self.handles[k]=secrets.token_hex(6)
                            row["key"]=self.handles[k]
                        else:
                            row["key"]=ref+"-"+row["key"]
                        row["room"]=ref
                        frame["agents"].append(row)
                    if "未读到" in frame["sources"].values() and "已连接" not in frame["sources"].values() and not frame["agents"]:
                        frame["issue"]="未能连接执行记录"
                except ERRORS:
                    frame["issue"]="本项目读取失败"
            # A change of project moves the session, not previously recorded file names.
            for handle,(room,row) in native.items():
                parent=self.monitors[int(room["id"])-1].parents.get(handle)
                if parent in native and native[parent][0] is room:row["parent"]=self.handles[parent]
                known=self.receipt_rooms.setdefault(handle,{})
                def belongs(item):
                    fingerprint=(item.get("seq"),item["at"],item["kind"],item["target"],item["failed"])
                    return known.setdefault(fingerprint,room["id"])==room["id"]
                row["trail"]=[e for e in row.get("trail",row["items"]) if belongs(e)]
                row["items"]=[e for e in row["items"] if belongs(e) and e["kind"] not in ("command","tool")]
                row["trail"]=[e for e in row["trail"] if e["kind"] not in ("command","tool")]
                if len(known)>128:self.receipt_rooms[handle]=dict(list(known.items())[-64:])
            return {"at":t,"rooms":rooms}

    @staticmethod
    def root_is_unsafe(path):
        return path.is_symlink() or getattr(path,"is_junction",lambda:False)() or path.resolve()!=path
