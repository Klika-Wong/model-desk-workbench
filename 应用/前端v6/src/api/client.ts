import { uiLocale, uiText } from '../i18n';
export const apiBase = () => window.__WB_BOOTSTRAP__?.apiBase || '';
const activeWrites = new Set<Promise<unknown>>();
let projectEpoch = 0;
export function bindProjectEpoch(next: number) {
  if (!Number.isSafeInteger(next) || next < projectEpoch) throw new Error('工作目录已切换，请刷新当前项目后重试。');
  projectEpoch = next;
}
let switching = false;
let snapshotReady = true;
export function idleProject(epoch: number) {
  return epoch === projectEpoch && snapshotReady && !switching && activeWrites.size === 0;
}
export async function pauseProjectWrites() {
  switching = true;
  await Promise.allSettled([...activeWrites]);
}
export function resumeProjectWrites(ready = true) {
  switching = false;
  snapshotReady = ready;
}
export async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  if (path.split('?')[0] === '/bootstrap' || path === '/projects/select' || path === '/projects/remove') return fetchJson<T>(path, body, signal);
  if (switching) throw new Error('正在切换工作目录，请稍后再试。');
  if (!snapshotReady) throw new Error('请重新连接并读取当前项目后再保存。');
  if (body === undefined) return fetchJson<T>(path, body, signal);
  const write = fetchJson<T>(path, body, signal);
  activeWrites.add(write);
  try { return await write; } finally { activeWrites.delete(write); }
}
async function fetchJson<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const epoch = projectEpoch;
  const response = await fetch(`${apiBase()}/api/v6${path}`, { method: body === undefined ? 'GET' : 'POST', headers: { 'X-WB-Project-Epoch': String(epoch), 'X-WB-Nonce': window.__WB_BOOTSTRAP__?.nonce || '', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) }, body: body === undefined ? undefined : JSON.stringify(body), signal });
  const data = await response.json().catch(() => { throw new Error('服务未返回有效 JSON，请检查 V6 服务连接。'); });
  if (!response.ok || data.ok === false) throw new Error(data.error || `请求失败 (${response.status})`);
  if (epoch !== projectEpoch) throw new Error('工作目录已切换，请刷新当前项目后重试。');
  return data as T;
}
export const enc = encodeURIComponent;
export function readLocal<T>(key: string, fallback: T): T { try { const value = localStorage.getItem(`wb-v6:${key}`); return value ? JSON.parse(value) : fallback; } catch { return fallback; } }
export function saveLocal(key: string, value: unknown) { try { localStorage.setItem(`wb-v6:${key}`, JSON.stringify(value)); } catch { /* Storage may be disabled by the desktop host. */ } }
export const number = (n: number | null | undefined) => n == null ? uiText('未知') : n.toLocaleString(uiLocale());
export const time = (value?: string) => value ? new Date(value).toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' }) : '—';
