import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { AlertCircle, RefreshCw, TerminalSquare, MessageSquare } from 'lucide-react';
import Header, { workspaces } from './components/Header';
import MissionControl from './components/MissionControl';
import WorkspaceHub from './components/WorkspaceHub';
import UsageAtlas from './components/UsageAtlas';
import NativeUsage from './components/NativeUsage';
import GatewaySettings from './components/GatewaySettings';
import AntigravityQuota from './components/AntigravityQuota';
import BottomTerminal from './components/BottomTerminal';
import CommandPalette from './components/CommandPalette';
import HandoffDrawer from './components/HandoffDrawer';
import { readLocal, saveLocal, request } from './api/client';
import { useWorkbench } from './store';
import type { PoolEntry } from './types/v6';
const PoolMetering = lazy(() => import('./components/PoolMetering'));
const ContextStudio = lazy(() => import('./components/ContextStudio'));
export default function App() {
  const { data, error, loading, refresh, epoch, switching, selectProject, act } = useWorkbench();
  const [workspace, setWorkspace] = useState(0), [theme, setTheme] = useState(() => readLocal('workspace-theme', 'dark'));
  const [command, setCommand] = useState(false), [handoff, setHandoff] = useState(false), [full, setFull] = useState(false);
  const [shortWindow, setShortWindow] = useState(() => typeof window !== 'undefined' && window.innerHeight <= 800);
  const [terminalPreference, setCollapsed] = useState<boolean | null>(null);
  const collapsed = terminalPreference ?? shortWindow;
  useEffect(() => {
    const media = window.matchMedia('(max-height: 800px)');
    const onChange = () => setShortWindow(media.matches);
    media.addEventListener('change', onChange);
    onChange();
    return () => media.removeEventListener('change', onChange);
  }, []);
  const [terminalHeight, setTerminalHeight] = useState(220), [preferred, setPreferred] = useState<PoolEntry>();
  const [chatProject, setChatProject] = useState('');
  const project = data?.active_project.path || '';
  const openChat = () => { if (project && !switching) { navigate(0); setChatProject(project); requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>('#project-chat textarea')?.focus()); } };
  const openCli = () => { if (project && !switching) void act(() => request('/gemini/open', { project }), '已启动当前项目的 Gemini CLI'); };
  const [usageTab, setUsageTab] = useState(0);
  const [networkPage, setNetworkPage] = useState(false);
  const [trayUsage, setTrayUsage] = useState({project: '', revision: 0});
  const navigate = useCallback((index: number) => {
    setFull(false); setWorkspace(index);
    setTrayUsage(prev => prev.project ? {project: '', revision: prev.revision} : prev);
  }, []);
  useEffect(() => {
    const fromTray = () => {
      const path = document.documentElement.dataset.trayUsage;
      if (!path) return;
      delete document.documentElement.dataset.trayUsage;
      setFull(false); setWorkspace(2); setNetworkPage(false);
      setTrayUsage(prev => ({project: '', revision: prev.revision + 1}));
    };
    window.addEventListener('workbench:usage', fromTray);
    const fromSettings = () => { setFull(false); setWorkspace(2); setNetworkPage(true); };
    window.addEventListener('workbench:gateway', fromSettings);
    fromTray();
    return () => {
      window.removeEventListener('workbench:usage', fromTray);
      window.removeEventListener('workbench:gateway', fromSettings);
    };
  }, []);
  const openUsage = (tab: number) => { navigate(tab === 0 ? 2 : 4); if (tab === 0) setNetworkPage(false); else setUsageTab(tab === 2 ? 1 : 0); };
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
      const target = e.target as HTMLElement | null;
      const typing = !!target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      if (e.key === 'Escape') { setCommand(false); setHandoff(false); setFull(false); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setCommand(v => !v); return; }
      if (typing) return;
      if (e.altKey && ['1', '2', '3', '4', '5'].includes(e.key)) { e.preventDefault(); navigate(Number(e.key) - 1); }
      if (workspace !== 2 && e.ctrlKey && e.code === 'Backquote') { e.preventDefault(); if (full) setFull(false); else setCollapsed(!collapsed); }
      if (e.key === '/' && workspace === 1) { e.preventDefault(); document.querySelector<HTMLButtonElement>('.mission-switcher button[data-pane="queue"]')?.click(); requestAnimationFrame(() => document.querySelector<HTMLInputElement>('input[aria-label="筛选任务"]')?.focus()); }
    };
    window.addEventListener('keydown', handler); return () => window.removeEventListener('keydown', handler);
  }, [full, workspace, navigate, collapsed]);
  const closeCommand = useCallback(() => setCommand(false), []);
  const toggleTheme = () => setTheme(t => t === 'dark' ? 'light' : 'dark');
  return <div className="app-shell workspace-shell">
    <Header workspace={workspace} setWorkspace={navigate} theme={theme} toggleTheme={toggleTheme} openCommand={() => setCommand(true)} openHandoff={() => setHandoff(true)}/>
    <div className="workspace-content">
      <div className="workspace-topbar"><span>{workspaces[workspace]}</span>
        {workspace === 0 && project && <button id="project-chat-toggle" aria-label="Antigravity 对话" aria-expanded={chatProject === project} aria-controls="project-chat"
          disabled={switching} title="Antigravity 对话" onClick={chatProject === project ? () => setChatProject('') : openChat}><MessageSquare size={15}/><span>Antigravity 对话</span></button>}
        {workspace !== 2 && project && <div className="project-context"><span className="muted truncate">{data?.active_project.name}</span>
          <button className="project-cli" aria-label="打开 Gemini CLI" title={'在此目录打开 Gemini CLI · ' + project} disabled={switching} onClick={openCli}><TerminalSquare size={15}/><span>打开 Gemini CLI</span></button></div>}
        {switching && <span className="switch-progress" role="status">正在切换项目…</span>}</div>
      {error && <div className="connection-banner"><AlertCircle size={14}/>{error}<button disabled={loading} onClick={() => void refresh()}><RefreshCw size={14}/>重新连接</button></div>}
      <div className="main-stack" inert={switching}><main className="workspace" style={{ display: full ? 'none' : undefined }}>
        <Suspense fallback={<div className="loading-state">正在读取工作区…</div>}>
          {(workspace === 0 || (project && visitedProject === project)) && <div className="workspace-view" hidden={workspace !== 0}><WorkspaceHub key={project} active={workspace === 0}
            chatOpen={!!project && chatProject === project} openChat={openChat} closeChat={() => setChatProject('')}
            openQuota={() => openUsage(0)} openMemory={() => navigate(3)} openUsage={() => openUsage(1)}/></div>}
          {(openedTasks || workspace === 1) && <div className="workspace-view" hidden={workspace !== 1}><MissionControl key={epoch} preferred={preferred}/></div>}
          {workspace === 2 && <div className="usage-workspace scroll"><nav className="atlas-nav" aria-label="全局模型用量与网关">
            <button aria-pressed={!networkPage} onClick={()=>setNetworkPage(false)}>全局用量地图</button>
            <button aria-pressed={networkPage} onClick={()=>setNetworkPage(true)}>网关与网络代理</button>
          </nav><div hidden={networkPage}><AntigravityQuota/><UsageAtlas key={trayUsage.revision} initialProject={trayUsage.project}/></div>{networkPage && <GatewaySettings/>}</div>}
          {workspace === 4 && <div className="usage-workspace scroll"><h2 className="atlas-project">{data?.active_project.name}</h2>
            <nav className="atlas-nav" aria-label="当前项目设置"><button aria-pressed={!usageTab} onClick={()=>setUsageTab(0)}>项目采集</button><button aria-pressed={!!usageTab} onClick={()=>setUsageTab(1)}>项目模型设置</button></nav>
            {usageTab === 0 ? <NativeUsage key={epoch}/> : <PoolMetering key={epoch} useModel={entry => { setPreferred(entry); setWorkspace(1); }}/>}</div>}
          {workspace === 3 && <ContextStudio key={epoch}/>}
        </Suspense>
      </main>{workspace !== 2 && <BottomTerminal height={terminalHeight} setHeight={setTerminalHeight} collapsed={collapsed} setCollapsed={setCollapsed} full={full} setFull={setFull}/>}</div>
    </div>
    <footer className="status-bar"><span>{workspace === 2 ? '全局' : data?.active_project.name || '未选择工作区'}</span><span>{workspace === 2 ? '当前 Windows 用户' : '记录保存在工作目录'}</span><span>本地脚本优先</span></footer>
    {command && <CommandPalette close={closeCommand} actions={[...workspaces.map((label, i) => ({ label, shortcut: `Alt+${i + 1}`, action: () => navigate(i) })),
      { label: '查看任务队列', action: () => navigate(1) },
      ...(project && !switching ? [{ label: 'Antigravity 对话', action: openChat },
        { label: '打开 Gemini CLI', hint: '当前项目 · ' + project, action: openCli }] : []),
      ...['用量地图','当前项目采集','模型设置'].map((label,i) => ({ label, action: () => openUsage(i) })),
      ...(data?.projects || []).map(p => ({label:'打开项目 · '+p.name, hint:p.path, action:() => { void switchProject(p.path); }})),
      { label: '切换主题', action: toggleTheme }, ...(workspace === 2 ? [] : [{ label: '展开 / 收起终端', action: () => setCollapsed(!collapsed) }]), { label: '项目交接与反馈', action: () => setHandoff(true) }]}/>}
    {handoff && !switching && <HandoffDrawer key={epoch} close={() => setHandoff(false)}/>}
  </div>;
}
