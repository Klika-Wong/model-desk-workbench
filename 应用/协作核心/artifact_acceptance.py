"""Inspect the declared artifacts for a V6 stage without starting or accepting it."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from v6_store import V6Store
from task_policy import task_root, artifact
import worktree_runner


def inspect_artifacts(root, paths):
    result = {}
    for rel in dict.fromkeys(paths):
        target = artifact(root, rel)
        if not target.is_file():
            raise ValueError(f"预期产物不存在：{rel}")
        with target.open("rb") as handle:
            result[rel] = hashlib.file_digest(handle, "sha256").hexdigest()
    return result


def committed_sha256(root, rel):
    command = ["git", "-C", str(root), "cat-file", "blob", "HEAD:" + Path(rel).as_posix()]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        sha = hashlib.file_digest(proc.stdout, "sha256").hexdigest()
        if proc.wait() != 0:
            raise ValueError(f"无法读取提交中的产物：{rel}")
    return sha


def report(project, run_id, stage_id):
    store = V6Store(project)
    run = store.get_run(run_id)
    stage = next(s for s in run["stages"] if s["stage_id"] == stage_id)
    root = task_root(store.project, run, executing=not run.get("worktree_closed"))
    records = stage.get("recovery_log", [])
    saved = (stage.get("acceptance_receipt") or {}).get("artifacts")
    if saved is None:
        saved = next((r["artifacts"] for r in reversed(records)
                      if r["action"] == "submit" and r.get("attempt") == stage.get("attempt") and "artifacts" in r), None)
    hashes = inspect_artifacts(root, [*stage["expected_artifacts"], *(saved or {})])
    committed = None
    blobs = {}
    matches = saved == hashes if saved is not None else None
    if stage["state"] == "accepted" and run.get("worktree_closed"):
        committed = all(worktree_runner._git(root, "ls-files", "--error-unmatch", "--", rel, check=False).returncode == 0
                        and worktree_runner._git(root, "diff", "--quiet", "HEAD", "--", rel, check=False).returncode == 0
                        for rel in hashes)
        if committed:
            blobs = {rel: committed_sha256(root, rel) for rel in hashes}
            if saved is not None:
                canonical = (stage.get("acceptance_receipt") or {}).get("git_blob_ids", {})
                matches = all(saved.get(rel) == sha or saved.get(rel) == blobs[rel] or
                              (canonical.get(rel) and canonical[rel] == worktree_runner._git(
                                  root, "rev-parse", "--verify", "HEAD:" + Path(rel).as_posix()).stdout.strip())
                              for rel, sha in hashes.items())
    with store.ledger.exchange.connect() as db:
        calls = [r[0] for r in db.execute(
            "SELECT id FROM call_records WHERE json_extract(metadata,'$.task_id')=? AND json_extract(metadata,'$.phase')='implement' ORDER BY rowid",
            (f"{run_id}:{stage_id}",))]
    branch = worktree_runner._git(store.project, "branch", "--show-current", check=False).stdout.strip()
    return dict(project=str(store.project), root=str(root), run_id=run_id, stage=stage_id, state=stage["state"],
                call_id=stage.get("call_id"), implementation_calls=calls, branch=branch,
                expected_branch=run.get("original_branch"), artifacts=hashes, reference_matches=matches, committed_sha256=blobs,
                worktree_closed=bool(run.get("worktree_closed")), committed_files_match=committed, recovery=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--run", required=True)
    parser.add_argument("--stage", required=True)
    args = parser.parse_args()
    result = report(args.project, args.run, args.stage)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(int(result["reference_matches"] is False or result["committed_files_match"] is False or
                         bool(result["expected_branch"] and result["branch"] != result["expected_branch"]) or
                         bool(result["call_id"] and result["call_id"] not in result["implementation_calls"])))
