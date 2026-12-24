"""Reviewer checks for multi-agent report composition, ordinary fixtures only."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from quota_timeline import timeline
from quota_report import render_quota
from report_hub import write_hub, HubError


class ReportsReview(unittest.TestCase):
    def test_quota_to_hub_links_and_escaping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            heatmap=root/'用量 & 报告.html'
            quota=root/'quota.html'
            heatmap.write_text('<p>fixture</p>',encoding='utf-8')
            report=timeline([{'id':'fixture','timestamp':'2026-11-28T10:00:00Z',
                             'provider':'<script>fixture</script>','account_scope':'alias','bucket':'b',
                             'window_minutes':300,'resets_at':None,'used_percent':None,'source':'fixture'}])
            quota.write_text(render_quota(report),encoding='utf-8')
            self.assertNotIn('<script>',quota.read_text(encoding='utf-8'))
            output=root/'reports'/'index.html'
            write_hub(tmp,heatmap,output,quota)
            text=output.read_text(encoding='utf-8')
            self.assertIn('quota.html',text)
            self.assertIn('尚未确认切换结果',text)
            self.assertNotIn('<script',text)
            self.assertIn('%26',text)

    def test_hardlink_output_cannot_overwrite_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'report.html'
            source.write_text('original')
            output=root/'alias.html'
            os.link(source,output)
            with self.assertRaises(HubError):
                write_hub(tmp,source,output)
            self.assertEqual(source.read_text(),'original')

    def test_nonreport_file_not_linked(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'fixture.txt'
            source.write_text('ordinary fixture')
            with self.assertRaises(HubError):
                write_hub(tmp,source,Path(tmp)/'hub.html')
