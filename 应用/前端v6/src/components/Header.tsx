import { useState } from 'react';
import { Check, Search, Folder, FolderPlus, Moon, Sun } from 'lucide-react';
import { useWorkbench } from '../store';
import { WorkbenchIcon, workspaceIconNames } from './WorkbenchIcon';
export const workspaces = ['工作区', '任务执行', '模型用量与网关', '项目记忆', '项目设置'];
export default function Header({ workspace, setWorkspace, theme, toggleTheme, openCommand, openHandoff }: {
  workspace: number; setWorkspace: (n: number) => void; theme: string; toggleTheme: () => void; openCommand: () => void; openHandoff: () => void;
}) {
  const { data, connected, selectProject, switching: busy } = useWorkbench();
  const [path, setPath] = useState(''), [adding, setAdding] = useState(false);
  async function select(body: Parameters<typeof selectProject>[0]) {
    if (await selectProject(body)) { setAdding(false); setPath(''); }
  }
  return <aside className="workspace-rail">
    <div className="rail-brand"><WorkbenchIcon name="workbench" size={24}/><div><strong>个人中台</strong><span>本地工作区</span></div></div>
    <button className="rail-search" title="搜索命令或项目 (Ctrl+K)" onClick={openCommand}><Search size={15}/><span>快速查找</span><kbd>Ctrl K</kbd></button>
    <div className="rail-section"><strong>工作目录</strong><button className="icon-button" aria-label="挂载工作目录" onClick={() => setAdding(!adding)}><FolderPlus size={16}/></button></div>
    {adding && <div className="rail-add"><button className="full" disabled={busy} onClick={() => void select({ pick_dialog: true })}>选择文件夹</button><form onSubmit={e => { e.preventDefault(); if (path.trim()) void select({ path: path.trim() }); }}><input aria-label="项目目录路径" placeholder="输入工作区路径" value={path} onChange={e => setPath(e.target.value)}/><button disabled={busy || !path.trim()}>挂载工作区</button></form></div>}
    <div className="rail-projects scroll" aria-busy={busy}>{data?.projects.map(p => <button key={p.path} aria-current={data.active_project.path === p.path ? 'true' : undefined} className={data.active_project.path === p.path ? 'selected' : ''} title={p.path} onClick={() => void select({ path: p.path })}><Folder size={15}/><span><strong>{p.name}</strong><small>{p.path}</small></span>{data.active_project.path === p.path && <Check size={13}/>}</button>)}</div>
    {([{title:'当前项目', ids:[0,1,3,4]}, {title:'全局', ids:[2]}]).map(group =>
      <div className="rail-scope" key={group.title}><strong>{group.title}</strong>
        <nav className="workspace-tabs" aria-label={group.title}>{group.ids.map(i =>
          <button key={i} data-workspace={i} aria-label={workspaces[i]} aria-current={workspace === i ? 'page' : undefined}
            className={workspace === i ? 'active' : ''} onClick={() => setWorkspace(i)} title={workspaces[i] + ' · Alt+' + (i+1)}>
            <WorkbenchIcon name={workspaceIconNames[i]} size={17}/>{workspaces[i]}</button>)}</nav>
      </div>)}
    <div className="rail-bottom"><span className={`connection ${connected ? 'live' : ''}`}><i/>{connected ? '本地服务已连接' : '正在连接本地服务'}</span><div className="row">
      <button title="项目交接与反馈" disabled={busy} onClick={openHandoff}><WorkbenchIcon name="handoff" size={16}/></button><button title="切换主题" onClick={toggleTheme}>{theme === 'light' ? <Moon size={16}/> : <Sun size={16}/>}</button>
    </div></div>
  </aside>;
}
