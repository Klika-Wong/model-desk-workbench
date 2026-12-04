import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { apiBase, request } from './api/client';
import type { Bootstrap, Run, StreamEvent } from './types/v6';
type Store = { data: Bootstrap | null; runs: Run[]; events: StreamEvent[]; connected: boolean; loading: boolean; error: string; epoch: number; refresh: () => Promise<void>; refreshRuns: () => Promise<void>; projectChanged: () => Promise<void>; upsertRun: (run: Run) => void; notify: (message: string, error?: boolean) => void; act: <T>(fn: () => Promise<T>, message?: string) => Promise<T | undefined> };
const Context = createContext<Store>(null!);
export const useWorkbench = () => useContext(Context);
export function WorkbenchProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<Bootstrap | null>(null), [runs, setRuns] = useState<Run[]>([]), [events, setEvents] = useState<StreamEvent[]>([]), [connected, setConnected] = useState(false), [loading, setLoading] = useState(true), [error, setError] = useState(''), [epoch, setEpoch] = useState(0);
  const [toasts, setToasts] = useState<{ id: number; message: string; error?: boolean }[]>([]);
  const serial = useRef(0), generation = useRef(0);
  const notify = useCallback((message: string, error = false) => { const id = ++serial.current; setToasts(t => [...t.slice(-3), { id, message, error }]); window.setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 6500); }, []);
  const act = useCallback(async <T,>(fn: () => Promise<T>, message?: string) => { try { const result = await fn(); if (message) notify(message); return result; } catch (e) { notify(e instanceof Error ? e.message : String(e), true); return undefined; } }, [notify]);
  const upsertRun = useCallback((run: Run) => setRuns(items => [run, ...items.filter(x => x.run_id !== run.run_id)].sort((a, b) => b.updated_at.localeCompare(a.updated_at))), []);
  const refresh = useCallback(async () => { const version = generation.current; setLoading(true); try { const next = await request<Bootstrap>('/bootstrap'); if (version !== generation.current) return; setData(next); setRuns(next.runs || []); setError(''); } catch (e) { if (version === generation.current) setError(e instanceof Error ? e.message : String(e)); } finally { if (version === generation.current) setLoading(false); } }, []);
  const refreshRuns = useCallback(async () => { const version = generation.current; const result = await request<{ runs: Run[] }>('/runs'); if (version === generation.current) setRuns(result.runs); }, []);
  const projectChanged = useCallback(async () => { generation.current++; setData(null); setRuns([]); setEvents([]); setEpoch(x => x + 1); await refresh(); }, [refresh]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const version = generation.current;
    let active = true;
    const source = new EventSource(`${apiBase()}/api/v6/events?nonce=${encodeURIComponent(window.__WB_BOOTSTRAP__?.nonce || '')}`);
    source.onopen = () => { setConnected(true); void refresh(); };
    source.onerror = () => setConnected(false);
    const receive = (type: string) => (event: MessageEvent) => {
      if (!active || version !== generation.current) return;
      try {
        const payload = JSON.parse(event.data); const item: StreamEvent = { ...payload, type, id: ++serial.current };
        if (type === 'run_updated' && payload.run) upsertRun(payload.run);
        if (type === 'run_chunk') setRuns(all => all.map(run => run.run_id !== payload.run_id ? run : { ...run, stages: run.stages.map(stage => stage.stage_id !== payload.stage_id || (stage.attempt || 1) !== (payload.attempt || 1) ? stage : { ...stage, ...(payload.stream === 'stdout' ? { output: (stage.output || '') + payload.text } : payload.stream === 'stderr' ? { stderr: (stage.stderr || '') + payload.text } : {}) }) }));
        setEvents(all => [...all.slice(-1499), item]);
      } catch { notify('收到无法解析的实时事件，请刷新连接。', true); }
    };
    ['run_chunk', 'run_updated', 'terminal_chunk', 'terminal_exit'].forEach(type => source.addEventListener(type, receive(type)));
    return () => { active = false; source.close(); setConnected(false); };
  }, [epoch, notify, refresh, upsertRun]);
  return <Context.Provider value={{ data, runs, events, connected, loading, error, epoch, refresh, refreshRuns, projectChanged, upsertRun, notify, act }}>{children}<div className="toast-stack" aria-live="polite">{toasts.map(t => <button className={`toast ${t.error ? 'error' : ''}`} key={t.id} onClick={() => setToasts(all => all.filter(x => x.id !== t.id))}>{t.error ? '!' : '✓'} {t.message}<span>×</span></button>)}</div></Context.Provider>;
}
