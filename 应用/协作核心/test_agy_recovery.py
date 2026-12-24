import unittest, threading, tempfile
from unittest.mock import patch
from pathlib import Path
from task_dialogue import native_chat, Turn, rows
from v6_store import V6Store
class TestAgy(unittest.TestCase):
 def test_safe_recovery(self):
  with tempfile.TemporaryDirectory() as tmp:
   st=V6Store(Path(tmp))
   t=Turn(st,'demo','antigravity','model','test',{},native='session')
   d=dict(host='antigravity',task_id='demo',action='reconcile',turn_id=t.id)
   def call(**kw):return native_chat(st,{**d,**kw},threading.Event())
   good=dict(project=str(st.project),ok=True,session='session',topic='demo',model='model',phase='ready',messages=[dict(role='user',text='[workbench-turn='+t.id+']')])
   with patch('desktop_chat_bridge.request') as read:
    for diff in [dict(phase='running'),dict(model='other'),dict(session='unknown'),dict(permissions=[1]),dict(messages=[]),dict(error='offline'),dict(activity={'running':1}),dict(topic='other'),dict(messages=good['messages']+[dict(role='tool',status='pending')])]:
     read.return_value={**good,**diff}
     with self.assertRaises(ValueError):call()
    read.return_value=good
    with self.assertRaises(ValueError):call(turn_id='other')
    with self.assertRaises(ValueError):call(action='prompt')
    self.assertEqual(rows(st,'demo','antigravity')[-1]['status'],'pending')
    self.assertEqual(call()['status'],'reconciled')
    with self.assertRaises(ValueError):call()
    self.assertEqual(rows(st,'demo','antigravity')[-1]['status'],'reconciled')
    next_turn=Turn(st,'demo','antigravity','model','test',{},native='session')
    self.assertEqual(next_turn.native,'session')
    next_turn.finish('completed')
if __name__=='__main__':unittest.main()

