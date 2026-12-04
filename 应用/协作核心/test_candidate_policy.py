import unittest
from dataclasses import replace
from candidate_policy import assess as assess_policy
from resource_state import ResourceSample


def assess(candidate, task, resource, observations):
    return assess_policy(candidate, task, resource, observations, resource_identity=candidate)


class CandidatePolicyTests(unittest.TestCase):
    def setUp(self):
        self.candidate = dict(account="local", model="example:7b", executor="local", preset="small", version="digest", ready=True)
        self.task = dict(kind="classification", risk="low", input_tokens=200, output_tokens=100)
        self.resource = ResourceSample(account="local", model="example:7b", context_limit=4096,
                                       input_tokens=200, output_reserve=100)
        self.proof = dict(self.candidate, kind="classification", risk="low", input_tokens=300,
                          output_tokens=150, status="accepted", independent=True, current=True,
                          reference="review.json")

    def test_unknown_capability_allows_calibration_not_execution(self):
        result = assess(self.candidate, self.task, self.resource, [])
        self.assertEqual(result["decision"], "calibration")
        self.assertFalse(result["automatic_dispatch"])
        self.assertEqual(result["cost"], "unknown")

    def test_independently_verified_scope_eligible(self):
        self.assertEqual(assess(self.candidate,self.task,self.resource,[self.proof])["decision"], "eligible")

    def test_wrong_identity_stale_or_self_report_is_not_proof(self):
        for changes in ({"version":"other"}, {"executor":"other"}, {"kind":"coding"},
                        {"independent":False}, {"current":False}, {"status":"completed"},
                        {"input_tokens":100}, {"reference":""}):
            with self.subTest(changes=changes):
                result=assess(self.candidate,self.task,self.resource,[dict(self.proof,**changes)])
                self.assertEqual(result["decision"], "calibration")

    def test_failure_is_not_permanent_blacklist(self):
        result=assess(self.candidate,self.task,self.resource,[dict(self.proof,status="failed"),self.proof])
        self.assertEqual(result["decision"], "eligible")

    def test_high_risk_requires_matching_risk_proof(self):
        task=dict(self.task,risk="high")
        self.assertEqual(assess(self.candidate,task,self.resource,[self.proof])["decision"],"hold")
        self.assertEqual(assess(self.candidate,task,self.resource,[dict(self.proof,risk="high")])["decision"],"eligible")

    def test_transport_quota_and_unknown_context_hold_separately(self):
        for sample, reason in ((replace(self.resource,signal="network_error"),"network_error"),
                               (replace(self.resource,signal="quota_exhausted"),"provider_quota_exhausted"),
                               (replace(self.resource,context_limit=None),"context_capacity_unknown")):
            self.assertEqual(assess(self.candidate,self.task,sample,[self.proof])["reason"],reason)

    def test_not_ready_and_mismatched_reservation(self):
        self.assertEqual(assess(dict(self.candidate,ready=False),self.task,self.resource,[self.proof])["decision"],"hold")
        with self.assertRaises(ValueError):
            assess(self.candidate,self.task,replace(self.resource,output_reserve=1),[])

    def test_same_model_cannot_borrow_another_accounts_resource(self):
        with self.assertRaises(ValueError):
            assess(self.candidate,self.task,replace(self.resource,account="another"),[self.proof])
        result=assess(self.candidate,self.task,self.resource,[dict(self.proof,account="another")])
        self.assertEqual(result["decision"],"calibration")

    def test_resource_requires_exact_executor_preset_and_version_binding(self):
        self.assertEqual(assess_policy(self.candidate,self.task,self.resource,[self.proof])["reason"],
                         "resource_binding_unverified")
        for field in ("account", "model", "executor", "preset", "version"):
            with self.subTest(field=field):
                result=assess_policy(self.candidate,self.task,self.resource,[self.proof],
                                     resource_identity=dict(self.candidate,**{field:"other"}))
                self.assertEqual(result["decision"],"hold")


if __name__ == "__main__":
    unittest.main()
