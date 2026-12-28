import { after, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import React from 'react';
import { renderToString } from 'react-dom/server';

globalThis.window = { innerHeight: 820 };
globalThis.localStorage = { getItem: () => null, setItem() {} };
const client = await import('../src/api/client.ts');
const {prepareUiLanguage} = await import('../src/i18n.ts');

test('MCP grants show actual tools and only variable names and availability',async()=>{
  const {Grants}=await import('../src/components/McpCenter.tsx');
  const service={name:'website_review',kind:'stdio',command:'node.exe',args:['demo.mjs'],
    revision:'test',hosts:['codex'],enabled:true,allowed:['eval_get_skill'],checked:1,
    tools:[{name:'eval_get_skill',readOnly:true},{name:'eval_create_run',readOnly:false}],
    env:['DEMO_VAR'],missing:[],saved:['DEMO_VAR'],sealed:{DEMO_VAR:'hidden-fixture'}};
  const html=renderToString(React.createElement(Grants,{service,hosts:['codex','opencode'],update:()=>{}}));
  assert.match(html,/Website Review.*DEMO_VAR.*本机加密.*Codex.*OpenCode.*eval_get_skill.*声明只读.*eval_create_run.*未声明只读/);
  assert.doesNotMatch(html,/hidden-fixture/);
});

test('tool receipts preserve order, show only confirmed checks and retain details', async () => {
  const {Transcript} = await import('../src/components/AntigravityChat.tsx');
  const messages = [{role:'user',text:'ask'}, {role:'tool',text:'read',status:'completed',detail:'sample.txt'},
    {role:'tool',text:'run',status:'failed'}, {role:'agent',text:'reply'}, {role:'user',text:'again'},
    {role:'tool',text:'check',status:'in_progress'}];
  const render = live => renderToString(React.createElement(Transcript, {messages, live}));
  assert.match(render(true), /ask.*data-step="completed".*<summary>.*sample.txt.*data-step="failed".*reply.*again.*data-step="running"/);
  assert.match(render(false), /data-step="unknown"/);
  assert.equal(render(false).match(/data-step="completed"/g).length, 1);
});

test('old turns have no invented steps and interrupted turns stay unconfirmed', async () => {
  const {default: Steps} = await import('../src/components/ExecutionSteps.tsx');
  assert.equal(renderToString(React.createElement(Steps, {live:false})), '');
  const html = renderToString(React.createElement(Steps, {live:false, omitted:true, steps:[
    {label:'读取文件',status:'running'}, {label:'运行命令',status:'cancelled'}]}));
  assert.match(html, /结果未确认.*已取消.*64/);
  assert.doesNotMatch(html, /data-step="completed"/);
});

test('skill examples show the starting point, outcome and optional route', async () => {
  const {ReferenceExamples} = await import('../src/components/ProjectResources.tsx');
  const examples = [{start:'起点',end:'结果',shortcut:'可用组合',detail:'not-loaded.md'}];
  const html = renderToString(React.createElement(ReferenceExamples,{examples}));
  assert.match(html, /起点.*→.*结果.*可用组合/);
  assert.doesNotMatch(html, /not-loaded|<button/);
});

test('only an unresolved implementation turn needs native confirmation before retry', async () => {
  const {default: Recovery} = await import('../src/components/StageRecovery.tsx');
  const stage = {state:'pending_recovery', expected_artifacts:[], verdict_notes:'reviewed'};
  const render = s => renderToString(React.createElement(Recovery, {stage:s,run:{stages:[s]},busy:false}));
  assert.doesNotMatch(render(stage), /checkbox|disabled/);
  const pending = render({...stage, unresolved_turn_id:'turn'});
  assert.match(pending, /checkbox/);
  assert.match(pending, /button class="primary" disabled/);
});

test('Gemini history separates native evidence from the requested model', async () => {
  const {TurnModel} = await import('../src/components/NativeTaskChat.tsx');
  const render = turn => renderToString(React.createElement(TurnModel, {host:'gemini',turn}));
  assert.match(render({model:'selected'}), /请求型号.*selected.*实际型号.*未提供/);
  assert.match(render({model:'selected', model_source:'native_session', actual_model:'routed'}), /selected.*实际型号.*routed/);
  assert.doesNotMatch(render({model:'selected', model_source:'request_only', actual_model:'unverified'}), /unverified/);
});

test('stage inputs identify pinned memory without implying dispatch or exposing the body', async () => {
  const {StageInputs} = await import('../src/components/StageRecovery.tsx');
  const stage = {state:'cancelled', input_audit:{
    at:'2026-12-14T08:00:00Z', blocks:[], rules:[], upstream:[],
    shared_memory:[{id:'mem-1', title:'项目约定', body:'private test text'}],
  }};
  const html = renderToString(React.createElement(StageInputs, {stage}));
  assert.match(html, /本轮准备的资料与规则/);
  assert.match(html, /常驻记忆/);
  assert.match(html, /项目约定/);
  assert.match(html, /mem-1/);
  assert.doesNotMatch(html, /private test text|本轮派发|已读取/);
});

test('stage inputs preserve historical hashes, localize labels and accept old snapshots', async () => {
  const {StageHistory, StageInputs} = await import('../src/components/StageRecovery.tsx');
  const previous = globalThis.document;
  try {
    globalThis.document = {documentElement:{lang:'en'}};
    await prepareUiLanguage();
    const block = {id:'block-1', tier:'source', chars:100, source_ids:['original']};
    const audit = {at:'2026-12-14T08:00:00Z', rules:[], upstream:[], blocks:[block]};
    const old = {state:'failed', input_audit:{...audit, blocks:[{...block, sha256:'a'.repeat(64)}],
      shared_memory:[{id:'mem-old', title:'先前约定', body:'private history text'}]}};
    const stage = {attempt:2, attempt_history:[old], input_audit:audit};
    const history = renderToString(React.createElement(StageHistory, {stage}));
    assert.ok(history.includes('a'.repeat(64)));
    assert.match(history, /SHA-256/);
    assert.match(history, /Pinned memory/);
    assert.match(history, /先前约定/);
    assert.doesNotMatch(history, /private history text|资料与规则|常驻记忆/);
    const legacy = renderToString(React.createElement(StageInputs, {stage}));
    assert.match(legacy, /original/);
    assert.doesNotMatch(legacy, /SHA-256|mem-old|undefined/);
    assert.match(renderToString(React.createElement(StageInputs, {stage:{}})), /No input snapshot/);
  } finally {
    if (previous===undefined) delete globalThis.document;
    else globalThis.document=previous;
  }
});

test('dynamic collection notes and API errors follow the current language', async () => {
  const {collectionNote} = await import('../src/components/NativeUsage.tsx');
  const {uiText,uiError} = await import('../src/i18n.ts');
  const previous = globalThis.document;
  try {
    const report = '匹配 2 份会话记录，1 份待重读；会话.jsonl：第 4 行未结束，等待追加';
    globalThis.document = {documentElement:{lang:'en'}};
    await prepareUiLanguage();
    assert.equal(collectionNote(report), 'Sessions matched: 2, pending reread: 1; 会话.jsonl: Line 4 is incomplete, waiting for more data');
    assert.equal(uiText('Error: 请求失败 (503)'), 'Error: Request failed (503)');
    assert.equal(uiText('Error: My original error'), 'Error: My original error');
    assert.equal(uiError("缺少已完成的原调用回执，不能恢复为待验收"), "Cannot reopen for review without the completed execution receipt.");
    assert.equal(uiError("未确认本轮派发或缺少产物基线，不能恢复为待验收，请选择重新执行"), "This attempt has no confirmed handoff or artifact baseline. Choose Run Again to continue.");
    assert.equal(uiError("找不到本轮派发回执对应的调用，须重新执行"), "The call for this attempt's handoff receipt was not found. Run again to continue.");
    assert.equal(uiError("现有产物与原提交记录的哈希不一致"), "The current artifacts do not match the original submission.");
    assert.equal(uiError("本轮未产生可核验的产物变化，须重新执行"), "This attempt produced no verifiable artifact changes. Run again to continue.");
    assert.equal(uiError("隔离工作区已关闭，只能查看历史变更。"), "The isolated workspace is closed. Only historical changes are available.");
    assert.equal(uiError("此阶段尚未执行，不能恢复为待验收，请选择重新执行"), "This stage has not run and cannot be restored for review. Choose Run Again.");
    assert.equal(uiError("请切回记忆所属项目，再重新操作。"), "Switch back to the project that owns this memory entry and try again.");
    assert.equal(uiError('Error: 预期产物不存在：项目资料/工作台.md'), 'Error: Expected artifact missing: 项目资料/工作台.md');
    assert.equal(uiError('画布布局格式不正确'), 'Invalid canvas layout format.');
    globalThis.document.documentElement.lang = 'zh-CN';
    assert.equal(collectionNote(report), report);
    assert.equal(uiText('Error: 请求失败 (503)'), 'Error: 请求失败 (503)');
  } finally {
    if (previous===undefined) delete globalThis.document;
    else globalThis.document=previous;
  }
});

test('all requests use the runtime bootstrap nonce and preserve the exact POST body', async () => {
  const runtimeNonce = crypto.randomUUID();
  window.__WB_BOOTSTRAP__ = { apiBase: 'http://127.0.0.1:18776', nonce: runtimeNonce };
  let captured;
  globalThis.fetch = async (url, init) => { captured = { url, init }; return Response.json({ ok: true, run: { run_id: 'test-run' } }); };
  const body = { title: '测试任务', stages: [{ stage_id: 's1', depends_on: null, prompt: '验证契约' }], isolate_worktree: true, allow_failover: true };
  await client.request('/runs', body);
  assert.equal(captured.url, 'http://127.0.0.1:18776/api/v6/runs');
  assert.equal(captured.init.headers['X-WB-Nonce'], runtimeNonce);
  assert.equal(captured.init.method, 'POST');
  assert.deepEqual(JSON.parse(captured.init.body), body);
  delete window.__WB_BOOTSTRAP__;
});
test('GET attaches the runtime header, has no body, and forwards cancellation', async () => {
  const controller = new AbortController();
  let captured;
  globalThis.fetch = async (url, init) => { captured = init; return Response.json({ ok: true }); };
  await client.request('/bootstrap', undefined, controller.signal);
  assert.equal(captured.method, 'GET');
  assert.equal(captured.headers['X-WB-Nonce'], '');
  assert.equal(captured.body, undefined);
  assert.equal(captured.signal, controller.signal);
});
test('contract errors and unavailable JSON endpoints produce actionable errors', async () => {
  globalThis.fetch = async () => Response.json({ ok: false, error: '工作流已暂停' });
  await assert.rejects(client.request('/runs', {}), /工作流已暂停/);
  globalThis.fetch = async () => new Response('<html></html>');
  await assert.rejects(client.request('/bootstrap'), /有效 JSON/);
});
test('display numbers and times follow the active UI language', async () => {
  const previous = globalThis.document;
  try {
    const stamp = '2026-12-12T06:05:00Z';
    for (const lang of ['en', 'zh-CN']) {
      globalThis.document = { documentElement: { lang } };
      await prepareUiLanguage();
      assert.equal(client.number(12345.6), (12345.6).toLocaleString(lang));
      assert.equal(client.time(stamp), new Date(stamp).toLocaleTimeString(lang, { hour: '2-digit', minute: '2-digit' }));
    }
  } finally {
    if (previous === undefined) delete globalThis.document;
    else globalThis.document = previous;
  }
});
test('unknown usage remains unknown and measured zero remains zero', () => {
  assert.equal(client.number(null), '未知');
  assert.equal(client.number(undefined), '未知');
  assert.equal(client.number(0), '0');
  assert.equal(client.number(1200), '1,200');
});
test('corrupted or unavailable storage does not prevent application startup', () => {
  globalThis.localStorage = { getItem() { throw new Error('storage unavailable'); }, setItem() { throw new Error('storage unavailable'); } };
  assert.equal(client.readLocal('theme', 'dark'), 'dark');
  assert.doesNotThrow(() => client.saveLocal('theme', 'light'));
});
test('initial production UI renders without a backend or bootstrap object', async () => {
  const { default: App } = await import('../src/App.tsx');
  const { WorkbenchProvider } = await import('../src/store.tsx');
  const html = renderToString(React.createElement(WorkbenchProvider, null, React.createElement(App)));
  for (const text of ['工作区', '模型用量与网关', '项目记忆', 'PowerShell', '展开终端', '项目文档', '工作台设置', '本机连接诊断']) assert.ok(html.includes(text), text);
  assert.ok(!html.includes('aria-label="PowerShell 命令"'));
  assert.ok(html.indexOf('rail-projects') < html.indexOf('workspace-tabs'));
  assert.ok(!html.includes('本机原生用量'));
  assert.ok(!html.includes('class="hub-sources"'));
  assert.ok(!html.includes('class="record-inventory"'));
  assert.ok(!html.includes('NaN'));
});
test('restored workspace section mounts without creating the other hidden lists', async () => {
  const { default: App } = await import('../src/App.tsx');
  const { WorkbenchProvider } = await import('../src/store.tsx');
  const previous = globalThis.localStorage;
  try {
    for (const [section, present, absent] of [['挂载资料', 'hub-sources', 'record-inventory'], ['记录来源', 'record-inventory', 'hub-sources']]) {
      globalThis.localStorage = {getItem: key => key.startsWith('wb-v6:hub-section:') ? JSON.stringify(section) : null};
      const html = renderToString(React.createElement(WorkbenchProvider, null, React.createElement(App)));
      assert.ok(html.includes('class="' + present + '"'));
      assert.ok(!html.includes('class="' + absent + '"'));
    }
  } finally {
    globalThis.localStorage = previous;
  }
});
test('workspace shortcuts ignore editable targets and IME composition', () => {
  const app = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8');
  assert.match(app, /if \(e\.isComposing\) return/);
  assert.match(app, /const typing =/);
  assert.match(app, /if \(typing\) return/);
  assert.match(app, /input\[data-task-filter\]/);
  const queue = readFileSync(new URL('../src/components/MissionControl.tsx', import.meta.url), 'utf8');
  assert.match(queue, /<input data-task-filter aria-label=\{uiText\("筛选任务"\)\}/);
});

test('command palette focuses its search field and ignores IME Enter', () => {
  const modal = readFileSync(new URL('../src/components/ui.tsx', import.meta.url), 'utf8');
  const palette = readFileSync(new URL('../src/components/CommandPalette.tsx', import.meta.url), 'utf8');
  const composer = readFileSync(new URL('../src/components/Composer.tsx', import.meta.url), 'utf8');
  assert.match(modal, /\[data-autofocus\]/);
  assert.match(palette, /data-autofocus/);
  assert.match(palette, /if \(e\.nativeEvent\.isComposing\) return/);
  assert.match(composer, /if \(e\.nativeEvent\.isComposing\) return/);
});

test('theme is resolved before React paints', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const app = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8');
  assert.match(html, /localStorage\.getItem\('wb-v6:workspace-theme'\)/);
  assert.match(html, /document\.documentElement\.dataset\.theme=t/);
  assert.match(app, /readLocal\('workspace-theme', 'dark'\)/);
});

