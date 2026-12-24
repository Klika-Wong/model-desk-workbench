import { uiText, uiLocale } from '../i18n';
import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { ConfigSelect } from './Composer';
import type { Config, PoolEntry, EvidenceFailure, Run, Stage } from '../types/v6';
import { Badge } from './ui';

export function StageInputs({ stage }: { stage: Stage }) {
  const audit = stage.input_audit;
  const pinned = audit?.shared_memory ?? [];
  return <details className="thinking"><summary>{uiText("本轮准备的资料与规则")}</summary>
    {audit ? <>{audit.explicit_inputs && <p>{uiText('本轮未自动附加常驻记忆或项目配置。')}</p>}<p>{new Date(audit.at).toLocaleString(uiLocale())} · {uiText("资料块")} {audit.blocks.length}
      {pinned.length > 0 && <> · {uiText("常驻记忆")} {pinned.length}</>}</p>
      {pinned.length > 0 && <ul>{pinned.map(entry =>
        <li key={entry.id}>{entry.title} <code>{entry.id}</code></li>)}</ul>}
      {audit.blocks.map(b => <p key={b.id}>{b.label || b.id} · {b.tier} · {b.chars}{uiText(" 字符")}<br/>
        <code>{[b.id,...b.source_ids].join(' ← ')}</code>
        {b.sha256 && <><br/>SHA-256 · <code>{b.sha256}</code></>}</p>)}
      {audit.upstream.length > 0 && <p>{uiText("上游交付：")}{audit.upstream.join('、')}</p>}
      {audit.rules.map(r => <details key={r.directory}><summary>{r.directory}{uiText(" · 生效规则")}</summary>{Object.entries(r.values).map(([key,value]) => <p key={key}>{uiText(key)} · {String(value)}<br/><small>{r.sources[key] === 'default' ? uiText('工作台默认值') : r.sources[key]}</small></p>)}</details>)}</> :
      <p>{uiText("此轮尚无资料快照。")}</p>}</details>;
}

function ReadFailure({failure}:{failure:EvidenceFailure}) {
  return <p className="small">{uiText("取证进程 PID")}{failure.process_id} · {failure.winerror!=null ? "WinError "+failure.winerror : "errno "+failure.errno}<br/><code>{failure.path}</code></p>;
}

export function StageHistory({ stage }: { stage: Stage }) {
  if (!stage.evidence_failure && !stage.attempt_history?.length && !stage.recovery_log?.length) return null;
  return <details className="thinking">
    <summary>{uiText("执行与恢复记录 · 当前第")}{stage.attempt || 1}{uiText(" 轮")}</summary>
    {stage.evidence_failure && <ReadFailure failure={stage.evidence_failure}/>}
    {stage.attempt_history?.map((old, i) => <details key={i}>
      <summary>{uiText("第")}{old.attempt || 1}{uiText(" 轮")}<Badge state={old.state}/></summary>
      <StageInputs stage={old}/>
      {old.verdict_notes && <p>{uiText("退回意见：")}{old.verdict_notes}</p>}
      {old.error && <p className="danger">{old.error}</p>}
      <pre>{old.output || uiText('无输出记录')}</pre>
      {old.stderr && <pre className="stderr">{old.stderr}</pre>}
    </details>)}
    {stage.recovery_log?.map((record, i) => <div key={i} className="small">
      {new Date(record.at).toLocaleString(uiLocale())} · {record.action === 'retry' ? uiText('重新执行') : uiText('恢复待验收')}：{record.notes}
      {record.call_id && <p>{uiText("调用 ID ·")}<code>{record.call_id}</code></p>}
      {Object.entries(record.artifacts || {}).map(([path,hash])=><p key={path}>{path} · SHA-256<br/><code>{hash}</code></p>)}
    </div>)}
  </details>;
}

