import { uiError, uiText } from './i18n';
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, ChevronDown, RefreshCw, TerminalSquare, MessageSquare } from 'lucide-react';
import ScreenRecovery from './components/ScreenRecovery';
import PendingPermissions, { type Activity } from './components/PendingPermissions';
import Header, { workspaces } from './components/Header';
import WorkspaceHub from './components/WorkspaceHub';
import BottomTerminal from './components/BottomTerminal';
import CommandPalette from './components/CommandPalette';
import HandoffDrawer from './components/HandoffDrawer';
import { readLocal, saveLocal, request } from './api/client';
import { useWorkbench } from './store';
import type { PoolEntry } from './types/v6';
const RoomDesk = lazy(() => import('./cabin/RoomDesk'));
const PoolMetering = lazy(() => import('./components/PoolMetering'));
const McpCenter = lazy(() => import('./components/McpCenter'));
const ContextStudio = lazy(() => import('./components/ContextStudio'));
const MissionControl = lazy(() => import('./components/MissionControl'));
const UsageAtlas = lazy(() => import('./components/UsageAtlas'));
const NativeUsage = lazy(() => import('./components/NativeUsage'));
const MachineSettings = lazy(() => import('./components/MachineSettings').then(m => ({default: m.MachineSettings})));
const GatewaySettings = lazy(() => import('./components/GatewaySettings'));
const AntigravityQuota = lazy(() => import('./components/AntigravityQuota'));
export default function App() {
  const { connected, events, data, error, loading, refresh, epoch, switching, snapshotUnavailable, selectProject, flushCanvas, act } = useWorkbench();
  const [workspace, applyWorkspace] = useState(0), [theme, setTheme] = useState(() => readLocal('workspace-theme', 'dark'));
  useEffect(() => {
    const save = () => {
      document.documentElement.dataset.desktopSave = 'pending';
      Promise.resolve(flushCanvas.current?.() ?? true).then(
        ok => { document.documentElement.dataset.desktopSave = ok ? 'saved' : 'failed'; },
        () => { document.documentElement.dataset.desktopSave = 'failed'; });
    };
    window.addEventListener('workbench:save', save);
    document.documentElement.dataset.desktopSave = 'ready';
    return () => {
      window.removeEventListener('workbench:save', save);
      delete document.documentElement.dataset.desktopSave;
    };
  }, [flushCanvas]);
  const roomOpen = workspace === 5;
  const [roomActivity, setRoomActivity] = useState<Activity[]>([]);
  const [roomChat, bindRoomChat] = useState<HTMLDivElement | null>(null);
  useEffect(() => { if (!roomOpen) setRoomActivity(previous => previous.length ? [] : previous); }, [roomOpen]);
  const navigationId = useRef(0);
  const setWorkspace = useCallback((index: number) => {
    const id = ++navigationId.current;
    const flush = flushCanvas.current;
    if (!flush || index === 3) {
      applyWorkspace(index);
      return;
    }
    void flush().then(saved => {
      if (saved && navigationId.current === id && flushCanvas.current === flush) applyWorkspace(index);
    });
  }, [flushCanvas]);
  const [command, setCommand] = useState<'all' | 'projects' | null>(null);
  const [handoff, setHandoff] = useState(false), [full, setFull] = useState(false);
  const [shortWindow, setShortWindow] = useState(() => typeof window !== 'undefined' && window.innerHeight <= 800);
  const [terminalPreferences, setTerminalPreferences] = useState<Record<number, boolean>>({});
  const collapsed = terminalPreferences[workspace] ?? (workspace !== 1 || shortWindow);
  const setCollapsed = (value: boolean) => setTerminalPreferences(prev => ({ ...prev, [workspace]: value }));
  useEffect(() => {
    const media = window.matchMedia('(max-height: 800px)');
    const onChange = () => setShortWindow(media.matches);
    media.addEventListener('change', onChange);
    onChange();
    return () => media.removeEventListener('change', onChange);
  }, []);
  const [terminalHeight, setTerminalHeight] = useState(180), [preferred, setPreferred] = useState<{epoch: number; entry: PoolEntry}>();
  const [chatProject, setChatProject] = useState('');
  const project = snapshotUnavailable ? '' : data?.active_project.path || '';
  const openChat = () => { if (project && !switching) { navigate(0); setChatProject(project); requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>('#project-chat textarea')?.focus()); } };
  const openCli = () => { if (project && !switching) void act(() => request('/gemini/open', { project }), '已启动当前项目的 Gemini CLI'); };
  const [usageTab, setUsageTab] = useState(0);
  const [globalTab,setGlobalTab]=useState<'usage'|'quota'|'native'|'network'|'machine'>('usage');
  const [gatewaySection,setGatewaySection]=useState<'gateway'|'proxy'|'antigravity'>('proxy');
  const [trayUsage, setTrayUsage] = useState({project: '', revision: 0});
  const navigate = useCallback((index: number) => {
    setFull(false); setWorkspace(index);
    if (index === 2) setGlobalTab('usage');
    setTrayUsage(prev => prev.project ? {project: '', revision: prev.revision} : prev);
  }, [setWorkspace]);
  useEffect(() => {
    const fromTray = () => {
      const path = document.documentElement.dataset.trayUsage;
      if (!path) return;
      delete document.documentElement.dataset.trayUsage;
      setFull(false); setWorkspace(2); setGlobalTab('usage');
      setTrayUsage(prev => ({project: '', revision: prev.revision + 1}));
    };
    window.addEventListener('workbench:usage', fromTray);
    const fromSettings = (event:Event) => { setFull(false); setWorkspace(2); setGlobalTab('network');setGatewaySection((event as CustomEvent).detail==='antigravity'?'antigravity':'gateway'); };
    window.addEventListener('workbench:gateway', fromSettings);
    fromTray();
    return () => {
      window.removeEventListener('workbench:usage', fromTray);
      window.removeEventListener('workbench:gateway', fromSettings);
    };
  }, [setWorkspace]);
  const openUsage = (tab: number) => { if(tab===2){navigate(4);setUsageTab(0);}else{navigate(2);setGlobalTab('usage');setTrayUsage(prev=>({project:tab===1?project:'',revision:prev.revision+1}));} };
  const switchProject = async (path: string) => {
    await selectProject({ path });
  };
  const [visitedProject, setVisitedProject] = useState('');
  useEffect(() => { if (workspace === 0) setVisitedProject(project); }, [workspace, project]);
  const [openedTasks, setOpenedTasks] = useState(false);
  useEffect(() => { if (workspace === 1) setOpenedTasks(true); }, [workspace]);
  useEffect(() => { document.documentElement.dataset.theme = theme; saveLocal('workspace-theme', theme); }, [theme]);
  useEffect(() => { setPreferred(undefined); setChatProject(''); }, [epoch]);
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (Array.from(document.querySelectorAll('dialog[open], [aria-modal="true"]')).some(d => d.getClientRects().length)) return;
      const target = e.target as HTMLElement | null;
      const typing = !!target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      if (e.key === 'Escape') { setCommand(null); setHandoff(false); setFull(false); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setCommand(v => v ? null : 'all'); return; }
      if (typing) return;
      if (e.altKey && ['1', '2', '3', '4', '5', '6'].includes(e.key)) { e.preventDefault(); navigate(Number(e.key) - 1); }
      if (!roomOpen && workspace !== 2 && e.ctrlKey && e.code === 'Backquote') { e.preventDefault(); if (full) setFull(false); else setCollapsed(!collapsed); }
      if (e.key === '/' && workspace === 1) { e.preventDefault(); document.querySelector<HTMLButtonElement>('.mission-switcher button[data-pane="queue"]')?.click(); requestAnimationFrame(() => document.querySelector<HTMLInputElement>('input[data-task-filter]')?.focus()); }
    };
    window.addEventListener('keydown', handler); return () => window.removeEventListener('keydown', handler);
  }, [full, workspace, navigate, collapsed]);
  const closeCommand = useCallback(() => setCommand(null), []);
  const projectActions = command ? (data?.projects || []).filter(p => p.available !== false).map(p => ({
    label: uiText('打开项目 · ') + p.name, hint: p.path, action: () => { void switchProject(p.path); },
  })) : [];
  const machineActive = workspace === 2 && globalTab === 'machine';
  const toggleTheme = () => setTheme(t => t === 'dark' ? 'light' : 'dark');
  const idleHome = workspace === 0 && project && visitedProject === project && !openedTasks && !chatProject &&
    !command && !handoff && !full && !preferred && !switching && !snapshotUnavailable && !loading &&
    !error && connected && !events.length;
  return <div className="app-shell workspace-shell" data-idle-home={idleHome ? 'true' : undefined}>
    <Header workspace={workspace} setWorkspace={navigate} openMachine={()=>{navigate(2);setGlobalTab('machine');}} machineActive={machineActive} theme={theme} toggleTheme={toggleTheme} openCommand={() => setCommand('all')} openHandoff={() => setHandoff(true)}/>
    <div className="workspace-content">
      {!roomOpen && <div className="workspace-topbar"><span>{uiText(machineActive ? '本机运行' : workspaces[workspace])}</span>
        {workspace !== 2 && project && <button className="project-switch" disabled={switching}
          aria-label={uiText("切换项目") + ' · ' + data?.active_project.name} title={project}
          aria-haspopup="dialog" onClick={() => setCommand('projects')}>
          <span className="truncate">{data?.active_project.name}</span><ChevronDown size={14} aria-hidden="true"/>
        </button>}
        {switching && <span className="switch-progress" role="status">{uiText("正在切换项目…")}</span>}
        {workspace !== 2 && project && <div className="project-context">
        {workspace === 0 && project && <button id="project-chat-toggle" aria-label={uiText("项目对话")} aria-expanded={chatProject === project} aria-controls="project-chat"
          disabled={switching} title={uiText("项目对话")} onClick={chatProject === project ? () => setChatProject('') : openChat}><MessageSquare size={15}/><span>{uiText("项目对话")}</span></button>}
          <button className="project-cli" aria-label={uiText("打开 Gemini CLI")} title={uiText('在此目录打开 Gemini CLI · ') + project} disabled={switching} onClick={openCli}><TerminalSquare size={15}/><span>{uiText("打开 Gemini CLI")}</span></button></div>}
      </div>}
      <PendingPermissions onFeed={roomOpen ? setRoomActivity : undefined}/>
      {error && <div className="connection-banner"><AlertCircle size={14}/>{uiError(error)}<button disabled={loading} onClick={() => void refresh()}><RefreshCw size={14}/>{uiText("重新连接")}</button></div>}
      {roomOpen && data && !snapshotUnavailable && <ScreenRecovery>
        <Suspense fallback={<div className="loading-state">{uiText("正在打开项目房间…")}</div>}>
          <RoomDesk navigate={navigate} feed={roomActivity} bindChat={bindRoomChat} obscured={!!command || handoff}/>
        </Suspense>
      </ScreenRecovery>}
      <div className="main-stack" hidden={roomOpen} style={roomOpen ? {display:'none'} : undefined} inert={switching || roomOpen}>{!snapshotUnavailable && <><main className="workspace" style={{ display: full ? 'none' : undefined }}>
        <ScreenRecovery key={epoch}><Suspense fallback={<div className="loading-state">{uiText("正在读取工作区…")}</div>}>
          {(workspace === 0 || (roomOpen && roomChat) || (project && visitedProject === project)) && <div className="workspace-view" hidden={workspace !== 0}><WorkspaceHub key={project} active={workspace === 0}
            chatOpen={roomOpen ? !!roomChat : !!project && chatProject === project} roomSlot={roomOpen ? roomChat : null}
            openChat={openChat} closeChat={() => setChatProject('')} showProject={() => navigate(0)}
            openQuota={() => {navigate(2);setGlobalTab('quota');}} openMemory={() => navigate(3)} openUsage={() => openUsage(1)}/></div>}
        </Suspense></ScreenRecovery>
        <ScreenRecovery key={'tasks-' + epoch}><Suspense fallback={<div className="loading-state">{uiText("正在读取工作区…")}</div>}>
          {(openedTasks || workspace === 1) && <div className="workspace-view" hidden={workspace !== 1}><MissionControl key={epoch} active={workspace === 1} preferred={preferred?.epoch === epoch ? preferred.entry : undefined}/></div>}
        </Suspense></ScreenRecovery>
        <ScreenRecovery key={'page-' + workspace}><Suspense fallback={<div className="loading-state">{uiText("正在读取工作区…")}</div>}>
          {workspace === 2 && <div className="usage-workspace scroll"><nav className="atlas-nav" aria-label={uiText("全局模型用量与网关")}>
            {([['usage','用量与明细'],['quota','账号额度'],['native','原生采集'],['network','网关与代理'],['machine','本机运行']] as const).map(([id,label])=><button key={id} aria-pressed={globalTab===id} onClick={()=>setGlobalTab(id)}>{uiText(label)}</button>)}
          </nav>{globalTab==='usage' && <UsageAtlas key={trayUsage.revision} initialProject={trayUsage.project}/>}
          {globalTab==='quota' && <AntigravityQuota/>}
          {globalTab==='native' && <NativeUsage key={epoch}/>}
          {globalTab==='network' && <GatewaySettings key={gatewaySection} initial={gatewaySection}/>}
          {globalTab==='machine' && <MachineSettings/>}</div>}
          {workspace === 4 && <div className="usage-workspace settings-workspace scroll"><div className="section-heading project-settings-title"><h2>{data?.active_project.name || uiText('项目设置')}</h2><div className="row wrap"><button onClick={()=>{navigate(2);setGatewaySection('proxy');setGlobalTab('network');}}>{uiText("代理与客户端线路")}</button><button onClick={()=>openUsage(1)}>{uiText("查看此项目用量")}</button></div></div>
            <nav className="atlas-nav" aria-label={uiText("当前项目设置")}><button aria-pressed={!usageTab} onClick={()=>setUsageTab(0)}>{uiText("已选模型")}</button><button aria-pressed={usageTab===1} onClick={()=>setUsageTab(1)}>{uiText("协作流程与预算")}</button><button aria-pressed={usageTab===2} onClick={()=>setUsageTab(2)}>{uiText('MCP 管理')}</button></nav>
            {usageTab===2 ? <McpCenter key={epoch} project={project} openChat={openChat}/> :
            <PoolMetering key={epoch} policy={usageTab===1} useModel={entry => { setPreferred({epoch, entry}); setWorkspace(1); }}/>}</div>}
          {workspace === 3 && <ContextStudio key={`${epoch}:${project}`}/>}
        </Suspense></ScreenRecovery>
      </main>{!roomOpen && workspace !== 2 && <BottomTerminal height={terminalHeight} setHeight={setTerminalHeight} collapsed={collapsed} setCollapsed={setCollapsed} full={full} setFull={setFull}/>}</>}</div>
    </div>
    {command && <CommandPalette close={closeCommand} projectsOnly={command === 'projects'} actions={command === 'projects' ? projectActions : [...workspaces.map((label, i) => ({ label, shortcut: `Alt+${i + 1}`, action: () => navigate(i) })),
      { label: '查看任务队列', action: () => navigate(1) },
      { label: 'MCP 管理', action: () => { navigate(4); setUsageTab(2); } },
      ...(project && !switching ? [{ label: '项目对话', action: openChat },
        { label: '打开 Gemini CLI', hint: uiText('当前项目 · ') + project, action: openCli }] : []),
      ...['用量地图','查看此项目用量','模型设置'].map((label,i) => ({ label, action: () => openUsage(i) })),
      ...projectActions,
      { label: '切换主题', action: toggleTheme }, ...(workspace === 2 || roomOpen ? [] : [{ label: '展开 / 收起终端', action: () => setCollapsed(!collapsed) }]), { label: '项目交接与反馈', action: () => setHandoff(true) }]}/>}
    {handoff && !switching && !snapshotUnavailable && <HandoffDrawer key={epoch} close={() => setHandoff(false)}/>}
  </div>;
}
