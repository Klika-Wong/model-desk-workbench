import test from 'node:test';
import assert from 'node:assert/strict';
import '../public/creative/samples.js';

const {sample, page} = globalThis.CreativeSamples;
test('two independent 51-file exercises keep the adopted coat on page two', () => {
  for (const project of [0, 1]) {
    const data = sample(project);
    assert.equal(data.images.length, 51);
    const first = page(data.images, '', 1);
    assert.equal(first.rows.length, 50);
    assert.equal(first.rows[0].mark, '备选');
    assert.equal(first.rows[0].version, 3);
    const last = page(data.images, '', 2);
    assert.deepEqual(last.rows.map(row => [row.title, row.version, row.mark]), [['红外套', 2, '已采用']]);
    assert.equal(page(data.images, '已采用', 2).total, 2);
    assert.deepEqual(page(data.images, '红外套', 1).rows, last.rows);
    assert.deepEqual(page(data.images, '', 2), last);
    assert.equal(data.settings.filter(row => row.private).length, 1);
    assert.ok(data.settings.some(row => row.stage === 'candidate'));
    data.images[50].mark = '废弃';
    assert.equal(sample(project).images[50].mark, '已采用');
  }
});

import '../public/creative/preview.js';
const {eligible, session} = globalThis.CreativePreview;
const ids = preview => preview.describe().items.map(row => row.id);

test('normal mode selects the correct versions independently of pagination and file age', () => {
  const preview = session();
  preview.open(0, 'B', 'auto');
  assert.deepEqual(ids(preview), ['coat', 'scene', 'rule']);
  assert.equal(preview.choose('alternative', true), false);
  assert.equal(preview.choose('personal', true), false);
  preview.choose('scene', false);
  assert.deepEqual(ids(preview), ['coat', 'rule']);
  preview.clear();
  assert.deepEqual(ids(preview), []);
  preview.close();
  assert.equal(preview.describe(), null);
  preview.open(0, 'B', 'auto');
  assert.deepEqual(ids(preview), ['coat', 'scene', 'rule']);
});

test('explicit and unlinked choices start empty and never invent a task', () => {
  const preview = session();
  preview.open(0, 'B', 'explicit');
  assert.deepEqual(ids(preview), []);
  preview.open(1, 'B', 'auto', false);
  assert.equal(preview.describe().task, null);
  assert.equal(preview.describe().next, '');
  assert.deepEqual(ids(preview), []);
  preview.choose('rule', true);
  preview.setNext('为渡船列出六个分镜。');
  assert.deepEqual(ids(preview), ['rule']);
  assert.equal(preview.describe().task, null);
});

test('recipient, project, selection and closing invalidate late snapshots even on return', async () => {
  const preview = session();
  preview.open(0, 'B', 'auto');
  const response = Promise.resolve(preview.describe());
  preview.open(0, 'C', 'auto');
  assert.deepEqual(preview.describe().available, []);
  preview.open(0, 'B', 'auto');
  assert.equal(preview.current(await response), false);
  for (const change of [
    () => { preview.open(1, 'B', 'auto'); preview.open(0, 'B', 'auto'); },
    () => { preview.choose('rule', false); preview.choose('rule', true); },
    () => { preview.move('scene', -1); preview.move('scene', 1); },
    () => { preview.setNext(preview.describe().next); },
    () => preview.close(),
  ]) {
    const snapshot = preview.describe();
    assert.equal(preview.current(snapshot), true);
    change();
    assert.equal(preview.current(snapshot), false);
  }
});

test('same-name replacement, evidence changes, revocation and unknown grants exclude the row', () => {
  const data = sample(0);
  data.images[50].identity += '-replaced';
  data.images[1].share = [];
  data.settings[0].evidence = false;
  assert.deepEqual(eligible(data, 'B'), []);
  assert.deepEqual(eligible(sample(0), 'other'), []);
});

