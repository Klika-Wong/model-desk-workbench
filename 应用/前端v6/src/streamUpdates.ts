import { resourcePolicy } from './resourcePolicy';
import type { Run, StreamEvent } from './types/v6';

const maxEvents = 1500;
const intervalMs = 40;

// The terminal only reads the run ID and state. Keep full details in the run store.
export function historyItem(event: StreamEvent): StreamEvent {
  if (event.type !== 'run_updated' || !event.run) return event;
  const { run_id, state } = event.run;
  return { ...event, run: { run_id, state } };
}

export function appendEvents(previous: StreamEvent[], batch: StreamEvent[]) {
  if (batch.length >= maxEvents) return batch.slice(-maxEvents);
  const result = previous.slice(Math.max(0, previous.length + batch.length - maxEvents));
  result.push(...batch);
  return result;
}

export function appendOutput(runs: Run[], batch: StreamEvent[]) {
  const changes = new Map<string, StreamEvent[]>();
  for (const e of batch) {
    if (e.type !== 'run_chunk' || !e.run_id || (e.stream !== 'stdout' && e.stream !== 'stderr')) continue;
    const group = changes.get(e.run_id);
    if (group) group.push(e);
    else changes.set(e.run_id, [e]);
  }
  if (!changes.size) return runs;
  let result = runs;
  runs.forEach((run, i) => {
    const events = changes.get(run.run_id);
    if (!events || run.summary) return;
    let stages = run.stages;
    for (const event of events) {
      const index = stages.findIndex(s => s.stage_id === event.stage_id && (s.attempt || 1) === (event.attempt || 1));
      if (index < 0) continue;
      if (stages === run.stages) stages = run.stages.slice();
      if (stages[index] === run.stages[index]) stages[index] = { ...stages[index] };
      const key = event.stream === 'stdout' ? 'output' : 'stderr';
      stages[index][key] = (stages[index][key] || '') + (event.text || '');
    }
    if (stages === run.stages) return;
    if (result === runs) result = runs.slice();
    result[i] = { ...run, stages };
  });
  return result;
}

// Show the first chunk immediately. Bound subsequent work even with throttled background timers.
export function streamBuffer(commit: (batch: StreamEvent[]) => void) {
  let pending: StreamEvent[] = [];
  let chars = 0;
  let timer: number | undefined;
  let last = -Infinity;
  function clear() {
    if (timer !== undefined) window.clearTimeout(timer);
    timer = undefined;
    pending = [];
    chars = 0;
  }
  function flush() {
    if (!pending.length) return;
    const batch = pending;
    clear();
    last = performance.now();
    commit(batch);
  }
  function push(event: StreamEvent) {
    pending.push(event);
    chars += event.text?.length || 0;
    // Keep the stream connected. Background work is still capped by count and size.
    const interval = typeof document !== 'undefined' && document.hidden ? 250 : intervalMs * resourcePolicy().multiplier;
    const delay = interval - (performance.now() - last);
    if (delay <= 0 || pending.length >= 128 || chars >= 65536) flush();
    else if (timer === undefined) timer = window.setTimeout(flush, Math.ceil(delay));
  }
  return { push, flush, clear };
}
