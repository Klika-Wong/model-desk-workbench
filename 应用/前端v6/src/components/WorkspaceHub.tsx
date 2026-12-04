import { useCallback, useEffect, useState } from 'react';
import { FileText, FolderPlus, RefreshCw, Link2 } from 'lucide-react';
import { enc, request } from '../api/client';
import { useWorkbench } from '../store';

import ProjectDocument from './ProjectDocument';
type Source = { id: string; name: string; path: string; mounted: boolean; exists: boolean; native_status?: string; alias?: string };
type Overview = { home: string; project: string; document: { path: string; content: string; exists: boolean };
  sources: Source[]; legacy_spaces: { name: string; entries: number }[];
  migrations?: {at:string;counts:Record<string,{imported?:number;imported_events?:number;conflicts?:number}>;archived_tasks:number}[];
  inventory: { path: string; counts: Record<string, number | null>; errors: string[] }[];
  runtime_paths: { tasks: string; memory: string }; old_projects: { name: string; path: string }[] };
export default function WorkspaceHub() {
  const { data, act, projectChanged } = useWorkbench();
  const [info, setInfo] = useState<Overview | null>(null), [path, setPath] = useState(''), [selected, setSelected] = useState<Source | null>(null);
  const [files, setFiles] = useState<{ path: string; size: number; archive: boolean }[]>([]), [preview, setPreview] = useState(''), [busy, setBusy] = useState(false);
  const [legacy, setLegacy] = useState<{ space: string; title: string; text: string }[]>([]);
  const [oldTasks, setOldTasks] = useState<{ id: string; state: string; specification: unknown; result: unknown; review: unknown }[]>([]);
  const load = useCallback(async () => setInfo(await request<Overview>('/workspace')), []);
  useEffect(() => { void act(load); }, [act, load]);
  async function mount(directory: string) {
    setBusy(true);
    await act(async () => { await request('/workspace/mount', { path: directory }); await load(); setPath(''); }, '资料已引用到当前工作区');
    setBusy(false);
  }
  return <div className="workspace-hub scroll">
    <div className="hub-heading"><div><h1>{data?.active_project.name || '工作区'}</h1><p className="hub-path">{info?.project || '选择一个本地工作目录'}</p></div>
      <button onClick={() => void act(load)}><RefreshCw size={14}/>刷新目录信息</button></div>
    <div className="workspace-ownership"><FolderPlus size={18}/><div><strong>记录跟着项目走</strong><p>任务、记忆和项目文档写在当前目录。其他资料按原路径引用。</p></div></div>
    <div className="hub-columns">
      <section className="hub-document"><div className="section-heading"><h2><FileText size={18}/>项目文档</h2>
        <button disabled={busy} onClick={() => void act(async () => { await request('/workspace/document', {}); await load(); }, '脚本已更新项目文档')}>更新记录</button></div>
        <p className="small muted">{info?.document.path}</p>
        <ProjectDocument content={info?.document.content || '正在读取…'}/>
      </section>
      <section className="hub-sources"><h2>挂载资料</h2><p className="muted">保留原文件与目录。挂载关系写入当前项目，不搬进工作台。</p>
        <form className="row" onSubmit={e => { e.preventDefault(); if (path.trim()) void mount(path.trim()); }}>
          <input aria-label="资料源路径" placeholder="资料文件夹的绝对路径" value={path} onChange={e => setPath(e.target.value)}/><button disabled={busy || !path.trim()}>挂载</button>
        </form>
        <div className="source-list">{info?.sources.map(s => <article key={s.id}>
          <div className="row spread"><button className="source-name" disabled={!s.exists || !s.mounted} onClick={() => void act(async () => { setSelected(s); setPreview(''); const result = await request<{ entries: typeof files }>(`/workspace/source-files?id=${enc(s.id)}`); setFiles(result.entries); })}><Link2 size={14}/>{s.name}</button>
            {s.mounted ? <span className="success small">已挂载</span> : <button disabled={busy || !s.exists} onClick={() => void mount(s.path)}>挂到此项目</button>}</div>
          <p className="small muted">{s.path}{!s.exists && '（路径缺失）'}</p>
          {s.native_status && <p className="small muted">{s.native_status === 'registered' ? `OpenCode 原生引用：${s.alias}` : 'OpenCode 有现存 JSONC 配置，合并片段已写入 .workbench/opencode-reference.json。'}</p>}
        </article>)}</div>
        {selected && <div className="source-browser"><strong>{selected.name} / 原文件</strong><div className="source-files scroll">{files.map(f => <button key={f.path} disabled={f.archive} onClick={() => void act(async () => { const value = await request<{ content: string }>(`/workspace/source-read?id=${enc(selected.id)}&path=${enc(f.path)}`); setPreview(value.content); })}>{f.path}<span>{f.archive ? '快照包' : `${f.size.toLocaleString()} B`}</span></button>)}</div>
          {preview && <pre className="source-preview scroll select-text">{preview}</pre>}</div>}
        {!!info?.legacy_spaces.length && <details><summary>旧版记忆空间：{info.legacy_spaces.reduce((n, x) => n + x.entries, 0)} 条记录</summary>{info.legacy_spaces.map((s, i) => <p key={i}>{s.name}：{s.entries} 条</p>)}<button onClick={() => void act(async () => setLegacy((await request<{ entries: typeof legacy }>('/workspace/legacy-memory')).entries))}>读取旧版记录</button>{legacy.map((e, i) => <details key={i}><summary>{e.space} / {e.title}</summary><pre className="source-preview scroll select-text">{e.text}</pre></details>)}</details>}
        {!!info?.old_projects.length && <details><summary>旧版工作区入口</summary>{info.old_projects.map(p => <button className="full" key={p.path} onClick={() => void act(async () => { await request('/projects/select', { path: p.path }); await projectChanged(); })}>{p.name} · {p.path}</button>)}</details>}
      </section>
    </div>
    <section className="record-inventory"><div className="section-heading"><h2>记录来源核对</h2><span className="small muted">脚本只读计数，原库保持原位</span></div>
      {info?.inventory.map(item => <div key={item.path}><p>{item.path}</p><div className="row wrap">{Object.entries(item.counts).map(([label, count]) => <span key={label}>{label}：<strong>{count == null ? '未找到或未识别' : count}</strong></span>)}</div>{item.errors.map(e => <p key={e} className="small danger">{e}</p>)}</div>)}
      {info?.migrations?.map((r,i) => <details key={i}><summary>迁移收据 · {new Date(r.at).toLocaleDateString('zh-CN')}</summary>{Object.entries(r.counts).map(([key,value]) => <p key={key}>{({calls:'调用',feedback:'反馈',memory:'记忆事件'} as Record<string,string>)[key]} · 已导入 {value.imported ?? value.imported_events ?? '未知'} · 冲突 {value.conflicts ?? '未知'}</p>)}<p>旧任务归档 {r.archived_tasks ?? '未知'} 条</p></details>)}
      <button onClick={() => void act(async () => setOldTasks((await request<{ tasks: typeof oldTasks }>('/workspace/legacy-tasks')).tasks))}>查看已归档旧版任务</button>
      {oldTasks.map(t => <details key={t.id}><summary>{t.id} · {t.state}</summary><pre className="source-preview scroll select-text">{JSON.stringify({ specification: t.specification, result: t.result, review: t.review }, null, 2)}</pre></details>)}
    </section>
  </div>;
}
