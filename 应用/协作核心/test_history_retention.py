from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest

from feedback_inbox import FeedbackInbox
from history_retention import manage, next_run, status, task_cache
from task_dialogue import Turn
from v6_store import V6Store

AT = datetime(2031, 7, 31, tzinfo=timezone.utc)
OLD = (AT-timedelta(days=180)).isoformat()


class RetentionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.store = V6Store(self.path)
        (self.path / 'proof.md').write_text('retained', encoding='utf8')

    def task(self, state, stamp=OLD, pending=False):
        ex = self.store.ledger.exchange
        task = ex.enqueue('sample', 'goal', ['proof.md'], ['review'])['id']
        ex.task_handoff(task, 'handoff', author='test')
        turn = Turn(self.store, task, 'codex', 'model', 'hello', {'context':'one'})
        turn.bind('native-' + task)
        if not pending:
            turn.finish('completed', {'cache_read_tokens':12})
        with self.store.connect(write=True) as db:
            db.execute('UPDATE task_dialogue_turns SET activity_at=? WHERE id=?',(stamp,turn.id))
        with ex.connect() as db:
            db.execute('UPDATE tasks SET state=? WHERE id=?',(state,task))
            db.execute('UPDATE history_task_clock SET at=? WHERE id=?',(OLD,task))
        return task

    def run_action(self, act, **data):
        return manage(self.store, act, data, at=AT)

    def test_task_family_protection_and_expiry(self):
        old = self.task('accepted')
        live = [self.task('review'), self.task('running'), self.task('accepted',AT.isoformat()),
                self.task('cancelled',pending=True)]
        items=task_cache(self.store)['items']
        self.assertEqual(next(x for x in items if x['task']==old)['cache_read_tokens'],12)
        self.assertIsNone(next(x for x in items if x['task']==old)['cache_write_tokens'])
        block=self.store.archive.capture('file content',task_id=old)['id']
        with self.store.archive._connect() as db:
            db.execute('UPDATE blocks SET created_at=? WHERE id=?',(OLD,block))
        pre=self.run_action('preview',days=90)
        self.assertEqual({g['id']:g['count'] for g in pre['groups'] if g['count']},
                         {'tasks':1,'dialogues':1,'context':1})
        self.assertEqual(self.run_action('cleanup',days=90,token=pre['token'])['removed'],3)
        self.store=V6Store(self.path)
        self.assertEqual({x['task'] for x in task_cache(self.store)['items']},set(live))
        self.assertEqual(self.run_action('preview',days=90)['eligible'],0)
        self.assertEqual((self.path/'proof.md').read_text(),'retained')
        with self.store.ledger.exchange.connect() as db:
            self.assertIsNone(db.execute('SELECT task_id FROM task_handoffs WHERE task_id=?',(old,)).fetchone())

    def test_changed_preview_and_cross_project_rejected(self):
        task=self.task('accepted')
        pre=self.run_action('preview',days=90)
        with tempfile.TemporaryDirectory() as other:
            with self.assertRaises(ValueError):
                manage(V6Store(Path(other)),'cleanup',dict(days=90,token=pre['token']),at=AT)
        with self.store.ledger.exchange.connect() as db:
            db.execute("UPDATE tasks SET state='review' WHERE id=?",(task,))
        with self.assertRaisesRegex(ValueError,'重新预览'):
            self.run_action('cleanup',days=90,token=pre['token'])
        self.assertEqual(self.store.ledger.exchange.get(task)['state'],'review')

    def test_never_survives_reopen_and_invalidates_previous_preview(self):
        old = self.task('accepted')
        self.run_action('settings', mode='custom', days=10)
        preview = self.run_action('preview', days=10)
        self.run_action('settings', mode='never')
        self.store = V6Store(self.path)
        self.assertIsNone(status(self.store)['policy']['next_at'])
        self.assertIsNone(manage(self.store, 'automatic', {}, at=AT+timedelta(days=365)))
        for action in ('preview', 'cleanup'):
            with self.assertRaisesRegex(ValueError, '永不清理'):
                self.run_action(action, days=10, token=preview['token'])
        self.assertEqual(task_cache(self.store)['items'][0]['task'], old)
        self.run_action('settings', mode='manual', days=10)
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.run_action('cleanup', days=10, token=preview['token'])

    def test_native_reimport_and_source_references(self):
        raw = json.dumps(dict(record_origin='codex-native-jsonl',task_id='native:session'))
        profile = dict(end=OLD)
        self.store.set_value('benefit_native_v1:codex:session',profile)
        with self.store.ledger.exchange.connect() as db:
            db.execute("INSERT INTO call_records VALUES('old',?,?,'{}',NULL)",(raw,OLD))
        block = self.store.archive.capture('kept source')['id']
        summary = self.store.archive.compress([block],'summary')['id']
        with self.store.archive._connect() as db:
            db.execute('UPDATE blocks SET created_at=? WHERE id=?',(OLD,block))
            db.execute('UPDATE blocks SET created_at=? WHERE id=?',(AT.isoformat(),summary))
        pre=self.run_action('preview',days=90)
        self.assertEqual(pre['eligible'],2)
        self.run_action('cleanup',days=90,token=pre['token'])
        with self.store.ledger.exchange.connect() as db:
            self.assertEqual(db.execute("INSERT INTO call_records VALUES('old',?,?,'{}',NULL)",(raw,OLD)).rowcount,0)
            self.assertEqual(db.execute("INSERT INTO call_records VALUES('new',?,?,'{}',NULL)",(raw,OLD)).rowcount,1)
        self.store.set_value('benefit_native_v1:codex:session', profile)
        self.assertIsNone(self.store.get_value('benefit_native_v1:codex:session'))
        self.assertEqual(self.store.archive.expand(block)['content'],'kept source')

    def test_schedule_persists_and_is_idempotent(self):
        self.assertEqual(status(self.store)['policy']['mode'],'manual')
        self.assertIsNone(self.run_action('automatic'))
        self.assertEqual(next_run(AT,'quarterly',90),'2031-10-31T00:00:00+00:00')
        self.task('accepted')
        self.run_action('settings',mode='custom',days=7)
        self.store=V6Store(self.path)
        self.assertIsNone(self.run_action('automatic'))
        later=AT+timedelta(days=8)
        result=manage(self.store,'automatic',{},at=later)
        self.assertEqual(result['removed'],2)
        self.assertIsNone(manage(self.store,'automatic',{},at=later))
        self.assertEqual(status(self.store)['policy']['next_at'],(later+timedelta(days=7)).isoformat())
        for bad in (0,True,3651,1.5):
            with self.assertRaises(ValueError):
                self.run_action('settings',mode='custom',days=bad)

    def test_feedback_closed_only_and_run_open_worktree(self):
        inbox=FeedbackInbox(self.path)
        for state in ('closed','new'):
            item=inbox.submit('case '+state,'details',source='test')
            with closing(sqlite3.connect(inbox.db_path)) as db, db:
                db.execute('UPDATE feedback SET state=?,updated=? WHERE id=?',(state,OLD,item['id']))
        with self.store.connect(write=True) as db:
            for key,state,path in [('complete','accepted',''),('submitted','submitted',''),('tree','accepted','active')]:
                db.execute('INSERT INTO v6_runs VALUES(?,?,?)',(key,state,json.dumps(dict(updated_at=OLD,worktree_path=path))))
        pre=self.run_action('preview',days=90)
        self.assertEqual({g['id']:g['count'] for g in pre['groups'] if g['count']},{'runs':1,'feedback':1})
        self.run_action('cleanup',days=90,token=pre['token'])
        self.assertEqual([x['state'] for x in inbox.list_items()],['new'])

