import { uiText, uiLocale } from '../i18n';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ReactFlow, Background, BackgroundVariant, Controls, Handle, Position, addEdge, applyEdgeChanges, applyNodeChanges, type Node, type Edge, type NodeProps, type ReactFlowInstance } from '@xyflow/react';
import { Archive, Check, FileText, FolderPlus, LayoutGrid, List, Pin, Plus, Search, Sparkles, Upload, X } from 'lucide-react';
import { useWorkbench } from '../store';
import { AgentMemory, SourceDetails } from './AgentMemory';
import ProjectArchive from './ProjectArchive';
import { PrivateNotes } from './PrivateNotes';
import { Frame, frameLabel, chain, initialLayout, reparent, absolute } from './MemoryFrames';
import { enc, request, readLocal, saveLocal } from '../api/client';
import type { Block, FileTree, MemoryEntry } from '../types/v6';
import { Badge, Empty, Modal, ResizeHandle } from './ui';
type MemoryData = { entries: MemoryEntry[]; settings: { retention_days: number; version_control: string }; canvas_layout?: { version: number; nodes: Node[]; edges: Edge[] }; context_blocks: Block[] };
const kinds:Record<string,string>={fact:'事实',decision:'决策',agreement:'约定',lesson:'经验',risk:'风险',preference:'偏好'};
function MemoryNode({ data }: NodeProps) { const entry = data.entry as MemoryEntry | undefined; return <div className="memory-node"><Handle type="target" position={Position.Left}/><div className="row spread"><span className="node-kind"><FileText size={12}/>{uiText(kinds[entry?.kind || '']) || entry?.kind || uiText('记忆')}</span>{entry?.pinned && <Pin size={12}/>}</div><strong>{entry?.title || String(data.label || uiText('记忆节点'))}</strong><p>{entry?.text.startsWith(entry.title+'\n') ? entry.text.slice(entry.title.length).trimStart() : entry?.text || ''}</p><div className="row spread"><Badge state={entry?.stage || 'candidate'}/><small>{entry?.updated_at ? new Date(entry.updated_at).toLocaleDateString(uiLocale()) : ''}</small></div><Handle type="source" position={Position.Right}/></div>; }
const nodeTypes = { memory: MemoryNode, folder: Frame };
export default function ContextStudio() {
  const { act, notify, epoch, flushCanvas, data: workspace } = useWorkbench(); const [memory, setMemory] = useState<MemoryData | null>(null), [nodes, setNodes] = useState<Node[]>([]), [edges, setEdges] = useState<Edge[]>([]), [stage, setStage] = useState('active'), [query, setQuery] = useState(''), [list, setList] = useState(false), [drawer, setDrawer] = useState(false), [tab, setTab] = useState(0), [selected, setSelected] = useState<MemoryEntry | null>(null), [title, setTitle] = useState(''), [text, setText] = useState(''), [kind, setKind] = useState('fact'), [settings, setSettings] = useState({ retention_days: 30, version_control: 'git' }), [blocks, setBlocks] = useState<string[]>([]), [summary, setSummary] = useState(''), [expanded, setExpanded] = useState(''), [rules, setRules] = useState<FileTree | null>(null), [importing, setImporting] = useState(false), [busy, setBusy] = useState(false), [saveStatus, setSaveStatus] = useState('布局已同步'), [dirty, setDirty] = useState(0), [origin, setOrigin] = useState(''), [capture, setCapture] = useState('');
  const instance=useRef<Pick<ReactFlowInstance,"setCenter"|"fitView">|null>(null);
  const [tool,setTool]=useState<'select'|'hand'>('select');
  const [layers,setLayers]=useState(true);
  const [width,setWidth]=useState(()=>readLocal('studio-inspector',280));
  const history=useRef<{nodes:Node[];edges:Edge[]}[]>([]), future=useRef<{nodes:Node[];edges:Edge[]}[]>([]);
  function checkpoint(){history.current=[...history.current.slice(-29),layoutRef.current];future.current=[];}
  function travel(back:boolean){const from=back?history:future,to=back?future:history, item=from.current.pop();if(item){to.current.push(layoutRef.current);setNodes(item.nodes);setEdges(item.edges);changed();}}
  useEffect(()=>{const key=(e:KeyboardEvent)=>{if(e.isComposing || e.target instanceof HTMLElement && (e.target.closest('input,textarea,select,[role="dialog"]') || e.target.isContentEditable) || document.querySelector('[aria-modal=true]'))return;
    if(e.ctrlKey || e.metaKey){if(e.key.toLowerCase()==='z'){e.preventDefault();travel(!e.shiftKey);}return;}
    if(e.key.toLowerCase()==='h')setTool('hand');if(e.key.toLowerCase()==='v')setTool('select');};
    window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);},[]);
  const initialized = useRef(false), layoutRef = useRef({ nodes, edges }), saveQueue = useRef(Promise.resolve()), generation = useRef(0);
  layoutRef.current = { nodes, edges };
  const loadMemory = useCallback(async (pending: Promise<MemoryData>) => {
    const current = ++generation.current;
    const result = await pending;
    if (current !== generation.current) return;
    setMemory(result);
    setSettings(result.settings);
    const hadLayout = initialized.current;
    setNodes(previous => {
      const saved = hadLayout ? previous : result.canvas_layout?.nodes || [];
      if (!saved.length) return initialLayout(result.entries, workspace?.active_project.name || "当前项目");
      const byId = new Map<string, Node>();
      for (const node of saved) {
        if (!byId.has(node.id)) byId.set(node.id, node);
        const entryId = (node.data?.entry as MemoryEntry | undefined)?.id;
        if (entryId && !byId.has(entryId)) byId.set(entryId, node);
      }
      const entries = result.entries.map((entry, i) => {
        const existing = byId.get(entry.id);
        return { ...existing, id: entry.id, type: 'memory',
          position: existing?.position || { x: 70 + (i % 3) * 280, y: 95 + Math.floor(i / 3) * 220 },
          data: { ...existing?.data, entry }, style: existing?.style || { width: 214 } } as Node;
      });
      return [...saved.filter(node => node.type === 'folder'), ...entries];
    });
    if (!hadLayout) setEdges(result.canvas_layout?.edges || []);
    initialized.current = true;
    return result;
  }, [workspace?.active_project.path]);
  const [loadFailed, setLoadFailed] = useState(false);
  const reload = useCallback(async () => {
    setLoadFailed(false);
    try {
      await loadMemory(request<MemoryData>('/memory?stage=all&q='));
    } catch (error) {
      setLoadFailed(true);
      throw error;
    }
  }, [loadMemory]);
  useEffect(() => {
    const ctrl = new AbortController();
    void act(reload);
    void request<FileTree>('/files/tree?only_changed=false', undefined, ctrl.signal)
      .then(res => { if (!ctrl.signal.aborted) setRules(res); })
      .catch(e => { if (!ctrl.signal.aborted) void act(() => Promise.reject(e)); });
    return () => { ctrl.abort(); generation.current++; };
  }, [act, reload, epoch]);
  useEffect(() => {
    if (!drawer || importing) return;
    const dismiss = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.isComposing && !document.querySelector('[aria-modal="true"]')) {
        setDrawer(false);
        e.stopPropagation();
      }
    };
    document.addEventListener('keydown', dismiss);
    return () => document.removeEventListener('keydown', dismiss);
  }, [drawer, importing]);
  const activeProjectRef = useRef(workspace?.active_project.path);
  useEffect(() => {
    activeProjectRef.current = workspace?.active_project.path;
    return () => { activeProjectRef.current = undefined; };
  }, [workspace?.active_project.path]);
  const savedRevision = useRef(0), revision = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const cancelDragSave = useCallback(() => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
  }, []);
  const persist = useCallback((layout: { nodes: Node[]; edges: Edge[] }) => {
    const targetProject = workspace?.active_project.path;
    const version = revision.current;
    const clean = { version: 1, nodes: layout.nodes.map(({ selected: _selected, dragging: _dragging, hidden: _hidden, ...node }) => ({...node,data:node.type==="memory"?{}:node.data})), edges: layout.edges.map(({ selected: _selected, hidden: _hidden, ...edge }) => edge) };
    saveQueue.current = saveQueue.current.then(async () => {
      if (!targetProject || activeProjectRef.current !== targetProject) return;
      setSaveStatus('正在保存布局…');
      await request('/memory/canvas', { layout: clean, project: targetProject });
      savedRevision.current = version;
      if (activeProjectRef.current === targetProject && version === revision.current) setSaveStatus('布局已同步');
    }).catch(e => {
      if (activeProjectRef.current === targetProject) {
        setSaveStatus('保存失败，点击重试');
        notify(e.message, true);
      }
    });
  }, [notify, workspace?.active_project.path]);
  useEffect(() => cancelDragSave, [cancelDragSave, persist]);
  useEffect(() => {
    if (!dirty) return;
    setSaveStatus('正在保存布局…');
    if (!layoutRef.current.nodes.some(node => node.dragging)) {
      cancelDragSave();
      persist(layoutRef.current);
      return;
    }
    if (timer.current !== undefined) return;
    const scheduled = window.setTimeout(async () => {
      await saveQueue.current;
      if (timer.current !== scheduled) return;
      timer.current = undefined;
      persist(layoutRef.current);
    }, 650);
    timer.current = scheduled;
  }, [dirty, persist, cancelDragSave]);
  useEffect(() => {
    let pending: Promise<boolean> | undefined;
    const flush = async () => {
      cancelDragSave();
      await saveQueue.current;
      if (savedRevision.current !== revision.current) {
        persist(layoutRef.current);
        await saveQueue.current;
      }
      return savedRevision.current === revision.current;
    };
    flushCanvas.current = () => pending ??= flush().finally(() => { pending = undefined; });
    return () => { flushCanvas.current = null; };
  }, [flushCanvas, persist, cancelDragSave]);

  const changed = () => setDirty(++revision.current);
  const filtered = (memory?.entries || []).filter(e => (stage === 'all' || (stage === 'candidate' ? ['candidate', 'needs_review'].includes(e.stage) : e.stage === stage)) && `${e.title} ${e.text}`.toLowerCase().includes(query.trim().toLowerCase())); const visible = new Set(filtered.map(e => e.id));
  function emptyMemoryView() {
    if (!memory) return <Empty title={loadFailed ? uiText('项目记忆读取失败') : uiText('正在读取项目记忆…')}>
      {loadFailed && <button onClick={() => void act(reload)}>{uiText("重新读取")}</button>}
    </Empty>;
    if (!memory.entries.length) return <Empty title={uiText("当前项目还没有项目记忆")}>
      <p>{uiText("可以新建项目决定，或导入已有记忆。项目规则可在「上下文」查看。")}</p>
      <button onClick={newMemory}><Plus size={14}/>{uiText("新建项目记忆")}</button>
    </Empty>;
    if (query.trim()) return <Empty title={uiText("当前筛选中没有匹配的记忆")}>
      <button onClick={() => setQuery('')}>{uiText("清除搜索")}</button>
    </Empty>;
    return <Empty title={uiText("当前状态下没有记忆")}>
      <button onClick={() => setStage('all')}>{uiText("查看全部")}{memory.entries.length}{uiText(" 条记忆")}</button>
    </Empty>;
  }
  function newMemory() { setSelected(null); setTitle(''); setText(''); setTab(0); setDrawer(true); }
  function openEntry(entry: MemoryEntry) { setSelected(entry); setTitle(entry.title); setText(entry.text); setTab(0); setDrawer(true); }
  async function mutate(action: string) {
    const project = workspace?.active_project.path;
    if (!project) return;
    setBusy(true);
    await act(async () => {
      const fields = action === 'propose' ? { title, text, kind }
        : action === 'update_settings' ? settings : { entry_id: selected?.id };
      const updated = await loadMemory(request<MemoryData>('/memory/mutate', { project, action, ...fields }));
      if (!updated) return;
      if (action === 'propose') {
        setTitle('');
        setText('');
      } else if (selected) {
        setSelected(updated.entries.find(entry => entry.id === selected.id) || null);
      }
    }, '记忆已更新');
    setBusy(false);
  }
  async function compress(auto: boolean) { setBusy(true); await act(async () => { const result = await request<{ block: Block; summary_origin: string }>('/context/compress', { block_ids: blocks, auto_7b: auto, ...(auto ? {} : { summary }) }); setOrigin(result.summary_origin); setBlocks([]); setSummary(''); await reload(); }, '分层摘要已生成'); setBusy(false); }
  const layerNodes = nodes.filter(n=>(n.type==='folder'||visible.has(n.id)) && !chain(n,nodes).some(a=>a.data.folded));
  const reading = drawer && tab !== 0;
  function showView(next: 'canvas' | 'list' | 'context' | 'private') {
    if (next === 'canvas' || next === 'list') {
      setList(next === 'list'); setTab(0); setDrawer(false);
    } else {
      setTab(next === 'context' ? 1 : 2); setDrawer(true);
    }
  }
  return <div className="memory-workspace">
    <nav className="memory-views atlas-nav" aria-label={uiText("记忆视图")}>
      <button aria-pressed={!reading && !list} onClick={() => showView('canvas')}><LayoutGrid size={14}/>{uiText("画布")}</button>
      <button aria-pressed={!reading && list} onClick={() => showView('list')}><List size={14}/>{uiText("列表")}</button>
      <button title={uiText("上下文档案与规则")} aria-pressed={reading && tab === 1} onClick={() => showView('context')}><Archive size={14}/>{uiText("上下文")}</button>
      <button aria-pressed={reading && tab === 2} onClick={() => showView('private')}>{uiText("私有笔记")}</button>
      {!reading && !list && layerNodes.length > 0 && <button className="layer-toggle" aria-pressed={layers} onClick={() => setLayers(!layers)}>{uiText("图层")}</button>}
    </nav>
    <div className={'context-layout studio' + (reading ? ' reading-memory' : '')}>{!reading && !list && layers && layerNodes.length > 0 && <aside className="studio-layers"><h3>{uiText("图层")}</h3>{layerNodes.map(n=><div key={n.id} style={{paddingLeft:Math.min(4,chain(n,nodes).length)*9}}>
      {n.type==='folder' && <button aria-label={uiText("展开或折叠分组")} onClick={()=>{checkpoint();setNodes(all=>all.map(x=>x.id===n.id?{...x,data:{...x.data,folded:!x.data.folded}}:x));changed();}}>{n.data.folded?'▸':'▾'}</button>}
      <button onClick={()=>{const pos=absolute(n,nodes);void instance.current?.setCenter(pos.x+95,pos.y+45,{zoom:1,duration:200});if(n.type==='memory')openEntry(n.data.entry as MemoryEntry);}}>{frameLabel(n.id,String(n.data.label || (n.data.entry as MemoryEntry)?.title))}</button></div>)}</aside>}
    <div className="canvas-main" hidden={reading}><div className="canvas-toolbar"><div className="segmented">{[['active', '有效'], ['candidate', '待确认'], ['discarded', '回收区'], ['all', '全部']].map(([id, label]) => <button key={id} className={stage === id ? 'active' : ''} onClick={() => setStage(id)}>{uiText(label)}</button>)}</div><div className="search-field"><Search size={13}/><input placeholder={uiText("搜索记忆…")} aria-label={uiText("搜索记忆")} value={query} onChange={e => setQuery(e.target.value)}/></div><button className="primary" onClick={newMemory}><Plus size={13}/>{uiText("新建记忆")}</button><AgentMemory key={workspace?.active_project.path} project={workspace?.active_project.path} onImport={async()=>{setStage('candidate');await reload();}}/><button onClick={() => setImporting(true)}><Upload size={13}/>{uiText("导入共享记忆")}</button></div>{list ? <div className="memory-table scroll"><table><thead><tr><th>{uiText("标题")}</th><th>{uiText("类型")}</th><th>{uiText("状态")}</th><th>{uiText("更新时间")}</th><th>{uiText("常驻")}</th></tr></thead><tbody>{filtered.map(e => <tr key={e.id} tabIndex={0} onClick={() => openEntry(e)} onKeyDown={event => { if (event.key === 'Enter') openEntry(e); }}><td>{e.title}</td><td>{e.kind}</td><td><Badge state={e.stage}/></td><td>{e.updated_at ? new Date(e.updated_at).toLocaleString(uiLocale()) : '—'}</td><td>{e.pinned ? <Pin size={14}/> : '—'}</td></tr>)}</tbody></table>{!filtered.length && emptyMemoryView()}</div> : <ReactFlow<Node,Edge> onInit={flow=>{instance.current=flow;}} nodesDraggable={tool==="select"} panOnDrag={tool==="hand" ? true : [1,2]} selectionOnDrag={tool==="select"} onNodeDragStart={checkpoint} nodes={nodes.map(n => ({ ...n, hidden: (n.type !== 'folder' && !visible.has(n.id)) || chain(n,nodes).some(a=>a.data.folded) }))} edges={edges} nodeTypes={nodeTypes} onNodesChange={changes => { setNodes(all => applyNodeChanges(changes, all)); if (changes.some(c => c.type === 'dimensions' && c.resizing === false)) changed(); if (changes.some(c => ['position', 'remove', 'add', 'replace'].includes(c.type))) changed(); }} onEdgesChange={changes => { setEdges(all => applyEdgeChanges(changes, all)); if (changes.some(c => c.type !== 'select')) changed(); }} onConnect={connection => { checkpoint(); setEdges(all => addEdge(connection, all)); changed(); }} onNodeClick={(_, node) => { if (node.type === 'memory') openEntry(node.data.entry as MemoryEntry); }} onNodeDragStop={(_,node)=>{setNodes(all=>reparent(node,all));changed();}} minZoom={0.25} maxZoom={2} fitView fitViewOptions={{ padding: 0.3 }} deleteKeyCode={['Backspace', 'Delete']} proOptions={{ hideAttribution: true }}><Background variant={BackgroundVariant.Dots} gap={22} size={1}/><Controls showInteractive={false}/></ReactFlow>}{!list && !filtered.length && <div className="canvas-empty">{emptyMemoryView()}</div>}<div className="canvas-footer">{!list && <><button aria-pressed={tool==='select'} onClick={()=>setTool('select')}>{uiText("选择 V")}</button><button aria-pressed={tool==='hand'} onClick={()=>setTool('hand')}>{uiText("抓手 H")}</button><button disabled={!memory} onClick={()=>{if(!memory)return;checkpoint();const organized=initialLayout(memory.entries,workspace?.active_project.name || "当前项目");const ids=new Set(organized.map(n=>n.id));setNodes(organized);setEdges(old=>old.filter(e=>ids.has(e.source)&&ids.has(e.target)));changed();requestAnimationFrame(()=>void instance.current?.fitView({padding:.15}));}}>{uiText("按来源整理")}</button><button disabled={!history.current.length} onClick={()=>travel(true)}>{uiText("撤销")}</button><button disabled={!future.current.length} onClick={()=>travel(false)}>{uiText("重做")}</button></>}<span>{filtered.length}{uiText(" 条记忆 ·")}{edges.length}{uiText(" 条连接")}</span><button disabled={!memory} onClick={() => { checkpoint(); const id = `folder-${crypto.randomUUID()}`; setNodes(all => [{ id, type: 'folder', position: { x: 40 + all.filter(n => n.type === 'folder').length * 40, y: 80 }, data: { label: `记忆分组 ${all.filter(n => n.type === 'folder').length + 1}` }, style: { width: 560, height: 380 }, zIndex: -1 }, ...all]); changed(); }}><FolderPlus size={13}/>{uiText("新建文件夹容器")}</button><button disabled={!memory} className="save-status" onClick={() => persist(layoutRef.current)}>{uiText(saveStatus)}</button></div></div>{drawer && <aside className="context-drawer" style={reading ? undefined : {width}}>{!reading && <ResizeHandle onDelta={d=>setWidth(w=>{const value=Math.max(250,Math.min(580,w-d));saveLocal('studio-inspector',value);return value;})}/>}<div className="pane-heading"><strong>{tab===2?uiText('AI 私有笔记'):tab === 0 ? uiText('记忆与节点详情') : uiText('上下文档案与规则')}</strong>{!reading && <button className="icon-button" aria-label={uiText("关闭详情")} onClick={() => setDrawer(false)}><X size={15}/></button>}</div><div className="scroll padded">{tab===0 && <SourceDetails entry={selected} entries={memory?.entries || []}/>} {tab===2 ? <PrivateNotes onPropose={reload}/> : tab === 0 ? <><div className="stack"><label>{uiText("记忆标题")}<input value={title} readOnly={!!selected} placeholder={uiText("例如：项目使用独立 Python 环境")} onChange={e => setTitle(e.target.value)}/></label>{!selected && <label>{uiText("类型")}<select value={kind} onChange={e => setKind(e.target.value)}><option value="fact">{uiText("事实")}</option><option value="decision">{uiText("决策")}</option><option value="agreement">{uiText("约定")}</option><option value="lesson">{uiText("经验")}</option><option value="risk">{uiText("风险")}</option><option value="preference">{uiText("偏好")}</option></select></label>}<label>{uiText("内容")}<textarea className="select-text" rows={8} readOnly={!!selected} value={text} onChange={e => setText(e.target.value)} placeholder={uiText("记录事实、来源与适用边界…")}/></label>{selected ? <><Badge state={selected.stage}/><small>{uiText("来源：")}{selected.pool_source ? uiText(sourceLabel(selected.pool_source.scope)) : uiText('当前项目')}</small>{selected.stage === 'active' && <ShareMemory key={selected.id} entry={selected}/>}<div className="row wrap"><button disabled={busy || selected.stage === 'active' || selected.stage === 'discarded'} onClick={() => void mutate('confirm')}><Check size={13}/>{uiText("确认生效")}</button><button disabled={busy} onClick={() => void mutate(selected.pinned ? 'unpin' : 'pin')}><Pin size={13}/>{selected.pinned ? uiText('取消常驻') : uiText('常驻钉住')}</button><button disabled={busy} className={selected.stage === 'discarded' ? '' : 'danger'} onClick={() => void mutate(selected.stage === 'discarded' ? 'restore' : 'discard')}>{selected.stage === 'discarded' ? uiText('恢复记忆') : uiText('软废弃')}</button></div><small className="muted">{uiText("修改内容请新建记忆，以保留既有记录和版本。")}</small></> : <button className="primary" disabled={busy || !title.trim() || !text.trim()} onClick={() => void mutate('propose')}>{uiText("保存项目记忆")}</button>}</div><div className="settings-section"><h3>{uiText("保留与版本策略")}</h3><div className="form-grid"><label>{uiText("保留天数")}<input type="number" min={1} value={settings.retention_days} onChange={e => setSettings({ ...settings, retention_days: Math.max(1, Number(e.target.value)) })}/></label><label>{uiText("版本控制")}<select value={settings.version_control} onChange={e => setSettings({ ...settings, version_control: e.target.value })}><option value="git">Git</option><option value="snapshot">{uiText("快照")}</option><option value="none">{uiText("不保留版本")}</option></select></label></div><button disabled={busy} onClick={() => void mutate('update_settings')}>{uiText("保存策略")}</button></div></> : <div className="context-reader"><nav aria-label={uiText("上下文内容")}>
      {[['context-blocks','分层档案'],['context-capture','归档原文'],['context-rules','项目规则']].map(([id,label]) =>
        <button key={id} onClick={() => { const target = document.getElementById(id); if (target instanceof HTMLDetailsElement) target.open = true; target?.focus({preventScroll:true}); target?.scrollIntoView({block:'start'}); }}>{uiText(label)}</button>)}
      </nav><div>{workspace?.active_project.path && <ProjectArchive key={workspace.active_project.path} kind="memory" project={workspace.active_project.path}/>}<div className="section-heading" id="context-blocks" tabIndex={-1}><strong>{uiText("分层上下文档案")}</strong><span className="count">{memory?.context_blocks.length || 0}</span></div><div className="block-list">{[...(memory?.context_blocks || [])].sort((a, b) => a.tier - b.tier).map(b => <div className="block-row" key={b.id}><label><input type="checkbox" checked={blocks.includes(b.id)} onChange={e => setBlocks(all => e.target.checked ? [...all, b.id] : all.filter(id => id !== b.id))}/><strong>L{b.tier}</strong><span>{numberChars(b.chars)}{uiText(" 字符")}</span></label><p>{b.content.slice(0, 160)}</p><button onClick={() => void act(async () => { const result = await request<{ expanded: unknown }>(`/context/expand?block_id=${enc(b.id)}&task_id=${enc(b.task_id || '')}`); setExpanded(typeof result.expanded === 'string' ? result.expanded : JSON.stringify(result.expanded, null, 2)); })}>{uiText("逐字回溯原文")}</button></div>)}</div><p className="small muted">{uiText("已选")}{blocks.length}{uiText(" 块 ·")}{numberChars((memory?.context_blocks || []).filter(b => blocks.includes(b.id)).reduce((n, b) => n + b.chars, 0))}{uiText(" 字符")}</p><button className="primary full" disabled={busy || !blocks.length} onClick={() => void compress(true)}><Sparkles size={14}/>{busy ? uiText('正在处理…') : uiText('本地 7B 自动生成分层摘要')}</button><textarea className="full manual-summary" rows={3} placeholder={uiText("或填写人工摘要…")} value={summary} onChange={e => setSummary(e.target.value)}/><button disabled={busy || !blocks.length || !summary.trim()} onClick={() => void compress(false)}>{uiText("保存人工摘要")}</button>{origin && <p className="small muted">{uiText("摘要来源：")}<code>{origin}</code></p>}{expanded && <details open className="expanded-source"><summary>{uiText("原文回溯")}<button className="icon-button" onClick={() => setExpanded('')}><X size={12}/></button></summary><pre className="select-text">{expanded}</pre></details>}<details className="settings-section" id="context-capture" tabIndex={-1}><summary>{uiText("新增上下文归档")}</summary><textarea rows={4} placeholder={uiText("粘贴需要归档的原文…")} value={capture} onChange={e => setCapture(e.target.value)}/><button disabled={!capture.trim() || busy} onClick={() => void act(async () => { await request('/context/capture', { content: capture, source_label: '用户归档' }); setCapture(''); await reload(); }, '原文已归档')}>{uiText("保存原文")}</button></details><div className="settings-section" id="context-rules" tabIndex={-1}><h3>.workbench/rules.md</h3><span className="muted small">{uiText("规则继承来源 ·")}{rules?.rules.directory || '.'}</span><pre className="rules-code select-text">{JSON.stringify(rules?.rules.sources || {}, null, 2)}</pre><pre className="rules-code select-text">{JSON.stringify(rules?.rules.values || {}, null, 2)}</pre><h3>{uiText("Python 环境复用策略")}</h3><p>{rules?.env.strategy || uiText('尚未读取环境策略')}</p><code className="path-text select-text">{rules?.env.python_executable || uiText('未指定解释器')}</code></div></div></div>}</div></aside>}{importing && <ImportPool close={() => setImporting(false)} done={reload}/>}</div></div>;
}
function numberChars(n: number) { return n.toLocaleString(uiLocale()); }
function sourceLabel(scope?: string) {
  return scope === 'parent' ? '上级目录定向分享' : scope === 'public' ? '公共池' : scope === 'local' ? '项目共享池' : '旧共享池（来源未分层）';
}

