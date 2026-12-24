import '../mission.css';
import SaveToKnowledge from './SaveToKnowledge';
import { uiError, uiText } from '../i18n';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowDown, Check, Copy, FileCode2, Folder, GitBranch, ListFilter, PanelRightClose, PanelRightOpen, Play, Plus, RefreshCw, Search, ShieldCheck, Square } from 'lucide-react';
import { useWorkbench } from '../store';
import { enc, number, readLocal, request, saveLocal, time } from '../api/client';
import type { Config, FileTree, PoolEntry, Run, Stage } from '../types/v6';
import Composer, { ConfigSelect } from './Composer';
import StageRecovery, { StageHistory, StageInputs } from './StageRecovery';
import StageDetails from './StageDetails';
import TaskBenefit from './TaskBenefit';
import ProjectArchive from './ProjectArchive';
import { WorkbenchIcon } from './WorkbenchIcon';
import { Badge, Empty, ResizeHandle } from './ui';
type Diff = { snapshot: string; files: { path: string; status: string; additions: number; deletions: number }[]; diff: string; content: string };

const paneLabels = { queue: '任务队列', execution: '执行时间线', review: '变更审查' } as const;
type Pane = keyof typeof paneLabels;
const compactQuery = '(max-width: 1000px)';

export default function MissionControl({ preferred, active }: { preferred?: PoolEntry; active: boolean }) {
  const { runs, events, data, refreshRuns, readRun, upsertRun, act } = useWorkbench();
  const [selected, setSelected] = useState(''), [stageId, setStageId] = useState(''), [filter, setFilter] = useState('全部'), [q, setQ] = useState('');
  const [left, setLeft] = useState(readLocal('left-width', 256)), [right, setRight] = useState(readLocal('right-width', 464)), [fold, setFold] = useState(true);
  const [template, setTemplate] = useState<{ text: string; id: number } | null>(null), [busy, setBusy] = useState(false);
  const mission = useRef<HTMLDivElement>(null);
  const queue = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null), pinned = useRef(true);
  const queueReading = useRef<{ row: HTMLElement; offset: number; top?: number } | null>(null);
  const outputReading = useRef<{ node: Text; index: number; offset: number; top?: number } | null>(null);
  function rememberReading() {
    const list = queue.current, output = scroller.current;
    if (list?.clientHeight && queueReading.current?.top !== list.scrollTop) {
      const rect = list.getBoundingClientRect();
      const selectedRow = list.querySelector<HTMLElement>('.task-item.selected');
      const selectedTop = selectedRow?.getBoundingClientRect().top ?? -Infinity;
      const row = selectedTop >= rect.top && selectedTop < rect.bottom ? selectedRow
        : document.elementFromPoint(rect.left + 12, rect.top + 2)?.closest<HTMLElement>('.task-item');
      queueReading.current = row && list.contains(row) ? { row, offset: row.getBoundingClientRect().top - rect.top, top: list.scrollTop } : null;
    }
    if (pinned.current) {
      outputReading.current = null;
      return;
    }
    if (output?.clientHeight && outputReading.current?.top !== output.scrollTop) {
      const rect = output.getBoundingClientRect();
      const x = rect.left + output.clientLeft + parseFloat(getComputedStyle(output).paddingLeft) + 1;
      const text = document.caretRangeFromPoint(x, rect.top + 8);
      outputReading.current = null;
      const node = text?.startContainer;
      if (text && node instanceof Text && output.contains(node)) {
        const hit = text.startOffset;
        const start = hit ? node.data.lastIndexOf('\n', hit - 1) + 1 : 0;
        const newline = node.data.indexOf('\n', hit);
        // Anchor the first visible logical line start. A wrapped tail may move by several rows.
        let index = hit;
        for (const candidate of (newline < 0 ? [start] : [start, newline + 1])) {
          if (candidate >= node.length) continue;
          text.setStart(node, candidate);
          text.setEnd(node, candidate + 1);
          const top = text.getBoundingClientRect().top;
          if (top >= rect.top && top < rect.bottom) { index = candidate; break; }
        }
        text.setStart(node, index);
        text.setEnd(node, Math.min(index + 1, node.length));
        outputReading.current = { node, index, offset: text.getBoundingClientRect().top - rect.top, top: output.scrollTop };
      }
    }
  }
  const [compact, setCompact] = useState(() => window.matchMedia(compactQuery).matches);
  const [pane, setPane] = useState<Pane>('execution');
  useLayoutEffect(() => {
    const list = queue.current, row = queueReading.current;
    if (list?.clientHeight && row && list.contains(row.row)) {
      list.scrollTop += row.row.getBoundingClientRect().top - list.getBoundingClientRect().top - row.offset;
      row.top = list.scrollTop;
    }
    const output = scroller.current, reading = outputReading.current;
    if (output?.clientHeight && !pinned.current && reading && output.contains(reading.node) && reading.index <= reading.node.length) {
      const text = document.createRange();
      text.setStart(reading.node, reading.index);
      text.setEnd(reading.node, Math.min(reading.index + 1, reading.node.length));
      output.scrollTop += text.getBoundingClientRect().top - output.getBoundingClientRect().top - reading.offset;
      reading.top = output.scrollTop;
    } else if (output?.clientHeight && pinned.current && output.querySelector('.output-label')) {
      output.scrollTop = output.scrollHeight;
    }
  }, [compact, pane]);
  function showPane(next: Pane) {
    if (next !== pane) {
      rememberReading();
      setPane(next);
    }
  }
  useEffect(() => {
    const query = window.matchMedia(compactQuery);
    const update = () => {
      const active = document.activeElement as HTMLElement | null;
      const wasInside = mission.current?.contains(active);
      const previous = active?.closest<HTMLElement>('[data-pane]')?.dataset.pane as Pane | undefined;
      rememberReading();
      setCompact(query.matches);
      if (query.matches) setPane('execution');
      if (wasInside) requestAnimationFrame(() => {
        if (active?.isConnected && active.getClientRects().length) return;
        if (document.activeElement !== document.body && document.activeElement !== active) return;
        const dest = query.matches ? `button[data-pane="${previous || 'execution'}"]` : `[data-panel="${previous || 'execution'}"]:not([hidden])`;
        (mission.current?.querySelector<HTMLElement>(dest) || mission.current?.querySelector<HTMLElement>('[data-panel="execution"]'))?.focus({ preventScroll: true });
      });
    };
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  function openExecution() {
    showPane('execution');
    if (compact) mission.current?.querySelector<HTMLButtonElement>('button[data-pane="execution"]')?.focus({ preventScroll: true });
  }
  const row = runs.find(r => r.run_id === selected);
  const run = row?.summary ? undefined : row;
  const [detailError, setDetailError] = useState('');
  useEffect(() => {
    setDetailError('');
    if (!active || !row?.summary) return;
    const ctrl = new AbortController();
    void readRun(row, ctrl.signal).catch(error => {
      if (!ctrl.signal.aborted) setDetailError(String(error));
    });
    return () => ctrl.abort();
  }, [active, row, readRun]);
  const [draftId, setDraftId] = useState(0);
  const [reviewTab, setReviewTab] = useState(0);
  function newTask() {
    setDraftId(n => n + 1);
    setTemplate(null);
    setSelected('');
    setStageId('');
    setReviewTab(0);
    openExecution();
  }
  const [jump, setJump] = useState<{scope: string; path: string}>();
  function openReview(file = '', tab = 0) {
    setJump({ scope: JSON.stringify([run?.run_id, stage?.stage_id, stage?.attempt]), path: file });
    setReviewTab(tab);
    setFold(false);
    if (compact) showPane('review');
    requestAnimationFrame(() => mission.current?.querySelector<HTMLElement>('.review-pane .tabbar button')?.focus());
  }
  const stage = run?.stages.find(s => s.stage_id === stageId) || run?.stages.find(s => ['failed','rejected','pending_recovery','running','submitted','reviewing','ready'].includes(s.state)) || run?.stages[0];
  const inFlight = useRef(false);
  const mounted = useRef(true);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const [following, setFollowing] = useState(true);
  useEffect(() => saveLocal('left-width', left), [left]);
  useEffect(() => saveLocal('right-width', right), [right]);
  useEffect(() => { outputReading.current = null; queueReading.current = null; pinned.current = true; setFollowing(true); }, [selected, stage?.stage_id]);
  useEffect(() => { if (pinned.current && scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight; }, [stage?.output, stage?.stderr, events]);
  const groups = ['待处理','待复审','运行中','已完成'];
  const group = (r: Run) => ['failed','rejected','pending_recovery','cancelled'].includes(r.state) ? 0 :
    ['submitted','reviewing'].includes(r.state) ? 1 : r.state === 'accepted' ? 3 : 2;
  const matches = runs.filter(r => [r.title, r.run_id, r.worktree_branch].join(' ').toLowerCase().includes(q.trim().toLowerCase()));
  const filtered = matches.filter(r => filter === '全部' || groups[group(r)] === filter).sort((a,b) => group(a)-group(b));
  const composing = !row;
  function backToStage() {
    openExecution();
    requestAnimationFrame(() => {
      const el = scroller.current?.querySelector<HTMLElement>('.output-label');
      el?.focus({preventScroll:true});
      el?.scrollIntoView({block:'start'});
    });
  }
  const executing = run?.stages.some(s => ['running', 'reviewing'].includes(s.state));
  async function stageAction(action: string, body: object) {
    if (!run || !stage || !data?.active_project.path || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    try {
      await act(async () => {
        const result = await request<{ run: Run }>(['cancel', 'cleanup'].includes(action) ? `/runs/${enc(run.run_id)}/${action}` : `/runs/${enc(run.run_id)}/stages/${enc(stage.stage_id)}/${action}`, { ...body, expected_project: data.active_project.path });
        if (mounted.current) upsertRun(result.run);
      });
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  return <div className={compact ? 'mission compact-mission' : 'mission'} ref={mission}>
    {compact && <nav className="mission-switcher" aria-label={uiText("任务面板")}>{(Object.keys(paneLabels) as Pane[]).map(id =>
      <button key={id} data-pane={id} aria-pressed={pane === id} onClick={() => showPane(id)}>{uiText(paneLabels[id])}</button>
    )}<button onClick={newTask}><Plus size={14}/>{uiText("新建任务")}</button></nav>}
    <aside data-pane="queue" data-panel="queue" tabIndex={-1} hidden={compact && pane !== 'queue'} className="task-pane" style={{ width: left }}>
      <div className="pane-heading"><strong><WorkbenchIcon name="queue" size={14}/>{uiText("任务队列")}<span className="count">{runs.length}</span></strong><div className="row">
        <button className="icon-button" title={uiText("刷新任务")} onClick={() => void act(refreshRuns)}><RefreshCw size={13}/></button>
        <button className="primary task-create" title={uiText("新建指令")} onClick={newTask}><Plus size={14}/>{uiText("新建任务")}</button>
      </div></div>
      <div className="task-filters">
        <div className="segmented">{['全部', '运行中', '待处理', '待复审', '已完成'].map(s => <button key={s} aria-pressed={filter === s} className={filter === s ? 'active' : ''} onClick={() => setFilter(s)}>{uiText(s)}</button>)}</div>
        <div className="search-field"><Search size={13}/><input data-task-filter aria-label={uiText("筛选任务")} placeholder={uiText("搜索任务或编号")} value={q} onChange={e => setQ(e.target.value)}/><kbd>/</kbd></div>
      </div>
      <div ref={queue} onScroll={rememberReading} className="scroll task-list">{filtered.map((r, index) => <button data-run-id={r.run_id} data-group={filter === '全部' && (!index || group(filtered[index-1]) !== group(r)) ? uiText(groups[group(r)]) : undefined} className={`task-item ${selected === r.run_id ? 'selected' : ''}`} key={r.run_id} onClick={() => { setSelected(r.run_id); setStageId(''); setReviewTab(0); setJump(undefined); setFold(window.innerWidth < 1280 || group(r) > 1); openExecution(); }}>
        <div className="row spread"><Badge state={r.state}/><span className="small muted">{time(r.updated_at)}</span></div>
        <strong title={r.title}>{r.title}</strong>
        <div className="task-meta"><span className="tag">{r.kind === 'single' ? uiText('单次') : ((r.stages.length) + uiText(" 阶段"))}</span><span className="mono truncate">{r.execution_policy?.process_isolation ? uiText('隔离进程') : <><GitBranch size={11}/>{r.worktree_branch || uiText('项目工作区')}</>}</span></div>
        <div className="stage-dots">{r.stages.map(s => <i key={s.stage_id} className={`dot-${s.state}`} title={`${s.title} · ${s.state}`}/>)}</div>
      </button>)}
        {!filtered.length && <Empty icon={<ListFilter size={25}/>} title={q || filter !== '全部' ? uiText('没有匹配的任务') : uiText('暂无任务')}>{q || filter !== '全部' ? uiText('调整筛选条件查看任务。') : uiText('派发后可在此跟踪进度。')}</Empty>}
        {data?.active_project.path && <ProjectArchive key={data.active_project.path} kind="tasks" project={data.active_project.path}/>}
      </div>
      <div className="pane-foot"><span className="project-dot"/>{data?.active_project.name || uiText('等待项目连接')}<span className="muted">{uiText("项目任务")}</span></div>
    </aside>
    <ResizeHandle value={left} min={180} max={420} onDelta={d => setLeft(w => Math.max(180, Math.min(420, w + d)))}/>
    <section data-pane="execution" data-panel="execution" tabIndex={-1} hidden={compact && pane !== 'execution'} className={composing ? "execution-pane is-composing scroll" : "execution-pane"}>
      <div className="pane-heading"><strong><WorkbenchIcon name="execution" size={14}/><span className="truncate" title={run?.title}>{run ? run.title : uiText('执行时间线')}</span></strong><div className="row">
        {run && <button onClick={() => openReview('', 2)}>{uiText("任务详情")}</button>}
        {stage?.output && <SaveToKnowledge title={stage.title || run?.title || '任务结果'} text={stage.output} source={run?.title || '执行时间线'}/>}
        {stage && (stage.output || stage.stderr) && <button className="icon-button" title={uiText("复制当前阶段输出")} onClick={() => void act(() => navigator.clipboard.writeText(`${stage.output || ''}${stage.stderr ? '\n' + stage.stderr : ''}`), '输出已复制')}><Copy size={14}/></button>}
        {!compact && run && <button hidden={!fold} title={uiText("展开变更审查")} onClick={() => openReview()}><PanelRightOpen size={15}/>{uiText("变更审查")}</button>}
      </div></div>
      {run && stage && <>
        {data?.active_project.path && <TaskBenefit key={data.active_project.path + run.run_id} project={data.active_project.path} runId={run.run_id} updated={run.updated_at}/>}
        {run.stages.length > 1 && <div className="stage-strip" aria-label={uiText("协作阶段")}>{run.stages.map((s, i) => {
          const config = s.applied_config || s.requested_config || s;
          const needs = Array.isArray(s.depends_on) ? s.depends_on : s.depends_on ? [s.depends_on] : [];
          const waiting = run.stages.filter(up => needs.includes(up.stage_id) && up.state !== 'accepted');
          return <button key={s.stage_id} aria-pressed={stage.stage_id === s.stage_id} className={stage.stage_id === s.stage_id ? 'selected' : ''} onClick={() => setStageId(s.stage_id)}><span className={`stage-number dot-${s.state}`}>{i + 1}</span><span className="stage-summary"><strong>{s.title || s.stage_id}</strong>
            <small>{uiText(s.applied_config ? '实际' : '已配置')} · {config.host} / {config.model || '—'}</small>
            <Badge state={s.state}/>{s.state === 'waiting' && waiting.length > 0 &&
              <small>{uiText('等待验收')} · {waiting.map(up => up.title || up.stage_id).join('、')}</small>}
            </span></button>;
        })}</div>}
        <div className="execution-meta">
          <div className="run-origin mono muted"><span>{run.run_id}</span><span>{run.worktree_branch || uiText('项目工作区')}</span></div>
          <div className="row spread">
            <Badge state={stage.state}/>{run.stages.length === 1 && <strong className="truncate">{stage.title}</strong>}<span className="mono muted">{uiText("第")}{stage.attempt || 1}{uiText(" 轮")}{stage.duration_ms != null && ` · ${(stage.duration_ms / 1000).toFixed(1)}s`}</span>
            {stage.state === 'submitted' && !run.worktree_closed && run.state !== 'cancelled' && (compact || fold) && <button onClick={() => openReview()}>{uiText('查看交付并验收')}</button>}
            {stage.state === 'ready' && <button disabled={busy || executing || run.state === 'cancelled' || run.worktree_closed} onClick={() => void stageAction('start', { allow_failover: run.allow_failover })}><Play size={12}/>{uiText("启动此阶段")}</button>}
            {['running', 'reviewing'].includes(stage.state) && <button className="danger" disabled={busy} onClick={() => void stageAction('cancel', { reason: '用户停止' })}><Square size={12}/>{uiText("停止")}</button>}
          </div>
          <div className="config-line"><span>{uiText("请求")}</span><code>{formatConfig(stage.requested_config)}</code></div>
          <div className="config-line"><span>{uiText("实际")}</span><code>{stage.applied_config ? formatConfig(stage.applied_config) : uiText('尚未应用')}</code></div>
          <StageMetering usage={stage.usage}/>
          {!!stage.failover_attempts?.length && <details><summary>{uiText("故障转移轨迹 ·")}{stage.failover_attempts.length}</summary><pre>{JSON.stringify(stage.failover_attempts, null, 2)}</pre></details>}
        </div>
      </>}
      <div className="execution-output scroll select-text" ref={scroller} onScroll={e => { const el = e.currentTarget; if (!el.clientHeight) return; pinned.current = el.scrollHeight - el.clientHeight - el.scrollTop < 36; setFollowing(pinned.current); rememberReading(); }}>
        {run && stage ? <>
          {stage.prompt && <div className="stage-instruction"><strong><WorkbenchIcon name="task" size={14}/>{uiText("阶段指令")}</strong><p>{stage.prompt}</p></div>}
          {!!stage.tool_steps?.length && <details className="stage-timeline" open>
            <summary>{uiText('执行时间线')} · {stage.tool_steps.length}</summary>
            <ol>{stage.tool_steps.map((step,i) => <li key={i}>{uiText(step)}</li>)}</ol>
          </details>}
          <div className="output-label" tabIndex={-1} role="heading" aria-level={2}><WorkbenchIcon name="execution" size={15}/>{uiText("执行端输出")}<strong>{stage.applied_config?.host || stage.host}</strong></div>
          {!stage.output && !stage.stderr && <p className="muted">{stage.state === 'running' ? uiText('等待执行端输出…') : uiText('此阶段尚无输出。')}</p>}
          <pre>{stage.output}</pre>
          {events.filter(e => e.run_id === run.run_id && e.stage_id === stage.stage_id && (e.attempt || 1) === (stage.attempt || 1) && ['thinking', 'tool'].includes(e.stream || '')).map(e => e.stream === 'thinking' ? <details className="thinking" key={e.id}><summary>{uiText("思考过程")}</summary><pre>{e.text}</pre></details> : <pre className="tool-output" key={e.id}>⌘ {e.text}</pre>)}
          {stage.stderr && (stage.state === 'accepted'
            ? <details className="thinking"><summary>{uiText("执行端诊断日志")}</summary><pre className="stderr">{stage.stderr}</pre></details>
            : <pre className="stderr">{stage.stderr}</pre>)}
          {stage.error && <div className="error-inline">{stage.error}</div>}
          <div className="stage-evidence">
            {stage.changed_files?.map(f => <button key={f.path} title={f.path} onClick={() => openReview(f.path)}><FileCode2 size={13}/><span className="truncate">{f.path}</span></button>)}
            <button onClick={() => openReview('', 3)}><ShieldCheck size={14}/>{uiText("验收证据")}</button>
            {['failed','rejected','pending_recovery','cancelled'].includes(stage.state) && !run.worktree_closed &&
              <button className="primary" onClick={() => openReview()}>{uiText('恢复此阶段')}</button>}
          </div>
          <StageDetails key={JSON.stringify([run.run_id, stage.stage_id, stage.attempt])} run={run} stage={stage}/>
        </> : row?.summary ? (detailError ? <div role="alert">{uiError(detailError)} <button onClick={() => void act(refreshRuns)}>{uiText("刷新任务")}</button></div> : <p role="status">{uiText("正在读取…")}</p>) : <div className="mission-welcome">

          <h1>{uiText("新建任务")}</h1>
          <p>{uiText("描述目标与验收标准，再确认由谁执行。")}</p>
        </div>}
      </div>
      {!following && stage && <button className="follow-button" onClick={() => { pinned.current = true; setFollowing(true); scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' }); }}><ArrowDown size={12}/>{uiText("回到最新输出")}</button>}
      {compact && run && stage?.state !== 'submitted' && <button className="quick-review" onClick={() => openReview()}>{uiText("查看当前任务的变更审查")}</button>}
      <Composer key={draftId} reviewId={row ? selected : ''} preferred={preferred} template={template} onCreated={r => { if (!mounted.current) return; upsertRun(r); setSelected(r.run_id); setStageId(''); setJump(undefined); setReviewTab(0); setFold(false); }}/>
      {composing && <div className="quick-start"><span className="muted">{uiText("快捷开始")}</span>
        {[
          ['了解项目结构', '检查项目结构，梳理关键模块与启动方式，输出简洁的架构说明。'],
          ['开始一次修复', '定位并修复一个明确的问题，运行相关验证，提交变更说明与证据。'],
          ['审查代码', '只读审查当前变更，按严重程度列出问题、文件位置和缺失的测试。'],
        ].map(([label,text],i) => <button key={label} onClick={() => setTemplate({ text: uiText(text), id: Date.now() })}>
          {i === 0 ? <Folder size={14}/> : i === 1 ? <GitBranch size={14}/> : <ShieldCheck size={14}/>}{uiText(label)}</button>)}
      </div>}
    </section>
    {!compact && run && !fold && <ResizeHandle value={right} min={270} max={680} onDelta={d => setRight(w => Math.max(270, Math.min(680, w - d)))}/>}<aside data-pane="review" data-panel="review" tabIndex={-1} hidden={compact ? pane !== 'review' : fold || !run} className="review-pane" style={{ width: right }}><ReviewPanel jump={jump} backToStage={backToStage} tab={reviewTab} setTab={setReviewTab} run={run} stage={stage} fold={compact ? openExecution : () => setFold(true)} stageAction={stageAction} busy={busy || !!executing}/></aside>
  </div>;
}

function StageMetering({ usage }: { usage: Stage['usage'] }) {
  const fields = [
    { label: '输入', value: usage?.input_tokens }, { label: '输出', value: usage?.output_tokens },
    { label: '推理', value: usage?.reasoning_tokens },
  ];
  const known = fields.filter(f => f.value != null);
  if (!known.length) return <small className="muted">{uiText("本阶段暂无 Token 计量")}</small>;
  const missing = fields.filter(f => f.value == null);
  return <div className="row muted small wrap" aria-label={uiText("阶段 Token 计量")}>
    {known.map(f => <span key={f.label}>{uiText(f.label)} {number(f.value)}</span>)}
    {usage?.quality === 'estimated' && <span>{uiText("估算值")}</span>}
    {!!missing.length && <span>{missing.map(f => f.label).join('、')}{uiText("未采集")}</span>}
  </div>;
}
function formatConfig(c?: Config | null) { return c ? `${c.host} / ${c.model} / ${c.effort}` : '未记录配置'; }
function ReviewPanel({ jump, backToStage, run, stage, fold, stageAction, busy, tab, setTab }: { jump?: {scope:string; path:string}; backToStage:()=>void; tab: number; setTab: (tab: number) => void; run?: Run; stage?: Stage; fold: () => void; stageAction: (action: string, body: object) => Promise<void>; busy: boolean }) {
  const { data, act } = useWorkbench();
  const [tree, setTree] = useState<FileTree | null>(null), [content, setContent] = useState(''), [source, setSource] = useState(false);
  const scope = JSON.stringify([run?.run_id, stage?.stage_id, stage?.attempt]);
  const [selection, setSelection] = useState<{ scope: string; path: string } | null>(null);
  const path = selection?.scope === scope ? selection.path : '';
  const setPath = (path: string) => setSelection({ scope, path });
  const [checked, setChecked] = useState<{key:string; paths:string[]}>({key:'',paths:[]});
  useEffect(() => {
    if (jump?.scope === scope) { setSelection(jump); setSource(false); }
  }, [jump]);
  const [revision, setRevision] = useState(0);
  const diffKey = JSON.stringify([scope, tab, path, run?.updated_at, revision]);
  const [read, setRead] = useState<{ key: string; result?: Diff; error?: string } | null>(null);
  const [listed, setListed] = useState<{ scope: string; files: Diff['files'] } | null>(null);
  const diff = read?.key === diffKey ? read.result : undefined;
  const diffError = read?.key === diffKey ? read.error : undefined;
  const files = listed?.scope === scope ? listed.files : [];
  const snapshotKey = JSON.stringify([scope, diff?.snapshot]);
  const reviewed = snapshotKey === checked.key ? checked.paths : [];
  const allRead = !!diff?.snapshot && diff.files.every(f => reviewed.includes(f.path));
  const currentFile = diff?.files.find(f => f.path === path);
  const [notes, setNotes] = useState(''), [mergeKey, setMergeKey] = useState(''), [reviewOpen, setReviewOpen] = useState(false), [reviewer, setReviewer] = useState<Config>({ host: '', model: '', effort: 'default' });
  const fileReadCtrl = useRef<AbortController | null>(null);
  useEffect(() => () => { fileReadCtrl.current?.abort(); }, [run?.run_id, stage?.stage_id, stage?.attempt, tab]);
  useEffect(() => { setSelection(null); setNotes(''); setMergeKey(''); setReviewOpen(false); setSource(false); setChecked({key:'',paths:[]}); }, [scope]);
  useEffect(() => {
    const controller = new AbortController();
    if (tab === 0 && run) void request<Diff>(`/runs/${enc(run.run_id)}/diff?path=${enc(path)}`, undefined, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      if (path && !result.files.some(f => f.path === path)) { setPath(''); return; }
      const key = JSON.stringify([scope, result.snapshot]);
      setMergeKey(previous => previous === key ? previous : '');
      setChecked(previous => previous.key === key ? previous : {key, paths:[]});
      setListed({ scope, files: result.files });
      setRead({ key: diffKey, result });
    }).catch(e => { if (!controller.signal.aborted) setRead({ key: diffKey, error: (e as Error).message }); });
    else if (tab === 1) void request<FileTree>('/files/tree?only_changed=false', undefined, controller.signal).then(result => { if (!controller.signal.aborted) setTree(result); }).catch(e => { if (!controller.signal.aborted) void act(() => Promise.reject(e)); });
    return () => controller.abort();
  }, [run?.run_id, scope, diffKey, path, tab, act]);
  useEffect(() => {
    const executor = stage?.applied_config || stage;
    const entry = data?.pool.entries.find(e => e.enabled && e.dispatch_allowed && e.host !== executor?.host);
    setReviewer(prev => data?.pool.entries.some(e => e.enabled && e.dispatch_allowed && e.host !== executor?.host && e.host === prev.host && e.model === prev.model) ? prev : { host: entry?.host || '', model: entry?.model || '', effort: entry?.default_effort || 'default' });
  }, [stage?.stage_id, stage?.host, stage?.applied_config?.host, data]);
  const reviewerAllowed = data?.pool.entries.some(e => e.enabled && e.dispatch_allowed && e.host === reviewer.host && e.model === reviewer.model && e.host !== (stage?.applied_config || stage)?.host);
  const reviewable = !run?.worktree_closed && run?.state !== 'cancelled' && stage && ['submitted', 'reviewing'].includes(stage.state);
  const staleReview = stage?.review?.stale || (diff && stage?.review?.snapshot && stage.review.snapshot !== diff.snapshot);
  const canMerge = !!run?.worktree_path && run.stages.every(s => s.stage_id === stage?.stage_id || s.state === 'accepted');
  return <>
    <div className="pane-heading"><div className="tabbar">
      <button className={tab === 0 ? 'active' : ''} onClick={() => { setTab(0); setPath(''); }}><WorkbenchIcon name="changes" size={14}/>{uiText("变更审查")}</button>
      <button className={tab === 1 ? 'active' : ''} onClick={() => { setTab(1); setPath(''); }}><WorkbenchIcon name="files" size={14}/>{uiText("项目文件树")}</button>
      <button className={tab === 3 ? 'active' : ''} onClick={() => setTab(3)}>{uiText("验收证据")}</button>
      <button className={tab === 2 ? 'active' : ''} onClick={() => setTab(2)}>{uiText("任务配置")}</button>
    </div><button className="icon-button" onClick={fold} title={uiText("折叠审查面板")}><PanelRightClose size={15}/></button></div>
    {tab >= 2 ? <section className="review-facts scroll select-text">
      {run && stage ? <>
        <div className="row spread"><strong>{stage.title}</strong><Badge state={stage.state}/></div>
        {tab === 2 ? <>
          <dl>{[
            ['请求',formatConfig(stage.requested_config || stage)], ['实际',stage.applied_config ? formatConfig(stage.applied_config) : uiText('尚未应用')],
            ['工作树',run.worktree_path || run.worktree_branch || uiText('项目工作区')],
            ['权限范围',uiText(run.execution_policy?.process_isolation ? '进程隔离' : run.execution_policy?.read_only ? '只读' : '允许写入')],
            ['额度耗尽自动故障转移',uiText(run.allow_failover ? '开启' : '关闭')],
            ['派发方式',uiText(run.kind === 'single' ? '单次指令' : '多阶段 DAG')],
          ].map(([k,v]) => <div key={k}><dt>{uiText(k)}</dt><dd>{v}</dd></div>)}</dl>
          {run.execution_policy && <dl>{Object.entries(run.execution_policy).filter(([,v]) => typeof v === 'number').map(([k,v]) => <div key={k}><dt>{uiText(({cpu_percent:'CPU 上限', memory_mb:'内存上限', processes:'同时运行的进程', seconds:'最长运行时间', output_kib:'输出上限'} as Record<string,string>)[k] || k)}</dt><dd>{v} {({cpu_percent:'%',memory_mb:'MiB',seconds:'s',output_kib:'KiB'} as Record<string,string>)[k]}</dd></div>)}</dl>}
          <StageMetering usage={stage.usage}/>
        </> : <>
          <p className="mono">{stage.call_id || uiText("尚无调用记录")}</p>
          <button onClick={backToStage}>{uiText("查看阶段输出")}</button>
          <StageInputs stage={stage}/><StageHistory stage={stage}/>
          {stage.review && <p>{stage.review.summary}<br/>{stage.review.evidence_sha256}</p>}
          {stage.expected_artifacts?.map(file => <p key={file}>{uiText("预期产物")} · {file}</p>)}
          {stage.changed_files?.map(f => <button className="evidence-file" key={f.path} onClick={() => {setSource(false); setPath(f.path); setTab(0);}}>{f.path}<small className="mono">{f.sha256 || f.path}</small></button>)}
        </>}
      </> : <p>{uiText('选择任务后查看 Diff。')}</p>}
    </section> : tab === 0 ? <>
      <div className="review-top scroll">
        {run && stage && <StageRecovery entries={data?.pool.entries} key={`${run.run_id}:${stage.stage_id}:${stage.state}:${stage.attempt || 1}`} run={run} stage={stage} busy={busy} action={stageAction}/>}
        {run?.cleanup_pending && <div className="acceptance"><strong>{uiText("已合并 · 工作树待清理")}</strong>
          <p>{run.cleanup_error || run.worktree_path}</p>
          <button disabled={busy} onClick={() => void stageAction('cleanup', {})}>{uiText("重试清理")}</button>
        </div>}
        {run?.worktree_closed && <p className="small muted">{uiText("隔离工作区已关闭，只能查看历史变更。")}</p>}
        {stage?.review && <div className="review-result"><strong>{uiText("复审结论 ·")}{staleReview ? uiText('已过期') : stage.review.verdict}</strong><p>{stage.review.summary}</p><small className="mono">{stage.review.reviewer_host} / {stage.review.reviewer_model}</small><div className="hash">evidence_sha256<br/>{stage.review.evidence_sha256}</div></div>}
        {!!files.length && <div className="row spread review-count"><button onClick={() => {setSource(false); setPath('');}}>{uiText("全部变更")} · {files.length}</button>
          <small>{uiText("已阅")} {reviewed.length} / {files.length}</small></div>}
        {files.map(f => <button key={f.path} className={`file-row ${path === f.path ? 'selected' : ''}`} onClick={() => { if (f.path !== path) setPath(f.path); }}><span className={`file-status status-${f.status}`}>{f.status}</span><span className="truncate mono">{f.path}</span><span className="success">+{f.additions}</span><span className="danger">−{f.deletions}</span>{reviewed.includes(f.path) && <Check size={13} className="success"/>}</button>)}
      </div>
      {run && !!diff?.files.length ? <>
        <div className="code-toolbar"><span className="truncate mono">{path || uiText('全部变更')}</span><button onClick={backToStage}>{uiText('对应步骤')}</button>{path && !run.worktree_closed && <button onClick={() => setSource(!source)}>{source ? uiText('查看 Diff') : uiText('完整源码')}</button>}</div>
        <div key={path} className="code-view scroll select-text">{source && !run.worktree_closed ? <pre>{diff?.content || uiText('选择文件以查看源码。')}</pre> : (diff?.diff || '').split('\n').map((line, i) => <div className={line.startsWith('+') ? 'diff-add' : line.startsWith('-') ? 'diff-remove' : line.startsWith('@@') ? 'diff-hunk' : ''} key={i}><span className="line-number">{i + 1}</span><code>{line || ' '}</code></div>)}</div>
        {reviewable && currentFile && diff.snapshot && <label className="read-file"><input type="checkbox" checked={reviewed.includes(path)} onChange={e => setChecked({key:snapshotKey, paths:e.target.checked ? [...reviewed,path] : reviewed.filter(p => p !== path)})}/>{uiText("已阅此处变更")}</label>}
      </> : <Empty icon={<GitBranch size={28}/>} title={!run ? uiText('变更与证据，一处审查') : diffError ? uiText('未能读取变更') : !diff ? uiText('正在读取变更…') : uiText('暂无文件变更')}>
        {!run ? uiText('选择任务后查看 Diff。') : diffError ? <>{uiError(diffError)} {!reviewable && <button onClick={() => setRevision(n => n + 1)}>{uiText("重新读取")}</button>}</> :
          diff ? uiText('当前任务暂无可展示的文件差异。') : uiText('正在核对当前任务的变更记录。')}
      </Empty>}
        {reviewable && <div className="acceptance decision scroll">
          <div className="row"><ShieldCheck size={16}/><strong>{uiText("独立验收")}</strong><Badge state={stage.state}/></div>
          {run?.execution_policy?.explicit_inputs ? <p className="muted">{uiText(run.execution_policy.process_isolation ? '进程隔离 · 只读 · 指定资料 · 手动验收' : '仅指定资料 · 请手动验收，不转发给其他模型。')}</p> :
          <button className="full" onClick={() => setReviewOpen(!reviewOpen)}>{uiText("派发独立 Agent 复审")}<span>⌄</span></button>}
          {!run?.execution_policy?.explicit_inputs && reviewOpen && <div className="stack">
            <ConfigSelect value={reviewer} excludeHost={(stage.applied_config || stage).host} onChange={setReviewer}/>
            <button disabled={busy || !reviewerAllowed} onClick={() => void stageAction('auto-review', { reviewer_host: reviewer.host, reviewer_model: reviewer.model, reviewer_effort: reviewer.effort })}>{uiText("启动独立复审")}</button>
            {!reviewer.model && <small className="muted">{uiText("请在模型池启用其他宿主的型号。")}</small>}
          </div>}
          <textarea rows={2} aria-label={uiText("验收备注或退回原因")} placeholder={uiText("验收备注 / 退回原因（退回时必填）")} value={notes} onChange={e => setNotes(e.target.value)}/>
          {canMerge && <label className="small"><input type="checkbox" checked={mergeKey === snapshotKey} onChange={e => setMergeKey(e.target.checked ? snapshotKey : '')}/>{uiText("合并并清理隔离 Worktree")}</label>}
          {!diff?.snapshot && <small role="status" className="muted">{diffError ? uiText('读取变更失败，刷新成功后可验收。') : diff ? uiText('尚无可验收的变更快照，请刷新变更。') : uiText('正在读取验收快照…')}</small>}
          {diff?.snapshot && !allRead && <small role="status">{uiText("请逐项核对变更")} · {reviewed.length} / {files.length}</small>}
          <div className="row wrap">
            <button disabled={busy} onClick={() => setRevision(n => n + 1)}>{uiText("刷新变更")}</button>
            <button className="success-button" disabled={busy || !allRead} onClick={() => void stageAction('verdict', { action: 'accept', expected_snapshot: diff?.snapshot, merge_worktree: canMerge && mergeKey === snapshotKey, notes })}><Check size={13}/>{uiText("验收通过")}</button>
            <button className="danger" disabled={busy || !notes.trim()} onClick={() => void stageAction('verdict', { action: 'reject', notes })}>{uiText("退回重做")}</button>
          </div>
        </div>}
    </> : <>
      <div className="file-tree scroll">{tree?.entries.map(f => <button key={f.path} className={`file-row ${path === f.path ? 'selected' : ''}`} style={{ paddingLeft: 12 + f.depth * 14 }} disabled={f.kind === 'directory'} onClick={() => {
        fileReadCtrl.current?.abort();
        const ctrl = new AbortController();
        fileReadCtrl.current = ctrl;
        setContent('');
        setPath(f.path);
        void request<{ content: string }>(`/files/read?path=${enc(f.path)}`, undefined, ctrl.signal)
          .then(res => { if (!ctrl.signal.aborted) setContent(res.content); })
          .catch(e => { if (!ctrl.signal.aborted) void act(() => Promise.reject(e)); });
      }}>{f.kind === 'directory' ? <Folder size={13}/> : <FileCode2 size={13}/>}<span className="truncate">{f.name}</span><span className="success">{f.status}</span></button>)}{!tree?.entries.length && <Empty title={uiText("暂无项目文件")}>{uiText("挂载本地项目目录后浏览。")}</Empty>}</div>
      {path && <div className="code-view scroll select-text"><div className="code-toolbar mono">{path}{content && <SaveToKnowledge title={path.split(/[\\/]/).pop() || path} text={content} source={path}/>}</div><pre>{content}</pre></div>}
    </>}
  </>;
}
