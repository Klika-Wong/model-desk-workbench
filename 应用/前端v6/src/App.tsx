import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { AlertCircle, RefreshCw } from 'lucide-react';
import Header, { workspaces } from './components/Header';
import MissionControl from './components/MissionControl';
import WorkspaceHub from './components/WorkspaceHub';
import UsageAtlas from './components/UsageAtlas';
import NativeUsage from './components/NativeUsage';
import BottomTerminal from './components/BottomTerminal';
import CommandPalette from './components/CommandPalette';
import HandoffDrawer from './components/HandoffDrawer';
import { readLocal, request, saveLocal } from './api/client';
import { useWorkbench } from './store';
import type { PoolEntry } from './types/v6';
const PoolMetering = lazy(() => import('./components/PoolMetering'));
const ContextStudio = lazy(() => import('./components/ContextStudio'));
export default function App() {
  const { data, error, loading, refresh, epoch, act, projectChanged } = useWorkbench();
  const [workspace, setWorkspace] = useState(0), [theme, setTheme] = useState(() => readLocal('workspace-theme', 'dark'));
  const [command, setCommand] = useState(false), [handoff, setHandoff] = useState(false), [full, setFull] = useState(false);
  const [collapsed, setCollapsed] = useState(() => typeof window !== 'undefined' && window.innerHeight < 800), [terminalHeight, setTerminalHeight] = useState(220), [preferred, setPreferred] = useState<PoolEntry>();
  const [usageTab, setUsageTab] = useState(0);
  const navigate = useCallback((index: number) => { setFull(false); setWorkspace(index); }, []);
  const openUsage = (tab: number) => { navigate(2); setUsageTab(tab); };
  const switchProject = async (path: string) => {
    if (path !== data?.active_project.path) {
      const selected = await act(() => request('/projects/select', {path}));
      if (!selected) return;
      await projectChanged();
    }
    navigate(0);
  };
  const [openedTasks, setOpenedTasks] = useState(false);
  useEffect(() => { if (workspace === 1) setOpenedTasks(true); }, [workspace]);
  useEffect(() => { document.documentElement.dataset.theme = theme; saveLocal('workspace-theme', theme); }, [theme]);
  useEffect(() => setPreferred(undefined), [epoch]);
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      const target = e.target as HTMLElement | null;
      const typing = !!target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      if (e.key === 'Escape') { setCommand(false); setHandoff(false); setFull(false); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setCommand(v => !v); return; }
      if (typing) return;
      if (e.altKey && ['1', '2', '3', '4'].includes(e.key)) { e.preventDefault(); navigate(Number(e.key) - 1); }
      if (e.ctrlKey && e.code === 'Backquote') { e.preventDefault(); if (full) setFull(false); else setCollapsed(v => !v); }
      if (e.key === '/' && workspace === 1) { e.preventDefault(); document.querySelector<HTMLInputElement>('input[aria-label="筛选任务"]')?.focus(); }
    };
    window.addEventListener('keydown', handler); return () => window.removeEventListener('keydown', handler);
  }, [full, workspace, navigate]);
  const closeCommand = useCallback(() => setCommand(false), []);
  const toggleTheme = () => setTheme(t => t === 'dark' ? 'light' : 'dark');
  return <div className="app-shell workspace-shell">
    <Header workspace={workspace} setWorkspace={navigate} theme={theme} toggleTheme={toggleTheme} openCommand={() => setCommand(true)} openHandoff={() => setHandoff(true)}/>
    <div className="workspace-content">
      <div className="workspace-topbar"><span>{workspaces[workspace]}</span>{workspace !== 0 && workspace !== 2 && <span className="muted truncate">{data?.active_project.name}</span>}</div>
      {error && <div className="connection-banner"><AlertCircle size={14}/>{error}<button disabled={loading} onClick={() => void refresh()}><RefreshCw size={14}/>重新连接</button></div>}
      <div className="main-stack"><main className="workspace" style={{ display: full ? 'none' : undefined }}>
        <Suspense fallback={<div className="loading-state">正在读取工作区…</div>}>
          {workspace === 0 && <WorkspaceHub key={epoch}/>}
          {(openedTasks || workspace === 1) && <div className="workspace-view" hidden={workspace !== 1}><MissionControl key={epoch} preferred={preferred}/></div>}
          {workspace === 2 && <div className="usage-workspace scroll"><nav className="atlas-nav" aria-label="用量与模型视图">{['全部项目用量地图', '当前项目采集与额度', '当前项目模型设置'].map((label,i) => <button key={label} aria-pressed={usageTab === i} onClick={() => setUsageTab(i)}>{label}</button>)}</nav>{usageTab === 0 ? <UsageAtlas/> : <><h2 className="atlas-project">{data?.active_project.name}</h2>{usageTab === 1 ? <NativeUsage key={epoch}/> : <PoolMetering key={epoch} useModel={entry => { setPreferred(entry); setWorkspace(1); }}/>}</>}</div>}
          {workspace === 3 && <ContextStudio key={epoch}/>}
        </Suspense>
      </main><BottomTerminal height={terminalHeight} setHeight={setTerminalHeight} collapsed={collapsed} setCollapsed={setCollapsed} full={full} setFull={setFull}/></div>
    </div>
    <footer className="status-bar"><span>{data?.active_project.name || '未选择工作区'}</span><span>记录保存在工作目录</span><span>本地脚本优先</span></footer>
    {command && <CommandPalette close={closeCommand} actions={[...workspaces.map((label, i) => ({ label, shortcut: `Alt+${i + 1}`, action: () => navigate(i) })),
      ...['用量地图','采集与额度','模型设置'].map((label,i) => ({ label, action: () => openUsage(i) })),
      ...(data?.projects || []).map(p => ({label:'打开项目 · '+p.name, hint:p.path, action:() => { void switchProject(p.path); }})),
      { label: '切换主题', action: toggleTheme }, { label: '展开 / 收起终端', action: () => setCollapsed(!collapsed) }, { label: '项目交接与反馈', action: () => setHandoff(true) }]}/>}
    {handoff && <HandoffDrawer key={epoch} close={() => setHandoff(false)}/>}
  </div>;
}
