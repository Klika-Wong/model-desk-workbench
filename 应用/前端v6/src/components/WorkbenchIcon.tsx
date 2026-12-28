import { uiText } from '../i18n';
import type { ReactNode } from 'react';

const glyphs = {
  rooms: <><rect x="2" y="3" width="16" height="14" rx="2"/><path d="M2 10h16M8 3v7m4 0v7"/></>,
  workbench: <><rect x="2.5" y="3" width="15" height="14" rx="2.5"/><path d="M3 7h14M7.5 7v9.5m3.5-5 1.5 1.5L15 10.5"/></>,
  workspace: <><path d="M2 6V4.5A1.5 1.5 0 0 1 3.5 3h4L10 5.5h6.5A1.5 1.5 0 0 1 18 7v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6Z"/><path d="M2.5 8h15"/></>,
  execution: <><rect x="2" y="3.5" width="16" height="13" rx="2.5"/><path d="m8 7 4.5 3L8 13Z" fill="currentColor" stroke="none"/></>,
  models: <><path d="M2.5 16.5h15M4 13V9m5.5 4V5M15 13V7.5"/><circle cx="4" cy="8" r="1.5" fill="currentColor" stroke="none"/><circle cx="9.5" cy="4" r="1.5" fill="currentColor" stroke="none"/><circle cx="15" cy="6.5" r="1.5" fill="currentColor" stroke="none"/></>,
  memory: <><path d="M2.5 4c3-1 5.2-.6 7.5 1.3C12.3 3.4 14.5 3 17.5 4v12c-3-1-5.2-.6-7.5 1.2C7.7 15.4 5.5 15 2.5 16V4Zm7.5 1.3v11.5"/><path d="M14 4v4l1-.8 1 .8V3.8" stroke="none" fill="currentColor"/></>,
  queue: <><rect x="2" y="3.5" width="3" height="3" rx=".6"/><path d="M8.5 5h9M8.5 10.5h9M8.5 16h6M2.5 10.5h2m-2 5.5h2"/></>,
  task: <><path d="M6.5 3.5H5A2 2 0 0 0 3 5.5v10A2 2 0 0 0 5 17.5h10a2 2 0 0 0 2-2v-10a2 2 0 0 0-2-2h-1.5"/><rect x="7" y="2" width="6" height="3" rx="1"/><path d="m6.5 11 2.3 2.3 4.7-5"/></>,
  changes: <><path d="M12 2H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7l-5-5Zm0 .5V7h4.5"/><path d="M6 8.5h4m-2-2v4m2.5 3h4"/></>,
  collaboration: <><path d="M4 2.5h7.5a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2H7l-4.5 3v-3A1.5 1.5 0 0 1 2 9V4.5a2 2 0 0 1 2-2Z"/><path d="M16.5 7a2 2 0 0 1 1.5 2v8l-4-2.5H9a2 2 0 0 1-1.8-1"/></>,
  handoff: <><path d="M2.5 11.5V16a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-4.5M3 12h4l1.5 2h3l1.5-2h4"/><path d="M10 2.5v7m-3-3 3 3 3-3"/></>,
  files: <><path d="M4 4v10.5A1.5 1.5 0 0 0 5.5 16H10M4 6h6"/><rect x="10.5" y="3.5" width="7" height="5" rx="1"/><rect x="10.5" y="13.5" width="7" height="5" rx="1"/></>,
} satisfies Record<string, ReactNode>;

export type WorkbenchIconName = keyof typeof glyphs;
export const workspaceIconNames = ['workspace', 'execution', 'models', 'memory', 'files', 'rooms'] as const;

export function WorkbenchIcon({ name, size = 16, label, className }: {
  name: WorkbenchIconName; size?: number; label?: string; className?: string;
}) {
  return <svg className={className} width={size} height={size} viewBox="0 0 20 20"
    fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"
    focusable="false" aria-hidden={label ? undefined : true} role={label ? 'img' : undefined} aria-label={uiText(label)}>
    {glyphs[name]}
  </svg>;
}