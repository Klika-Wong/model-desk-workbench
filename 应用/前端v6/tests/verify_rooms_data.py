"""Run with temporary projects. Does not submit to any model."""
import json, sqlite3, sys, threading, tempfile, time, os
from pathlib import Path
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch
app_root = Path(__file__).resolve().parents[2]
home = app_root.parent
sys.path.insert(0,str(app_root/'协作核心'))
import cabin_events, cabin_service, worktree_runner
def snapshot(service, dirs):
    return cabin_service.handle(service,'POST','habitat/snapshot',{'paths':list(map(str,dirs))})
with tempfile.TemporaryDirectory() as td,patch.object(cabin_service,'settings_dir',return_value=Path(td)/'prefs'):
    root=Path(td)/'one'
    root.mkdir()
    svc=SimpleNamespace(root=root, lock=threading.RLock())
    folder=root/'.workbench-connector'
    folder.mkdir()
    d=folder/'v6_workbench.sqlite3'
    with closing(sqlite3.connect(d)) as db,db:
        db.executescript('CREATE TABLE v6_runs(run_id,state,data); CREATE TABLE v6_stages(run_id,stage_id,seq,state,data);CREATE TABLE task_dialogue_turns(host,role,model,status,activity_at);')
        db.execute("INSERT INTO v6_runs VALUES (1,'review','{}')")
        db.execute("INSERT INTO v6_stages VALUES (1,2,0,'rejected',?)",(json.dumps(dict(title="校对报告",reviewed_by="评审甲",verdict_notes="缺少样本量",updated_at=time.time(),host='Codex',model='GPT')),))
        db.execute("INSERT INTO task_dialogue_turns VALUES ('Claude','chat','Sonnet','completed',?)",(time.time(),))
    before=d.read_bytes()
    with patch.object(cabin_events.Monitor,'codex',side_effect=AssertionError('external source')):
        result=snapshot(svc,[root])['rooms'][0]
    assert result['reviews'][0]['reason']=='缺少样本量' and result['reviews'][0]['reviewer']=='评审甲'
    assert result['agents'][0]['phase']=='idle' and result['agents'][0]['model']=='Sonnet'
    assert before==d.read_bytes()
    for paths in ([],[root,root],[home],[root.parent],[root]*5):
        try:snapshot(svc,paths)
        except ValueError:pass
        else:raise AssertionError('invalid path was accepted')
    try:cabin_service.handle(svc,'POST','habitat/preferences',{'custom':{'path':{'actor':'../'}}})
    except ValueError:pass
    else:raise AssertionError()
    print('PASS rejected stage and reviewer, completed model sleeps, no database mutation, external off, invalid settings and paths blocked')
