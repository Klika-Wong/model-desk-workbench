from dataclasses import replace
import unittest

from relay_evidence import Hop, check_chain


PATH = ["Codex", "WorkBuddy", "Antigravity", "Codex", "Antigravity", "WorkBuddy", "Codex"]
PAIRS = list(zip(PATH, PATH[1:]))


def sample(anchor="继续", restart=False):
    return [Hop(a, b, f"blank-{i}", f"M{i}", f"M{i + 1}", anchor=anchor, restarted=restart and i == 0)
            for i, (a, b) in enumerate(PAIRS)]


class Matrix(unittest.TestCase):
    def test_six_directions_continuous_restart_and_english(self):
        self.assertEqual(len(set(PAIRS)), 6)
        for anchor, restart in [("继续", False), ("继续", True), ("beginning", False)]:
            result = check_chain(sample(anchor, restart), PAIRS, "M0", anchor=anchor, restart=restart)
            self.assertEqual(result, dict(evidence="offline", consecutive=6, remaining=0,
                                          failure=None, passed=True, native_verified=0))

    def test_repeated_id_cannot_be_disguised_by_padding(self):
        for bad in ("M0 ", " M0", "M0\t", "M0\u200b", "M0\u3000"):
            self.assertEqual(check_chain(sample(), PAIRS, bad)["consecutive"], 0)
            for change in (dict(marker=bad), dict(chat=bad.replace("M0", "blank-1"))):
                rows = sample()
                rows[-1] = replace(rows[-1], **change)
                self.assertEqual(check_chain(rows, PAIRS, "M0")["consecutive"], 5)

    def test_one_extra_receipt_invalidates_a_complete_chain(self):
        for anchor, restart in [("继续", False), ("继续", True), ("beginning", False)]:
            with self.subTest(anchor=anchor, restart=restart):
                rows = sample(anchor, restart)
                rows.append(replace(rows[0], chat="blank-6", previous="M6", marker="M7"))
                result = check_chain(rows, PAIRS, "M0", anchor=anchor, restart=restart)
                self.assertEqual(result, dict(evidence="offline", consecutive=6, remaining=0,
                                              failure="unexpected_extra_attempt",
                                              passed=False, native_verified=0))

    def test_no_stitching_and_last_capture_required(self):
        for offset in range(6):
            rows = sample()
            rows[offset] = replace(rows[offset], captured=False)
            self.assertEqual(check_chain(rows, PAIRS, "M0")["consecutive"], offset)
        for change in [dict(previous="M0"), dict(chat="blank-1"), dict(marker="M0"), dict(title="other"),
                       dict(anchor="继续 M5"), dict(source="Codex"), dict(empty_chat=False), dict(elapsed_ms=None),
                       dict(confirmations=2), dict(client_version=""), dict(workspace="other"),
                       dict(marker=[]), dict(marker=12), dict(chat=" "), dict(client_version=True)]:
            rows = sample()
            rows[-1] = replace(rows[-1], **change)
            self.assertEqual(check_chain(rows, PAIRS, "M0")["consecutive"], 5)
        self.assertEqual(check_chain(sample()[:2], PAIRS, "M0")["remaining"], 4)
        extra = check_chain(sample() * 2, PAIRS, "M0")
        self.assertEqual(extra["failure"], "unexpected_extra_attempt")
        self.assertFalse(extra["passed"])
        self.assertFalse(check_chain([], [], "M0")["passed"])
        self.assertFalse(check_chain(sample()[:2], PAIRS, "M0")["passed"])
