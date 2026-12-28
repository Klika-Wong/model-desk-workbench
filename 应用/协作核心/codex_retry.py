"""Read-only native conversation retry guard. Never submits a request."""
import os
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
