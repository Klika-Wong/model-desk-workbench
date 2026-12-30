import Continuation from './Continuation';
import { useTranscriptOutput } from './useTranscriptOutput';
import PermissionChoices, { type Permission } from './PermissionChoices';
import TaskProgress, {useContextMode} from './TaskProgress';
import SaveToKnowledge from './SaveToKnowledge';
import ExecutionSteps from './ExecutionSteps';
import { pollWhileVisible } from '../pollWhileVisible';
import { useWorkbench } from '../store';
import { uiError, uiText } from '../i18n';
import { memo, useEffect, useLayoutEffect, useRef, useState, type SetStateAction } from 'react';
import { request } from '../api/client';

type Option = { id: string; name: string };
type Message = { role: 'user' | 'agent' | 'tool'; text: string; detail?: string; status?: string };

type HistoryPage = { id:string; start:number; end:number; total:number; version:string; unchanged:boolean };
type Chat = {
  history?: HistoryPage;
  phase: string; connection_step?: string; network_route?: string; scoped?: boolean; workdir?: string; session: string; topic?: string; models: Option[]; model: string; messages: Message[];
  omitted_route_chars?: number;
  last_turn?: { first_ms: number | null; usage: { input_tokens?: number; output_tokens?: number } };
  permissions: Permission[]; error: string; usage: { used?: number; size?: number } | null;
};
const phases: Record<string, string> = {
  offline: '未连接', connecting: '正在连接个人账号', selecting: '正在切换型号',
  ready: '已连接', running: '正在执行', cancelling: '正在停止', error: '连接异常',
};

export function Transcript({messages, live}: {messages: Message[]; live: boolean}) {
  const current = messages.map(m => m.role).lastIndexOf('user');
  const rows = [];
  for (let i = 0; i < messages.length; i++) {
    const m = messages[i];
    if (m.role === 'tool') {
      const start = i;
      while (messages[i+1]?.role === 'tool') i++;
      const steps = messages.slice(start, i+1).map(t => ({label:t.text, status:t.status, detail:t.detail}));
      rows.push(<ExecutionSteps key={start} steps={steps} live={live && start > current}/>);
    } else {
      rows.push(<article key={i}><strong>{m.role === 'user' ? uiText('你') : 'Antigravity'}</strong><pre>{m.text}</pre>
        {m.role === 'agent' && m.text && <SaveToKnowledge title={m.text.slice(0,64)} text={m.text} source="Antigravity"/>}
      </article>);
    }
  }
  return <>{rows}</>;
}

const PageTranscript = memo(Transcript);

