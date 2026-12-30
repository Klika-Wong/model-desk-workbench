"""Deterministic dispatch gate shared by every single-run and stage entry point.

The gate is intentionally conservative: a model that is not present in the
project model-card catalog is never treated as free. Budget/call-limit
enforcement is not metered end-to-end yet, so enabling either limit makes the
gate refuse dispatch instead of pretending the limit was checked.
"""
from __future__ import annotations

from pathlib import Path

from model_cards import ModelCardsStore

__all__ = ["evaluate_dispatch", "step_route", "choose_plan"]

_LOCAL_HOSTS = {"local"}
_LOCAL_TIERS = {"local"}
_FREE_TIERS = {"free", "local"}
_FREE_BILLING = {"free", "local"}


def _selection(host: str, model: str, effort: str, account_ref: str | None,
               applied: dict | None = None) -> dict:
    requested = {
        "host": host,
        "model": model,
        "effort": effort,
        "account_ref": account_ref,
    }
    return {
        "host": host,
        "model": model,
        "effort": effort,
        "account_ref": account_ref,
        "requested": dict(requested),
        "applied": None if applied is None else dict(applied),
    }


def _result(allow: bool, reason: str, host: str, model: str, effort: str,
            account_ref: str | None, applied: dict | None = None) -> dict:
    return {
        "allow": bool(allow),
        "reason": str(reason),
        "effective_selection": _selection(host, model, effort, account_ref, applied),
    }


def _is_explicitly_free(card: dict) -> bool:
    """Only explicit free/local labels count; silence is never free."""
    host = str(card.get("host") or "").strip().casefold()
    tier = str(card.get("tier") or "").strip().casefold()
    if host in _LOCAL_HOSTS or tier in _LOCAL_TIERS or tier in _FREE_TIERS:
        return True
    if card.get("free") is True or card.get("is_free") is True:
        return True
    billing = str(card.get("billing") or card.get("cost") or "").strip().casefold()
    if billing in _FREE_BILLING:
        return True
    capabilities = card.get("capabilities")
    if isinstance(capabilities, dict):
        if capabilities.get("free") is True:
            return True
        if str(capabilities.get("billing") or "").strip().casefold() in _FREE_BILLING:
            return True
    model = str(card.get("model") or "").strip().casefold()
    return model.endswith(("-free", "_free", ":free"))


def _matching_cards(cards: list, host: str, model: str, account_ref: str | None) -> list[dict]:
    host_key = str(host or "").strip().casefold()
    model_key = str(model or "").strip()
    matches = [
        card for card in cards
        if str(card.get("host") or "").strip().casefold() == host_key
        and str(card.get("model") or "").strip() == model_key
    ]
    if account_ref is None:
        return matches
    # A card without an account reference is project-wide. A card that does
    # name an account must match the caller's opaque reference.
    return [
        card for card in matches
        if not str(card.get("account_ref") or "").strip()
        or str(card.get("account_ref")).strip() == str(account_ref).strip()
    ]


