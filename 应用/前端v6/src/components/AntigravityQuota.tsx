import { uiText, uiLocale } from '../i18n';
import { useEffect, useState } from 'react';
import HostQuotas from './HostQuotas';
import { RefreshCw } from 'lucide-react';
import { request } from '../api/client';

type Group = { name: string; '5h': number | null; weekly: number | null };
type Quota = { source?: 'desktop' | 'cli' | null; groups: Group[]; refreshed_at: string | null; error: string | null };

function Remaining({ value }: { value: number | null }) {
  if (value == null) return <span className="muted">{uiText("未提供")}</span>;
  return <span className="quota-reading"><meter aria-label={uiText("剩余额度")} min={0} max={100} value={value}/>
    <span>{value}%</span></span>;
}

export default function AntigravityQuota() {
  const [quota, setQuota] = useState<Quota | null>(null);
  const [lastSuccess, setLastSuccess] = useState('');
  const [busy, setBusy] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    async function refresh() {
      if (pending) return;
      pending = true;
      setBusy(true);
      try {
        const next = await request<Quota>('/usage/antigravity-quota', undefined, controller.signal);
        if (!controller.signal.aborted) {
          setQuota(next);
          if (next.refreshed_at) setLastSuccess(next.refreshed_at);
        }
      } catch {
        if (!controller.signal.aborted) setQuota({ groups: [], refreshed_at: null, error: '额度服务未连接，请重试。' });
      } finally {
        pending = false;
        if (!controller.signal.aborted) setBusy(false);
      }
    }
    void refresh();
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, 60000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [revision]);
  return <section className="account-quota" aria-labelledby="account-quota-title">
    <header><h2 id="account-quota-title">{uiText("客户端账号额度")}</h2>
      <div><small className="muted">{quota?.source === 'cli' ? uiText('CLI 账号 · ') : quota?.source === 'desktop' ? uiText('桌面账号 · ') : ''}{uiText("最后刷新")}{lastSuccess ? new Date(lastSuccess).toLocaleString(uiLocale(), { hour12: false }) : '—'}</small>
      <button type="button" disabled={busy} onClick={() => setRevision(n => n + 1)} aria-label={uiText("刷新额度")}>
        <RefreshCw size={14} className={busy ? 'spin' : ''}/>{uiText("刷新")}</button></div>
    </header>
    <h3>Antigravity</h3>
    {quota?.groups.length ? <table className="native-table"><thead><tr><th scope="col">{uiText("模型组")}</th><th scope="col">{uiText("五小时剩余")}</th><th scope="col">{uiText("每周剩余")}</th></tr></thead>
      <tbody>{quota.groups.map(group => <tr key={group.name}><th scope="row">{group.name}</th>
        <td><Remaining value={group['5h']}/></td><td><Remaining value={group.weekly}/></td></tr>)}</tbody></table>
      : <p className="muted small" role="status">{quota?.error || uiText('正在读取桌面账号额度…')}</p>}
    <HostQuotas revision={revision}/>
  </section>;
}
