import { lazy, useEffect, useState } from 'react';
import { ArrowLeft, ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { number, request } from '../api/client';
const UsageMeter = lazy(() => import('./PoolMetering').then(m => ({default:m.UsageMeter})));
import { useWorkbench } from '../store';

type Day = { day: string; calls: number; input: number | null; output: number | null; measured_input: number; measured_output: number };
type Project = { name: string; path: string; status: string; days: Day[] };
type Call = { id: string; recorded_at: string; host: string; model: string; outcome: string | null; input: number | null; output: number | null };
type Report = { day_count: number; projects: Project[]; calls: Call[] };
const localMonth = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Singapore', year: 'numeric', month: '2-digit' }).format(new Date());
export default function UsageAtlas() {
  const { data, act } = useWorkbench();
  const [collecting, setCollecting] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const roots = JSON.stringify(data?.projects.map(p => p.path));
  const [month, setMonth] = useState(localMonth), [source, setSource] = useState('workbench');
  const [project, setProject] = useState(''), [day, setDay] = useState(''), [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0), [report, setReport] = useState<Report>(), [error, setError] = useState('');
  const params = new URLSearchParams({ month, source, offset: String(offset) });
  if (project) params.set('project', project);
  if (day) params.set('day', day);
  const query = params.toString();
  useEffect(() => {
    const controller = new AbortController();
    setReport(undefined); setError('');
    request<Report>('/usage/atlas?' + query, undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setReport(result); })
      .catch(e => { if (!controller.signal.aborted) setError(String(e.message || e)); });
    return () => controller.abort();
  }, [query, roots, revision]);
  const open = (path: string, date = '') => { setAdvanced(false); setProject(path); setDay(date); setOffset(0); };
  const [metric, setMetric] = useState<'calls'|'input'|'output'>('calls');
  const selected = data?.projects.find(p => p.path === project);
  const total = report?.projects[0]?.days.reduce((sum, d) => sum + d.calls, 0) || 0;
  const max = Math.max(1, ...(report?.projects.flatMap(p => p.days.map(d => d[metric] ?? 0)) || []));
  return <section className="atlas" aria-label="用量地图">
    <header><div>{project && <button onClick={() => open('')}><ArrowLeft size={14}/>全部项目</button>}
      <h1>{project ? selected?.name || '项目明细' : '用量地图'}</h1>
      <p className="muted">{project ? project : '按日查看已登记项目的调用记录。选择项目或日期可查看逐次明细。'}</p></div>
      <div className="row wrap"><input aria-label="统计月份" type="month" value={month} onChange={e => { if(e.target.value) { setMonth(e.target.value); setDay(''); setOffset(0); } }}/>
      {!project && <select aria-label="地图指标" value={metric} onChange={e => setMetric(e.target.value as typeof metric)}><option value="calls">调用次数</option><option value="input">实测输入 Token</option><option value="output">实测输出 Token</option></select>}
      <select aria-label="记录来源" value={source} onChange={e => { setSource(e.target.value); setOffset(0); }}>
        <option value="workbench">工作台调用</option><option value="native">原生日志</option></select>
      {project && source === 'native' && <button disabled={collecting} onClick={async () => {
        setCollecting(true);
        try { await act(() => request('/usage/atlas/collect',{project}), '项目原生日志已同步'); setRevision(v => v+1); }
        finally { setCollecting(false); }
      }}>{collecting ? '正在采集…' : '同步此项目日志'}</button>}
      <button title="重读已入库记录" onClick={() => setRevision(v => v+1)}><RefreshCw size={14}/>刷新</button></div></header>
    {source === 'native' && <p className="small muted">此图统计带发生时间的原生日志。OpenCode 会话累计和订阅额度可在采集与额度页查看。</p>}
    {error ? <p role="alert">{error}</p> : !report ? <p role="status">正在读取项目台账…</p> : !project ?
      <div className="atlas-table"><table><caption>{metric === 'calls' ? '每日调用次数' : '每日实测 Token · * 表示部分调用缺少计量'} · UTC+8</caption><thead><tr><th>项目</th>
        {Array.from({length: report.day_count}, (_, i) => <th key={i}>{i+1}</th>)}<th>合计</th></tr></thead>
        <tbody>{report.projects.map(p => <tr key={p.path}><th><button title={p.path} onClick={() => open(p.path)}>{p.name}</button></th>
          {Array.from({length: report.day_count}, (_, i) => {
            const date = month + '-' + String(i+1).padStart(2, '0'), item = p.days.find(d => d.day === date);
            const value = item?.[metric];
            const partial = item && metric !== 'calls' && item['measured_'+metric as 'measured_input'|'measured_output'] < item.calls;
            return <td key={date}>{item ? <button className={'heat heat-' + Math.ceil(4*Math.sqrt((value || 0)/max))} aria-label={p.name+' '+date+' '+item.calls+' 次调用'} title={date+' · '+item.calls+' 次调用'} onClick={() => open(p.path,date)}>{value == null ? '?' : number(value)}{partial && value != null ? '*' : ''}</button> : <span className="quiet-cell">{p.status === 'unavailable' ? '?' : '·'}</span>}</td>;
          })}<td>{p.status === 'unavailable' ? '读取失败' : p.days.every(d => d[metric] == null) && metric !== 'calls' ? '—' : number(p.days.reduce((sum,d) => sum+(d[metric] ?? 0),0)) + (metric !== 'calls' && p.days.some(d => d[metric === 'input' ? 'measured_input' : 'measured_output'] < d.calls) ? '*' : '')}</td></tr>)}</tbody></table></div> :
      <><div className="row wrap"><strong>{day || month} · {total} 条记录</strong>{day && <button onClick={() => open(project)}>查看整月</button>}</div>
        {report.projects[0]?.status === 'unavailable' ? <p role="alert">项目台账读取失败，请检查目录后刷新。</p> :
          report.calls.length ? <div className="atlas-table"><table><thead><tr>{['时间（UTC+8）','宿主 / 型号','输入 Token','输出 Token','结果'].map(label => <th key={label}>{label}</th>)}</tr></thead><tbody>{report.calls.map(c =>
            <tr key={c.id}><td title={c.id}>{new Date(c.recorded_at).toLocaleString('zh-CN',{timeZone:'Asia/Singapore'})}</td><td>{c.host} / {c.model}</td><td>{number(c.input)}</td><td>{number(c.output)}</td><td>{({completed:'完成',failed:'失败',interrupted:'中断'} as Record<string,string>)[c.outcome || ''] || c.outcome || '进行中'}</td></tr>)}</tbody></table></div> : <p>所选时段没有此来源的调用记录。</p>}
        {project === data?.active_project.path && <details onToggle={e => setAdvanced(e.currentTarget.open)}><summary>当前工作区逐时曲线与路由审计</summary>{advanced && <UsageMeter/>}</details>}
        {total > 50 && <div className="row"><button disabled={!offset} onClick={() => setOffset(offset-50)}><ChevronLeft/>上一页</button><span>{offset+1}–{Math.min(offset+50,total)} / {total}</span><button disabled={offset+50>=total} onClick={() => setOffset(offset+50)}>下一页<ChevronRight/></button></div>}</>}
  </section>;
}
