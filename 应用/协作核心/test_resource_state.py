import unittest
from resource_state import ResourceSample, decide, choose_thinking


class ResourceTests(unittest.TestCase):
    def sample(self, **kwargs):
        return ResourceSample(account='fixture-account', model='fixture-model', **kwargs)

    def test_context_reserves_output_before_request(self):
        self.assertEqual(decide(self.sample(context_limit=100, input_tokens=70, output_reserve=10))['state'], 'warning')
        self.assertFalse(decide(self.sample(context_limit=100, input_tokens=80, output_reserve=15))['dispatch'])

    def test_unknown_quota_is_not_zero(self):
        self.assertEqual(decide(self.sample(remaining_quota=0))['quota'], 'unknown')
        known_context = decide(self.sample(remaining_quota=0, context_limit=100))
        self.assertTrue(known_context['dispatch'])
        self.assertEqual(known_context['reason'], 'quota_unknown')
        self.assertEqual(decide(self.sample(remaining_quota=0, quota_verified=True))['state'], 'exhausted')

    def test_transport_and_rate_limits_not_quota_exhaustion(self):
        for signal in ('network_error', 'auth_error', 'rate_limited'):
            result = decide(self.sample(signal=signal))
            self.assertEqual(result['state'], 'unavailable')
            self.assertEqual(result['reason'], signal)
        self.assertEqual(decide(self.sample(signal='quota_exhausted'))['state'], 'exhausted')

    def test_known_quota_blocks_oversized_request(self):
        result = decide(self.sample(remaining_quota=3, request_quota=4, quota_verified=True))
        self.assertEqual(result['state'], 'handoff')

    def test_invalid_data_refused(self):
        for kw in ({'input_tokens':-1}, {'context_limit':0}, {'output_reserve':True}, {'signal':'timeout-is-quota'}):
            with self.assertRaises(ValueError):
                decide(self.sample(**kw))

    def test_exact_thinking_level(self):
        self.assertEqual(choose_thinking('high', ['high']), 'high')
        with self.assertRaises(ValueError):
            choose_thinking('xhigh', ['default'])
        for malformed in ('xhigh', None, {'high': True}, [123]):
            with self.assertRaises(ValueError):
                choose_thinking('high', malformed)

    def test_unknown_context_blocks_request_without_claiming_exhaustion(self):
        result = decide(self.sample(input_tokens=1000, output_reserve=100))
        self.assertFalse(result['dispatch'])
        self.assertEqual(result['reason'], 'context_capacity_unknown')
        self.assertEqual(result['quota'], 'unknown')


if __name__ == '__main__':
    unittest.main()