test('usage and canvas workspaces render empty states without fake observations', async () => {
  const { default: PoolMetering, smoothPath } = await import('../src/components/PoolMetering.tsx');
  const { default: ContextStudio } = await import('../src/components/ContextStudio.tsx');
  const { WorkbenchProvider } = await import('../src/store.tsx');
  const pool = renderToString(React.createElement(WorkbenchProvider, null, React.createElement(PoolMetering, { useModel() {} })));
  assert.ok(pool.includes('当前项目模型池'));
  const {default: Atlas} = await import('../src/components/UsageAtlas.tsx');
  const atlas = renderToString(React.createElement(WorkbenchProvider, null, React.createElement(Atlas)));
  assert.ok(atlas.includes('用量地图') && atlas.includes('记录来源'));
  assert.ok(!pool.includes('NaN'));
  const canvas = renderToString(React.createElement(WorkbenchProvider, null, React.createElement(ContextStudio)));
  assert.ok(canvas.includes('新建记忆'));
  assert.ok(canvas.includes('导入共享记忆'));
  assert.equal(smoothPath([]), '');
  assert.equal(smoothPath([{ x: 1, y: 2 }]), 'M 1 2');
  const curve = smoothPath([{ x: 0, y: 140 }, { x: 30, y: 30 }, { x: 60, y: 140 }]);
  assert.ok(curve.includes(' C '));
  assert.ok(!curve.includes('NaN'));
});

