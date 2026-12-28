import { uiText } from '../i18n';
import { useEffect, useRef, type ReactNode, type PointerEvent } from 'react';
import { X } from 'lucide-react';
export function useDialogFocus<T extends HTMLElement>(close: () => void) {
  const ref = useRef<T>(null);
  const onClose = useRef(close);
  onClose.current = close;
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const previous = document.activeElement as HTMLElement | null;
    const selector = 'button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),[tabindex="0"]';
    (dialog.querySelector<HTMLElement>('[data-autofocus]') || dialog.querySelector<HTMLElement>(selector))?.focus();
    function handle(e: KeyboardEvent) {
      if (e.isComposing || !dialog?.contains(document.activeElement)) return;
      if (e.key === 'Escape') { e.stopPropagation(); onClose.current(); return; }
      if (e.key !== 'Tab') return;
      const items = [...dialog.querySelectorAll<HTMLElement>(selector)].filter(item => item.getClientRects().length);
      const first = items[0], last = items.at(-1);
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
      if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
    }
    document.addEventListener('keydown', handle);
    return () => { document.removeEventListener('keydown', handle); if (previous?.isConnected) previous.focus(); };
  }, []);
  return ref;
}

export function Modal({ title, close, children, wide = false }: { title: string; close: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useDialogFocus<HTMLDivElement>(close);
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) close(); }}><div ref={ref} role="dialog" aria-modal="true" aria-label={title} className={`modal ${wide ? 'wide' : ''}`}><div className="pane-heading"><strong>{title}</strong><button className="icon-button" onClick={close} aria-label={uiText("关闭")}><X size={16}/></button></div><div className="modal-body">{children}</div></div></div>;
}
export function Empty({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) { return <div className="empty">{icon && <div className="empty-icon">{icon}</div>}<strong>{title}</strong><div className="muted">{children}</div></div>; }
export const stateLabels: Record<string, string> = { queued: '排队中', running: '运行中', submitted: '待复审', reviewing: '复审中', accepted: '已验收', rejected: '已退回', failed: '失败', cancelled: '已停止', pending_recovery: '待恢复', waiting: '等待依赖', ready: '就绪', active: '有效', candidate: '待确认', needs_review: '待复核', superseded: '已替代', captured: '已采集', discarded: '回收区', available: '额度可用', exhausted: '额度耗尽', unknown: '未知', actual: '实测', zero: '实测为 0', estimated: '估算', none: '无观测' };
export function Badge({ state }: { state: string }) { return <span className={`badge status-${state}`}><i/>{uiText(stateLabels[state]) || state}</span>; }
export function ResizeHandle({ onDelta, horizontal = false, value, min, max }: { value: number; min: number; max: number; onDelta: (delta: number) => void; horizontal?: boolean }) {
  const start = (e: PointerEvent<HTMLDivElement>) => { e.preventDefault(); const target = e.currentTarget; target.setPointerCapture(e.pointerId); let previous = horizontal ? e.clientY : e.clientX; const move = (event: globalThis.PointerEvent) => { const next = horizontal ? event.clientY : event.clientX; onDelta(next - previous); previous = next; }; const end = () => { target.removeEventListener('pointermove', move); target.removeEventListener('pointerup', end); target.removeEventListener('pointercancel', end); }; target.addEventListener('pointermove', move); target.addEventListener('pointerup', end); target.addEventListener('pointercancel', end); };
  return <div role="separator" aria-valuenow={Math.min(max, Math.max(min, value))} aria-valuemin={min} aria-valuemax={max} tabIndex={0} aria-label={horizontal ? uiText('调整终端高度') : uiText('调整面板宽度')} aria-orientation={horizontal ? 'horizontal' : 'vertical'} className={`resize-handle ${horizontal ? 'horizontal' : ''}`} onPointerDown={start} onKeyDown={e => { if (['ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowDown'].includes(e.key)) { e.preventDefault(); onDelta(['ArrowLeft', 'ArrowUp'].includes(e.key) ? -16 : 16); } }}/>;
}
