"""Independent acceptance cases for checkpoint contracts."""
import json
import tempfile
import unittest
import threading
import subprocess
import sys
from pathlib import Path
from checkpoints import CheckpointStore, CheckpointError
import checkpoints


class CheckpointReview(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = CheckpointStore(str(self.root / 'checkpoints'))
        self.artifact = self.root / 'a.py'
        self.artifact.write_text('pass', encoding='utf-8')
        self.record = self.store.create({'project': str(self.root), 'goal':'g', 'stage':'s', 'task':'t'}, artifacts={'code':str(self.artifact)})
        self.task = self.record['task_id']
        self.store.transition(self.task, 'running', actor='worker')
        self.store.pause(self.task, actor='worker', completed=['draft'], uncompleted=['review'], reason='context', next_steps=['review'])

    def test_changed_recorded_artifact_cannot_skip_verification(self):
        self.artifact.write_text('changed', encoding='utf-8')
        with self.assertRaises(CheckpointError):
            self.store.handoff(self.task, new_actor='reviewer', confirm_read=True, expected_project=str(self.root), expected_goal='g')

    def test_cancelled_pause_cannot_be_handed_off(self):
        self.store.cancel(self.task, actor='lead', reason='cancelled')
        with self.assertRaises(CheckpointError):
            self.store.handoff(self.task, new_actor='reviewer', confirm_read=True, expected_project=str(self.root), expected_goal='g')

    def test_identity_is_required_for_handoff(self):
        with self.assertRaises((CheckpointError, TypeError)):
            self.store.handoff(self.task, new_actor='reviewer', confirm_read=True)

    def test_task_id_cannot_read_outside_store(self):
        (self.root / 'outside.json').write_text(json.dumps({'fixture':True}), encoding='utf-8')
        with self.assertRaises(CheckpointError):
            self.store.load('../outside')

    def test_record_directory_case_alias_rejected(self):
        with self.assertRaises(CheckpointError):
            CheckpointStore(str(self.root / '.MODEL-DESK' / 'business'))

    def test_two_writers_same_revision_only_one_succeeds(self):
        path = str(self.root / 'race.json')
        Path(path).write_text(json.dumps({'revision': 0}), encoding='utf-8')
        gate = threading.Barrier(2)
        outcomes = []
        def write(label):
            gate.wait(timeout=5)
            try:
                checkpoints._atomic_write(path, {'writer': label}, 0)
                outcomes.append('success')
            except CheckpointError as error:
                self.assertIn('version conflict', str(error))
                outcomes.append('conflict')
        workers = [threading.Thread(target=write, args=(str(i),)) for i in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
        self.assertCountEqual(outcomes, ['success', 'conflict'])
        self.assertEqual(json.loads(Path(path).read_text())['revision'], 1)

    def test_lock_blocks_other_process_and_is_reusable(self):
        path = str(self.root / 'process.json')
        Path(path).write_text(json.dumps({'revision': 0}), encoding='utf-8')
        script = '''import sys
from checkpoints import _atomic_write, CheckpointError
try:
    _atomic_write(sys.argv[1], {'writer': 'child'}, 0)
except CheckpointError as error:
    print(str(error))
    sys.exit(2)
'''
        with checkpoints._writer_lock(path):
            result = subprocess.run([sys.executable, '-c', script, path],
                                    cwd=Path(checkpoints.__file__).parent,
                                    capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn('version conflict', result.stdout)
        self.assertEqual(checkpoints._atomic_write(path, {'writer': 'parent'}, 0)['revision'], 1)