test('model colors are unique and daily intensity combines the same model across hosts', async () => {
  const {modelHue,bandColor,activityByDay} = await import('../src/components/modelActivity.ts');
  const hues = Array.from({length:30}, (_,slot)=>modelHue(slot));
  assert.equal(new Set(hues).size,hues.length);
  const day='2026-12-04';
  const reading={day,host:'one',model:'A',calls:1,measured:1,value:4};
  const {days,maximum}=activityByDay([reading,{...reading,host:'two',value:6},{...reading,model:'B',measured:0,value:null}]);
  assert.deepEqual(days.get(day).get('A'),{calls:2,measured:2,value:10});
  assert.deepEqual(days.get(day).get('B'),{calls:1,measured:0,value:0});
  assert.equal(maximum,10);
  const lightness=value=>parseFloat(bandColor(hues[0],value,maximum).slice(6));
  assert.ok(lightness(10)>lightness(4));
});

test('native reports distinguish an empty source list from missing or invalid rows', async () => {
  const {validateReport} = await import('../src/api/nativeUsage.ts');
  assert.doesNotThrow(() => validateReport({sources: [], imported_calls: 0, observed_at: '2026-12-11'}));
  for (const report of [{sources_scanned: []}, {sources: [null]}, {sources: [{}]}]) {
    assert.throws(() => validateReport(report), /来源列表/);
  }
});

