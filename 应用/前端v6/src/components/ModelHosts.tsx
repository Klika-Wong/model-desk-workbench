import { uiText, uiLocale } from '../i18n';
import { useLayoutEffect, useRef, useState } from 'react';
import { Plus, Minus, Settings2, ArrowRight, RefreshCw } from 'lucide-react';
import { useWorkbench } from '../store';
import { request } from '../api/client';
import type { PoolEntry } from '../types/v6';

const names: Record<string,string> = { workbuddy:'WorkBuddy', codex:'Codex', opencode:'OpenCode', gemini:'Gemini CLI', claude:'Claude Code', local:'Ollama / GGUF' };
const hostLogos: Record<string,string> = {workbuddy:'workbuddy.png',codex:'openai.svg',opencode:'opencode.png',gemini:'gemini-color.svg',claude:'claude-color.svg',local:'ollama.svg'};
export function ModelLogo({host,model=''}:{host:string;model?:string}) {
  const family = /claude/i.test(model) ? 'claude-color.svg' : /deepseek/i.test(model) ? 'deepseek-color.svg' :
    /qwen/i.test(model) ? 'qwen-color.svg' : /gemini/i.test(model) ? 'gemini-color.svg' : /gpt|openai/i.test(model) ? 'openai.svg' : hostLogos[host];
  const image=family ? new URL(`../assets/model-logos/${family}`,import.meta.url).href : undefined;
  return image ? <img className="model-logo" src={image} alt=""/> : <span className="model-logo" aria-hidden="true">{host.slice(0,1)}</span>;
}
export type SaveModel=(fields:Partial<PoolEntry>)=>Promise<boolean>;

function SelectedModel({entry,save,useModel}:{entry:PoolEntry;save:SaveModel;useModel:(entry:PoolEntry)=>void}) {
  const [editing,setEditing]=useState(false), [busy,setBusy]=useState(false);
  const [account,setAccount]=useState(''), [priority,setPriority]=useState(10), [effort,setEffort]=useState('');
  async function change(fields:Partial<PoolEntry>) {
    setBusy(true);
    try { if(await save({...entry,...fields})) setEditing(false); } finally {setBusy(false);}
  }
  return <article className="picked-model">
    <div className="model-line"><ModelLogo host={entry.host} model={entry.model}/>
      <div className="model-identity"><strong title={entry.model}>{entry.model}</strong><small>{entry.account_ref} · {entry.default_effort} · {entry.dispatch_allowed ? uiText('可派发') : uiText(entry.reason) || uiText('待核对')}</small></div>
      <button title={uiText("候选设置")} aria-label={entry.model+uiText(' 候选设置')} aria-expanded={editing} onClick={()=>{setEditing(!editing);setAccount(entry.account_ref);setPriority(entry.priority);setEffort(entry.default_effort);}}><Settings2 size={15}/></button>
      <button title={uiText("在任务中使用")} aria-label={uiText('使用 ')+entry.model} disabled={!entry.dispatch_allowed} onClick={()=>useModel(entry)}><ArrowRight size={15}/>{uiLocale()==='en'?'Use':'用于任务'}</button>
      <button title={uiText("从已选中移除")} aria-label={uiText('移除 ')+entry.model} disabled={busy} onClick={()=>void change({enabled:false})}><Minus size={15}/>{uiLocale()==='en'?'Remove':'移除'}</button>
    </div>
    {editing && <form className="candidate-details" onSubmit={e=>{e.preventDefault();void change({account_ref:account,priority,default_effort:effort});}}>
      <label>{uiText("账号标识")}<input required value={account} onChange={e=>setAccount(e.target.value)}/></label>
      <label>{uiText("优先级")}<input type="number" required value={priority} onChange={e=>setPriority(Number(e.target.value))}/></label>
      <label>{uiText("默认思考")}<select value={effort} onChange={e=>setEffort(e.target.value)}>{[...new Set([entry.default_effort,...entry.efforts||[]])].map(s=><option key={s}>{s}</option>)}</select></label>
      <small>{uiText("额度状态 ·")}{entry.quota_status} · {entry.quota_source || uiText('未知')} {entry.quota_updated_at && new Date(entry.quota_updated_at).toLocaleString(uiLocale())}</small>
      <button disabled={busy}>{uiText("保存候选设置")}</button></form>}
  </article>;
}

