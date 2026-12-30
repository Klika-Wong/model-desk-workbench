"""In-memory preflight simulation for isolated evaluation. Never creates threads or dispatches."""
from decimal import Decimal
from threading import Lock

from .evaluation import checked_controls, settled_trial_cost
from .outcomes import count, money


class TrialBudget:
    """Reserve an upper bound before a simulated arm. Unknown outcomes retain the reservation."""
    def __init__(self, currency, max_cost, max_trials, max_ms):
        self.currency = currency
        self.cap = money(max_cost)
        if self.cap is None:
            raise ValueError("cost limit required")
        self.max_trials, self.max_ms = count(max_trials), count(max_ms)
        self._lock = Lock()
        self._holds = {}
        self._paid = {}
        self._calls = set()
        self._overrun = False

    def reserve(self, controls, arm, *, currency, max_cost, elapsed_ms, expected_max_ms,
                opted_in=False, ephemeral_verified=False, authorized=False):
        if arm not in ("before", "after"):
            return "invalid_trial"
        if opted_in is not True or authorized is not True or ephemeral_verified is not True:
            return "unverified_isolation_or_permission"
        key = (checked_controls(controls), arm)
        amount = money(max_cost)
        with self._lock:
            if key in self._holds or key in self._paid:
                return "duplicate"
            if currency != self.currency or amount is None:
                return "unverified_cost"
            if (len(self._holds)+len(self._paid) >= self.max_trials or
                    count(elapsed_ms) >= self.max_ms or elapsed_ms + count(expected_max_ms) > self.max_ms):
                return "trial_limit"
            if self._holds:
                return "await_receipt"
            spent = sum(self._paid.values(), Decimal(0))
            if self._overrun or spent >= self.cap or spent + amount > self.cap:
                return "cost_limit"
            self._holds[key] = amount
            return "reserved_offline"

    def settle(self, case, arm):
        key = (case.controls, arm)
        actual = settled_trial_cost(case)
        with self._lock:
            if case.task.cohort.currency != self.currency or key not in self._holds or actual is None:
                return "await_receipt"
            ids = {call.call_id for call in case.task.calls}
            if ids & self._calls:
                return "duplicate_receipt"
            self._calls.update(ids)
            bound = self._holds.pop(key)
            self._paid[key] = actual
            self._overrun = actual > bound
            return "bound_exceeded" if self._overrun else "recorded"
