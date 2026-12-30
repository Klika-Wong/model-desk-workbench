"""Exercise only synthetic public items from a fake Codex App Server."""
from copy import deepcopy
from uuid import uuid4

from native_sessions import Host
from test_native_sessions import NativeCase


def turn(question, answer):
    return dict(id=uuid4().hex, status="completed", itemsView="full", items=[
        dict(type="hookPrompt", text="hidden instruction"),
        dict(type="userMessage", content=[dict(type="text", text=question)]),
        dict(type="commandExecution", output="hidden command"),
        dict(type="agentMessage", phase="commentary", text="hidden progress"),
        dict(type="functionCallOutput", text="hidden tool"),
        dict(type="reasoning", text="hidden reasoning"),
        dict(type="agentMessage", phase="final_answer", text=answer)])


class TestPublicTurns(NativeCase):
    def setUp(self):
        super().setUp()
        self.questions = ["第一问 " + uuid4().hex, "Follow-up? " + uuid4().hex]
        self.turns = [turn(q, "Reply " + str(i)) for i, q in enumerate(self.questions)]
        self.pages = 0
        self.cx.host = Host(lambda t, action: self.cx.allowed and action == "read", self.rpc)

    def rpc(self, method, params):
        if method != "thread/turns/list":
            return self.cx.rpc(method, params)
        self.pages += 1
        self.assertEqual((params["threadId"], params["sortDirection"], params["itemsView"]),
                         ("isolated", "asc", "full"))
        pos = int(params["cursor"] or "0")
        return dict(data=deepcopy(self.turns[pos:pos+1]),
                    nextCursor=str(pos+1) if pos+1 < len(self.turns) else None)

    def test_normal_and_delegated_questions_are_exact_public_pairs(self):
        for source in ("user", "agent_created_thread"):
            self.cx.thread.update(threadSource=source)
            out = self.check(action="read", start=0)
            self.assertEqual(out["turns"], [dict(index=i, question=q, answer="Reply " + str(i))
                                             for i, q in enumerate(self.questions)])
            self.assertNotIn("hidden", str(out))
            self.assertNotIn("thread/section/move", self.cx.calls)

    def test_late_foreign_turn_discards_entire_page(self):
        for field in ("sessionId", "cwd", "projectId", "threadId", "archived"):
            with self.subTest(field=field):
                self.turns[1][field] = "foreign"
                out = self.check(action="read")
                self.assertEqual(out["reason"], "owner_changed")
                self.assertEqual(out["turns"], [])
                del self.turns[1][field]

    def test_start_and_limit(self):
        page = self.check(action="read", start=0, limit=1)
        self.assertEqual(page["next_start"], 1)
        self.assertEqual(self.check(action="read", start=1)["turns"][0]["index"], 1)
        self.assertEqual(self.check(action="read", start=2)["reason"], "end_of_history")
        self.assertNotIn("turns", self.check(action="read", start=True))

    def test_interrupted_partial_hidden_or_unattributed_never_complete(self):
        for change in (dict(status="interrupted"), dict(status="inProgress"), dict(status="failed"),
                       dict(itemsView="summary"), dict(rootTurnId="child"), dict(error=dict(detail="hidden"))):
            self.turns[0] = dict(turn("hidden", "hidden"), **change)
            out = self.check(action="read")
            self.assertEqual(out["skipped"], 1)
            self.assertEqual(out["turns"][0]["index"], 1)
            self.assertNotIn("hidden", str(out))
        self.turns = [turn("hidden", "hidden")]
        self.turns[0]["items"][-1]["moderation"] = dict(moderated=True)
        self.assertEqual(self.check(action="read")["reason"], "no_public_turns")
        self.turns[0]["items"][-1] = dict(type="agentMessage", phase="partial_answer", text="hidden")
        self.assertFalse(self.check(action="read")["turns"])

    def test_unbound_subagent_wrong_cwd_and_no_scope_never_fetch_turns(self):
        before = dict(self.cx.thread)
        for change in (dict(threadSource="subagent"), dict(parentThreadId="other"), dict(forkedFromId="parent"),
                       dict(agentRole="subagent"), dict(source={"subAgent": {}}),
                       dict(attachedToThreadId="foreign"), dict(cwd=self.project+"/other"), dict(id="other")):
            self.cx.thread = dict(before, **change)
            self.assertEqual(self.check(action="read")["reason"], "identity_or_history_unverified")
        self.cx.allowed = False
        self.assertEqual(self.check(action="read")["reason"], "not_authorized")
        self.assertEqual(self.pages, 0)

    def test_moderated_questions_and_text_blocks_are_not_public(self):
        for field in ("turn", "user", "block"):
            first = turn("withheld", "not public")
            user = first["items"][1]
            row = {"turn": first, "user": user, "block": user["content"][0]}[field]
            row["moderation"] = {"moderated": True}
            self.turns[0] = first
            out = self.check(action="read")
            self.assertEqual(out["skipped"], 1)
            self.assertEqual([pair["index"] for pair in out["turns"]], [1])
            self.assertNotIn("withheld", str(out))
            self.assertNotIn("not public", str(out))

    def test_failed_metadata_cannot_authorize_content_or_verify_public_turns(self):
        withheld = "fixture-private-question-" + uuid4().hex
        for bad in (dict(ok=False), dict(success=False), dict(error="adapter failure")):
            saved = self.cx.thread
            self.cx.thread = dict(saved, **bad)
            pages = self.pages
            self.assertFalse(self.check(action="read")["turns"])
            self.assertEqual(self.pages, pages)
            self.cx.thread = saved
            for item in ("turn", "question", "answer"):
                first = turn(withheld, "unavailable")
                row = {"turn": first, "question": first["items"][1], "answer": first["items"][-1]}[item]
                row.update(bad)
                self.turns[0] = first
                out = self.check(action="read")
                self.assertEqual(out["skipped"], 1)
                self.assertNotIn(withheld, str(out))

    def test_read_discards_output_on_source_change_or_late_grant_failure(self):
        for issue in ("source", "late_grant"):
            self.cx.thread["source"] = "appServer"
            final_checks = 0
            listings = 0
            def rpc(method, params):
                nonlocal listings
                result = self.rpc(method, params)
                if method == "thread/list":
                    listings += 1
                    result["data"] = [self.cx.thread]
                elif issue == "source":
                    self.cx.thread["source"] = "cli"
                return result
            def grant(*_):
                nonlocal final_checks
                if listings == 2:
                    final_checks += 1
                    if final_checks == 2 and issue == "late_grant":
                        raise RuntimeError("adapter offline")
                return True
            self.cx.host = Host(grant, rpc)
            out = self.check(action="read")
            self.assertNotEqual(out["api"], "ok")
            self.assertFalse(out.get("turns"))
            self.assertNotIn(self.questions[0], str(out))

    def test_denial_mid_pagination_discards_partial_bodies(self):
        self.cx.host = Host(lambda t, action: self.pages == 0, self.rpc)
        out = self.check(action="read")
        self.assertEqual(self.pages, 1)
        self.assertEqual(out["reason"], "not_authorized")
        self.assertNotIn(self.questions[0], str(out))

    def test_mismatched_thread_drops_all_pages(self):
        for level in ("page", "turn"):
            def changed(method, params):
                result = self.rpc(method, params)
                if method == "thread/turns/list" and params["cursor"]:
                    row = result if level == "page" else result["data"][0]
                    row["threadId"] = "elsewhere"
                return result
            self.cx.host = Host(lambda t, action: True, changed)
            out = self.check(action="read")
            self.assertEqual(out["reason"], "owner_changed")
            self.assertFalse(out["turns"])

    def test_ambiguous_history_and_wrong_identity_on_second_read(self):
        self.turns[1]["id"] = self.turns[0]["id"]
        self.assertEqual(self.check(action="read")["reason"], "ambiguous_history")
        self.turns[1]["id"] = "second"
        def changing_rpc(method, params):
            data = self.rpc(method, params)
            if method == "thread/turns/list":
                self.cx.thread.update(sessionId="changed")
            return data
        self.cx.host = Host(lambda t, action: True, changing_rpc)
        out = self.check(action="read")
        self.assertEqual(out["reason"], "owner_changed")
        self.assertFalse(out["turns"])


