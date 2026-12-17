import { uiText } from '../i18n';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, Folder, FolderOpen, ExternalLink, CircleMinus } from 'lucide-react';
import { request } from '../api/client';
import { useWorkbench } from '../store';
import type { Project } from '../types/v6';

export default function ProjectDirectories({ projects, active }: { projects: Project[]; active: string }) {
  const { selectProject, switching, act } = useWorkbench();
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [removePath, setRemovePath] = useState('');
  const children = useMemo(() => {
    const groups = new Map<string, Project[]>();
    for (const project of projects) {
      const parent = project.parent_path || '';
      if (!groups.has(parent)) groups.set(parent, []);
      groups.get(parent)!.push(project);
    }
    return groups;
  }, [projects]);
  useEffect(() => {
    setRemovePath('');
    // A selection from the command palette can land inside a folded branch.
    const ancestors = new Set<string>();
    let parent = projects.find(p => p.path === active)?.parent_path;
    while (parent) {
      ancestors.add(parent);
      parent = projects.find(p => p.path === parent)?.parent_path;
    }
    setCollapsed(old => new Set([...old].filter(path => !ancestors.has(path))));
  }, [active]); // Preserve manual folds while the active project stays the same.

  function toggle(path: string) {
    setCollapsed(old => {
      const next = new Set(old);
      if (next.has(path)) next.delete(path); else next.add(path);
      return next;
    });
  }
  function descendantCount(path: string): number {
    return (children.get(path) || []).reduce((n, child) => n + 1 + descendantCount(child.path), 0);
  }
  function renderRows(parent: string): ReactNode {
    return children.get(parent)?.map(p => {
      const branch = children.has(p.path);
      const folded = collapsed.has(p.path);
      const confirming = removePath === p.path;
      const descendants = confirming ? descendantCount(p.path) : 0;
      const subtitle = p.available === false ? uiText('目录不可用') : p.parent_path ? p.relative_label : p.path;
      return <li key={p.path}>
        <div className={'directory-row' + (p.path === active ? ' selected' : '')}
          onContextMenu={e => {
            e.preventDefault();
            e.currentTarget.querySelector<HTMLButtonElement>('.directory-open')?.focus();
          }}>
          {branch && <button className="directory-fold" aria-label={(folded ? uiText('展开 ') : uiText('折叠 ')) + p.name}
            aria-expanded={!folded} onClick={() => toggle(p.path)}>{folded ? <ChevronRight size={16}/> : <ChevronDown size={16}/>}</button>}
          <button className="directory-select" title={p.path} aria-current={p.path === active ? 'true' : undefined}
            disabled={p.available === false} onClick={() => void selectProject({ path: p.path })}>
            {branch && !folded ? <FolderOpen size={16}/> : <Folder size={16}/>}
            <span><strong>{p.name}</strong>{subtitle && subtitle !== p.name && <small>{subtitle}</small>}</span>
          </button>
          <div className="directory-tools">
            <button className="directory-open" title={uiText('在资源管理器中打开 ') + p.path}
              aria-label={uiText('打开文件夹 ') + p.name} disabled={switching}
              onClick={() => void act(() => request('/projects/open', { path: p.path }), '已在资源管理器中打开')}>
              <ExternalLink size={14} aria-hidden="true"/></button>
            {!p.primary && <button className="directory-remove" aria-label={uiText('移除目录 ') + p.name}
              title={uiText('从工作台移除 ') + p.name} disabled={switching} onClick={() => setRemovePath(p.path)}>
              <CircleMinus size={14} aria-hidden="true"/></button>}
          </div>
          {confirming && <div className="directory-actions" role="group" aria-label={uiText('确认移除 ') + p.name}
            onKeyDown={e => { if (e.key === 'Escape') setRemovePath(''); }}>
            <p>{uiText("移除「")}{p.name}{uiText("」？文件和项目记录会保留。")}{descendants > 0 && (uiText("其下 ") + (descendants) + uiText(" 个已登记子目录将保留并上移。"))}</p>
            <div><button autoFocus onClick={() => setRemovePath('')}>{uiText("取消")}</button>
              <button className="danger" disabled={switching} onClick={async () => {
                if (await selectProject({ remove: p.path })) setRemovePath('');
              }}>{uiText("确认移除")}</button></div>
          </div>}
        </div>
        {branch && !folded && <ul>{renderRows(p.path)}</ul>}
      </li>;
    });
  }
  return <div className="rail-projects scroll" aria-busy={switching}>
    <ul aria-label={uiText("已登记工作目录")}>{renderRows('')}</ul>
  </div>;
}