test('failed project snapshot permits recovery and blocks stale writes', async () => {
  await client.pauseProjectWrites();
  await assert.rejects(client.request('/runs'), /正在切换/);
  client.resumeProjectWrites(false);
  globalThis.fetch = async () => Response.json({ ok: true });
  try {
    await assert.rejects(client.request('/memory/canvas', {}), /重新连接/);
    await client.request('/projects/select', { path: 'fixture' });
    await assert.rejects(client.request('/memory'), /重新连接/);
    await client.request('/bootstrap');
  } finally {
    client.resumeProjectWrites();
  }
  await client.request('/memory/canvas', {});
});

test('visibility cancels reads and retry intervals grow after errors', async () => {
  const { pollWhileVisible } = await import('../src/pollWhileVisible.ts');
  const doc = new EventTarget();
  doc.hidden = true;
  const scheduled = new Map();
  let serial = 0;
  const previousWindow = globalThis.window;
  const previousDocument = globalThis.document;
  globalThis.document = doc;
  globalThis.window = {
    setTimeout(fn, delay) { scheduled.set(++serial, {fn, delay}); return serial; },
    clearTimeout(id) { scheduled.delete(id); },
  };
  const signals = [];
  const errors = [];
  const stop = pollWhileVisible(async signal => {
    signals.push(signal);
    throw new Error('offline fixture');
  }, e => errors.push(e.message), 500);
  try {
    assert.equal(signals.length, 0);
    doc.hidden = false;
    doc.dispatchEvent(new Event('visibilitychange'));
    await Promise.resolve();
    assert.equal(scheduled.get(1).delay, 1000);
    await scheduled.get(1).fn();
    assert.equal(scheduled.get(2).delay, 2000);
    doc.hidden = true;
    doc.dispatchEvent(new Event('visibilitychange'));
    assert.ok(signals.at(-1).aborted);
    assert.equal(scheduled.has(2), false);
    assert.equal(errors.length, 2);
  } finally {
    stop();
    globalThis.document = previousDocument;
    globalThis.window = previousWindow;
  }
});


