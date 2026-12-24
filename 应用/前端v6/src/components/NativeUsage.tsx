import { pollWhileVisible } from '../pollWhileVisible';
import { uiError, uiText, uiLocale } from '../i18n';
import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { number, request } from '../api/client';
import { refreshUsage, validateReport, type Report } from '../api/nativeUsage';
import { useWorkbench } from '../store';

type Tokens = { input: number; output: number; reasoning: number; cache: { read: number; write: number } };
type Snapshot = { observed_at: string; usage_status: string; limits_status: string; scope: string; errors: string[];
  limits: { go?: Record<string, { percent: number; resetsAt: number; limited: boolean }>; budgets: { id: string; limit: number; spent: number; resetsAt: number }[] } | null;
  stats?: { sessions: number; steps: number; tokens: Tokens; models: { model: { providerID: string; id: string; variant?: string }; steps: number; tokens: Tokens }[] } | null;
  sessions: { id: string; tokens: Tokens; cost: number }[]; truncated?: boolean;
};
export function collectionNote(note: string) {
  if (uiLocale() !== 'en') return note;
  const translated = uiText(note);
  if (translated !== note) return translated;
  return note.split('；').map(part => {
    const sessions = /^匹配 (\d+) (?:份会话记录|个会话)((?:，\d+ 份待重读|，跳过 \d+ 个未关联任务的多目录会话|，\d+ 份日志待重读)*)$/.exec(part);
    if (sessions) return 'Sessions matched: ' + sessions[1] + sessions[2]
      .replace(/，(\d+) 份(?:日志)?待重读/g, ', pending reread: $1')
      .replace(/，跳过 (\d+) 个未关联任务的多目录会话/g, ', multi-directory sessions without a linked task skipped: $1');
    const failure = /^读取失败（([\w.]+)）$/.exec(part);
    if (failure) return 'Read failed (' + failure[1] + ')';
    const extra = /^另有 (\d+) 份$/.exec(part);
    if (extra) return 'Additional records: ' + extra[1];
    const warning = /^(.*)：((?:已跳过 \d+ 个坏行（首个在第 \d+ 行）|第 \d+ 行未结束，等待追加)(?:，第 \d+ 行未结束，等待追加)?)$/.exec(part);
    if (warning) return warning[1] + ': ' + warning[2]
      .replace(/已跳过 (\d+) 个坏行（首个在第 (\d+) 行）/, 'Malformed lines skipped: $1 (first at line $2)')
      .replace(/第 (\d+) 行未结束，等待追加/, 'Line $1 is incomplete, waiting for more data').replace('，', ', ');
    return uiText(part);
  }).join('; ');
}

