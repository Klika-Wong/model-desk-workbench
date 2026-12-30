import { useRef, useState } from 'react';
import { uiLocale } from '../i18n';
import { maxReportSize, readShadowReport, reportRows, type ShadowReport } from '../shadowReport';

export default function ShadowComparison() {
  const english = uiLocale() === 'en';
  const label = (zh: string, en: string) => english ? en : zh;
  const [reports, update] = useState<Record<string, ShadowReport[]>>({});
  const [error, setError] = useState(false);
  const revision = useRef(0);

  async function read(file: File) {
    const id = ++revision.current;
    setError(false);
    try {
      if (file.size > maxReportSize) throw Error('size');
      const next = readShadowReport(await file.text());
      if (id === revision.current) update(old => ({
        ...old, [next.policy]: [next, ...(old[next.policy] ?? []).slice(0, 1)]
      }));
    } catch {
      if (id === revision.current) setError(true);
    }
  }

  return <details>
    <summary>{label('派发策略对照 · 仅离线预览', 'Dispatch comparison · offline preview')}</summary>
    <p className="small muted">{label('选择本地汇总文件。仅在本页显示，不关联当前任务，也不改变派发。',
      'Choose a local summary. It stays on this page and does not affect the current task or dispatch.')}</p>
    <label>{label('读取汇总 JSON', 'Open summary JSON')}
      <input type="file" accept=".json,application/json" onChange={event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (file) void read(file);
      }}/>
    </label>
    {error && <p role="alert">{label('汇总格式不符或超过 64 KiB。', 'Invalid summary or file exceeds 64 KiB.')}</p>}
    {Object.entries(reports).map(([policy, history]) => {
      const r = history[0];
      if (!r) return null;
      const failed = Object.entries(r.checks).filter(([, ok]) => !ok).map(([name]) => name);
      return <section key={policy}>
        <h4>{policy} · {r.kind} · {r.currency}</h4>
        <p>{r.eligible ? label('报告显示各项达标，仍处于旁路。', 'Report meets all targets. Shadow only.')
          : label('未达标项 ', 'Unmet checks ') + failed.join(' · ')}</p>
        <p>{label('独立测试任务 ', 'Separate test tasks ')}{r.evaluation.tasks}
          {' · '}{label('支出 / 预算 ', 'Spend / budget ')}{r.evaluation.spent ?? '—'} / {r.evaluation.budget ?? '—'}</p>
        {r.evaluation.unsettled !== undefined && <p>
          {label('未结算测试 ', 'Unsettled trials ')}{r.evaluation.unsettled}
          {' · '}{label('已知测试支出 ', 'Known test spend ')}{r.evaluation.known_billed ?? '—'}
        </p>}
        {r.extra_uncached !== null && <p>{label('等量输入下新增未命中 Token ', 'Extra uncached tokens at equal input ')}{r.extra_uncached}</p>}
        <div style={{overflowX: 'auto'}}>
          <table className="native-table">
            <thead><tr><th>{label('指标', 'Metric')}</th><th>{label('策略前', 'Before')}</th><th>{label('策略后', 'After')}</th></tr></thead>
            <tbody>{reportRows(r, english).map(([metric, before, after]) =>
              <tr key={metric}><th scope="row">{metric}</th><td>{before}</td><td>{after}</td></tr>)}</tbody>
          </table>
        </div>
        <button type="button" disabled={history.length < 2}
          onClick={() => update(old => ({...old, [policy]: old[policy].slice(1)}))}>{label('回退上份预览', 'Previous preview')}</button>
        <button type="button" onClick={() => update(old => ({...old, [policy]: []}))}>{label('关闭此预览', 'Close preview')}</button>
      </section>;
    })}
  </details>;
}
