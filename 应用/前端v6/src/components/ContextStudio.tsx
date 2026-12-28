import MemoryFilters from './MemoryFilters';
import './memory-studio.css';
import MemoryVersions, {type Version} from './MemoryVersions';
import { uiText, uiLocale } from '../i18n';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Node, Edge, ReactFlowInstance, Viewport } from '@xyflow/react';
import MemoryLayers from './MemoryLayers';
import { canvasSnapshot, type Layout } from './CanvasHistory';
import {kinds} from './memoryKinds';
import { Archive, Check, FileText, FolderPlus, LayoutGrid, List, Pin, Plus, Sparkles, Upload, X } from 'lucide-react';
import { useWorkbench } from '../store';
import { AgentMemory, SourceDetails } from './AgentMemory';
import ProjectArchive from './ProjectArchive';
import { PrivateNotes } from './PrivateNotes';
import { frameLabel, frameInfo, initialLayout, absolute } from './MemoryFrames';
import { enc, request, readLocal, saveLocal } from '../api/client';
import type { Block, FileTree, MemoryEntry } from '../types/v6';
import { Badge, Empty, Modal, ResizeHandle } from './ui';
type MemoryData = { counts?: Record<string,number>; view: 'list' | 'canvas'; count: number; total: number; limit: number; offset: number; entries: MemoryEntry[]; settings: { retention_days: number; version_control: string }; canvas_layout?: { version: number; nodes: Node[]; edges: Edge[] }; };
type MemoryDetail = MemoryEntry & { body?: string; scope?: string; seq?: number };
const MemoryCanvas = lazy(() => import('./MemoryCanvas'));
export default function ContextStudio() {
  const { act, notify, epoch, flushCanvas, data: workspace } = useWorkbench(); const [memory, setMemory] = useState<MemoryData | null>(null), [nodes, setNodes] = useState<Node[]>([]), [edges, setEdges] = useState<Edge[]>([]), [stage, setStage] = useState('active'), [query, setQuery] = useState(''), [mode, setMode] = useState<'auto' | 'list' | 'canvas'>('auto'), [drawer, setDrawer] = useState(false), [tab, setTab] = useState(0), [selected, setSelected] = useState<MemoryDetail | null>(null), [title, setTitle] = useState(''), [text, setText] = useState(''), [kind, setKind] = useState('fact'), [settings, setSettings] = useState({ retention_days: 30, version_control: 'git' }), [blocks, setBlocks] = useState<string[]>([]), [summary, setSummary] = useState(''), [expanded, setExpanded] = useState(''), [rules, setRules] = useState<Pick<FileTree,'rules'|'env'> | null>(null), [importing, setImporting] = useState(false), [busy, setBusy] = useState(false), [saveStatus, setSaveStatus] = useState('布局已同步'), [dirty, setDirty] = useState(0), [origin, setOrigin] = useState(''), [capture, setCapture] = useState('');
  const viewport=useRef<Viewport|null>(null);
  const instance=useRef<Pick<ReactFlowInstance,"setCenter"|"fitView">|null>(null);
  const [tool,setTool]=useState<'select'|'hand'>('select');
  const reading = drawer && tab !== 0;
  const [canvasReady,setCanvasReady]=useState(false);
  const canvasActive = !reading && mode!=='list' && memory?.view === 'canvas';
  const [layers,setLayers]=useState(true);
  const [width,setWidth]=useState(()=>readLocal('studio-inspector',280));
  const history=useRef<Layout[]>([]), future=useRef<Layout[]>([]);
  // History contains geometry only. Undo uses live records, never stale preview text.
  const geometry = useRef(new WeakMap<Node, Node>());
  function checkpoint(){
    const step=canvasSnapshot(layoutRef.current,history.current.at(-1),geometry.current);
    history.current=[...history.current.slice(-29),step];
    future.current=[];
  }
  function travel(back:boolean){
    if(!canvasActive || !canvasReady || !initialized.current)return;
    const from=back?history:future, to=back?future:history, item=from.current.pop();
    if(!item)return;
    to.current.push(canvasSnapshot(layoutRef.current,item,geometry.current));
    const entries=new Map(memory?.entries.map(e=>[e.id,e]));
    const restored=item.nodes.flatMap(n=>{
      if(n.type!=='memory')return [n];
      const entry=entries.get(n.id);
      return entry ? [{...n,data:{entry}}] : [];
    });
    const ids=new Set(restored.map(n=>n.id));
    setNodes(restored);
    setEdges(item.edges.filter(e=>ids.has(e.source)&&ids.has(e.target)));
    changed();
  }
  useEffect(()=>{if(!canvasActive)return;const key=(e:KeyboardEvent)=>{if(e.isComposing || e.target instanceof HTMLElement && (e.target.closest('input,textarea,select,[role="dialog"]') || e.target.isContentEditable) || document.querySelector('[aria-modal=true]'))return;
    if(e.ctrlKey || e.metaKey){if(e.key.toLowerCase()==='z'){e.preventDefault();travel(!e.shiftKey);}return;}
    if(e.key.toLowerCase()==='h')setTool('hand');if(e.key.toLowerCase()==='v')setTool('select');};
    window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);},[canvasActive,canvasReady,memory]);
  const initialized = useRef(false), layoutRef = useRef({ nodes, edges }), saveQueue = useRef(Promise.resolve()), generation = useRef(0);
  layoutRef.current = { nodes, edges };
  const list = mode==='list' || memory?.view === 'list';
  const [page, setPage] = useState(0), [refresh, setRefresh] = useState(0);
  const [term, setTerm] = useState(''), [matches, setMatches] = useState<Set<string> | null>(null);
  const [versions,setVersions] = useState<Version[]>([]);
  const [related, setRelated] = useState<MemoryEntry[]>([]);
  const [contextBlocks, setContextBlocks] = useState<Block[]>([]);
  const detail = useRef<AbortController | null>(null);
  const cancelDetail = useCallback(() => { detail.current?.abort(); detail.current = null; }, []);
  useEffect(() => cancelDetail, [cancelDetail]);
  const releaseLayout = useCallback(() => {
    initialized.current=false;
    instance.current=null;
    geometry.current=new WeakMap();
    setCanvasReady(false);
    setNodes([]);
    setEdges([]);
    setMatches(null);
  },[]);
  const layoutIds=useRef<string[]>([]);
  const applyMemory = useCallback((result: MemoryData) => {
    // The parsed layout is only needed to seed nodes. Never keep a second graph.
    const {canvas_layout, ...pageData} = result;
    setMemory(pageData);
    setSettings(prev => prev.retention_days === result.settings.retention_days && prev.version_control === result.settings.version_control ? prev : result.settings);
    if (result.view === 'list') {
      if (initialized.current) releaseLayout();
      return;
    }
    const ids=result.entries.map(e=>e.id).sort();
    if(ids.length!==layoutIds.current.length || ids.some((id,i)=>layoutIds.current[i]!==id)) {
      history.current=[];future.current=[];layoutIds.current=ids;
    }
    const hadLayout = initialized.current;
    setNodes(previous => {
      const saved = hadLayout ? previous : canvas_layout?.nodes || [];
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
    if (!hadLayout) setEdges(canvas_layout?.edges || []);
    initialized.current = true;
    return result;
  }, [workspace?.active_project.path,releaseLayout]);
  const [loadFailed, setLoadFailed] = useState(false);
  const reload = useCallback(async () => { setRefresh(n => n + 1); }, []);
  const initialView = useRef<string | null>(null);
  const [fetching, setFetching] = useState(true);
  const readingContext = drawer && tab === 1;
  const [rulesOpen,setRulesOpen]=useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => { setTerm(query.trim()); setPage(0); }, query.trim() ? 160 : 0);
    return () => window.clearTimeout(timer);
  }, [query]);
  const filter = mode === 'canvas' ? '' : term;
  const status = mode === 'canvas' ? 'all' : stage;
  const table = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (reading) {initialView.current=null;return;}
    if (initialView.current === mode) { initialView.current = null; return; }
    const ctrl = new AbortController(), current = ++generation.current;
    setLoadFailed(false);
    setFetching(true);
    const url = '/memory?view=' + mode + '&stage=' + status + '&q=' + enc(filter) + '&offset=' + page;
    void request<MemoryData>(url, undefined, ctrl.signal).then(result => {
      if (ctrl.signal.aborted || current !== generation.current) return;
      setFetching(false);
      applyMemory(result);
      if (mode === 'auto') { initialView.current = result.view; setMode(result.view); }
      if (result.view === 'list') {
        if (table.current) table.current.scrollTop = 0;
        if (result.offset !== page) setPage(result.offset);
      }
    }).catch(e => {
      if (!ctrl.signal.aborted) { setLoadFailed(true); notify(e.message, true); }
    }).finally(() => { if (!ctrl.signal.aborted) setFetching(false); });
    return () => ctrl.abort();
  }, [applyMemory, mode, page, status, filter, refresh, notify, reading]);
  useEffect(() => {
    if (!canvasActive || !term) { setMatches(null); return; }
    const ctrl = new AbortController();
    void request<{ids:string[]}>('/memory?view=matches&q=' + enc(term), undefined, ctrl.signal)
      .then(res => { if (!ctrl.signal.aborted) setMatches(new Set(res.ids)); })
      .catch(e => { if (!ctrl.signal.aborted) { setMatches(new Set()); notify(e.message, true); } });
    return () => ctrl.abort();
  }, [memory, canvasActive, term, notify]);
  useEffect(() => {
    if (!readingContext) { setRulesOpen(false); setContextBlocks([]); setRules(null); setExpanded(''); return; }
    const ctrl = new AbortController();
    const fail = (e: Error) => { if (!ctrl.signal.aborted) notify(e.message, true); };
    void request<{context_blocks:Block[]}>('/memory?view=context', undefined, ctrl.signal)
      .then(r => { if (!ctrl.signal.aborted) setContextBlocks(r.context_blocks); }).catch(fail);
    return () => ctrl.abort();
  }, [readingContext, refresh, notify]);
  useEffect(() => {
    if (!readingContext || !rulesOpen) {setRules(null);return;}
    const ctrl = new AbortController();
    void request<FileTree>('/files/tree?only_changed=false', undefined, ctrl.signal)
      .then(res => { if (!ctrl.signal.aborted) setRules({rules:res.rules,env:res.env}); })
      .catch(error=>{if(!ctrl.signal.aborted)notify(error.message,true);});
    return () => ctrl.abort();
  }, [readingContext, rulesOpen, notify]);
  useEffect(() => {
    if (!drawer || importing) return;
    const onEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.isComposing && !document.querySelector('[aria-modal="true"]')) {
        dismiss();
        e.stopPropagation();
      }
    };
    document.addEventListener('keydown', onEscape);
    return () => document.removeEventListener('keydown', onEscape);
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
  // A slow disk can hold at most one write and the latest pending layout.
  const queued = useRef<{layout: typeof layoutRef.current; version:number} | null>(null);
  const writing = useRef(false);
  const persist = useCallback((layout: typeof layoutRef.current) => {
    const targetProject=workspace?.active_project.path;
    if(!targetProject || activeProjectRef.current!==targetProject)return;
    queued.current={layout,version:revision.current};
    if(writing.current)return;
    writing.current=true;
    const drain=async()=>{
      try {
        while(queued.current && activeProjectRef.current===targetProject){
          const {layout, version}=queued.current;
          queued.current=null;
          setSaveStatus('正在保存布局…');
          try {
            const clean = {
              version:1,
              nodes:layout.nodes.map(({selected,dragging,hidden,...node})=>
                ({...node,data:node.type==='memory'?{}:node.data})),
              edges:layout.edges.map(({selected,hidden,...edge})=>edge),
            };
            await request('/memory/canvas', {layout:clean,project:targetProject});
            savedRevision.current=version;
            if(activeProjectRef.current===targetProject && version===revision.current)
              setSaveStatus('布局已同步');
          } catch(error) {
            if(activeProjectRef.current===targetProject && !queued.current){
              setSaveStatus('保存失败，点击重试');
              notify((error as Error).message,true);
            }
          }
        }
      } finally {writing.current=false;}
    };
    saveQueue.current=drain();
  },[notify,workspace?.active_project.path]);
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
  const filtered = useMemo(() => {
    if (list) return memory?.entries || [];
    return (memory?.entries || []).filter(e =>
      (stage === 'all' || (stage === 'candidate' ? e.stage === 'candidate' || e.stage === 'needs_review' : e.stage === stage))
      && (!term || matches?.has(e.id)));
  }, [memory, stage, term, matches, list]);
  const visible = useMemo(() => new Set(filtered.map(e => e.id)), [filtered]);
  function emptyMemoryView() {
    if (!memory) return <Empty title={loadFailed ? uiText('项目记忆读取失败') : uiText('正在读取项目记忆…')}>
      {loadFailed && <button onClick={() => void act(reload)}>{uiText("重新读取")}</button>}
    </Empty>;
    if (!memory.count) return <Empty title={uiText("当前项目还没有项目记忆")}>
      <p>{uiText("可以新建项目决定，或导入已有记忆。项目规则可在「上下文」查看。")}</p>
      <button onClick={newMemory}><Plus size={14}/>{uiText("新建项目记忆")}</button>
    </Empty>;
    if (query.trim()) return <Empty title={uiText("当前筛选中没有匹配的记忆")}>
      <button onClick={() => setQuery('')}>{uiText("清除搜索")}</button>
    </Empty>;
    return <Empty title={uiText("当前状态下没有记忆")}>
      <button onClick={() => setStage('all')}>{uiText("查看全部")}{memory.count}{uiText(" 条记忆")}</button>
    </Empty>;
  }
  const [revisionSource,setRevisionSource] = useState<MemoryDetail | null>(null);
  const originalBody = revisionSource?.body ?? revisionSource?.text ?? '';
  function startDraft() {
    cancelDetail();
    // Keep a pending save from dismissing another draft opened in the meantime.
    detail.current = new AbortController();
    setRelated([]);
    setVersions([]);
    setSelected(null);
  }
  function beginRevision(entry: MemoryDetail) {
    startDraft();
    setRevisionSource(entry);
    setKind(entry.kind);
    setTitle(entry.title);
    setText(entry.body ?? entry.text);
  }
  function newMemory() {
    startDraft();
    setRevisionSource(null);
    setKind('fact');
    setTitle(''); setText(''); setTab(0); setDrawer(true);
  }
  async function openEntry(item: Pick<MemoryEntry,"id">) {
    cancelDetail();
    const ctrl = new AbortController();
    detail.current = ctrl;
    try {
      const {entry, related, versions} = await request<{entry:MemoryDetail;related:MemoryEntry[];versions?:Version[]}>(
        '/memory?view=detail&id=' + enc(item.id), undefined, ctrl.signal);
      if (ctrl.signal.aborted) return;
      setRevisionSource(null); setVersions(versions || []); setRelated(related); setSelected(entry); setTitle(entry.title); setText(entry.text); setTab(0); setDrawer(true);
    } catch (e) { if (!ctrl.signal.aborted) notify((e as Error).message, true); }
  }
  function dismiss() {
    cancelDetail(); setRevisionSource(null); setDrawer(false); setSelected(null); setTitle(''); setText(''); setRelated([]); setVersions([]);
  }
  const [savedAt, setSavedAt] = useState(0);
  useEffect(() => {
    if (!savedAt) return;
    const timer = window.setTimeout(() => setSavedAt(0), 3000);
    return () => window.clearTimeout(timer);
  }, [savedAt]);
  async function mutate(action: string, previous?:Version) {
    const project = workspace?.active_project.path;
    if (!project) return;
    const selection = detail.current;
    setSavedAt(0);
    setBusy(true);
    await act(async () => {
      const fields = action === 'propose' ? { title, text, kind }
        : previous ? {entry_id:previous.id,entry_seq:previous.seq,replacement_id:selected?.id,
          replacement_seq:selected?.seq}
        : action === 'update_settings' ? settings : { entry_id: selected?.id };
      await request('/memory/mutate', { project, action, ...fields, response: 'compact' });
      await reload();
      if (action === 'propose') {
        if (detail.current === selection && activeProjectRef.current === project) {
          setQuery(''); setPage(0); setStage(['fact','lesson'].includes(kind) ? 'active' : 'candidate'); dismiss();
        }
      } else if (selected) {
        if (detail.current === selection && selection && !selection.signal.aborted) await openEntry(selected);
      }
      if (activeProjectRef.current === project) setSavedAt(Date.now());
    });
    setBusy(false);
  }
  async function compress(auto: boolean) { setBusy(true); await act(async () => { const result = await request<{ block: Block; summary_origin: string }>('/context/compress', { block_ids: blocks, auto_7b: auto, ...(auto ? {} : { summary }) }); setOrigin(result.summary_origin); setBlocks([]); setSummary(''); await reload(); }, '分层摘要已生成'); setBusy(false); }
  const info = useMemo(() => frameInfo(canvasActive ? nodes : []), [canvasActive, nodes]);
  const layerNodes = useMemo(() => !canvasActive || !canvasReady || !layers ? [] : nodes.filter(n =>
    (n.type === 'folder' || visible.has(n.id)) && !info.get(n)!.folded), [canvasActive, canvasReady, layers, nodes, visible, info]);
  const locale = uiLocale();
  const canvasNodes = useMemo(() => !canvasActive ? [] : nodes.map(n => ({
    ...n,
    ...(n.type === 'memory' ? {initialWidth:214, initialHeight:148} : {}),
    ariaLabel: frameLabel(n.id, String(n.data.label || (n.data.entry as MemoryEntry)?.title || uiText("项目记忆"))),
    hidden: (n.type !== 'folder' && !visible.has(n.id)) || info.get(n)!.folded,
  })), [canvasActive, nodes, visible, info, locale]);
  const switchId=useRef(0);
  async function showView(next: 'canvas' | 'list' | 'context' | 'private') {
    const id=++switchId.current;
    if(canvasActive && next!=='canvas') {
      const flush=flushCanvas.current;
      if(flush && !await flush())return;
      if(id!==switchId.current || !activeProjectRef.current || savedRevision.current!==revision.current)return;
      releaseLayout();
      setMemory(null);
    }
    if (next === 'canvas' || next === 'list') {
      dismiss(); setTab(0); setPage(0); setMode(next);
    } else {
      dismiss(); setTab(next === 'context' ? 1 : 2); setDrawer(true);
    }
  }
  return <div className="memory-workspace">
    <nav className="memory-views atlas-nav" aria-label={uiText("记忆视图")}>
      <button data-view-canvas="true" aria-pressed={!reading && !list} onClick={() => showView('canvas')}><LayoutGrid size={14}/>{uiText("画布")}</button>
      <button aria-pressed={!reading && list} onClick={() => showView('list')}><List size={14}/>{uiText("列表")}</button>
      <button title={uiText("上下文档案与规则")} aria-pressed={reading && tab === 1} onClick={() => showView('context')}><Archive size={14}/>{uiText("上下文")}</button>
      <button aria-pressed={reading && tab === 2} onClick={() => showView('private')}>{uiText("私有笔记")}</button>
      <span role="status" className="memory-feedback">{savedAt ? uiText("记忆已更新") : ''}</span>
      {canvasActive && nodes.length > 0 && <button className="layer-toggle" aria-pressed={layers} onClick={() => setLayers(!layers)}>{uiText("图层")}</button>}
    </nav>
    <div className={'context-layout studio' + (reading ? ' reading-memory' : '')}>{layerNodes.length > 0 &&
      <MemoryLayers rows={layerNodes} info={info} toggle={n=>{
        checkpoint();
        setNodes(all=>all.map(x=>x.id===n.id?{...x,data:{...x.data,folded:!x.data.folded}}:x));
        changed();
      }} open={n=>{
        const pos=absolute(n,nodes);
        void instance.current?.setCenter(pos.x+95,pos.y+45,{zoom:1,duration:200});
        if(n.type==='memory')void openEntry(n.data.entry as MemoryEntry);
      }}/>}
    <div className="canvas-main" hidden={reading}><div className="canvas-toolbar">
        <div className="memory-actions">
          <button className="primary" onClick={newMemory}><Plus size={13}/>{uiText("新建记忆")}</button><AgentMemory key={workspace?.active_project.path} project={workspace?.active_project.path} onImport={async()=>{setQuery('');setPage(0);setStage('candidate');await reload();}}/><button onClick={() => setImporting(true)}><Upload size={13}/>{uiText("导入共享记忆")}</button>
        </div>
        <MemoryFilters counts={memory?.counts} stage={stage} query={query} search={setQuery}
          select={value=>{setPage(0); setStage(value);}}/>
      </div>{!reading && list ? <div ref={table} aria-busy={fetching} className="memory-table scroll"><table><thead><tr><th>{uiText("标题")}</th><th>{uiText("类型")}</th><th>{uiText("状态")}</th><th>{uiText("更新时间")}</th><th>{uiText("常驻")}</th></tr></thead><tbody>{filtered.map(e => <tr key={e.id} aria-current={e.id===selected?.id} tabIndex={0} onClick={() => openEntry(e)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') {event.preventDefault(); void openEntry(e);} }}><td>{e.title}</td><td>{uiText(kinds[e.kind] || e.kind)}</td><td><Badge state={e.stage}/></td><td>{e.updated_at ? new Date(e.updated_at).toLocaleString(uiLocale()) : '—'}</td><td>{e.pinned ? <Pin aria-label={uiText("常驻")} size={14}/> : '—'}</td></tr>)}</tbody></table>{!filtered.length && emptyMemoryView()}</div> : canvasActive && <Suspense fallback={null}>
        <MemoryCanvas ready={setCanvasReady} instance={instance} viewport={viewport} tool={tool} checkpoint={checkpoint}
          canvasNodes={canvasNodes} edges={edges} setNodes={setNodes} setEdges={setEdges}
          changed={changed} openEntry={openEntry}/>
      </Suspense>}{!list && !filtered.length && <div className="canvas-empty">{emptyMemoryView()}</div>}<div className="canvas-footer">
      {loadFailed && memory && <button onClick={() => void reload()}>{uiText('重新读取')}</button>}
      {list ? memory && <>
        <span role="status">{memory.total ? memory.offset+1 : 0}–{memory.offset+filtered.length} / {memory.total} {uiText('条记忆')}</span>
        <button disabled={fetching || memory.offset === 0} onClick={() => setPage(Math.max(0,memory.offset-memory.limit))}>{uiText('上一页')}</button>
        <button disabled={fetching || memory.offset+memory.limit >= memory.total} onClick={() => setPage(memory.offset+memory.limit)}>{uiText('下一页')}</button>
      </> : !reading && <><button aria-pressed={tool==='select'} onClick={()=>setTool('select')}>{uiText("选择 V")}</button><button aria-pressed={tool==='hand'} onClick={()=>setTool('hand')}>{uiText("抓手 H")}</button><button disabled={!memory || !canvasReady} onClick={()=>{if(!memory)return;checkpoint();const organized=initialLayout(memory.entries,workspace?.active_project.name || "当前项目");const ids=new Set(organized.map(n=>n.id));setNodes(organized);setEdges(old=>old.filter(e=>ids.has(e.source)&&ids.has(e.target)));changed();requestAnimationFrame(()=>void instance.current?.fitView({padding:.15}));}}>{uiText("按来源整理")}</button><button disabled={!canvasReady || !canvasActive || !history.current.length} onClick={()=>travel(true)}>{uiText("撤销")}</button><button disabled={!canvasReady || !canvasActive || !future.current.length} onClick={()=>travel(false)}>{uiText("重做")}</button><span>{filtered.length}{uiText(" 条记忆 ·")}{edges.length}{uiText(" 条连接")}</span><button disabled={!memory || !canvasReady} onClick={() => { checkpoint(); const id = `folder-${crypto.randomUUID()}`; setNodes(all => [{ id, type: 'folder', position: { x: 40 + all.filter(n => n.type === 'folder').length * 40, y: 80 }, data: { label: `记忆分组 ${all.filter(n => n.type === 'folder').length + 1}` }, style: { width: 560, height: 380 }, zIndex: -1 }, ...all]); changed(); }}><FolderPlus size={13}/>{uiText("新建文件夹容器")}</button><button disabled={!memory || !canvasReady} className="save-status" onClick={() => persist(layoutRef.current)}>{uiText(saveStatus)}</button></>}</div></div>{drawer && <aside className="context-drawer" style={reading ? undefined : {width}}>{!reading && <ResizeHandle value={width} min={250} max={580} onDelta={d=>setWidth(w=>{const value=Math.max(250,Math.min(580,w-d));saveLocal('studio-inspector',value);return value;})}/>}<div className="pane-heading"><strong>{tab===2?uiText('AI 私有笔记'):tab === 0 ? uiText('记忆与节点详情') : uiText('上下文档案与规则')}</strong>{!reading && <button className="icon-button" aria-label={uiText("关闭详情")} onClick={dismiss}><X size={15}/></button>}</div><div className="scroll padded">{tab===0 && <SourceDetails entry={selected} entries={related}/>} {tab===2 ? <PrivateNotes onPropose={reload}/> : tab === 0 ? <><div className="stack">{revisionSource && <div className="revision-source">
            <strong>{uiText('起草新版本')} · {uiText(kinds[revisionSource.kind])}</strong>
            <p>{uiText('保存后进入待确认。原版本继续有效，确认新版后可在同名有效记忆中替代旧版。')}</p>
            <details><summary>{uiText('对照原文')}</summary><pre>{revisionSource.text}</pre></details>
          </div>}
          <label>{uiText("记忆标题")}<input value={title} readOnly={busy || !!selected || !!revisionSource} placeholder={uiText("例如：项目使用独立 Python 环境")} onChange={e => setTitle(e.target.value)}/></label>{!selected && !revisionSource && <label>{uiText("类型")}<select disabled={busy} value={kind} onChange={e => setKind(e.target.value)}><option value="fact">{uiText("事实")}</option><option value="decision">{uiText("决策")}</option><option value="agreement">{uiText("约定")}</option><option value="lesson">{uiText("经验")}</option><option value="risk">{uiText("风险")}</option><option value="preference">{uiText("偏好")}</option></select></label>}<label>{uiText("内容")}<textarea className="select-text" rows={8} readOnly={busy || !!selected} value={text} onChange={e => setText(e.target.value)} placeholder={uiText("记录事实、来源与适用边界…")}/></label>{selected ? <><Badge state={selected.stage}/>
      {selected.stage==='active' && ['decision','agreement'].includes(selected.kind) &&
        selected.scope==='project' &&
        <button disabled={busy} onClick={()=>beginRevision(selected)}>{uiText('起草新版本')}</button>}
      <MemoryVersions key={selected.id} entry={selected} versions={versions} busy={busy}
        open={id=>void openEntry({id})} replace={old=>void mutate('supersede',old)}/><small>{uiText("来源：")}{selected.pool_source ? uiText(sourceLabel(selected.pool_source.scope)) : uiText('当前项目')}</small>{selected.stage === 'active' && <ShareMemory key={selected.id} entry={selected}/>}{selected.stage!=='superseded' && <div className="row wrap"><button disabled={busy || !['candidate','captured'].includes(selected.stage)} onClick={() => void mutate('confirm')}><Check size={13}/>{uiText("确认生效")}</button><button disabled={busy || selected.stage!=='active'} onClick={() => void mutate(selected.pinned ? 'unpin' : 'pin')}><Pin size={13}/>{selected.pinned ? uiText('取消常驻') : uiText('常驻钉住')}</button><button disabled={busy} className={selected.stage === 'discarded' ? '' : 'danger'} onClick={() => void mutate(selected.stage === 'discarded' ? 'restore' : 'discard')}>{selected.stage === 'discarded' ? uiText('恢复记忆') : uiText('软废弃')}</button></div>}<small className="muted">{uiText("修改内容请新建记忆，以保留既有记录和版本。")}</small></> : <button className="primary" disabled={busy || !title.trim() || !text.trim() || (!!revisionSource && text.trim()===originalBody.trim())} onClick={() => void mutate('propose')}>{revisionSource ? uiText("提交候选版本") : uiText("保存项目记忆")}</button>}</div><div className="settings-section"><h3>{uiText("保留与版本策略")}</h3><div className="form-grid"><label>{uiText("保留天数")}<input type="number" min={1} value={settings.retention_days} onChange={e => setSettings({ ...settings, retention_days: Math.max(1, Number(e.target.value)) })}/></label><label>{uiText("版本控制")}<select value={settings.version_control} onChange={e => setSettings({ ...settings, version_control: e.target.value })}><option value="git">Git</option><option value="snapshot">{uiText("快照")}</option><option value="none">{uiText("不保留版本")}</option></select></label></div><button disabled={busy} onClick={() => void mutate('update_settings')}>{uiText("保存策略")}</button></div></> : <div className="context-reader"><nav aria-label={uiText("上下文内容")}>
      {[['context-blocks','分层档案'],['context-capture','归档原文'],['context-rules','项目规则']].map(([id,label]) =>
        <button key={id} onClick={() => { const target = document.getElementById(id); if (target instanceof HTMLDetailsElement) target.open = true; target?.focus({preventScroll:true}); target?.scrollIntoView({block:'start'}); }}>{uiText(label)}</button>)}
      </nav><div>{workspace?.active_project.path && <ProjectArchive key={workspace.active_project.path} kind="memory" project={workspace.active_project.path}/>}<div className="section-heading" id="context-blocks" tabIndex={-1}><strong>{uiText("分层上下文档案")}</strong><span className="count">{contextBlocks.length}</span></div><div className="block-list">{[...(contextBlocks)].sort((a, b) => a.tier - b.tier).map(b => <div className="block-row" key={b.id}><label><input type="checkbox" checked={blocks.includes(b.id)} onChange={e => setBlocks(all => e.target.checked ? [...all, b.id] : all.filter(id => id !== b.id))}/><strong>L{b.tier}</strong><span>{numberChars(b.chars)}{uiText(" 字符")}</span></label><p>{b.content.slice(0, 160)}</p><button onClick={() => void act(async () => { const result = await request<{ expanded: unknown }>(`/context/expand?block_id=${enc(b.id)}&task_id=${enc(b.task_id || '')}`); setExpanded(typeof result.expanded === 'string' ? result.expanded : JSON.stringify(result.expanded, null, 2)); })}>{uiText("逐字回溯原文")}</button></div>)}</div><p className="small muted">{uiText("已选")}{blocks.length}{uiText(" 块 ·")}{numberChars((contextBlocks).filter(b => blocks.includes(b.id)).reduce((n, b) => n + b.chars, 0))}{uiText(" 字符")}</p><button className="primary full" disabled={busy || !blocks.length} onClick={() => void compress(true)}><Sparkles size={14}/>{busy ? uiText('正在处理…') : uiText('本地 7B 自动生成分层摘要')}</button><textarea className="full manual-summary" rows={3} placeholder={uiText("或填写人工摘要…")} value={summary} onChange={e => setSummary(e.target.value)}/><button disabled={busy || !blocks.length || !summary.trim()} onClick={() => void compress(false)}>{uiText("保存人工摘要")}</button>{origin && <p className="small muted">{uiText("摘要来源：")}<code>{origin}</code></p>}{expanded && <details open className="expanded-source"><summary>{uiText("原文回溯")}<button className="icon-button" onClick={() => setExpanded('')}><X size={12}/></button></summary><pre className="select-text">{expanded}</pre></details>}<details className="settings-section" id="context-capture" tabIndex={-1}><summary>{uiText("新增上下文归档")}</summary><textarea rows={4} placeholder={uiText("粘贴需要归档的原文…")} value={capture} onChange={e => setCapture(e.target.value)}/><button disabled={!capture.trim() || busy} onClick={() => void act(async () => { await request('/context/capture', { content: capture, source_label: '用户归档' }); setCapture(''); await reload(); }, '原文已归档')}>{uiText("保存原文")}</button></details><details className="settings-section" id="context-rules" tabIndex={-1} onToggle={e=>setRulesOpen(e.currentTarget.open)}><summary>.workbench/rules.md</summary><span className="muted small">{uiText("规则继承来源 ·")}{rules?.rules.directory || '.'}</span><pre className="rules-code select-text">{JSON.stringify(rules?.rules.sources || {}, null, 2)}</pre><pre className="rules-code select-text">{JSON.stringify(rules?.rules.values || {}, null, 2)}</pre><h3>{uiText("Python 环境复用策略")}</h3><p>{rules?.env.strategy || uiText('尚未读取环境策略')}</p><code className="path-text select-text">{rules?.env.python_executable || uiText('未指定解释器')}</code></details></div></div>}</div></aside>}{importing && <ImportPool close={() => setImporting(false)} done={reload}/>}</div></div>;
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
