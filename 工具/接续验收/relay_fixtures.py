"""Fictional, in-memory fixtures only. No native or production relay imports."""
from copy import deepcopy


TOOL = "workbench_global_resume"
ALPHA = dict(title="晨间清单", workspace="青松", source="Codex")
BETA = dict(title="晨间清单", workspace="白桦", source="WorkBuddy")


def unique():
    return dict(state="ready", target=ALPHA.copy(), answer="演练 A2", requires_confirmation=False)


def withheld():
    return dict(state="withheld", question=None, answer=None, requires_confirmation=True)


class ScriptedTool:
    """One scripted response per invocation. The connection, not anchor text, supplies identity."""
    def __init__(self, *responses, client="演练端"):
        self.calls = []
        self.client = client
        self._responses = iter(responses)

    def call(self, tool, arguments):
        if tool != TOOL or set(arguments) != {"anchor"} or not isinstance(arguments["anchor"], str):
            raise ValueError("unexpected call shape")
        self.calls.append((tool, deepcopy(arguments)))
        response = next(self._responses)
        if isinstance(response, Exception):
            raise response
        return deepcopy(response)


def assert_read_only(test, reader, source, anchor, expected):
    before = deepcopy(source)
    result = reader.call(TOOL, {"anchor": anchor})
    test.assertEqual(before, source, "source data or cursor changed")
    test.assertEqual(result, expected)
    return result