export default function StageRecovery({ run, stage, busy, action, entries = [] }: { entries?: PoolEntry[];
  run: Run; stage: Stage; busy: boolean; action: (action: string, body: object) => Promise<void>;
}) {
  const [notes, setNotes] = useState(stage.verdict_notes || '');
  const [confirmed, setConfirmed] = useState('');
  const [override, setOverride] = useState<Config | null>(null);
  const canSwitch = entries.some(e => e.enabled && e.dispatch_allowed && !e.model.startsWith('gguf/')) && !run.execution_policy?.explicit_inputs && !run.execution_policy?.process_isolation;
  const choice = entries.find(e => e.host === override?.host && e.model === override?.model);
  const invalid = !!override && (!canSwitch || !choice?.enabled || !choice.dispatch_allowed || choice.model.startsWith('gguf/') || (choice.efforts?.length && !choice.efforts.includes(override.effort)));
  const pending = stage.unresolved_turn_id;
  const recoverable = ['failed', 'rejected', 'pending_recovery', 'cancelled'].includes(stage.state)
    || (run.state === 'cancelled' && stage.state === 'submitted');
  if (!recoverable) return null;
  if (run.worktree_closed) return <div className="error-inline">{uiText("隔离工作区已关闭，请新建任务。")}</div>;
  const dependencies = Array.isArray(stage.depends_on) ? stage.depends_on : stage.depends_on ? [stage.depends_on] : [];
  const upstreamReady = dependencies.every(id => run.stages.some(s => s.stage_id === id && s.state === 'accepted'));
  const recorded = new Set(stage.changed_files?.filter(file=>file.sha256).map(file=>file.path));
  const neverDispatched = stage.state === 'cancelled' && ['waiting', 'ready'].includes(stage.interrupted_from || '');
  const receipt = stage.dispatch_receipt;
  const reopened = stage.state === 'submitted' || stage.interrupted_from === 'reviewing';
  const confirmedHandoff = !!receipt?.handed_off && receipt.attempt === (stage.attempt || 1)
    && !!receipt.call_id && (!stage.call_id || receipt.call_id === stage.call_id)
    && !!receipt.before && stage.expected_artifacts.length > 0
    && stage.expected_artifacts.every(path => Object.prototype.hasOwnProperty.call(receipt.before, path));
  const canSubmit = !neverDispatched && stage.state !== 'rejected' && (reopened
    ? !!stage.call_id
    : confirmedHandoff && (stage.state !== 'failed' || stage.expected_artifacts.every(path => recorded.has(path))));
  const disabled = busy || !notes.trim() || !upstreamReady || run.stages.some(s => ['running', 'reviewing'].includes(s.state));
  const recover = (mode: string) => action('recover', { action: mode, notes: notes.trim(), expected_attempt: stage.attempt || 1,
    ...(mode === 'retry' && override && canSwitch ? {retry_config:override} : {}),
    ...(mode === 'retry' && pending && confirmed === pending ? { confirmed_turn_id: confirmed } : {}) });
  return <div className="acceptance stage-recovery">
    <strong><RefreshCw size={14}/> {stage.state === 'rejected' ? uiText('修正并重新提交') : uiText('恢复此阶段')}</strong>
    <p className="small muted">{canSubmit
      ? uiText('核对右侧变更与现有产物后，可恢复到待验收；需要继续修改时，填写要求并重新执行。')
      : uiText('在原工作区重新执行，保留历史输出和退回意见。')}</p>
    {stage.verdict_notes && <p className="small">{uiText("退回意见：")}{stage.verdict_notes}</p>}
    {!upstreamReady && <p className="small muted">{uiText("请先恢复并验收上游阶段。")}</p>}
    <textarea aria-label={uiText("重做或恢复说明")} rows={3} maxLength={32768} value={notes}
      placeholder={uiText("填写修正要求，或说明已核对的产物与结果…")}
      onChange={e => setNotes(e.target.value)}/>
    {canSwitch && <label><input type="checkbox" checked={!!override} disabled={busy} onChange={e => setOverride(e.target.checked ? {host:stage.host,model:stage.model,effort:stage.effort} : null)}/>{uiText('换模型重试')}</label>}
    {override && <><ConfigSelect value={override} onChange={setOverride}/>
      <small>{uiText(invalid ? '请选择可派发的非隔离型号。' : '将保留上一轮记录，并在原工作区重新执行当前阶段。')}</small></>}
    {pending && <label className="small"><input type="checkbox" checked={confirmed === pending} disabled={busy}
      onChange={e => setConfirmed(e.target.checked ? pending : '')}/>
      {uiText('我已核对 Codex 原生会话已结束，重新执行会发起新调用。')}</label>}
    <div className="row wrap">
      <button className="primary" disabled={!!invalid || disabled || (!!pending && confirmed !== pending)} onClick={() => void recover('retry')}><RefreshCw size={13}/>{uiText("重新执行此阶段")}</button>
      {canSubmit && <button disabled={disabled || !!override} onClick={() => void recover('submit')}>{uiText("恢复为待验收")}</button>}
    </div>
  </div>;
}