export default function AntigravityChat({ active, project, openQuota, selectedTask, selectTask, onBoundTask, showTask, input, setInput }: {
  onBoundTask: (task:string) => void;
  active: boolean; project: string; openQuota: () => void; selectedTask?: string; selectTask: (id?: string) => void;
  showTask: (id: string) => void; input: string; setInput: (value: SetStateAction<string>) => void;
}) {
  const [state, setState] = useState<Chat>();
  const [error, setError] = useState('');
  const [connectionError, setConnectionError] = useState('');
  const [tasks, setTasks] = useState<{id: string; title: string}[]>([]);
  const [taskError, setTaskError] = useState('');
  const boundTask = tasks.find(t => t.id === state?.topic)?.id || '';
  const task = selectedTask ?? boundTask;
  useLayoutEffect(() => {
    if (state) onBoundTask(state.topic && state.topic !== 'project' ? state.topic : '');
  }, [state?.topic,onBoundTask]);
  const context = useContextMode(project,task,'antigravity');
  const [workdirs, setWorkdirs] = useState<string[]>([]);
  const [scopedDirs, setScopedDirs] = useState<string[]>([]);
  const [localRelay, setLocalRelay] = useState(false);
  const [chosenDir, chooseDir] = useState('');
  const workdir = [chosenDir, state?.workdir].find(dir => dir && workdirs.includes(dir)) || workdirs[0] || '';
  useEffect(() => {
    const ctrl = new AbortController();
    chooseDir(''); setWorkdirs([]); setScopedDirs([]); setLocalRelay(false);
    request<{workdirs: string[]; scoped_workdirs?: string[]; local_relay_available?: boolean}>('/agy/workdirs?project=' + encodeURIComponent(project), undefined, ctrl.signal)
      .then(r => { if (!ctrl.signal.aborted) { setWorkdirs(r.workdirs || []); setScopedDirs(r.scoped_workdirs || []); setLocalRelay(!!r.local_relay_available); } })
      .catch(e => { if (!ctrl.signal.aborted) setError(String(e)); });
    return () => ctrl.abort();
  }, [project]);
  const changeSession = !!state?.session && workdir !== (state.workdir || project) || selectedTask !== undefined && !!state?.session && (task || 'project') !== (state.topic || 'project');
  const inputRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { inputRef.current?.focus({preventScroll:true}); }, []);
  useEffect(() => {
    const ctrl = new AbortController();
    request<{tasks: typeof tasks}>('/workspace/cooperative-tasks?project=' + encodeURIComponent(project), undefined, ctrl.signal)
      .then(r => { if (!ctrl.signal.aborted) setTasks(r.tasks || []); })
      .catch(e => { if (!ctrl.signal.aborted) setTaskError(String(e)); });
    return () => ctrl.abort();
  }, [project]);
  const [busy, setBusy] = useState(false);
  const sequence = useRef(0);
  const acting = useRef(false);
  const output = useTranscriptOutput();
  const follow = useRef(true);
  const phase = state?.phase || 'offline';
  const mounted = useRef(true);
  const projectRef = useRef(project);
  projectRef.current = project;
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const { connected } = useWorkbench();
  const page = state?.history;
  const currentPage = useRef<HistoryPage | undefined>(undefined);
  const pending = useRef<'older'|'newer'|'latest'|null>(null);
  const [navigation, setNavigation] = useState(0);
  const [paging, setPaging] = useState(false);
  const position = useRef<'top'|'bottom'|null>(null);
  function navigate(direction:'older'|'newer'|'latest') {
    if (acting.current || pending.current || !page) return;
    ++sequence.current;
    pending.current = direction;
    setPaging(true);
    setNavigation(n=>n+1);
  }
  useEffect(() => {
    if (!active || !connected) return;
    return pollWhileVisible(async signal => {
      if (acting.current) return 800;
      const ticket = sequence.current;
      const previous = currentPage.current;
      const direction = pending.current;
      const query = new URLSearchParams({project,view:'window'});
      if (previous) {
        query.set('history_id',previous.id);
        if (!direction) query.set('version',previous.version);
        if (direction==='older') query.set('before',String(previous.start));
        else if (direction==='newer') query.set('after',String(previous.end));
        else if (!direction && (previous.end<previous.total || !follow.current) && previous.end>0)
          query.set('before',String(previous.end));
      }
      const next = await request<Chat>('/agy/state?' + query, undefined, signal);
      if (signal.aborted || ticket !== sequence.current) return 800;
      const history = next.history;
      if (direction || previous?.id!==history?.id) {
        follow.current = !history || history.end===history.total;
        position.current = follow.current || direction==='older' ? 'bottom' : 'top';
      }
      pending.current = null;
      setPaging(false);
      currentPage.current = history;
      setState(old => history?.unchanged && old?.history?.id===history.id &&
        old.history.version===history.version ? {...next,messages:old.messages} : next);
      setConnectionError('');
      return ['offline','error'].includes(next.phase) ? 4000 : 800;
    }, e => {
      pending.current = null;
      setPaging(false);
      setConnectionError(e.message);
    }, 800);
  }, [project, active, connected, navigation]);
  useLayoutEffect(() => {
    const el=output.current;
    if (!el) return;
    if (position.current || follow.current) el.scrollTop = position.current==='top' ? 0 : el.scrollHeight;
    position.current=null;
  }, [state?.messages, page?.end]);
  async function act(op: string, body: Record<string, unknown> = {}) {
    if (acting.current) return;
    const reqProject = project;
    acting.current = true;
    ++sequence.current;
    setBusy(true); setError('');
    try {
      const next = await request<Chat>('/agy/' + op, { project: reqProject, session: state?.session, ...body, view: 'window' });
      if (op === 'prompt') setInput(current => current === input ? '' : current);
      if (!mounted.current || projectRef.current !== reqProject) return;
      currentPage.current = next.history;
      pending.current = null;
      setPaging(false);
      follow.current = true;
      setState(next);
      setConnectionError('');
      if (op === 'connect' || op === 'close') selectTask(undefined);
    } catch (e) {
      if (mounted.current && projectRef.current === reqProject) setError((e as Error).message);
    } finally {
      acting.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  return <section aria-label={uiText("Antigravity 项目对话")} className="agy-chat">
    <header className="row wrap">
      <label>{uiText("执行目录")}{workdirs.length > 1 ? <select aria-label={uiText("执行目录")} value={workdir}
        disabled={busy || ['running', 'cancelling', 'selecting'].includes(phase)} onChange={e => {
          chooseDir(e.target.value);
          if (phase === 'connecting') void act('close');
        }}>
        {workdirs.map(path => <option key={path} value={path}>{path}</option>)}</select> : <small>{workdir || uiText("暂无可连接的执行目录")}</small>}</label>
      <label>{uiText("归属任务")}<select aria-label={uiText("归属协作任务")} value={task} disabled={busy || phase === 'running' || phase === 'cancelling'}
        onChange={e => selectTask(e.target.value)}>
        <option value="">{uiText("普通项目对话")}</option>
        {tasks.map(task => <option key={task.id} value={task.id}>{task.title}</option>)}
      </select></label>
      {task && tasks.some(t => t.id === task) && <button onClick={() => showTask(task)}>{uiText("查看任务收益")}</button>}
      {taskError && <small role="alert">{uiText("任务目录读取失败 ·")}{uiError(taskError)}</small>}
      <label>{uiText("型号")}{state?.models.length && phase === 'ready' && !changeSession ? <select aria-label={uiText("Antigravity 型号")} value={state?.model || ''} disabled={busy || phase !== 'ready'}
        onChange={e => void act('model', { model: e.target.value })}>
        <option value="" disabled>{uiText("选择 Antigravity 型号")}</option>
        {state?.models.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select> : <small role="status">{uiText(phase === 'connecting' ? "账号连接中，正在等待型号" : phase === 'selecting' ? "正在切换型号" : phase === 'running' || phase === 'cancelling' ? (state?.model || "正在执行") : "连接成功后可选择型号")}</small>}</label>
      <span className="muted" role="status">{phase === 'connecting' && state?.connection_step === 'authentication' ? uiText('正在验证 Google 账号') : phase === 'connecting' && state?.connection_step === 'session' ? uiText('已认证，正在读取会话和型号') : uiText(phases[phase])}</span>
      {phase === 'offline' || phase === 'error' || (changeSession && phase === 'ready') ? <button disabled={busy || !state || !workdir} onClick={() => void act('connect', {topic:task || 'project', workdir, network_route:scopedDirs.includes(workdir) && localRelay ? 'local-relay' : 'workbench'})}>{changeSession && phase === 'ready' ? uiText('切换对话') : uiText(scopedDirs.includes(workdir) && localRelay ? '通过本地中转连接' : '连接个人账号')}</button>
        : <button disabled={busy} onClick={() => void act('close')}>{uiText(phase === 'connecting' ? "取消连接" : "结束会话")}</button>}
      {scopedDirs.includes(workdir) && ['offline', 'error'].includes(phase) &&
        <button disabled={busy || !state} title={uiText('由系统路由访问 Google；使用 Clash 时请先开启 TUN。')}
          onClick={() => void act('connect', {topic:task || 'project', workdir, network_route:'system'})}>{uiText('通过系统路由连接（TUN）')}</button>}
      {state?.network_route === 'local-relay' && phase !== 'offline' && <small>{uiText('当前连接使用本地中转')}</small>}
      {state?.network_route === 'system' && phase !== 'offline' && <small>{uiText('当前连接使用系统路由')}</small>}
      {state?.scoped && state.workdir === workdir && state.connection_step === 'authentication' && ['connecting', 'error'].includes(phase) &&
        <a href={'/desktop/antigravity-login?' + new URLSearchParams({project, workdir, topic: state.topic || 'project'})}>{uiText("打开 Google 授权")}</a>}
      <button onClick={()=>window.dispatchEvent(new CustomEvent('workbench:gateway',{detail:'antigravity'}))}>{uiText("线路设置")}</button>
      <button onClick={openQuota}>{uiText("查看账号额度")}</button>
      {state?.usage?.size ? <small>{uiText("上下文")}{state.usage.used ?? '—'} / {state.usage.size}</small> : null}
    </header>
    {!!task && tasks.some(t=>t.id===task) && <Continuation key={JSON.stringify([project,task])} project={project} task={task} host="antigravity"/>}
    {!!task && tasks.some(t=>t.id===task) && <TaskProgress {...context} key={JSON.stringify([project,task])} project={project} task={task}
      host="antigravity" active={active && connected} change={phase}/>}
    {state?.workdir === workdir && phase !== 'offline' && <small className="muted">{uiText(state?.scoped ? "此工作树仅使用 Windows 项目隔离身份连接。" : "权限范围：原生文件工具可读取执行目录以外的文件。")}</small>}
    {!!state?.omitted_route_chars && <small>{uiText("本轮省去的重复指引字符")} · {state.omitted_route_chars}</small>}
    {state?.last_turn && <small className="muted">{uiText('首字')} {state.last_turn.first_ms == null ? '—' : (state.last_turn.first_ms / 1000).toFixed(2) + ' s'} · {uiText('输入')} {state.last_turn.usage.input_tokens ?? '—'} · {uiText('输出')} {state.last_turn.usage.output_tokens ?? '—'}</small>}
    {connectionError && <p role="alert" className="error-inline">{uiError(connectionError)}</p>}
    {(error || state?.error) && <p role="alert" className="error-inline">{uiError(error || state?.error)}</p>}
    {page && (page.start>0 || page.end<page.total) && <nav className="row wrap" aria-label={uiText('对话记录翻页')}>
      <button type="button" data-history="older" disabled={paging||busy||!connected||!page.start}
        onClick={()=>navigate('older')}>{uiText('更早消息')}</button>
      <small className="muted" aria-live="polite">{page.start+1}–{page.end} / {page.total}</small>
      {page.end<page.total && <>
        <button type="button" data-history="newer" disabled={paging||busy||!connected}
          onClick={()=>navigate('newer')}>{uiText('较新消息')}</button>
        <button type="button" data-history="latest" disabled={paging||busy||!connected}
          onClick={()=>navigate('latest')}>{uiText('回到最新')}</button>
      </>}
    </nav>}
    <div className="agy-transcript scroll" ref={output} onScroll={e => {
      const el = e.currentTarget; follow.current = (!page || page.end===page.total) && el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    }}>
      {state && <PageTranscript key={page ? page.id+':'+page.start : project} messages={state.messages}
        live={(!page || page.end===page.total) && phase === 'running' && connected && !connectionError}/>}
    </div>
    {state?.permissions.map(p => <section className="agy-permission" key={p.receipt || p.id} aria-label={uiText("工具授权")}>
      <strong>{uiText("请求授权 ·")}{p.title}</strong>{p.detail && <pre>{p.detail}</pre>}
      <PermissionChoices item={p} busy={busy} decide={(choice,scope) => void act('permission', {
        id:p.id, receipt:p.receipt, turn:p.turn, workdir:state.workdir, choice, scope })}/>
    </section>)}
    <form className="row" onSubmit={e => { e.preventDefault(); if (!changeSession && input.trim()) void act('prompt', { model:state?.model, text:input, task_id: task, context_mode:context.mode }); }}>
      <textarea ref={inputRef} aria-label={uiText("项目消息")} placeholder={uiText("向当前模型描述当前项目的任务")} value={input} onChange={e => setInput(e.target.value)}/>
      {phase === 'running' ? <button type="button" disabled={busy} onClick={() => void act('cancel')}>{uiText("停止生成")}</button>
      : <button className="primary" disabled={busy || changeSession || phase !== 'ready' || !state?.model || !input.trim()}>{uiText("发送")}</button>}
    </form>
  </section>;
}

