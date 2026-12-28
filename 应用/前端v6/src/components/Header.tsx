import { uiText, uiLocale } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { Search, FolderTree, FolderPlus, Moon, Sun, Settings, ChevronRight, Activity } from 'lucide-react';
import { useWorkbench } from '../store';
import { WorkbenchIcon, workspaceIconNames } from './WorkbenchIcon';
import ProjectDirectories from './ProjectDirectories';
export const workspaces = ['工作区', '任务执行', '模型用量与网关', '项目记忆', '项目设置', '项目房间'];
export default function Header({ workspace, setWorkspace, theme, toggleTheme, openCommand, openHandoff, openMachine, machineActive }: {
  workspace: number; setWorkspace: (n: number) => void; theme: string; toggleTheme: () => void; openCommand: () => void; openHandoff: () => void; openMachine:()=>void; machineActive:boolean;
}) {
  const { data, snapshotUnavailable, connection, selectProject, switching: busy } = useWorkbench();
  const [path, setPath] = useState(''), [adding, setAdding] = useState(false);
  const [compactOpen, setCompactOpen] = useState(false);
  const directoryToggle = useRef<HTMLButtonElement>(null);
  const directoryPanel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!compactOpen) return;
    const wide = window.matchMedia('(min-width: 1080px)');
    const closeOnResize = () => { if (wide.matches) setCompactOpen(false); };
    const outside = (event: Event) => {
      if (event.target instanceof Node && !directoryPanel.current?.contains(event.target) && !directoryToggle.current?.contains(event.target))
        setCompactOpen(false);
    };
    const panel = directoryPanel.current;
    const current = panel?.querySelector<HTMLButtonElement>('.directory-select[aria-current]:enabled');
    (current ?? panel?.querySelector<HTMLButtonElement>('button:enabled'))?.focus();
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('focusin', outside);
    wide.addEventListener('change', closeOnResize);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('focusin', outside);
      wide.removeEventListener('change', closeOnResize);
    };
  }, [compactOpen]);
  const [errors, setErrors] = useState(0);
  useEffect(() => {
    const update = () => setErrors(Number(document.documentElement.dataset.desktopErrors) || 0);
    update();
    window.addEventListener('workbench:diagnostics', update);
    return () => window.removeEventListener('workbench:diagnostics', update);
  }, []);
  const status = { online: '已连接', connecting: '连接中', reconnecting: '重连中' }[connection];
  const healthLabel = uiLocale() === "en" ? "Connection diagnostics · "+uiText(status)+" · Unread errors: "+errors : `本机连接诊断，实时通道${status}，未读历史报错 ${errors} 条`;
  async function select(body: Parameters<typeof selectProject>[0]) {
    if (await selectProject(body)) { setAdding(false); setPath(''); }
  }
  return <aside className="workspace-rail">
    <div className="rail-brand"><WorkbenchIcon name="workbench" size={24}/><div><strong>{uiText("个人中台")}</strong><span>{uiText("本地工作区")}</span></div></div>
    <button className="rail-search" title={uiText("搜索命令或项目 (Ctrl+K)")} onClick={openCommand}><Search size={15}/><span>{uiText("快速查找")}</span><kbd>Ctrl K</kbd></button>
    <button className="directory-compact-toggle" ref={directoryToggle} aria-label={uiText("工作目录")} aria-expanded={compactOpen} aria-controls="working-folders"
      onClick={() => setCompactOpen(!compactOpen)}><FolderTree size={18}/></button>
    <div id="working-folders" ref={directoryPanel} className={'directory-panel' + (compactOpen ? ' compact-open' : '')} onKeyDown={e => {
      if (e.key !== 'Escape' || !compactOpen || e.nativeEvent.isComposing) return;
      e.stopPropagation();
      if (e.target instanceof Element && e.target.closest('.directory-actions')) return;
      setCompactOpen(false);
      directoryToggle.current?.focus();
    }}>
    <div className="rail-section"><strong>{uiText("工作目录")}</strong><button className="icon-button" aria-label={uiText("挂载工作目录")} onClick={() => setAdding(!adding)}><FolderPlus size={15}/>{uiText("添加目录")}</button></div>
    {adding && <div className="rail-add"><button className="full" disabled={busy} onClick={() => void select({ pick_dialog: true })}>{uiText("选择文件夹")}</button><form onSubmit={e => { e.preventDefault(); if (path.trim()) void select({ path: path.trim() }); }}><input aria-label={uiText("项目目录路径")} placeholder={uiText("输入工作区路径")} value={path} onChange={e => setPath(e.target.value)}/><button disabled={busy || !path.trim()}>{uiText("挂载工作区")}</button></form></div>}
    <ProjectDirectories projects={data?.projects || []} active={snapshotUnavailable ? '' : data?.active_project.path || ''}/>
    </div>
    {([{title:'当前项目', ids:[0,1,3,4,5]}, {title:'全局', ids:[2]}]).map(group =>
      <div className="rail-scope" key={group.title}><strong>{uiText(group.title)}</strong>
        <nav className="workspace-tabs" aria-label={uiText(group.title)}>{group.ids.map(i =>
          <button key={i} data-workspace={i} aria-label={uiText(workspaces[i])} aria-current={workspace === i && !machineActive ? 'page' : undefined}
            className={(workspace === i && !machineActive ? 'active' : '') + (i === 5 ? ' room-return' : '')} onClick={() => setWorkspace(i)} title={uiText(workspaces[i]) + ' · Alt+' + (i+1)}>
            <WorkbenchIcon name={workspaceIconNames[i]} size={17}/><span>{uiText(workspaces[i])}</span>
            <kbd aria-hidden="true">Alt {i+1}</kbd></button>)}{group.title==='全局' && <button aria-label={uiText("本机运行")} title={uiText("本机运行")} aria-current={machineActive?'page':undefined} className={machineActive?'active':''} onClick={openMachine}><Activity size={17}/><span>{uiText("本机运行")}</span></button>}</nav>
      </div>)}
    <div className="rail-bottom">
      <a className="rail-settings" href="/desktop/settings" aria-label={uiText("工作台设置")} title={uiText("工作台设置")}>
        <Settings size={17}/><span className="rail-wide-label">{uiText("工作台设置")}</span><span className="rail-short-label">{uiText("设置")}</span>
      </a>
      <div className="rail-utilities">
      <a className={`rail-health connection ${connection}`} href="/desktop/diagnostics" title={uiText(healthLabel)} aria-label={uiText(healthLabel)}>
        <i aria-hidden="true"/><span className="health-label">{uiText(status)}</span>
        {errors > 0 && <span className="health-errors"><span className="rail-wide-label">{uiText("历史")}</span>{errors}</span>}
        <ChevronRight className="health-arrow" size={12} aria-hidden="true"/>
      </a><div className="row">
      <button title={uiText("项目交接与反馈")} disabled={busy} onClick={openHandoff}><WorkbenchIcon name="handoff" size={16}/></button><button title={uiText("切换主题")} onClick={toggleTheme}>{theme === 'light' ? <Moon size={16}/> : <Sun size={16}/>}</button>
    </div></div></div>
  </aside>;
}
