import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from capture_opencode import capture


class CaptureTests(unittest.TestCase):
    def test_usage_only_no_retry_no_auto_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = root/'fixture.exe'
            executable.write_text('fixture')
            task = root/'task.txt'
            task.write_text('fixture task')
            output = root/'usage.jsonl'
            events = [{'type':'text','text':'PRIVATE_FIXTURE'},
                      {'type':'step_finish','timestamp':1795815016934,'sessionID':'s',
                       'part':{'id':'p','tokens':{'input':1,'output':2}}}]
            process = Mock(stdout=io.StringIO('\n'.join(json.dumps(e) for e in events)))
            process.wait.return_value = 0
            with patch('capture_opencode.subprocess.Popen', return_value=process) as spawn:
                result = capture(executable,tmp,'fixture-model',task,output)
            self.assertEqual(result['usage_events'],4)
            self.assertNotIn('PRIVATE_FIXTURE',output.read_text())
            self.assertEqual(spawn.call_count,1)
            self.assertNotIn('--auto',spawn.call_args.args[0])

    def test_task_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp)/'task.txt'
            task.write_text('fixture')
            with patch('capture_opencode.subprocess.Popen') as spawn:
                with self.assertRaises(ValueError):
                    capture(task,tmp,'m',task,task)
                spawn.assert_not_called()

    def test_existing_output_and_hardlink_rejected_before_execution(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            task=root/'task.txt'
            task.write_text('fixture')
            output=root/'existing.jsonl'
            output.write_text('previous metrics')
            with patch('capture_opencode.subprocess.Popen') as spawn:
                with self.assertRaises(ValueError):
                    capture(task,tmp,'m',task,output)
                alias=root/'alias.jsonl'
                os.link(task,alias)
                with self.assertRaises(ValueError):
                    capture(task,tmp,'m',task,alias)
                spawn.assert_not_called()
            self.assertEqual(task.read_text(),'fixture')
            self.assertEqual(output.read_text(),'previous metrics')