test('project selection binds subsequent requests and discards a late response', async () => {
  let resolveOld, seen;
  globalThis.fetch = async (_url, init) => {
    seen = init.headers['X-WB-Project-Epoch'];
    return new Promise(resolve => { resolveOld = resolve; });
  };
  const old = client.request('/runs');
  assert.equal(seen, '0');
  client.bindProjectEpoch(1);
  resolveOld(Response.json({ ok: true, runs: [] }));
  await assert.rejects(old, /工作目录已切换/);
  assert.throws(() => client.bindProjectEpoch(0), /工作目录已切换/);
  const current = client.request('/runs', { title: '新任务' });
  assert.equal(seen, '1');
  resolveOld(Response.json({ ok: true }));
  await current;
});

test('task and terminal budgets require integer values within backend bounds', async () => {
  const { defaultLimits, validLimits } = await import('../src/components/LimitsDialog.tsx');
  assert.equal(validLimits(defaultLimits), true);
  for (const [key, low, high] of [['seconds',1,1800],['cpu_percent',1,100],['memory_mb',64,32768],['processes',1,256],['output_kib',16,65536]]) {
    for (const value of [low, high, low-1, high+1, NaN, low+.5])
      assert.equal(validLimits({...defaultLimits, [key]:value}), value===low || value===high);
  }
});

