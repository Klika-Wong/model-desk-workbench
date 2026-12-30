"""No user directories, native databases, model calls or desktop clients."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from native_sessions import Host, Target, handle, _key


class FixtureStore:
    def __init__(self, path):
        self.project = Path(path).resolve()
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE v6_kv (key TEXT PRIMARY KEY, data TEXT NOT NULL)")

    @contextmanager
    def connect(self, *, write=False):
        with self.db:
            yield self.db

    def get_value(self, key):
        row = self.db.execute("SELECT data FROM v6_kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None


class CodexFixture:
    def __init__(self, project):
        self.thread = dict(id="isolated", cwd=project, sessionId="parent", projectId="sandbox",
                           source="appServer", threadSource="agent_created_thread", section=None)
        self.sections = []
        self.recent = []
        self.calls = []
        self.archived = False
        self.drop_create = self.drop_move = False
        self.allowed = True
        self.host = Host(lambda t, action: self.allowed, self.rpc, lambda: self.recent)

    def rpc(self, method, params):
        self.calls.append(method)
        if method == "thread/list":
            assert params["includedThreadIds"] == ["isolated"] and params["currentAccountOnly"]
            if params["archived"] != self.archived:
                return dict(data=[])
            if "sectionId" in params and (self.thread["section"] or {}).get("id") != params["sectionId"]:
                return dict(data=[])
            return dict(data=[dict(self.thread)])
        if method == "threadSection/list":
            return dict(data=list(self.sections))
        if method == "threadSection/create":
            self.sections.append(dict(id="first", name=params["name"]))
            if self.drop_create:
                raise TimeoutError("sensitive RPC details")
            return dict(section=self.sections[-1])
        if method == "thread/section/move":
            assert params == dict(threadId="isolated", sectionId="first")
            if not self.drop_move:
                self.thread.update(section=dict(self.sections[-1]))
            return {}
        raise AssertionError(method)


class NativeCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = FixtureStore(tmp.name)
        self.addCleanup(self.store.db.close)
        self.project = str(self.store.project)
        self.cx = CodexFixture(self.project)

    def request(self, **args):
        return dict(dict(project=self.project, source="codex", session="isolated", action="sync"), **args)

    def check(self, **args):
        return handle(self.store, self.cx.host, self.request(**args))


class TestCodexSection(NativeCase):
    def test_move_once_recheck_membership_and_desktop_independently(self):
        out = self.check()
        self.assertEqual((out["api"], out["member"], out["desktop"]), ("ok", "verified", "pending_refresh"))
        self.cx.recent.append("first")
        self.assertEqual(self.check()["desktop"], "visible")
        self.assertEqual(self.cx.calls.count("threadSection/create"), 1)
        self.assertEqual(self.cx.calls.count("thread/section/move"), 1)
        self.cx.host = Host(self.cx.host.authorize, self.cx.rpc)
        self.assertEqual(self.check()["desktop"], "unsupported")

    def test_ack_does_not_prove_membership(self):
        self.cx.drop_move = True
        self.cx.recent.append("first")
        out = self.check()
        self.assertEqual((out["api"], out["member"], out["desktop"]), ("ok", "unknown", "visible"))

    def test_move_rechecks_all_identity_fields_even_for_shared_adapter_objects(self):
        original = dict(self.cx.thread)
        for key, new in (("projectId", "other"), ("projectId", None), ("sessionId", "other"),
                         ("source", "cli"), ("threadSource", "user")):
            with self.subTest(key=key, value=new):
                self.cx.calls.clear()
                self.cx.thread = dict(original)
                def rpc(method, params):
                    data = self.cx.rpc(method, params)
                    if method == "thread/list":
                        data["data"] = [self.cx.thread]
                    if method == "threadSection/list":
                        self.cx.thread[key] = new
                    return data
                self.cx.host = Host(lambda *_: True, rpc)
                self.assertEqual(self.check()["api"], "unknown")
                self.assertNotIn("thread/section/move", self.cx.calls)

    def test_partial_lookup_and_conflicting_ack_never_report_a_move(self):
        for cursor in (False, 0, "", "more"):
            def rpc(method, params):
                return dict(self.cx.rpc(method, params), nextCursor=cursor)
            self.cx.host = Host(lambda *_: True, rpc)
            self.assertEqual(self.check()["api"], "unknown")
            self.assertNotIn("threadSection/create", self.cx.calls)
        for ack in ({"error": "declined"}, {"ok": False}, {"status": "failed"}):
            def rpc(method, params):
                return ack if method == "thread/section/move" else self.cx.rpc(method, params)
            self.cx.host = Host(lambda *_: True, rpc)
            out = self.check()
            self.assertEqual((out["api"], out["member"]), ("unknown", "unknown"))
            self.assertFalse(out.get("moved"))
            self.assertNotIn("declined", str(out))

    def test_source_change_after_move_does_not_verify_membership(self):
        def rpc(method, params):
            data = self.cx.rpc(method, params)
            if method == "thread/section/move":
                self.cx.thread["source"] = "cli"
            return data
        self.cx.host = Host(lambda *_: True, rpc)
        out = self.check()
        self.assertEqual((out["api"], out["member"]), ("ok", "unknown"))

    def test_nested_section_with_failure_flag_is_never_verified(self):
        self.check()
        self.cx.thread["section"]["success"] = False
        self.cx.calls.clear()
        self.assertEqual(self.check()["member"], "unknown")
        self.assertNotIn("thread/section/move", self.cx.calls)

    def test_archive_then_restore_uses_same_target_without_mutating_client(self):
        self.check()
        self.cx.calls.clear()
        original = dict(self.cx.thread)
        for archived in (True, False):
            self.cx.archived = archived
            out = self.check(action="check", archived=archived)
            self.assertEqual(out["member"], "verified")
            self.assertEqual(out["archive_state"], "archived" if archived else "active")
        self.assertEqual(self.cx.thread, original)
        self.assertTrue(set(self.cx.calls) <= {"thread/list", "threadSection/list"})

    def test_no_adoption_of_other_or_renamed_section(self):
        self.check()
        self.cx.calls.clear()
        self.cx.sections[0].update(name="Changed elsewhere")
        self.assertEqual(self.check()["member"], "unknown")
        self.assertNotIn("thread/section/move", self.cx.calls)
        self.assertNotIn("threadSection/create", self.cx.calls)
        self.cx.thread.update(section=dict(id="elsewhere"))
        self.store.db.execute("DELETE FROM v6_kv")
        self.assertEqual(self.check()["api"], "unknown")
        self.assertNotIn("threadSection/create", self.cx.calls)

    def test_incomplete_create_never_retried_after_lost_reply(self):
        self.cx.drop_create = True
        for _ in range(2):
            out = self.check()
            self.assertEqual(out["api"], "unknown")
            self.assertNotIn("sensitive", str(out))
        self.assertEqual(self.cx.calls.count("threadSection/create"), 1)
        self.assertNotIn("thread/section/move", self.cx.calls)

    def test_wrong_host_mapping_and_owner_refused(self):
        key = _key(Target(self.project, "codex", "isolated"))
        self.store.db.execute("INSERT INTO v6_kv VALUES(?,?)",
                              (key, json.dumps(dict(scope=[self.project, "other"], id="first"))))
        self.assertEqual(self.check()["api"], "unknown")
        self.cx.thread.update(cwd=self.project + "/child")
        self.assertEqual(self.check()["api"], "unknown")
        self.assertNotIn("threadSection/create", self.cx.calls)
        self.assertNotIn("thread/section/move", self.cx.calls)

    def test_no_grant_or_external_override(self):
        self.cx.allowed = False
        self.assertEqual(self.check()["api"], "denied")
        for params in (dict(authorized=True), dict(project="/other"), dict(section="fake"), dict(archived=True)):
            with self.assertRaises(ValueError):
                self.check(**params)
        self.assertEqual(handle(self.store, None, self.request())["api"], "unsupported")
        self.assertEqual(self.cx.calls, [])

    def test_adapter_exceptions_never_reach_http_error_formatters(self):
        for failure in (TypeError, KeyError, LookupError, PermissionError):
            def fail(*_):
                raise failure("synthetic-private-value")
            self.cx.host = Host(fail, self.cx.rpc)
            out = self.check(action="read")
            self.assertEqual(out["api"], "denied")
            self.assertNotIn("synthetic-private-value", str(out))
            self.cx.host = Host(lambda *_: True, fail)
            out = self.check()
            self.assertNotIn("synthetic-private-value", str(out))
            self.assertIn(out["api"], ("denied", "unknown"))
        self.assertFalse(self.cx.calls)
        self.cx.host = Host(lambda *_: True, self.cx.rpc, fail)
        out = self.check()
        self.assertEqual(out["desktop"], "unknown")
        self.assertNotIn("synthetic-private-value", str(out))
