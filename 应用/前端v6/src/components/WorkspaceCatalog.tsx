import './workspace-catalog.css';
import EvidenceQuestion, {type EvidenceRole, type ChosenSource} from './EvidenceQuestion';
import ReferenceWindow, {type ReferenceItem} from './ReferenceWindow';
import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';
import { uiText as t, uiLocale } from '../i18n';
import type { MemoryEntry } from '../types/v6';
import { Badge, Modal } from './ui';

type FileRow = {window?:boolean;name:string; path:string; relative:string; source:string; label:string; group:string; modified:number};
type Files = {rows:FileRow[]; total:number; offset:number; sources:{id:string;label:string}[]; unavailable:string[]};
type Memories = {entries:MemoryEntry[]; total:number; offset:number; limit:number};

function usePage<T>(url:string, revision:number) {
  const [page,setPage] = useState<{key:string;data?:T;error?:string}>();
  const key = url + '#' + revision;
  useEffect(()=>{
    const controller = new AbortController();
    request<T>(url,undefined,controller.signal).then(data=>{
      if (!controller.signal.aborted) setPage({key,data});
    }).catch(error=>{if (!controller.signal.aborted) setPage({key,error:String(error)});});
    return ()=>controller.abort();
  },[url,key]);
  return page?.key===key ? page : undefined;
}

function Pages({offset,total,change}:{offset:number;total:number;change:(n:number)=>void}) {
  if (total<=50) return null;
  return <div className="row wrap"><button disabled={!offset} onClick={()=>change(offset-50)}>{t('上一页')}</button>
    <span>{offset+1}–{Math.min(offset+50,total)} / {total}</span>
    <button disabled={offset+50>=total} onClick={()=>change(offset+50)}>{t('下一页')}</button></div>;
}

declare const __CREATIVE_EXERCISE__: string;

