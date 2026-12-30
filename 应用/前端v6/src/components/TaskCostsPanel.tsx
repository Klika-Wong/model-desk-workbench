import { uiText } from '../i18n';

const categories = ['billed', 'price_estimate', 'subscription', 'local_resources'] as const;
type Category = typeof categories[number];
export type TaskCosts = {
  attempts: number;
  categories: Record<Category, {known: Record<string, string>; unknown: number}>;
};

export default function TaskCostsPanel({ costs }: { costs: TaskCosts }) {
  const labels = {
    billed: uiText('账单实付'), price_estimate: uiText('按价表估算'),
    subscription: uiText('订阅与积分'), local_resources: uiText('本机资源')
  };
  return <details>
    <summary>{uiText('任务费用')} · {costs.attempts} {uiText('次已登记尝试')}</summary>
    <dl>{categories.map(key => {
      const row = costs.categories[key];
      const amounts = Object.entries(row.known).map(([unit, value]) => value + ' ' + unit);
      return <div key={key}>
        <dt>{labels[key]}</dt>
        <dd>{amounts.join(' · ') || uiText('未知')}
          {!!row.unknown && !!amounts.length && <small> · {uiText('另有未计量尝试')} {row.unknown}</small>}
        </dd>
      </div>;
    })}</dl>
    <p className="small muted">{uiText('含已登记的失败尝试。不同币种和计费口径分列，估算不计入实付。')}</p>
  </details>;
}
