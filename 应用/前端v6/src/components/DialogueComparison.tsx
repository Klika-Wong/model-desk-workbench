import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';
import { uiError, uiText, uiLocale } from '../i18n';

type Measurement = { host: string; model: string; round: number; first_ms: number | null;
  input_tokens: number | null; output_tokens: number | null; cache_read_tokens: number | null };
const phases = ['首轮', '同任务续聊', '重启后续聊'];
export default function DialogueComparison({project}: {project: string}) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Measurement[]>();
  const [notes, setNotes] = useState<string[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setError('');
    request<{rows: Measurement[]; notes?: string[]}>('/workspace/dialogue-benchmark?project=' + enc(project), undefined, controller.signal)
      .then(r => { if (!controller.signal.aborted) { setData(r.rows); setNotes(r.notes || []); } })
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [open, project]);
  return <details className="hub-document dialogue-comparison" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{uiText('续聊实测对比')}</summary>
    {error ? <p role="alert">{uiError(error)}</p> : data?.length ? <div className="scroll"><table>
      <thead><tr>{['宿主与型号','轮次','首字（秒）','输入 token','输出 token','缓存读取 token'].map(t => <th key={t}>{uiText(t)}</th>)}</tr></thead>
      <tbody>{data.map(r => <tr key={r.host + r.round}>{r.round === 1 && <th rowSpan={3} scope="rowgroup">{r.host}<small>{r.model}</small></th>}
        <td>{uiText(phases[r.round-1])}</td><td>{r.first_ms === null ? '—' : (r.first_ms / 1000).toFixed(3)}</td>
        {[r.input_tokens,r.output_tokens,r.cache_read_tokens].map((n,i) => <td key={i}>{n?.toLocaleString(uiLocale()) ?? '—'}</td>)}</tr>)}</tbody>
    </table><p className="small muted">{uiText('首字从工作台受理本轮计到收到首段正文。各宿主使用各自的原生用量口径。')}</p></div>
    : <p className="muted">{uiText(data ? '当前项目暂无续聊实测。' : '正在读取…')}</p>}
    {open && notes.map(note => <p className="small muted" key={note}>{uiText(note)}</p>)}
  </details>;
}