function ShareMemory({ entry }: { entry: MemoryEntry }) {
  const { data, act } = useWorkbench();
  const [target, setTarget] = useState('child'), [child, setChild] = useState(''), [busy, setBusy] = useState(false);
  async function share() {
    setBusy(true);
    await act(() => request('/memory/share', { project: data?.active_project.path, entry_id: entry.id, scope: target, child: child.trim() }), '记忆已分享，接收项目可选择导入');
    setBusy(false);
  }
  return <><button disabled={busy || !data} onClick={async () => {
    setBusy(true);
    await act(() => request('/memory/task-context', { project: data?.active_project.path, entry_id: entry.id }), '已加入本项目，创建任务时可选择此上下文');
    setBusy(false);
  }}>{uiText("加入可选任务上下文")}</button><details><summary>{uiText("分享这条记忆")}</summary><div className="stack">
    <label>{uiText("接收范围")}<select value={target} onChange={e => setTarget(e.target.value)}><option value="child">{uiText("指定直接子项目")}</option><option value="public">{uiText("公共池（所有项目可导入）")}</option></select></label>
    {target === 'child' && <label>{uiText("子项目目录名")}<input value={child} placeholder={uiText("例如 sample-app")} onChange={e => setChild(e.target.value)}/></label>}
    <button disabled={busy || !data || (target === 'child' && !child.trim())} onClick={() => void share()}>{uiText("分享此条记忆")}</button>
  </div></details></>;
}

