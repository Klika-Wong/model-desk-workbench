"""Synthetic group/task and archive receipts. Never access any host installation."""
from dataclasses import replace

from native_sessions import Host, Target, handle
from test_native_sessions import NativeCase
from test_native_server_turns import turn


def receipt(target, archived=False):
    return dict(source=target.source, cwd=target.project, groupId=target.group, taskId=target.task,
                sessionId=target.session, root=True, archived=archived)


class ArchiveCase(NativeCase):
    def setUp(self):
        super().setUp()
        self.t = Target(self.project, "workbuddy", "isolated", group="test-group", task="test-task")
        self.targets = [self.t]
        self.rows = {self.t.source: [receipt(self.t)]}
        self.reads = []
        self.allowed = {"check", "read"}
        self.host = Host(lambda t, a: a in self.allowed and
                         any(replace(row, archived=t.archived) == t for row in self.targets),
                         archive_targets=lambda project: self.targets,
                         archive_lookup=lambda t: self.rows.get(t.source, []), archive_turns=self.public)

    def public(self, target, start, limit):
        self.reads.append(target)
        return dict(receipt(target, target.archived), start=start, more=False, turns=[turn("public", "answer")])

    def query(self, **params):
        data = dict(project=self.project, source=self.t.source, task=self.t.task, group=self.t.group,
                    session=self.t.session, action="check")
        return handle(self.store, self.host, dict(data, **params))

    def inventory(self):
        return handle(self.store, self.host, dict(project=self.project, action="inventory"))


class TestWorkBuddy(ArchiveCase):
    def test_mismatched_turn_owner_is_never_exported(self):
        from dataclasses import replace
        original = self.host
        for field in ("groupId", "taskId", "sessionId", "threadId", "cwd", "source"):
            def foreign(*args):
                page = self.public(*args)
                page["turns"][0][field] = "other"
                return page
            self.host = replace(original, archive_turns=foreign)
            result = self.query(action="read")
            self.assertEqual(result["turns"], [], field)
            self.assertNotEqual(result["api"], "ok")

    def test_archive_read_restore_and_group_identity(self):
        row = self.rows["workbuddy"][0]
        original = dict(row)
        self.assertEqual(self.inventory()["active"][0]["task"], self.t.task)
        row["archived"] = True
        self.assertEqual(self.inventory()["active"], [])
        self.assertEqual(self.query()["archive_state"], "archived")
        self.assertEqual(self.query(action="read")["reason"], "archive_changed")
        out = self.query(action="read", archived=True)
        self.assertEqual(out["archive_state"], "archived")
        self.assertEqual(out["turns"], [dict(index=0, question="public", answer="answer")])
        self.assertNotIn("hidden", str(out))
        row["archived"] = False
        self.assertEqual(self.query()["archive_state"], "active")
        self.assertEqual(original, row)
        self.assertEqual(self.reads, [replace(self.t, archived=True)])
        self.assertEqual(self.query(action="read")["archive_state"], "active")

    def test_conflicting_read_receipt_keeps_archive_unknown(self):
        for bad in (dict(error="unavailable"), dict(ok=False), dict(success=False)):
            self.rows["workbuddy"] = [dict(receipt(self.t), **bad)]
            self.assertEqual(self.query()["archive_state"], "unknown")
            self.assertFalse(self.inventory()["active"])
            self.assertFalse(self.query(action="read")["turns"])
            self.rows["workbuddy"] = [receipt(self.t)]
            def mixed(*args):
                return dict(self.public(*args), **bad)
            self.host = replace(self.host, archive_turns=mixed)
            out = self.query(action="read")
            self.assertEqual(out["archive_state"], "unknown")
            self.assertFalse(out["turns"])
        self.assertEqual(len(self.reads), 3)

    def test_callback_failures_are_opaque_for_inventory_state_and_content(self):
        def fail(*_):
            raise KeyError("synthetic-private-value")
        for field in ("authorize", "archive_targets", "archive_lookup", "archive_turns"):
            with self.subTest(callback=field):
                original = self.host
                self.host = replace(original, **{field: fail})
                out = self.inventory() if field == "archive_targets" else self.query(action="read")
                self.assertNotEqual(out["api"], "ok")
                self.assertFalse(out.get("turns"))
                self.assertNotIn("synthetic-private-value", str(out))
                if field == "authorize":
                    self.assertEqual(self.query()["api"], "denied")
                self.host = original

    def test_wrong_group_wrong_task_missing_or_malformed_status_are_unknown(self):
        for change in (dict(taskId="other"), dict(groupId="other"), dict(sessionId="other"),
                       dict(archived=None), dict(archived=0), dict(cwd=self.project+"/child"), dict(root=False)):
            self.rows["workbuddy"] = [dict(receipt(self.t), **change)]
            self.assertEqual(self.query()["archive_state"], "unknown")
            self.assertEqual(self.inventory()["active"], [])
            self.assertEqual(self.query(action="read")["turns"], [])
        self.assertFalse(self.reads)

    def test_access_to_metadata_does_not_grant_transcript(self):
        self.allowed = {"check"}
        self.assertEqual(self.query(action="read")["reason"], "not_authorized")
        self.assertEqual(self.query(task="foreign")["api"], "denied")
        with self.assertRaises(ValueError):
            self.query(group="")
        self.assertFalse(self.reads)

    def test_unavailable_and_duplicate_records_never_appear_active(self):
        self.rows["workbuddy"] = []
        self.assertEqual(self.query()["archive_state"], "unknown")
        self.rows["workbuddy"] = [receipt(self.t)] * 2
        self.assertEqual(self.inventory()["active"], [])
        self.assertEqual(self.query(action="read")["turns"], [])
        self.targets.append(self.t)
        self.assertEqual(self.inventory()["api"], "unknown")

    def test_mismatch_after_read_returns_no_content(self):
        def changed(target, start, limit):
            result = self.public(target, start, limit)
            self.rows["workbuddy"][0].update(archived=True)
            return result
        self.host = replace(self.host, archive_turns=changed)
        out = self.query(action="read")
        self.assertEqual(out["reason"], "archive_changed")
        self.assertNotIn("public", str(out))


