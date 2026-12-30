import PolicyInsight, { type Insight } from './PolicyInsight';
import TaskCostsPanel, { type TaskCosts } from './TaskCostsPanel';
import { uiError, uiText, uiLocale } from '../i18n';
import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';
import ShadowComparison from './ShadowComparison';

type Estimate = {
  costs?: TaskCosts;
  insight?: Insight;
  tokens: number | null; turn_count: number; pending_turns: number; calls: number; accepted: number; stages: number;
  by_model: {host: string; model: string; calls: number; tokens: number | null}[];
  samples: {session: string; similarity: number; tokens: number | null; decision: number | null}[];
  minimum: number; baseline: number | null; token_range: [number, number] | null;
  saving: number | null; completion_delta: number | null;
};
const count = (n: number | null) => n === null ? '未知' : n.toLocaleString(uiLocale());
const delta = (n: number) => (n > 0 ? '+' : '') + n;

export default function TaskBenefit({ project, runId, updated, connector = false }: {project: string; runId: string; updated: string; connector?: boolean}) {
  const [data, setData] = useState<Estimate | null>(null);
  const [error, setError] = useState('');
  const [revision, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError('');
    const base = connector ? '/workspace/cooperative-tasks' : '/runs';
    request<Estimate>(`${base}/${enc(runId)}/benefit?project=${enc(project)}`, undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [project, runId, updated, revision, connector]);
  return <details className="padded"><summary><strong>{uiText("任务收益估算")}</strong>
    {data && <span className="muted"> · {count(data.tokens)} Token · {connector ? uiText('验收项已确认') : uiText('阶段已验收')} {data.accepted}/{data.stages}</span>}
  </summary>
    {error && <p role="alert">{uiError(error)}</p>}
    {!data && !error && <p>{uiText("正在读取项目台账…")}</p>}
    {data && <>
      {data.insight && <PolicyInsight data={data.insight}/>}
      {data.costs && <TaskCostsPanel costs={data.costs}/>}
      {connector && <p>{uiText("仅统计已关联的调用。整单用量覆盖未知，暂不计算整单节省率。")}</p>}
      {connector && data.turn_count > 0 && <p>{uiText("反重力已登记 ")}{data.turn_count}{uiText(" 条任务消息，")}{data.pending_turns}{uiText(" 条尚未匹配到宿主记录。")}</p>}
      <p>{uiText("任务台账 ")}{data.calls}{uiText(" 次调用，输入与输出合计 ")}{count(data.tokens)}{uiText(" Token。相似原生任务 ")}{data.samples.length}{uiText(" 个。")}</p>
      {!!data.by_model?.length && <details><summary>{uiText("按执行端和型号查看用量")}</summary>
        <ul>{data.by_model.map(g => <li key={JSON.stringify([g.host, g.model])}>
          {g.host} · {g.model} · {g.calls}{uiText(" 次调用 · ")}{count(g.tokens)} Token
        </li>)}</ul></details>}
      <p>{uiText("原生用量中位数 ")}{count(data.baseline)} Token
        {data.token_range && <>{uiText("，样本范围")}{count(data.token_range[0])}–{count(data.token_range[1])}</>}。</p>
      <p>{data.saving === null ? uiText('用量差待估') : data.saving >= 0 ? (uiText("估算少用 ") + (data.saving) + "% Token") : (uiText("估算多用 ") + (-data.saving) + "% Token")}
        {' · '}{data.completion_delta === null ? uiText('整任务验收差值待估') : (uiText("整任务验收差值 ") + (delta(data.completion_delta)) + uiText(" 个百分点"))}</p>
      <p className="small muted">{uiText("按同项目、同宿主型号和任务范围匹配。每项至少需 ")}{data.minimum}{uiText(" 个有对应记录的历史样本。用量差还需本次任务结束且用量齐全；验收差需双方均有整任务结论。")}</p>
      {data.samples.length > 0 && <ul>{data.samples.map(s => <li key={s.session}><code>{s.session}</code>{uiText(" · 相似度 ")}{Math.round(s.similarity * 100)}% · {count(s.tokens)} Token · {s.decision === null ? uiText('验收未知') : s.decision ? uiText('验收通过') : uiText('验收未通过')}</li>)}</ul>}
    </>}
    <ShadowComparison/>
    <button onClick={() => refresh(v => v + 1)}>{uiText("重读估算")}</button>
  </details>;
}
