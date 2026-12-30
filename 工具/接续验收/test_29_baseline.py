import unittest

from relay_fixtures import ALPHA, BETA, ScriptedTool, assert_read_only, unique


class ReadOnlyContract(unittest.TestCase):
    def test_scoped_connection_and_revocation(self):
        source = dict(records=[ALPHA.copy(), BETA.copy()], cursor=17)
        empty = dict(state="none")
        choices = dict(state="ambiguous", candidates=[ALPHA, BETA])
        # Scripted snapshots before grant, after one grant, after two, and revoked.
        reader = ScriptedTool(empty, unique(), choices, empty)
        for allowed in ([], [ALPHA], [ALPHA, BETA], []):
            source["allowed"] = allowed
            expected = empty if not allowed else unique() if len(allowed) == 1 else choices
            result = assert_read_only(self, reader, source, "继续", expected)
            if BETA not in allowed:
                self.assertNotIn(BETA["workspace"], str(result))
        self.assertEqual(len(reader.calls), 4)

    def test_assertion_catches_changed_cursor_or_source(self):
        for key in ("cursor", "records"):
            source = dict(records=[ALPHA], cursor=17)

            class MutatingReader:
                def call(self, tool, args):
                    source[key] = None
                    return unique()

            with self.assertRaisesRegex(AssertionError, "cursor changed"):
                assert_read_only(self, MutatingReader(), source, "继续", unique())

    def test_call_cannot_add_client_or_scope(self):
        for key in ("client", "workspace", "grant"):
            with self.assertRaises(ValueError):
                ScriptedTool(unique()).call("workbench_global_resume", {"anchor": "继续", key: "other"})
