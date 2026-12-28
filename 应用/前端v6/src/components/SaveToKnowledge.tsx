import { useEffect, useRef, useState } from 'react';
import { request } from '../api/client';
import { uiText } from '../i18n';

export default function SaveToKnowledge({title, text, source, loadText}: {
  title: string; text: string; source: string; loadText?: (signal: AbortSignal) => Promise<string>;
}) {
  const [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const selection = useRef('');
  const loading = useRef<AbortController | null>(null);
  useEffect(() => () => loading.current?.abort(), []);
  function capture() {
    const selected = window.getSelection()?.toString().trim() || '';
    selection.current = selected && text.includes(selected) ? selected : '';
  }
  async function save() {
    if (loading.current) return;
    const ctrl = loading.current = new AbortController();
    setBusy(true); setMessage('');
    try {
      const selected = selection.current;
      selection.current = '';
      const body = selected || (loadText ? await loadText(ctrl.signal) : text);
      if (ctrl.signal.aborted) return;
      await request('/knowledge/save', {title, text: body, source});
      setMessage('已保存到本地知识库');
    } catch (e) { if (!ctrl.signal.aborted) setMessage(String(e)); }
    finally { loading.current = null; setBusy(false); }
  }
  return <span><button type="button" disabled={busy || (!loadText && !text.trim())} onMouseDown={capture} onClick={() => void save()}>{uiText('保存到知识库')}</button> <small role="status">{uiText(message)}</small></span>;
}

