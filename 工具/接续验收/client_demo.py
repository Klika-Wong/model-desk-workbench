"""Read-only, in-memory Chinese client example. No native client or transport."""
from relay_fixtures import ALPHA, BETA, TOOL, ScriptedTool, unique, withheld
from relay_view import BIRCH, PINE, Panel, intent, present


class DemoClient:
    """The host owns the connection and scope. Only resume() accepts chat input."""
    def __init__(self, tool, grants, *, blank=True):
        self._tool = tool
        self._client = tool.client if tool else None
        self._blank = blank
        self._revision = 0
        self.configure(grants)

    def configure(self, grants):
        self._revision += 1
        self._grants = tuple(grants)

    def resume(self, anchor):
        if not self._blank:
            return Panel("沿用当前会话。")
        try:
            intent(anchor)
        except ValueError:
            return Panel("请用「继续」或「继续〈对话名〉」查询。")
        if self._tool is None:
            return Panel("未发现接续工具。请核对连接配置。")
        if not self._grants or not self._client or self._client != self._tool.client:
            return Panel("当前连接未获共享授权。")
        revision = self._revision
        try:
            receipt = self._tool.call(TOOL, {"anchor": anchor})
        except PermissionError:
            return Panel("读取被拒绝。请核对共享授权。")
        except TimeoutError:
            return Panel("查询超时。请先核对原回执，避免重复执行。")
        except Exception:
            # Transport-specific faults may carry private diagnostic text.
            return Panel("连接异常。请核对工具状态与原回执。")
        if self._revision != revision or self._tool.client != self._client:
            return Panel("授权或连接已变更。请先核对共享范围。")
        try:
            return present(anchor, receipt, self._grants)
        except (ValueError, TypeError):
            return Panel("返回格式或范围异常。请核对原回执。")


def main():
    print("仅作离线只读演练。所有操作均需另行授权。")
    for label, phrase, grants, result in (
        ("唯一", "继续", [PINE], unique()),
        ("同名", "resume Day Plan", [PINE, BIRCH], dict(state="ambiguous", candidates=[ALPHA, BETA])),
        ("未找到", "继续〈晚间清单〉", [PINE], dict(state="none")),
        ("需核对", "beginning", [PINE], withheld()),
    ):
        client = DemoClient(ScriptedTool(result), grants)
        print(f"\n【{label}】{phrase}")
        print(client.resume(phrase).text)


if __name__ == "__main__":
    main()
