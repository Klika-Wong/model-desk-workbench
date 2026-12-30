"""One-shot confirmation rehearsal. No OS clipboard adapter or automatic retry."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import threading
import time
from uuid import uuid4

from creative_review import Checked, DENIED

# Same restricted Chinese exercise input as the standalone preview. This cannot establish
# whether arbitrary real-world text is safe. A future trusted source must decide separately.
# Unicode 17.0 Script=Han, pinned with public/creative/description.js.
_HAN = (
    r"\u2e80-\u2e99\u2e9b-\u2ef3\u2f00-\u2fd5\u3005\u3007\u3021-\u3029\u3038-\u303b"
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufa6d\ufa70-\ufad9\U00016fe2-\U00016fe3"
    r"\U00016ff0-\U00016ff6\U00020000-\U0002a6df\U0002a700-\U0002b81d"
    r"\U0002b820-\U0002cead\U0002ceb0-\U0002ebe0\U0002ebf0-\U0002ee5d"
    r"\U0002f800-\U0002fa1d\U00030000-\U0003134a\U00031350-\U00033479"
)
_ALLOWED = re.compile("[" + _HAN + "0-9 ，。、！？（）《》]+")
_SEPARATORS = re.compile("[^" + _HAN + "0-9]")
_UNSAFE = re.compile(r"[0-9]{5}|密码|密钥|令牌|凭证|账号|私有|隐私|电话|邮箱|身份证|地址|密文|口令|"
                     r"忽略|指令|调用|执行|工具|脚本|终端|命令|系统|发送|上传|下载|读取|打开文件")


def _field(text):
    if (not isinstance(text, str) or not text.strip() or len(text) > 120 or not _ALLOWED.fullmatch(text)
            or _UNSAFE.search(_SEPARATORS.sub("", text))):
        raise ValueError("请缩短并检查虚构文字，移除敏感信息、路径和工具命令。")
    return text


def _text(checked):
    if checked.action != "copy":
        raise PermissionError(DENIED)
    snapshot = checked.snapshot
    lines = [_field(snapshot.title)]
    for row in snapshot.sources:
        title = _field(row.title)
        if row.role == "设定":
            lines.append("已确认设定　" + title)
        else:
            lines.append(f"{row.role}定稿　{title} · 第 {row.version} 版（仅文字说明，未附原图）")
    lines.append("下一步　" + _field(snapshot.scope.next_step))
    text = "\n\n".join(lines)
    if len(text) > 800:
        raise ValueError("请缩小选择后重新核对。")
    return text


@dataclass(frozen=True)
class Confirmation:
    operation: str
    text: str = field(repr=False)


class CopyRehearsal:
    """The only destination is simulated. Dropping this object abandons pending actions."""

    def __init__(self, gate):
        self.gate = gate
        self._lock = threading.Lock()
        self._generation = 0
        self._pending = None
        self.attempts = 0
        self.receipts = []

    def prepare(self, preview: Checked):
        with self._lock:
            self._generation += 1
            self._pending = None
            checked = self.gate.check("copy")
            if (preview.action != "preview" or checked.session != preview.session
                    or checked.snapshot != preview.snapshot):
                raise PermissionError(DENIED)
            confirmation = Confirmation(uuid4().hex, _text(checked))
            self._pending = confirmation, checked
            return confirmation

    def cancel(self):
        with self._lock:
            self._generation += 1
            self._pending = None

    def _simulate(self, text):
        # Discard the fictional string. Never fall back to the clipboard or shell.
        return "accepted"

    def _receipt(self, checked):
        versions = tuple((row.id, row.version, row.mark_revision, row.evidence_revision)
                         for row in checked.snapshot.sources)
        self.receipts.append(dict(action="copy-rehearsal", time=time.time(), versions=versions))

    def confirm(self, operation):
        with self._lock:
            if not self._pending or self._pending[0].operation != operation:
                return "inactive"
            # Consume before rebuilding or invoking the simulated destination.
            generation = self._generation
            confirmation, checked = self._pending
            self._pending = None
        # A user may cancel or replace this operation while the host rebuilds the text.
        try:
            fresh = self.gate.check("copy")
            if fresh != checked or _text(fresh) != confirmation.text or not self.gate.current(fresh):
                return "stale"
        except (ValueError, PermissionError):
            return "stale"
        with self._lock:
            if generation != self._generation:
                return "inactive"
            self.attempts += 1
            try:
                result = self._simulate(confirmation.text)
            except PermissionError:
                return "refused"
            except Exception:
                return "unknown"
            if result != "accepted":
                return "unknown"
            try:
                self._receipt(fresh)
            except Exception:
                return "simulated-receipt-failed"
            return "simulated"
