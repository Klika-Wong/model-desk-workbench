import { uiError, uiText } from './i18n';
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { apiBase, pauseProjectWrites, request, resumeProjectWrites } from './api/client';
import type { Bootstrap, Run, StreamEvent } from './types/v6';
type ProjectSelection = { path: string } | { pick_dialog: true } | { remove: string };
type Store = { flushCanvas: { current: (() => Promise<boolean>) | null }; data: Bootstrap | null; runs: Run[]; events: StreamEvent[]; connected: boolean; connection: 'connecting' | 'online' | 'reconnecting'; loading: boolean; error: string; epoch: number; refresh: () => Promise<void>; refreshRuns: () => Promise<void>; switching: boolean; snapshotUnavailable: boolean; selectProject: (target: ProjectSelection) => Promise<boolean>; upsertRun: (run: Run) => void; notify: (message: string, error?: boolean) => void; act: <T>(fn: () => Promise<T>, message?: string) => Promise<T | undefined> };
const Context = createContext<Store>(null!);
export const useWorkbench = () => useContext(Context);
export function WorkbenchProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<Bootstrap | null>(null), [runs, setRuns] = useState<Run[]>([]), [events, setEvents] = useState<StreamEvent[]>([]), [connection, setConnection] = useState<Store['connection']>('connecting'), [loading, setLoading] = useState(true), [error, setError] = useState(''), [epoch, setEpoch] = useState(0);
  const [toasts, setToasts] = useState<{ id: number; message: string; error?: boolean }[]>([]);
  const flushCanvas = useRef<(() => Promise<boolean>) | null>(null);
  const serial = useRef(0), generation = useRef(0);
  const currentPath = useRef(''), selecting = useRef(false), needsSnapshot = useRef(false);
  const pendingTarget = useRef<{ target: ProjectSelection; waiters: Array<(ok: boolean) => void> } | null>(null), streamEpoch = useRef(0);
  const [snapshotUnavailable, setSnapshotUnavailable] = useState(false);
  const [switching, setSwitching] = useState(false);
  const notify = useCallback((message: string, error = false) => { const id = ++serial.current; setToasts(t => [...t.slice(-3), { id, message, error }]); window.setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 6500); }, []);
  const act = useCallback(async <T,>(fn: () => Promise<T>, message?: string) => { try { const result = await fn(); if (message) notify(message); return result; } catch (e) { notify(e instanceof Error ? e.message : String(e), true); return undefined; } }, [notify]);
  const upsertRun = useCallback((run: Run) => setRuns(items => [run, ...items.filter(x => x.run_id !== run.run_id)].sort((a, b) => b.updated_at.localeCompare(a.updated_at))), []);
  const loadSnapshot = useCallback(async () => {
    const version = generation.current;
    setLoading(true);
    try {
      const next = await request<Bootstrap>('/bootstrap');
      if (version !== generation.current || pendingTarget.current) return;
      if (currentPath.current && next.active_project.path !== currentPath.current) {
        setEvents([]);
        streamEpoch.current++;
        setEpoch(streamEpoch.current);
      }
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
    const ctrl = new AbortController();
    let timer = window.setTimeout(updatePool, 750);
    async function updatePool() {
      try {
        const next = await request<Bootstrap>('/bootstrap', undefined, ctrl.signal);
        if (ctrl.signal.aborted || next.active_project.path !== data?.active_project.path) return;
        setData(current => current === data ? { ...current, hosts: next.hosts, pool: next.pool,
          pool_refresh_pending: next.pool_refresh_pending } : current);
      } catch {
        if (!ctrl.signal.aborted) timer = window.setTimeout(updatePool, 3000);
      }
    }
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, [data, switching]);
  const refreshRuns = useCallback(async () => { const version = generation.current; const result = await request<{ runs: Run[] }>('/runs'); if (version === generation.current && !needsSnapshot.current) setRuns(result.runs); }, []);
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
            const result = await act(() => request<Pick<Bootstrap, 'active_project'>>(
              removing ? '/projects/remove' : '/projects/select', removing ? { path: desired.remove } : desired),
              removing ? '已从工作目录移除' : undefined);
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
    const version = streamEpoch.current;
    let active = true;
    const source = new EventSource(`${apiBase()}/api/v6/events?nonce=${encodeURIComponent(window.__WB_BOOTSTRAP__?.nonce || '')}`);
    source.onopen = () => {
      if (!active || version !== streamEpoch.current) return;
      setConnection('online');
      if (!needsSnapshot.current && currentPath.current) void act(refreshRuns);
    };
    source.onerror = () => { if (active && version === streamEpoch.current) setConnection('reconnecting'); };
    const receive = (type: string) => (event: MessageEvent) => {
      if (!active || version !== streamEpoch.current || needsSnapshot.current) return;
      try {
        const payload = JSON.parse(event.data);
        if (type === 'stream_reset') {
          setRuns(payload.runs);
          setEvents([{ ...payload.terminal, type, id: ++serial.current }]);
          notify('部分实时输出已省略，已同步当前项目的任务和终端状态。');
          return;
        }
        const item: StreamEvent = { ...payload, type, id: ++serial.current };
        if (type === 'run_updated' && payload.run) upsertRun(payload.run);
        if (type === 'run_chunk') setRuns(all => all.map(run => run.run_id !== payload.run_id ? run : { ...run, stages: run.stages.map(stage => stage.stage_id !== payload.stage_id || (stage.attempt || 1) !== (payload.attempt || 1) ? stage : { ...stage, ...(payload.stream === 'stdout' ? { output: (stage.output || '') + payload.text } : payload.stream === 'stderr' ? { stderr: (stage.stderr || '') + payload.text } : {}) }) }));
        setEvents(all => [...all.slice(-1499), item]);
      } catch { notify('收到无法解析的实时事件，请刷新连接。', true); }
    };
    ['run_chunk', 'run_updated', 'terminal_started', 'terminal_chunk', 'terminal_exit', 'stream_reset'].forEach(type => source.addEventListener(type, receive(type)));
    return () => { active = false; source.close(); setConnection('connecting'); };
  }, [epoch, act, notify, refreshRuns, upsertRun]);
  return <Context.Provider value={{ flushCanvas, data, runs, events, connected: connection === 'online', connection, loading, error, epoch, refresh, refreshRuns, selectProject, switching, snapshotUnavailable, upsertRun, notify, act }}>{children}<div className="toast-stack" aria-live="polite">{toasts.map(t => <button className={`toast ${t.error ? 'error' : ''}`} key={t.id} onClick={() => setToasts(all => all.filter(x => x.id !== t.id))}>{t.error ? '!' : '✓'} {t.error ? uiError(t.message) : uiText(t.message)}<span>×</span></button>)}</div></Context.Provider>;
}
