"""Keep missing private memory distinct from a measured zero."""
import json
import unittest

from verify_resource_lifecycle import memory_summary


class MemorySummaryTests(unittest.TestCase):
    def test_macos_private_memory_unavailable(self):
        result = json.loads(json.dumps(memory_summary([None] * 4)))
        self.assertEqual(result, dict(initial_mb=None, peak_mb=None, final_mb=None))

    def test_gap_keeps_endpoints_but_cannot_establish_peak(self):
        self.assertEqual(memory_summary([0, None, 2.5]), dict(initial_mb=0, peak_mb=None, final_mb=2.5))

    def test_measured_peak_and_zero(self):
        self.assertEqual(memory_summary([1.5, 3, 0]), dict(initial_mb=1.5, peak_mb=3, final_mb=0))
