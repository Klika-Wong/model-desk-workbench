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
