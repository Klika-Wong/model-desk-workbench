import {useEffect, useState} from 'react';
import {enc, request} from '../api/client';
import {uiText, uiError} from '../i18n';

type Hit = {id:string;kind:'lesson'|'history'|'example'|'skill';start:string;end:string;
  accepted_runs?:number;accepted?:number;blocked?:number;rating?:number};
type Detail = Hit & {method?:string;path?:string;truncated?:boolean};
type Page = {total:number;items:Hit[];has_more:boolean};
const kinds = {lesson:'项目经验',history:'已验收组合',example:'工具组合',skill:'Skill'};
const endpoint = '/workspace/resources/references';

export default function ReferenceSearch({project,query,browse}:{
  project:string;query:string;browse:(name:string)=>void
}) {
  const [page,setPage]=useState<Page>();
  const [offset,setOffset]=useState(0);
  const [selected,select]=useState('');
  const [detail,setDetail]=useState<Detail>();
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const [revision,reload]=useState(0);
  const url=endpoint+'?project='+enc(project)+'&query='+enc(query);
  useEffect(()=>{
    const ctrl=new AbortController();
    const timer=window.setTimeout(()=>{
      request<Page>(url+'&offset='+offset,undefined,ctrl.signal).then(data=>{
        if(ctrl.signal.aborted)return;
        setPage(data);
        if (!data.items.some(item=>item.id===selected)) select('');
      }).catch(e=>{if(!ctrl.signal.aborted)setError(String(e));});
    },revision ? 0 : 260);
    return ()=>{window.clearTimeout(timer);ctrl.abort();};
  },[url,offset,revision]);
  useEffect(()=>{
    if(!selected)return;
    const ctrl=new AbortController();
    request<{item:Detail}>(url+'&item_id='+enc(selected),undefined,ctrl.signal)
      .then(data=>{if(!ctrl.signal.aborted)setDetail(data.item);})
      .catch(e=>{if(!ctrl.signal.aborted)setError(String(e));});
    return ()=>ctrl.abort();
  },[url,selected]);
  async function rate(item:Hit,rating:number) {
    if(saving)return;
    setSaving(true);setError('');
    try {
      await request(endpoint,{project,query,item_id:item.id,rating});
      if(offset){setOffset(0);setPage(undefined);select('');}
      reload(v=>v+1);
    } catch(e){setError(String(e));}
    finally {setSaving(false);}
  }
  function move(next:number){
    select('');setPage(undefined);setError('');setOffset(next);
  }
  return <>
    {error && <p role="alert">{uiError(error)}</p>}
    {!page && !error && <p className="muted" role="status">{uiText("正在读取…")}</p>}
    {page && <>
      <div className="row wrap" style={{marginBlock:"10px 4px"}}>
        <span role="status" className="muted">{uiText("匹配")} {page.total} · {uiText("相关性优先，同等匹配参考评价与验收记录")}</span>
        {!!offset && <button disabled={saving} onClick={()=>move(Math.max(0,offset-6))}>{uiText("上一页")}</button>}
        {page.has_more && <button disabled={saving} onClick={()=>move(offset+page.items.length)}>{uiText("下一页")}</button>}
      </div>
      <div className="source-list scroll reference-results" style={{maxHeight:"none"}}>
        {!page.items.length && <p>{uiText("没有匹配的参考，试试更短的关键词。")}</p>}
        {page.items.map(item=><details key={item.id} open={selected===item.id}>
          <summary onClick={e=>{
            e.preventDefault();
            if(saving)return;
            setError('');setDetail(undefined);select(item.id===selected?'':item.id);
          }} style={{cursor:"pointer",overflowWrap:"anywhere",paddingBlock:8}}>
            <span className="muted">{uiText(kinds[item.kind])} · </span>{uiText(item.start)}
            {item.start!==item.end && <> → {uiText(item.end)}</>}
            {item.rating ? <small> · {uiText(item.rating===1?"有帮助":"不适用")}</small>:null}
          </summary>
          {selected===item.id && <div className="stack" style={{padding:"4px 12px 12px",overflowWrap:"anywhere"}}>
            {detail?.id===item.id ? <>
              {detail.path && <code>{detail.path}</code>}
              {detail.method && <p style={{whiteSpace:'pre-wrap'}}>{uiText(detail.method)}{detail.truncated?'…':''}</p>}
              {item.accepted_runs && <small>{uiText("近期出现于已验收任务")} · {item.accepted_runs}</small>}
              <small className="muted">{uiText('关联任务')} · {uiText('已验收')} {item.accepted || 0} · {uiText('未通过')} {item.blocked || 0}</small>
              <div className="row wrap">
                {item.kind==='skill' && <button onClick={()=>browse(item.start)}>{uiText('在目录中查看')}</button>}
                <button disabled={saving} aria-pressed={item.rating===1} onClick={()=>void rate(item,1)}>{uiText('有帮助')}</button>
                <button disabled={saving} aria-pressed={item.rating===-1} onClick={()=>void rate(item,-1)}>{uiText('不适用')}</button>
                {!!item.rating && <button disabled={saving} onClick={()=>void rate(item,0)}>{uiText("撤销评价")}</button>}
              </div>
            </> : !error && <small>{uiText("正在读取…")}</small>}
          </div>}
        </details>)}
      </div>
    </>}
  </>;
}
