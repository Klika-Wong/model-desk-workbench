"""Keep only bounded, normalized tool receipts. Never persist tool input or output."""
import re

from task_policy import TOOL_LABELS


def command_label(command):
    # Inspect only the leading command. Never echo arbitrary words from the shell.
    text = command[:1024].strip().lower()
    text = re.sub(r"""^.{0,300}?(?:pwsh|powershell|bash|/sh)(?:\.exe)?["']?\s+(?:-command|-lc|-c)\s+["']?""", "", text)
    if re.search(r"[;&|\r\n]", text):
        return "运行命令"
    for pattern, title in (
        (r"(?:get-content|cat|head|tail)\b.*\bskill\.md\b", "读取技能说明"),
        (r"(?:get-content|cat|head|tail)\b", "读取文件"),
        (r"(?:get-childitem|ls|rg --files)\b", "查找文件"),
        (r"(?:select-string|rg|grep)\b", "检索内容"),
        (r"git (?:status|diff)\b", "检查代码改动"),
        (r"(?:npm|pnpm|yarn)(?:\.cmd)? (?:run )?build\b", "构建项目"),
        (r"(?:(?:npm|pnpm|yarn)(?:\.cmd)? (?:run )?test|pytest|python3? -m (?:unittest|pytest))\b", "运行测试"),
    ):
        if re.match(pattern, text):
            return title
    return "运行命令"


def label(name):
    key = name.lower() if isinstance(name, str) else ""
    key = {"read_file": "read", "write_file": "write", "replace": "edit",
           "run_shell_command": "bash", "execute": "bash", "search_file_content": "grep",
           "google_web_search": "web_search", "search": "grep", "fetch": "web_search"}.get(key, key)
    return TOOL_LABELS.get(key, "工具调用")


def outcome(data, default="running"):
    status = data.get("status")
    if data.get("error") or data.get("is_error") or data.get("exit_code") not in (None, 0):
        return "failed"
    if status in ("failed", "error", "denied"):
        return "failed"
    if status in ("cancelled", "canceled"):
        return "cancelled"
    if status in ("completed", "success"):
        return "completed"
    if status in ("pending", "in_progress", "running"):
        return "running"
    return default if not status else "unknown"


class DialogueSteps:
    def __init__(self, host):
        self.host = host
        self.items = {}
        self.omitted = False

    def record(self, ident, name, status, command=None):
        if not isinstance(ident, str) or not 1 <= len(ident) <= 256:
            return False
        old = self.items.get(ident)
        if not old and len(self.items) >= 64:
            changed = not self.omitted
            self.omitted = True
            return changed
        if old and old["status"] in ("completed", "failed", "cancelled"):
            return False
        title = command_label(command) if isinstance(command, str) else label(name)
        if old and title in ("工具调用", "运行命令"):
            title = old["label"]
        row = dict(label=title, status=status)
        if row == old:
            return False
        self.items[ident] = row
        return True

    def observe(self, event):
        kind = event.get("type")
        if self.host == "codex" and kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") in ("command_execution", "file_change", "web_search", "mcp_tool_call"):
                return self.record(item.get("id"), item["type"],
                                   outcome(item, "completed" if kind == "item.completed" else "running"),
                                   item.get("command") if item["type"] == "command_execution" else None)
        elif self.host == "opencode" and kind in ("tool", "tool_use"):
            part = event.get("part")
            if isinstance(part, dict) and isinstance(part.get("state"), dict):
                return self.record(part.get("callID") or part.get("id"), part.get("tool"), outcome(part["state"]))
        elif self.host == "workbuddy" and event.get("sessionUpdate") in ("tool_call", "tool_call_update"):
            return self.record(event.get("toolCallId"), event.get("kind"), outcome(event))
        elif self.host == "gemini" and kind in ("tool_use", "tool_result"):
            return self.record(event.get("tool_id"), event.get("tool_name"),
                               outcome(event, "unknown" if kind == "tool_result" else "running"))
        elif self.host == "claude" and kind in ("assistant", "user") and not event.get("parent_tool_use_id"):
            message = event.get("message")
            parts = message.get("content") if isinstance(message, dict) else None
            changed = False
            for part in parts if isinstance(parts, list) else ():
                if not isinstance(part, dict):
                    continue
                if kind == "assistant" and part.get("type") == "tool_use":
                    changed |= self.record(part.get("id"), part.get("name"), "running")
                elif kind == "user" and part.get("type") == "tool_result":
                    changed |= self.record(part.get("tool_use_id"), None, outcome(part, "completed"))
            return changed
        return False