export default function WorkspaceCatalog({openMemory}:{openMemory:()=>void}) {
  const [input,setInput]=useState(''), [query,setQuery]=useState(''), [revision,refresh]=useState(0);
  const [source,setSource]=useState(''), [group,setGroup]=useState('');
  const [fo,setFo]=useState(0), [mo,setMo]=useState(0), [message,setMessage]=useState('');
  const [id,setId]=useState('');
  const [creative,setCreative]=useState(false);
  const [asking,setAsking]=useState(false);
  const [sources,setSources]=useState<Partial<Record<EvidenceRole,ChosenSource>>>({});
  function sourceButtons(item:ReferenceItem) {
    if (!asking) return null;
    return (['fact','rule'] as const).map(role=><button key={role} onClick={()=>void choose(role,item)}>
      {t(role==='fact'?'选为项目事实':'选为适用条款')}</button>);
  }
  async function choose(role:EvidenceRole,item:ReferenceItem) {
    try {
      const params=new URLSearchParams({source:item.source,relative:item.relative,size:'1'});
      const page=await request<{version:string}>('/workspace/catalog/window?'+params);
      setSources(prev=>({...prev,[role]:{...item,version:page.version}}));setMessage('');
    } catch(e) {setMessage(String(e));}
  }
  const [reference,setReference]=useState<ReferenceItem>();
  const files=usePage<Files>('/workspace/catalog?q='+enc(query)+'&source='+enc(source)+'&group='+enc(group)+'&offset='+fo,revision);
  const memory=usePage<Memories>('/memory?view=list&stage=all&q='+enc(query)+'&offset='+mo,revision);
  async function reveal(row:FileRow) {
    setMessage('');
    try { await request('/workspace/catalog/reveal',{source:row.source,relative:row.relative,path:row.path}); }
    catch(error) {setMessage(String(error));}
  }
  function search(value:string) {
    setQuery(value.trim());setFo(0);setMo(0);setId('');setMessage('');refresh(n=>n+1);
  }
  return <section className="hub-document catalog">
    <button aria-expanded={creative} onClick={()=>setCreative(!creative)}>{t('创作交接 · 虚构练习')}</button>
    {creative && <iframe title={t('创作交接 · 虚构练习')} sandbox="allow-scripts" srcDoc={__CREATIVE_EXERCISE__}
      allow="clipboard-read 'none'; clipboard-write 'none'" referrerPolicy="no-referrer"
      style={{display:'block',width:'100%',height:'72vh',border:0}}/>}
    <button aria-expanded={asking} onClick={()=>setAsking(!asking)}>{t('依据资料提问')}</button>
    {asking && <EvidenceQuestion sources={sources} clear={role=>setSources(prev=>({...prev,[role]:undefined}))}/>}
    <form className="row wrap" onSubmit={e=>{e.preventDefault();search(input);}}>
      <input type="search" aria-label={t('搜索文件与记忆')} placeholder={t('文件名、路径或记忆关键词')} value={input} onChange={e=>setInput(e.target.value)}/>
      <button>{t('搜索')}</button><button type="button" onClick={()=>{setInput('');setSource('');setGroup('');search('');}}>{t('重置')}</button>
    </form>
    <div className="row wrap"><button onClick={()=>document.getElementById('catalog-files')?.scrollIntoView()}>{t('文件')} {files?.data?.total}</button>
      <button onClick={()=>document.getElementById('catalog-memories')?.scrollIntoView()}>{t('项目记忆')} {memory?.data?.total}</button></div>
    <section id="catalog-files" aria-label={t('文件')}><div className="section-heading"><h3>{t('最近修改的文件')} {files?.data?.total}</h3></div>
      <div className="row wrap"><select aria-label={t('文件来源')} value={source} onChange={e=>{setSource(e.target.value);setFo(0);}}>
        <option value="">{t('所有来源')}</option>{(files?.data?.sources || (source?[{id:source,label:source}]:[])).map(s=><option key={s.id} value={s.id}>{t(s.label)}</option>)}</select>
        <select aria-label={t('文件类型')} value={group} onChange={e=>{setGroup(e.target.value);setFo(0);}}>
          <option value="">{t('所有类型')}</option>{['文档','表格与数据','图片与影音','压缩包','代码'].map(g=><option key={g} value={g}>{t(g)}</option>)}</select></div>
      {files?.error && <p role="alert">{files.error}</p>}{message && <p role="status">{message}</p>}
      {!files && <p role="status">{t('正在读取…')}</p>}
      {files?.data && <>{files.data.unavailable.length>0 && <p role="status">{t('部分目录无法读取')} · {files.data.unavailable.join('、')}</p>}
        <ul className="catalog-list">{files.data.rows.map(file=><li key={file.path}>
          <div className="row wrap"><strong>{file.name}</strong> <small>{t(file.label)} · {t(file.group)} · {new Date(file.modified*1000).toLocaleString(uiLocale())}</small></div>
          <div className="row wrap"><span className="select-text catalog-path">{file.path}</span>
            {file.window && sourceButtons({source:file.source,relative:file.relative,label:file.name})}
            {file.window && <button onClick={()=>setReference({source:file.source,relative:file.relative,label:file.name})}>{t('按段查阅')}</button>}
            <button onClick={()=>void reveal(file)}>{t('打开所在目录')}</button></div></li>)}</ul>
        {!files.data.total && <p>{t('没有匹配的文件')}</p>}
        <Pages offset={files.data.offset} total={files.data.total} change={setFo}/></>}
    </section>
    <section id="catalog-memories" aria-label={t('项目记忆')}><div className="section-heading"><h3>{t('项目记忆')} {memory?.data?.total}</h3>
      <button onClick={openMemory}>{t('管理记忆')}</button></div>
      {memory?.error && <p role="alert">{memory.error}</p>}
      {!memory && <p role="status">{t('正在读取…')}</p>}
      {memory?.data && <><ul className="catalog-list">{memory.data.entries.map(entry=><li key={entry.id}>
        {sourceButtons({source:'memory',relative:entry.id,label:entry.title})}
        <button onClick={()=>setId(entry.id)}>{entry.title || entry.id}</button> <Badge state={entry.stage}/> <button onClick={()=>setReference({source:'memory',relative:entry.id,label:entry.title})}>{t('按段查阅')}</button>
        <small>{entry.actor} · {new Date(entry.updated_at).toLocaleDateString(uiLocale())}</small></li>)}</ul>
        {!memory.data.total && <p>{t('没有匹配的项目记忆')}</p>}
        <Pages offset={memory.data.offset} total={memory.data.total} change={setMo}/></>}
    </section>
    {reference && <ReferenceWindow item={reference} close={()=>setReference(undefined)}/>}
    {id && <MemoryDetail key={id} id={id} close={()=>setId('')}/>}
  </section>;
}

function MemoryDetail({id,close}:{id:string;close:()=>void}) {
  const entry=usePage<{entry:MemoryEntry}>('/memory?view=detail&id='+enc(id),0);
  return <Modal title={entry?.data?.entry.title || t('项目记忆')} close={close}>
    {entry?.error && <p role="alert">{entry.error}</p>}
    {entry?.data ? <><Badge state={entry.data.entry.stage}/><p className="select-text catalog-text">{entry.data.entry.text}</p>
      <small>{entry.data.entry.actor} · {entry.data.entry.updated_at} · {id}</small></> : !entry?.error && <p>{t('正在读取…')}</p>}
  </Modal>;
}