def evaluate_dispatch(project_root, *, host: str, model: str, effort: str = "medium",
                      account_ref: str | None = None) -> dict:
    """Return ``{"allow", "reason", "effective_selection"}`` for one selection.

    The returned selection contains no credentials or card contents: only the
    host/model/effort identifiers, the opaque account reference, and the
    requested/applied values.
    """
    host = str(host or "").strip()
    model = str(model or "").strip()
    effort = str(effort or "medium").strip()

    if not host or not model:
        return _result(False, "派发参数不完整：host 与 model 均不能为空", host, model, effort, account_ref)

    try:
        store = ModelCardsStore(Path(project_root))
        cards = store.list_cards()
        settings = store.get_workflow_settings()
    except Exception as exc:  # unreadable configuration is never a green light
        return _result(
            False,
            f"模型卡或工作流配置读取失败：{type(exc).__name__}: {exc}",
            host, model, effort, account_ref,
        )

    if settings.get("enabled") is not True:
        return _result(False, "当前项目已关闭工作流（workflow.enabled=false），拒绝派发",
                       host, model, effort, account_ref)

    matches = _matching_cards(cards, host, model, account_ref)
    if not matches:
        return _result(
            False,
            f"模型卡不存在：host={host} model={model}；未知型号不会按免费放行",
            host, model, effort, account_ref,
        )
    enabled_cards = [card for card in matches if card.get("enabled") is True]
    if not enabled_cards:
        return _result(
            False,
            f"模型卡已禁用：host={host} model={model}",
            host, model, effort, account_ref,
        )
    card = enabled_cards[0]

    enforced_limits = [
        key for key, value in settings.items()
        if str(key).startswith("enforce_") and value is True
    ]
    if enforced_limits:
        return _result(
            False,
            "当前项目启用了额度/次数上限（" + ", ".join(sorted(enforced_limits))
            + "）；统一门禁尚未接入全量计量，拒绝伪称已计量",
            host, model, effort, account_ref,
        )

    if settings.get("paid_allowed") is False and not _is_explicitly_free(card):
        return _result(
            False,
            f"当前项目仅允许免费/本地模型：{model} 未明确标注为 free/local",
            host, model, effort, account_ref,
        )

    applied = {
        "host": str(card.get("host") or host),
        "model": str(card.get("model") or model),
        "effort": effort,
        "account_ref": account_ref if account_ref is not None else card.get("account_ref"),
    }
    return _result(True, "允许派发", host, model, effort, account_ref, applied)


LOCAL_PROGRAMS = frozenset({"file_search", "git_diff", "log_stats", "test"})


def step_route(kind):
    """Only a trusted structured operation can request local execution."""
    if kind in LOCAL_PROGRAMS:
        return "local"
    if kind in {"judgment", "edit", "review"}:
        return "model"
    return "hold"


def choose_plan(steps, single, split, *, simple=False):
    """Compare same-scope, same-unit evidence without planning calls or execution."""
    from decimal import Decimal, localcontext
    from pricing_catalog import decimal

    def keep(reason):
        return dict(plan="single", reason=reason)

    if simple or not isinstance(steps, (tuple, list)) or len(steps) <= 1:
        return keep("simple_request")
    from executor_bridge import Step
    seen, local = set(), set()
    for step in steps:
        if (not isinstance(step, Step) or step_route(step.kind) == "hold" or step.step_id in seen
                or not set(step.depends_on) <= seen or not step.acceptance or not step.output):
            return keep("unverifiable_step")
        if step_route(step.kind) == "local":
            if not set(step.depends_on) <= local:
                return keep("missing_local_dependency_receipt")
            local.add(step.step_id)
        seen.add(step.step_id)
    if not local:
        return keep("no_local_step")
    try:
        for plan in (single, split):
            if plan["verified"] is not True or plan["accepted"] is not True or not plan["evidence"]:
                return keep("unverified_evidence")
            for key in ("latency_ms", "handoff_ms", "handoff_tokens"):
                if type(plan[key]) is not int or not 0 <= plan[key] < 2**63:
                    return keep("invalid_measurement")
        if not single["unit"] or single["unit"] != split["unit"]:
            return keep("incompatible_unit")
        if split["latency_ms"] + split["handoff_ms"] > single["latency_ms"] + single["handoff_ms"]:
            return keep("slower_with_handoff")
        with localcontext() as context:
            context.prec = 64

            def total(plan):
                return decimal(plan["cost"]) + Decimal(plan["handoff_tokens"]) * decimal(plan["handoff_rate"])

            savings = total(single) - total(split)
            if savings <= 0:
                return keep("no_net_savings")
            return dict(plan="split", reason="verified_net_savings", savings=format(savings, "f"),
                        unit=single["unit"])
    except (KeyError, TypeError, ValueError):
        return keep("missing_evidence")
