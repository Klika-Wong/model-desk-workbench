import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readShadowReport, reportRows} from '../src/shadowReport.ts';

const example = execFileSync(process.env.WORKBENCH_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'), ['-B', '-c', 'from test_shadow_evaluation import example; print(example())'],
  {cwd: new URL('../../协作核心/', import.meta.url), encoding: 'utf8'});

test('Python to V6 keeps billed amounts and separate test budget', () => {
  const report = readShadowReport(example);
  assert.equal(report.mode, 'shadow');
  assert.deepEqual(reportRows(report, true)[0], ['Billed cost per accepted task', '5', '2']);
  assert.equal(report.evaluation.spent, '1');
  assert.equal(report.evaluation.budget, '2.5');
  assert.equal(reportRows(report, false).find(([key]) => key === '重试费用')[1], '6');
});

test('zero accepted and unknown price stay distinct', () => {
  const r = JSON.parse(example);
  Object.assign(r.before, {accepted: 0, per_accepted: null, failed_spend: '15'});
  Object.assign(r.after, {actual: null, per_accepted: null, hit_rate: null});
  r.eligible = r.checks.cost = false;
  const rows = reportRows(readShadowReport(JSON.stringify(r)), false);
  assert.deepEqual(rows[0].slice(1), ['不可计算', '未知']);
  assert.equal(rows.find(([key]) => key === '失败支出')[1], '15');
  assert.equal(rows.find(([key]) => key === '缓存命中率')[2], '未知');
});

test('raw, mixed, oversized and malformed files are rejected', () => {
  const r = JSON.parse(example);
  for (const diff of [{prompt: 'raw'}, {mode: 'live'}, {currency: 'credit'}, {policy: '__proto__'},
    {before: {...r.before, tasks: 0}}, {after: {...r.after, actual: 0}},
    {after: {...r.after, failures: {raw: 'private'}}}, {eligible: false}, {targets: null}]) {
    assert.throws(() => readShadowReport(JSON.stringify({...r, ...diff})));
  }
  assert.throws(() => readShadowReport(' '.repeat(65536) + example));
});

test('unsettled trial subtotal stays separate and blocks budget approval', () => {
  const pending = execFileSync(process.env.WORKBENCH_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'), ['-B', '-c',
    'from test_shadow_evaluation import *; print(export_report(compare_batch("split", *batch(), TARGETS, evaluation=[case("trial", status="pending", lane="evaluation")], budget=2)))'],
    {cwd: new URL('../../协作核心/', import.meta.url), encoding: 'utf8'});
  const report = readShadowReport(pending);
  assert.equal(report.eligible, false);
  assert.equal(report.checks.budget, false);
  assert.equal(report.evaluation.unsettled, 1);
  assert.equal(report.evaluation.spent, null);
  assert.equal(report.evaluation.known_billed, '1');
  report.eligible = report.checks.budget = true;
  assert.throws(() => readShadowReport(JSON.stringify(report)));
});

test('claims cannot override sample count or decimal trial spend', () => {
  for (const spent of ['999', '2.5000000000000000001']) {
    const r = JSON.parse(example);
    r.evaluation.spent = spent;
    assert.throws(() => readShadowReport(JSON.stringify(r)));
  }
  const r = JSON.parse(example);
  r.evaluation.spent = '02.500';
  assert.equal(readShadowReport(JSON.stringify(r)).checks.budget, true);
  for (const limit of [0, 1, r.before.tasks + 1]) {
    r.targets.min_tasks = limit;
    assert.throws(() => readShadowReport(JSON.stringify(r)));
  }
});
