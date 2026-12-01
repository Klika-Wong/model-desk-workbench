"""Controller-owned acceptance of task binding and read audit, not worker claims."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from project_connector import ConnectorError, Exchange


class ContextTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        (self.root/'PROJECT_CONTEXT.md').write_text('# Fixture\n\nSummary\n\n## Routes\n### match: ledger\n- readme.md\n',encoding='utf-8')
        (self.root/'readme.md').write_text('UNPERSISTED_CONTEXT_FIXTURE',encoding='utf-8')
        (self.root/'app.py').write_text('VALUE=1\n')
        self.exchange=Exchange(self.root)
        self.task=self.exchange.enqueue('ledger task','Read project context',['app.py'],['Independent review'])

    def tearDown(self):self.temp.cleanup()

    def test_plan_read_and_metadata_only_audit(self):
        plan=self.exchange.context_plan(self.task['id'])
        self.assertEqual(plan['loaded'],[])
        self.assertNotIn('UNPERSISTED_CONTEXT_FIXTURE',json.dumps(plan))
        source=plan['sources'][0]
        result=self.exchange.context_read(self.task['id'],source['path'],source['sha256'],plan['brief_sha256'])
        self.assertEqual(result['text'],'UNPERSISTED_CONTEXT_FIXTURE')
        loaded=self.exchange.context_plan(self.task['id'])['loaded']
        self.assertEqual(len(loaded),1)
        self.assertEqual(loaded[0]['sha256'],source['sha256'])
        self.assertEqual(loaded[0]['bytes'],len(result['text'].encode()))
        self.assertNotIn('UNPERSISTED_CONTEXT_FIXTURE',json.dumps(loaded))

    def test_stale_source_refused_without_read_audit(self):
        plan=self.exchange.context_plan(self.task['id']);source=plan['sources'][0]
        (self.root/'readme.md').write_text('changed')
        with self.assertRaises(ValueError):
            self.exchange.context_read(self.task['id'],source['path'],source['sha256'],plan['brief_sha256'])
        self.assertEqual(self.exchange.context_plan(self.task['id'])['loaded'],[])

    def test_terminal_task_cannot_request_new_context(self):
        claimed=self.exchange.claim(self.task['id'],'fixture')
        self.exchange.recover(self.task['id'],'fixture executor stopped',action='cancel',expected_claim=claimed['claim'])
        with self.assertRaises(ConnectorError):self.exchange.context_plan(self.task['id'])

    def test_cancel_during_read_does_not_return_or_log_content(self):
        import context_routes
        plan=self.exchange.context_plan(self.task['id']);source=plan['sources'][0]
        claim=self.exchange.claim(self.task['id'],'fixture')['claim']
        real_loader=context_routes.load_source
        def cancelled(*args,**kwargs):
            result=real_loader(*args,**kwargs)
            self.exchange.recover(self.task['id'],'fixture stopped',action='cancel',expected_claim=claim)
            return result
        with patch('context_routes.load_source',side_effect=cancelled):
            with self.assertRaises(ConnectorError):
                self.exchange.context_read(self.task['id'],source['path'],source['sha256'],plan['brief_sha256'])
        with self.exchange.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM context_reads').fetchone()[0],0)

    def test_brief_change_during_read_refused_without_audit(self):
        import context_routes
        plan=self.exchange.context_plan(self.task['id']);source=plan['sources'][0]
        real_loader=context_routes.load_source
        def changed(*args,**kwargs):
            result=real_loader(*args,**kwargs)
            (self.root/'PROJECT_CONTEXT.md').write_text('# Changed\n\nNo routes.\n')
            return result
        with patch('context_routes.load_source',side_effect=changed):
            with self.assertRaises(ConnectorError):
                self.exchange.context_read(self.task['id'],source['path'],source['sha256'],plan['brief_sha256'])
        with self.exchange.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM context_reads').fetchone()[0],0)


if __name__=='__main__':unittest.main()
