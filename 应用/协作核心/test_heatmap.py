import unittest
from heatmap import aggregate, render


class HeatmapTests(unittest.TestCase):
    def event(self, **kw):
        return dict({'id':'1','timestamp':'2026-11-27T18:00:00Z','project':'fixture',
                     'agent':'codex','model':'sol','metric':'output_tokens','value':10,
                     'quality':'actual','source':'fixture'}, **kw)

    def test_timezone_dedup_and_project(self):
        e = self.event()
        result = aggregate([e, e, self.event(id='2', project='other')], 'fixture')
        self.assertEqual(len(result['cells']), 1)
        self.assertEqual(result['cells'][0]['value'], 10)
        self.assertEqual(result['cells'][0]['date'], '2026-11-28')
        self.assertEqual(result['cells'][0]['hour'], 2)

    def test_quality_and_metrics_never_merged(self):
        result = aggregate([self.event(), self.event(id='2', quality='estimated'),
                            self.event(id='3', value=None, quality='unknown'),
                            self.event(id='4', metric='input_tokens')], 'fixture')
        self.assertEqual(len(result['cells']), 4)

    def test_invalid_or_conflicting_data(self):
        for changed in ({'value':True}, {'value':-1}, {'value':float('nan')},
                        {'metric':'remaining_quota'}, {'timestamp':'2026-11-28'},
                        {'quality':'unknown'}, {'prompt':'private'}):
            with self.assertRaises(ValueError):
                aggregate([self.event(**changed)], 'fixture')
        with self.assertRaises(ValueError):
            aggregate([self.event(), self.event(value=11)], 'fixture')

    def test_html_escapes_and_unknown_is_not_zero(self):
        report = aggregate([self.event(model='<script>alert(1)</script>', value=None, quality='unknown')], 'fixture')
        output = render(report)
        self.assertNotIn('<script>', output)
        self.assertIn('&lt;script&gt;', output)
        self.assertIn('>?</td>', output)
        self.assertIn('>—</td>', output)