class TestCodexArchive(NativeCase):
    def setUp(self):
        super().setUp()
        self.turns = [turn("Q1 " + uuid4().hex, "A1"), turn("Q2 " + uuid4().hex, "A2")]
        self.probes, self.reads = [], 0
        self.cx.host = Host(lambda t, action: t.project == self.project and t.session == "isolated", self.rpc)

    def rpc(self, method, params):
        if method == "thread/list":
            self.probes.append(params["archived"])
            self.assertEqual(params["includedThreadIds"], ["isolated"])
            self.assertEqual(params["cwd"], self.project)
            self.assertTrue(params["currentAccountOnly"])
            return self.cx.rpc(method, params)
        if method == "thread/turns/list":
            self.reads += 1
            self.assertEqual(params["threadId"], "isolated")
            return dict(data=deepcopy(self.turns))
        raise AssertionError("unexpected operation")

    def test_same_public_pairs_before_during_and_after_archiving(self):
        snapshot = deepcopy(self.turns)
        live = self.check(action="read")
        self.cx.archived = True
        default = self.check(action="read")
        self.assertEqual(default["reason"], "archived")
        self.assertFalse(default["turns"])
        self.assertEqual(self.reads, 1)
        history = self.check(action="read", archived=True)
        self.cx.archived = False
        restored = self.check(action="read")
        self.assertEqual([x["archive_state"] for x in (live, history, restored)], ["active", "archived", "active"])
        self.assertEqual(live["turns"], history["turns"])
        self.assertEqual(live["turns"], restored["turns"])
        self.assertEqual(len(restored["turns"]), 2)
        self.assertEqual(self.turns, snapshot)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM v6_kv").fetchone()[0], 0)

    def test_archive_denial_precedes_metadata_lookup(self):
        self.cx.archived = True
        self.cx.host = Host(lambda t, action: not t.archived, self.rpc)
        self.assertEqual(self.check(action="read", archived=True)["reason"], "not_authorized")
        self.assertEqual(self.probes, [])
        self.assertEqual(self.check(action="read")["reason"], "not_authorized")
        self.assertEqual(self.probes, [False])
        self.assertEqual(self.reads, 0)

    def test_archive_change_of_origin_or_restoration_drops_reply(self):
        for change in ("source", "restored"):
            self.cx.archived = True
            self.cx.thread["source"] = "appServer"
            def rpc(method, params):
                out = self.rpc(method, params)
                if method == "thread/turns/list":
                    if change == "source":
                        self.cx.thread["source"] = "cli"
                    else:
                        self.cx.archived = False
                return out
            self.cx.host = Host(lambda *_: True, rpc)
            out = self.check(action="read", archived=True)
            self.assertEqual(out["api"], "unavailable")
            self.assertFalse(out["turns"])
            self.assertNotIn("A1", str(out))
            self.assertTrue(all(self.probes))

    def test_missing_source_is_distinct_and_does_not_scan_other_sessions(self):
        def absent(method, params):
            self.assertEqual(method, "thread/list")
            self.assertEqual(params["includedThreadIds"], ["isolated"])
            return dict(data=[])
        self.cx.host = Host(lambda t, action: True, absent)
        self.assertEqual(self.check(action="read")["reason"], "source_missing")
        self.assertEqual(self.check(action="read", archived=True)["reason"], "source_missing")

    def test_mismatch_never_falls_back_to_archived(self):
        self.cx.thread["cwd"] = self.project + "/other"
        self.assertEqual(self.check(action="read")["reason"], "identity_or_history_unverified")
        self.assertEqual(self.probes, [False])
        self.assertEqual(self.reads, 0)
