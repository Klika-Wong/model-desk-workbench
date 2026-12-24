"""Isolated fixtures. No native crash, external inference or host configuration."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

import memory_guard
import offline_model
from task_policy import Attempt, policy
import test_v6_backend as fx
from v6_runner import _spawn, StreamingExecutor


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.f = fx.V6BackendTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.spec = fx.stage(host="local", model="gguf/demo:test", effort="default")

    def test_only_local_model_and_text_results(self):
        for stages in ([fx.stage()], [self.spec,fx.stage("s2")], [self.spec | {"expected_artifacts":["a"]}]):
            with self.assertRaisesRegex(ValueError,"仅支持"):
                self.f.store.create_run(dict(stages=stages,execution_policy={"process_isolation":True}))
        for bad in (1,"yes",None,[]):
            with self.assertRaises(ValueError):
                policy(dict(process_isolation=bad))

    def test_offline_card_always_locks_inputs_and_host(self):
        r=self.f.store.create_run(dict(stages=[self.spec],allow_failover=True,isolate_worktree=False,
                                     execution_policy=dict(read_only=False,explicit_inputs=False)))
        self.assertFalse(r['allow_failover'])
        self.assertTrue(all(r['execution_policy'][k] for k in ("read_only","explicit_inputs","process_isolation")))

    def test_no_ollama_fallback(self):
        self.f.store.upsert_model(dict(host="local",model=self.spec["model"],default_effort="default"))
        mgr=self.f.manager(StreamingExecutor())
        with patch('offline_model.available',return_value=True),patch('offline_model.weights',side_effect=ValueError('missing')) as weights,patch('v6_runner._local_reply') as rpc:
            run=mgr.wait(mgr.create(dict(stages=[self.spec],isolate_worktree=False))["run_id"])
            self.assertNotEqual(run['state'],'submitted')
            weights.assert_called_once()
            rpc.assert_not_called()

    def test_no_cross_host_gate(self):
        hosts=dict(local=dict(installed=True,ollama_installed=False))
        self.assertFalse(self.f.store._installed(hosts,"local","ordinary:tag"))
        with patch('offline_model.available',return_value=False):
            self.assertFalse(self.f.store._installed(hosts,"local",self.spec['model']))

    def test_weights_are_verified_and_not_user_paths(self):
        for ident in ["gguf/../outside:test","gguf/C:/file:x","gguf/.foo:x","gguf/foo:../x"]:
            with self.assertRaises(ValueError):
                offline_model.weights(ident)
        file=self.f.root/'model'
        file.write_bytes(b"GGUFdemo")
        with self.assertRaises(ValueError):
            offline_model.verified_copy(file,self.f.root/'copy','0'*64)

    def test_bad_manifest_and_hardlinks_are_rejected(self):
        base=self.f.root
        p=base/'manifests/registry.ollama.ai/library/demo/test'
        p.parent.mkdir(parents=True)
        blob=base/'blobs'/('sha256-'+'a'*64)
        blob.parent.mkdir()
        blob.write_bytes(b"GGUFdemo")
        p.write_text(json.dumps(dict(layers=[dict(mediaType="application/vnd.ollama.image.model",size=8,digest="sha256:"+"a"*64)])))
        with patch("offline_model.root",return_value=base):
            self.assertEqual(offline_model.weights(self.spec['model'])[0],blob)
            os.link(blob,base/'alias')
            with self.assertRaises(ValueError):
                offline_model.weights(self.spec['model'])
            p.write_text('{')
            self.assertFalse(offline_model.available(self.spec['model']))


class PressureTests(unittest.TestCase):
    def test_memory_admission(self):
        for available in [(2047,6000),(5000,1023),(6000,15000)]:
            with patch('memory_guard.headroom',return_value=available),self.assertRaises(ValueError):
                memory_guard.admit(4200)
        with patch('memory_guard.headroom',return_value=(7000,20000)):
            memory_guard.admit(4200)

    def test_brief_dip_does_not_stop_job(self):
        proc=Mock()
        proc.wait.side_effect=[subprocess.TimeoutExpired('demo',.4)]*4+[0]
        with patch('memory_guard.headroom',side_effect=[(800,3000),(900,3000),(4096,3000),(900,3000)]):
            memory_guard.supervise(proc,5)
        proc.kill.assert_not_called()

    @unittest.skipUnless(os.name=='nt','Windows Job')
    def test_low_memory_blocks_before_launch_and_stops_owned_job(self):
        with tempfile.TemporaryDirectory() as cwd:
            attempt=Attempt(policy(dict(seconds=8)),cwd)
            command=[sys.executable,'-I','-c','import time; time.sleep(6)']
            with patch('memory_guard.headroom',return_value=(1000,5000)),self.assertRaises(ValueError):
                _spawn(command,cwd,budget=attempt)
            self.assertEqual(attempt.processes,[])
            with patch('memory_guard.headroom',side_effect=[(5000,5000)]+[(1200,5000)]*8),attempt.bind():
                with _spawn(command,cwd,budget=attempt) as proc:
                    proc.communicate(timeout=5)
            self.assertTrue(proc.task_stats['low_memory'])
            self.assertFalse(proc._reaper.is_alive())
            result=dict(ok=True)
            attempt.finish(result,False)
            self.assertTrue(result['result_unknown'])
            self.assertFalse(result['ok'])
