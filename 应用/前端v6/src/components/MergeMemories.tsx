import {useState} from 'react';
import {createPortal} from 'react-dom';
import {request,enc} from '../api/client';
import {uiText} from '../i18n';
import {SourceComparison,type SourceReview} from './SourceComparison';
import {Modal} from './ui';

type Item={id:string;title:string;body:string;clients:string[];state:'ready'|'exists'|'conflict'};
type Plan={items:Item[];blocked:number;pending:number;review:SourceReview};
export function MergeMemories({project}:{project?:string}){
  const [open,setOpen]=useState(false),[plan,setPlan]=useState<Plan>(),[checked,setChecked]=useState<string[]>([]);
  const [busy,setBusy]=useState(false),[message,setMessage]=useState('');
  async function preview(){if(!project)return;setOpen(true);setBusy(true);setMessage('');setChecked([]);setPlan(undefined);
    try{setPlan(await request<Plan>('/memory/merge-public?project='+enc(project)));}catch(e){setMessage(String(e));}finally{setBusy(false);}}
  async function publish(){setBusy(true);try{const r=await request<{written:number;existing:number}>('/memory/merge-public',{project,ids:checked});
    setMessage(uiText('已写入公共池')+' '+r.written+' · '+uiText('已存在')+' '+r.existing);
    setPlan(p=>p&&({...p,items:p.items.map(i=>checked.includes(i.id)?{...i,state:'exists'}:i)}));setChecked([]);
  }catch(e){setMessage(String(e));}finally{setBusy(false);}}
  return <><button disabled={!project||busy} onClick={()=>void preview()}>{uiText('合并到公共池')}</button>{open&&createPortal(<Modal wide title={uiText('合并 Harness 记忆到公共池')} close={()=>{if(!busy)setOpen(false);}}>
    <p>{uiText('先导入各客户端的项目记忆并确认生效。这里按内容去重，只发布勾选的条目。')}</p>
    {plan&&<><SourceComparison review={plan.review}/><h3>{uiText('发布预览')}</h3><small>{uiText('可发布')} {plan.items.filter(i=>i.state==='ready').length} · {uiText('已存在')} {plan.items.filter(i=>i.state==='exists').length} · {uiText('待确认')} {plan.pending} · {uiText('含敏感信息，已跳过')} {plan.blocked}</small>
      {!plan.items.length&&<p>{uiText('没有可合并的有效来源')}</p>}
      {plan.items.map(i=><article key={i.id}><label><input type="checkbox" disabled={busy||i.state!=='ready'} checked={checked.includes(i.id)} onChange={e=>setChecked(v=>e.target.checked?[...v,i.id]:v.filter(x=>x!==i.id))}/> {i.title}</label>
        <small>{i.clients.length>0 && i.clients.join(', ')+' · '}{uiText(i.state==='conflict'?'同题内容不同，保留待核对':i.state==='exists'?'已存在':'可发布')}</small><details open={plan.items.length===1}><summary>{uiText('查看内容')}</summary><pre className="prose">{i.body}</pre></details></article>)}</>}
    {message&&<p role="status">{message}</p>}<button disabled={busy} onClick={()=>void preview()}>{uiText('刷新预览')}</button>
    <button className="primary" disabled={busy||!checked.length} onClick={()=>void publish()}>{uiText('发布所选记忆')} ({checked.length})</button></Modal>,document.body)}</>;
}

