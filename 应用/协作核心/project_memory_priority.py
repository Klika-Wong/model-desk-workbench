"""Reversible, project-local startup pointers for native clients."""
import argparse
import os
from pathlib import Path
from uuid import uuid4
from memory_flow import _unlinked, _validated_project

FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
START = "<!-- personal-workbench:memory-priority:"
END = "<!-- /personal-workbench:memory-priority -->"
GUIDE = ("当前项目优先使用工作台项目记忆。若 personal-workbench MCP 可用，先调用 workbench_connection 核对项目，"
         "再调用 workbench_project_brief 读取常驻记忆；涉及项目历史或决定时先用 workbench_memory_search 查询 active 记录。"
         "项目路径不符或服务不可用时，继续使用当前目录原有规则和客户端记忆。"
         "项目决定可用 workbench_memory_propose 提议，私有笔记留在客户端，发布到公共池须另行选择。")

def block(created):
    tag = "created" if created else "appended"
    return (("\n\n" if not created else "") + START + tag + " -->\n" + GUIDE + "\n" + END + "\n").encode()

def enabled(project):
    path = project / FILES[0]
    _unlinked(path)
    return path.is_file() and any(b in path.read_bytes() for b in (block(True), block(False)))

def change(project, enable):
    # Validate all managed sections before editing any file. Repeat is idempotent.
    actions = []
    for name in FILES:
        path = project / name
        _unlinked(path)
        exists = path.exists()
        if exists and (not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError("项目指引不是独立普通文件")
        old = path.read_bytes() if exists else b""
        present = [b for b in (block(False),block(True)) if b in old]
        if START.encode() in old and (not present or old.count(START.encode()) != 1):
            raise ValueError(f"{name} 中的工作台指引已被编辑，请先核对")
        if enable and not present:
            actions.append((path,exists,old,old+block(not exists)))
        elif not enable and present:
            new = old.replace(present[0], b"", 1)
            actions.append((path,exists,old,None if not new and present[0]==block(True) else new))
    for path,existed,old,new in actions:
        _unlinked(path)
        if path.exists()!=existed or existed and path.read_bytes()!=old:
            raise ValueError("指引已发生变化，请刷新后重试")
        if new is None:
            path.unlink()
            continue
        tmp=path.with_name(path.name+"."+uuid4().hex+".tmp")
        try:
            with tmp.open("xb") as f: f.write(new)
            if existed: os.replace(tmp,path)
            else: os.link(tmp,path)
        finally: tmp.unlink(missing_ok=True)
    return enabled(project)

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--project",required=True,type=Path)
    parser.add_argument("action",choices=["enable","disable","status"])
    args=parser.parse_args()
    project=_validated_project(args.project)
    print(enabled(project) if args.action=="status" else change(project,args.action=="enable"))

