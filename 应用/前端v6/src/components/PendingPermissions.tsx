import { pollWhileVisible } from '../pollWhileVisible';
import { useWorkbench } from '../store';
import { useEffect, useState } from 'react';
import { BellRing, LoaderCircle } from 'lucide-react';
import { request } from '../api/client';
import { uiError, uiText } from '../i18n';

import PermissionChoices, { type Permission } from './PermissionChoices';
import ExecutionSteps, { type ToolStep } from './ExecutionSteps';

type Pending = Permission & { workdir: string; project: string; session: string };
export type Activity = { turn: string; kind?: 'stage' | 'review' | 'terminal' | 'setup'; project: string; workdir?: string; session?: string; topic: string; task_title?: string; model: string;
  host: string; status: string; started: number; ended?: number; granted?: boolean; automatic?: number;
  waiting?: number; steps: (ToolStep & {decision?: string})[]; omitted?: boolean };
type Feed = {items: Pending[]; activity?: Activity[]};
const decisions: Record<string,string> = {waiting:'待授权',allowed:'已允许',denied:'已拒绝',automatic:'自动允许',cancelled:'已取消',unknown:'结果未确认'};
function status(a: Activity) {
  if (a.waiting) return '待授权';
  if (a.status === 'connecting') return '正在连接';
  if (a.status === 'selecting') return '正在切换型号';
  if (a.status === 'preparing') return '准备中';
  if (a.kind === 'review') return '正在复审';
  if (a.status === 'running') return '正在执行';
  if (a.status === 'cancelling') return '正在停止';
  if (a.status === 'cancelled') return '已取消';
  if (a.status === 'completed') return '已收到回复';
  return '本轮结果待核对';
}
function elapsed(a: Activity) {
  return Math.max(0,Math.floor((a.ended || Date.now()/1000)-a.started)) + ' s';
}
function latest(a: Activity) {
  if (a.kind === 'terminal') return uiText('在所属项目的终端查看输出');
  const step = a.steps.at(-1);
  if (!step) return uiText(a.kind === 'setup' ? '等待宿主响应' : a.kind ? '准备中' : '等待宿主回传步骤');
  const result = step.status && ({completed:'已完成',success:'已完成',failed:'失败',error:'失败',
    cancelled:'已取消',denied:'已拒绝'} as Record<string,string>)[step.status];
  const label = step.decision === 'waiting' ? uiText(step.label) : stepLabel(step);
  return label + (result && result !== decisions[step.decision || ''] ? ' · ' + uiText(result) : '');
}
function stepLabel(step: Activity['steps'][number]) {
  return (step.decision ? uiText(decisions[step.decision]) + ' · ' : '') + uiText(step.label);
}
const emptyFeed: Activity[] = [];
export default function PendingPermissions({onFeed}: {onFeed?: (rows: Activity[]) => void}) {
  const [{items=[],activity=emptyFeed}, setFeed] = useState<Feed>({items:[],activity:[]});
  useEffect(() => { onFeed?.(activity); }, [activity, onFeed]);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    const open = () => setExpanded(true);
    window.addEventListener('workbench:activity', open);
    return () => window.removeEventListener('workbench:activity', open);
  }, []);
  const [hidden, setHidden] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { connected, switching, snapshotUnavailable } = useWorkbench();
  const [pollError, setPollError] = useState('');
  useEffect(() => {
    if (!connected || switching || snapshotUnavailable || busy) return;
    return pollWhileVisible(async signal => {
      const next = await request<Feed>('/agy/pending', undefined, signal);
      if (signal.aborted) return;
      setPollError('');
      // Keep active ticks live for elapsed time, but skip repeated empty snapshots.
      setFeed(previous => !previous.items?.length && !previous.activity?.length &&
        !next.items?.length && !next.activity?.length ? previous : next);
      if (!next.items?.length && !next.activity?.length) setExpanded(false);
      return next.items?.length || next.activity?.some(a=>!a.ended) ? 900 : 1800;
    }, e => setPollError(e.message), 1800);
  }, [connected, switching, snapshotUnavailable, busy]);
  async function decide(data: object) {
    setBusy(true); setError('');
    try {
      await request('/agy/pending', data);
      setFeed(await request<Feed>('/agy/pending'));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  const runs = activity.filter(a => !a.ended || !hidden.includes(a.turn))
    .sort((a,b) => Number(!!b.waiting)-Number(!!a.waiting) || Number(!!a.ended)-Number(!!b.ended));
  const active = runs.filter(a=>!a.ended);
  const first = runs.find(a => a.project === items[0]?.project && a.session === items[0]?.session) || runs[0];
  const step = first?.steps.at(-1);
  const waitingOnly = items.length > 0 && !first?.waiting;
  const disabled = busy || switching || !connected || snapshotUnavailable;
  if (!first && !items.length && !error && !pollError) return null;
  return <section className="pending-permissions" aria-label={uiText('任务流程')}>
    {(!!items.length || first) && <><div className="permission-notice">
      {!!items.length && <BellRing size={18} aria-hidden="true"/>}
      <strong role="status">{items.length ? uiText('Antigravity 待授权') + ' · ' + items.length :
        active.length ? uiText('运行任务') + ' · ' + active.length : first.host + ' · ' + uiText(status(first))}</strong>
      {!items.length && active.length > 0 ? <span className="muted truncate">{uiText('关闭窗口后任务继续在后台运行')}</span> :
      <span className="truncate" title={items[0]?.project || first?.project}>
        {(items[0]?.project || first?.project)?.split(/[\\/]/).pop()} · {first?.task_title && !waitingOnly && first.task_title + ' · '}
        {items[0]?.title || (step ? latest(first) : first?.model)}
      </span>}
      {first?.ended && !waitingOnly && <small>{elapsed(first)}</small>}
      <button aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{uiText(expanded ? '收起流程' : items.length ? '查看请求' : '查看流程')}</button>
      {!items.length && first?.ended && <button onClick={() => {setHidden(activity.map(a=>a.turn));setExpanded(false);}}>{uiText('关闭')}</button>}
    </div>
    {!!active.length && !expanded && <div className="running-tasks scroll">
      {active.map(a => {
        const current = latest(a);
        const title = a.task_title || (a.topic === 'project' ? uiText('项目对话') : a.topic);
        return <button type="button" className="running-task" key={a.turn} onClick={()=>setExpanded(true)}>
          <span className="task-state" data-waiting={!!a.waiting}>
            {a.waiting ? <BellRing size={14} aria-hidden/> : <LoaderCircle size={14} aria-hidden/>}
            {uiText(status(a))}
          </span>
          <strong className="truncate" title={a.project + ' · ' + title}>{a.project.split(/[\\/]/).pop()} · {uiText(title)}</strong>
          <span className="truncate" title={a.model}>{uiText(a.host)}{a.model && ' · ' + a.model}</span>
          <span className="truncate" title={current}>
            {a.granted && uiText('本任务已授权') + ' · '}
            {current}
          </span>
          <time>{elapsed(a)}</time>
        </button>;
      })}
    </div>}
    {expanded && <div className="pending-list scroll">
      {items.map(p => <article key={p.receipt || JSON.stringify([p.project,p.session,p.id])}>
        <small>{p.project}{p.workdir && p.workdir !== p.project && <> · {uiText('执行目录')} {p.workdir}</>}</small>
        <strong>{p.title}</strong>{p.detail && <pre>{p.detail}</pre>}
        <PermissionChoices item={p} busy={disabled} decide={(choice,scope) => void decide({
          receipt:p.receipt, turn:p.turn, project:p.project, workdir:p.workdir, session:p.session,
          id:p.id, title:p.title, detail:p.detail, choice, scope })}/>
      </article>)}
      {runs.map(a => <article key={a.turn}>
        <div className="row wrap">
          <strong>{uiText(a.host)}{a.model && ' · ' + a.model} · {uiText(status(a))}</strong><small>{elapsed(a)}</small>
          {!!a.automatic && <small>{uiText('自动允许')} · {a.automatic}</small>}
          {a.granted && <button disabled={disabled} onClick={() => void decide({action:'revoke', turn:a.turn,
            project:a.project, workdir:a.workdir, session:a.session})}>{uiText('撤回本任务授权')}</button>}
        </div>
        <small title={a.topic}>{uiText(a.task_title) || (a.topic === 'project' ? uiText('项目对话') : a.topic)} · {a.workdir || a.project}</small>
        {a.omitted && <small>{uiText('仅显示部分操作')}</small>}
        {a.steps.length ? <ExecutionSteps steps={a.steps.map(s=>({...s,label:stepLabel(s)}))}
          live={a.status==='running' && connected && !pollError}/> : <small>{a.kind ? latest(a) : uiText('宿主尚未回传工具步骤')}</small>}
      </article>)}
    </div>}</>}
    {pollError && <div role="alert">{uiText('待授权请求读取失败')} · {uiError(pollError)}</div>}
    {error && <div role="alert">{uiError(error)} <button onClick={() => setError('')}>{uiText('关闭')}</button></div>}
  </section>;
}
