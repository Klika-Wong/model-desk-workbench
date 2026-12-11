import {useState} from 'react';
import {request} from '../api/client';
import {uiText,uiLocale} from '../i18n';

type Issue={at:string;source:string;reason:string;status:number|null;count:number};
export type Reading={cpu_percent:number|null;memory_total:number|null;memory_used:number|null;download:number|null;upload:number|null;proxy:string;port:number;events:Issue[]};
const names:Record<string,string>={ValueError:'请求参数或当前状态无效，请查看诊断记录',listening:'本地端口可达',port_unreachable:'本地代理端口无法连接，请检查代理程序和端口',proxy_auth:'代理要求认证',upstream_failure:'代理报告上游不可用',upstream_timeout:'等待代理建立隧道超时',proxy_protocol:'代理协议响应异常',proxy_denied:'代理拒绝建立隧道',tunnel_ok:'HTTPS 隧道已建立',system:'跟随系统代理',direct:'直连',task_failed:'执行失败，请在任务时间线查看原始记录',rate_limit:'上游限流',provider_auth:'上游认证失败',connection_refused:'连接被拒绝',tls_error:'TLS 连接失败',upstream_response:'上游返回错误',service_error:'服务处理失败'};
function rate(v:number|null|undefined){return v==null?'—':v>=1048576?(v/1048576).toFixed(1)+' MiB/s':(v/1024).toFixed(1)+' KiB/s';}
export function Trace({values,label,ceiling}:{values:(number|null)[];label:string;ceiling?:number}){
  const max=ceiling??Math.max(1,...values.map(v=>v??0));
  let drawing=false;
  const path=values.map((v,i)=>{if(v==null){drawing=false;return '';} const cmd=drawing?'L':'M';drawing=true;return cmd+(i*300/39)+','+(31-v*29/max);}).join(' ');
  return <svg className="monitor-chart" role="img" aria-label={label} viewBox="0 0 300 34" preserveAspectRatio="none"><path d={path} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke"/></svg>;
}
export default function NetworkReadings({history}:{history:Reading[]}){
  const sample=history.at(-1),[result,setResult]=useState(''),[busy,setBusy]=useState(false);
  async function check(){setBusy(true);try{const r=await request<{reason:string;status:number|null}>('/machine/proxy-check',{});
    setResult(uiText(names[r.reason]||r.reason)+(r.status?' · HTTP '+r.status:''));}catch(e){setResult(String(e));}finally{setBusy(false);}}
  return <><div className="machine-grid">{(['download','upload'] as const).map((key,i)=><section key={key}><h3>{uiText(i?'网络发送':'网络接收')}</h3>
    <strong>{rate(sample?.[key])}</strong><Trace values={history.map(s=>s[key])} label={uiText('最近两分钟趋势')}/></section>)}</div>
    <section className="machine-detail"><h3>{uiText('网络诊断')}</h3><p role="status">{sample && uiText(names[sample.proxy]||sample.proxy)} {sample && ['listening','port_unreachable'].includes(sample.proxy) && <code>127.0.0.1:{sample.port}</code>}</p>
      <button disabled={busy||!sample||!['listening','port_unreachable'].includes(sample.proxy)} onClick={()=>void check()}>{uiText('检测 HTTPS 隧道')}</button>
      <small>www.gstatic.com:443</small><p role="status">{busy?uiText('正在检测…'):result||uiText('尚未检测 HTTPS 隧道')}</p></section>
    <section className="machine-detail"><h3>{uiText('最近错误')}</h3>{!sample?.events?.length && <p>{uiText('暂无已记录错误')}</p>}
      {sample?.events?.map((e,i)=><p key={i}><time>{new Date(e.at).toLocaleTimeString(uiLocale())}</time> · {e.source} · {uiText(names[e.reason]||e.reason)} {e.status?'HTTP '+e.status:''} {e.count>1?'×'+e.count:''}</p>)}
      <a href="/desktop/diagnostics">{uiText('打开本机诊断记录')}</a></section></>;
}

