import {useEffect,useState} from 'react';
import { uiError, uiText} from '../i18n';
import {request} from '../api/client';

type Client={id:string;name:string;managed:boolean};
type Routes={available:boolean;clients:Client[]};

export default function ClientRoutes(){
  const [routes,setRoutes]=useState<Routes>(),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [editing,setEditing]=useState(''),[models,setModels]=useState<string[]>([]),[model,setModel]=useState('');
  useEffect(()=>{const ctrl=new AbortController();
    request<Routes>('/network/client-routes',undefined,ctrl.signal).then(setRoutes).catch(e=>{if(!ctrl.signal.aborted)setError(String(e));});
    return ()=>ctrl.abort();},[]);
  async function choose(client:string){
    setBusy(true);setError('');setEditing(client);setModels([]);setModel('');
    try{const result=await request<{models:string[]}>('/network/client-models?client='+encodeURIComponent(client));
      setModels(result.models);if(!result.models.length)setError(uiText('兼容接口没有可选型号'));}
    catch(e){setError(String(e));}finally{setBusy(false);}
  }
  async function apply(client:string,selection:string|null){
    setBusy(true);setError('');
    try{setRoutes(await request<Routes>('/network/client-routes',{client,model:selection}));setEditing('');}
    catch(e){setError(String(e));}finally{setBusy(false);}
  }
  return <section className="client-routes"><h2>{uiText('客户端线路')}</h2>
    <p>{uiText('默认沿用各客户端自己的模型配置。开启兼容接口会修改该客户端的配置，并影响之后独立启动的会话。')}</p>
    {!routes && !error && <p role="status">{uiText('正在读取…')}</p>}
    {routes?.clients.map(c=><article key={c.id}><div><strong>{c.name}</strong><small>{uiText(c.managed?'Magpie 兼容接口':'客户端自身配置')}</small></div>
      <button role="switch" aria-label={c.name+' · '+uiText('Magpie 兼容接口')} aria-checked={c.managed} disabled={busy||!routes.available}
        onClick={()=>c.managed?void apply(c.id,null):void choose(c.id)}>{uiText(c.managed?'关闭兼容接口':'选择兼容型号')}</button>
      {editing===c.id && <div className="route-choice">{models.length ? <select aria-label={uiText('兼容型号')} value={model} onChange={e=>setModel(e.target.value)}>
        <option value="">{uiText('选择型号')}</option>{models.map(m=><option key={m}>{m}</option>)}</select> : <small role="status">{busy ? uiText("正在读取兼容型号…") : uiError(error)}</small>}
        <button disabled={!model||busy} onClick={()=>void apply(c.id,model)}>{uiText('启用')}</button>
        <button disabled={busy} onClick={()=>setEditing('')}>{uiText('取消')}</button></div>}</article>)}
    {error && (!editing || models.length > 0) && <p role="alert">{uiError(error)}</p>}
  </section>;
}
