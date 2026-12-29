from dataclasses import replace
from unittest import TestCase, main
from unittest.mock import Mock

from benefits.continuation import (Continuity, Forecast, Overhead, cache_by_turn, cache_metrics,
                                   compare, compare_actual)
from test_shadow_calibration import FAST, sample

SCOPE = Continuity(*[str(i)*64 for i in range(5)])
FREE = Overhead(0, 0)


def plan(model, amount):
    # Quote fixtures exercise only the consumer contract. Pricing belongs to #12.
    price = Mock(host="codex", native_model_id=model)
    price.estimate.return_value = dict(unit="USD", amount=amount)
    return Forecast(price, "USD", "low", FREE, FREE, FREE, 20, 0, 0, SCOPE)


class CacheSplit(TestCase):
    def test_weighted_split_across_calls_and_duplicate_receipts(self):
        a, b, c = sample("a", prices=(5, 2, 1)).calls
        a = replace(a, cached=0)
        b = replace(b, inputs=900, cached=900)
        result = cache_by_turn([(2, c), (0, a), (1, b), (1, b)])
        self.assertEqual(result["initial"]["uncached"], 100)
        self.assertEqual(result["initial"]["actual"], 5)
        follow = result["followup"]
        self.assertEqual((follow["hit_rate"], follow["cached"], follow["uncached"], follow["actual"]),
                         (0.98, 980, 20, 3))
        with self.assertRaises(ValueError):
            cache_by_turn([(0, a), (1, a)])

    def test_partial_coverage(self):
        a, b = sample("a", prices=(1, None)).calls
        metrics = cache_metrics([replace(a, cached=None), b])
        for name in ("cached", "hit_rate", "uncached", "actual"):
            self.assertIsNone(metrics[name])
        self.assertEqual(metrics["inputs"], 200)
        self.assertIsNone(cache_by_turn([(8, a)])["initial"]["inputs"])
        self.assertIsNone(cache_metrics([replace(a, cached=0, inputs=0)])["hit_rate"])


class SwitchGate(TestCase):
    def setUp(self):
        self.warm, self.cold = plan("large", "10"), plan("small", "3")

    def decide(self, **updates):
        args = dict(current=self.warm, alternative=self.cold, prefix=1000, reusable=0,
                    new_input=5, output=10, pinned=False, quality_ok=True, context_allowed=True,
                    min_saving="1", max_extra_ms=60,
                    candidate=dict(host="codex", model="small", effort="low", eligible=True))
        return compare(**(args | updates))

    def test_warm_or_cold(self):
        result = self.decide(current=plan("large", "1.1"), reusable=990)
        self.assertEqual(result["reason"], "insufficient_savings")
        self.assertEqual(result["continuation"]["uncached"], 15)
        self.assertEqual(result["switch"]["uncached"], 1005)
        self.assertEqual(self.decide()["action"], "suggest_switch")
        self.assertEqual(self.decide()["mode"], "shadow")

    def test_cross_host_and_same_host_always_cold(self):
        for host in ("codex", "other"):
            self.cold.price.host = host
            result = self.decide(reusable=600, candidate=dict(host=host, model="small", effort="low", eligible=True))
            self.assertEqual(result["switch"]["cached"], 0)
            self.cold.price.estimate.assert_called_with(dict(input_tokens=1005, cache_read_tokens=0,
                output_tokens=10, cache_write_tokens=0, reasoning_tokens=0), normalized=True)

    def test_mcp_handoff_reverification_short_task_and_latency(self):
        alt = replace(self.cold, handoff=Overhead(2, 10), tools=Overhead(2, 40), review=Overhead(3, 10))
        res = self.decide(alternative=alt)
        self.assertEqual(res["saving"], 0)
        self.assertEqual(res["switch"]["latency_ms"], 80)
        self.assertEqual(res["action"], "continue")
        self.assertEqual(self.decide(alternative=replace(self.cold, handoff=Overhead(8, 10)))["action"], "continue")
        self.assertEqual(self.decide(alternative=replace(self.cold, tools=Overhead(0, 61)))["reason"], "latency")
        self.assertEqual(self.decide(current=plan("large", "3.1"), prefix=0, output=1)["action"], "continue")

    def test_overrides_and_unverified_inputs(self):
        for opts in [dict(pinned=True), dict(pinned=None), dict(quality_ok=False), dict(context_allowed=None),
                     dict(candidate={"eligible": False}), dict(reusable=None), dict(reusable=1001),
                     dict(min_saving=None), dict(max_extra_ms=True), dict(output=-1), dict(current=None),
                     dict(alternative=replace(self.cold, currency="EUR")),
                     dict(alternative=replace(self.cold, review=Overhead(None, 0)))]:
            with self.subTest(opts=opts):
                self.assertEqual(self.decide(**opts)["action"], "continue")
        self.warm.price.estimate.return_value = None
        self.assertEqual(self.decide()["action"], "continue")

    def test_unverified_selection_never_quotes_or_suggests_switch(self):
        for side, model in (("current", "large"), ("alternative", "small")):
            for field in ("host", "native_model_id", "effort"):
                for value in ("", "  ", None, False, " leading_space"):
                    forecast = plan(model, "10" if side == "current" else "3")
                    if field == "effort":
                        forecast = replace(forecast, effort=value)
                    else:
                        setattr(forecast.price, field, value)
                    with self.subTest(side=side, field=field, value=value):
                        result = self.decide(**{side: forecast})
                        self.assertEqual(result["action"], "continue")
                        self.assertEqual(result["reason"], "unknown_selection")
                        forecast.price.estimate.assert_not_called()

    def test_required_state_cannot_be_lost(self):
        for key in vars(SCOPE):
            altered = replace(SCOPE, **{key: "a"*64})
            result = self.decide(alternative=replace(self.cold, continuity=altered))
            self.assertEqual(result["reason"], "handoff_mismatch")

    def test_actual_matched_quality_and_cost(self):
        left, right = sample("left", prices=(3,)), sample("right", cohort=FAST, prices=(1, 1), status="rejected")
        result = compare_actual(left, right, SCOPE, SCOPE)
        self.assertEqual(result["switch"]["actual"], 2)
        self.assertEqual(result["switch"]["verdict"], "rejected")
        self.assertEqual(result["switch"]["elapsed_ms"], 2000)
        self.assertEqual(result["continuation"]["hit_rate"], 0.8)
        with self.assertRaises(ValueError):
            compare_actual(left, right, SCOPE, replace(SCOPE, rubric="f"*64))


if __name__ == "__main__":
    main()