test('review history discloses selected-context mode without exposing pinned content', async () => {
  const { StageInputs } = await import('../src/components/StageRecovery.tsx');
  const audit = { at: '2026-12-16', blocks: [], rules: [], upstream: [], explicit_inputs: true };
  const render = x => renderToString(React.createElement(StageInputs, { stage: {input_audit:x} }));
  assert.match(render(audit), /未自动附加常驻记忆或项目配置/);
  assert.doesNotMatch(render({...audit,explicit_inputs:false}), /未自动附加常驻记忆或项目配置/);
});
test('offline inference is explicit and limited to local model cards', async () => {
  const {isolatedModel, defaultLimits} = await import('../src/components/LimitsDialog.tsx');
  assert.equal(isolatedModel('local','gguf/stories:15m'), true);
  assert.equal(isolatedModel('codex','gguf/stories:15m'), false);
  assert.equal(isolatedModel('local','deepseek-r1:7b'), false);
  assert.equal(defaultLimits.process_isolation, false);
});
after(() => console.log('workbench-contract-suite-complete'));

test('memory canvas indexes saved folders without changing order, folding or cycle behavior', async () => {
  const { frameInfo, chain, initialLayout } = await import('../src/components/MemoryFrames.tsx');
  const entries = Array.from({length: 240}, (_,i) => ({ id: 'entry-'+i }));
  const nodes = initialLayout(entries,'Sample');
  assert.deepEqual(nodes.slice(2).map(n => n.data.entry),entries);
  nodes[1].data.folded = true;
  nodes.push({id:'a',parentId:'b',data:{}}, {id:'b',parentId:'a',data:{folded:true}},
    {id:'orphan',parentId:'missing',data:{}}, {id:'self',parentId:'self',data:{}});
  const info = frameInfo(nodes);
  for (const n of nodes) {
    const path = chain(n,nodes);
    assert.deepEqual(info.get(n),{depth:path.length,folded:path.some(p=>p.data.folded)});
  }
});

const {appendEvents,appendOutput,historyItem,streamBuffer}=await import('../src/streamUpdates.ts');

