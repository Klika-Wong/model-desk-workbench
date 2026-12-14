import { pollWhileVisible } from '../pollWhileVisible';
import { useWorkbench } from '../store';
import { useEffect, useState } from 'react';
import { BellRing } from 'lucide-react';
import { request } from '../api/client';
import { uiError, uiText } from '../i18n';

type Pending = { receipt?: string; workdir?: string; project: string; session: string; id: string | number; title: string; detail: string;
  options: { id: string; name: string; kind?: string }[] };
const keyOf = (p: Pending) => JSON.stringify([p.project, p.session, p.id]);

export default function PendingPermissions() {
  const [items, setItems] = useState<Pending[]>([]);
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { connected, switching, snapshotUnavailable } = useWorkbench();
  const [pollError, setPollError] = useState('');
  useEffect(() => {
    if (!connected || switching || snapshotUnavailable) return;
    return pollWhileVisible(async signal => {
      const next = await request<{items: Pending[]}>('/agy/pending', undefined, signal);
      if (signal.aborted) return;
      setPollError('');
      setItems(next.items || []);
      if (!next.items?.length) setExpanded(false);
      return 1800;
    }, e => setPollError(e.message), 1800);
  }, [connected, switching, snapshotUnavailable]);
  async function decide(p: Pending, choice: string | null) {
    setBusy(true); setError('');
    try {
      await request('/agy/pending', {receipt:p.receipt, project:p.project, workdir:p.workdir, session:p.session, id:p.id, choice, title:p.title, detail:p.detail});
      setItems(prev => prev.filter(item => keyOf(item) !== keyOf(p)));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  if (!items.length && !error && !pollError) return null;
  return <section className="pending-permissions" aria-label={uiText('待授权')}>
    {!!items.length && <><div className="permission-notice">
      <BellRing size={18} aria-hidden="true"/><strong role="status">{uiText('Antigravity 待授权')} · {items.length}</strong>
      <span className="truncate" title={items[0].project}>{items[0].project}</span>
      <button aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{uiText(expanded ? '收起请求' : '查看请求')}</button>
    </div>{expanded && <div className="pending-list scroll">{items.map(p => <article key={keyOf(p)}>
      <small>{p.project}{p.workdir && p.workdir !== p.project && <> · {uiText("执行目录")} {p.workdir}</>}</small><strong>{p.title}</strong>{p.detail && <pre>{p.detail}</pre>}
      <div className="row wrap">{p.options.map(o => <button key={o.id} disabled={busy}
        onClick={() => void decide(p,o.id)}>{uiText(o.kind === 'allow_once' ? '允许一次' : o.kind === 'reject_once' ? '拒绝一次' : o.name)}</button>)}
        {!p.options.some(o => o.kind === "reject_once") && <button disabled={busy} onClick={() => void decide(p,null)}>{uiText('取消此次操作')}</button>}</div>
    </article>)}</div>}</>}
    {pollError && <div role="alert">{uiText("待授权请求读取失败")} · {uiError(pollError)}</div>}
    {error && <div role="alert">{uiError(error)} <button onClick={() => setError('')}>{uiText('关闭')}</button></div>}
  </section>;
}
