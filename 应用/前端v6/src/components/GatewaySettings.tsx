import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { useWorkbench } from '../store';

type Settings = { mode: 'system' | 'direct' | 'local'; port: number; gateway: boolean };
type Network = { settings: Settings; gateway_url: string; warning?: string };

export default function GatewaySettings() {
  const { act } = useWorkbench();
  const [value, setValue] = useState<Network | null>(null);
  const [portDraft, setPortDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    request<Network>('/network/settings', undefined, controller.signal).then(setValue)
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, []);
  if (!value) return <p role="status">{error || '正在读取本机网络设置…'}</p>;
  const {settings} = value;
  const edit = (change: Partial<Settings>) => setValue({...value, settings: {...settings, ...change}});
  const port = portDraft === null ? settings.port : Number(portDraft);
  const invalidPort = settings.mode === 'local' && (!Number.isInteger(port) || port < 1 || port > 65535);
  async function save() {
    setBusy(true);
    await act(async () => {
      const saved = await request<Network>('/network/settings', {
        ...settings, port: settings.mode === 'local' ? port : settings.port,
      });
      setValue(saved);
      setPortDraft(null);
    }, '本机设置已保存');
    setBusy(false);
  }
  return <section className="gateway-settings stack">
    <h2>本机模型网关</h2>
    {value.warning && <p role="status">{value.warning}</p>}
    <label className="row"><input type="checkbox" checked={settings.gateway} disabled={busy} onChange={e => edit({gateway:e.target.checked})}/>启用并随工作台启动</label>
    <code className="select-text">{value.gateway_url}</code>
    <p>仅本机访问。可单独双击安装目录的「启动模型网关.cmd」，按 Ctrl+C 停止独立实例。</p>
    <h2>CLI 网络代理</h2>
    <label>新派发的 Codex、OpenCode 和 Gemini CLI 任务<select value={settings.mode} disabled={busy} onChange={e=>edit({mode:e.target.value as Settings['mode']})}><option value="system">跟随系统与环境变量</option><option value="direct">直连</option><option value="local">指定本机 HTTP 代理</option></select></label>
    {settings.mode === 'local' && <label>127.0.0.1 端口<input type="number" min={1} max={65535} value={portDraft ?? settings.port} aria-invalid={invalidPort} aria-describedby={invalidPort ? 'proxy-port-error' : undefined} disabled={busy} onChange={e=>setPortDraft(e.target.value)}/></label>}
    {invalidPort && <small id="proxy-port-error" role="alert">请输入 1–65535 之间的整数端口。</small>}
    <button className="primary" disabled={busy || invalidPort} onClick={()=>void save()}>{busy?'正在保存…':'保存设置'}</button>
  </section>;
}