class TestAntigravity(ArchiveCase):
    def setUp(self):
        super().setUp()
        self.cli = Target(self.project, "antigravity-cli", "same-id")
        self.desktop = replace(self.cli, source="antigravity-desktop")
        self.targets.extend([self.cli, self.desktop])
        self.rows.update({self.cli.source: [receipt(self.cli, True)], self.desktop.source: [receipt(self.desktop)]})

    def agy(self, target, **args):
        return self.query(source=target.source, session=target.session, group="", task="", **args)

    def test_identical_ids_on_two_clients_remain_separate_after_restore(self):
        from native_archive import display_lines
        self.assertEqual(self.agy(self.cli)["archive_state"], "archived")
        self.assertEqual(self.agy(self.desktop)["archive_state"], "active")
        self.assertEqual(display_lines(self.inventory(), active_only=True),
                         ["WorkBuddy · test-group / test-task · 活跃", "Antigravity 桌面端 · same-id · 活跃"])
        self.rows[self.cli.source][0].update(archived=False)
        self.rows[self.desktop.source][0].update(archived=True)
        self.assertEqual(self.agy(self.cli)["archive_state"], "active")
        self.assertEqual(self.agy(self.desktop)["archive_state"], "archived")
        self.assertEqual(self.rows[self.cli.source][0], receipt(self.cli))

    def test_unconfigured_desktop_unknown_and_no_cross_client_read(self):
        from native_archive import display_lines
        self.targets.remove(self.desktop)
        lines = display_lines(self.inventory())
        self.assertIn("Antigravity CLI · same-id · 已归档", lines)
        self.assertIn("Antigravity 桌面端 · 未知", lines)
        self.assertEqual(self.agy(self.desktop, action="read")["reason"], "not_authorized")
        self.assertEqual(self.agy(self.cli, action="read", archived=True)["turns"][0]["question"], "public")
        self.assertEqual(self.reads, [replace(self.cli, archived=True)])

    def test_read_state_follows_each_client_through_archive_and_restore(self):
        for archived in (True, False):
            for target, state in ((self.cli, archived), (self.desktop, not archived)):
                self.rows[target.source][0]["archived"] = state
                out = self.agy(target, action="read", archived=state)
                self.assertEqual(out["api"], "ok")
                self.assertEqual(out["archive_state"], "archived" if state else "active")
                self.assertEqual(self.reads[-1], replace(target, archived=state))
                stale = self.agy(target, action="read", archived=not state)
                self.assertEqual(stale["archive_state"], "unknown")
                self.assertFalse(stale["turns"])

    def test_non_unique_source_stops_before_content_access(self):
        self.rows[self.cli.source].append(receipt(self.cli))
        self.assertEqual(self.agy(self.cli)["archive_state"], "unknown")
        self.assertEqual(self.agy(self.cli, action="read", archived=True)["turns"], [])
        self.assertEqual(self.agy(self.desktop)["archive_state"], "active")
        self.rows[self.cli.source] = [receipt(self.desktop, True)]
        self.assertEqual(self.agy(self.cli, action="read", archived=True)["turns"], [])
        self.assertEqual(self.reads, [])

    def test_receipt_must_bind_to_same_project_and_session(self):
        for key, value in (("sessionId", "other"), ("cwd", "/other"), ("source", "antigravity")):
            self.rows[self.cli.source] = [dict(receipt(self.cli), **{key: value})]
            self.assertEqual(self.agy(self.cli)["archive_state"], "unknown")
            self.assertEqual(self.agy(self.cli, action="read")["turns"], [])
        self.assertEqual(self.reads, [])
        with self.assertRaises(ValueError):
            self.query(source="antigravity")
