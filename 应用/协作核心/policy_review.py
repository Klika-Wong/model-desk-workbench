"""Offline matched review of explicit V6 runs and reversible operator decisions."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from benefits.evaluation import Case, POLICIES, Targets, compare_batch, export_report
from benefits.runtime import history
from dispatch_control import directory


def evaluate(store, batch):
    groups = [batch["before"], batch["after"], batch.get("evaluation", [])]
    specs = [s for group in groups for s in group]
    if len({s["run_id"] for s in specs}) != len(specs):
        raise ValueError("duplicate run")
    # A user-provided label alone cannot make unrelated tasks comparable.
    from v6_store import digest
    matches = {}
    for spec in groups[0] + groups[1]:
        run = store.get_run(spec["run_id"])
        signature = digest([(s["prompt"], s.get("expected_artifacts", []),
                             s.get("acceptance", [])) for s in run["stages"]])
        key = tuple(spec["controls"])
        if matches.setdefault(key, signature) != signature:
            raise ValueError("task or acceptance mismatch")
    rows = {t.task_id:t for t in history(store, specs)}
    if len({r.cohort.tools for r in rows.values()}) != 1:
        raise ValueError("incomparable tools")

    def cases(items, lane="production"):
        return [Case(rows[s["run_id"]], tuple(s["controls"]), s["simple"], s["expensive"], lane)
                for s in items]

    return compare_batch(batch["policy"], cases(groups[0]), cases(groups[1]),
                         Targets(**batch["targets"]), evaluation=cases(groups[2], "evaluation"),
                         budget=batch.get("budget", "0"))


def fingerprint(folder):
    try:
        return hashlib.sha256((folder / "policy.json").read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def active(project):
    folder = directory(project)
    path = folder / "decisions.sqlite"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path)) as db:
        stamp = fingerprint(folder)
        result = {}
        for key, value in db.execute("SELECT name,current FROM policies"):
            item = json.loads(value)
            # A later local policy edit invalidates formerly authorized overrides.
            if not item or item["base"] == stamp:
                result[key] = item
        return result


def effective(project, policy):
    """Only change optional advice. Never override a dispatch gate or a spending cap."""
    result = dict(policy)
    for name, item in active(project).items():
        key = {"recommendation":"shadow", "calibration":"calibration",
               "continuation":"continuation"}.get(name)
        if key:
            if not item:
                result.pop(key, None)
            elif item.get("proposal"):
                result[key] = item["proposal"]
    return result


def change(project, name, operation, batch=None):
    if name not in POLICIES or operation not in ("enable", "disable", "rollback"):
        raise ValueError("invalid operation")
    folder = directory(project)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = fingerprint(folder)
    if operation == "enable":
        from v6_store import V6Store
        if batch["policy"] != name or not stamp:
            raise ValueError("configure this project and select the matching policy")
        report = evaluate(V6Store(project), batch)
        if not report["eligible"]:
            raise ValueError("comparison failed, keep current revision")
        proposal = batch.get("proposal")
        if proposal is not None and (name not in ("recommendation", "calibration", "continuation")
                                     or not isinstance(proposal, dict)):
            raise ValueError("only advisory settings can be replaced")
        item = dict(base=stamp, proposal=proposal, report=json.loads(export_report(report)),
                    runs=[s["run_id"] for k in ("before", "after") for s in batch[k]])
    with closing(sqlite3.connect(folder / "decisions.sqlite")) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS policies(name TEXT PRIMARY KEY,current TEXT,prior TEXT)")
        if fingerprint(folder) != stamp:
            raise ValueError("configuration changed")
        row = db.execute("SELECT current, prior FROM policies WHERE name=?", (name,)).fetchone()
        previous = row[0] if row else json.dumps(dict(base=stamp, proposal=None, report=None, runs=[]))
        if operation == "rollback":
            if not row or row[1] is None:
                raise ValueError("no previous revision")
            target = json.loads(row[1])
            if target and target["base"] != stamp:
                raise ValueError("configuration changed")
            current = row[1]
        else:
            current = json.dumps(item if operation == "enable" else None)
            if current == previous:
                return
        db.execute("INSERT OR REPLACE INTO policies VALUES(?,?,?)",
                   (name, current, None if operation == "rollback" else previous))
        db.commit()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("action", choices=["evaluate", "enable", "disable", "rollback", "status", "quote"])
    parser.add_argument("subject", nargs="?")
    args = parser.parse_args()
    if args.action == "quote":
        from v6_store import V6Store
        from benefits.forecast import insight
        store = V6Store(args.project)
        run = store.get_run(args.subject)
        print(json.dumps(dict(updated_at=run["updated_at"], stages=[
            s["stage_id"] for s in run["stages"]], **insight(store, run)), ensure_ascii=False))
        return
    if args.action in ("evaluate", "enable"):
        from v6_store import V6Store
        spec = json.loads(Path(args.subject).read_text(encoding="utf-8-sig"))
        if args.action == "evaluate":
            print(export_report(evaluate(V6Store(args.project), spec)))
            return
        change(args.project, spec["policy"], args.action, spec)
    elif args.action != "status":
        change(args.project, args.subject, args.action)
    print(json.dumps({name:("disabled" if not item else "approved" if item["report"] else "original")
                      for name,item in active(args.project).items()}))


if __name__ == "__main__":
    main()
