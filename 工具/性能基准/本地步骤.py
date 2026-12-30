"""Replay a synthetic one-line repair using deterministic local checks, with no model access.

Both arms use the same fixed patch as a model stand-in. Costs are illustrative
decimal prices, with estimated tokens from UTF-8 byte counts. Wall time is
measured locally, and excludes any real model latency.
"""
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "应用/协作核心"))

from dispatch_policy import choose_plan
from executor_bridge import Step, run_local_step
from project_connector import Exchange


BEFORE = "def total(amount, pct):\n    return amount * (100 - pct) // 10\n"
AFTER = BEFORE.replace("// 10", "// 100")
RATE = Decimal("0.00001")
STEPS = [
    Step("find", "file_search", "locate total", ("billing.py",), "line", "one hit", "read"),
    Step("stats", "log_stats", "summarize failures", ("events.txt",), "count", "two failed", "read"),
    Step("patch", "edit", "correct denominator", ("billing.py",), "patch", "one line", "write", ("find", "stats")),
    Step("diff", "git_diff", "verify delta", ("original.py", "billing.py"), "change", "one line", "read"),
    Step("test", "test", "check totals", ("billing.py", "checks.py"), "suite", "passed", "execute", ("diff",)),
]


def tokens(value):
    return (len(value.encode("utf-8")) + 3) // 4


def run(hybrid):
    with TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        src, events = project / "billing.py", project / "events.txt"
        src.write_text(BEFORE)
        (project / "original.py").write_text(BEFORE)
        events.write_text("ok\n" * 2000 + "failed 10\nfailed 20\n")
        tests = "from billing import total\nassert total(250, 20) == 200\nassert total(0, 10) == 0\n"
        (project / "checks.py").write_text(tests)
        ex = Exchange(project)
        task = ex.enqueue("repair", "fix totals", ["billing.py", "original.py", "checks.py", "events.txt"],
                          ["check delta", "check expected values"])["id"]
        claim = ex.claim(task, "fixture")["claim"]

        def diff():
            probe = subprocess.run(["git", "diff", "--no-index", "--no-textconv", "--no-ext-diff", "--",
                                    "original.py", "billing.py"], capture_output=True, timeout=5, cwd=project)
            lines = probe.stdout.decode().splitlines()
            ok = probe.returncode == 1 and [line for line in lines if line.startswith(("- ", "+ "))] == [
                "-" + BEFORE.splitlines()[1], "+" + AFTER.splitlines()[1]]
            return dict(ok=ok, evidence={"changed_lines": 1 if ok else None})

        def suite():
            probe = subprocess.run([sys.executable, "-B", "-s", "-E", "checks.py"], cwd=project,
                                   timeout=5, capture_output=True)
            return dict(ok=probe.returncode == 0, evidence={"exit_code": probe.returncode})

        def search():
            hits = [line for line in src.read_text().splitlines() if "return" in line]
            return dict(ok=len(hits) == 1, evidence=hits)

        def stats():
            count = sum(line.startswith("failed") for line in events.read_text().splitlines())
            return dict(ok=count == 2, evidence=count)

        programs = {step.step_id: op for step, op in zip((STEPS[0], STEPS[1], STEPS[3], STEPS[4]),
                                                        (search, stats, diff, suite))}
        approvals = {(project, task, step): programs[step.step_id] for step in STEPS if step.kind != "edit"}
        trace = []
        start = perf_counter()

        def check(step):
            then = perf_counter()
            if hybrid:
                row = run_local_step(project, task, claim, step, approved=approvals)
                if row["status"] != "succeeded":
                    raise RuntimeError("local check failed")
            else:
                row = programs[step.step_id]()
                if not row["ok"]:
                    raise RuntimeError("fixture verification failed")
            trace.append(dict(step=step.step_id, cost="0", elapsed_ms=round((perf_counter() - then) * 1000, 3)))
            return row["evidence"]

        if hybrid:
            payload = json.dumps([check(STEPS[0]), check(STEPS[1])])
            handoff = tokens(payload)
            direct = tokens("Correct the denominator.") + tokens(AFTER)
        else:
            handoff = 0
            direct = tokens("Correct the denominator." + src.read_text() + events.read_text() + tests) + tokens(AFTER)
        then = perf_counter()
        src.write_text(AFTER)  # Canned output from the same synthetic model trace in both arms.
        trace.append(dict(step="patch", cost=str(RATE * (direct + handoff)),
                          elapsed_ms=round((perf_counter() - then) * 1000, 3)))
        check(STEPS[3])
        check(STEPS[4])
        elapsed = round((perf_counter() - start) * 1_000)
        return dict(verified=True, evidence="synthetic delta and tests", unit="fixture_USD", cost=str(RATE * direct),
                    latency_ms=elapsed, handoff_tokens=handoff, handoff_rate=str(RATE), handoff_ms=0,
                    total_cost=str(RATE * (direct + handoff)), accepted=True, trace=trace, live_model_calls=0)


if __name__ == "__main__":
    single, split = run(False), run(True)
    print(json.dumps(dict(method="offline patch replay, UTF-8 bytes/4, local wall time includes handoff",
                          single=single, hybrid=split, next_plan=choose_plan(STEPS, single, split)), indent=2))
