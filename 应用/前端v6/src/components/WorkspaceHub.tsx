import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { FileText, RefreshCw, Link2, PanelRightClose } from 'lucide-react';
import { enc, request, readLocal, saveLocal } from '../api/client';
import { useWorkbench } from '../store';

import ProjectResources from './ProjectResources';
import ProjectDocument from './ProjectDocument';
import TaskBenefit from './TaskBenefit';

const AntigravityChat = lazy(() => import('./AntigravityChat'));
function CooperativeBenefits({project, selected, select, discuss, focusRequest}: {
  project: string; selected: string; select: (id: string) => void; discuss: (id: string) => void; focusRequest: number;
}) {
  const [tasks, setTasks] = useState<{id: string; title: string; state: string}[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    request<{tasks: typeof tasks}>(`/workspace/cooperative-tasks?project=${enc(project)}`, undefined, controller.signal)
      .then(r => { if (!controller.signal.aborted) setTasks(r.tasks); })
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [project]);
  const picker = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (focusRequest && picker.current) {
      picker.current.focus({preventScroll:true});
      picker.current.scrollIntoView({block:'nearest'});
    }
  }, [tasks, focusRequest]);
  if (error) return <p role="alert">{error}</p>;
  if (!tasks?.length) return null;
  return <section><label>协作任务收益 <select ref={picker} aria-label="查看协作任务收益" value={selected} onChange={e => select(e.target.value)}>
    <option value="">选择任务</option>{tasks.map(t => <option key={t.id} value={t.id}>{t.title}</option>)}
  </select></label>{selected && <button onClick={() => discuss(selected)}>在此任务下对话</button>}{selected && <TaskBenefit key={selected} connector project={project} runId={selected} updated=""/>}</section>;
}
type Source = { id: string; name: string; path: string; mounted: boolean; exists: boolean; native_status?: string; alias?: string };
type Overview = { home: string; project: string; document: { path: string; content: string; exists: boolean };
  sources: Source[];
  migrations?: {at:string;counts:Record<string,{imported?:number;imported_events?:number;conflicts?:number}>;archived_tasks:number}[];
  inventory: { path: string; counts: Record<string, number | null>; errors: string[] }[];
  runtime_paths: { tasks: string; memory: string } };
