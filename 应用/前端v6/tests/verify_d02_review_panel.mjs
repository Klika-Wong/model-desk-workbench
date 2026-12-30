// Optional component test: run from the frontend directory after npm ci.
// In a disposable checkout, install react-test-renderer matching the installed React version
// with npm install --no-save --package-lock=false before running node --test on this file.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const context = { data:null, act: fn=>fn() };
globalThis.d02Store = context;
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith('.') && context.parentURL?.includes('/src/')) {
      for (const ext of ['.ts', '.tsx']) {
        const url = new URL(specifier + ext, context.parentURL);
        if (existsSync(fileURLToPath(url))) return {url:url.href, shortCircuit:true};
      }
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.endsWith('.css')) return {format:'module',shortCircuit:true,source:''};
    if (url.endsWith('/src/store.tsx'))
      return {format:'module',shortCircuit:true,source:'export const useWorkbench=()=>globalThis.d02Store;'};
    if (url.endsWith('/src/api/client.ts'))
      return {format:'module',shortCircuit:true,source:ts.transpileModule(
        readFileSync(fileURLToPath(url),'utf8').replace(/export (async )?function request</, '$1function originalRequest<')
        + '\nexport const request=(...args)=>globalThis.d02Request(...args);',
        {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}
      ).outputText};
    if (/\/src\/.*\.tsx?$/.test(url)) {
      const exportPanel = url.endsWith('/MissionControl.tsx') ? '\nexport { ReviewPanel };' : '';
      return {format:'module',shortCircuit:true,source:ts.transpileModule(readFileSync(fileURLToPath(url),'utf8') + exportPanel,
        {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText};
    }
    return nextLoad(url,context);
  },
});
const {ReviewPanel: Panel} = await import('../src/components/MissionControl.tsx');
function ReviewPanel(props) {
  const [tab, setTab] = React.useState(0);
  return React.createElement(Panel, {...props, tab, setTab, backToStage: () => {}});
}
const create = React.createElement;
const stage = {state:'rejected',stage_id:'s1',host:'fixture',attempt:1};
const run = {run_id:'R1',state:'rejected',worktree_closed:true,stages:[stage],updated_at:'fixture'};
const noop = () => {};
const props = {run,stage,fold:noop,stageAction:noop,busy:false};
const names = ['甲.txt','乙.txt'];
const files = names.map(path=>({path,status:'M',additions:1,deletions:1}));
const diff = (text, entries=files)=>({diff:text, files:entries, snapshot:'fixture', content:''});

test('keep file list and accept only latest historical file response', async () => {
  const pending = [];
  globalThis.d02Request = (url, _body, signal)=>new Promise(resolve=>pending.push({url,signal,resolve}));
  let renderer;
  const rows = ()=>renderer.root.findAll(n=>n.type==='button' && n.props.className?.includes('file-row'));
  const text = () => renderer.root.findAll(n=>n.type==='code').flatMap(n=>n.children).join('\n');
  try {
    await act(async()=>{renderer=TestRenderer.create(create(ReviewPanel,props));});
    await act(async()=>pending.shift().resolve(diff('+all')));
    assert.equal(rows().length,2);
    await act(async()=>rows()[0].props.onClick());
    const a = pending.shift();
    assert.ok(a.url.includes(encodeURIComponent(names[0])));
    assert.equal(rows().length,2,'pending A removed B from the file list');
    assert.ok(!text().includes('+all'),'old content must hide while A is pending');
    await act(async()=>rows()[1].props.onClick());
    const b = pending.shift();
    assert.ok(b.url.includes(encodeURIComponent(names[1])));
    assert.ok(a.signal.aborted);
    await act(async()=>b.resolve(diff('+current B')));
    assert.ok(text().includes('+current B'));
    await act(async()=>a.resolve(diff('+late A')));
    assert.ok(text().includes('+current B'));
    assert.ok(!text().includes('+late A'));
    await act(async()=>renderer.update(create(ReviewPanel,{...props,run:{...run,run_id:'R2'}})));
    assert.equal(rows().length,0,'old task files must not remain in the next task');
    for(const request of pending.splice(0))
      await act(async()=>request.resolve(diff('+new task',[{path:'其他.txt',status:'A',additions:1,deletions:0}])));
    assert.equal(rows().length,1);
    assert.ok(text().includes('+new task'));
  } finally {
    if(renderer) await act(async()=>renderer.unmount());
    delete globalThis.d02Request;
  }
});

test('file preview clears previous content while next read is pending or fails', async () => {
  const pending = [];
  globalThis.d02Request = (url, _body, signal)=>new Promise((resolve,reject)=>pending.push({url,signal,resolve,reject}));
  let renderer;
  const rows = ()=>renderer.root.findAll(n=>n.type==='button' && n.props.className?.includes('file-row'));
  const text = ()=>renderer.root.findAllByType('pre').flatMap(n=>n.children).join('\n');
  const originalAct = context.act;
  context.act = async fn => { try { await fn(); } catch {} };
  try {
    await act(async()=>{renderer=TestRenderer.create(create(ReviewPanel,props));});
    await act(async()=>pending.shift().resolve(diff('+all')));
    const treeTab=renderer.root.findAll(n=>n.type==='button' && n.props.className==='')[0];
    await act(async()=>treeTab.props.onClick());
    const tree=()=>({entries:names.map(path=>({path,name:path,kind:'file',depth:0,status:'M'}))});
    await act(async()=>pending.shift().resolve(tree()));
    await act(async()=>rows()[0].props.onClick());
    for(const request of pending.splice(0))
      await act(async()=>request.resolve(request.url.startsWith('/files/tree') ? tree() : {content:'body of A'}));
    assert.equal(text(),'body of A');
    await act(async()=>rows()[1].props.onClick());
    const reads=pending.splice(0);
    for(const request of reads.filter(r=>r.url.startsWith('/files/tree')))
      await act(async()=>request.resolve(tree()));
    assert.ok(!text().includes('body of A'),'B pending must not display A under the B filename');
    await act(async()=>reads.find(r=>r.url.startsWith('/files/read')).reject(new Error('fictional read failure')));
    assert.ok(!text().includes('body of A'),'failed B must not retain A content');
  } finally {
    if(renderer) await act(async()=>renderer.unmount());
    context.act=originalAct;
    delete globalThis.d02Request;
  }
});


