export const apiBase = () => window.__WB_BOOTSTRAP__?.apiBase || '';
export async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${apiBase()}/api/v6${path}`, { method: body === undefined ? 'GET' : 'POST', headers: { 'X-WB-Nonce': window.__WB_BOOTSTRAP__?.nonce || '', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) }, body: body === undefined ? undefined : JSON.stringify(body), signal });
  const data = await response.json().catch(() => { throw new Error('服务未返回有效 JSON，请检查 V6 服务连接。'); });
  if (!response.ok || data.ok === false) throw new Error(data.error || `请求失败 (${response.status})`);
  return data as T;
}
export const enc = encodeURIComponent;
export function readLocal<T>(key: string, fallback: T): T { try { const value = localStorage.getItem(`wb-v6:${key}`); return value ? JSON.parse(value) : fallback; } catch { return fallback; } }
export function saveLocal(key: string, value: unknown) { try { localStorage.setItem(`wb-v6:${key}`, JSON.stringify(value)); } catch { /* Storage may be disabled by the desktop host. */ } }
export const number = (n: number | null | undefined) => n == null ? '未知' : n.toLocaleString('zh-CN');
export const time = (value?: string) => value ? new Date(value).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : '—';
