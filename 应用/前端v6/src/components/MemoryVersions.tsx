import {useState} from 'react';
import {uiText} from '../i18n';
import type {MemoryEntry} from '../types/v6';
export type Version = {id:string;seq:number;preview:string;updated_at:string;pinned:boolean};
type Detail = MemoryEntry & {seq?:number;superseded_by?:string;needs_review_reason?:string;discard_reason?:string};
export default function MemoryVersions({entry,versions,busy,replace,open}:{
  entry:Detail;versions:Version[];busy:boolean;replace:(old:Version)=>void;open:(id:string)=>void}) {
  const [confirm,setConfirm] = useState('');
  if(entry.stage==='superseded')return <div className="stack">
    <p>{uiText('此版本已被替代，不再用于任务上下文。')}</p>
    {entry.superseded_by && <button onClick={()=>open(entry.superseded_by!)}>{uiText('查看替代版本')}</button>}
  </div>;
  if(entry.stage==='needs_review')return <p role="status">{uiText('证据已变化，请核对来源。')} {entry.needs_review_reason}</p>;
  if(entry.discard_reason==='retention') return <p>{uiText('已超过保留期限')}</p>;
  if(!versions.length || entry.stage!=='active')return null;
  return <details className="memory-versions">
    <summary>{uiText('同名有效记忆')} · {versions.length}</summary>
    <p>{uiText('同名内容可以并存。只在当前版本取代另一条时操作。')}</p>
    {versions.map(v=><div key={v.id} className="stack">
      <small>{v.updated_at}{v.pinned?' · '+uiText('常驻'):''}</small>
      <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{v.preview}</pre>
      {confirm===v.id ? <>
        <p>{uiText('此条将退出有效列表，历史保留。')}</p>
        <div className="row wrap"><button disabled={busy} onClick={()=>{setConfirm('');replace(v);}}>{uiText('确认替代')}</button>
        <button disabled={busy} onClick={()=>setConfirm('')}>{uiText('取消')}</button></div>
      </> : <div className="row wrap">
        <button disabled={busy} onClick={()=>open(v.id)}>{uiText('查看原文')}</button>
        <button disabled={busy} onClick={()=>setConfirm(v.id)}>{uiText('用当前版本替代此条')}</button>
      </div>}
    </div>)}
  </details>;
}
