import { uiError, uiText } from '../i18n';
import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { useWorkbench } from '../store';

type Settings = { mode: 'system' | 'direct' | 'local'; port: number; gateway: boolean };
type Network = { settings: Settings; gateway_url: string; warning?: string };

import CompatibleEndpoint from './CompatibleEndpoint';
import ClientRoutes from './ClientRoutes';
import HarnessKeys from './HarnessKeys';
type Section='gateway'|'proxy'|'antigravity'|'keys';
export default function GatewaySettings({initial='proxy'}:{initial?:Section}) {
  const { act } = useWorkbench();
  const [value, setValue] = useState<Network | null>(null);
  const [section, setSection] = useState<Section>(initial);
  const [portDraft, setPortDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    request<Network>('/network/settings', undefined, controller.signal).then(setValue)
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, []);
  if (!value) return <p role="status">{uiError(error) || uiText('正在读取本机网络设置…')}</p>;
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
  return <section className="gateway-settings">
    <nav aria-label={uiText("网络设置项")} className="settings-index">
      <button aria-pressed={section === 'gateway'} onClick={() => setSection('gateway')}>{uiText("兼容模型接口")}</button>
      <button aria-pressed={section === 'proxy'} onClick={() => setSection('proxy')}>{uiText("本地网络代理")}</button>
      <button aria-pressed={section==='antigravity'} onClick={()=>setSection('antigravity')}>{uiText("客户端线路")}</button>
      <button aria-pressed={section === 'keys'} onClick={() => setSection('keys')}>{uiText('客户端 API Key')}</button>
    </nav><div className="network-form">{section === 'keys' && <HarnessKeys/>}{section==='antigravity' && <ClientRoutes/>}
    <section className="stack" hidden={section !== 'gateway'}><h2>{uiText("兼容模型接口")}</h2>
    {value.warning && <p role="status">{uiText(value.warning)}</p>}
    <label className="gateway-toggle"><input type="checkbox" checked={settings.gateway} disabled={busy} onChange={e => edit({gateway:e.target.checked})}/>{uiText("启用兼容转发并随工作台启动")}</label>
    <CompatibleEndpoint/>
    <code className="select-text">{value.gateway_url}</code>
    <p>{uiText("为需要 Magpie 兼容接口的工具转发模型请求。请先启动兼容服务。原生账号使用上面的网络代理设置。")}</p>
    </section><section className="stack" hidden={section !== 'proxy'}><h2>{uiText("本地网络代理")}</h2>
    <label>{uiText("工作台新启动的模型客户端")}<select value={settings.mode} disabled={busy} onChange={e=>edit({mode:e.target.value as Settings['mode']})}><option value="system">{uiText("跟随系统与环境变量")}</option><option value="direct">{uiText("直连")}</option><option value="local">{uiText("指定本机 HTTP 代理")}</option></select></label>
    {settings.mode === 'local' && <label>{uiText("127.0.0.1 端口")}<input type="number" min={1} max={65535} value={portDraft ?? settings.port} aria-invalid={invalidPort} aria-describedby={invalidPort ? 'proxy-port-error' : undefined} disabled={busy} onChange={e=>setPortDraft(e.target.value)}/></label>}
    {invalidPort && <small id="proxy-port-error" role="alert">{uiText("请输入 1–65535 之间的整数端口。")}</small>}
    </section><div hidden={section==='antigravity'||section==='keys'} className="settings-actions">
    {invalidPort && section !== 'proxy' && <button onClick={() => setSection('proxy')}>{uiText("检查代理端口")}</button>}
    <button className="primary" disabled={busy || invalidPort} onClick={()=>void save()}>{busy?uiText('正在保存…'):uiText('保存设置')}</button>
    </div></div>
  </section>;
}
