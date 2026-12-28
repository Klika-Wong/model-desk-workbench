import { applyResourcePolicy } from './resourcePolicy';
import { pollWhileVisible } from './pollWhileVisible';
import { appendEvents, appendOutput, historyItem, streamBuffer } from './streamUpdates';
import { uiError, uiText } from './i18n';
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { apiBase, bindProjectEpoch, pauseProjectWrites, request, resumeProjectWrites } from './api/client';
import type { Bootstrap, Run, StreamEvent } from './types/v6';
type ProjectSelection = { path: string } | { pick_dialog: true } | { remove: string };
type Store = { flushCanvas: { current: (() => Promise<boolean>) | null }; data: Bootstrap | null; runs: Run[]; events: StreamEvent[]; connected: boolean; connection: 'connecting' | 'online' | 'reconnecting'; loading: boolean; error: string; epoch: number; refresh: () => Promise<void>; refreshRuns: () => Promise<void>; readRun: (row: Run, signal: AbortSignal) => Promise<void>; switching: boolean; snapshotUnavailable: boolean; selectProject: (target: ProjectSelection) => Promise<boolean>; upsertRun: (run: Run) => void; notify: (message: string, error?: boolean) => void; act: <T>(fn: () => Promise<T>, message?: string) => Promise<T | undefined> };
const Context = createContext<Store>(null!);
export const useWorkbench = () => useContext(Context);
export function WorkbenchProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<Bootstrap | null>(null), [runs, setRuns] = useState<Run[]>([]), [events, setEvents] = useState<StreamEvent[]>([]), [connection, setConnection] = useState<Store['connection']>('connecting'), [loading, setLoading] = useState(true), [error, setError] = useState(''), [epoch, setEpoch] = useState(0);
  const [toasts, setToasts] = useState<{ id: number; message: string; error?: boolean }[]>([]);
  const flushCanvas = useRef<(() => Promise<boolean>) | null>(null);
  useEffect(() => {
    const probe = () => {
      if (!selecting.current && !pendingTarget.current && !needsSnapshot.current && !flushCanvas.current)
        document.documentElement.dataset.standbyIdle = 'true';
    };
    window.addEventListener('workbench:standby-probe', probe);
    return () => window.removeEventListener('workbench:standby-probe', probe);
  }, []);
  const chunks = useRef<ReturnType<typeof streamBuffer> | null>(null);
  useEffect(() => pollWhileVisible(async signal => {
    const policy = await request<{profile:string}>('/machine/policy',undefined,signal);
    if (!signal.aborted) applyResourcePolicy(policy);
    return 30000;
  }, () => {}, 30000), []);
  const serial = useRef(0), generation = useRef(0);
  const boundEpoch = useRef<number | undefined>(undefined);
  const currentPath = useRef(''), selecting = useRef(false), needsSnapshot = useRef(false);
  const pendingTarget = useRef<{ target: ProjectSelection; waiters: Array<(ok: boolean) => void> } | null>(null), streamEpoch = useRef(0);
  const [snapshotUnavailable, setSnapshotUnavailable] = useState(false);
  const [switching, setSwitching] = useState(false);
  const notify = useCallback((message: string, error = false) => { const id = ++serial.current; setToasts(t => [...t.slice(-3), { id, message, error }]); window.setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 6500); }, []);
  const act = useCallback(async <T,>(fn: () => Promise<T>, message?: string) => { try { const result = await fn(); if (message) notify(message); return result; } catch (e) { notify(e instanceof Error ? e.message : String(e), true); return undefined; } }, [notify]);
  const upsertRun = useCallback((run: Run) => {
    chunks.current?.flush();
    setRuns(items => [run, ...items.filter(x => x.run_id !== run.run_id)].sort((a, b) => b.updated_at.localeCompare(a.updated_at)));
  }, []);
  const loadSnapshot = useCallback(async () => {
    const version = generation.current;
    setLoading(true);
    try {
      const next = await request<Bootstrap>('/bootstrap?view=summary');
      if (version !== generation.current || pendingTarget.current) return;
      chunks.current?.flush();
      bindProjectEpoch(next.project_epoch);
      if (currentPath.current && (next.active_project.path !== currentPath.current || next.project_epoch !== boundEpoch.current)) {
        setEvents([]);
        streamEpoch.current++;
        setEpoch(streamEpoch.current);
      }
      boundEpoch.current = next.project_epoch;
      currentPath.current = next.active_project.path;
      needsSnapshot.current = false;
      setSnapshotUnavailable(false);
      setData(next);
      setRuns(next.runs || []);
      setError('');
      return true;
    } catch (e) {
      if (version === generation.current) {
        if (needsSnapshot.current) setSnapshotUnavailable(true);
        setError(e instanceof Error ? e.message : String(e));
      }
      return false;
    } finally {
      if (version === generation.current) {
        if (!pendingTarget.current) {
          resumeProjectWrites(!needsSnapshot.current);
          setSwitching(false);
        }
        setLoading(false);
      }
    }
  }, []);
  const refresh = useCallback(async () => {
    if (!selecting.current) await loadSnapshot();
  }, [loadSnapshot]);
  useEffect(() => {
    if (!data?.pool_refresh_pending || switching) return;
    return pollWhileVisible(async (signal): Promise<undefined> => {
      const next = await request<Bootstrap>('/bootstrap?view=summary', undefined, signal);
      if (signal.aborted || next.project_epoch !== boundEpoch.current || next.active_project.path !== data.active_project.path) return;
      setData(current => current === data ? { ...current, hosts: next.hosts, pool: next.pool,
        pool_refresh_pending: next.pool_refresh_pending } : current);
    }, () => {}, 1500, 750);
  }, [data, switching]);
  const refreshRuns = useCallback(async () => { const version = generation.current; const result = await request<{ runs: Run[] }>('/runs?view=summary'); if (version === generation.current && !needsSnapshot.current) { chunks.current?.flush(); setRuns(result.runs); } }, []);
  const readRun = useCallback(async (row: Run, signal: AbortSignal) => {
    const project = currentPath.current;
    const result = await request<{run: Run}>(`/runs/${encodeURIComponent(row.run_id)}/detail?project=${encodeURIComponent(project)}`, undefined, signal);
    if (signal.aborted || currentPath.current !== project || needsSnapshot.current) return;
    chunks.current?.flush();
    // A late read must never replace a newer event or another project's snapshot.
    setRuns(all => all.map(item => item === row ? result.run : item));
  }, []);
  const selectProject = useCallback((target: ProjectSelection): Promise<boolean> => {
    if (!selecting.current && !needsSnapshot.current && 'path' in target && target.path === currentPath.current) {
      return Promise.resolve(true);
    }
    const outcome = new Promise<boolean>(resolve => {
      const queued = pendingTarget.current;
      if (queued && 'path' in target && 'path' in queued.target && target.path === queued.target.path) {
        queued.waiters.push(resolve);
        return;
      }
      queued?.waiters.forEach(finish => finish(false));
      pendingTarget.current = { target, waiters: [resolve] };
    });
    if (selecting.current) return outcome;

    let serverPath = needsSnapshot.current ? '' : currentPath.current;
    chunks.current?.flush();
    selecting.current = true;
    setSwitching(true);
    async function drain() {
      try {
        if (flushCanvas.current && !await flushCanvas.current()) {
          pendingTarget.current?.waiters.forEach(finish => finish(false));
          pendingTarget.current = null;
          return;
        }
        needsSnapshot.current = true;
        generation.current++;
        await pauseProjectWrites();
        while (pendingTarget.current) {
          const current = pendingTarget.current;
          pendingTarget.current = null;
          const desired = current.target;
          let selected = 'path' in desired && desired.path === serverPath;
          if (!selected) {
            const removing = 'remove' in desired;
            const result = await act(() => request<Pick<Bootstrap, 'active_project' | 'project_epoch'>>(
              removing ? '/projects/remove' : '/projects/select', removing ? { path: desired.remove } : desired),
              removing ? '已从工作目录移除' : undefined);
            if (result) bindProjectEpoch(result.project_epoch);
            serverPath = result?.active_project.path || '';
            selected = !!result;
          }
          if (!pendingTarget.current) selected = !!(await loadSnapshot()) && selected;
          current.waiters.forEach(finish => finish(selected));
        }
      } finally {
        selecting.current = false;
        resumeProjectWrites(!needsSnapshot.current);
        setSwitching(false);
      }
    }
    void drain();
    return outcome;
  }, [act, loadSnapshot]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    if (data?.project_epoch === undefined || switching || snapshotUnavailable) return;
    const version = streamEpoch.current;
    let active = true;
    const buffer = streamBuffer(batch => {
      if (!active || version !== streamEpoch.current || needsSnapshot.current) return;
      setRuns(all => appendOutput(all, batch));
      setEvents(all => appendEvents(all, batch));
    });
    chunks.current = buffer;
    const resume = () => { if (!document.hidden) buffer.flush(); };
    document.addEventListener('visibilitychange', resume);
    const source = new EventSource(`${apiBase()}/api/v6/events?view=summary&project_epoch=${data.project_epoch}&nonce=${encodeURIComponent(window.__WB_BOOTSTRAP__?.nonce || '')}`);
    source.onopen = () => {
      if (!active || version !== streamEpoch.current) return;
      setConnection('online');
      if (!needsSnapshot.current && currentPath.current) void act(refreshRuns);
    };
    source.onerror = () => { if (active && version === streamEpoch.current) setConnection('reconnecting'); };
    const receive = (type: string) => (event: MessageEvent) => {
      if (!active || version !== streamEpoch.current || needsSnapshot.current) return;
      try {
        // Veto disposal before a stream batch reaches React (including hidden terminal output).
        document.documentElement.dataset.streamSeen = 'true';
        const payload = JSON.parse(event.data);
        if (type === 'stream_reset') {
          buffer.clear();
          setRuns(payload.runs);
          setEvents([{ ...payload.terminal, type, id: ++serial.current }]);
          notify('部分实时输出已省略，已同步当前项目的任务和终端状态。');
          return;
        }
        const item = historyItem({ ...payload, type, id: ++serial.current });
        if (type === 'run_chunk' || type === 'terminal_chunk') {
          buffer.push(item);
          return;
        }
        // State changes and terminal boundaries cannot overtake buffered text.
        buffer.flush();
        if (type === 'run_updated' && payload.run) upsertRun(payload.run);
        setEvents(all => appendEvents(all, [item]));
      } catch { notify('收到无法解析的实时事件，请刷新连接。', true); }
    };
    ['run_chunk', 'run_updated', 'terminal_started', 'terminal_chunk', 'terminal_exit', 'stream_reset'].forEach(type => source.addEventListener(type, receive(type)));
    return () => {
      active = false;
      document.removeEventListener('visibilitychange', resume);
      buffer.clear();
      if (chunks.current === buffer) chunks.current = null;
      source.close();
      setConnection('connecting');
    };
  }, [epoch, data?.project_epoch, switching, snapshotUnavailable, act, notify, refreshRuns, upsertRun]);
  return <Context.Provider value={{ flushCanvas, data, runs, events, connected: connection === 'online', connection, loading, error, epoch, refresh, refreshRuns, readRun, selectProject, switching, snapshotUnavailable, upsertRun, notify, act }}>{children}<div className="toast-stack" aria-live="polite">{toasts.map(t => <button className={`toast ${t.error ? 'error' : ''}`} key={t.id} onClick={() => setToasts(all => all.filter(x => x.id !== t.id))}>{t.error ? '!' : '✓'} {t.error ? uiError(t.message) : uiText(t.message)}<span>×</span></button>)}</div></Context.Provider>;
}
