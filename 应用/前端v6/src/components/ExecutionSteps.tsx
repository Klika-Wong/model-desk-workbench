import { Ban, Check, ChevronRight, CircleHelp, CircleX, LoaderCircle } from 'lucide-react';
import { uiText } from '../i18n';
import './execution-steps.css';

export type ToolStep = { label: string; status?: string; detail?: string };
const appearance = {
  completed: [Check, '已完成'],
  running: [LoaderCircle, '进行中'],
  failed: [CircleX, '失败'],
  cancelled: [Ban, '已取消'],
  unknown: [CircleHelp, '结果未确认'],
} as const;

function stateOf(status: string | undefined, live: boolean) {
  switch (status) {
    case 'completed': case 'success': return 'completed';
    case 'failed': case 'error': case 'denied': return 'failed';
    case 'cancelled': case 'canceled': return 'cancelled';
    case undefined: case 'pending': case 'in_progress': case 'running': return live ? 'running' : 'unknown';
    default: return 'unknown';
  }
}

export default function ExecutionSteps({ steps, live, omitted }: {
  steps?: ToolStep[]; live: boolean; omitted?: boolean;
}) {
  if (!steps?.length) return null;
  return <ol className="execution-steps" aria-label={uiText('执行步骤')} aria-live="polite">
    {steps.map(({ label, status, detail }, i) => {
      const state = stateOf(status, live);
      const [Icon, text] = appearance[state];
      const line = <span className="execution-step-line" title={uiText(text)}>
        <Icon aria-hidden size={16} strokeWidth={2.2}/>
        <span>{uiText(label)}</span>
        <small className={state === 'completed' ? 'sr-only' : ''}>{uiText(text)}</small>
        {detail && <ChevronRight className="step-expand" size={13} aria-hidden/>}
      </span>;
      return <li key={i} data-step={state}>
        {detail ? <details><summary>{line}</summary><pre>{detail}</pre></details> : line}
      </li>;
    })}
    {omitted && <li><small>{uiText('仅显示前 64 项操作')}</small></li>}
  </ol>;
}
