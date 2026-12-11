import { useEffect, useRef, useState } from 'react';
import { request } from '../api/client';
import { uiText } from '../i18n';

type Mode = 'off' | 'auto' | 'manual';
type Host = {
  id: string;
  label: string;
  sources: { id: string; label: string }[];
  mode: Mode;
  source: string;
};
type Bindings = { hosts: Host[] };

const endpoint = '/network/harness-keys';
const modes: Record<Mode, string> = {
  off: '沿用客户端认证',
  auto: '使用已有密钥来源',
  manual: '手动绑定 API Key',
};

export default function HarnessKeys() {
  const [bindings, setBindings] = useState<Bindings>();
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoadFailed(false);
    request<Bindings>(endpoint, undefined, controller.signal).then(setBindings).catch(() => {
      if (!controller.signal.aborted) setLoadFailed(true);
    });
    return () => controller.abort();
  }, [attempt]);
  const host = bindings?.hosts.find(item => item.id === selected) || bindings?.hosts[0];
  return <section className="stack harness-keys" aria-labelledby="harness-keys-title">
    <h2 id="harness-keys-title">{uiText('客户端 API Key')}</h2>
    <p>{uiText('仅对工作台新启动的受支持客户端生效。密钥按客户端绑定，系统环境变量保持原样。使用 API Key 可能按供应商规则按量计费。')}</p>
    {loadFailed ? <div role="alert">{uiText('无法读取密钥设置。')} <button onClick={() => setAttempt(n => n + 1)}>{uiText('重试')}</button></div>
      : !bindings ? <p role="status">{uiText('正在读取…')}</p>
      : !host ? <p role="status">{uiText('暂无支持绑定 API Key 的客户端。')}</p>
      : <>
        <label>{uiText('选择客户端')}<select value={host.id} disabled={busy} onChange={e => setSelected(e.target.value)}>
          {bindings.hosts.map(item => <option key={item.id} value={item.id}>{uiText(item.label)}</option>)}
        </select></label>
        <BindingEditor key={host.id} host={host} busy={busy} setBusy={setBusy} onSaved={setBindings}/>
      </>}
  </section>;
}

function BindingEditor({ host, busy, setBusy, onSaved }: {
  host: Host; busy: boolean; setBusy: (busy: boolean) => void; onSaved: (bindings: Bindings) => void;
}) {
  const [mode, setMode] = useState<Mode>(host.mode);
  const [source, setSource] = useState(host.sources.some(s => s.id === host.source) ? host.source : host.sources[0]?.id || '');
  const password = useRef<HTMLInputElement>(null);
  const [hasKey, setHasKey] = useState(false);
  const [result, setResult] = useState<'idle' | 'saved' | 'error'>('idle');
  const changed = mode === 'manual' ? hasKey : mode === 'auto' ? Boolean(source) && (host.mode !== mode || host.source !== source) : host.mode !== mode;
  function selectMode(next: Mode) {
    setMode(next);
    setHasKey(false);
    setResult('idle');
  }
  async function save() {
    if (busy || !changed) return;
    setBusy(true);
    setResult('idle');
    try {
      const body = mode === 'manual' ? { host: host.id, mode, key: password.current?.value.trim() }
        : mode === 'auto' ? { host: host.id, mode, source } : { host: host.id, mode };
      const next = await request<Bindings>(endpoint, body);
      if (password.current) password.current.value = '';
      setHasKey(false);
      onSaved(next);
      setResult('saved');
    } catch {
      setResult('error');
    } finally {
      setBusy(false);
    }
  }
  return <>
    <label>{uiText('认证方式')}<select value={mode} disabled={busy} onChange={e => selectMode(e.target.value as Mode)}>
      {Object.entries(modes).map(([id, label]) => <option key={id} value={id}>{uiText(label)}</option>)}
    </select></label>
    {mode === 'auto' && (host.sources.length ? <label>{uiText('密钥来源')}<select value={source} disabled={busy}
      onChange={e => { setSource(e.target.value); setResult('idle'); }}>
      {host.sources.map(item => <option key={item.id} value={item.id}>{uiText(item.label)}</option>)}
    </select></label> : <p>{uiText('此客户端尚无可用来源，可选择手动绑定。')}</p>)}
    {mode === 'manual' && <label>{uiText(host.mode === 'manual' ? '替换已绑定的 API Key' : '输入 API Key')}
      <input ref={password} type="password" autoComplete="new-password" spellCheck={false} disabled={busy}
        onChange={e => { setHasKey(Boolean(e.target.value.trim())); setResult('idle'); }}/>
    </label>}
    {mode === 'off' && host.mode !== 'off' && <p>{uiText('保存后解除此客户端的密钥绑定。')}</p>}
    <div className="settings-actions">
      <button className="primary" type="button" disabled={busy || !changed} onClick={() => void save()}>
        {uiText(busy ? '正在保存…' : '保存设置')}
      </button>
    </div>
    {result === 'saved' && <p role="status">{uiText('客户端密钥设置已保存。')}</p>}
    {result === 'error' && <p role="alert">{uiText('保存失败，请核对所选来源或密钥后重试。')}</p>}
  </>;
}
