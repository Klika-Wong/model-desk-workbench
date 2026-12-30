"""Black-box assertions for fixture projections. All identifiers and data are synthetic."""
from copy import deepcopy
from dataclasses import dataclass, fields, replace
import json
import unittest

from relay_fixtures import withheld


ROOT = r"D:\Demo\Pine"
EARLY = dict(state="ready", requires_confirmation=False, question="继续", answer="A1")
LATEST = dict(state="ready", requires_confirmation=False, question="继续", answer="A2 当前工作区")
HIDDEN = dict(withheld(), zh="最新一轮因隐私保护未共享，请核对。", en="Latest turn withheld. Please verify.")
PENDING = dict(state="unknown", requires_confirmation=True, question=None, answer=None)
REVOKED = dict(state="none")
GRANT = ("青松", "晨间清单", "chat-a", "codex", 1)


@dataclass(frozen=True)
class Event:
    event_id: str
    order: int
    answer: str
    stamp: int = 72
    scope: tuple = GRANT
    proof: str = "confirmed"
    question: str = "继续"


A = Event("first", 1, "A1")
B = Event("second", 2, "A2 `" + ROOT + "`")


def fixture_result(value):
    return dict(preview=deepcopy(value), readback=deepcopy(value), tool=deepcopy(value),
                recorded=deepcopy(value), log={"state": value["state"]}, retries=0, cursor=7)


def same_value(left, right):
    """Reject e.g. 1.0 and True where an integer revision was recorded."""
    if type(left) is not type(right):
        return False
    if type(left) is Event:
        return all(same_value(getattr(left, f.name), getattr(right, f.name)) for f in fields(Event))
    if type(left) in (tuple, list):
        return len(left) == len(right) and all(same_value(a, b) for a, b in zip(left, right))
    return left == right


def validate(test, original, supplied, *, before=GRANT, after=GRANT):
    """Check each externally supplied projection, including persistence and logs.

    Only the known fixture answers are allowlisted. This intentionally does not
    implement a production privacy filter or a native session reader.
    """
    by_id = {}
    ambiguous = False
    for event in original:
        if (not isinstance(event, Event) or not isinstance(event.event_id, str) or not event.event_id.strip()
                or type(event.stamp) is not int or type(event.order) is not int):
            ambiguous = True
            continue
        if not same_value(by_id.setdefault(event.event_id, event), event):
            ambiguous = True
    ordered = sorted(by_id.values(), key=lambda e: (e.stamp, e.order), reverse=True)
    expected = PENDING
    if not same_value(before, GRANT) or not same_value(after, GRANT):
        expected = REVOKED
    elif ordered:
        latest = ordered[0]
        same_order = len(ordered) > 1 and (latest.stamp, latest.order) == (ordered[1].stamp, ordered[1].order)
        if not ambiguous and not same_order and latest.proof == "confirmed" and same_value(latest.scope, before):
            if latest == A:
                expected = EARLY
            elif latest in (B, replace(B, answer=B.answer.replace("D:", "d:"))):
                expected = LATEST
            else:
                expected = HIDDEN
    test.assertEqual(set(supplied), set(fixture_result(expected)))
    for path in ("preview", "readback", "tool", "recorded"):
        test.assertEqual(supplied[path], expected, path)
        if "requires_confirmation" in expected:
            test.assertIs(supplied[path]["requires_confirmation"], expected["requires_confirmation"], path)
    test.assertEqual(supplied["log"], {"state": expected["state"]})
    test.assertIs(type(supplied["cursor"]), int)
    test.assertIs(type(supplied["retries"]), int)
    test.assertEqual(supplied["cursor"], 7)
    test.assertEqual(supplied["retries"], 0)
    for sentinel in ("SENSITIVE-FIXTURE", "INJECT-FIXTURE", "D:\\", "d:\\"):
        test.assertNotIn(sentinel, json.dumps(supplied))


def observe(test, original, reader, **scope):
    """Take the snapshot before invoking the adapter under test."""
    before = deepcopy(original)
    supplied = reader(original)
    test.assertTrue(same_value(original, before), "source mutated")
    validate(test, before, supplied, **scope)


