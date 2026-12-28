import { useCallback, useSyncExternalStore, type SetStateAction } from 'react';

// Unsent text stays in this window's memory. No storage or server transport.
const drafts = new Map<string,string>();
export const hasSessionDrafts = () => drafts.size !== 0;
const listeners = new Set<() => void>();
const maxEntries = 64;
const maxUnits = 262144;

// Fail closed instead of truncating large drafts. The original Map stays
// authoritative until Qt has verified the snapshot and discarded the page.
export function snapshotDrafts() {
  if (drafts.size > maxEntries) return false;
  let units = 0;
  for (const [key, text] of drafts) {
    units += key.length + text.length;
    if (!text || units > maxUnits) return false;
  }
  const packet = JSON.stringify([...drafts]);
  return packet.length <= maxUnits ? packet : false;
}

export function recoverDrafts(packet: string): boolean {
  if (typeof packet !== 'string' || packet.length > maxUnits) return false;
  try {
    const rows: unknown = JSON.parse(packet);
    if (!Array.isArray(rows) || !rows.length || rows.length > maxEntries) return false;
    const parsed = new Map<string,string>();
    for (const row of rows) {
      if (!Array.isArray(row) || row.length !== 2) return false;
      const [key, text] = row;
      if (typeof key !== 'string' || typeof text !== 'string' || !text || parsed.has(key)) return false;
      const parts = JSON.parse(key);
      if (!Array.isArray(parts) || parts.length !== 3 || !parts.every(v => typeof v === 'string') ||
          !parts[0] || !parts[1] || JSON.stringify(parts) !== key) return false;
      parsed.set(key, text);
    }
    if (drafts.size) return snapshotDrafts() === packet;
    for (const [key,text] of parsed) drafts.set(key, text);
    listeners.forEach(listener => listener());
    return snapshotDrafts() === packet;
  } catch {
    return false;
  }
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useSessionDraft(project: string, host: string, task = '') {
  const key = JSON.stringify([project,host,task]);
  const read = () => drafts.get(key) ?? '';
  const value = useSyncExternalStore(subscribe, read, read);
  const update = useCallback((action: SetStateAction<string>) => {
    const before = drafts.get(key) ?? '';
    const after = typeof action === 'function' ? action(before) : action;
    if (before === after) return;
    if (after) drafts.set(key,after);
    else drafts.delete(key);
    listeners.forEach(listener => listener());
  }, [key]);
  return [value,update] as const;
}
