import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import urlopen
from unittest.mock import patch
from evidence import EvidenceError
from project_brief import read_brief
from project_connector import Exchange
from workbench_ui import create_ui_server


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name).resolve()
    def tearDown(self): self.temp.cleanup()

    def test_missing_is_explicit_and_does_not_scan_other_files(self):
        (self.root/'other.md').write_text('not read',encoding='utf-8')
        self.assertFalse(read_brief(self.root)['available'])

    def test_summary_is_bounded_hash_matches_and_no_full_content_by_default(self):
        raw='# Project\n\nSummary\n\n## Pointers\nDo not load automatically.\n'
        (self.root/'PROJECT_CONTEXT.md').write_bytes(raw.encode())
        brief=read_brief(self.root)
        self.assertEqual(brief['summary'],'Summary')
        self.assertEqual(brief['sha256'],hashlib.sha256(raw.encode()).hexdigest())
        self.assertIsNone(brief['token_count'])
        self.assertFalse(brief['automatic_injection'])
        self.assertNotIn('content',brief)
        self.assertEqual(read_brief(self.root,include_content=True)['content'],raw)

    def test_size_and_changed_read_refused(self):
        p=self.root/'PROJECT_CONTEXT.md';p.write_text('a'*32769)
        with self.assertRaises(EvidenceError): read_brief(self.root)
        p.write_text('safe')
        with patch('project_brief.build_manifest',return_value={'files':[{'sha256':'0'*64}]}):
            with self.assertRaises(EvidenceError): read_brief(self.root)

    def test_summary_stops_before_direct_route_heading(self):
        (self.root/'PROJECT_CONTEXT.md').write_text('# Project\n\nSummary\n\n### match: task\n- readme.md',encoding='utf-8')
        self.assertEqual(read_brief(self.root)['summary'],'Summary')

    def test_http_bound_project_and_utf8(self):
        (self.root/'PROJECT_CONTEXT.md').write_text('# 项目\n\n摘要\n\n## 资料\n指针',encoding='utf-8')
        (self.root/'工作台新界面').mkdir()
        server=create_ui_server(Exchange(self.root),port=0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with urlopen(f'http://127.0.0.1:{server.server_port}/api/workbench/project-context') as reply:
                data=json.load(reply)
            self.assertEqual(data['project'],str(self.root))
            self.assertEqual(data['summary'],'摘要')
            self.assertIn('content',data)
        finally:server.shutdown();server.server_close();thread.join(timeout=5)


if __name__=='__main__':unittest.main()
