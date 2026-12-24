import TaskProgress, {useContextMode} from './TaskProgress';
import SaveToKnowledge from './SaveToKnowledge';
import ExecutionSteps, { type ToolStep } from './ExecutionSteps';
import { pollWhileVisible } from '../pollWhileVisible';
import { useWorkbench } from '../store';
import { useEffect, useRef, useState } from 'react';
import { enc, request } from '../api/client';
import { uiError, uiText } from '../i18n';
import type { PoolEntry } from '../types/v6';

type Task = { id: string; title: string };
type Turn = { id: string; model: string; status: string; question: string; answer: string; first_ms: number | null;
  actual_model?: string; model_source?: string; steps?: ToolStep[]; steps_omitted?: boolean;
  usage: { input_tokens?: number; output_tokens?: number }; changed: string[] };

export function TurnModel({host, turn}: {host: string; turn: Turn}) {
  if (host !== 'gemini') return <strong>{turn.model}</strong>;
  const actual = turn.model_source === 'native_session' && turn.actual_model;
  return <strong>{uiText('请求型号')} {turn.model} · {uiText('实际型号')} {actual || uiText('未提供')}</strong>;
}

function Conversation({ project, task, entries, active, host, insert, consumed }: { insert?:string; consumed?:()=>void; host: string; project: string; task: string; entries: PoolEntry[]; active: boolean }) {
  const context = useContextMode(project,task,host);
  const [model, setModel] = useState('');
  const [text, setText] = useState('');
  useEffect(() => { if (insert) {setText(v=>[v,insert].filter(Boolean).join('\n\n'));consumed?.();} }, [insert]);
  const [turns, setTurns] = useState<Turn[]>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [readError, setReadError] = useState('');
  const last = turns?.at(-1);
  const output = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    if (follow.current && output.current) output.current.scrollTop = output.current.scrollHeight;
  }, [last?.id, last?.status, last?.steps?.length, last?.answer.length]);
  const selected = model || last?.model || entries[0]?.model || '';
  const blocked = last?.status === 'pending' || last?.status === 'unknown';
  const submission = useRef<{body:string; id:string} | null>(null);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const { connected } = useWorkbench();
  useEffect(() => {
    if (!active || !connected) return;
    return pollWhileVisible(async signal => {
      const r = await request<{turns: Turn[]}>(`/workspace/task-dialogue?project=${enc(project)}&task_id=${enc(task)}&host=${enc(host)}`, undefined, signal);
      if (signal.aborted) return;
      setTurns(r.turns);
      setReadError('');
      if (busyRef.current || r.turns.at(-1)?.status === 'pending') return 1000;
    }, e => setReadError(e.message), 1000);
  }, [project, task, active, refresh, host, connected]);
  async function reconcile() {
    if (!last || !blocked || busy) return;
    setBusy(true); setError('');
    try {
      await request('/workspace/task-dialogue', { project, host, task_id: task, action: 'reconcile', turn_id: last.id });
      submission.current = null;
      if (text.trim() === last.question) setText('');
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); setRefresh(n => n + 1); }
  }
  async function send() {
    if (!text.trim() || busyRef.current || blocked) return;
    const payload = { project, host, task_id: task, model: selected, text: text.trim(), context_mode: context.mode };
    const body = JSON.stringify(payload);
    if (submission.current?.body !== body) submission.current = { body, id: crypto.randomUUID() };
    busyRef.current = true;
    follow.current = true;
    setBusy(true); setRefresh(n => n + 1); setError('');
    try {
      await request('/workspace/task-dialogue', { ...payload, submission_id: submission.current.id });
      submission.current = null;
      setText('');
    } catch (e) { setError(String(e)); }
    finally { busyRef.current = false; setBusy(false); setRefresh(n => n + 1); }
  }
  return <>
    <header><label>{uiText("型号")}{entries.length ? <select value={selected} disabled={busy || blocked} onChange={e => setModel(e.target.value)}>
      {selected && !entries.some(e => e.model === selected) && <option disabled>{selected}</option>}
      {entries.map(e => <option key={e.id} value={e.model}>{e.model}</option>)}
    </select> : <small role="status">{uiText("此客户端暂无可派发型号，请检查模型池。")}</small>}</label></header>
    <TaskProgress {...context} key={JSON.stringify([project,task,host])} project={project} task={task} host={host}
      active={active && connected} change={last?.id + '/' + last?.status}/>
    <div className="agy-transcript scroll" aria-live="polite" ref={output} onScroll={e => {
      const el = e.currentTarget; follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    }}>
      {turns?.map(t => <article key={t.id}><strong>{uiText('你')}</strong><pre>{t.question}</pre>
        <ExecutionSteps steps={t.steps} live={t.status === 'pending' && connected && !readError} omitted={t.steps_omitted}/>
        <TurnModel host={host} turn={t}/>
        <pre>{t.answer || uiText(t.status === 'pending' ? '正在等待回复…' : t.status === 'reconciled' ? '已人工核对结束' : t.status === 'unavailable' ? '本轮线路不可用' : '本轮结果待核对')}</pre>
        {t.answer && <SaveToKnowledge title={t.question} text={t.answer} source={host + " / " + task}/>}
        <small className="muted">{uiText('首字')} {t.first_ms == null ? '—' : (t.first_ms / 1000).toFixed(2) + ' s'} · {uiText('输入')} {t.usage.input_tokens ?? '—'} · {uiText('输出')} {t.usage.output_tokens ?? '—'}</small>
      </article>)}
    </div>
    {(error || readError || last?.status === 'unknown') && <p role="alert">{uiError(error || readError) || uiText('本轮结果待核对')}</p>}
    {blocked && <button type="button" disabled={busy} onClick={() => void reconcile()}>{uiText('已核对原生会话结束，解除本轮等待')}</button>}
    <form className="row" onSubmit={e => { e.preventDefault(); void send(); }}>
      <textarea value={text} maxLength={16000} disabled={busy} aria-label={uiText('项目消息')} onChange={e => setText(e.target.value)}/>
      <button className="primary" disabled={!turns || busy || blocked || !text.trim() || !entries.some(e => e.model === selected)}>{uiText('发送')}</button>
    </form>
  </>;
}
export default function NativeTaskChat({project, task, select, entries, active, host, insert, consumed}: {
  insert?:string; consumed?:()=>void;
  host: string; project: string; task: string; select: (id: string) => void; entries: PoolEntry[]; active: boolean;
}) {
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const ctrl = new AbortController();
    request<{tasks: Task[]}>('/workspace/cooperative-tasks?project=' + enc(project), undefined, ctrl.signal)
      .then(r => { if (!ctrl.signal.aborted) setTasks(r.tasks); }).catch(e => { if (!ctrl.signal.aborted) setError(String(e)); });
    return () => ctrl.abort();
  }, [project]);
  return <section className="agy-chat"><header><label>{uiText('归属任务')}{tasks?.length ? <select value={task} onChange={e => select(e.target.value)}>
    <option value="">{uiText('选择任务')}</option>{tasks.map(t => <option key={t.id} value={t.id}>{t.title}</option>)}
  </select> : <small role="status">{error ? null : uiText(tasks ? "当前项目暂无协作任务" : "正在读取协作任务…")}</small>}</label></header>
    {!!tasks?.length && !tasks.some(t => t.id === task) && <p className="muted">{uiText("请选择归属任务以打开对话。")}</p>}{error && <p role="alert">{uiError(error)}</p>}
    {task && tasks?.some(t => t.id === task) && <Conversation insert={insert} consumed={consumed} key={host+task} host={host} project={project} task={task} active={active}
      entries={entries.filter(e => e.host === host && e.enabled && e.dispatch_allowed !== false && (e.account_ref || 'default') === 'default')}/>}
  </section>;
}
