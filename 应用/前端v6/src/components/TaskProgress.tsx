import { useEffect, useState } from 'react';
import { request, enc } from '../api/client';
import { uiError, uiText } from '../i18n';

type Handoff = { revision: number; author: string; summary: string };
export function useContextMode(project:string,task:string,host:string) {
  const key=JSON.stringify([project,task,host]);
  const [choice,setChoice]=useState({key,mode:'auto'});
  return {mode:choice.key===key ? choice.mode : 'auto', choose:(mode:string)=>setChoice({key,mode})};
}

type Metrics = {rounds:number; reference_bytes:number; sent_bytes:number; reused:number; shortened:number;
  last_budget:number; input_tokens:number; reported:number; first_ms:number|null; timed:number};
const modes = {auto:'自动', light:'精简', full:'完整', no_memory:'不附常驻记忆'};
function Outcome({stats}:{stats:Metrics}) {
  if (!stats.rounds) return <small className="muted">{uiText('暂无已完成的上下文记录')}</small>;
  const difference=stats.reference_bytes-stats.sent_bytes;
  return <div className="context-outcome" style={{lineHeight:1.7}}>
    <div><strong>{uiText('上下文收益')}</strong> · {uiText('本宿主')} {stats.rounds} {uiText('轮')} · {uiText('最近正文预算')} {stats.last_budget}</div>
    <div>{uiText('全量对照')} {stats.reference_bytes.toLocaleString()} B → {uiText('实际附加')} {stats.sent_bytes.toLocaleString()} B
      {' · '}{uiText(difference>=0?'少附加':'多附加')} {Math.abs(difference).toLocaleString()} B</div>
    <small>{uiText('复用内容块')} {stats.reused} · {uiText('交接精简')} {stats.shortened} {uiText('轮')}
      {' · '}{uiText('输入 Token')} {stats.reported ? stats.input_tokens.toLocaleString()+' ('+stats.reported+'/'+stats.rounds+')' : '—'}
      {' · '}{uiText('首字中位耗时')} {stats.first_ms==null ? '—' : stats.first_ms+' ms ('+stats.timed+'/'+stats.rounds+')'}</small>
    <div className="muted"><small>{uiText('最近 60 轮内的已完成记录。字节差值不等于 Token 或耗时节省。')}</small></div>
  </div>;
}

type Shared = {
  context_stats?: Metrics;
  progress: { state:string; summary?:string; independent_evidence?:string; summary_truncated?:boolean;
    independent_evidence_truncated?:boolean; other_hosts?: {host:string;status:string}[] };
  handoff: Handoff;
};
const states: Record<string,string> = {queued:'待领取', running:'执行中', review:'已提交，待验收',
  accepted:'已验收', blocked:'验收未通过', cancelled:'已取消', pending:'运行中', unknown:'结果待核对',
  completed:'已回复', reconciled:'已核对结束'};
export default function TaskProgress({project,task,host,active,change,mode,choose}:{
    project:string;task:string;host:string;active:boolean;change?:string;mode:string;choose:(mode:string)=>void}) {
  const [snapshot,setSnapshot] = useState<Shared>();
  const [draft,setDraft] = useState<{summary:string;revision:number}>();
  const [refresh,setRefresh] = useState(0);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [expanded,setExpanded]=useState(false);
  const path = '/workspace/task-progress';
  useEffect(()=>{
    if(!active || !task || busy) return;
    const ctrl = new AbortController();
    request<Shared>(path+'?project='+enc(project)+'&task_id='+enc(task)+'&host='+enc(host)+(expanded?'&context=1':''),undefined,ctrl.signal)
      .then(r=>{if(!ctrl.signal.aborted){setSnapshot(r);setError('');}})
      .catch(e=>{if(!ctrl.signal.aborted)setError(String(e));});
    return ()=>ctrl.abort();
  },[project,task,host,active,change,refresh,busy,expanded]);
  const data=snapshot?.progress;
  const handoff=snapshot?.handoff;
  const conflict=!!(draft && handoff && draft.revision!==handoff.revision);
  async function save(){
    if(!draft || busy || conflict || !draft.summary.trim())return;
    setBusy(true);
    try {
      const saved=await request<Handoff>(path,{project,task_id:task,host,...draft});
      setSnapshot(x=>x && {...x,handoff:saved});
      setDraft(undefined);
    } catch(e){setError(String(e));}
    finally{setBusy(false);}
  }
  if(!data || !handoff) return error ? <div role="alert">{uiError(error)} <button onClick={()=>setRefresh(n=>n+1)}>{uiText("刷新")}</button></div>:null;
  return <details className="task-progress" style={{maxHeight:'42%',overflow:'auto',flexShrink:0,overflowWrap:'anywhere'}}
    onToggle={e=>{setExpanded(e.currentTarget.open);}}>
    <summary>{uiText('任务接续')} · {uiText(states[data.state] || data.state)} · {uiText('交接版本')} {handoff.revision}</summary>
    <section className="stack">
      <div className="row wrap">
        <label>{uiText('上下文预算')} <select aria-label={uiText('上下文预算')} value={mode} onChange={e=>choose(e.target.value)}>
          {Object.entries(modes).map(([key,label])=><option key={key} value={key}>{uiText(label)}</option>)}
        </select></label>
        <small className="muted">{uiText(mode==='full'?'完整交接，常驻正文最多 1200 字':mode==='light'?'常驻正文最多 240 字，长交接按需展开':mode==='no_memory'?'不附常驻正文，保留任务与交接':'按任务与会话调整，原文可随时查看')}</small>
      </div>
      {snapshot?.context_stats && <Outcome stats={snapshot.context_stats}/>}
      {data.other_hosts?.map(p=><small key={p.host}>{p.host} · {uiText(states[p.status] || p.status)}</small>)}
      {data.summary && <div><strong>{uiText('提交摘要')}</strong><pre>{data.summary}{data.summary_truncated?'…':''}</pre></div>}
      {data.independent_evidence && <div><strong>{uiText('验收依据')}</strong><pre>{data.independent_evidence}{data.independent_evidence_truncated?'…':''}</pre></div>}
      {handoff.summary && handoff.summary.length>600 ? <details><summary>{uiText('查看完整交接')} · {handoff.author}</summary>
        <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{handoff.summary}</pre></details> : handoff.summary && <div><strong>{uiText('共享交接')} · {handoff.author}</strong><pre>{handoff.summary}</pre></div>}
      {error && <p role="alert">{uiError(error)}</p>}
      {draft ? <>
        <label>{uiText('共享给同一任务的其他宿主')}
          <textarea style={{width:'100%',display:'block'}} rows={4} disabled={busy} maxLength={4000} value={draft.summary}
            onChange={e=>setDraft({...draft,summary:e.target.value})}/></label>
        {conflict && <p role="alert">{uiText('交接已更新。请对照上方最新内容合并草稿。')}</p>}
        <div className="row wrap">
          {conflict ? <button onClick={()=>setDraft({...draft,revision:handoff.revision})}>{uiText('已合并最新版本')}</button>
            : <button disabled={busy || !draft.summary.trim() || draft.summary===handoff.summary} onClick={()=>void save()}>{uiText('保存交接')}</button>}
          <button disabled={busy} onClick={()=>setDraft(undefined)}>{uiText('取消')}</button>
        </div>
      </> : <div className="row wrap">
        <button onClick={()=>setDraft({revision:handoff.revision,summary:handoff.summary})}>{uiText('编辑交接')}</button>
        <button onClick={()=>setRefresh(n=>n+1)}>{uiText('刷新')}</button>
      </div>}
    </section>
  </details>;
}