export default function NativeUsage() {
  const { act, connected, data } = useWorkbench();
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null), [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [readState, setReadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [readError, setReadError] = useState('');
  const [readRevision, retryRead] = useState(0);
  const project = data?.active_project.path || '';
  const active = useRef(true);
  const sync = useCallback(async () => {
    if (!project) return;
    setBusy(true);
    try { await act(() => refreshUsage(project)); }
    finally { if (active.current) setBusy(false); }
  }, [act, project]);
  useEffect(() => {
    const controller = new AbortController();
    let updated = false;
    setReadState('loading');
    const receive = (event: Event) => {
      const detail = (event as CustomEvent<{ project: string; report: Report & { opencode: Snapshot | null } }>).detail;
      if (detail.project !== project) return;
      updated = true;
      setReport(detail.report);
      setSnapshot(detail.report.opencode);
      setReadState('ready');
    };
    window.addEventListener('native-usage-updated', receive);
    void request<{ opencode: Snapshot | null; report: Report | null }>('/usage/native', undefined, controller.signal).then(r => {
      if (updated || controller.signal.aborted) return;
      if (r.report !== null) validateReport(r.report);
      setSnapshot(r.opencode);
      setReport(r.report);
      setReadState('ready');
    }).catch(error => {
      if (updated || controller.signal.aborted) return;
      setReadError(error instanceof Error ? error.message : String(error));
      setReadState('error');
    });
    return () => {
      controller.abort();
      window.removeEventListener('native-usage-updated', receive);
    };
  }, [project, readRevision]);
  useEffect(() => {
    active.current = true;
    // Collection is a write. A hidden window drops its timer, never an accepted collection.
    const stop = connected ? pollWhileVisible(async () => {
      await sync();
      return 60000;
    }, () => {}, 60000) : undefined;
    return () => { active.current = false; stop?.(); };
  }, [connected, project, sync]);
  const totals = snapshot?.stats?.tokens || (snapshot?.usage_status === 'available' ? snapshot.sessions.reduce((sum, s) => ({
    input: sum.input + s.tokens.input, output: sum.output + s.tokens.output, reasoning: sum.reasoning + s.tokens.reasoning,
    cache: { read: sum.cache.read + s.tokens.cache.read, write: sum.cache.write + s.tokens.cache.write }
  }), { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } }) : null);
  return <section className="native-usage">
    <div className="section-heading"><div><h2>{uiText("原生用量采集")}</h2><p className="muted small">{uiText("项目 ·")}{data?.active_project.name}{uiText(" · 打开本页时每 60 秒刷新")}</p></div>
      <button disabled={busy} onClick={() => void sync()}><RefreshCw size={14} className={busy ? 'spin' : ''}/>{busy ? uiText('同步中…') : uiText('同步记录')}</button></div>
    {readState === 'loading' && <p role="status">{uiText('正在读取本机用量…')}</p>}
    {readState === 'error' && <div role="alert"><p>{uiText('读取失败')} · {uiError(readError)}</p>
      <button onClick={() => retryRead(value => value + 1)}>{uiText('重新读取')}</button></div>}
    {readState === 'ready' && <>
    {report && <table className="native-table"><thead><tr><th>{uiText("客户端")}</th><th>{uiText("项目输入 Token")}</th><th>{uiText("项目输出 Token")}</th><th>{uiText("本次读取")}</th></tr></thead><tbody>{report.sources.map(row => <tr key={row.name}><td>{row.name}</td>{(row.name === 'OpenCode' ? totals == null : row.input_tokens == null && row.output_tokens == null) ? <td colSpan={2}>{uiText("暂无计量")}</td> : <><td>{number(row.name === 'OpenCode' ? totals?.input : row.input_tokens)}</td><td>{number(row.name === 'OpenCode' ? totals?.output : row.output_tokens)}</td></>}<td>{row.imported != null && (uiText("新增 ") + (row.imported) + uiText(" 条 · "))}{collectionNote(row.note)}</td></tr>)}</tbody></table>}
    <section className="native-breakdown"><h3>{uiText("OpenCode 项目会话")}</h3>{!totals && snapshot?.usage_status !== 'available' ? <p className="muted">{uiText("尚无 OpenCode 会话计量。")}</p> : <div className="native-counters">
      <div><span>{uiText("输入 Token")}</span><strong>{number(totals?.input)}</strong></div>
      <div><span>{uiText("输出 Token")}</span><strong>{number(totals?.output)}</strong></div>
      <div><span>{uiText("缓存读取")}</span><strong>{number(totals?.cache.read)}</strong></div>
      <div><span>{uiText("会话数")}</span><strong>{snapshot?.usage_status === 'available' ? number(snapshot.stats?.sessions ?? snapshot.sessions.length) : uiText('未知')}</strong></div>
    </div>}
    <p className="small muted">{snapshot?.scope === 'git_project' ? uiText('口径：当前 Git 项目的原生汇总，包含同项目的其他目录。') : uiText('口径：当前工作目录的原生会话累计。')}
      {' '}{uiText("与工作台调用台账可能重叠，不相加。")}{snapshot?.truncated && uiText('会话列表已达上限。')}</p>
    {snapshot?.stats?.models?.length ? <details><summary>{uiText("按型号查看原生记录")}</summary><table className="native-table"><thead><tr><th>{uiText("型号 / 强度")}</th><th>{uiText("步骤")}</th><th>{uiText("输入")}</th><th>{uiText("输出")}</th><th>{uiText("推理")}</th></tr></thead><tbody>{snapshot.stats.models.map((m, i) => <tr key={i}><td>{m.model.providerID}/{m.model.id} {m.model.variant}</td><td>{number(m.steps)}</td><td>{number(m.tokens.input)}</td><td>{number(m.tokens.output)}</td><td>{number(m.tokens.reasoning)}</td></tr>)}</tbody></table></details> : null}
    <div className="quota-line"><strong>{uiText("OpenCode 账号订阅额度")}</strong>{!snapshot?.limits ? <span className="muted">{snapshot?.limits_status === 'not_reported' ? uiText('原生接口未返回额度；Go / Console 未登录或此账户不适用。') : uiText('暂无可用额度快照。')}{uiText("第三方订阅余额不能从 Token 推算。")}</span> :
      <div>{Object.entries(snapshot.limits.go || {}).map(([name, meter]) => <p key={name}>{name}{uiText("：已用")}{meter.percent}{uiText("% · 重置")}{new Date(meter.resetsAt).toLocaleString(uiLocale())}</p>)}{snapshot.limits.budgets.map(b => <p key={b.id}>{uiText("预算 $")}{b.spent} / ${b.limit}{uiText(" · 重置")}{new Date(b.resetsAt).toLocaleString(uiLocale())}</p>)}</div>}</div>
    {snapshot?.errors.map(e => <p key={e} className="danger small">{e}</p>)}
    <small className="muted">{uiText("最近观测：")}{snapshot ? new Date(snapshot.observed_at).toLocaleString(uiLocale()) : uiText('尚未同步')}</small>
    </section>
    </>}
  </section>;
}