type PoolNode = { path?: string; title?: string; type?: string; error?: string; children?: PoolNode[] };
function poolPaths(tree: PoolNode): PoolNode[] {
  return tree.type === 'entry' ? (tree.error ? [] : [tree]) : (tree.children || []).flatMap(poolPaths);
}

function ImportPool({ close, done }: { close: () => void; done: () => Promise<void> }) {
  const { act, notify, data } = useWorkbench();
  const [scope, setScope] = useState('parent'), [items, setItems] = useState<PoolNode[]>([]), [paths, setPaths] = useState<string[]>([]);
  const [busy, setBusy] = useState(false), [scanned, setScanned] = useState(false);
  const project = data?.active_project.path || '';
  async function scan() {
    setBusy(true); setScanned(false); setItems([]); setPaths([]);
    await act(async () => {
      const result = await request<{tree: PoolNode}>(`/memory/scan-pool?scope=${scope}&project=${enc(project)}`);
      setItems(poolPaths(result.tree)); setScanned(true);
    });
    setBusy(false);
  }
  async function copy() {
    setBusy(true);
    const result = await act(() => request<{imported:number}>('/memory/import-pool', { scope, project, paths }));
    if (result) { await done(); notify(`已复制导入 ${result.imported} 项`); close(); }
    setBusy(false);
  }
  return <Modal title={uiText("导入共享记忆")} close={close}><p>{uiText("选中的记忆将复制到「")}{data?.active_project.name}{uiText("」，保留来源。")}</p>
    <div className="row"><select aria-label={uiText("记忆来源")} disabled={busy} value={scope} onChange={e => { setScope(e.target.value); setItems([]); setPaths([]); setScanned(false); }}>
      <option value="parent">{uiText("上级目录分享给本项目")}</option><option value="public">{uiText("公共池")}</option><option value="local">{uiText("本项目旧共享池")}</option>
    </select><button disabled={busy || !project} onClick={() => void scan()}>{uiText("查看条目")}</button></div>
    <div className="picker-list">{items.map(item => <label key={item.path}><input type="checkbox" checked={paths.includes(item.path!)} onChange={e => setPaths(all => e.target.checked ? [...all,item.path!] : all.filter(p => p !== item.path))}/><span><strong>{item.title}</strong><small>{item.path}</small></span></label>)}{scanned && !items.length && <p>{uiText("此来源暂无可导入条目。")}</p>}</div>
    <button className="primary full" disabled={busy || !paths.length} onClick={() => void copy()}>{uiText("复制导入")}{paths.length}{uiText(" 项")}</button>
  </Modal>;
}
