import {useEffect,useState} from 'react';
import {request} from '../api/client';
import {uiText} from '../i18n';
type Endpoint={kind:'local'|'magpie';port:number;authenticated:boolean};
export default function CompatibleEndpoint(){
  const [value,setValue]=useState<Endpoint>(),[kind,setKind]=useState<Endpoint['kind']>('magpie');
  const [port,setPort]=useState(''),[key,setKey]=useState(''),[status,setStatus]=useState(''),[busy,setBusy]=useState(false);
  useEffect(()=>{const c=new AbortController();request<Endpoint>('/network/compatible',undefined,c.signal).then(v=>{setValue(v);setKind(v.kind);if(v.kind==='local')setPort(String(v.port));}).catch(e=>{if(!c.signal.aborted)setStatus(String(e));});return ()=>c.abort();},[]);
  async function save(){setBusy(true);try{const v=await request<Endpoint>('/network/compatible',{kind,port:kind==='magpie'?3425:Number(port),...(key?{key}:{})});setValue(v);setKey('');setStatus(uiText('端点已保存'));}catch(e){setStatus(String(e));}finally{setBusy(false);}}
  async function start(){setBusy(true);try{await request('/network/compatible/start',{});setStatus(uiText('兼容服务已就绪'));}catch(e){setStatus(String(e));}finally{setBusy(false);}}
  return <div className="stack"><label>{uiText('兼容转发目标')}<select disabled={!value||busy} value={kind} onChange={e=>{setKind(e.target.value as Endpoint['kind']);setKey('');setStatus('');}}><option value="local">{uiText('本机 Messages 兼容服务')}</option><option value="magpie">Magpie · 127.0.0.1:3425</option></select></label>
    {kind==='local'&&<><label>{uiText('模型服务端口')}<input type="number" value={port} min="1" max="65535" onChange={e=>{setPort(e.target.value);setKey('');}}/></label><label>{uiText('接口密钥（可选）')}<input type="password" autoComplete="new-password" value={key} onChange={e=>setKey(e.target.value)} placeholder={value?.authenticated&&value.port===Number(port)?'••••••':''}/></label></>}
    {kind==='magpie' && <button disabled={busy} onClick={()=>void start()}>{uiText('手动启动兼容服务')}</button>}
    <button disabled={!value||busy||(kind==='local'&&(!port||Number(port)<1||Number(port)>65535))} onClick={()=>void save()}>{uiText('保存转发目标')}</button>{status&&<p role="status">{status}</p>}</div>;
}

