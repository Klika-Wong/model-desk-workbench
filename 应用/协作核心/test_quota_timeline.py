import unittest
from quota_timeline import timeline


class QuotaTests(unittest.TestCase):
    def snapshot(self, **changes):
        return dict({'id':'a','timestamp':'2026-11-28T10:00:00Z','provider':'fixture',
                     'account_scope':'local-alias','bucket':'codex','window_minutes':300,
                     'resets_at':'2026-11-28T15:00:00Z','used_percent':10,'source':'fixture'},**changes)

    def test_same_cycle_difference_is_percentage_points(self):
        a=self.snapshot()
        b=self.snapshot(id='b',timestamp='2026-11-28T11:00:00Z',used_percent=23)
        result=timeline([b,a,a])['snapshots']
        self.assertEqual(len(result),2)
        self.assertEqual(result[1]['delta_percentage_points'],13)
        self.assertEqual(result[1]['remaining_percent'],77)

    def test_resets_decreases_and_unknown_not_usage(self):
        a=self.snapshot()
        cases=[({'resets_at':'2026-11-29T15:00:00Z'},'cycle_changed'),
               ({'used_percent':2},'counter_decreased'),
               ({'used_percent':None},'unknown'),
               ({'resets_at':None},'cycle_unknown')]
        for changes,status in cases:
            b=self.snapshot(id='b',timestamp='2026-11-28T11:00:00Z',**changes)
            last=timeline([a,b])['snapshots'][-1]
            self.assertEqual(last['comparison'],status)
            self.assertIsNone(last['delta_percentage_points'])

    def test_account_and_windows_separate(self):
        a=self.snapshot()
        b=self.snapshot(id='b',account_scope='other',used_percent=99)
        self.assertTrue(all(x['comparison']=='initial' for x in timeline([a,b])['snapshots']))

    def test_bad_values_and_conflicting_identity(self):
        for value in (True,-1,101,float('nan')):
            with self.assertRaises(ValueError):
                timeline([self.snapshot(used_percent=value)])
        with self.assertRaises(ValueError):
            timeline([self.snapshot(),self.snapshot(used_percent=11)])
