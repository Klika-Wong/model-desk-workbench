import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { uiError, uiLocale } from '../i18n';

const clients = ['codex', 'workbuddy', 'antigravity'];
type Status = { state: 'off' | 'active' | 'archived'; revision: string;
  preview?: {state: string; items: Array<{question: string; answer: string}>}
};
type Props = { project: string; task: string; host: string };

function Access({ project, task, host, client }: Props & { client: string }) {
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const en = uiLocale() === 'en';
  const path = '/history/continuation';
  const scope = {project, task_id: task, source: host, client};
  useEffect(() => {
    const controller = new AbortController();
    request<Status>(path, {...scope, action: 'status'}, controller.signal)
      .then(r => { if (!controller.signal.aborted) setStatus(r); })
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [project, task, host, client]);
  async function change(action: string) {
    if (busy) return;
    setStatus(s => s && {...s, preview: undefined});
    setError('');
    setBusy(true);
    try {
      setStatus(await request<Status>(path, {...scope, action, revision: status?.revision}));
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }
  const button = (action: string, label: string) =>
    <button type="button" disabled={busy} onClick={() => void change(action)}>{label}</button>;
  return <div className="row">
    <strong>{client}</strong>
    {status?.state === 'off' && button('share', en ? 'Share with this client' : '向此客户端共享')}
    {status?.state === 'active' && <><span role="status">{en ? 'Shared' : '共享中'}</span>
      {button('preview', en ? 'Preview latest' : '预览最新问答')}
      {button('archive', en ? 'Archive' : '归档接续')}</>}
    {status?.state === 'archived' && <><span role="status">{en ? 'Archived' : '已归档'}</span>
      {button('restore', en ? 'Restore sharing' : '恢复共享')}</>}
    {status && status.state !== 'off' && button('revoke', en ? 'Revoke' : '撤销共享')}
    {status?.preview && <div role="status" style={{overflowWrap: 'anywhere', maxHeight: '12rem', overflow: 'auto', whiteSpace: 'pre-wrap'}}>
      {status.preview.items.length ? status.preview.items.map((item, i) =>
        <div key={i}><p>{item.question}</p><p>{item.answer}</p></div>)
        : status.preview.state === 'withheld'
        ? (en ? 'Latest turn withheld. Please verify.' : '最新一轮因隐私保护未共享，请核对。')
        : (en ? 'Verify the latest turn before retrying.' : '最新一轮待核对，请勿自动重试。')}
    </div>}
    {error && <><span role="alert">{uiError(error)}</span>{button('status', en ? 'Refresh' : '刷新')}</>}
  </div>;
}

export default function Continuation(props: Props) {
  const en = uiLocale() === 'en';
  const [open, setOpen] = useState(false);
  if (!clients.includes(props.host)) return null;
  return <details onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{en ? 'Continue in another client' : '跨客户端接续'}</summary>
    <p className="muted">{en
      ? 'Share the latest question and reply in this task’s current session, including future turns. Archive pauses access here. Native chats are unchanged. The receiving client needs the read-only MCP.'
      : '共享此任务当前会话的最新问答，包含后续轮次。归档只暂停接续，不改原生聊天。接收端需配置只读 MCP。'}</p>
    {open && clients.filter(c => c !== props.host).map(client =>
      <Access key={client} {...props} client={client}/>)}
  </details>;
}
