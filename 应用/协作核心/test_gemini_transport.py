"""Offline Gemini CLI transport acceptance using a real Node child and an npm-layout fixture."""
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from cli_dialogue import executable
from stage_executors import run_gemini_stage
from v6_runner import StreamingExecutor

FIXTURE = r"""
const fs = require('fs');
const args = process.argv.slice(2);
if (args.includes('--list-models')) { console.log('fixture (local)'); process.exit(0); }
const get = key => args[args.indexOf(key)+1];
const text = fs.readFileSync(0,'utf8');
if (args.includes('--prompt') || get('--model') !== 'fixture') process.exit(3);
const evidence = {cwd:process.cwd(), args, text};
fs.appendFileSync('receipt.jsonl', JSON.stringify(evidence)+'\n');
if (get('--output-format')==='json') { console.log(JSON.stringify({response:'received'})); }
else {
  const resumed=args.includes('--resume');
  const id=get(resumed?'--resume':'--session-id');
  if (resumed && fs.readFileSync('native-session','utf8')!==id) process.exit(4);
  fs.writeFileSync('native-session',id);
  for (const e of [{type:'init',session_id:id},{type:'message',role:'assistant',content:'received'},
      {type:'result',status:'success',stats:{input_tokens:8,output_tokens:3}}]) console.log(JSON.stringify(e));
}
"""

class GeminiTransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.cwd = base / "中文 项目"
        self.cwd.mkdir()
        self.shim = base / "安装 目录" / "gemini.cmd"
        self.script = self.shim.parent / "node_modules/@google/gemini-cli/bundle/gemini.js"
        self.script.parent.mkdir(parents=True)
        self.script.write_text(FIXTURE, encoding="utf8")
        self.shim.write_text("@exit /b 31\n", encoding="ascii")
        node = shutil.which("node.exe") or shutil.which("node")
        self.assertIsNotNone(node)
        lookup = {"gemini.cmd":str(self.shim),"node.exe":node,"node":node}
        for ctx in (patch("cli_dialogue.shutil.which",side_effect=lookup.get),
                    patch("harness_keys.settings_dir",return_value=base)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.text = '第一行 含空格\n第二行 "原文"\n第三行\n'

    def test_both_stages_and_resumed_dialogue(self):
        with patch("stage_executors.prepare_stage_prompt",return_value=(self.text,{})):
            result = run_gemini_stage(self.cwd,{"model":"fixture"},None,ledger=object())
            self.assertTrue(result["ok"],result["error"])
        executor = StreamingExecutor()
        ids = []
        selection = dict(host="gemini",model="fixture",effort="default")
        for dialogue, resume, prompt in ((False,"",self.text),(True,"",self.text),(True,None,"继续\n下一行")):
            result = executor(selection,self.cwd,prompt,lambda *args:None,threading.Event(),
                              on_native_session=ids.append,prepared_context=dialogue,resume_id=ids[-1] if resume is None else resume)
            self.assertTrue(result["ok"],result.get("error"))
        rows = [json.loads(line) for line in (self.cwd/"receipt.jsonl").read_text("utf8").splitlines()]
        self.assertEqual([r["text"] for r in rows],[self.text]*3+["继续\n下一行"])
        for row in rows:
            self.assertEqual(Path(row["cwd"]),self.cwd)
            self.assertNotIn(row["text"],row["args"])
        self.assertEqual(ids[-1],ids[-2])
        self.assertIn("--resume",rows[-1]["args"])

    def test_no_batch_fallback_if_bundle_missing(self):
        self.script.unlink()
        with self.assertRaises(FileNotFoundError):
            executable("gemini")
