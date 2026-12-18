import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { uiError, uiText, uiLocale } from '../i18n';
import QuotaReading from './QuotaReading';
import { useWorkbench } from '../store';

type Observation = {source:string; observed_at:string | null; meters:{minutes?:number; label?:string; remaining:number}[];
  budgets?:{spent:number; limit:number}[]};
export default function HostQuotas({revision}:{revision:number}) {
  const {data} = useWorkbench();
  const project = data?.active_project.path;
  const [result,setResult] = useState<Record<string,Observation | null>>({});
  const [error,setError] = useState('');
  useEffect(() => {
    if (!project) return;
    const ctrl = new AbortController();
    let timer:number;
    setResult({}); setError('');
    async function refresh() {
      try {
        const next = await request<Record<string,Observation | null>>('/usage/account-limits?project='+encodeURIComponent(project!),undefined,ctrl.signal);
        if (!ctrl.signal.aborted) {setResult(next); setError('');}
      } catch (e) {if (!ctrl.signal.aborted) setError((e as Error).message);}
      if (!ctrl.signal.aborted) timer=window.setTimeout(refresh,60000);
    }
    void refresh();
    return () => {ctrl.abort(); window.clearTimeout(timer);};
  },[project,revision]);
  return <><table className="native-table host-quotas"><thead><tr><th>{uiText('客户端')}</th><th>{uiText('账号额度')}</th><th>{uiText('来源 / 观测时间')}</th></tr></thead>
    <tbody>{Object.entries(data?.hosts || {}).map(([id,host]) => {
      const value=result[id];
      return <tr key={id}><th scope="row">{host.label}</th><td>{value?.meters?.length || value?.budgets?.length ? <>
        {value.meters.map((m,i) => {
          const label = m.label || (m.minutes===300 ? uiText('五小时剩余') : m.minutes===10080 ? uiText('每周剩余') : m.minutes+' min');
          return <div key={i}><small>{label}</small><QuotaReading label={host.label+' · '+label} value={m.remaining}/></div>;
        })}
        {value.budgets?.map((b,i)=><div key={i}><small>{uiText('预算')}</small><QuotaReading label={host.label+' · '+uiText('预算')} value={b.spent} max={b.limit} text={'$'+b.spent+' / $'+b.limit}/></div>)}</> :
        uiText(id==='local' ? '本地推理，无订阅额度' : '未取得额度读数')}</td><td>{value?.observed_at ?
        value.source+' · '+new Date(value.observed_at).toLocaleString(uiLocale(),{hour12:false}) :
        uiText(host.installed == null ? '正在检测宿主' : host.installed ? '已检测到客户端' : '未检测到客户端')}</td></tr>;
    })}</tbody></table>{error && <p role="alert">{uiError(error)}</p>}</>;
}
