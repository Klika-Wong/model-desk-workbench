import { lazy, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { number, request, readLocal, saveLocal } from '../api/client';
import { useWorkbench } from '../store';

const HourChart = lazy(() => import('./PoolMetering').then(m => ({default:m.HourChart})));
import { activityByDay, bandColor, modelHue, type ActivityReading as Reading, type Band } from './modelActivity';
type Project = { path:string; name:string; status:string; days:Reading[] };
type Bill = {company:string;amounts:Record<string,number>;missing:number;calls:number};
type Graph = { available_projects?:{name:string;path:string}[]; errors?:string[]; billing?:Bill[]; model_slots?:Record<string,number>; projects:Project[]; hours:(Reading & {hour:number;project:string})[] };
type Call = { id:string; recorded_at:string; host:string; model:string; outcome:string|null; input:number|null; output:number|null };
type Detail = { calls:Call[]; projects:{status:string; days:{calls:number}[]}[] };
const metrics = {requests:'调用次数', input_tokens:'输入 Token',output_tokens:'输出 Token',reasoning_tokens:'推理 Token',cache_read_tokens:'缓存读取 Token',duration_ms:'耗时（毫秒）'};

const today = () => new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Singapore'}).format(new Date());
const keyOf = (r:Reading) => r.model || '未标注型号';

function billTotal(bills:Bill[]) {
  const total:Bill = {company:'合计',amounts:{},missing:0,calls:0};
  for (const bill of bills) {
    total.calls += bill.calls;
    total.missing += bill.missing;
    for (const [unit,value] of Object.entries(bill.amounts)) total.amounts[unit] = (total.amounts[unit] || 0) + value;
  }
  return total;
}

function BillCells({bill}:{bill:Bill}) {
  return <><th scope="row">{bill.company}</th><td>{Object.entries(bill.amounts).map(([unit,value])=>
    value.toLocaleString('zh-CN',{maximumSignificantDigits:10})+' '+unit).join(' / ') || '未提供'}</td>
    <td>{number(bill.missing)} / {number(bill.calls)}</td></>;
}

function revealDay(scroll:HTMLDivElement|null, day:string) {
  const cell = scroll?.querySelector<HTMLElement>('[data-date="'+day+'"]');
  if (!scroll || !cell) return;
  const bounds = scroll.getBoundingClientRect(), selected = cell.getBoundingClientRect();
  const rail = scroll.querySelector<HTMLElement>('.weekday-rail');
  const left = rail?.getBoundingClientRect().right ?? bounds.left;
  if (selected.right > bounds.right-2) scroll.scrollLeft += selected.right-bounds.right+2;
  else if (selected.left < left+2) scroll.scrollLeft -= left-selected.left+2;
}

function useReport<T>(url:string,revision:number) {
  const [state,setState] = useState<{url:string;value?:T;error?:string}>({url:''});
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    request<T>(url,undefined,controller.signal).then(value => {
      if (!controller.signal.aborted) setState({url,value});
    }).catch(e => { if (!controller.signal.aborted) setState({url,error:String(e.message || e)}); });
    return () => controller.abort();
  },[url,revision]);
  return state.url === url ? state : {url};
}

