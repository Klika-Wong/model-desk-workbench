import { test } from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import React from 'react';
import { renderToString } from 'react-dom/server';

// Transpile the production modules in memory; no test dependencies or generated files.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith('.') && context.parentURL?.includes('/src/')) {
      for (const ext of ['.ts', '.tsx']) {
        const url = new URL(specifier + ext, context.parentURL);
        if (existsSync(fileURLToPath(url))) return { url: url.href, shortCircuit: true };
      }
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (/\/src\/.*\.tsx?$/.test(url)) {
      return { format: 'module', shortCircuit: true, source: ts.transpileModule(readFileSync(fileURLToPath(url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText };
    }
    return nextLoad(url, context);
  },
});
globalThis.window = { innerHeight: 820 };
globalThis.localStorage = { getItem: () => null, setItem() {} };
const client = await import('../src/api/client.ts');

test('dynamic collection notes and API errors follow the current language', async () => {
  const {collectionNote} = await import('../src/components/NativeUsage.tsx');
  const {uiText,uiError} = await import('../src/i18n.ts');
  const previous = globalThis.document;
  try {
    const report = '匹配 2 份会话记录，1 份待重读；会话.jsonl：第 4 行未结束，等待追加';
    globalThis.document = {documentElement:{lang:'en'}};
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
test('display numbers and times follow the active UI language', () => {
  const previous = globalThis.document;
  try {
    const stamp = '2026-12-12T06:05:00Z';
    for (const lang of ['en', 'zh-CN']) {
      globalThis.document = { documentElement: { lang } };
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
  assert.ok(!html.includes('NaN'));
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
  client.resumeProjectWrites(false);
  globalThis.fetch = async () => Response.json({ ok: true });
  try {
    await assert.rejects(client.request('/memory/canvas', {}), /重新连接/);
    await client.request('/projects/select', { path: 'fixture' });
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
