import {useEffect, useRef, useState} from 'react';
import {enc, request} from '../api/client';
import {uiError, uiText} from '../i18n';
import TaskBenefit from './TaskBenefit';
import DialogueComparison from './DialogueComparison';
export default function WorkspaceTaskResults(props: Parameters<typeof CooperativeBenefits>[0]) {
  return <><DialogueComparison project={props.project}/><CooperativeBenefits {...props}/></>;
}

function CooperativeBenefits({project, selected, select, discuss, focusRequest}: {
  project: string; selected: string; select: (id: string) => void; discuss: (id: string) => void; focusRequest: number;
}) {
  const [tasks, setTasks] = useState<{id: string; title: string; state: string}[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    request<{tasks: typeof tasks}>(`/workspace/cooperative-tasks?project=${enc(project)}`, undefined, controller.signal)
      .then(r => { if (!controller.signal.aborted) setTasks(r.tasks); })
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [project]);
  const picker = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (focusRequest && picker.current) {
      picker.current.focus({preventScroll:true});
      picker.current.scrollIntoView({block:'nearest'});
    }
  }, [tasks, focusRequest]);
  if (error) return <p role="alert">{uiError(error)}</p>;
  if (!tasks?.length) return <p className="muted">{tasks ? uiText('此项目暂无协作任务。') : uiText('正在读取协作任务…')}</p>;
  return <section><label>{uiText("协作任务收益")}<select ref={picker} aria-label={uiText("查看协作任务收益")} value={selected} onChange={e => select(e.target.value)}>
    <option value="">{uiText("选择任务")}</option>{tasks.map(t => <option key={t.id} value={t.id}>{t.title}</option>)}
  </select></label>{selected && <button onClick={() => discuss(selected)}>{uiText("在此任务下对话")}</button>}{selected && <TaskBenefit key={selected} connector project={project} runId={selected} updated=""/>}</section>;
}
