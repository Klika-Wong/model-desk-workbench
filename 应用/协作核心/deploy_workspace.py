"""Deploy the application to a chosen home; leave existing user data in place.

Copies source and built assets only, and refuses to replace locally edited
application files. Runtime installation is a separate explicit script step.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def deploy(source, home):
    source, home = Path(source).resolve(), Path(home).resolve()
    home.mkdir(parents=True, exist_ok=True)
    app = home / "应用"
    receipt_path = home / "部署清单.json"
    previous = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
    files = []
    for folder in ("协作核心", "桌面程序"):
        files += [p for p in (source / folder).iterdir() if p.is_file() and p.suffix in (".py", ".md", ".ico", ".ps1", ".mjs")]
    files.extend((source / "协作核心/benefits").glob("*.py"))
    guide = source / "文档/工作台功能与目录.md"
    if guide.is_file():
        files.append(guide)
    frontend = source / "前端v6"
    for folder in ("src", "dist", "tests"):
        files += [p for p in (frontend / folder).rglob("*") if p.is_file()]
    files += [p for p in frontend.iterdir() if p.is_file() and p.suffix in (".json", ".ts", ".html")]
    files += [p for p in (source / "桌面程序/web_assets").rglob("*") if p.is_file()]
    if not (frontend / "dist/index.html").is_file():
        raise ValueError("请先构建前端")
    for src in files:
        rel = src.relative_to(source).as_posix()
        dst = app / rel
        if dst.exists() and sha(dst) != sha(src) and sha(dst) != previous.get("files", {}).get(rel):
            raise ValueError(f"目标含未登记的修改，停止部署：{rel}")
    hashes = {}
    for src in files:
        rel = src.relative_to(source).as_posix()
        dst = app / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.is_file() or sha(dst) != sha(src):
            shutil.copy2(src, dst)
        hashes[rel] = sha(dst)
    runtime = home / ".runtime"
    runtime.mkdir(exist_ok=True)
    distribution = source.parent
    if (distribution / "start-workbench.ps1").is_file():
        for name in ("启动工作台.cmd", "启动模型网关.cmd", "start-workbench.ps1", "launch.py", ".agents/workbench.json", ".runtime/requirements.lock"):
            target = home / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if (distribution / name).resolve() != target.resolve():
                shutil.copy2(distribution / name, target)
    else:
        lock = "\n".join(sorted(d.metadata["Name"] + "==" + d.version for d in importlib.metadata.distributions()))
        (runtime / "requirements.lock").write_text(lock + "\n", encoding="utf-8")
        launcher = ('@echo off\n'
                    'start "" "%~dp0.runtime\\venv\\Scripts\\pythonw.exe" "%~dp0launch.py"\n')
        (home / "启动工作台.cmd").write_text(launcher, encoding="utf-8")
        (home / "launch.py").write_text(
            'import os, runpy\nfrom pathlib import Path\n'
            'home = Path(__file__).resolve().parent\nos.environ["WORKBENCH_HOME"] = str(home)\n'
            'runpy.run_path(str(home / "应用" / "桌面程序" / "main.py"), run_name="__main__")\n',
            encoding="utf-8")
    receipt = dict(source=str(source), home=str(home), deployed_at=datetime.now(timezone.utc).isoformat(), files=hashes)
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return dict(home=str(home), files=len(hashes), launcher=str(home / "启动工作台.cmd"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    args = parser.parse_args()
    print(json.dumps(deploy(Path(__file__).resolve().parents[1], args.home), ensure_ascii=False))