export default function WorkspaceHub({active, chatOpen, openChat, closeChat, openQuota, openMemory, openUsage}: {
  active: boolean; chatOpen: boolean; openChat: () => void; closeChat: () => void; openQuota: () => void;
  openMemory: () => void; openUsage: () => void;
}) {
  const { data, act } = useWorkbench();
  const [info, setInfo] = useState<Overview | null>(null), [path, setPath] = useState(''), [selected, setSelected] = useState<Source | null>(null);
  const [files, setFiles] = useState<{ path: string; size: number; archive: boolean }[]>([]), [preview, setPreview] = useState(''), [busy, setBusy] = useState(false);
  const load = useCallback(async () => setInfo(await request<Overview>('/workspace')), []);
  useEffect(() => { if (data?.active_project.path) void act(load); }, [act, load, data?.active_project.path]);
  const sectionKey = 'hub-section:' + (data?.active_project.path || '');
  const [section, setSection] = useState(() => readLocal(sectionKey, '项目文档'));
  const [resourceTask, setResourceTask] = useState('');
  const [chatTask, setChatTask] = useState<string>();
  const [draft, setDraft] = useState('');
  const [focusRequest, requestFocus] = useState(0);
  const [narrow, setNarrow] = useState(() => typeof matchMedia !== 'undefined' && matchMedia('(max-width: 1050px)').matches);
  useEffect(() => {
    const query = matchMedia('(max-width: 1050px)');
    const update = () => setNarrow(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  function returnToReading() {
    closeChat();
    requestAnimationFrame(() => document.getElementById('project-chat-toggle')?.focus({preventScroll:true}));
  }
  function showTask(id: string) {
    setSection('项目资源'); saveLocal(sectionKey, '项目资源'); setResourceTask(id); requestFocus(n => n + 1);
    if (narrow) closeChat();
  }
  const [guide, setGuide] = useState('');
  const [guideOpen, setGuideOpen] = useState(false);
  const sourceRequest = useRef<AbortController | null>(null);
  useEffect(() => () => sourceRequest.current?.abort(), []);
  function readSource(source: Source, file?: string) {
    sourceRequest.current?.abort();
    const controller = new AbortController();
    sourceRequest.current = controller;
    setPreview('');
    if (file === undefined) {
      setSelected(source);
      setFiles([]);
    }
    const id = enc(source.id);
    void act(async () => {
      try {
        if (file === undefined) {
          const result = await request<{entries: typeof files}>(`/workspace/source-files?id=${id}`, undefined, controller.signal);
          if (!controller.signal.aborted) setFiles(result.entries);
        } else {
          const result = await request<{content: string}>(`/workspace/source-read?id=${id}&path=${enc(file)}`, undefined, controller.signal);
          if (!controller.signal.aborted) setPreview(result.content);
        }
      } catch (error) {
        if (!controller.signal.aborted) throw error;
      }
    });
  }
  async function mount(directory: string) {
    setBusy(true);
    await act(async () => { await request('/workspace/mount', { path: directory }); await load(); setPath(''); }, '资料已引用到当前工作区');
    setBusy(false);
  }
  return <div className={'project-reading' + (chatOpen ? ' with-chat' : '')}>
    <div className="workspace-hub scroll" inert={narrow && chatOpen}>
    <div className="hub-heading"><div><h1>{data?.active_project.name || '工作区'}</h1><p className="hub-path">{info?.project || '选择一个本地工作目录'}</p></div>
      <div className="row wrap"><button onClick={() => void act(load)}><RefreshCw size={14}/>刷新目录信息</button></div></div>
    <nav className="hub-sections atlas-nav" aria-label="工作区内容">{['项目文档','挂载资料','项目资源','记录来源'].map(name =>
      <button key={name} aria-pressed={section === name} onClick={() => { setSection(name); saveLocal(sectionKey, name); }}>{name}</button>)}</nav>
    {section === '项目资源' && <div>
    {data?.active_project.path && <ProjectResources key={data.active_project.path} project={data.active_project.path} openMemory={openMemory} openUsage={openUsage}/>}
    {data?.active_project.path && <CooperativeBenefits project={data.active_project.path} selected={resourceTask} select={setResourceTask} focusRequest={focusRequest}
      discuss={id => { setChatTask(id); openChat(); }}/>}
    </div>}
    <details hidden={section !== '项目文档'} className="hub-document" onToggle={e => {
      const open = e.currentTarget.open;
      setGuideOpen(open);
      const project = data?.active_project.path;
      if (open && !guide && project) void act(async () => setGuide((await request<{content: string}>(`/workspace/guide?project=${enc(project)}`)).content));
    }}>
      <summary>工作台功能与目录</summary>
      {guideOpen && <ProjectDocument content={guide || '正在读取…'}/>}
    </details>
    <div className="hub-reading" hidden={section !== '项目文档' && section !== '挂载资料'}>
      <section hidden={section !== '项目文档'} className="hub-document"><div className="section-heading"><h2><FileText size={18}/>项目文档</h2>
        <button disabled={busy} onClick={() => void act(async () => { await request('/workspace/document', {}); await load(); }, '脚本已更新项目文档')}>更新记录</button></div>
        <p className="small muted">{info?.document.path}</p>
        {info?.document?.content?.trim() ? <ProjectDocument content={info.document.content}/> :
          <p className="muted">{info ? '还没有项目文档。点击「更新记录」生成当前项目的文档。' : '正在读取项目文档…'}</p>}
      </section>
      <section hidden={section !== '挂载资料'} className="hub-sources"><h2>挂载资料</h2><p className="muted">保留原文件与目录。挂载关系写入当前项目，不搬进工作台。</p>
        <form className="row" onSubmit={e => { e.preventDefault(); if (path.trim()) void mount(path.trim()); }}>
          <input aria-label="资料源路径" placeholder="资料文件夹的绝对路径" value={path} onChange={e => setPath(e.target.value)}/><button disabled={busy || !path.trim()}>挂载</button>
        </form>
        <div className="source-list">{info?.sources.map(s => <article key={s.id}>
          <div className="row spread"><button className="source-name" disabled={!s.exists || !s.mounted} onClick={() => readSource(s)}><Link2 size={14}/>{s.name}</button>
            {s.mounted ? <span className="success small">已挂载</span> : <button disabled={busy || !s.exists} onClick={() => void mount(s.path)}>挂到此项目</button>}</div>
          <p className="small muted">{s.path}{!s.exists && '（路径缺失）'}</p>
          {s.native_status && <p className="small muted">{s.native_status === 'registered' ? `OpenCode 原生引用：${s.alias}` : 'OpenCode 有现存 JSONC 配置，合并片段已写入 .workbench/opencode-reference.json。'}</p>}
        </article>)}</div>
        {selected && <div className="source-browser"><strong>{selected.name} / 原文件</strong><div className="source-files scroll">{files.map(f => <button key={f.path} disabled={f.archive} onClick={() => readSource(selected, f.path)}>{f.path}<span>{f.archive ? '快照包' : `${f.size.toLocaleString()} B`}</span></button>)}</div>
          {preview && <pre className="source-preview scroll select-text">{preview}</pre>}</div>}
      </section>
    </div>
    <section hidden={section !== '记录来源'} className="record-inventory"><div className="section-heading"><h2>记录来源核对</h2><span className="small muted">脚本只读计数，原库保持原位</span></div>
      {info?.inventory.map(item => <div key={item.path}><p>{item.path}</p><div className="row wrap">{Object.entries(item.counts).map(([label, count]) => <span key={label}>{label}：<strong>{count == null ? '未找到或未识别' : count}</strong></span>)}</div>{item.errors.map(e => <p key={e} className="small danger">{e}</p>)}</div>)}
      {info?.migrations?.map((r,i) => <details key={i}><summary>迁移收据 · {new Date(r.at).toLocaleDateString('zh-CN')}</summary>{Object.entries(r.counts).map(([key,value]) => <p key={key}>{({calls:'调用',feedback:'反馈',memory:'记忆事件'} as Record<string,string>)[key]} · 已导入 {value.imported ?? value.imported_events ?? '未知'} · 冲突 {value.conflicts ?? '未知'}</p>)}<p>归档任务 {r.archived_tasks ?? '未知'} 条</p></details>)}
    </section>
    </div>
    {chatOpen && narrow && <button className="chat-backdrop" aria-label="收起对话并返回阅读" onClick={returnToReading}/>}
    {chatOpen && data && <aside id="project-chat" className="project-chat" aria-label="项目协作对话"
      onKeyDown={e => { if (e.key === 'Escape' && !e.nativeEvent.isComposing) { e.stopPropagation(); returnToReading(); } }}>
      <div className="project-chat-heading"><strong>Antigravity 对话</strong><button onClick={returnToReading}><PanelRightClose size={15}/>返回阅读</button></div>
      <Suspense fallback={<p role="status">正在打开对话…</p>}><AntigravityChat active={active} project={data.active_project.path} openQuota={openQuota}
        selectedTask={chatTask} selectTask={setChatTask} showTask={showTask} input={draft} setInput={setDraft}/></Suspense>
    </aside>}
  </div>;
}
