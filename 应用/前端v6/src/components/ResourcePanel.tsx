import { useState } from 'react';
import { request } from '../api/client';
import { uiLocale, uiText } from '../i18n';
import './resource-panel.css';

const groupNames = {
  host: '主进程', renderer: '界面渲染', qt_other: '其他 Qt 进程',
  executors: '执行端', other: '其他子进程',
};
const pressureNames = {normal:'正常', elevated:'偏高', high:'高', critical:'紧张', unknown:'未知'};
const profileNames = {balanced:'均衡', economy:'节省', constrained:'受限'};
type Memory = number | null;
type ProcessGroup = {count:number; working_set_mb:Memory; private_mb:Memory};
type ProjectCache = {
  total:number; protected:number; idle:number; reclaimed:number; limit:number; ttl_seconds:number;
};
export type WorkbenchResources = {
  available_mb:Memory; total_mb:Memory; used_percent:number|null;
  pressure:keyof typeof pressureNames; profile:keyof typeof profileNames;
  tree_mb:Memory; private_mb:Memory; process_count:number; unreadable_count:number; partial:boolean;
  groups:Record<keyof typeof groupNames,ProcessGroup>;
  sampled_at:string; sample_interval_ms:number; poll_multiplier:number; cache:ProjectCache;
};

function memory(value:Memory) {
  if (value==null || !Number.isFinite(value)) return '—';
  const gib = value>=1024;
  return (gib ? value/1024 : value).toLocaleString(uiLocale(),{maximumFractionDigits:gib?2:1})
    + (gib?' GiB':' MiB');
}

type Props = {resources?:WorkbenchResources; onCache:(cache:ProjectCache)=>void};
export default function ResourcePanel({resources, onCache}:Props) {
  const [busy,setBusy] = useState(false);
  const [released,setReleased] = useState<number|null>(null);
  const [failed,setFailed] = useState(false);
  if (!resources) return null;
  const {cache,pressure,profile,groups} = resources;
  async function reclaim() {
    if (busy || !cache.idle) return;
    setBusy(true);
    setFailed(false);
    setReleased(null);
    try {
      const result = await request<{reclaimed:number; cache:ProjectCache}>('/machine/reclaim',{});
      onCache(result.cache);
      setReleased(result.reclaimed);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return <section className="machine-detail resource-panel" aria-labelledby="resource-heading">
    <header className="resource-header">
      <h3 id="resource-heading">{uiText('工作台内存')}</h3>
      <p>{uiText('系统可用')} <strong>{memory(resources.available_mb)}</strong></p>
      <p data-pressure={pressure}>{uiText('内存压力')} <strong>{uiText(pressureNames[pressure])}</strong></p>
      <p>{uiText('自适应策略')} <strong>{uiText(profileNames[profile])}</strong>
        <span> · {uiText('轮询间隔')} ×{resources.poll_multiplier}</span></p>
    </header>
    <div className="resource-columns">
      <div>
        <table aria-labelledby="resource-heading">
          <thead><tr><th scope="col">{uiText('进程分组')}</th><th scope="col">{uiText('进程数')}</th>
            <th scope="col">{uiText('工作集')}</th><th scope="col">{uiText('专用内存')}</th></tr></thead>
          <tbody>{(Object.keys(groupNames) as (keyof typeof groupNames)[]).map(key=>{
            const group=groups[key];
            return <tr key={key}><th scope="row">{uiText(groupNames[key])}</th><td>{group?.count??'—'}</td>
              <td>{memory(group?.working_set_mb)}</td><td>{memory(group?.private_mb)}</td></tr>;
          })}</tbody>
          <tfoot><tr><th scope="row">{uiText('合计')}</th><td>{resources.process_count}</td>
            <td>{memory(resources.tree_mb)}</td><td>{memory(resources.private_mb)}</td></tr></tfoot>
        </table>
        <p>{uiText('工作集可能重复计入共享内存，专用内存按提交量统计。')}</p>
        {resources.partial && <p className="resource-note">{uiText('统计不完整')}
          {resources.unreadable_count>0 && <> · {uiText('未读取的进程数')} {resources.unreadable_count}</>}</p>}
      </div>
      <section className="resource-cache">
        <h3>{uiText('项目缓存')}</h3>
        <dl>
          <div><dt>{uiText('已缓存项目')}</dt><dd>{cache.total}</dd></div>
          <div><dt>{uiText('受保护')}</dt><dd>{cache.protected}</dd></div>
          <div><dt>{uiText('闲置项目')}</dt><dd>{cache.idle}</dd></div>
          <div><dt>{uiText('累计释放')}</dt><dd>{cache.reclaimed}</dd></div>
        </dl>
        <p>{uiText('闲置保留上限')} {cache.limit} · {uiText('保留时长')} {cache.ttl_seconds%60===0
          ? (cache.ttl_seconds/60)+' min' : cache.ttl_seconds+' s'}</p>
        <p id="resource-safety">{uiText('只释放安全闲置的项目缓存，保留运行中的任务。')}</p>
        <div className="resource-action">
          <button type="button" disabled={!cache.idle || busy} aria-describedby="resource-safety"
            onClick={()=>void reclaim()}>{uiText(busy?'正在释放…':'释放闲置项目')}</button>
          <p role="status">{failed ? uiText('未能确认释放结果，请稍后重试。')
            : released===0 ? uiText('没有可安全释放的项目')
            : released!==null ? <>{uiText('本次释放')} {released}</> : null}</p>
        </div>
      </section>
    </div>
  </section>;
}
