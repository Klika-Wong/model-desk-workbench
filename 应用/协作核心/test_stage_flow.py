"""Offline acceptance of two-lane scheduling, context selection and session boundaries."""
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import stage_flow as flow
import test_v6_backend as v6

def spec(name):
    return v6.stage(name, prompt="[独立产物]\nmodule "+name, expected_artifacts=[name+".sql"])

class FlowTest(unittest.TestCase):
    def setUp(self):
        feature=patch.dict(os.environ,WORKBENCH_STAGE_AUTO='1')
        feature.start()
        self.addCleanup(feature.stop)
        self.base=v6.V6BackendTests()
        self.base.setUp()
        self.addCleanup(self.base.tearDown)
        self.base.init_git()
        self.reserve=patch("memory_guard.admit")
        self.admit=self.reserve.start()
        self.addCleanup(self.reserve.stop)

    def task(self):
        return self.base.store.create_run(dict(stages=[spec('daily'),spec('latest')],allow_failover=False))
    def test_fallbacks(self):
        r=self.task()
        r["worktree_path"]=str(self.base.root)
        a,b=r['stages']
        self.assertIs(flow.peer(r,a),b)
        for key,value in [('allow_failover',True),('isolate_worktree',False),('auto_start',False),('execution_policy',{'read_only':True}),('execution_policy',{'explicit_inputs':True})]:
            self.assertIsNone(flow.peer(dict(r,**{key:value}),a))
        for key,value in [('expected_artifacts',['Daily.sql']),('expected_artifacts',['base.txt']),('expected_artifacts',[]),('host','other'),('attempt',2),('depends_on','daily'),('prompt','unknown')]:
            self.assertIsNone(flow.peer(dict(r,stages=[a,dict(b,**{key:value})]),a))
        with patch.dict(os.environ,WORKBENCH_STAGE_AUTO='0'):
            self.assertIsNone(flow.peer(r,a))
        self.admit.side_effect=ValueError('low')
        self.assertIsNone(flow.peer(r,a))

    def execute(self,extra=False):
        barrier=threading.Barrier(2)
        paths=[]
        def task(selection,cwd,prompt,emit,cancel_event,**kw):
            name='daily' if 'module daily' in prompt else 'latest'
            paths.append(cwd)
            barrier.wait(8)
            (cwd/(name+'.sql')).write_text(name)
            if extra and name=='latest':(cwd/'unexpected.md').write_text('unpublished')
            return v6.fake_runner(selection,cwd,prompt,emit,cancel_event,**kw)
        m=self.base.manager(task)
        run=m.create(dict(stages=[spec('daily'),spec('latest')],allow_failover=False))
        run=m.wait(run['run_id'])
        self.assertEqual(len(set(paths)),2)
        self.assertFalse((self.base.root/'daily.sql').exists())
        return m,run

    def test_isolated_pair(self):
        manager,r=self.execute()
        self.assertEqual([s['state'] for s in r['stages']],['submitted','submitted'])
        self.assertTrue(r['stages'][1]['lane_closed'])
        self.assertEqual((Path(r['worktree_path'])/'latest.sql').read_text(),'latest')
        for s in r['stages']:
            manager.verdict(r['run_id'],s['stage_id'],dict(action='accept'))
        self.assertEqual(self.base.store.get_run(r['run_id'])['state'],'accepted')

    def test_unexpected_output(self):
        manager,r=self.execute(True)
        self.assertEqual(r['stages'][1]['state'],'pending_recovery')
        self.assertFalse((Path(r['worktree_path'])/'unexpected.md').exists())
        self.assertFalse((Path(r['worktree_path'])/'latest.sql').exists())

    def test_sections(self):
        text='common\n[stage:daily]\nx\n[stage:latest]\ny\n[stage:all]\nz'
        self.assertEqual(flow.route_text(dict(prompt='[stage:daily]'),text),'common\n[stage:daily]\nx\n[stage:all]\nz')
        for prompt in ('normal','[stage:missing]'):
            self.assertEqual(flow.route_text(dict(prompt=prompt),text),text)
        dup=text+'\n[stage:daily]\nb'
        self.assertEqual(flow.route_text(dict(prompt='[stage:daily]'),dup),dup)

    def test_prior_scope(self):
        from artifact_acceptance import inspect_artifacts
        r=self.task()
        r['worktree_path']=str(self.base.root)
        prev,s=r['stages']
        prev.update(state='accepted',expected_artifacts=['base.txt'],acceptance_receipt=dict(
            artifacts=inspect_artifacts(self.base.root,['base.txt'])))
        s.update(prompt='[沿用上游会话]',depends_on='daily',expected_artifacts=['base.txt'])
        self.assertIs(flow.predecessor(r,s),prev)
        for key,val in [('model','x'),('effort','low'),('context_block_ids',['new']),('expected_artifacts',['x']),('prompt','new')]:
            self.assertIsNone(flow.predecessor(r,dict(s,**{key:val})))
        (self.base.root/'base.txt').write_text('changed')
        self.assertIsNone(flow.predecessor(r,s))

    def test_native_history_integrity(self):
        from task_dialogue import Turn
        from v6_store import V6Store
        store=self.base.store
        first=Turn(store,"run:a","codex","m","start",{"goal":"a","rules":"stable"},scope="one",role="implement")
        first.bind("session1")
        usage={"input_tokens":42,"output_tokens":3}
        first.finish("completed",usage)
        with patch("v6_runner.codex_usage_before_resume",return_value=usage) as meter:
            def next_turn(sid,scope="one",rules="stable"):
                r=Turn(store,"run:"+sid,"codex","m","follow",{"goal":"b","rules":rules},scope=scope,role="implement",prior_stage="run:a")
                r.finish("completed",usage)
                return r
            self.assertFalse(next_turn("b",scope="two").native)
            self.assertFalse(next_turn("c",rules="new").native)
            meter.return_value=dict(usage,input_tokens=55)
            self.assertFalse(next_turn("d").native)
            meter.return_value=usage
            reused=next_turn("e")
            self.assertEqual(reused.native,"session1")
            self.assertEqual(reused.delta,{"goal":"b"})
            self.assertFalse(next_turn("f").native)

if __name__=='__main__':unittest.main()
