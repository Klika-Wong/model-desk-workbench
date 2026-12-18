import { uiError, uiText } from '../i18n';
import { useEffect, useState } from 'react';
import { number, request } from '../api/client';

type Counts = { calls: number; input: number; output: number; input_known: number; output_known: number };
type Model = Counts & { model: string; host: string };
type Company = Counts & { company: string; models: Model[] };
type Report = Counts & { day: string; companies: Company[]; errors: string[] };

function tokens(row: Counts, field: 'input' | 'output') {
  const known = field === 'input' ? row.input_known : row.output_known;
  if (!known) return '—';
  return number(row[field]) + (known < row.calls ? '（部分）' : '');
}

export default function CompanyUsage() {
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        const next = await request<Report>('/usage/companies/today', undefined, controller.signal);
        if (!controller.signal.aborted) { setReport(next); setError(''); }
      } catch (err) {
        if (!controller.signal.aborted) setError((err as Error).message);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, 15000);
      }
    }
    void refresh();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, []);
  return <section className="account-quota" aria-label={uiText("按模型所属公司统计")}>
    <header><h2>{uiText("今日模型调用")}</h2><small>{report?.day}{uiText(" · 本机 · UTC+8")}</small></header>
    {error && <p role="alert">{uiError(error)}</p>}
    {report ? <>
      <p>{report.errors.length && !report.calls ? '—' : number(report.calls)}{uiText(" 次调用 · 输入")}{tokens(report, 'input')}{uiText(" Token · 输出")}{tokens(report, 'output')} Token</p>
      {report.errors.length > 0 && <p role="status">{uiText("部分来源读取失败：")}{report.errors.join('、')}</p>}
      {report.companies.map(row => <details key={row.company}>
        <summary>{row.company === '未识别公司' ? uiText(row.company) : row.company} · {number(row.calls)}{uiText(" 次 · 输入")}{tokens(row, 'input')}{uiText(" · 输出")}{tokens(row, 'output')}</summary>
        <table className="native-table"><thead><tr><th>{uiText("模型")}</th><th>{uiText("记录来源")}</th><th>{uiText("调用次数")}</th><th>{uiText("输入 Token")}</th><th>{uiText("输出 Token")}</th></tr></thead>
          <tbody>{row.models.map(m => <tr key={JSON.stringify([m.host,m.model])}><td>{m.model}</td><td>{m.host}</td><td>{number(m.calls)}</td><td>{tokens(m,'input')}</td><td>{tokens(m,'output')}</td></tr>)}</tbody>
        </table></details>)}
      {!report.calls && !report.errors.length && <p>{uiText("今天暂无可读取的模型调用记录。")}</p>}
    </> : !error && <p>{uiText("正在读取本机用量…")}</p>}
  </section>;
}