test('batched output preserves stream order, attempts, summaries and original references', () => {
  const stage={stage_id:'s',attempt:2,output:'A',stderr:''};
  const run={run_id:'r',stages:[stage,{stage_id:'other'}]};
  const snapshot={run_id:'x',summary:true,stages:[{stage_id:'s'}]};
  const rows=[run,snapshot];
  const e={type:'run_chunk',run_id:'r',stage_id:'s',attempt:2,stream:'stdout',text:'B'};
  const ignored=[{...e,run_id:'x',attempt:1},{...e,attempt:1},{...e,stream:'thinking'},{...e,type:'terminal_chunk'}];
  assert.equal(appendOutput(rows,ignored),rows);
  const next=appendOutput(rows,[e,...ignored,{...e,stream:'stderr',text:'err'},{...e,text:'春'}]);
  assert.equal(next[1],snapshot);
  assert.equal(next[0].stages[1],run.stages[1]);
  assert.deepEqual(next[0].stages[0],{...stage,output:'AB春',stderr:'err'});
  assert.equal(stage.output,'A');
  assert.equal(stage.stderr,'');
});

test('live history omits snapshots and retains the last 1500 events in order', () => {
  const value={run_id:'a',state:'running',stages:[{output:'details'}]};
  const item=historyItem({id:7,type:'run_updated',run:value});
  assert.deepEqual(item.run,{run_id:'a',state:'running'});
  assert.equal(value.stages[0].output,'details');
  const rows=Array.from({length:1600},(_,i)=>({id:i}));
  const next=appendEvents(rows.slice(0,1480),rows.slice(1480));
  assert.deepEqual(next,rows.slice(100));
  assert.deepEqual(appendEvents([],rows),next);
});

test('buffer emits first chunk, batches, flushes at boundaries and cancels stale project data', () => {
  const calls=[], timers=new Map();
  const original=globalThis.window;
  let timer=0;
  globalThis.window={...original,setTimeout(fn){timers.set(++timer,fn);return timer},clearTimeout(i){timers.delete(i)}};
  try {
    const buffer=streamBuffer(events=>calls.push(events));
    buffer.push({id:1});
    assert.equal(calls[0][0].id,1);
    buffer.push({id:2}); buffer.push({id:3});
    assert.equal(timers.size,1);
    timers.values().next().value();
    assert.deepEqual(calls[1].map(x=>x.id),[2,3]);
    buffer.push({id:4}); buffer.flush(); assert.equal(timers.size,0);
    buffer.push({id:5}); buffer.clear(); buffer.flush();
    assert.equal(calls.length,3);
    assert.equal(timers.size,0);
    for(let i=0;i<128;i++)buffer.push({id:i+6});
    assert.equal(calls[3].length,128);
    buffer.push({id:134,text:'x'.repeat(65536)});
    assert.equal(calls[4][0].id,134);
    assert.equal(timers.size,0);
  } finally { globalThis.window=original; }
});

test('compact manifest paths round trip and legacy desktop rows are still accepted', async () => {
  const {expandIndex} = await import('../src/components/ProjectResources.tsx');
  const roots = [{prefix:'project/skills/', suffix:'/SKILL.md', scope:'项目', source:'.agents'}];
  const rows = expandIndex({roots,skills:[{root:0,name:'例子'}]});
  assert.equal(rows[0].path,'project/skills/例子/SKILL.md');
  assert.equal(expandIndex({skills:rows}),rows);
});

test('background read drops timers, cancels late results and resumes once', async () => {
  const {pollWhileVisible} = await import('../src/pollWhileVisible.ts');
  const oldDoc = globalThis.document, oldWin = globalThis.window;
  const doc = new EventTarget(), jobs = new Map(), signals = [], errors = [];
  let id = 0, finish;
  doc.hidden = false;
  globalThis.document = doc;
  globalThis.window = {
    setTimeout(fn,ms) {jobs.set(++id,{fn,ms}); return id;},
    clearTimeout(key) {jobs.delete(key);},
  };
  const change = hidden => {doc.hidden=hidden;doc.dispatchEvent(new Event('visibilitychange'));};
  const stop = pollWhileVisible(async signal => {
    signals.push(signal);
    if (signals.length===1) await new Promise(resolve=>{finish=resolve;});
    return 60000;
  },e=>errors.push(e),60000,750);
  try {
    assert.equal(jobs.get(1).ms,750);
    change(true);
    assert.equal(jobs.size,0);
    change(false);
    change(true);
    assert.ok(signals[0].aborted);
    finish();
    await Promise.resolve(); await Promise.resolve();
    assert.equal(jobs.size,0);
    change(false);
    await Promise.resolve();
    assert.equal(signals.length,2);
    assert.equal(jobs.size,1);
    assert.equal([...jobs.values()][0].ms,60000);
    stop(); change(true); change(false);
    assert.equal(jobs.size,0);
    assert.equal(signals.length,2);
    assert.deepEqual(errors,[]);
  } finally { stop(); globalThis.document=oldDoc;globalThis.window=oldWin; }
});

