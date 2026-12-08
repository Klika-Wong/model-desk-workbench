import { useCallback, useEffect, useRef, useState } from 'react';
import { ReactFlow, Background, BackgroundVariant, Controls, Handle, Position, addEdge, applyEdgeChanges, applyNodeChanges, type Node, type Edge, type NodeProps, type ReactFlowInstance } from '@xyflow/react';
import { Archive, Check, FileText, FolderPlus, LayoutGrid, List, Pin, Plus, Search, Sparkles, Upload, X } from 'lucide-react';
import { useWorkbench } from '../store';
import { AgentMemory, SourceDetails } from './AgentMemory';
import ProjectArchive from './ProjectArchive';
import { PrivateNotes } from './PrivateNotes';
import { Frame, chain, initialLayout, reparent, absolute } from './MemoryFrames';
import { enc, request, readLocal, saveLocal } from '../api/client';
import type { Block, FileTree, MemoryEntry } from '../types/v6';
import { Badge, Empty, Modal, ResizeHandle } from './ui';
type MemoryData = { entries: MemoryEntry[]; settings: { retention_days: number; version_control: string }; canvas_layout?: { version: number; nodes: Node[]; edges: Edge[] }; context_blocks: Block[] };
const kinds:Record<string,string>={fact:'事实',decision:'决策',agreement:'约定',lesson:'经验',risk:'风险',preference:'偏好'};
function MemoryNode({ data }: NodeProps) { const entry = data.entry as MemoryEntry | undefined; return <div className="memory-node"><Handle type="target" position={Position.Left}/><div className="row spread"><span className="node-kind"><FileText size={12}/>{kinds[entry?.kind || ''] || entry?.kind || '记忆'}</span>{entry?.pinned && <Pin size={12}/>}</div><strong>{entry?.title || String(data.label || '记忆节点')}</strong><p>{entry?.text.startsWith(entry.title+'\n') ? entry.text.slice(entry.title.length).trimStart() : entry?.text || ''}</p><div className="row spread"><Badge state={entry?.stage || 'candidate'}/><small>{entry?.updated_at ? new Date(entry.updated_at).toLocaleDateString('zh-CN') : ''}</small></div><Handle type="source" position={Position.Right}/></div>; }
const nodeTypes = { memory: MemoryNode, folder: Frame };
export default function ContextStudio() {
  const { act, notify, epoch, data: workspace } = useWorkbench(); const [memory, setMemory] = useState<MemoryData | null>(null), [nodes, setNodes] = useState<Node[]>([]), [edges, setEdges] = useState<Edge[]>([]), [stage, setStage] = useState('active'), [query, setQuery] = useState(''), [list, setList] = useState(false), [drawer, setDrawer] = useState(false), [tab, setTab] = useState(0), [selected, setSelected] = useState<MemoryEntry | null>(null), [title, setTitle] = useState(''), [text, setText] = useState(''), [kind, setKind] = useState('fact'), [settings, setSettings] = useState({ retention_days: 30, version_control: 'git' }), [blocks, setBlocks] = useState<string[]>([]), [summary, setSummary] = useState(''), [expanded, setExpanded] = useState(''), [rules, setRules] = useState<FileTree | null>(null), [importing, setImporting] = useState(false), [busy, setBusy] = useState(false), [saveStatus, setSaveStatus] = useState('布局已同步'), [dirty, setDirty] = useState(0), [origin, setOrigin] = useState(''), [capture, setCapture] = useState('');
  const instance=useRef<Pick<ReactFlowInstance,"setCenter"|"fitView">|null>(null);
  const [tool,setTool]=useState<'select'|'hand'>('select');
  const [layers,setLayers]=useState(true);
  const [width,setWidth]=useState(()=>readLocal('studio-inspector',320));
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
  const reload = useCallback(async () => {
    await loadMemory(request<MemoryData>('/memory?stage=all&q='));
  }, [loadMemory]);
  useEffect(() => { void act(reload); void act(async () => setRules(await request<FileTree>('/files/tree?only_changed=false'))); return () => { generation.current++; }; }, [act, reload, epoch]);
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
  const persist = useCallback((layout: { nodes: Node[]; edges: Edge[] }) => { const clean = { version: 1, nodes: layout.nodes.map(({ selected: _selected, dragging: _dragging, hidden: _hidden, ...node }) => ({...node,data:node.type==="memory"?{}:node.data})), edges: layout.edges.map(({ selected: _selected, hidden: _hidden, ...edge }) => edge) }; saveQueue.current = saveQueue.current.then(async () => { await request('/memory/canvas', { layout: clean, project: workspace?.active_project.path }); setSaveStatus('布局已同步'); }).catch(e => { setSaveStatus('保存失败，点击重试'); notify(e.message, true); }); }, [notify, workspace?.active_project.path]);
  useEffect(() => { if (!dirty) return; setSaveStatus('正在保存布局…'); const timer = window.setTimeout(() => persist(layoutRef.current), 650); return () => clearTimeout(timer); }, [dirty, persist]);

  const changed = () => setDirty(v => v + 1);
  const filtered = (memory?.entries || []).filter(e => (stage === 'all' || (stage === 'candidate' ? ['candidate', 'needs_review'].includes(e.stage) : e.stage === stage)) && `${e.title} ${e.text}`.toLowerCase().includes(query.toLowerCase())); const visible = new Set(filtered.map(e => e.id));
  function newMemory() { setSelected(null); setTitle(''); setText(''); setTab(0); setDrawer(true); }
  function openEntry(entry: MemoryEntry) { setSelected(entry); setTitle(entry.title); setText(entry.text); setTab(0); setDrawer(true); }
  async function mutate(action: string) {
    setBusy(true);
    await act(async () => {
      const fields = action === 'propose' ? { title, text, kind }
        : action === 'update_settings' ? settings : { entry_id: selected?.id };
      const updated = await loadMemory(request<MemoryData>('/memory/mutate', { action, ...fields }));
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
  return <div className="context-layout studio">{!list && layers && <aside className="studio-layers"><h3>图层</h3><button className="private-entry" onClick={()=>{setDrawer(true);setTab(2);}}>AI 私有笔记</button>{nodes.filter(n=>(n.type==='folder'||visible.has(n.id)) && !chain(n,nodes).some(a=>a.data.folded)).map(n=><div key={n.id} style={{paddingLeft:Math.min(4,chain(n,nodes).length)*9}}>
      {n.type==='folder' && <button aria-label="展开或折叠分组" onClick={()=>{checkpoint();setNodes(all=>all.map(x=>x.id===n.id?{...x,data:{...x.data,folded:!x.data.folded}}:x));changed();}}>{n.data.folded?'▸':'▾'}</button>}
      <button onClick={()=>{const pos=absolute(n,nodes);void instance.current?.setCenter(pos.x+95,pos.y+45,{zoom:1,duration:200});if(n.type==='memory')openEntry(n.data.entry as MemoryEntry);}}>{String(n.data.label || (n.data.entry as MemoryEntry)?.title)}</button></div>)}</aside>}
    <div className="canvas-main"><div className="canvas-toolbar"><div className="segmented">{[['active', '有效'], ['candidate', '待确认'], ['discarded', '回收区'], ['all', '全部']].map(([id, label]) => <button key={id} className={stage === id ? 'active' : ''} onClick={() => setStage(id)}>{label}</button>)}</div><div className="search-field"><Search size={13}/><input placeholder="搜索记忆…" aria-label="搜索记忆" value={query} onChange={e => setQuery(e.target.value)}/></div><button className="primary" onClick={newMemory}><Plus size={13}/>新建记忆</button><AgentMemory key={workspace?.active_project.path} project={workspace?.active_project.path} onImport={async()=>{setStage('candidate');await reload();}}/><button onClick={() => setImporting(true)}><Upload size={13}/>导入共享记忆</button><button className="icon-button" title={list ? '画布视图' : '列表视图'} onClick={() => setList(!list)}>{list ? <LayoutGrid size={15}/> : <List size={15}/>}</button><button className="icon-button" title="上下文档案与规则" onClick={() => { setDrawer(true); setTab(1); }}><Archive size={15}/></button></div>{list ? <div className="memory-table scroll"><table><thead><tr><th>标题</th><th>类型</th><th>状态</th><th>更新时间</th><th>常驻</th></tr></thead><tbody>{filtered.map(e => <tr key={e.id} tabIndex={0} onClick={() => openEntry(e)} onKeyDown={event => { if (event.key === 'Enter') openEntry(e); }}><td>{e.title}</td><td>{e.kind}</td><td><Badge state={e.stage}/></td><td>{e.updated_at ? new Date(e.updated_at).toLocaleString('zh-CN') : '—'}</td><td>{e.pinned ? <Pin size={14}/> : '—'}</td></tr>)}</tbody></table>{!filtered.length && <Empty title="当前筛选下没有记忆">新建一条记忆，或导入共享记忆。</Empty>}</div> : <ReactFlow<Node,Edge> onInit={flow=>{instance.current=flow;}} nodesDraggable={tool==="select"} panOnDrag={tool==="hand" ? true : [1,2]} selectionOnDrag={tool==="select"} onNodeDragStart={checkpoint} nodes={nodes.map(n => ({ ...n, hidden: (n.type !== 'folder' && !visible.has(n.id)) || chain(n,nodes).some(a=>a.data.folded) }))} edges={edges} nodeTypes={nodeTypes} onNodesChange={changes => { setNodes(all => applyNodeChanges(changes, all)); if (changes.some(c => c.type === 'dimensions' && c.resizing === false)) changed(); if (changes.some(c => ['position', 'remove', 'add', 'replace'].includes(c.type))) changed(); }} onEdgesChange={changes => { setEdges(all => applyEdgeChanges(changes, all)); if (changes.some(c => c.type !== 'select')) changed(); }} onConnect={connection => { checkpoint(); setEdges(all => addEdge(connection, all)); changed(); }} onNodeClick={(_, node) => { if (node.type === 'memory') openEntry(node.data.entry as MemoryEntry); }} onNodeDragStop={(_,node)=>{setNodes(all=>reparent(node,all));changed();}} minZoom={0.25} maxZoom={2} fitView fitViewOptions={{ padding: 0.3 }} deleteKeyCode={['Backspace', 'Delete']} proOptions={{ hideAttribution: true }}><Background variant={BackgroundVariant.Dots} gap={22} size={1}/><Controls showInteractive={false}/></ReactFlow>}{!list && !filtered.length && <div className="canvas-empty"><Archive size={32}/><h2>此筛选下没有记忆</h2><button onClick={newMemory}><Plus size={14}/>添加第一条记忆</button></div>}<div className="canvas-footer">{!list && <><button aria-pressed={layers} onClick={()=>setLayers(!layers)}>图层</button><button aria-pressed={tool==='select'} onClick={()=>setTool('select')}>选择 V</button><button aria-pressed={tool==='hand'} onClick={()=>setTool('hand')}>抓手 H</button><button disabled={!memory} onClick={()=>{if(!memory)return;checkpoint();const organized=initialLayout(memory.entries,workspace?.active_project.name || "当前项目");const ids=new Set(organized.map(n=>n.id));setNodes(organized);setEdges(old=>old.filter(e=>ids.has(e.source)&&ids.has(e.target)));changed();requestAnimationFrame(()=>void instance.current?.fitView({padding:.15}));}}>按来源整理</button><button disabled={!history.current.length} onClick={()=>travel(true)}>撤销</button><button disabled={!future.current.length} onClick={()=>travel(false)}>重做</button></>}<span>{filtered.length} 条记忆 · {edges.length} 条连接</span><button onClick={() => { checkpoint(); const id = `folder-${crypto.randomUUID()}`; setNodes(all => [{ id, type: 'folder', position: { x: 40 + all.filter(n => n.type === 'folder').length * 40, y: 80 }, data: { label: `记忆分组 ${all.filter(n => n.type === 'folder').length + 1}` }, style: { width: 560, height: 380 }, zIndex: -1 }, ...all]); changed(); }}><FolderPlus size={13}/>新建文件夹容器</button><button className="save-status" onClick={() => persist(layoutRef.current)}>{saveStatus}</button></div></div>{drawer && <aside className="context-drawer" style={{width}}><ResizeHandle onDelta={d=>setWidth(w=>{const value=Math.max(250,Math.min(580,w-d));saveLocal('studio-inspector',value);return value;})}/><SourceDetails entry={tab===0 ? selected : null} entries={memory?.entries || []}/><div className="pane-heading"><strong>{tab===2?'AI 私有笔记':tab === 0 ? '记忆与节点详情' : '上下文档案与规则'}</strong><button className="icon-button" aria-label="关闭详情" onClick={() => setDrawer(false)}><X size={15}/></button></div><div className="tabbar"><button className={tab === 0 ? 'active' : ''} onClick={() => setTab(0)}>记忆与节点详情</button><button className={tab === 1 ? 'active' : ''} onClick={() => setTab(1)}>上下文与 7B 压缩</button><button className={tab===2?"active":""} onClick={()=>setTab(2)}>私有</button></div><div className="scroll padded">{tab===2 ? <PrivateNotes onPropose={reload}/> : tab === 0 ? <><div className="stack"><label>记忆标题<input value={title} readOnly={!!selected} placeholder="例如：项目使用独立 Python 环境" onChange={e => setTitle(e.target.value)}/></label>{!selected && <label>类型<select value={kind} onChange={e => setKind(e.target.value)}><option value="fact">事实</option><option value="decision">决策</option><option value="agreement">约定</option><option value="lesson">经验</option><option value="risk">风险</option><option value="preference">偏好</option></select></label>}<label>内容<textarea className="select-text" rows={8} readOnly={!!selected} value={text} onChange={e => setText(e.target.value)} placeholder="记录事实、来源与适用边界…"/></label>{selected ? <><Badge state={selected.stage}/><small>来源：{selected.pool_source ? sourceLabel(selected.pool_source.scope) : '当前项目'}</small>{selected.stage === 'active' && <ShareMemory key={selected.id} entry={selected}/>}<div className="row wrap"><button disabled={busy || selected.stage === 'active' || selected.stage === 'discarded'} onClick={() => void mutate('confirm')}><Check size={13}/>确认生效</button><button disabled={busy} onClick={() => void mutate(selected.pinned ? 'unpin' : 'pin')}><Pin size={13}/>{selected.pinned ? '取消常驻' : '常驻钉住'}</button><button disabled={busy} className={selected.stage === 'discarded' ? '' : 'danger'} onClick={() => void mutate(selected.stage === 'discarded' ? 'restore' : 'discard')}>{selected.stage === 'discarded' ? '恢复记忆' : '软废弃'}</button></div><small className="muted">修改内容请新建记忆，以保留既有记录和版本。</small></> : <button className="primary" disabled={busy || !title.trim() || !text.trim()} onClick={() => void mutate('propose')}>保存项目记忆</button>}</div><div className="settings-section"><h3>保留与版本策略</h3><div className="form-grid"><label>保留天数<input type="number" min={1} value={settings.retention_days} onChange={e => setSettings({ ...settings, retention_days: Math.max(1, Number(e.target.value)) })}/></label><label>版本控制<select value={settings.version_control} onChange={e => setSettings({ ...settings, version_control: e.target.value })}><option value="git">Git</option><option value="snapshot">快照</option><option value="none">不保留版本</option></select></label></div><button disabled={busy} onClick={() => void mutate('update_settings')}>保存策略</button></div></> : <>{workspace?.active_project.path && <ProjectArchive key={workspace.active_project.path} kind="memory" project={workspace.active_project.path}/>}<div className="section-heading"><strong>分层上下文档案</strong><span className="count">{memory?.context_blocks.length || 0}</span></div><div className="block-list">{[...(memory?.context_blocks || [])].sort((a, b) => a.tier - b.tier).map(b => <div className="block-row" key={b.id}><label><input type="checkbox" checked={blocks.includes(b.id)} onChange={e => setBlocks(all => e.target.checked ? [...all, b.id] : all.filter(id => id !== b.id))}/><strong>L{b.tier}</strong><span>{numberChars(b.chars)} 字符</span></label><p>{b.content.slice(0, 160)}</p><button onClick={() => void act(async () => { const result = await request<{ expanded: unknown }>(`/context/expand?block_id=${enc(b.id)}&task_id=${enc(b.task_id || '')}`); setExpanded(typeof result.expanded === 'string' ? result.expanded : JSON.stringify(result.expanded, null, 2)); })}>逐字回溯原文</button></div>)}</div><p className="small muted">已选 {blocks.length} 块 · {numberChars((memory?.context_blocks || []).filter(b => blocks.includes(b.id)).reduce((n, b) => n + b.chars, 0))} 字符</p><button className="primary full" disabled={busy || !blocks.length} onClick={() => void compress(true)}><Sparkles size={14}/>{busy ? '正在处理…' : '本地 7B 自动生成分层摘要'}</button><textarea className="full manual-summary" rows={3} placeholder="或填写人工摘要…" value={summary} onChange={e => setSummary(e.target.value)}/><button disabled={busy || !blocks.length || !summary.trim()} onClick={() => void compress(false)}>保存人工摘要</button>{origin && <p className="small muted">摘要来源：<code>{origin}</code></p>}{expanded && <details open className="expanded-source"><summary>原文回溯 <button className="icon-button" onClick={() => setExpanded('')}><X size={12}/></button></summary><pre className="select-text">{expanded}</pre></details>}<details className="settings-section"><summary>新增上下文归档</summary><textarea rows={4} placeholder="粘贴需要归档的原文…" value={capture} onChange={e => setCapture(e.target.value)}/><button disabled={!capture.trim() || busy} onClick={() => void act(async () => { await request('/context/capture', { content: capture, source_label: '用户归档' }); setCapture(''); await reload(); }, '原文已归档')}>保存原文</button></details><div className="settings-section"><h3>.workbench/rules.md</h3><span className="muted small">规则继承来源 · {rules?.rules.directory || '.'}</span><pre className="rules-code select-text">{JSON.stringify(rules?.rules.sources || {}, null, 2)}</pre><pre className="rules-code select-text">{JSON.stringify(rules?.rules.values || {}, null, 2)}</pre><h3>Python 环境复用策略</h3><p>{rules?.env.strategy || '尚未读取环境策略'}</p><code className="path-text select-text">{rules?.env.python_executable || '未指定解释器'}</code></div></>}</div></aside>}{importing && <ImportPool close={() => setImporting(false)} done={reload}/>}</div>;
}
function numberChars(n: number) { return n.toLocaleString('zh-CN'); }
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
  }}>加入可选任务上下文</button><details><summary>分享这条记忆</summary><div className="stack">
    <label>接收范围<select value={target} onChange={e => setTarget(e.target.value)}><option value="child">指定直接子项目</option><option value="public">公共池（所有项目可导入）</option></select></label>
    {target === 'child' && <label>子项目目录名<input value={child} placeholder="例如 website-review-platform" onChange={e => setChild(e.target.value)}/></label>}
    <button disabled={busy || !data || (target === 'child' && !child.trim())} onClick={() => void share()}>分享此条记忆</button>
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
  return <Modal title="导入共享记忆" close={close}><p>选中的记忆将复制到「{data?.active_project.name}」，保留来源。</p>
    <div className="row"><select aria-label="记忆来源" disabled={busy} value={scope} onChange={e => { setScope(e.target.value); setItems([]); setPaths([]); setScanned(false); }}>
      <option value="parent">上级目录分享给本项目</option><option value="public">公共池</option><option value="local">本项目旧共享池</option>
    </select><button disabled={busy || !project} onClick={() => void scan()}>查看条目</button></div>
    <div className="picker-list">{items.map(item => <label key={item.path}><input type="checkbox" checked={paths.includes(item.path!)} onChange={e => setPaths(all => e.target.checked ? [...all,item.path!] : all.filter(p => p !== item.path))}/><span><strong>{item.title}</strong><small>{item.path}</small></span></label>)}{scanned && !items.length && <p>此来源暂无可导入条目。</p>}</div>
    <button className="primary full" disabled={busy || !paths.length} onClick={() => void copy()}>复制导入 {paths.length} 项</button>
  </Modal>;
}
