import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { number, request } from '../api/client';
import { refreshUsage, type Report } from '../api/nativeUsage';
import { useWorkbench } from '../store';

type Tokens = { input: number; output: number; reasoning: number; cache: { read: number; write: number } };
type Snapshot = { observed_at: string; usage_status: string; limits_status: string; scope: string; errors: string[];
  limits: { go?: Record<string, { percent: number; resetsAt: number; limited: boolean }>; budgets: { id: string; limit: number; spent: number; resetsAt: number }[] } | null;
  stats?: { sessions: number; steps: number; tokens: Tokens; models: { model: { providerID: string; id: string; variant?: string }; steps: number; tokens: Tokens }[] } | null;
  sessions: { id: string; tokens: Tokens; cost: number }[]; truncated?: boolean;
};
export default function NativeUsage() {
  const { act, connected, data } = useWorkbench();
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null), [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const project = data?.active_project.path || '';
  const active = useRef(true);
  const sync = useCallback(async () => {
    if (!project) return;
    setBusy(true);
    try { await act(() => refreshUsage(project)); }
    finally { if (active.current) setBusy(false); }
  }, [act, project]);
  useEffect(() => {
    active.current = true;
    let valid = true, updated = false;
    const receive = (event: Event) => {
      const detail = (event as CustomEvent<{ project: string; report: Report & { opencode: Snapshot | null } }>).detail;
      if (detail.project === project) { updated = true; setReport(detail.report); setSnapshot(detail.report.opencode); }
    };
    window.addEventListener('native-usage-updated', receive);
    void request<{ opencode: Snapshot | null; report: Report | null }>('/usage/native').then(r => {
      if (valid && !updated) { setSnapshot(r.opencode); setReport(r.report); }
    }).catch(() => {});
    if (connected) void sync();
    const timer = window.setInterval(() => { if (connected && !document.hidden) void sync(); }, 60000);
    return () => { valid = false; active.current = false; window.clearInterval(timer); window.removeEventListener('native-usage-updated', receive); };
  }, [connected, project, sync]);
  const totals = snapshot?.stats?.tokens || (snapshot?.usage_status === 'available' ? snapshot.sessions.reduce((sum, s) => ({
    input: sum.input + s.tokens.input, output: sum.output + s.tokens.output, reasoning: sum.reasoning + s.tokens.reasoning,
    cache: { read: sum.cache.read + s.tokens.cache.read, write: sum.cache.write + s.tokens.cache.write }
  }), { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } }) : null);
  return <section className="native-usage">
    <div className="section-heading"><div><h2>本机原生用量</h2><p className="muted small">本地脚本同步，每 60 秒刷新；不调用模型。</p></div>
      <button disabled={busy} onClick={() => void sync()}><RefreshCw size={14} className={busy ? 'spin' : ''}/>{busy ? '同步中…' : '同步记录'}</button></div>
    {report && <table className="native-table"><thead><tr><th>客户端</th><th>项目输入 Token</th><th>项目输出 Token</th><th>本次读取</th></tr></thead><tbody>{report.sources.map(row => <tr key={row.name}><td>{row.name}</td>{(row.name === 'OpenCode' ? totals == null : row.input_tokens == null && row.output_tokens == null) ? <td colSpan={2}>暂无计量</td> : <><td>{number(row.name === 'OpenCode' ? totals?.input : row.input_tokens)}</td><td>{number(row.name === 'OpenCode' ? totals?.output : row.output_tokens)}</td></>}<td>{row.imported != null && `新增 ${row.imported} 条 · `}{row.note}</td></tr>)}</tbody></table>}
    <h3>OpenCode 会话与额度</h3>{!totals && snapshot?.usage_status !== 'available' ? <p className="muted">尚无 OpenCode 会话计量。</p> : <div className="native-counters">
      <div><span>输入 Token</span><strong>{number(totals?.input)}</strong></div>
      <div><span>输出 Token</span><strong>{number(totals?.output)}</strong></div>
      <div><span>缓存读取</span><strong>{number(totals?.cache.read)}</strong></div>
      <div><span>会话数</span><strong>{snapshot?.usage_status === 'available' ? number(snapshot.stats?.sessions ?? snapshot.sessions.length) : '未知'}</strong></div>
    </div>}
    <p className="small muted">{snapshot?.scope === 'git_project' ? '口径：当前 Git 项目的原生汇总，包含同项目的其他目录。' : '口径：当前工作目录的原生会话累计。'}
      {' '}与工作台调用台账可能重叠，不相加。{snapshot?.truncated && '会话列表已达上限。'}</p>
    {snapshot?.stats?.models?.length ? <details><summary>按型号查看原生记录</summary><table className="native-table"><thead><tr><th>型号 / 强度</th><th>步骤</th><th>输入</th><th>输出</th><th>推理</th></tr></thead><tbody>{snapshot.stats.models.map((m, i) => <tr key={i}><td>{m.model.providerID}/{m.model.id} {m.model.variant}</td><td>{number(m.steps)}</td><td>{number(m.tokens.input)}</td><td>{number(m.tokens.output)}</td><td>{number(m.tokens.reasoning)}</td></tr>)}</tbody></table></details> : null}
    <div className="quota-line"><strong>订阅额度</strong>{!snapshot?.limits ? <span className="muted">{snapshot?.limits_status === 'not_reported' ? '原生接口未返回额度；Go / Console 未登录或此账户不适用。' : '暂无可用额度快照。'}第三方订阅余额不能从 Token 推算。</span> :
      <div>{Object.entries(snapshot.limits.go || {}).map(([name, meter]) => <p key={name}>{name}：已用 {meter.percent}% · 重置 {new Date(meter.resetsAt).toLocaleString('zh-CN')}</p>)}{snapshot.limits.budgets.map(b => <p key={b.id}>预算 ${b.spent} / ${b.limit} · 重置 {new Date(b.resetsAt).toLocaleString('zh-CN')}</p>)}</div>}</div>
    {snapshot?.errors.map(e => <p key={e} className="danger small">{e}</p>)}
    <small className="muted">最近观测：{snapshot ? new Date(snapshot.observed_at).toLocaleString('zh-CN') : '尚未同步'}</small>
  </section>;
}
