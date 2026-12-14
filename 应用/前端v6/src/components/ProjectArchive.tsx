import { uiError, uiText } from '../i18n';
import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';

type Task = { id: string; state: string; specification: unknown; result: unknown; review: unknown };
type Note = { space: string; title: string; text: string };
type RecordView = { label: string; content: string };

export default function ProjectArchive({ kind, project }: { kind: 'tasks' | 'memory'; project: string }) {
  const [open, setOpen] = useState(false);
  const [records, setRecords] = useState<RecordView[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!open || records) return;
    const controller = new AbortController();
    async function load() {
      const url = `/workspace/legacy-${kind}?project=${enc(project)}`;
      const rows = kind === 'tasks'
        ? (await request<{ tasks: Task[] }>(url, undefined, controller.signal)).tasks.map(task => ({
          label: `${task.id} · ${task.state}`,
          content: JSON.stringify({ specification: task.specification, result: task.result, review: task.review }, null, 2),
        }))
        : (await request<{ entries: Note[] }>(url, undefined, controller.signal)).entries.map(note => ({
          label: [note.space, note.title].filter(Boolean).join(' / '), content: note.text,
        }));
      if (!controller.signal.aborted) setRecords(rows);
    }
    setError('');
    void load().catch(e => { if (!controller.signal.aborted) setError(String(e.message || e)); });
    return () => controller.abort();
  }, [kind, open, project, records]);

  return <details className="project-archive settings-section" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{kind === 'tasks' ? uiText('归档任务') : uiText('归档记忆')}{records && `（${records.length}）`}</summary>
    {error ? <p role="alert">{uiError(error)}</p> : !records ? <p className="small muted">{uiText("正在读取…")}</p>
      : !records.length ? <p className="small muted">{uiText("此项目暂无归档记录")}</p>
      : records.map((row, i) => <details key={i}>
        <summary>{row.label}</summary><pre className="source-preview scroll select-text">{row.content}</pre>
      </details>)}
  </details>;
}
