import { idleProject } from './api/client';
import { hasSessionDrafts, snapshotDrafts, recoverDrafts } from './sessionDraft';

// There is no general serializer for React state. Only allow a passive visit to
// the home page, read-only memory navigation and closed plain-text chats.
// Anything else vetoes disposal for this document across all projects.
export function installStandbyGuard() {
  let interactive = false;
  const chatInput = '#project-chat form.row > textarea';
  let composing = false;
  window.addEventListener('compositionstart', () => { composing = true; }, true);
  window.addEventListener('compositionend', () => { composing = false; }, true);
  const veto = (event: Event) => {
    if (event.target instanceof HTMLTextAreaElement && event.target.matches(chatInput) &&
        !['drop','dragstart','submit'].includes(event.type)) return;
    interactive = true;
  };
  const passive = '[data-workspace="0"],[data-workspace="3"],button[data-view-canvas="true"],.rail-projects button.directory-select,#project-chat-toggle,#project-chat .project-chat-heading button,.chat-backdrop';
  for (const name of ['beforeinput', 'input', 'change', 'compositionstart', 'paste', 'cut', 'drop',
    'dragstart', 'submit', 'keydown', 'contextmenu', 'workbench:activity', 'workbench:usage']) {
    window.addEventListener(name, veto, true);
  }
  for (const name of ['pointerdown', 'click']) {
    window.addEventListener(name, e => {
      if (!(e.target instanceof Element && e.target.closest(passive))) veto(e);
    }, true);
  }
  Object.defineProperty(window, '__wbRestoreSessionDrafts', { value: recoverDrafts });
  Object.defineProperty(window, '__wbMaySleep', { value: (epoch: number, transfer = false) => {
    if (interactive || composing || document.documentElement.dataset.streamSeen ||
        !document.hidden || !idleProject(epoch) || (hasSessionDrafts() && !transfer)) return false;
    delete document.documentElement.dataset.standbyIdle;
    window.dispatchEvent(new Event('workbench:standby-probe'));
    if (!document.documentElement.dataset.standbyIdle) return false;
    const save = document.documentElement.dataset.desktopSave;
    if (save !== 'ready' && save !== 'saved') return false;
    if (document.getSelection()?.isCollapsed !== true || document.fullscreenElement) return false;
    if (document.querySelector('dialog[open],[aria-modal="true"],.pending-permissions,.toast,.connection-banner,.loading-state,.main-stack[inert],.react-flow,details[open]')) return false;
    if (Array.from(document.querySelectorAll('.workspace-content,.workspace-content .scroll,.hub-reading,.hub-document')).some(el => el.scrollTop || el.scrollLeft)) return false;
    if (!document.querySelector('[data-idle-home] [data-idle-hub] .hub-path') ||
        !document.querySelector('[data-idle-home] [data-idle-terminal]')) return false;
    return hasSessionDrafts() ? snapshotDrafts() : true;
  }});
}
