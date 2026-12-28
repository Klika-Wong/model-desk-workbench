import { uiLocale, uiText } from '../i18n';
import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, ArrowRight, Boxes, ChevronLeft, ChevronRight, Download, Plus, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { refreshUsage } from '../api/nativeUsage';
import { useWorkbench } from '../store';
import { number, request } from '../api/client';
import type { Hour, PoolEntry, UsageCalendar, UsageDay, Workflow } from '../types/v6';
import { Badge } from './ui';
import { ModelHosts, type SaveModel } from './ModelHosts';
import {lazy, Suspense} from 'react';
const CollaborationMap = lazy(()=>import('./CollaborationMap'));
const metrics = [['output_tokens', '输出 Token'], ['input_tokens', '输入 Token'], ['reasoning_tokens', '推理 Token'], ['requests', '请求数'], ['duration_ms', '耗时']];
export default function PoolMetering({ useModel, policy }: { useModel: (entry: PoolEntry) => void; policy:boolean }) {
  const {data,act,refresh}=useWorkbench();
  const serverWorkflow = data?.pool.workflow;
  const [draft, setDraft] = useState<Partial<Omit<Workflow, 'max_model_calls' | 'task_budget_cny' | 'daily_budget_cny'>> &
    Partial<Record<'max_model_calls' | 'task_budget_cny' | 'daily_budget_cny', string>>>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<{source: Workflow; value: Workflow} | null>(null);
  const baseline = saved && saved.source === serverWorkflow ? saved.value : serverWorkflow;
  const workflow = baseline && { ...baseline, ...draft };
  const limits = [
    ['max_model_calls', '每日调用上限'],
    ['task_budget_cny', '单任务预算 ¥'],
    ['daily_budget_cny', '每日预算 ¥'],
  ] as const;
  function limitEnabled(key: typeof limits[number][0]) {
    return workflow?.enabled && (key === 'max_model_calls' ? workflow.enforce_model_call_limit : workflow.enforce_paid_budget);
  }
  const invalid = limits.some(([key]) => {
    if (!limitEnabled(key) || draft[key] === undefined) return false;
    const n = Number(draft[key]);
    return !draft[key]?.trim() || !Number.isFinite(n) || n < 0 || (key === 'max_model_calls' && !Number.isSafeInteger(n));
  });
  const dirty = Object.keys(draft).length > 0;

  async function saveWorkflow() {
    if (!serverWorkflow || invalid || !dirty || busy) return;
    const settings: Record<string, unknown> = { ...draft };
    for (const [key] of limits) {
      if (!limitEnabled(key)) delete settings[key];
      else if (draft[key] !== undefined) settings[key] = Number(draft[key]);
    }
    setBusy(true);
    try {
      const result = await act(() => request<{workflow: Workflow}>('/pool/workflow', {
        ...settings, project: data?.active_project.path,
      }), '工作流门禁已保存');
      if (result) {
        setSaved({source: serverWorkflow, value: result.workflow});
        setDraft({});
        await refresh();
      }
    } finally {
      setBusy(false);
    }
  }
  const update:SaveModel=async fields=>{
    const {id,host,model,tier,default_effort,account_ref,priority,enabled}=fields;
    return !!await act(async()=>{
      await request('/pool/upsert',{id,host,model,tier,default_effort,account_ref,priority,enabled,project:data?.active_project.path});
      await refresh();return true;
    },'已更新项目模型');
  };
  if(!policy)return <ModelHosts save={update} useModel={useModel}/>;
  return <div className="policy-view"><Suspense fallback={null}><CollaborationMap/></Suspense><section>{workflow && <div className="workflow-panel">
    <div className="section-heading"><strong><ShieldCheck size={15}/>{uiText("工作流门禁")}</strong>
      <Badge state={workflow.enabled ? 'active' : 'discarded'}/></div>
    <div className="workflow-switches">{([['enabled', '启用工作流'], ['paid_allowed', '允许付费模型'],
      ['enforce_model_call_limit', '启用调用次数上限'], ['enforce_paid_budget', '启用付费预算门禁']] as const).map(([key, label]) =>
      <label key={key}>{uiText(label)}<input type="checkbox" role="switch" disabled={busy} checked={workflow[key]}
        onChange={e => setDraft({...draft, [key]: e.target.checked})}/></label>)}</div>
    <div className="workflow-switches">
      <label>{uiText('仅允许隔离模型任务')}<input type="checkbox" role="switch" disabled={busy}
        checked={workflow.v6_only_isolated === true} aria-describedby="task-isolation-note"
        onChange={e => setDraft({...draft, v6_only_isolated: e.target.checked})}/></label>
    </div>
    <p className="muted" id="task-isolation-note">{uiText('本项目的任务执行仅允许本机 GGUF，旧任务重试也受限。不影响已启动的进程、独立对话或终端。')}</p>
    <div className="row spread small"><span className="muted">{uiText("今日实测调用")}</span>
      <span className="mono">{number(workflow.today_calls_actual)} / {workflow.max_model_calls === '' ? '—' : workflow.max_model_calls}</span></div>
    <div className="progress-track"><i style={{width: Math.min(100, (workflow.today_calls_actual || 0) / Math.max(1, Number(workflow.max_model_calls) || 1) * 100) + '%'}}/></div>
    <div className="form-grid">{limits.map(([key, label]) => <label key={key}>{uiText(label)}
      <input type="number" disabled={busy || !limitEnabled(key)}
        min={0} step={key === 'max_model_calls' ? 1 : 'any'} value={workflow[key] ?? ''}
        onChange={e => setDraft({...draft, [key]: e.target.value})}/></label>)}
      <label>{uiText("模型范围")}<select disabled={busy} value={workflow.model_scope}
        onChange={e => setDraft({...draft, model_scope: e.target.value})}>
        <option value="all">{uiText("全部模型")}</option><option value="paid_only">{uiText("仅付费模型")}</option></select></label></div>
    {invalid && <p role="status">{uiText("请输入非负预算金额和非负整数调用上限。")}</p>}
    <div className="settings-actions"><button disabled={busy || !dirty} onClick={() => setDraft({})}>{uiText("还原未保存修改")}</button>
      <button className="primary" disabled={busy || !dirty || invalid} onClick={saveWorkflow}>{uiText("保存门禁设置")}</button></div>
  </div>}</section></div>;
}
function localDate(date: Date) { return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`; }
export function UsageMeter() {
  const { act, notify, data } = useWorkbench(); const project = data?.active_project.path || ''; const [month, setMonth] = useState(new Date(new Date().getFullYear(), new Date().getMonth(), 1)), [date, setDate] = useState(localDate(new Date())), [metric, setMetric] = useState('output_tokens'), [calendar, setCalendar] = useState<UsageCalendar | null>(null), [selected, setSelected] = useState<string[]>([]), [allModels, setAllModels] = useState(true), [tab, setTab] = useState(0), [revision, setRevision] = useState(0), [collecting, setCollecting] = useState(false), [loading, setLoading] = useState(false);
  useEffect(() => {
    const changed = (event: Event) => { if ((event as CustomEvent).detail.project === project) setRevision(v => v + 1); };
    window.addEventListener('native-usage-updated', changed);
    return () => window.removeEventListener('native-usage-updated', changed);
  }, [project]);
  useEffect(() => { const controller = new AbortController(); setLoading(true); void request<UsageCalendar>(`/usage/calendar?year=${month.getFullYear()}&month=${month.getMonth() + 1}&metric=${metric}&date=${date}`, undefined, controller.signal).then(setCalendar).catch(e => { if (!controller.signal.aborted) void act(() => Promise.reject(e)); }).finally(() => { if (!controller.signal.aborted) setLoading(false); }); return () => controller.abort(); }, [month, metric, date, revision, act]);
  const groups = (calendar?.groups || []).filter(g => allModels || selected.includes(g.key)); const keys = groups.map(g => g.key); const day = calendar?.days.find(d => d.date === date); const daysInMonth = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate(); const offset = (month.getDay() + 6) % 7;
  const filteredDay = (d?: UsageDay) => { if (!d || allModels) return d; const hours = d.hours.filter(h => keys.includes(h.key)); const measured = hours.filter(h => h.quality === 'actual' && h.value != null); const unknown = hours.some(h => h.quality === 'unknown' || h.value == null); const estimated = hours.some(h => h.quality === 'estimated'); const value = measured.reduce((n, h) => n + (h.value || 0), 0); return { ...d, hours, actual_total: measured.length ? value : null, state: measured.length ? value === 0 ? 'zero' : 'actual' : unknown ? 'unknown' : estimated ? 'estimated' : 'none', has_unknown: unknown, has_estimated: estimated }; };
  const activeDay = filteredDay(day);
  return <section className="usage-panel scroll"><div className="section-heading"><div><span className="eyebrow">Native telemetry</span><h2>{uiText("用量观测")}</h2></div><button className="primary subtle" disabled={collecting || !project} onClick={async () => { setCollecting(true); await act(async () => { const r = await refreshUsage(project); notify(`已刷新 ${r.sources.length} 个来源 · 新增 ${r.imported_calls} 条记录`); }); setCollecting(false); }}><Download size={14}/>{collecting ? uiText('正在增量采集…') : uiText('增量采集本机原生日志')}</button></div><div className="row spread wrap"><div className="month-navigation"><button className="icon-button" aria-label={uiText("上个月")} onClick={() => { const next = new Date(month.getFullYear(), month.getMonth() - 1, 1); setMonth(next); setDate(localDate(next)); }}><ChevronLeft size={16}/></button><strong>{month.getFullYear()}{uiText(" 年")}{String(month.getMonth() + 1).padStart(2, '0')}{uiText(" 月")}</strong><button className="icon-button" aria-label={uiText("下个月")} onClick={() => { const next = new Date(month.getFullYear(), month.getMonth() + 1, 1); setMonth(next); setDate(localDate(next)); }}><ChevronRight size={16}/></button><button onClick={() => { setMonth(new Date(new Date().getFullYear(), new Date().getMonth(), 1)); setDate(localDate(new Date())); }}>{uiText("本月")}</button></div><span className="small muted">{loading ? uiText('正在读取…') : ((number(calendar?.total_records)) + uiText(" 条原生记录"))}</span></div><div className="segmented metric-tabs">{metrics.map(([id, label]) => <button key={id} className={metric === id ? 'active' : ''} onClick={() => setMetric(id)}>{uiText(label)}</button>)}</div><div className="model-filter"><label><input type="checkbox" checked={allModels} onChange={e => { setAllModels(e.target.checked); setSelected([]); }}/>{uiText("全部型号")}</label>{calendar?.groups.map(g => <label key={g.key} title={g.key}><input type="checkbox" checked={allModels || selected.includes(g.key)} onChange={e => { setSelected(allModels ? calendar.groups.filter(x => x.key !== g.key).map(x => x.key) : e.target.checked ? [...selected, g.key] : selected.filter(k => k !== g.key)); setAllModels(false); }}/><i style={{ background: g.color }}/>{g.model}</label>)}</div><div className="calendar-week">{['一', '二', '三', '四', '五', '六', '日'].map(d => <span key={d}>{d}</span>)}</div><div className="calendar-grid">{Array.from({ length: offset }, (_, i) => <div className="calendar-blank" key={`blank-${i}`}/>)}{Array.from({ length: daysInMonth }, (_, i) => { const key = localDate(new Date(month.getFullYear(), month.getMonth(), i + 1)); const original = calendar?.days.find(d => d.date === key), d = filteredDay(original); return <button key={key} className={`calendar-day quality-${d?.state || 'none'} ${key === date ? 'selected' : ''} ${key === localDate(new Date()) ? 'today' : ''}`} style={d?.state === 'actual' ? { backgroundColor: `color-mix(in srgb, var(--accent) ${Math.round(8 + Math.min(1, d.intensity || 0.2) * 40)}%, var(--surface))` } : undefined} onClick={() => setDate(key)} title={`${key} · ${d?.state || 'none'}`}><span>{String(i + 1).padStart(2, '0')}</span><strong>{d?.state === 'actual' || d?.state === 'zero' ? number(d.actual_total) : d?.state === 'unknown' ? uiText('未知') : d?.state === 'estimated' ? uiText('≈ 估算') : '—'}</strong>{(d?.has_unknown || d?.has_estimated) && <small>{d.has_unknown ? uiText('含未知') : uiText('含估算')}</small>}</button>; })}</div><div className="calendar-legend">{[['actual', '实测'], ['zero', '实测为 0'], ['estimated', '估算'], ['unknown', '未知'], ['none', '无观测']].map(([id, label]) => <span key={id}><i className={`quality-${id}`}/>{uiText(label)}</span>)}</div><div className="chart-heading"><strong>{date} <span className="muted">{uiText("/ 24 小时")}</span></strong><span className="mono">{activeDay && ['actual', 'zero'].includes(activeDay.state) ? number(activeDay.actual_total) : uiText('无完整实测值')}</span></div><HourChart hours={activeDay?.hours || []} groups={groups}/><div className="tabbar"><button className={tab === 0 ? 'active' : ''} onClick={() => setTab(0)}>{uiText("当日逐时明细")}</button><button className={tab === 1 ? 'active' : ''} onClick={() => setTab(1)}>{uiText("调用台账与路由审计")}</button></div><div className="table-wrap">{tab === 0 ? <table><thead><tr><th>{uiText("小时")}</th><th>{uiText("型号")}</th><th>{uiText(metrics.find(m => m[0] === metric)?.[1])}</th><th>{uiText("计量质量")}</th></tr></thead><tbody>{activeDay?.hours.map((h, i) => <tr key={`${h.hour}-${h.key}-${i}`}><td className="mono">{String(h.hour).padStart(2, '0')}:00</td><td className="mono">{h.model}</td><td>{number(h.value)}</td><td><Badge state={h.quality}/></td></tr>)}{!activeDay?.hours.length && <tr><td colSpan={4} className="muted">{uiText("该日期与筛选范围内暂无逐时观测。")}</td></tr>}</tbody></table> : <div>{calendar?.calls.filter(c => c.recorded_at.startsWith(date) && (allModels || groups.some(g => g.model === c.model && (g.host === c.agent || g.key === `${c.agent}::${c.model}`)))).map(c => <details className="ledger-row" key={c.id}><summary><span>{c.recorded_at.slice(11, 19)}</span><code>{c.model}</code><Badge state={c.outcome}/><span>{c.duration_ms == null ? uiText('未知') : `${c.duration_ms} ms`}</span></summary><pre>{JSON.stringify({ route: c.route, observations: c.observations, review: c.review }, null, 2)}</pre></details>)}{!calendar?.calls.length && <p className="muted padded">{uiText("当前日期暂无调用台账。")}</p>}</div>}</div></section>;
}
type Point = { x: number; y: number };
export function smoothPath(points: Point[]) { if (!points.length) return ''; let path = `M ${points[0].x} ${points[0].y}`; for (let i = 0; i < points.length - 1; i++) { const p0 = points[Math.max(0, i - 1)], p1 = points[i], p2 = points[i + 1], p3 = points[Math.min(points.length - 1, i + 2)]; const low = Math.min(p1.y, p2.y), high = Math.max(p1.y, p2.y); const clamp = (v: number) => Math.max(low, Math.min(high, v)); path += ` C ${p1.x + (p2.x - p0.x) / 6} ${clamp(p1.y + (p2.y - p0.y) / 6)}, ${p2.x - (p3.x - p1.x) / 6} ${clamp(p2.y - (p3.y - p1.y) / 6)}, ${p2.x} ${p2.y}`; } return path; }
type MeteredHour = Hour & {calls?:number; measured?:number};

export function HourChart({ hours, groups, onHour, estimated=false, metricLabel }: {
  hours:MeteredHour[]; groups:(UsageCalendar['groups'][number] & {dash?:string})[];
  onHour?:(hour:number)=>void; estimated?:boolean; metricLabel?:string;
}) {
  const [hover,setHover] = useState<number|null>(null);
  const series = useMemo(()=>{
    const grouped = new Map<string,Map<number,{value:number|null;missing:number}>>();
    for (const h of hours) {
      const byHour = grouped.get(h.key) || new Map<number,{value:number|null;missing:number}>();
      const bucket = byHour.get(h.hour) || {value:null,missing:0};
      const usable = h.value!=null && (h.quality==='actual' || (estimated && h.quality==='estimated'));
      if (usable) bucket.value = (bucket.value ?? 0) + h.value!;
      bucket.missing += Math.max(0,(h.calls ?? 1)-(h.measured ?? (usable?1:0)));
      byHour.set(h.hour,bucket);
      grouped.set(h.key,byHour);
    }
    return groups.filter(g=>grouped.has(g.key)).map(g=>{
      const buckets = grouped.get(g.key)!;
      return {...g,buckets,values:Array.from({length:24},(_,i)=>buckets.get(i)?.value ?? null)};
    });
  },[hours,groups,estimated]);
  const max = Math.max(1,...series.flatMap(g=>g.values.map(v=>v ?? 0)));
  const x = (hour:number)=>40+hour/23*690, y = (v:number)=>140-v/max*115;
  const hourText = (h:number)=>String(h).padStart(2,'0')+':00';
  const ranked = hover===null ? [] : series.filter(g=>g.buckets.has(hover)).sort((a,b)=>
    (b.values[hover] ?? -1)-(a.values[hover] ?? -1));
  const totals = Array.from({length:24},(_,h)=>{
    const known = series.flatMap(g=>g.values[h]===null?[]:[g.values[h]!]);
    return known.length?known.reduce((sum,n)=>sum+n,0):null;
  });
  const peakValue = Math.max(-1,...totals.map(v=>v ?? -1));
  const peakHour = totals.indexOf(peakValue);
  return <div className="hour-chart" onMouseLeave={() => setHover(null)}>
    {metricLabel && peakHour>=0 && <p className="chart-peak">{estimated?uiText('估算峰值'):uiText('已计量峰值')} · {hourText(peakHour)}–{String(peakHour).padStart(2,'0')}:59 · {uiText(metricLabel)} {number(peakValue)}</p>}
    <svg viewBox="0 0 760 170" aria-label={uiText("24 小时模型用量曲线")} role="img" onDoubleClick={()=>{if(hover!==null)onHour?.(hover);}} onMouseMove={e => { const rect = e.currentTarget.getBoundingClientRect(); setHover(Math.max(0, Math.min(23, Math.round(((e.clientX - rect.left) / rect.width * 760 - 40) / 690 * 23)))); }}>{[0, .5, 1].map(v => <g key={v}><line x1="40" x2="730" y1={y(v * max)} y2={y(v * max)} className="chart-grid"/><text x="32" y={y(v * max) + 4} textAnchor="end">{v === 0 ? '0' : Intl.NumberFormat('en', { notation: 'compact' }).format(max * v)}</text></g>)}{[0, 4, 8, 12, 16, 20, 23].map(h => <text key={h} x={x(h)} y="163" textAnchor="middle">{String(h).padStart(2, '0')}:00</text>)}{series.map(g => { const segments: Point[][] = []; let current: Point[] = []; g.values.forEach((v, hour) => { if (v == null) { if (current.length) segments.push(current); current = []; } else current.push({ x: x(hour), y: y(v) }); }); if (current.length) segments.push(current); return <g key={g.key}>{segments.map((points, i) => <path key={i} d={smoothPath(points)} fill="none" stroke={g.color} strokeDasharray={g.dash} strokeWidth="2"/>)}{g.values.map((v, h) => v == null ? null : <circle key={h} cx={x(h)} cy={y(v)} r={hover === h ? 4 : 2} fill={g.color}/>)}</g>; })}{hover !== null && <line x1={x(hover)} x2={x(hover)} y1="12" y2="142" className="chart-crosshair"/>}{!series.some(g => g.values.some(v => v != null)) && <text x="385" y="80" textAnchor="middle">{estimated?uiText("暂无逐时估算"):uiText("暂无实测逐时数据")}{uiText(" · 空白时段保留")}</text>}</svg>{hover !== null && <div className="chart-tooltip" style={{ left: `${Math.min(65, hover / 23 * 80)}%` }}><strong>{String(hover).padStart(2, '0')}:00–{String(hover).padStart(2, '0')}:59</strong>{!ranked.length && <div>{uiText("该小时无记录")}</div>}{ranked.map(g=>{
    const bucket = g.buckets.get(hover)!;
    const missing = number(bucket.missing)+uiText(estimated?' 条无估算':' 条未计量');
    const note = uiLocale()==='en' ? ' ('+missing+')' : '（'+missing+'）';
    const value = bucket.value===null ? missing : number(bucket.value)+(bucket.missing?note:'');
    return <div key={g.key}><i style={{background:g.color}}/>{g.model}<span>{value}</span></div>;
  })}</div>}</div>;
}
