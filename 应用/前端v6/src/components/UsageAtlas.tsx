import { lazy, useEffect, useRef, useState } from 'react';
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
  const surface = useRef<HTMLElement>(null);
  const [compact, setCompact] = useState(false);
  const [layout, setLayout] = useState<'auto' | 'week' | 'month'>('auto');
  const [page, setPage] = useState<number | null>(null);
  const weekly = layout === 'auto' ? compact : layout === 'week';
  useEffect(() => {
    const node = surface.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => setCompact(entry.contentRect.width < 920));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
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
  const loadedQuery = useRef('');
  useEffect(() => {
    const controller = new AbortController();
    setReport(undefined); setError('');
    request<Report>('/usage/atlas?' + query, undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) { loadedQuery.current = query; setReport(result); } })
      .catch(e => { if (!controller.signal.aborted) setError(String(e.message || e)); });
    return () => controller.abort();
  }, [query, roots, revision]);
  const returnPath = useRef('');
  const back = () => { returnPath.current = project; open(''); };
  useEffect(() => {
    if (project || loadedQuery.current !== query || !report || !returnPath.current) return;
    const button = Array.from(surface.current?.querySelectorAll<HTMLButtonElement>('th[scope=row] button') || [])
      .find(b => b.title === returnPath.current);
    if (button) { button.focus(); returnPath.current = ''; }
  }, [project,report,query]);
  const open = (path: string, date = '') => { setAdvanced(false); setProject(path); setDay(date); setOffset(0); };
  const [metric, setMetric] = useState<'calls'|'input'|'output'>('calls');
  const selected = data?.projects.find(p => p.path === project);
  const total = report?.projects[0]?.days.reduce((sum, d) => sum + d.calls, 0) || 0;
  const max = Math.max(1, ...(report?.projects.flatMap(p => p.days.map(d => d[metric] ?? 0)) || []));
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Singapore' }).format(new Date());
  const start = weekly ? 1 + 7 * (page ?? (month === today.slice(0,7) ? Math.floor((Number(today.slice(-2))-1)/7) : 0)) : 1;
  const end = Math.min(report?.day_count ?? 31, weekly ? start + 6 : 31);
  const visibleDays = Array.from({length: end-start+1}, (_, i) => i+start);
  return <section ref={surface} onKeyDown={e => {
    if (project && e.key === 'Escape' && !e.nativeEvent.isComposing && !(e.target instanceof HTMLSelectElement || e.target instanceof HTMLInputElement)) {
      e.stopPropagation(); back();
    }
  }} className="atlas" aria-label="用量地图">
    <header><div>{project && <button autoFocus title="返回全部项目（Esc）" onClick={back}><ArrowLeft size={14}/>全部项目</button>}
      <h1>{project ? selected?.name || '项目明细' : '用量地图'}</h1>
      <p className="muted">{project ? project : '按日查看已登记项目的调用记录。选择项目或日期可查看逐次明细。'}</p></div>
      <div className="row wrap"><input aria-label="统计月份" type="month" value={month} onChange={e => { if(e.target.value) { setMonth(e.target.value); setPage(null); setDay(''); setOffset(0); } }}/>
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
      <div className="atlas-overview"><div className="atlas-controls">
        <div className="segmented" aria-label="日期范围">{(['month','week'] as const).map(mode =>
          <button key={mode} aria-pressed={weekly === (mode === 'week')} onClick={() => setLayout(mode)}>{mode === 'month' ? '整月' : '分周'}</button>)}</div>
        {weekly && <div className="row"><button aria-label="上一周" disabled={start === 1} onClick={() => setPage(Math.floor((start-1)/7)-1)}><ChevronLeft size={16}/></button>
          <span aria-live="polite">{start}–{end} 日</span><button aria-label="下一周" disabled={end === report.day_count} onClick={() => setPage(Math.floor((start-1)/7)+1)}><ChevronRight size={16}/></button></div>}
      </div><div className="atlas-table"><table><caption>{metric === 'calls' ? '每日调用次数' : '每日实测 Token · * 表示部分调用缺少计量'} · UTC+8</caption><thead><tr><th>项目</th>
        {visibleDays.map(n => <th scope="col" key={n}>{n}</th>)}<th>月合计</th></tr></thead>
        <tbody>{report.projects.map(p => <tr key={p.path}><th scope="row"><button title={p.path} onClick={() => open(p.path)}>{p.name}</button></th>
          {visibleDays.map(n => {
            const date = month + '-' + String(n).padStart(2, '0'), item = p.days.find(d => d.day === date);
            const value = item?.[metric];
            const partial = item && metric !== 'calls' && item['measured_'+metric as 'measured_input'|'measured_output'] < item.calls;
            const unit = metric === 'calls' ? '次调用' : metric === 'input' ? '输入 Token' : '输出 Token';
            const detail = [p.name,date,number(value)+' '+unit,partial ? '部分调用缺少计量' : ''].filter(Boolean).join(' · ');
            return <td key={date}>{item ? <button className={'heat heat-' + Math.ceil(4*Math.sqrt((value || 0)/max))} aria-label={detail} title={detail} onClick={() => open(p.path,date)}>{value == null ? '?' : number(value)}{partial && value != null ? '*' : ''}</button> : <span className="quiet-cell">{p.status === 'unavailable' ? '?' : '·'}</span>}</td>;
          })}<td>{p.status === 'unavailable' ? '读取失败' : p.days.every(d => d[metric] == null) && metric !== 'calls' ? '—' : number(p.days.reduce((sum,d) => sum+(d[metric] ?? 0),0)) + (metric !== 'calls' && p.days.some(d => d[metric === 'input' ? 'measured_input' : 'measured_output'] < d.calls) ? '*' : '')}</td></tr>)}</tbody></table></div><p className="small muted">· 无记录　? 未知　0 实测为零</p></div> :
      <><div className="row wrap"><strong>{day || month} · {total} 条记录</strong>{day && <button onClick={() => open(project)}>查看整月</button>}</div>
        {report.projects[0]?.status === 'unavailable' ? <p role="alert">项目台账读取失败，请检查目录后刷新。</p> :
          report.calls.length ? <div className="atlas-table"><table><thead><tr>{['时间（UTC+8）','宿主 / 型号','输入 Token','输出 Token','结果'].map(label => <th key={label}>{label}</th>)}</tr></thead><tbody>{report.calls.map(c =>
            <tr key={c.id}><td title={c.id}>{new Date(c.recorded_at).toLocaleString('zh-CN',{timeZone:'Asia/Singapore'})}</td><td>{c.host} / {c.model}</td><td>{number(c.input)}</td><td>{number(c.output)}</td><td>{({completed:'完成',failed:'失败',interrupted:'中断'} as Record<string,string>)[c.outcome || ''] || c.outcome || '进行中'}</td></tr>)}</tbody></table></div> : <p>所选时段没有此来源的调用记录。</p>}
        {project === data?.active_project.path && <details onToggle={e => setAdvanced(e.currentTarget.open)}><summary>当前工作区逐时曲线与路由审计</summary>{advanced && <UsageMeter/>}</details>}
        {total > 50 && <div className="row"><button disabled={!offset} onClick={() => setOffset(offset-50)}><ChevronLeft/>上一页</button><span>{offset+1}–{Math.min(offset+50,total)} / {total}</span><button disabled={offset+50>=total} onClick={() => setOffset(offset+50)}>下一页<ChevronRight/></button></div>}</>}
  </section>;
}
