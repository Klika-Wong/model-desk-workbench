import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { uiText as t } from '../i18n';
import { Modal } from './ui';

export type ReferenceItem = {source:string;relative:string;label:string};
type Page = {found:boolean;text:string;start:number;line:number;last_line:number;version:string;
  previous:number|null;next:number|null;next_match:number|null};

export default function ReferenceWindow({item,close}:{item:ReferenceItem;close:()=>void}) {
  const [term,setTerm]=useState(''), [position,go]=useState({query:'',cursor:0,version:''});
  const [page,setPage]=useState<Page>(), [error,setError]=useState(''), [notice,setNotice]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    const params=new URLSearchParams({source:item.source,relative:item.relative,query:position.query,
      cursor:String(position.cursor),version:position.version});
    request<Page>('/workspace/catalog/window?'+params,undefined,controller.signal)
      .then(data=>{if (!controller.signal.aborted) setPage(data);})
      .catch(e=>{if (!controller.signal.aborted) setError(String(e));});
    return ()=>controller.abort();
  },[item,position]);
  function move(cursor:number,query='',fresh=false) {
    setPage(undefined);setError('');setNotice('');
    go({query,cursor,version:fresh?'':page?.version || position.version});
  }
  async function copy() {
    if (!page?.found) return;
    try {
      const ref=await request<{reference:string;cursor:number}>('/workspace/catalog/reference',
        {source:item.source,relative:item.relative,version:page.version,cursor:page.start});
      const citation='workbench_reference_read('+JSON.stringify(ref)+')';
      try {await navigator.clipboard.writeText(citation);setNotice(t('已复制 AI 引用'));}
      catch {setNotice(citation);}
    } catch(e) {setError(String(e));}
  }
  return <Modal title={item.label} close={close}>
    <form className="row wrap" onSubmit={e=>{e.preventDefault();move(0,term.trim());}}>
      <input type="search" aria-label={t('在原文中查找')} placeholder={t('在原文中查找')} value={term} onChange={e=>setTerm(e.target.value)}/>
      <button>{t('查找')}</button></form>
    {error && <p role="alert">{error} <button onClick={()=>move(0,'',true)}>{t('重新载入')}</button></p>}
    {!page && !error && <p role="status">{t('正在读取…')}</p>}
    {page?.found && <><small>{t('行号')} {page.line}–{page.last_line}</small>
      <pre className="select-text catalog-text">{page.text}</pre></>}
    {page && !page.found && <p role="status">{t('没有更多匹配')}</p>}
    <div className="row wrap">
      <button disabled={page?.previous==null} onClick={()=>move(page!.previous!)}>{t('上一段')}</button>
      <button disabled={page?.next==null} onClick={()=>move(page!.next!)}>{t('下一段')}</button>
      {position.query && <button disabled={page?.next_match==null} onClick={()=>move(page!.next_match!,position.query)}>{t('下一处匹配')}</button>}
      <button disabled={!page?.found} onClick={()=>void copy()}>{t('复制 AI 引用')}</button>
    </div>{notice && <p className="select-text catalog-path" role="status">{notice}</p>}
  </Modal>;
}
