"""In-process operator API. A plan cannot be submitted as JSON, HTTP or a model prompt."""
from dataclasses import dataclass
import json
import time

from dispatch_policy import choose_plan, step_route
from executor_bridge import run_local_step


@dataclass(frozen=True)
class LocalPlan:
    steps: tuple
    single: dict
    split: dict
    approved: dict
    simple: bool = False


def prepare(session, task, claim, stage):
    plan = session.local_plan
    if plan is None:
        return None
    if not isinstance(plan, LocalPlan):
        raise ValueError("trusted plan required")
    from policy_review import active
    if not active(session.project_root).get("split", True):
        return dict(plan="single", reason="disabled")
    choice = choose_plan(plan.steps, plan.single, plan.split, simple=plan.simple)
    if choice["plan"] != "split":
        return choice
    # Only a verified local prefix followed by one pinned model step is supported.
    # Never send file contents, command output or this handoff to fallback hosts.
    prefix, tail = plan.steps[:-1], plan.steps[-1]
    if (session.allow_failover or not session.task_id or step_route(tail.kind) != "model"
            or any(step_route(s.kind) != "local" for s in prefix)
            or any((session.project_root, task["id"], s) not in plan.approved for s in prefix)
            or not set(tail.inputs) <= set(task["body"]["files"])
            or set(tail.depends_on) != {s.step_id for s in prefix}):
        return dict(plan="single", reason="unbound_or_unsupported_plan")
    choice.update(steps=[], handoff_estimate=plan.split["handoff_tokens"])
    for step in prefix:
        if session._cancel.is_set():
            raise RuntimeError("cancelled before local operation")
        started = time.monotonic()
        receipt = run_local_step(session.project_root, task["id"], claim, step, approved=plan.approved)
        row = dict(kind=step.kind, status=receipt["status"], digest=receipt["output_digest"],
                   elapsed_ms=round((time.monotonic()-started)*1000), model_calls=0)
        choice["steps"].append(row)
        if receipt["status"] != "succeeded":
            raise RuntimeError("local operation not confirmed, check original receipt")
    handoff = json.dumps([dict(kind=r["kind"], verified=True, digest=r["digest"])
                          for r in choice["steps"]], separators=(",", ":"))
    choice["handoff_bytes"] = len(handoff.encode())
    stage["prompt"] += "\n\nVerified local checks (in dependency order)\n" + handoff
    return choice
