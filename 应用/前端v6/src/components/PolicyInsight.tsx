import { uiLocale } from '../i18n';
import { reportRows, type ShadowReport } from '../shadowReport';

type Cache = { calls: number; cached: number | null; uncached: number | null; hit_rate: number | null;
  currency: string | null; estimate: string | null; actual: string | null };
type Plan = {cost: string; currency: string; latency_ms: number; cached: number;
  parts: {generation: string; handoff: string; tools: string; review: string}};
type Quote = {reason: string; action: string; continuation?: Plan; switch?: Plan; saving?: string;
  target?: {host: string; model: string; effort: string}};
export type Insight = { cache?: {initial: Cache; followup: Cache; unclassified: number} | null;
  quote?: Quote; evaluations?: ShadowReport[] };

export default function PolicyInsight({ data }: { data: Insight }) {
  const en = uiLocale() === 'en';
  const l = (zh: string, english: string) => en ? english : zh;
  const q = data.quote;
  const cache = data.cache;
  const reason: Record<string, string> = {
    pinned_or_unknown: '已锁定选择或未获准切换', stale_or_unconfirmed: '任务已变化或存在待核对操作',
    quality_or_permission: '质量或授权条件未满足', uncertain: '计价或交接证据不完整',
    handoff_mismatch: '交接内容或验收要求不一致', scope_changed: '请求范围与资源核验不符',
    latency: '切换等待过长', insufficient_savings: '收益不足', net_savings: '扣除交接等开销后有净节省',
    price_mismatch: '价格版本不一致', same_selection: '选择未变化', stale_snapshot: '资源快照已过期',
    explicit_selection_unavailable: '指定候选不可用', incomplete_snapshot: '资源证据不完整',
    ineligible_candidate: '候选不符合要求', incomparable: '两种方案无法按相同条件比较'
  };
  return <>
    {q && <details open>
      <summary>{q.action === 'suggest_switch' ? l('可考虑切换', 'Consider switching') : l('建议继续原会话', 'Keep the session')}</summary>
      <p>{en ? q.reason.replace(/_/g, ' ') : reason[q.reason] ?? q.reason}
        {q.target && <> · {q.target.host} / {q.target.model} / {q.target.effort}</>}</p>
      {q.continuation && q.switch && <>
        {[q.continuation, q.switch].map((p,i) => <p key={i}>
          <strong>{i ? l('切换', 'Switch') : l('继续', 'Continue')} · {p.cost} {p.currency}</strong> · {p.latency_ms} ms
          <br/>{l('生成', 'Generation')} {p.parts.generation} · {l('交接', 'Transfer')} {p.parts.handoff}
          {' · '}{l('工具', 'Tools')} {p.parts.tools} · {l('复核', 'Review')} {p.parts.review}
          {' · '}{l('复用输入', 'Cached input')} {p.cached}
        </p>)}
        <p>{l('预计节省', 'Estimated saving')} {q.saving} {q.continuation.currency}</p>
      </>}
      <small>{l('仅供比较，未切换或发送数据。','Comparison only. No switch or transfer.')}</small>
    </details>}
    {cache && (cache.initial.calls + cache.followup.calls > 0) && <details>
      <summary>{l('首次加载与追问缓存','Initial and follow-up cache')}</summary>
      {[cache.initial,cache.followup].map((c,i) => <p key={i}>
        <strong>{i ? l('追问','Follow-up') : l('首次','Initial')} · {c.calls}</strong>
        {' · '}{l('命中','Hits')} {c.cached ?? '—'} · {l('未命中','Misses')} {c.uncached ?? '—'}
        {' · '}{c.hit_rate == null ? '—' : (100*c.hit_rate).toFixed(1)+'%'}
        <br/>{l('实付','Billed')} {c.actual ?? '—'} · {l('估算','Estimated')} {c.estimate ?? '—'} {c.currency}
      </p>)}
      <small>{l('无法分类','Unclassified')} {cache.unclassified}</small>
    </details>}
    {data.evaluations?.map(r => <details key={r.policy}>
      <summary>{l('已核验策略对照','Verified comparison')} · {r.policy} · {r.currency}</summary>
      <p>{l('测试支出 / 预算','Test spend / budget')} {r.evaluation.spent ?? '—'} / {r.evaluation.budget ?? '—'}</p>
      {r.extra_uncached !== null && <p>{l('新增未命中输入','Extra uncached input')} {r.extra_uncached}</p>}
      <div style={{overflowX:'auto'}}><table className="native-table">
        <thead><tr><th>{l('指标','Metric')}</th><th>{l('策略前','Before')}</th><th>{l('策略后','After')}</th></tr></thead>
        <tbody>{reportRows(r,en).map(([key,a,b]) => <tr key={key}><th scope="row">{key}</th><td>{a}</td><td>{b}</td></tr>)}</tbody>
      </table></div>
    </details>)}
  </>;
}
