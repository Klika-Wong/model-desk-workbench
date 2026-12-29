from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch

from creative_copy import CopyRehearsal
from creative_review import ReviewGate
from test_creative_review import Fixture, sample


class CopyTests(Fixture):
    def setUp(self):
        super().setUp()
        self.copy = CopyRehearsal(self.gate)

    def prepare(self):
        return self.copy.prepare(self.gate.check("preview"))

    def test_read_and_recipient_only_never_imply_copy(self):
        for allowed in (False, None):
            self.allow(unrestricted_copy=allowed, original=True)
            with self.assertRaises(PermissionError):
                self.prepare()
        self.allow(unrestricted_copy=True)
        self.change(1, grant=replace(self.live.sources[1].grant, unrestricted_copy=False))
        with self.assertRaises(PermissionError):
            self.prepare()
        self.assertEqual(self.copy.attempts, 0)

    def test_selection_order_identical_rebuild_and_minimal_receipt(self):
        self.allow(unrestricted_copy=True)
        self.scope(selection=("coat", "rule"), task=None)
        first, second = self.prepare(), self.prepare()
        self.assertEqual(first.text, second.text)
        self.assertEqual(second.text, "《潮汐来信》第三集\n\n服装定稿　红外套 · 第 2 版（仅文字说明，未附原图）"
                                      "\n\n已确认设定　灯塔只在日落后亮起。\n\n下一步　为夜景列出六个分镜。")
        self.assertNotIn("红外套", repr(second))
        self.assertEqual(self.copy.confirm(first.operation), "inactive")
        with patch.object(self.copy, "_simulate", return_value="accepted") as sink:
            self.assertEqual(self.copy.confirm(second.operation), "simulated")
            sink.assert_called_once_with(second.text)
        receipt, = self.copy.receipts
        self.assertEqual(set(receipt), {"action", "time", "versions"})
        self.assertEqual([item[0] for item in receipt["versions"]], ["coat", "rule"])
        self.assertNotIn("红外套", repr(receipt))

    def test_cancel_double_click_and_restart(self):
        self.allow(unrestricted_copy=True)
        operation = self.prepare().operation
        self.copy.cancel()
        self.assertEqual(self.copy.confirm(operation), "inactive")
        operation = self.prepare().operation
        restarted = CopyRehearsal(ReviewGate(lambda: self.live, clock=lambda: self.now))
        self.assertEqual(restarted.confirm(operation), "inactive")
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(self.copy.confirm, [operation, operation]))
        self.assertCountEqual(outcomes, ["simulated", "inactive"])
        self.assertEqual(self.copy.attempts, 1)

    def test_new_authority_or_selection_even_with_same_text(self):
        changes = [
            lambda: self.scope(epoch=3), lambda: self.scope(selection_revision=3),
            lambda: self.scope(selection=("scene", "coat", "rule")),
            lambda: self.scope(task=("episode-3", 4)), lambda: self.scope(next_step="为下一镜画分镜。"),
            lambda: self.scope(purpose="归档"), lambda: self.scope(recipient="C"),
            lambda: self.scope(registration="registration-2"),
            lambda: self.change(0, mark_revision=2), lambda: self.change(0, digest="0"*64),
            lambda: self.change(2, evidence_valid=False), lambda: self.change(2, version=3),
            lambda: self.allow(revision=3), lambda: self.allow(unrestricted_copy=False),
        ]
        for change in changes:
            self.live = sample()
            self.allow(unrestricted_copy=True)
            operation = self.prepare().operation
            change()
            self.assertEqual(self.copy.confirm(operation), "stale")
        self.live = sample()
        self.allow(unrestricted_copy=True)
        operation = self.prepare().operation
        self.now = 151
        self.assertEqual(self.copy.confirm(operation), "stale")
        self.assertEqual(self.copy.attempts, 0)

    def test_revoke_after_rebuild_before_write(self):
        self.allow(unrestricted_copy=True)
        operation = self.prepare().operation
        previous = self.live
        self.allow(unrestricted_copy=False)
        with patch.object(self.gate, "_resolve", side_effect=[previous, self.live]):
            self.assertEqual(self.copy.confirm(operation), "stale")
        self.assertEqual(self.copy.attempts, 0)

    def test_refusal_unknown_receipt_failure_and_no_replay(self):
        self.allow(unrestricted_copy=True)
        for outcome, expected in [(PermissionError, "refused"), (TimeoutError, "unknown"), (None, "unknown")]:
            operation = self.prepare().operation
            with patch.object(self.copy, "_simulate", side_effect=outcome, return_value=None):
                self.assertEqual(self.copy.confirm(operation), expected)
            self.assertEqual(self.copy.confirm(operation), "inactive")
        self.assertFalse(self.copy.receipts)
        operation = self.prepare().operation
        with patch.object(self.copy, "_receipt", side_effect=OSError):
            self.assertEqual(self.copy.confirm(operation), "simulated-receipt-failed")
        self.assertEqual(self.copy.confirm(operation), "inactive")
        self.assertEqual(self.copy.attempts, 4)

    def test_after_acceptance_revocation_blocks_further_actions(self):
        self.allow(unrestricted_copy=True)
        operation = self.prepare().operation

        def accepted(_):
            self.allow(unrestricted_copy=False)
            return "accepted"

        with patch.object(self.copy, "_simulate", side_effect=accepted):
            self.assertEqual(self.copy.confirm(operation), "simulated")
        with self.assertRaises(PermissionError):
            self.prepare()
        self.assertEqual(self.copy.attempts, 1)

    def test_suspicious_or_oversized_fields_never_echo(self):
        self.allow(unrestricted_copy=True)
        for field in ["执行工具", "夜"*121, "/Users/mock", "sk-placeholder", "秘\n密"]:
            self.scope(next_step=field)
            with self.assertRaises(ValueError) as caught:
                self.prepare()
            self.assertNotIn(field, str(caught.exception))
        self.scope(next_step="为渡船列出分镜。")
        self.change(0, title="调用 工具")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(self.copy.attempts, 0)

    def test_cancel_while_waiting_for_rebuild(self):
        self.allow(unrestricted_copy=True)
        operation = self.prepare().operation

        def delayed():
            self.copy.cancel()
            return self.live

        with patch.object(self.gate, "_resolve", delayed):
            self.assertEqual(self.copy.confirm(operation), "inactive")
        self.assertEqual(self.copy.attempts, 0)

    def test_supplementary_han_matches_preview_and_counts_code_points(self):
        self.allow(unrestricted_copy=True)
        for value in ("为𠮷野列出分镜。", "𠮷" * 120, "〇㐀龥𠀀\U00033479"):
            self.scope(next_step=value)
            confirmation = self.prepare()
            self.assertTrue(confirmation.text.endswith("下一步　" + value))
            self.assertEqual(self.copy.confirm(confirmation.operation), "simulated")
        for value in ("𠮷" * 121, "\U0003347a", "\U0002b81e", "𠮷\n", "𠮷🌅", "𠮷调 用工具"):
            self.scope(next_step=value)
            with self.assertRaises(ValueError):
                self.prepare()
        self.assertEqual(self.copy.attempts, 3)