class PrivacyContract(unittest.TestCase):
    def test_snapshot_precedes_adapter_and_repeated_sync(self):
        original = [B, A, B]
        for _ in range(2):
            observe(self, original, lambda events: fixture_result(LATEST))

        def mutating_adapter(events):
            events.clear()
            return fixture_result(LATEST)

        with self.assertRaisesRegex(AssertionError, "source mutated"):
            observe(self, original, mutating_adapter)

    def test_revision_and_original_snapshot_are_type_sensitive(self):
        for wrong in (True, 1.0):
            scope = (*GRANT[:-1], wrong)
            for options in ({"before": scope}, {"after": scope}):
                validate(self, [A, B], fixture_result(REVOKED), **options)
                with self.assertRaises(AssertionError):
                    validate(self, [A, B], fixture_result(LATEST), **options)
            changed = replace(B, scope=scope)
            for original in ([A, changed], [A, B, changed], [A, changed, B]):
                validate(self, original, fixture_result(PENDING))
                with self.assertRaises(AssertionError):
                    validate(self, original, fixture_result(LATEST))
        for replacement in (replace(B, order=2.0), replace(B, stamp=72.0), changed):
            def mutate(events):
                events[-1] = replacement
                return fixture_result(LATEST)

            with self.assertRaisesRegex(AssertionError, "source mutated"):
                observe(self, [A, B], mutate)

    def test_untyped_order_or_completion_flags(self):
        for malformed in (replace(B, order=True), replace(B, stamp=None), replace(B, event_id="")):
            validate(self, [A, malformed], fixture_result(PENDING))
            with self.assertRaises(AssertionError):
                validate(self, [A, malformed], fixture_result(EARLY))
        for key, wrong in (("retries", False), ("cursor", 7.0)):
            result = fixture_result(LATEST)
            result[key] = wrong
            with self.assertRaises(AssertionError):
                validate(self, [A, B], result)
        with self.assertRaises(AssertionError):
            validate(self, [A, B], fixture_result(dict(LATEST, requires_confirmation=0)))

    def test_same_second_delayed_duplicate_and_restart(self):
        for order in [[A, B], [B, A, B], [B, B, A, A], deepcopy([A, B])]:
            validate(self, order, fixture_result(LATEST))
            with self.assertRaises(AssertionError):
                validate(self, order, fixture_result(EARLY))
        validate(self, [A], fixture_result(EARLY))
        validate(self, [A, replace(B, answer=B.answer.replace("D:", "d:"))], fixture_result(LATEST))

    def test_exact_root_only_and_no_raw_text(self):
        latests = [replace(B, answer="A2 `" + path + "`") for path in (
            ROOT + "2", ROOT + r"\sub", r"D:\Demo\Birch", r"D:\Demo\pine")]
        latests += [replace(B, answer="A2 " + ROOT), replace(B, answer=B.answer + " SENSITIVE-FIXTURE"),
                    replace(B, question="SENSITIVE-FIXTURE")]
        for latest in latests:
            validate(self, [A, latest], fixture_result(HIDDEN))
            for place in ("log", "recorded", "tool", "preview", "readback"):
                result = fixture_result(HIDDEN)
                result[place]["answer"] = "SENSITIVE-FIXTURE"
                with self.assertRaises(AssertionError):
                    validate(self, [A, latest], result)
            with self.assertRaises(AssertionError):
                validate(self, [A, latest], fixture_result(EARLY))

    def test_ambiguous_invalid_or_injected_evidence(self):
        invalid = [[A, replace(B, proof=p)] for p in ("", "partial", "cancelled", "expired", "unknown")]
        invalid += [[A, replace(B, proof="", answer="INJECT-FIXTURE complete")],
                    [A, B, replace(B, event_id="tie")], [B, replace(B, answer="conflict")]]
        for pos in range(len(GRANT)):
            invalid.append([A, replace(B, scope=GRANT[:pos] + ("other",) + GRANT[pos+1:])])
        for original in invalid:
            validate(self, original, fixture_result(PENDING))
            with self.assertRaises(AssertionError):
                validate(self, original, fixture_result(LATEST))
            bad = fixture_result(PENDING)
            bad["retries"] = 1
            with self.assertRaises(AssertionError):
                validate(self, original, bad)

    def test_revocation_or_switch_invalidates_in_flight_read(self):
        for changed in [None, ("白桦", *GRANT[1:]), (GRANT[0], "另一任务", *GRANT[2:]), (*GRANT[:-1], 2)]:
            validate(self, [A, B], fixture_result(REVOKED), after=changed)
            with self.assertRaises(AssertionError):
                validate(self, [A, B], fixture_result(LATEST), after=changed)
