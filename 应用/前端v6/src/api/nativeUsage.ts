import { request } from './client';

export type SourceRow = { name: string; imported: number | null; note: string; input_tokens?: number; output_tokens?: number };
export type Report = { sources: SourceRow[]; imported_calls: number; observed_at: string };
export function validateReport(report: Report) {
  if (!Array.isArray(report?.sources) || report.sources.some(row => !row || typeof row.name !== 'string')) {
    throw new Error('用量报告缺少有效的来源列表。');
  }
}

const pending = new Map<string, Promise<Report>>();
export function refreshUsage(project: string) {
  const existing = pending.get(project);
  if (existing) return existing;
  const promise = request<Report>('/usage/collect-native', { project }).then(report => {
    validateReport(report);
    window.dispatchEvent(new CustomEvent('native-usage-updated', { detail: { project, report } }));
    return report;
  }).finally(() => pending.delete(project));
  pending.set(project, promise);
  return promise;
}
