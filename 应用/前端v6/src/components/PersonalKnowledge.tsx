import { useCallback, useEffect, useRef, useState } from 'react';
import { enc, request } from '../api/client';
import { uiText as t } from '../i18n';
import KnowledgeGitHub, { type GitHubBinding } from './KnowledgeGitHub';
import './personal-knowledge.css';

type Config = GitHubBinding & {settingsVersion?:number;next:number;retryAfter?:number;allMarkdown:boolean;agentAccess:boolean;folder:string;remote:string;branch:string;days:number;hour:number;last:number;revision:string;error:string;model:string;embedding:string};
type Entry = {path:string;title:string;version:string};
type Hit = Entry & {n:number;heading:string;text:string};
type Status = {config:Config; docs:Entry[]; pending:number};
type Document = {path:string;file:string;text:string;binary:boolean};
type Answer = {sources:Hit[];answer:string;warning:string};

export default function PersonalKnowledge({back, useText}: {back:()=>void;useText:(value:string)=>void}) {
  const [status,setStatus] = useState<Status>(), [draft,setDraft] = useState<Config>();
  const [doc,setDoc] = useState<Document>(), [query,setQuery] = useState(''), [result,setResult] = useState<Answer>();
  const [editor,setEditor] = useState(false), [settings,setSettings] = useState(false);
  const [title,setTitle] = useState(''), [body,setBody] = useState(''), [busy,setBusy] = useState(false);
  const [message,setMessage] = useState(''), [models,setModels] = useState<string[]>([]);
  const [passage,setPassage] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  function apply(s:Status) { setStatus(s); setDraft(s.config); }
  async function refresh() { apply(await request<Status>('/knowledge/status')); }
  useEffect(() => {
    const ctrl = new AbortController();
    request<Status>('/knowledge/status', undefined, ctrl.signal).then(s => { if (!ctrl.signal.aborted) apply(s); })
      .catch(e => { if (!ctrl.signal.aborted) setMessage(String(e)); });
    return () => ctrl.abort();
  }, []);
  async function act(fn:()=>Promise<void>) {
    setBusy(true); setMessage('');
    try { await fn(); } catch(e) { setMessage(String(e)); } finally { setBusy(false); }
  }
  async function open(entry:Entry, excerpt='') {
    const d = await request<Document>('/knowledge/read?path='+enc(entry.path)+'&version='+enc(entry.version));
    setDoc(d); setPassage(excerpt);
  }
  async function search(action:'ask'|'search') {
    setDoc(undefined); setResult(await request<Answer>('/knowledge/'+action,{query}));
  }
  function change<K extends keyof Config>(key:K,value:Config[K]) {
    setDraft(prev => prev ? {...prev,[key]:value} : prev);
  }
  async function attachment(file:File) {
    if(file.size>1400000) throw new Error('单个附件上限为 1.4 MB');
    const encoded = await new Promise<string>((resolve,reject) => {
      const reader = new FileReader();
      reader.onload=()=>resolve(String(reader.result).split(',')[1]); reader.onerror=()=>reject(reader.error);
      reader.readAsDataURL(file);
    });
    return request<{path:string;skipped?:boolean}>('/knowledge/attach',{name:file.name,content:encoded});
  }
  async function importFiles(files:File[]) {
    let saved = 0, skipped = 0;
    const errors:string[] = [];
    for (const file of files) {
      try {
        if ((await attachment(file)).skipped) skipped++;
        else saved++;
      } catch (error) {
        errors.push(file.name + ' — ' + t(error instanceof Error ? error.message : String(error)));
      }
    }
    const summary = [t('已导入') + ' ' + saved, t('相同文件已跳过') + ' ' + skipped];
    if (errors.length) summary.push(t('失败') + ' ' + errors.length, ...errors);
    setMessage(summary.join(' · '));
    if (saved || skipped) {
      setResult(undefined);
      await refresh();
    }
  }
  const updateBinding = useCallback((fields:Partial<GitHubBinding>)=>{
    setDraft(prev=>prev?{...prev,...fields}:prev);
  },[]);
  const c = status?.config;
  const dirty = settings && !!c && !!draft && (Object.keys(draft) as (keyof Config)[]).some(key=>draft[key]!==c[key]);
  function closeSettings() {
    setSettings(false); setDraft(c); setMessage('');
  }
  async function openSettings() {
    await refresh(); setEditor(false); setSettings(true);
    void request<{models:string[]}>('/knowledge/models').then(r=>setModels(r.models)).catch(()=>setModels([]));
  }
  async function syncNow() {
    if (!c || dirty) return;
    const {account, remote, branch, folder, allMarkdown} = c;
    try {
      apply(await request<Status>('/knowledge/sync',{expectedBinding:{account,remote,branch,folder,allMarkdown}}));
    } catch(e) { await refresh(); throw e; }
    setResult(undefined); setDoc(undefined); setMessage('同步完成');
  }
  const results = result?.sources || [];
  return <section className="hub-document personal-knowledge" aria-label={t('个人知识库')}>
    <button type="button" onClick={back}>{t('返回项目资源')}</button>
    <div className="section-heading"><h2>{t('个人知识库')}</h2><div className="row wrap">
      {!settings && <button disabled={busy || !status} onClick={()=>setEditor(!editor)}>{t('新建条目')}</button>}
      {!settings && <><button type="button" disabled={busy || !status} onClick={()=>fileInput.current?.click()}>{t('导入文件')}</button>
        <input ref={fileInput} type="file" hidden multiple accept=".md,.pdf,.png,.jpg,.jpeg,.txt" onChange={e=>{
          const files=Array.from(e.currentTarget.files || []);
          e.currentTarget.value='';
          if (files.length) void act(()=>importFiles(files));
        }}/></>}
      <button disabled={busy || !c?.remote || dirty} onClick={()=>void act(syncNow)}>{t('立即同步')}</button>
      <button disabled={busy || !status} onClick={()=>settings?closeSettings():void act(openSettings)}>{t(settings?(dirty?'取消修改':'关闭设置'):'知识库设置')}</button>
    </div></div>
    {c && <p className="small muted">{t(c.remote?'待同步':'本地知识库')} {c.remote && status?.pending}　{c.last>0 && <>{t('上次同步')} {new Date(c.last*1000).toLocaleString()} · {c.revision.slice(0,8)}</>} {c.error && <span role="alert">{c.error}</span>}</p>}
    {c && (c.account || c.remote) && <p className="small">{c.account && <>{t('已绑定账号')} @{c.account}</>}　{c.remote} {c.remote && '· '+c.branch}</p>}
    {c?.githubNeedsLogin && !settings && <button type="button" disabled={busy} onClick={()=>void act(openSettings)}>{t('GitHub 需要重新连接')}</button>}
    {!!c?.days && !c.githubNeedsLogin && <p className="small muted">{t('下次计划同步')} {new Date(Math.max(c.next,c.retryAfter || 0)*1000).toLocaleString()}</p>}
    {dirty && <p role="status">{t('设置有未保存的修改')}</p>}
    {message && <p role="status">{t(message)}</p>}
    {settings && draft && <form className="knowledge-form" onSubmit={e=>{e.preventDefault();void act(async()=>{
      apply(await request<Status>('/knowledge/settings',{...draft,expectedSettingsVersion:c?.settingsVersion || 0}));setSettings(false);setDoc(undefined);setResult(undefined);setMessage('设置已保存');});}}>
      <label>{t('本地知识库目录')}<input required value={draft.folder} onChange={e=>change('folder',e.target.value)}/></label>
      <p className="small muted">{t('同步范围为所选目录中的「条目」下的 Markdown 和「附件」下的 PNG、JPEG、PDF、TXT 文件，仅限这两个目录的直属文件。')}</p>
      <label><span><input type="checkbox" checked={!!draft.allMarkdown} onChange={e=>change('allMarkdown',e.target.checked)}/> {t('同时收录所选目录及子目录中的 Markdown，以连接已有笔记库')}</span></label>
      <KnowledgeGitHub draft={draft} saved={c} busy={busy} act={act} update={updateBinding}/>
      <label>{t('定期同步')}<select value={draft.days} onChange={e=>change('days',Number(e.target.value))}>
        {[['0','手动'],['1','每天'],['7','每周']].map(([v,s])=><option value={v} key={v}>{t(s)}</option>)}</select></label>
      {!!draft.days && <label>{t('本地时间')}<select value={draft.hour} onChange={e=>change('hour',Number(e.target.value))}>{Array.from({length:24},(_,i)=><option value={i} key={i}>{i}:00</option>)}</select></label>}
      <datalist id="knowledge-models">{models.map(m=><option key={m} value={m}/>)}</datalist>
      <label>{t('本地问答模型')}<input list="knowledge-models" value={draft.model} onChange={e=>change('model',e.target.value)} placeholder="Ollama"/></label>
      <label>{t('本地语义检索模型')}<input list="knowledge-models" value={draft.embedding} onChange={e=>change('embedding',e.target.value)} placeholder={t('留空使用关键词检索')}/></label>
      <label><span><input type="checkbox" checked={!!draft.agentAccess} onChange={e=>change('agentAccess',e.target.checked)}/> {t('允许当前项目的 Agent 检索个人知识库')}</span></label>
      <div className="row wrap"><button disabled={busy}>{t('保存设置')}</button>
      {message.includes('设置已在其他窗口更新') && <button type="button" disabled={busy} onClick={()=>void act(openSettings)}>{t('重新载入设置')}</button>}</div></form>}
    {editor && <form className="knowledge-form" onSubmit={e=>{e.preventDefault();void act(async()=>{
      await request('/knowledge/save',{title,text:body}); await refresh();setResult(undefined);setEditor(false);setTitle('');setBody('');setMessage('已保存到本地知识库');});}}>
      <label>{t('标题')}<input required value={title} onChange={e=>setTitle(e.target.value)}/></label>
      <label>{t('内容')}<textarea required rows={5} value={body} onChange={e=>setBody(e.target.value)}/></label><button disabled={busy}>{t('保存条目')}</button>
      </form>}
    <div hidden={settings}><form className="row wrap" onSubmit={e=>{e.preventDefault();void act(()=>search('search'));}}>
      <input disabled={busy} aria-label={t('搜索个人知识库')} value={query} placeholder={t('输入关键词或问题')} onChange={e=>{setQuery(e.target.value); setResult(undefined);}}/>
      <button disabled={busy||!query.trim()}>{t('搜索')}</button>
      <button type="button" disabled={busy||!query.trim()} onClick={()=>void act(()=>search('ask'))}>{t('问知识库')}</button>
      <button type="button" disabled={busy} onClick={()=>void act(async()=>{await refresh();setQuery('');setResult(undefined);setDoc(undefined);})}>{t('全部条目')}</button></form>
    {busy && <p role="status">{t('处理中…')}</p>}
    {result?.warning && <p role="status">{t(result.warning)}</p>}
    {!!results.length && <button type="button" onClick={()=>useText(
      query + '\n\n' + t('请根据以下原文回答并引用编号。') + '\n\n' + results.map((hit,i)=>
        '['+(i+1)+'] '+hit.title+' · '+hit.path+' @ '+hit.version.slice(0,8)+'\n'+hit.text).join('\n\n')
    )}>{t('带入当前项目模型提问')}</button>}
    {result?.answer && <pre className="knowledge-answer">{t(result.answer)}</pre>}
    <div className="knowledge-columns"><nav aria-label={t('知识库条目')}>
      {result ? results.map((hit,i)=><button disabled={busy} key={hit.path+':'+hit.n} onClick={()=>void act(()=>open(hit,hit.text))}>[{i+1}] {hit.title}<small>{hit.heading || hit.path}</small></button>)
        : status?.docs.map(entry=><button disabled={busy} key={entry.path} onClick={()=>void act(()=>open(entry))}>{entry.title}</button>)}
      {status && !(result?results:status.docs).length && <p>{t(result?'没有找到相关原文':'暂无收藏')}</p>}</nav>
      {doc && <article><small>{doc.path}</small><div className="row wrap">
        <button disabled={busy} onClick={()=>void act(async()=>{await navigator.clipboard.writeText(doc.file);setMessage('已复制本地路径');})}>{t('复制路径')}</button>
        <button disabled={busy} onClick={()=>void act(async()=>{await request('/knowledge/open',{path:doc.path});})}>{t('打开本地文件')}</button>
        {!!doc.text && <><button onClick={()=>void act(async()=>{await navigator.clipboard.writeText(passage||doc.text);setMessage('已复制');})}>{t('复制原文')}</button>
        <button onClick={()=>useText(passage||doc.text)}>{t('带入项目对话')}</button></>}</div>
        {passage && <blockquote>{passage}</blockquote>}{doc.text && <pre>{doc.text}</pre>}</article>}</div></div>
  </section>;
}

