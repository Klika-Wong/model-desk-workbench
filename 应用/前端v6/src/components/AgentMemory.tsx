import { uiText, uiLocale } from '../i18n';
import { createPortal } from 'react-dom';
import { useState } from 'react';
import { useWorkbench } from '../store';
import { enc, request } from '../api/client';
import { MergeMemories } from './MergeMemories';
import { Modal } from './ui';
import type { MemoryEntry } from '../types/v6';

type Source = { client: string; path: string; line?: number };
type Report = { added: number; updated: number; duplicate: number; review: number; errors: {path: string; reason: string}[] };
const labels: Record<string,string> = {configured:'已配置', registered:'已登记', existing:'已登记', not_installed:'未安装', cli_missing:'未找到客户端', name_conflict:'同名配置冲突', existing_jsonc_requires_merge:'已有 JSONC，需合并', changed_during_setup:'文件已改变，请重试', configuration_requires_review:'需核对配置', registration_failed:'登记失败'};

export function AgentMemory({project, onImport}: {project?: string; onImport:()=>Promise<void>}) {
  const {act} = useWorkbench();
  const [priority,setPriority] = useState(false);
  const [reads,setReads] = useState<Record<string,{at:string}>>({});
  const [panel,setPanel] = useState<'setup'|'import'|null>(null);
  const [busy,setBusy] = useState(false);
  const [clients,setClients] = useState<Record<string,string>>({});
  const [sources,setSources] = useState<Source[]>([]);
  const [selected,setSelected] = useState<string[]>([]);
  const [report,setReport] = useState<Report|null>(null);

  async function open(mode: 'setup'|'import') {
    if (!project) return;
    setBusy(true);
    await act(async () => {
      if (mode==='setup') {
        const result = await request<{priority:boolean;clients:Record<string,string>;reads:Record<string,{at:string}>}>('/memory/setup',{project});
        setClients(result.clients);
        setPriority(result.priority);
        setReads(result.reads);
      } else {
        const result = await request<{sources:Source[]}>('/memory/agent-sources?project='+enc(project));
        setSources(result.sources);
        setSelected(result.sources.map(s=>s.path));
        setReport(null);
      }
      setPanel(mode);
    });
    setBusy(false);
  }
  async function ingest() {
    setBusy(true);
    await act(async () => {
      const result = await request<Report>('/memory/import-agents',{project,paths:selected});
      setReport(result);
      await onImport();
    });
    setBusy(false);
  }
  return <>
    <button disabled={!project || busy} onClick={()=>void open('setup')}>{uiText("配置共享记忆")}</button>
    <button disabled={!project || busy} onClick={()=>void open('import')}>{uiText("导入 Agent 记忆")}</button>
    <MergeMemories key={project} project={project}/>
    {panel && createPortal(<Modal title={panel==='setup'?uiText('共享记忆接入'):uiText('导入并整理 Agent 记忆')} close={()=>{if(!busy)setPanel(null);}}>
      <p>{project}</p>
      {panel==='setup' ? <>
        <label><input type="checkbox" role="switch" checked={priority} disabled={busy} onChange={async e=>{
          const enabled=e.target.checked;setBusy(true);
          try {await act(async()=>{const r=await request<{enabled:boolean}>('/memory/priority',{project,enabled});setPriority(r.enabled);});}
          finally {setBusy(false);}
        }}/> {uiText('优先查询工作台项目记忆')}</label>
        <p>{uiText('服务不可用时回到客户端记忆。关闭会移除本功能添加的项目指引。')}</p>
        {Object.entries(clients).map(([client,status])=><p key={client}><strong>{client==='agent_guide'?uiText('项目指引'):client}</strong> · {uiText(labels[status]) || uiText(status)}</p>)}
        {Object.entries(reads).map(([client,read])=><p key={client}>{client}{uiText(" · 最近成功读取")}{new Date(read.at).toLocaleString(uiLocale())}</p>)}
        {!Object.keys(reads).length && <p>{uiText("尚未收到客户端读取回执。")}</p>}
        <p>{uiText("在已配置的客户端重新打开该项目，调用 workbench_project_brief 读取常驻记忆。")}</p>
      </> : <>
        {sources.length===0 && <p>{uiText("当前项目没有发现可导入的 Agent 记忆文件。")}</p>}
        <div className="picker-list">{sources.map(s=><label key={s.path}>
          <input type="checkbox" disabled={busy} checked={selected.includes(s.path)} onChange={e=>setSelected(prev=>e.target.checked?[...prev,s.path]:prev.filter(p=>p!==s.path))}/>
          <span>{s.client}<small>{s.path}</small></span>
        </label>)}</div>
        <button className="primary" disabled={busy || !selected.length} onClick={()=>void ingest()}>{busy?uiText('正在导入…'):uiText('导入并整理所选来源')}</button>
        {report && <div role="status"><p>{uiText("新增")}{report.added}{uiText(" · 更新")}{report.updated}{uiText(" · 重复")}{report.duplicate}{uiText(" · 待确认")}{report.review}{uiText(" · 失败")}{report.errors.length}</p>
          {report.errors.map(e=><p key={e.path}>{e.path} · {uiText(e.reason)}</p>)}</div>}
      </>}
    </Modal>,document.body)}
  </>;
}

export function SourceDetails({entry,entries}: {entry:MemoryEntry|null;entries:MemoryEntry[]}) {
  const payload = (entry as (MemoryEntry & {payload?: {agent_sources?: Source[]; previous_import?: string; related_imports?: string[]}})|null)?.payload;
  if (!payload?.agent_sources?.length) return null;
  const ids = new Set([payload.previous_import,...(payload.related_imports || [])]);
  return <details className="settings-section"><summary>{uiText("来源与关联版本")}</summary>
    {payload.agent_sources.map(s=><p key={s.path+':'+s.line}>{s.client} · {s.path}{uiText(" · 第")}{s.line}{uiText(" 行")}</p>)}
    {entries.filter(e=>ids.has(e.id)).map(e=><div key={e.id}><strong>{e.title}</strong><small> · {e.updated_at}</small><pre className="select-text">{e.text}</pre></div>)}
  </details>;
}