export default function UsageAtlas({initialProject = ''}: {initialProject?: string} = {}) {
  const { data,act } = useWorkbench();
  const [day,setDay] = useState(today), [project,setProject] = useState(initialProject), [source,setSource] = useState('live');
  const [metric,setMetric] = useState('requests'), [revision,setRevision] = useState(0), [offset,setOffset] = useState(0);
  const [hidden,setHidden] = useState<string[]>([]), [collecting,setCollecting] = useState(false);
  const chart = useRef<HTMLDivElement>(null);
  const calendar = useRef<HTMLDivElement>(null);
  const [period,setPeriod] = useState<'day'|'month'>('day');
  const [basis,setBasis] = useState('actual');
  const quality = source==='live' || ['requests','duration_ms'].includes(metric) ? 'actual' : basis;
  const estimated = quality==='estimated';
  const [hour,setHour] = useState<number|null>(null);
  const [styles,setStyles] = useState(()=>readLocal<Record<string,{dash?:string}>>('usage-series-style',{}));
  const [billPeriod,setBillPeriod] = useState<'day'|'year'>('day');
  const feePanel = useRef<HTMLDetailsElement>(null);
  const focusProject = useRef<string|null>(null);
  const detailsCard = useRef<HTMLDivElement>(null);
  const month = day.slice(0,7), year = Number(day.slice(0,4));
  const params = new URLSearchParams({month,source,day});
  if (project) params.set('project',project);
  const annual = new URLSearchParams({month:year+'-01',source,view:'contributions',metric,quality});
  if (project) annual.set('project',project);
  const graph = useReport<Graph>('/usage/atlas?'+annual,revision);
  const projects = graph.value?.available_projects || data?.projects || [];
  useEffect(()=>{
    if (source!=='live') return;
    const refresh = () => { if (!document.hidden) setRevision(r=>r+1); };
    const timer = window.setInterval(refresh,60000);
    document.addEventListener('visibilitychange',refresh);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange',refresh); };
  },[source]);
  const hourly = useReport<Graph>('/usage/atlas?'+params+'&view=hours&metric='+metric+'&quality='+quality,revision);
  const registered = !project || !!data?.projects.some(p=>p.path===project);
  const ledgerParams = new URLSearchParams(params);
  ledgerParams.set('source','workbench');
  ledgerParams.set('view','hours');
  const ledger = useReport<Graph>(source==='live' && registered ? '/usage/atlas?'+ledgerParams : '',revision);
  const metricLabels = {...metrics,requests:source==='live'?'本机用量记录数':source==='native'?'已导入记录数':'工作台调用次数'};
  const details = new URLSearchParams(params);
  if (period==='month') details.delete('day');
  if (period==='day' && hour!==null) details.set('hour',String(hour));
  const detail = useReport<Detail>(project ? '/usage/atlas?'+details+'&offset='+offset : '',revision);
  const readings = useMemo(() => graph.value?.projects.flatMap(p=>p.days) || [],[graph.value]);
  const groups = useMemo(() => Object.entries(graph.value?.model_slots || {}).map(([model,slot]) => {
    const hue = modelHue(slot);
    return {key:model,host:'',model,hue,color:bandColor(hue,1,1),dash:styles[model]?.dash};
  }).sort((a,b)=>a.hue-b.hue),[graph.value,styles]);
  const visible = groups.filter(group=>!hidden.includes(group.key));
  const {days,maximum} = useMemo(()=>activityByDay(readings),[readings]);
  const selectedBands = days.get(day);
  const activeModels = groups.filter(g=>selectedBands?.has(g.key)).sort((a,b)=>{
    const left=selectedBands!.get(a.key)!, right=selectedBands!.get(b.key)!;
    return Number(right.measured>0)-Number(left.measured>0) || right.value-left.value || right.calls-left.calls;
  });
  const inactiveModels = groups.filter(g=>!selectedBands?.has(g.key));
  function describe(band?:Band) {
    if (!band) return '无记录';
    if (!band.measured) return estimated?'无估算':'未计量';
    return number(band.value)+(band.measured<band.calls?'（'+number(band.calls-band.measured)+' 条未计量）':'');
  }
  function renderModel(g:typeof groups[number]) {
    const band=selectedBands?.get(g.key);
        return <button key={g.key} title={'显示或隐藏 '+g.model} aria-pressed={!hidden.includes(g.key)} onClick={()=>toggleModel(g.key)}>
          <i style={{background:g.color}}/><span>{g.model}</span>
          <span className="model-meter"><i style={{width:band?.value?Math.max(2,100*band.value/maximum)+'%':'0%',background:bandColor(g.hue,band?.value||0,maximum)}}/></span><b>{describe(band)}</b>
        </button>;
  }
  function toggleModel(key:string) {
    setHidden(old=>old.includes(key)?old.filter(item=>item!==key):visible.length>1?[...old,key]:old);
  }
  const start = Date.UTC(year,0,1), first = (new Date(start).getUTCDay()+6)%7;
  const dates = Array.from({length:(Date.UTC(year+1,0,1)-start)/86400000},(_,i)=>new Date(start+i*86400000).toISOString().slice(0,10));
  const hours = (hourly.value?.hours || []).filter(r=>!hidden.includes(keyOf(r))).map(r=>({...r,key:keyOf(r),agent:r.host,quality:r.measured?'actual':'unknown'}));
  function pick(date:string) { if (/^\d{4}-\d\d-\d\d$/.test(date)) {setDay(date);setOffset(0);setHour(null);} }
  function returnToToday() {
    const current = today();
    pick(current);
    if (current===day) revealDay(calendar.current,current);
  }
  function changeYear(next:number) {
    const m = Number(day.slice(5,7));
    const d = Math.min(Number(day.slice(8)),new Date(Date.UTC(next,m,0)).getUTCDate());
    pick(String(next).padStart(4,'0') + day.slice(4,8) + String(d).padStart(2,'0'));
  }
  function updateStyle(key:string,patch:{dash?:string}) {
    setStyles(old=>{const next={...old,[key]:{...old[key],...patch}};saveLocal('usage-series-style',next);return next;});
  }
  function openHour(value:number) {
    setPeriod('day');setHour(value);setOffset(0);
    detailsCard.current?.scrollIntoView({behavior:'smooth',block:'start'});
  }
  useEffect(()=>{
    const scroll=calendar.current;
    if (!scroll || !graph.value) return;
    const frame = scroll.parentElement!;
    const updateEdges = () => {
      frame.toggleAttribute('data-more-left',scroll.scrollLeft>1);
      frame.toggleAttribute('data-more-right',scroll.scrollWidth-scroll.clientWidth-scroll.scrollLeft>1);
    };
    const reveal = () => {revealDay(scroll,day);updateEdges();};
    reveal();
    const resize=new ResizeObserver(reveal);
    resize.observe(scroll);
    scroll.addEventListener('scroll',updateEdges,{passive:true});
    return ()=>{resize.disconnect();scroll.removeEventListener('scroll',updateEdges);};
  },[graph.value,day,visible.length]);
  const daily = hourly.value;
  const dailyHours = daily?.hours || [];
  const dailyCalls = dailyHours.reduce((sum,r)=>sum+r.calls,0);
  const dailyProjects = new Set(dailyHours.map(r=>r.project)).size;
  const dailyBill = daily?.billing && billTotal(daily.billing);
  const billReport = billPeriod==='day' ? hourly : graph;
  const bills = billReport.value?.billing;
  function partial(report?:Graph) {
    const unavailable = report?.projects.filter(p=>p.status==='unavailable').length || 0;
    const sources = report?.errors?.length || 0;
    return [unavailable && (unavailable+' 个项目读取失败'),sources && (sources+' 个来源未完整读取')].filter(Boolean).join('，');
  }
  const dayWarning = partial(daily);
  const listReport = period==='month' ? graph : hourly;
  const periodCounts = new Map<string,number>();
  if (period==='month') {
    for (const p of graph.value?.projects || []) {
      periodCounts.set(p.path,p.days.reduce((sum,r)=>sum+(r.day.startsWith(month+'-')?r.calls:0),0));
    }
  } else {
    for (const r of dailyHours) {
      if (hour===null || r.hour===hour) periodCounts.set(r.project,(periodCounts.get(r.project) || 0)+r.calls);
    }
  }
  const projectOptions = new Map((graph.value?.projects || []).map(p=>[p.path,p]));
  for (const p of listReport.value?.projects || []) projectOptions.set(p.path,p);
  const projectRows = [...projectOptions.values()].map(p=>({...p,calls:periodCounts.get(p.path) || 0}))
    .sort((a,b)=>Number(a.status==='unavailable')-Number(b.status==='unavailable') || b.calls-a.calls || a.name.localeCompare(b.name,'zh-CN'));
  function showDailyFees() {
    setBillPeriod('day');
    const panel = feePanel.current;
    if (panel) {panel.open=true;panel.scrollIntoView({block:'nearest'});panel.querySelector('summary')?.focus({preventScroll:true});}
  }
  useEffect(()=>{
    if (focusProject.current===null) return;
    const buttons = detailsCard.current?.querySelectorAll<HTMLButtonElement>('[data-drill-project]');
    const target = Array.from(buttons || []).find(b=>b.dataset.drillProject===focusProject.current);
    if (target) {target.focus({preventScroll:true});focusProject.current=null;}
  },[project,listReport.value]);
  const count = detail.value?.projects[0]?.days.reduce((n,d)=>n+d.calls,0) ?? 0;
  return <section className="contributions">
    <header><div><h1>用量地图</h1><p>{project ? (projects.find(p=>p.path===project)?.name || project) : '全部项目'} · UTC+8</p></div>
    <div className="row wrap atlas-filters"><select aria-label="项目范围" title={project || "全部项目"} value={project} onChange={e=>{setProject(e.target.value);setOffset(0);}}>
      <option value="">全部项目</option>{projects.map(p=><option key={p.path} value={p.path} title={p.path}>{p.name}</option>)}</select>
      <select aria-label="记录来源" value={source} onChange={e=>{setSource(e.target.value);if(e.target.value!=='live' && !data?.projects.some(p=>p.path===project)) setProject('');setOffset(0);}}>
      <option value="live">本机实时用量</option><option value="workbench">工作台调用台账</option><option value="native">已导入项目日志</option></select>
      <select aria-label="地图指标" value={metric} onChange={e=>setMetric(e.target.value)}>{Object.entries(metricLabels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
      {source!=='live' && !['requests','duration_ms'].includes(metric) && <select aria-label="计量口径" value={basis} onChange={e=>setBasis(e.target.value)}><option value="actual">实测</option><option value="estimated">估算</option></select>}
       <button title="重新读取用量" aria-label="重新读取用量" onClick={()=>setRevision(v=>v+1)}><RefreshCw size={15}/></button>
      {project && source==='native' && <button disabled={collecting} onClick={async()=>{setCollecting(true);try {await act(()=>request('/usage/atlas/collect',{project}));setRevision(v=>v+1);}finally{setCollecting(false);}}}>同步项目日志</button>}</div></header>
    <div className="contrib-card"><div className="row spread"><h2>{year} 年活动</h2><div className="row wrap atlas-year-buttons"><button disabled={year<=1000} onClick={()=>changeYear(year-1)}><ChevronLeft size={14}/>上一年</button><button disabled={year>=9998} onClick={()=>changeYear(year+1)}>下一年<ChevronRight size={14}/></button><button onClick={returnToToday}>回到今天</button></div></div>
      {graph.error ? <p role="alert">{graph.error}</p> : !graph.value ? <p role="status">正在读取用量…</p> : <>
      <div className="activity-overview"><div className="activity-calendar"><div className="calendar-window"><div className="contrib-scroll" ref={calendar}><div className="contrib-grid" style={{"--weeks":Math.ceil((first+dates.length)/7)} as CSSProperties}><div className="weekday-rail"><span className="weekday">一</span><span className="weekday mid">四</span><span className="weekday last">日</span></div>
      {dates.map((date,i)=>{const row=2+(i+first)%7,col=2+Math.floor((i+first)/7),d=days.get(date);
        const bands = d ? visible.flatMap(g=>{
          const band = d.get(g.key);
          return band ? [{g,band}] : [];
        }) : [];
        const label = [date,...(bands.length ? bands.map(({g,band})=>g.model+' · '+describe(band)) :
          [d ? '当前显示的模型无记录' : '无记录'])].join('\n');
        return <span key={date} style={{display:'contents'}}>
        {date.endsWith('-01') && <span className="month" style={{gridRow:1,gridColumn:col}}>{Number(date.slice(5,7))}月</span>}
        <button aria-label={label} title={label} className="band-cell" aria-pressed={date===day} style={{gridRow:row,gridColumn:col,gridTemplateColumns:'repeat('+(bands.length<=4?1:Math.ceil(Math.sqrt(bands.length)))+',minmax(0,1fr))'}} tabIndex={date===day?0:-1} onKeyDown={e=>{const dir=({ArrowLeft:-7,ArrowRight:7,ArrowUp:-1,ArrowDown:1} as Record<string,number>)[e.key];if(dir && dates[i+dir]){e.preventDefault();pick(dates[i+dir]);document.querySelector<HTMLButtonElement>('[data-date="'+dates[i+dir]+'"]')?.focus();}}} data-date={date} onClick={()=>{pick(date);chart.current?.scrollIntoView({behavior:"smooth",block:"nearest"});}}>{bands.map(({g,band})=>{
          const state=!band.measured?'unknown':band.value===0?'zero':'observed';
          return <i key={g.key} data-model={g.model} data-band={state} style={state==='observed'?{backgroundColor:bandColor(g.hue,band.value,maximum)}:undefined}/>;
        })}</button></span>;})}</div></div></div>
      <div className="contrib-key"><span>颜色区分型号或执行标识，亮度表示用量</span><i data-band="empty"/>无记录<i data-band="unknown"/>{estimated?'无估算':'未知'}<i data-band="zero"/>零</div></div>
      {groups.length>0 && <div className="model-scale"><div className="model-scale-heading"><strong title="按宿主记录的型号或执行标识汇总，同一型号跨宿主合计。">模型色带</strong><span>{day} · {metricLabels[metric as keyof typeof metrics]}</span></div>
      {activeModels.map(renderModel)}
      {inactiveModels.length>0 && <details className="atlas-inactive-models"><summary>当日无记录的型号（{inactiveModels.length}）</summary>{inactiveModels.map(renderModel)}</details>}</div>}</div></>}
      {!!graph.value?.errors?.length && <p role="alert">以下来源未完整读取：{graph.value.errors.join('、')}</p>}
      {graph.value?.projects.filter(p=>p.status==='unavailable').map(p=><p key={p.path} role="alert">{p.name} 台账读取失败</p>)}</div>
    {source==='live' && <details className="contrib-card" ref={feePanel}><summary>费用 · 按模型公司 · {billPeriod==='day'?day:year+' 年'}</summary>
      <div className="row atlas-fee-period" role="group" aria-label="费用范围">
        <button aria-pressed={billPeriod==='day'} onClick={()=>setBillPeriod('day')}>当日</button>
        <button aria-pressed={billPeriod==='year'} onClick={()=>setBillPeriod('year')}>全年</button></div>
      {billReport.error ? <p role="alert">{billReport.error}</p> : !billReport.value ? <p role="status">正在读取费用…</p> :
        bills?.length ? <div className="atlas-table"><table><thead><tr><th>模型公司</th><th>宿主记录的费用或积分</th><th>未提供费用的调用 / 调用总数</th></tr></thead>
        <tbody>{bills.map(b=><tr key={b.company}><BillCells bill={b}/></tr>)}</tbody><tfoot><tr><BillCells bill={billTotal(bills)}/></tr></tfoot></table></div> :
        <p>{partial(billReport.value)?'暂未读到费用记录':billPeriod==='day'?'该日无调用':'该年无调用'}</p>}
      {partial(billReport.value) && <p role="status">{partial(billReport.value)}，合计不完整。</p>}</details>}
    <div className="contrib-card" ref={chart}><div className="row spread wrap"><h2>当日分时 · {metricLabels[metric as keyof typeof metrics]}{estimated?'（估算）':''}</h2><input aria-label="查看日期" type="date" value={day} onChange={e=>pick(e.target.value)}/></div>
      {daily && <div className="row wrap atlas-day-summary" aria-live="polite"><strong>{day} · {dayWarning?'已读取':'共'} {number(dailyCalls)} {source==='workbench'?'次工作台调用':'条用量记录'}</strong>
        {source==='live' && <span title="工作台调用来自登记项目的调用台账。本机用量记录来自宿主的请求、回复或用量增量及本地执行，两项可能重叠。">
          工作台调用：{!registered?'未登记台账':ledger.error?'读取失败':!ledger.value?'读取中':number(ledger.value.hours.reduce((n,r)=>n+r.calls,0))+' 次'+(partial(ledger.value)?'（读取不全）':'')}</span>}
        {!project && <span>涉及 {dailyProjects} 个项目</span>}
        {dailyBill && <span>{number(dailyBill.missing)} 次未提供费用</span>}
        {!!dailyBill?.missing && <button onClick={showDailyFees}>看费用缺失</button>}
        {dayWarning && <span>{dayWarning}，合计不完整</span>}</div>}
      {groups.length>0 && <details className="series-settings"><summary>曲线线型</summary>{groups.map(g=><label key={g.key}><i className="series-swatch" style={{background:g.color}}/>{g.model}<select aria-label={g.model+' 线型'} value={g.dash || ''} onChange={e=>updateStyle(g.key,{dash:e.target.value})}><option value="">实线</option><option value="6 3">虚线</option><option value="2 3">点线</option></select></label>)}</details>}
      {source==='live' && <p className="atlas-count-note">同一轮对话可产生多条宿主记录。底层 HTTP 请求及重试次数未单独计量。</p>}
      {hourly.error ? <p role="alert">{hourly.error}</p> : hourly.value ? <HourChart hours={hours} groups={visible} onHour={openHour} estimated={estimated} metricLabel={metricLabels[metric as keyof typeof metrics]}/> : <p role="status">正在读取分时数据…</p>}</div>
    <div className="contrib-card" ref={detailsCard}><div className="row spread"><h2>{period==="month"?month:day}{period==="day" && hour!==null ? " "+String(hour).padStart(2,"0")+":00–"+String(hour).padStart(2,"0")+":59" : ""} · 调用明细</h2>{hour!==null && <button onClick={()=>{setHour(null);setOffset(0);}}>查看全天</button>}<select aria-label="明细范围" value={period} onChange={e=>{setPeriod(e.target.value as typeof period);setOffset(0);setHour(null);}}><option value="day">当天</option><option value="month">整月</option></select></div>
      {!project ? <>{listReport.error ? <p role="alert">{listReport.error}</p> : !listReport.value ? <p role="status">正在读取项目次数…</p> : <>
        <p className="atlas-project-count">共 {number(projectRows.reduce((n,p)=>n+p.calls,0))} 次 · 涉及 {projectRows.filter(p=>p.calls>0).length} 个项目{partial(listReport.value) && ' · 合计不完整'}</p>
        {projectRows.map(p=><button className="project-detail-row" data-state={p.status==='unavailable'?'failed':p.calls?'active':'empty'} key={p.path} title={p.path} data-drill-project={p.path}
          onClick={()=>{focusProject.current="";setProject(p.path);setOffset(0);}}>{p.name}<span>{p.status==='unavailable'?'读取失败':number(p.calls)+' 次'} · 查看明细 ›</span></button>)}</>}</> :
      <><button data-drill-project="" onClick={()=>{focusProject.current=project;setProject('');setOffset(0);}}>返回全部项目（保留 {day}）</button>
      {detail.error ? <p role="alert">{detail.error}</p> : !detail.value ? <p>正在读取…</p> : detail.value.projects[0]?.status==='unavailable' ? <p>台账读取失败</p> : !count ? <p>该时段没有该来源的调用。</p> : <div className="atlas-table"><table><thead><tr>{['时间','宿主 / 型号','输入','输出','结果'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{detail.value.calls.map(c=><tr key={c.id}><td>{new Date(c.recorded_at).toLocaleString('zh-CN',{timeZone:'Asia/Singapore'})}</td><td>{c.host} / {c.model}</td><td>{number(c.input)}</td><td>{number(c.output)}</td><td>{c.outcome || '进行中'}</td></tr>)}</tbody></table></div>}
      {count>50 && <div className="row"><button disabled={!offset} onClick={()=>setOffset(offset-50)}>上一页</button>{offset+1}–{Math.min(offset+50,count)} / {count}<button disabled={offset+50>=count} onClick={()=>setOffset(offset+50)}>下一页</button></div>}</>}</div>
  </section>;
}
