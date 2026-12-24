from pathlib import Path
import sys,tempfile,os,time
import unittest
from unittest.mock import patch
from v6_store import V6Store
from shared_memory import import_selected
from merge_pool import merge,plan
from agent_memory import pool_directories
class MergePoolTest(unittest.TestCase):
 def test_merge_and_retry(self):
  with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
    root=Path(tmp)
    os.environ.update(WORKBENCH_MEMORY_HOME=str(root/'trial'),CODEX_HOME=str(root),CLAUDE_CONFIG_DIR=str(root))
    project=root/'project'; project.mkdir()
    paths=['.claude/memory/a.md','.gemini/memory/b.md','.workbuddy/memory/c.md']
    for path,content in zip(paths,['# Keep\\nShared rule\\n# Mode\\nOn','# Keep\\nShared rule\\n# Mode\\nOff','# Review\\nPending item']):
        f=project/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(content.replace('\\n','\n'),encoding='utf8')
    store=V6Store(project)
    import_selected(store,paths)
    for e in store.memory.query(stage='candidate')['entries']:
        if e['title']!='Review':store.memory.append_event('user','confirm','fact',{},entry_id=e['id'])
    result=merge(store)
    ready=[e for e in result['items'] if e['state']=='ready']
    assert len(ready)==1 and set(ready[0]['clients'])=={'Claude','Gemini'} and result['pending']==1,result
    assert sum(e['state']=='conflict' for e in result['items'])==2
    pool=pool_directories(project)['public'];assert not pool.exists()
    ids=[ready[0]['id']]
    assert merge(store,ids)['written']==1
    f=next(pool.glob('merge-*.json'));before=f.read_bytes()
    assert merge(store,ids)==dict(written=0,existing=1) and f.read_bytes()==before
    entry=dict(kind='fact',scope='project',stage='active',id='fixture',title='a',body='ordinary rule',payload={'agent_sources':[{'client':'Codex','path':'.codex/memories/fixture.md'}]})
    forbidden=[dict(entry,scope='private'),dict(entry,payload=dict(entry['payload'],private_source={'client':'test'})),dict(entry,body='person@example.com')]
    r=plan(forbidden,pool);assert not r['items'] and r['blocked']==1
    rows=[dict(entry,title='T'+str(i%500),body='B'+str(i%500),id=str(i)) for i in range(5000)]
    self.assertEqual(len(plan(rows,pool)['items']),500)