function HostCard({host,entries,installed,efforts,project,save,useModel}:{host:string;entries:PoolEntry[];installed:boolean | null;efforts:string[];project:string;save:SaveModel;useModel:(e:PoolEntry)=>void}) {
  const [open,setOpen]=useState(false), [busy,setBusy]=useState(false), [models,setModels]=useState<string[]>([]), [loaded,setLoaded]=useState(false), [error,setError]=useState('');
  const [manual,setManual]=useState(''), [account,setAccount]=useState('default');
  const discoverable=['workbuddy','gemini','opencode','local'].includes(host);
  const selected=entries.filter(e=>e.enabled), available=entries.filter(e=>!e.enabled);
  async function catalog() {
    setBusy(true); setError('');
    try { const r=await request<{models:string[]}>('/pool/catalog-refresh',{host,project,preview:true});
      setModels(r.models);setLoaded(true);
    } catch(e) {setError(String((e as Error).message));setModels([]);setLoaded(false);} finally {setBusy(false);}
  }
  async function add(model:string, previous?:PoolEntry) {
    if (!model.trim() || !account.trim()) return;
    setBusy(true);
    try { if(await save(previous ? {...previous,enabled:true} : {host,model:model.trim(),account_ref:account.trim(),default_effort:efforts.includes('default')?'default':efforts.includes('medium')?'medium':efforts[0],tier:host==='local'?'local':'standard',enabled:true})) setManual(''); }
    finally {setBusy(false);}
  }
  function toggle() {setOpen(!open);if(!open && discoverable && !loaded && !busy) void catalog();}
  return <section className="model-host"><header><ModelLogo host={host}/><div><h3>{names[host] || host}</h3><small>{uiText(installed == null ? '正在检测宿主' : installed ? '已检测到宿主' : '未检测到宿主')}{uiLocale()==='en' ? ' · '+selected.length+' selected' : ' · 已选 '+selected.length+' 个'}</small></div>
    <button disabled={busy} aria-expanded={open} onClick={toggle}><Plus size={14}/>{uiText("选模型")}</button></header>
    {selected.map(e=><SelectedModel key={e.id} entry={e} save={save} useModel={useModel}/>)}
    {installed !== false && !selected.length && <p className="muted small">{uiLocale()==='en' ? 'No '+(names[host] || host)+' models selected.' : '此项目尚未选用 '+(names[host] || host)+' 型号'}</p>}
    {open && <div className="host-catalog"><label>{uiText("新增候选的账号")}<input required value={account} onChange={e=>setAccount(e.target.value)}/></label>
      {available.map(e=><button key={e.id} disabled={busy} onClick={()=>void add(e.model,e)}><Plus size={14}/>{e.model} · {e.account_ref}</button>)}
      {models.filter(m=>!entries.some(e=>e.model===m && e.account_ref===account.trim())).map(m=><button key={m} disabled={busy || !account.trim()} onClick={()=>void add(m)}><Plus size={14}/>{m}</button>)}
      {discoverable ? <><p role="status">{error || (busy?uiText('正在处理…'):loaded ? uiText('原生目录 · ')+models.length+uiText(' 个型号') : uiText('正在读取原生目录…'))}</p><button disabled={busy} onClick={()=>void catalog()}><RefreshCw size={13}/>{uiText("重新读取目录")}</button></> :
        <form onSubmit={e=>{e.preventDefault();void add(manual);}}><input aria-label={uiText("原生型号标识")} placeholder={uiText("原生型号标识")} value={manual} onChange={e=>setManual(e.target.value)}/><button disabled={busy||!manual.trim()||!account.trim()}>{uiText("添加")}</button></form>}
    </div>}
  </section>;
}

export function ModelHosts({save,useModel}:{save:SaveModel;useModel:(e:PoolEntry)=>void}) {
  const {data}=useWorkbench();
  const grid=useRef<HTMLDivElement>(null);
  const hosts=Object.keys(data?.hosts || {}).join('|');
  useLayoutEffect(()=>{
    if(!grid.current) return;
    const cards=Array.from(grid.current.children) as HTMLElement[];
    const size=(card:HTMLElement)=>{card.style.gridRowEnd='span '+Math.ceil((card.offsetHeight+14)/2);};
    cards.forEach(size);
    const observer=new ResizeObserver(entries=>entries.forEach(({target})=>size(target as HTMLElement)));
    cards.forEach(card=>observer.observe(card));
    return ()=>observer.disconnect();
  },[hosts]);
  if(!data) return <p role="status">{uiText("正在读取当前项目模型池…")}</p>;
  return <div className="host-grid" ref={grid}>{Object.entries(data.hosts).sort(([a],[b]) => {
    const rank = (host: string) => data.pool.entries.some(e => e.host === host && e.enabled) ? 0 : data.hosts[host].installed ? 1 : 2;
    return rank(a) - rank(b);
  }).map(([host,info])=><HostCard key={host} host={host} installed={info.installed} efforts={info.efforts}
    entries={data.pool.entries.filter(e=>e.host===host)} project={data.active_project.path} save={save} useModel={useModel}/>)}</div>;
}
