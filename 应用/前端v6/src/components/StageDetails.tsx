import { uiError, uiText } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { enc, request } from '../api/client';
import type { Run, Stage } from '../types/v6';
import { StageHistory, StageInputs } from './StageRecovery';
import { WorkbenchIcon } from './WorkbenchIcon';

type Detail = 'changes' | 'collaboration';
const labels = { changes: '变更详情', collaboration: '协作详情' };

export default function StageDetails({ run, stage }: { run: Run; stage: Stage }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const dependencies = Array.isArray(stage.depends_on) ? stage.depends_on : stage.depends_on ? [stage.depends_on] : [];
  const summary = {
    changes: stage.changed_files?.length ? `${stage.changed_files.length} 个文件` : '',
    collaboration: [
      dependencies.length ? `上游 ${dependencies.length} 个阶段` : '',
      stage.review ? '有独立复审' : '',
      stage.recovery_log?.length ? `${stage.recovery_log.length} 条恢复记录` : '',
    ].filter(Boolean).join(' · '),
  };
  useEffect(() => {
    if (detail && !dialog.current?.open) dialog.current?.showModal();
  }, [detail]);
  return <div className="stage-links">
    {(['changes', 'collaboration'] as const).map(type => <button type="button" key={type} aria-haspopup="dialog"
      onClick={event => { trigger.current = event.currentTarget; setDetail(type); }}>
      <WorkbenchIcon name={type} size={14}/>{uiText(labels[type])}{summary[type] && <small>· {summary[type]}</small>}<span aria-hidden="true">›</span>
    </button>)}
    {detail && <dialog ref={dialog} className="stage-dialog" aria-labelledby="stage-detail-title"
      onKeyDown={event => event.stopPropagation()} onClose={() => { setDetail(null); trigger.current?.focus({ preventScroll: true }); }}>
      <header><div><small>{run.title} · {stage.title || stage.stage_id}{uiText(" · 第")}{stage.attempt || 1}{uiText(" 轮")}</small>
        <h2 id="stage-detail-title">{uiText(labels[detail])}</h2></div>
        <button type="button" autoFocus onClick={() => dialog.current?.close()}>{uiText("返回对话")}</button>
      </header>
      <div className="stage-detail-body">
        {detail === 'changes' ? <Changes runId={run.run_id} stage={stage}/> : <>
          <h3>{uiText("阶段交接")}</h3>
          <p>{dependencies.length ? uiText('依赖阶段 · ') + dependencies.map(id => run.stages.find(s => s.stage_id === id)?.title || id).join('、') : uiText('此阶段无上游依赖。')}</p>
          {stage.call_id && <p>{uiText("执行调用 ·")}<code>{stage.call_id}</code></p>}
          <StageInputs stage={stage}/><StageHistory stage={stage}/>
          <h3>{uiText("独立复审")}</h3>
          {stage.review ? <><p>{stage.review.reviewer_host} / {stage.review.reviewer_model} · {stage.review.verdict}</p>
            <p>{stage.review.summary}</p>{stage.review.evidence_sha256 && <p>{uiText("证据 SHA-256 ·")}<code>{stage.review.evidence_sha256}</code></p>}</> : <p>{uiText("此阶段暂无复审记录。")}</p>}
        </>}
      </div>
    </dialog>}
  </div>;
}

function Changes({ runId, stage }: { runId: string; stage: Stage }) {
  const [diff, setDiff] = useState<string | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void request<{ diff: string }>(`/runs/${enc(runId)}/diff`, undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setDiff(result.diff); })
      .catch(reason => { if (!controller.signal.aborted) setError(String(reason)); });
    return () => controller.abort();
  }, [runId]);
  return <><h3>{uiText("本阶段记录的文件")}</h3>
    {stage.changed_files?.length ? <ul>{stage.changed_files.map(file => <li key={file.path}>
      <code>{file.path}</code>{file.sha256 && <small>SHA-256 · {file.sha256}</small>}</li>)}</ul> : <p>{uiText("此阶段尚无文件记录。")}</p>}
    <h3>{uiText("任务工作区 Diff")}</h3>
    {error ? <p role="alert">{uiError(error)}</p> : diff === null ? <p role="status">{uiText("正在读取变更…")}</p>
      : diff ? <pre className="stage-diff">{diff}</pre> : <p>{uiText("当前无可显示的 Diff。")}</p>}</>;
}
