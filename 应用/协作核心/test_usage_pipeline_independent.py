import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from usage_import import import_events, UsageImportError
from heatmap import aggregate


class UsagePipelineReview(unittest.TestCase):
    def event(self):
        return {'type':'step_finish','timestamp':1795815016934,'sessionID':'fixture-session',
                'part':{'id':'fixture-part','tokens':{'input':0,'output':5,'cache':{'read':2}}}}

    def test_real_shape_dedup_unknown_zero_and_no_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = import_events([{'type':'text','text':'PRIVATE_FIXTURE_BODY'}, self.event(), self.event()], tmp, 'fixture-model')
            self.assertEqual(len(rows), 4)
            by_metric = {row['metric']:row for row in rows}
            self.assertEqual(by_metric['input_tokens']['value'], 0)
            self.assertEqual(by_metric['reasoning_tokens']['quality'], 'unknown')
            self.assertNotIn('PRIVATE_FIXTURE_BODY', json.dumps(rows))
            report = aggregate(rows, tmp)
            self.assertEqual(report['cells'][0]['date'], '2026-11-28')

    def test_conflict_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            changed = self.event()
            changed['part']['tokens']['output'] = 6
            with self.assertRaises(UsageImportError):
                import_events([self.event(),changed], tmp, 'fixture-model')

    def test_cli_to_heatmap_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'fixture-events.jsonl'
            source.write_text(json.dumps(self.event())+'\n', encoding='utf-8')
            core = Path(__file__).resolve().parent
            report_dir = root / 'report'
            report_dir.mkdir()
            events = report_dir / 'normalized.jsonl'
            for script, args in (
                ('usage_import.py', ['--input',source,'--project',root,'--model','fixture-model','--output',events]),
                ('heatmap.py', ['--input',events,'--project',root,'--output',report_dir/'heatmap-report.json',
                                '--html',report_dir/'heatmap.html']),
            ):
                result = subprocess.run([sys.executable,core/script,*args],capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root/'report/heatmap.html').exists())
            report = json.loads((root/'report/heatmap-report.json').read_text(encoding='utf-8'))
            self.assertEqual(len(report['cells']), 4)