import {readFileSync} from 'node:fs';
const read = name => readFileSync(new URL('../public/creative/' + name, import.meta.url), 'utf8');
test('standalone exercise restricts loading and has no live integration or session persistence', () => {
  const html = read('index.html');
  assert.match(html, /default-src 'none'/);
  for (const [, name] of html.matchAll(/src="\.\/([^"]+)"/g)) {
    const source = read(name);
    assert.doesNotMatch(source, /fetch\(|XMLHttpRequest|WebSocket|localStorage|sessionStorage|indexedDB|clipboard|\.innerHTML|postMessage|sendBeacon|\/api\//);
    for (const [, id] of source.matchAll(/\$\('([^']+)'\)/g)) assert.ok(html.includes('id="' + id + '"'), id);
  }
});

import '../public/creative/description.js';
const {describe, validateStep} = globalThis.CreativeDescription;
test('18A reproduces the checked description and omits the cancelled image', () => {
  const preview = session();
  preview.open(0, 'B', 'auto');
  const both = preview.describe();
  assert.match(describe(preview, both), /场景定稿　灯塔/);
  preview.choose('scene', false);
  assert.throws(() => describe(preview, both));
  const expected = [
    '《潮汐来信》第三集',
    '服装定稿　红外套 · 第 2 版（仅文字说明，未附原图）',
    '已确认设定　灯塔只在日落后亮起。',
    '下一步　为夜景列出六个分镜。',
  ].join('\n\n');
  for (let i = 0; i < 2; i++) assert.equal(describe(preview, preview.describe()), expected);
  preview.move('rule', -1);
  const reordered = describe(preview, preview.describe());
  assert.ok(reordered.indexOf('已确认') < reordered.indexOf('红外套'));
  preview.clear();
  assert.throws(() => describe(preview, preview.describe()));
});

test('18A only accepts a current selection, never an injected row or title', () => {
  const preview = session();
  preview.open(1, 'B', 'explicit', false);
  preview.choose('scene', true);
  assert.throws(() => describe(preview, preview.describe()), /手填/);
  preview.setNext('画出船靠岸的前两个分镜。');
  const view = preview.describe();
  assert.match(describe(preview, view), /画出船靠岸/);
  view.items[0].title = '/private/example';
  assert.throws(() => describe(preview, view), /变更/);
  preview.open(1, 'C', 'auto');
  assert.throws(() => describe(preview, preview.describe()));
});

test('18A rejects risky and oversized fields without returning input or truncating', () => {
  assert.equal(validateStep('夜'.repeat(120)).length, 120);
  for (const value of ['夜'.repeat(121), '命 令', '调用工具', '<script>', 'https://example.invalid',
    '口令', '第123456帧', '/Users/sample', 'D:\\file', 'sk-test', 'a@b.invalid', '画\n图', '画\u202e图']) {
    assert.throws(() => validateStep(value), e => !e.message.includes(value));
  }
});

test('missing grants and snapshots from a previous exercise are never accepted', () => {
  const first = session(), restarted = session();
  for (const instance of [first, restarted]) instance.open(0, 'B', 'auto');
  assert.equal(restarted.current(first.describe()), false);
  const data = sample(0);
  delete data.images[50].share;
  assert.deepEqual(eligible(data, 'B').map(row => row.id), ['scene', 'rule']);
});

test('18A preserves supplementary Han in the preview and counts code points', () => {
  const preview = session();
  preview.open(0, 'B', 'auto');
  const step = '为𠮷野列出分镜。';
  preview.setNext(step);
  assert.ok(describe(preview, preview.describe()).endsWith('下一步　' + step));
  for (const value of ['𠮷'.repeat(120), '〇㐀龥𠀀\u{33479}']) {
    assert.equal(validateStep(value), value);
  }
  for (const value of ['𠮷'.repeat(121), '\u{3347a}', '\u{2b81e}', '𠮷\n', '𠮷🌅', '𠮷调 用工具']) {
    assert.throws(() => validateStep(value));
  }
});
