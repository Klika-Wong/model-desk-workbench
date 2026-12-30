"""Read-only native conversation retry guard. Never submits a request."""
import json
import os
import re
import time


class RetryGuard:
    """Only stop on an explicit retry, never during an active or quiet model turn."""
    def __init__(self):
        self.enabled = os.environ.get("WORKBENCH_CODEX_RETRY_GUARD", "0") == "1"
        self.reset()

    def reset(self):
        self.first = None
        self.count = 0

    def retry(self, now=None):
        if not self.enabled:
            return False
        if now is None:
            now = time.monotonic()
        if self.first is None:
            self.first = now
        self.count += 1
        return self.count >= 3 and now - self.first >= 90

    def app_event(self, method, params, turn_id):
        if not self.enabled or params.get("turnId") != turn_id:
            return False
        if method == "error" and params.get("willRetry") is True:
            err = params.get("error") or {}
            info = err.get("codexErrorInfo") if isinstance(err, dict) else None
            if isinstance(info, dict) and any(k in info for k in (
                    "httpConnectionFailed", "responseStreamConnectionFailed", "responseStreamDisconnected")):
                return self.retry()
            if isinstance(err, dict) and str(err.get("message", "")).startswith("Reconnecting..."):
                return self.retry()
            self.reset()
        elif method in ("item/started","item/completed","item/agentMessage/delta",
                        "item/reasoning/textDelta","item/reasoning/summaryTextDelta"):
            self.reset()
        return False


STALL = "Codex 连续重连超过 90 秒，结果未知。请核对原生会话，工作台未重发。"


class CatalogRejection(RuntimeError):
    """A specific CLI model rejection, never a reason to resend over another transport."""


REJECTED = "Codex CLI 拒绝使用所选型号，未重试或更换型号。"


def catalog_error(detail, depth=0):
    """Only call on an error envelope. Do not search prompts, answers or tool content."""
    if depth > 8:
        return False
    if isinstance(detail, dict):
        return any(catalog_error(detail.get(key), depth+1)
                   for key in ("error", "code", "message", "data", "details", "body", "cause",
                               "response", "codexErrorInfo"))
    if isinstance(detail, list):
        return any(catalog_error(item, depth+1) for item in detail)
    if not isinstance(detail, str):
        return False
    if detail.lstrip().startswith(("{", "[")):
        try:
            return catalog_error(json.loads(detail), depth+1)
        except (ValueError, RecursionError):
            pass
    return (bool(re.search(r"\bmodel_not_in_accessible_catalog\b", detail))
            or "not supported when using Codex with a ChatGPT account" in detail)


def catalog_stderr(line):
    """Recognize an explicit CLI error, never a general diagnostic mentioning the code."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
    if text.startswith("{"):
        try:
            event = json.loads(text)
        except (ValueError, RecursionError):
            return False
        if not isinstance(event, dict):
            return False
        if event.get("level") is not None and str(event["level"]).lower() != "error":
            return False
        if event.get("type") in ("error", "turn.failed") or event.get("level"):
            return catalog_error(event)
        return catalog_error(event.get("error")) or catalog_error(event.get("code"))
    match = re.match(r"^(?:\d{4}-\d\d-\d\dT\S+\s+)?\[?error\]?(?:\s*:\s*|\s+)", text, re.I)
    if match:
        return catalog_error(text[match.end():])
    return text == "model_not_in_accessible_catalog"


def diagnostic(model, cli_catalog=None, receipt=None):
    """Compare a CLI model/list page with an independent, sanitized execution receipt."""
    visible = None
    if isinstance(cli_catalog, dict) and isinstance(cli_catalog.get("data"), list):
        rows = cli_catalog["data"]
        if any(isinstance(r, dict) and r.get("model") == model and r.get("hidden") is False for r in rows):
            visible = True
        elif cli_catalog.get("nextCursor") is None and all(
                isinstance(r, dict) and isinstance(r.get("model"), str) and type(r.get("hidden")) is bool
                for r in rows):
            visible = False
    outcome = "untested"
    if isinstance(receipt, dict) and receipt.get("source") == "codex-cli" and receipt.get("model") == model:
        value = receipt.get("invocation")
        if value in ("succeeded", "rejected", "unknown"):
            outcome = value
    return dict(source="codex-cli", model=model, catalog_visible=visible, invocation=outcome)


def rejected(model, usage=None):
    return dict(ok=False, output="", stderr="", error=REJECTED, unavailable=REJECTED,
                cancelled=False, retry_stalled=False, result_unknown=False, retryable=False,
                usage=usage or {}, cli_status=dict(diagnostic(model), invocation="rejected"))