test('hidden streaming still flushes ordered data with bounded memory', () => {
  const prevDoc=globalThis.document, prevWindow=globalThis.window, batches=[];
  let delay;
  globalThis.document={hidden:true};
  globalThis.window={setTimeout(fn,ms){delay=ms;return 7},clearTimeout(){}};
  try {
    const buffer=streamBuffer(group=>batches.push(group));
    buffer.push({id:0}); buffer.push({id:1});
    assert.ok(delay>40 && delay<=250);
    for(let id=2;id<=128;id++) buffer.push({id});
    assert.equal(batches[1].length,128);
    buffer.push({id:129}); buffer.flush();
    globalThis.document.hidden=false;
    buffer.push({id:130});
    assert.ok(delay<=40);
    buffer.flush();
    assert.deepEqual(batches.flat().map(x=>x.id),Array.from({length:131},(_,i)=>i));
  } finally {globalThis.window=prevWindow;globalThis.document=prevDoc;}
});

test('memory filters use whole-project counts and retain an empty selected history stage',async()=>{
  const {default:Filters,memoryStages}=await import('../src/components/MemoryFilters.tsx');
  const counts={active:3,candidate:5,needs_review:2,superseded:0,discarded:1,total:11};
  const stages=memoryStages(counts);
  assert.equal(stages.find(r=>r.id==='candidate').count,7);
  assert.equal(stages.find(r=>r.id==='all').count,11);
  const render=(stage,query='')=>renderToString(React.createElement(Filters,{counts,stage,query,select:()=>{},search:()=>{}}));
  assert.match(render('needs_review'),/aria-pressed="true" data-stage="needs_review"/);
  assert.doesNotMatch(render('active'),/data-stage="superseded"/);
  assert.match(render('superseded'),/data-stage="superseded"/);
  const filtered=render('active','sample');
  assert.match(filtered,/清除搜索/);
  assert.doesNotMatch(filtered,/<span>11<\/span>/);
});

test('resource tiers scale visible layer rows and preserve safe defaults',async()=>{
  const {applyResourcePolicy,resourcePolicy}=await import('../src/resourcePolicy.ts');
  const {default:MemoryLayers}=await import('../src/components/MemoryLayers.tsx');
  const rows=Array.from({length:90},(_,i)=>({id:String(i),data:{label:'row'+i}}));
  const info=new Map(rows.map(node=>[node,{depth:0,folded:false}]));
  try {
    for (const [profile, multiplier, shown] of [['balanced',1,90],['economy',2,31],
           ['constrained',4,27],['invalid',4,27],['balanced',1,90]]) {
      applyResourcePolicy({profile});
      assert.equal(resourcePolicy().multiplier,multiplier);
      const html=renderToString(React.createElement(MemoryLayers,{rows,info}));
      assert.equal((html.match(/data-index=/g)||[]).length,shown);
    }
  } finally {applyResourcePolicy({profile:'balanced'});}
});

test('paged answers expose section controls only when more text exists',async()=>{
  const {DialogueAnswer}=await import('../src/components/DialogueHistory.tsx');
  const render=(more,status='completed')=>renderToString(React.createElement(DialogueAnswer,{
    turn:{id:'turn',question:'question',answer:'segment',answer_more:more,answer_offset:7,status},
    source:'fixture',active:true,url:'/workspace/task-dialogue?project=temp'}));
  assert.match(render(true),/下一段/);
  assert.match(render(true),/保存到知识库/);
  assert.doesNotMatch(render(false),/下一段/);
  assert.doesNotMatch(render(true,'pending'),/保存到知识库/);
});
