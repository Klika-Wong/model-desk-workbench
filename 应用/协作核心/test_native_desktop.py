"""Disposable desktop bindings and host receipts only."""
from copy import deepcopy
import json
from unittest.mock import patch

from native_desktop import perform
from native_sessions import Host
from test_native_sessions import NativeCase
from test_native_server_turns import turn


class DesktopNative(NativeCase):
    def rpc(self, method, params):
        if method == "thread/read":
            self.assertEqual(params, {"threadId": "isolated", "includeTurns": False})
            return {"thread": deepcopy(self.detail)}
        if method == "thread/turns/list":
            return {"data": self.messages}
        page = self.cx.rpc(method, params)
        if method == "thread/list":
            page = deepcopy(page)
            for t in page["data"]:
                t["threadSource"] = None
        return page

    def setUp(self):
        super().setUp()
        self.detail = deepcopy(self.cx.thread)
        self.messages = [turn("first", "one"), turn("second", "two")]
        self.host = Host(lambda t, a: self.cx.allowed, self.rpc)

    def test_default_rpc_and_archive_cycle(self):
        with patch("native_desktop.app_server") as server:
            server.return_value.__enter__.return_value = self.rpc
            self.assertEqual(perform(self.store, self.request())["member"], "verified")
            self.assertFalse(perform(self.store, self.request())["moved"])
            for archived in (False, True, False):
                self.cx.archived = archived
                r = perform(self.store, self.request(action="read", archived=archived))
                self.assertEqual([t["answer"] for t in r["turns"]], ["one", "two"])
                self.assertEqual(r["archive_state"], "archived" if archived else "active")
                if archived:
                    self.assertFalse(perform(self.store, self.request(action="read"))["turns"])

    def test_metadata_is_not_permission(self):
        for key, value in (("sessionId", "wrong"), ("id", "wrong"), ("cwd", "wrong"),
                           ("source", "exec"), ("threadSource", None), ("parentThreadId", "child")):
            self.detail = dict(self.cx.thread, **{key: value})
            result = perform(self.store, self.request(action="read"), connected=self.host)
            self.assertFalse(result["turns"])
        self.cx.allowed = False
        self.assertEqual(perform(self.store, self.request(), connected=self.host)["api"], "denied")

    def test_separate_sources_and_restoration(self):
        for source in ("workbuddy", "antigravity-cli", "antigravity-desktop"):
            for archived in (False, True, False):
                data = self.request(action="read", source=source, archived=archived)
                page = dict(source=source, cwd=self.project, sessionId="isolated", root=True,
                            archived=archived, start=0, more=False, turns=deepcopy(self.messages))
                if source == "workbuddy":
                    data.update(group="g", task="t")
                    page.update(groupId="g", taskId="t")
                result = perform(self.store, data, json.dumps(page).encode())
                self.assertEqual(result["evidence"], "snapshot")
                self.assertEqual([p["answer"] for p in result["turns"]], ["one", "two"])
                self.assertEqual(result["archive_state"], "archived" if archived else "active")
                page["turns"][1]["sessionId"] = "foreign"
                self.assertFalse(perform(self.store, data, json.dumps(page).encode())["turns"])
                self.assertEqual(perform(self.store, data)["api"], "unsupported")
                if source == "workbuddy":
                    page["groupId"] = "other"
                else:
                    page["source"] = "workbuddy"
                self.assertFalse(perform(self.store, data, json.dumps(page).encode())["turns"])

    def test_duplicate_json_keys_and_overlarge_receipts(self):
        request = self.request(action="read", source="antigravity-cli")
        for raw in (b'{"source":"x","source":"y"}', b" " * 1048577):
            with self.assertRaises(ValueError):
                perform(self.store, request, raw)
