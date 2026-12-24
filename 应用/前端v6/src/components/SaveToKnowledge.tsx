import { useRef, useState } from 'react';
import { request } from '../api/client';
import { uiText } from '../i18n';

export default function SaveToKnowledge({title, text, source}: {title: string; text: string; source: string}) {
  const [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const selection = useRef('');
  function capture() {
    const selected = window.getSelection()?.toString().trim() || '';
    selection.current = selected && text.includes(selected) ? selected : '';
  }
  async function save() {
    setBusy(true);
    try {
      await request('/knowledge/save', {title, text: selection.current || text, source});
      setMessage('已保存到本地知识库');
    } catch (e) { setMessage(String(e)); }
    finally { setBusy(false); }
  }
  return <span><button type="button" disabled={busy || !text.trim()} onMouseDown={capture} onClick={() => void save()}>{uiText('保存到知识库')}</button> <small role="status">{uiText(message)}</small></span>;
}

