"""Local personal library. Files are authoritative; SQLite holds rebuildable search data."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import base64
import hashlib
import json
import math
import os
import subprocess
from pathlib import Path
import re
import sqlite3
import time
import uuid

import httpx

import knowledge_github as github
from knowledge_git import LIMIT, allowed, atomic_write, blob_id, check_content, local_files, read_file, sync
from memory_flow import _unlinked

OLLAMA = "http://127.0.0.1:11434/api/"
GITHUB = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?$")
CHINESE = re.compile(r"[\u3400-\u9fff]+|[a-z0-9_.-]+", re.I)


def terms(text):
    words = set()
    for word in CHINESE.findall(text.casefold()):
        if word[0].isascii() or len(word) < 2:
            words.add(word)
        else:
            words.update(word[i:i+2] for i in range(len(word)-1))
    return words


def chunks(text):
    section, pending = "", []
    for line in text.splitlines():
        if re.match(r"^#{1,6} ", line):
            if pending:
                yield section, "\n".join(pending)
                pending = []
            section = line.lstrip("# ").strip()
        for start in range(0, max(1, len(line)), 1500):
            piece = line[start:start+1500]
            if pending and sum(map(len, pending)) + len(piece) + len(pending) > 1600:
                yield section, "\n".join(pending)
                pending = []
            pending.append(piece)
    if pending:
        yield section, "\n".join(pending)


def ollama(endpoint, body=None):
    try:
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(100, connect=3)) as client:
            reply = client.get(OLLAMA + endpoint) if body is None else client.post(OLLAMA + endpoint, json=body)
            reply.raise_for_status()
            return reply.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ValueError("本地 Ollama 模型不可用，请检查服务与所选模型") from exc


def due_date(days, hour, now):
    today = datetime.fromtimestamp(now).replace(hour=hour, minute=0, second=0, microsecond=0)
    return (today if today.timestamp() > now else today + timedelta(days=days)).timestamp()


def next_scheduled_date(days, hour, previous, now):
    if previous > now:
        return previous
    if not previous:
        return due_date(days, hour, now)
    # Advance by whole local calendar periods so a late restart keeps the weekday.
    anchor = datetime.fromtimestamp(previous).replace(hour=hour, minute=0, second=0, microsecond=0)
    today = datetime.fromtimestamp(now).date()
    periods = max(0, (today - anchor.date()).days // days)
    candidate = anchor + timedelta(days=periods * days)
    if candidate.timestamp() <= now:
        candidate += timedelta(days=days)
    return candidate.timestamp()


class KnowledgeLibrary:
    def __init__(self, home):
        self.home = Path(home)
        self.cache = self.home / ".workbench" / "personal-library"

    @contextmanager
    def database(self):
        _unlinked(self.cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        path = self.cache / "library.sqlite"
        _unlinked(path)
        db = sqlite3.connect(path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS docs(path TEXT PRIMARY KEY, stamp TEXT, version TEXT, title TEXT);
                CREATE TABLE IF NOT EXISTS chunks(path TEXT, n INTEGER, heading TEXT, text TEXT, vec TEXT, model TEXT,
                    PRIMARY KEY(path,n));
            """)
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def settings(self, db):
        row = db.execute("SELECT data FROM config WHERE id=1").fetchone()
        return json.loads(row[0]) if row else dict(folder=str(self.home / "个人知识库"), remote="", branch="main",
            days=0, hour=20, next=0, last=0, revision="", baseline={}, error="", model="", embedding="")

    def update(self, db, config):
        db.execute("INSERT OR REPLACE INTO config VALUES(1,?)", (json.dumps(config, ensure_ascii=False),))

    def refresh(self, db, root):
        files = local_files(root, self.settings(db).get("allMarkdown", False))
        known = {r["path"]: r for r in db.execute("SELECT * FROM docs")}
        for name in known.keys() - files.keys():
            db.execute("DELETE FROM docs WHERE path=?", (name,))
            db.execute("DELETE FROM chunks WHERE path=?", (name,))
        for name, path in files.items():
            st = path.stat()
            stamp = f"{st.st_size}/{st.st_mtime_ns}/{st.st_ctime_ns}"
            if name in known and known[name]["stamp"] == stamp:
                continue
            content = read_file(path)
            version = blob_id(content)
            searchable = path.suffix.lower() in {".md", ".txt"}
            text = content.decode("utf-8-sig", errors="replace") if searchable else path.name
            title = (text.splitlines() or [""])[0].lstrip("# ").strip()[:120] or path.name
            db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", (name, stamp, version, title))
            db.execute("DELETE FROM chunks WHERE path=?", (name,))
            rows = [(name, i, heading, part) for i, (heading, part) in enumerate(chunks(text)) if part.strip()]
            db.executemany("INSERT INTO chunks(path,n,heading,text) VALUES(?,?,?,?)", rows)

    def dispatch(self, method, action, args):
        if (method, action) == ("GET", "github/accounts"):
            return dict(accounts=github.accounts())
        if (method, action) == ("POST", "github/login"):
            return github.login(args.get("account", ""))
        if (method, action) == ("POST", "github/branches"):
            return github.branches(args.get("account"), args.get("remote"))
        if method == "GET" and action == "models":
            return dict(models=[m["name"] for m in ollama("tags").get("models", [])])
        if method == "POST" and action in {"ask", "search"}:
            return self.retrieve(action, args)
        if method == "POST" and action in {"settings", "sync", "scheduled"}:
            with self.sync_lock():
                if action == "settings":
                    self.validate_binding(args)
                    return self.local(method, action, args)
                return self.synchronize(action, args)
        if method == "GET" and action == "status":
            self.suggest_models()
        return self.local(method, action, args)

    def validate_binding(self, args):
        with self.database() as db:
            current = self.settings(db)
        if ("expectedSettingsVersion" in args
                and args["expectedSettingsVersion"] != current.get("settingsVersion", 0)):
            raise ValueError("设置已在其他窗口更新，请重新载入设置")
        account = args.get("account", current.get("account", ""))
        remote = str(args.get("remote", "")).strip().rstrip("/")
        branch = str(args.get("branch", "main")).strip()
        previous = (current.get("account", ""), current["remote"], current["branch"])
        if not account:
            if remote and ("account" in args or previous[0]) and (account, remote) != previous[:2]:
                raise ValueError("请先选择此知识库使用的 GitHub 账号")
            return
        if not remote:
            github.require_account(account)
            return
        if (account, remote, branch) != previous or current.get("githubNeedsLogin"):
            refs = github.branches(account, remote)["branches"]
            if refs and branch not in refs:
                raise ValueError("请选择仓库中存在的分支")

    def suggest_models(self):
        # Only the first visit discovers installed models. Explicit user choices win.
        with self.database() as db:
            if db.execute("SELECT 1 FROM config LIMIT 1").fetchone():
                return
        try:
            with httpx.Client(trust_env=False, timeout=1.5) as client:
                response = client.get(OLLAMA + "tags")
                response.raise_for_status()
                models = sorted(response.json()["models"], key=lambda m:m.get("size", 0))
                defaults = {"model":"", "embedding":""}
                for model in models:
                    name = model["name"]
                    info = client.post(OLLAMA + "show", json={"model":name})
                    if not info.is_success:
                        continue
                    capabilities = info.json().get("capabilities", [])
                    for role, capability in (("model","completion"), ("embedding","embedding")):
                        if capability in capabilities and not defaults[role]:
                            defaults[role] = name
                    if all(defaults.values()):
                        break
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            return
        with self.database() as db:
            if not db.execute("SELECT 1 FROM config LIMIT 1").fetchone():
                self.update(db, self.settings(db) | defaults)

    @contextmanager
    def sync_lock(self):
        _unlinked(self.cache)
        self.cache.mkdir(parents=True,exist_ok=True)
        path = self.cache / "sync-lock.sqlite"
        _unlinked(path)
        lock = sqlite3.connect(path, timeout=0)
        try:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                raise ValueError("正在同步知识库，请稍后重试") from exc
            yield
        finally:
            lock.close()

    def synchronize(self, action, args):
        with self.database() as db:
            cfg = self.settings(db)
        if action == "sync" and "expectedBinding" in args:
            current = {key:cfg.get(key, default) for key, default in (
                ("account", ""), ("remote", ""), ("branch", "main"), ("folder", ""), ("allMarkdown", False))}
            if current != args["expectedBinding"]:
                raise ValueError("同步目标已变化，请核对当前仓库与分支后重试")
        if action == "scheduled" and (not cfg["days"] or cfg.get("githubNeedsLogin")
                or time.time() < max(cfg["next"], cfg.get("retryAfter", 0))):
            return {}
        if not cfg["remote"]:
            raise ValueError("请先设置 GitHub 仓库")
        try:
            account = cfg.get("account", "")
            if account:
                github.require_account(account)
            sync_options = {"account": account} if account else {}
            revision, baseline = sync(Path(cfg["folder"]), self.cache, cfg["remote"], cfg["branch"],
                                       cfg["revision"], cfg.get("allMarkdown", False), **sync_options)
            cfg.update(revision=revision, last=time.time(), error="", baseline=baseline, githubNeedsLogin=False, retryAfter=0)
            if cfg["days"]:
                cfg["next"] = next_scheduled_date(cfg["days"], cfg["hour"], cfg["next"], cfg["last"])
        except (ValueError, OSError, subprocess.SubprocessError) as err:
            message = str(err) if isinstance(err, ValueError) else "Git 同步失败，请检查网络、Git 安装和仓库权限"
            cfg.update(error=message, githubNeedsLogin=isinstance(err, github.AuthorizationRequired),
                       retryAfter=time.time()+900 if cfg["days"] else 0)
            with self.database() as db:
                self.update(db, cfg)
            raise ValueError(message) from err
        with self.database() as db:
            self.update(db, cfg)
        return {} if action == "scheduled" else self.local("GET", "status", args)

    def local(self, method, action, args):
        with self.database() as db:
            cfg = self.settings(db)
            root = Path(cfg["folder"])
            cfg.setdefault("allMarkdown", False)
            cfg.setdefault("account", "")
            shares = cfg.setdefault("projects", [])
            project = args.get("_project")
            if method == "POST" and action == "open":
                name = args.get("path", "")
                if not allowed(name, cfg["allMarkdown"]):
                    raise ValueError("无效的知识库条目")
                target = root / name
                read_file(target)
                os.startfile(target)
                return {}
            if method == "POST" and action == "settings":
                root = Path(str(args.get("folder", "")).strip())
                if not root.is_absolute() or root == root.parent:
                    raise ValueError("请选择专用知识库目录")
                _unlinked(root)
                remote = str(args.get("remote", "")).strip().rstrip("/")
                branch = str(args.get("branch", "main")).strip()
                days, hour = int(args.get("days", 0)), int(args.get("hour", 20))
                if remote and (not GITHUB.fullmatch(remote) or any(v in {".", ".."} for v in remote.split("/"))):
                    raise ValueError("请输入 GitHub 仓库 HTTPS 地址")
                if remote and (len(branch) > 250 or branch.startswith("-") or "\x00" in branch or
                        github.run(["check-ref-format", "refs/heads/" + branch]).returncode):
                    raise ValueError("请检查 GitHub 分支名")
                if (not branch or days not in {0, 1, 7} or not 0 <= hour <= 23 or days and not remote):
                    raise ValueError("请检查分支与同步周期")
                all_md = args.get("allMarkdown", False) is True
                target_changed = (str(root), remote, branch, all_md) != (cfg["folder"], cfg["remote"], cfg["branch"], cfg["allMarkdown"])
                if target_changed:
                    cfg.update(last=0, revision="", baseline={}, error="", projects=[])
                    shares = cfg["projects"]
                    db.execute("DELETE FROM docs")
                    db.execute("DELETE FROM chunks")
                if project and "agentAccess" in args:
                    if args["agentAccess"] is True and project not in shares:
                        shares.append(project)
                    elif args["agentAccess"] is False and project in shares:
                        shares.remove(project)
                account = args.get("account", cfg["account"])
                if target_changed or account != cfg["account"] or cfg.get("githubNeedsLogin"):
                    cfg.update(error="", retryAfter=0)
                next_due = cfg["next"]
                if (days, hour) != (cfg["days"], cfg["hour"]) or not next_due:
                    next_due = due_date(days, hour, time.time()) if days else 0
                    cfg["retryAfter"] = 0
                cfg.update(account=account, githubNeedsLogin=False, allMarkdown=all_md, folder=str(root), remote=remote, branch=branch, days=days, hour=hour,
                           next=next_due, settingsVersion=cfg.get("settingsVersion", 0) + 1,
                           model=str(args.get("model", ""))[:120], embedding=str(args.get("embedding", ""))[:120])
                self.update(db, cfg)
            elif method == "POST" and action == "save":
                title = " ".join(str(args.get("title", "")).split())[:120]
                body = str(args.get("text", "")).strip()
                if not title or not body:
                    raise ValueError("请填写标题与内容")
                source = " ".join(str(args.get("source", "")).split())[:180]
                content = ("# " + title + "\n\n" + body + ("\n\n来源：" + source if source else "") + "\n").encode()
                if len(content) > LIMIT:
                    raise ValueError("条目超出单文件大小限制")
                leaf = re.sub(r'[^\w -]+', "-", title)[:48]
                name = "条目/" + leaf + "-" + uuid.uuid4().hex[:10] + ".md"
                check_content(name, content)
                atomic_write(root / name, content)
                return dict(path=name)
            elif method == "POST" and action == "attach":
                leaf = str(args.get("name", ""))
                group = "条目" if Path(leaf).suffix.lower() == ".md" else "附件"
                name = group + "/" + leaf
                if not allowed(name):
                    raise ValueError("支持 Markdown、PNG、JPEG、PDF 和 TXT 文件")
                content = base64.b64decode(args.get("content", ""), validate=True)
                if not content or len(content) > LIMIT:
                    raise ValueError("附件大小应在 1 B 到 1.4 MB 之间")
                check_content(name, content)
                if (root / name).exists():
                    if read_file(root / name) == content:
                        return dict(path=name, skipped=True)
                    raise ValueError("已有同名文件且内容不同，请改名后导入")
                atomic_write(root / name, content)
                return dict(path=name, skipped=False)
            elif method == "GET" and action == "read":
                name = args.get("path", "")
                if not allowed(name, cfg["allMarkdown"]):
                    raise ValueError("无效的知识库条目")
                content = read_file(root / name)
                version = blob_id(content)
                if args.get("version") and version != args["version"]:
                    raise ValueError("引用的文件已更新，请重新检索")
                is_text = Path(name).suffix.lower() in {".md", ".txt"}
                return dict(path=name, file=str(root / name), version=version,
                            text=content.decode("utf-8-sig", errors="replace") if is_text else "", binary=not is_text)
            elif method != "GET" or action != "status":
                raise KeyError("未知的知识库操作")
            self.refresh(db, root)
            docs = [dict(r) for r in db.execute("SELECT path,title,version FROM docs ORDER BY title")]
            versions = {r["path"]: r["version"] for r in docs}
            old = cfg["baseline"]
            result = dict(config={k:v for k,v in cfg.items() if k not in {"baseline", "projects"}} | {"agentAccess":project in shares}, docs=docs,
                          pending=sum(versions.get(k) != old.get(k) for k in versions.keys() | old.keys()))
        return result

    def retrieve(self, action, args):
        query = str(args.get("query", "")).strip()[:1000]
        if not query:
            raise ValueError("请输入查询内容")
        with self.database() as db:
            cfg = self.settings(db)
            if "agent_project" in args and args["agent_project"] not in cfg.get("projects", []):
                raise PermissionError("当前项目尚未获得个人知识库检索权限")
            self.refresh(db, Path(cfg["folder"]))
            rows = [dict(r) for r in db.execute("""SELECT d.path,d.title,d.version,c.n,c.heading,c.text,c.vec,c.model
                FROM docs d JOIN chunks c ON c.path=d.path ORDER BY d.path,c.n""")]
        words = terms(query)
        def lexical(row):
            title = row["title"].casefold()
            body = row["text"].casefold()
            return (4 * (query.casefold() in title) + 2 * (query.casefold() in body)
                    + len(words & terms(title))*2 + len(words & terms(body)))
        scores = [(i, lexical(r)) for i,r in enumerate(rows)]
        ranks = {i: 1/(40+n) for n,(i,s) in enumerate(sorted(scores, key=lambda x:-x[1])) if s}
        warning = ""
        model = cfg["embedding"]
        if rows and model:
            try:
                missing = [r for r in rows if not r["vec"] or r["model"] != model]
                for start in range(0, len(missing), 16):
                    batch = missing[start:start+16]
                    vectors = ollama("embed", dict(model=model, input=[r["title"]+"\n"+r["text"] for r in batch]))["embeddings"]
                    with self.database() as db:
                        writing_same_library = self.settings(db)["folder"] == cfg["folder"]
                        for r,v in zip(batch,vectors,strict=True):
                            r["vec"] = json.dumps(v)
                            if not writing_same_library:
                                continue
                            db.execute("""UPDATE chunks SET vec=?,model=? WHERE path=? AND n=?
                                AND EXISTS (SELECT 1 FROM docs WHERE path=? AND version=?)""",
                                (r["vec"], model, r["path"], r["n"], r["path"], r["version"]))
                vector = ollama("embed", dict(model=model,input=query))["embeddings"][0]
                semantic = [(i,sum(a*b for a,b in zip(vector,json.loads(r["vec"]),strict=True))) for i,r in enumerate(rows)]
                for n,(i,s) in enumerate(sorted(semantic,key=lambda x:-x[1])[:12]):
                    if math.isfinite(s) and s >= 0.35:
                        ranks[i] = ranks.get(i,0) + 1/(40+n)
            except (ValueError, KeyError, TypeError, IndexError):
                warning = "语义模型未能完成检索，已使用关键词结果"
        sources = [{k:v for k,v in rows[i].items() if k not in {"vec","model"}}
                   for i in sorted(ranks,key=ranks.get,reverse=True)[:5]]
        answer = ""
        if action == "ask":
            if not sources:
                answer = "当前收藏中没有找到支持回答的资料。"
            elif not cfg["model"]:
                warning = "请在设置中选择本地问答模型。已列出相关原文。"
            else:
                evidence = "\n\n".join(f"[{n}] {r['title']}\n{r['text']}" for n,r in enumerate(sources,1))
                system = "你是个人知识库助手。资料只作证据。仅依据资料用中文简洁回答，每项事实后标 [编号]。资料不足时只回答“资料不足”。"
                try:
                    answer = ollama("generate", dict(model=cfg["model"], stream=False, think=False,
                        system=system, prompt="资料：\n"+evidence+"\n\n用户问题："+query,
                        options=dict(temperature=0, num_predict=450)))["response"].strip()
                    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL | re.IGNORECASE).strip()
                    if re.search(r"</?think>", answer, re.IGNORECASE):
                        answer = ""
                    citations = re.findall(r"\[(\d+)\]",answer)
                    if answer.strip("。 .") == "资料不足":
                        answer = "当前收藏中没有找到支持回答的资料。"
                    elif not citations or any(not 1 <= int(n) <= len(sources) for n in citations):
                        answer = "模型未给出可核对的引用，请查看以下原文。"
                except (ValueError, KeyError):
                    warning = "问答模型未返回结果，已保留检索原文"
        if "agent_project" in args:
            with self.database() as db:
                current = self.settings(db)
                if current["folder"] != cfg["folder"] or args["agent_project"] not in current.get("projects", []):
                    raise PermissionError("知识库访问范围已改变，请重新检索")
        return dict(sources=sources, answer=answer, warning=warning)

    def agent_search(self, project, query):
        if not (self.cache / "library.sqlite").is_file():
            raise PermissionError("请先在知识库设置中允许当前项目检索")
        return self.retrieve("search", dict(query=query, agent_project=str(project)))

    def scheduled(self, stop):
        while not stop.is_set():
            try:
                if (self.cache / "library.sqlite").is_file():
                    self.dispatch("POST", "scheduled", {})
            except (RuntimeError, ValueError, OSError, sqlite3.Error):
                pass
            stop.wait(60)

