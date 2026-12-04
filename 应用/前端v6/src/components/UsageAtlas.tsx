import { lazy, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { number, request, readLocal, saveLocal } from '../api/client';
import { useWorkbench } from '../store';

const HourChart = lazy(() => import('./PoolMetering').then(m => ({default:m.HourChart})));
import { activityByDay, bandColor, modelHue, type ActivityReading as Reading, type Band } from './modelActivity';
type Project = { path:string; name:string; status:string; days:Reading[] };
type Graph = { model_slots?:Record<string,number>; projects:Project[]; hours:(Reading & {hour:number;project:string})[] };
type Call = { id:string; recorded_at:string; host:string; model:string; outcome:string|null; input:number|null; output:number|null };
type Detail = { calls:Call[]; projects:{status:string; days:{calls:number}[]}[] };
const metrics = {requests:'调用次数', input_tokens:'输入 Token',output_tokens:'输出 Token',reasoning_tokens:'推理 Token',cache_read_tokens:'缓存读取 Token',duration_ms:'耗时（毫秒）'};

const today = () => new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Singapore'}).format(new Date());
const keyOf = (r:Reading) => r.model || '未标注型号';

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

export default function UsageAtlas() {
  const { data,act } = useWorkbench();
  const [day,setDay] = useState(today), [project,setProject] = useState(''), [source,setSource] = useState('workbench');
  const [metric,setMetric] = useState('requests'), [revision,setRevision] = useState(0), [offset,setOffset] = useState(0);
  const [hidden,setHidden] = useState<string[]>([]), [collecting,setCollecting] = useState(false);
  const chart = useRef<HTMLDivElement>(null);
  const calendar = useRef<HTMLDivElement>(null);
  const [period,setPeriod] = useState<'day'|'month'>('day');
  const [basis,setBasis] = useState('actual');
  const quality = ['requests','duration_ms'].includes(metric) ? 'actual' : basis;
  const estimated = quality==='estimated';
  const [hour,setHour] = useState<number|null>(null);
  const [styles,setStyles] = useState(()=>readLocal<Record<string,{dash?:string}>>('usage-series-style',{}));
  const detailsCard = useRef<HTMLDivElement>(null);
  const month = day.slice(0,7), year = Number(day.slice(0,4));
  const params = new URLSearchParams({month,source,day});
  if (project) params.set('project',project);
  const annual = new URLSearchParams({month:year+'-01',source,view:'contributions',metric,quality});
  if (project) annual.set('project',project);
  const graph = useReport<Graph>('/usage/atlas?'+annual,revision);
  const hourly = useReport<Graph>('/usage/atlas?'+params+'&view=hours&metric='+metric+'&quality='+quality,revision);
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
  function describe(band?:Band) {
    if (!band) return '无记录';
    if (!band.measured) return estimated?'无估算':'未知';
    return number(band.value)+(band.measured<band.calls?'（部分记录）':'');
  }
  function toggleModel(key:string) {
    setHidden(old=>old.includes(key)?old.filter(item=>item!==key):visible.length>1?[...old,key]:old);
  }
  const start = Date.UTC(year,0,1), first = (new Date(start).getUTCDay()+6)%7;
  const dates = Array.from({length:(Date.UTC(year+1,0,1)-start)/86400000},(_,i)=>new Date(start+i*86400000).toISOString().slice(0,10));
  const hours = (hourly.value?.hours || []).filter(r=>!hidden.includes(keyOf(r))).map(r=>({...r,key:keyOf(r),agent:r.host,quality:r.measured?'actual':'unknown'}));
  function pick(date:string) { if (/^\d{4}-\d\d-\d\d$/.test(date)) {setDay(date);setOffset(0);setHour(null);} }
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
    function reveal() {
      if (!scroll) return;
      const cell=scroll.querySelector<HTMLElement>('[aria-pressed=true]');
      if (!cell) return;
      const bounds=scroll.getBoundingClientRect(), selected=cell.getBoundingClientRect();
      if(selected.right>bounds.right) scroll.scrollLeft+=selected.right-bounds.right+3;
      else if(selected.left<bounds.left) scroll.scrollLeft-=bounds.left-selected.left+3;
    }
    reveal();
    const resize=new ResizeObserver(reveal);
    resize.observe(scroll);
    return ()=>resize.disconnect();
  },[graph.value,day,visible.length]);
  const count = detail.value?.projects[0]?.days.reduce((n,d)=>n+d.calls,0) ?? 0;
  return <section className="contributions">
    <header><div><h1>用量地图</h1><p>{project ? data?.projects.find(p=>p.path===project)?.name : '全部项目'} · UTC+8</p></div>
    <div className="row wrap"><select aria-label="项目范围" value={project} onChange={e=>{setProject(e.target.value);setOffset(0);}}>
      <option value="">全部项目</option>{data?.projects.map(p=><option key={p.path} value={p.path}>{p.name}</option>)}</select>
      <select aria-label="记录来源" value={source} onChange={e=>{setSource(e.target.value);setOffset(0);}}>
      <option value="workbench">工作台调用</option><option value="native">原生日志</option></select>
      <select aria-label="地图指标" value={metric} onChange={e=>setMetric(e.target.value)}>{Object.entries(metrics).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
      {!['requests','duration_ms'].includes(metric) && <select aria-label="计量口径" value={basis} onChange={e=>setBasis(e.target.value)}><option value="actual">实测</option><option value="estimated">估算</option></select>}
       <button title="重读台账" onClick={()=>setRevision(v=>v+1)}><RefreshCw size={15}/></button>
      {project && source==='native' && <button disabled={collecting} onClick={async()=>{setCollecting(true);try {await act(()=>request('/usage/atlas/collect',{project}));setRevision(v=>v+1);}finally{setCollecting(false);}}}>同步项目日志</button>}</div></header>
    <div className="contrib-card"><div className="row spread"><h2>{year} 年活动</h2><div className="row"><button aria-label="上一年" onClick={()=>pick((year-1)+'-01-01')}><ChevronLeft size={14}/></button><button onClick={()=>pick(today())}>今天</button><button aria-label="下一年" onClick={()=>pick((year+1)+'-01-01')}><ChevronRight size={14}/></button></div></div>
      {graph.error ? <p role="alert">{graph.error}</p> : !graph.value ? <p role="status">正在读取用量…</p> : <>
      <div className="activity-overview"><div className="activity-calendar"><div className="contrib-scroll" ref={calendar}><div className="contrib-grid" style={{"--lane-space":Math.max(11,Math.ceil(visible.length*1.4))+"px"} as CSSProperties}><span className="weekday">一</span><span className="weekday mid">四</span><span className="weekday last">日</span>
      {dates.map((date,i)=>{const row=2+(i+first)%7,col=2+Math.floor((i+first)/7),d=days.get(date);
        const label=[date,...(d ? visible.map(g=>g.model+' · '+describe(d.get(g.key))) : ['无记录'])].join('\n');
        return <span key={date} style={{display:'contents'}}>
        {date.endsWith('-01') && <span className="month" style={{gridRow:1,gridColumn:col}}>{Number(date.slice(5,7))}月</span>}
        <button aria-label={label} title={label} className="band-cell" aria-pressed={date===day} style={{gridRow:row,gridColumn:col}} tabIndex={date===day?0:-1} onKeyDown={e=>{const dir=({ArrowLeft:-7,ArrowRight:7,ArrowUp:-1,ArrowDown:1} as Record<string,number>)[e.key];if(dir && dates[i+dir]){e.preventDefault();pick(dates[i+dir]);document.querySelector<HTMLButtonElement>('[data-date="'+dates[i+dir]+'"]')?.focus();}}} data-date={date} onClick={()=>{pick(date);chart.current?.scrollIntoView({behavior:"smooth",block:"nearest"});}}>{d && visible.map(g=>{
          const band=d.get(g.key);
          const state=!band?'empty':!band.measured?'unknown':band.value===0?'zero':'observed';
          return <i key={g.key} data-model={g.model} data-band={state} style={state==='observed'?{backgroundColor:bandColor(g.hue,band!.value,maximum)}:undefined}/>;
        })}</button></span>;})}</div></div>
      <div className="contrib-key"><span>用量越高，色带越亮</span><i data-band="empty"/>无记录<i data-band="unknown"/>{estimated?'无估算':'未知'}<i data-band="zero"/>零</div></div>
      {groups.length>0 && <div className="model-scale"><div className="model-scale-heading"><strong>模型色带</strong><span>{day} · {metrics[metric as keyof typeof metrics]}</span></div>
      {groups.map(g=>{ const band=days.get(day)?.get(g.key);
        return <button key={g.key} title={'显示或隐藏 '+g.model} aria-pressed={!hidden.includes(g.key)} onClick={()=>toggleModel(g.key)}>
          <i style={{background:g.color}}/><span>{g.model}</span>
          <span className="model-meter"><i style={{width:band?.value?Math.max(2,100*band.value/maximum)+'%':'0%',background:bandColor(g.hue,band?.value||0,maximum)}}/></span><b>{describe(band)}</b>
        </button>;
      })}</div>}</div></>}
      {graph.value?.projects.filter(p=>p.status==='unavailable').map(p=><p key={p.path} role="alert">{p.name} 台账读取失败</p>)}</div>
    <div className="contrib-card" ref={chart}><div className="row spread wrap"><h2>当日分时 · {metrics[metric as keyof typeof metrics]}{estimated?'（估算）':''}</h2><input aria-label="查看日期" type="date" value={day} onChange={e=>pick(e.target.value)}/></div>
      {groups.length>0 && <details className="series-settings"><summary>曲线线型</summary>{groups.map(g=><label key={g.key}><i className="series-swatch" style={{background:g.color}}/>{g.model}<select aria-label={g.model+' 线型'} value={g.dash || ''} onChange={e=>updateStyle(g.key,{dash:e.target.value})}><option value="">实线</option><option value="6 3">虚线</option><option value="2 3">点线</option></select></label>)}</details>}
      {hourly.error ? <p role="alert">{hourly.error}</p> : hourly.value ? <HourChart hours={hours} groups={visible} onHour={openHour} estimated={estimated}/> : <p role="status">正在读取分时数据…</p>}</div>
    <div className="contrib-card" ref={detailsCard}><div className="row spread"><h2>{project && period==="month"?month:day}{period==="day" && hour!==null ? " "+String(hour).padStart(2,"0")+":00–"+String(hour).padStart(2,"0")+":59" : ""} · 调用明细</h2>{hour!==null && <button onClick={()=>{setHour(null);setOffset(0);}}>查看全天</button>}{project && <select aria-label="明细范围" value={period} onChange={e=>{setPeriod(e.target.value as typeof period);setOffset(0);setHour(null);}}><option value="day">当天</option><option value="month">整月</option></select>}</div>
      {!project ? graph.value?.projects.map(p=><button className="project-detail-row" key={p.path} onClick={()=>{setProject(p.path);setOffset(0);}}>{p.name}<span>{p.status==='unavailable'?'未知':number((hour===null ? p.days.filter(r=>r.day===day) : (hourly.value?.hours || []).filter(r=>r.hour===hour && r.project===p.path)).reduce((n,r)=>n+r.calls,0))+' 次'} ›</span></button>) :
      <><button onClick={()=>{setProject('');setOffset(0);}}>返回全部项目</button>
      {detail.error ? <p role="alert">{detail.error}</p> : !detail.value ? <p>正在读取…</p> : detail.value.projects[0]?.status==='unavailable' ? <p>台账读取失败</p> : !count ? <p>该时段没有该来源的调用。</p> : <div className="atlas-table"><table><thead><tr>{['时间','宿主 / 型号','输入','输出','结果'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{detail.value.calls.map(c=><tr key={c.id}><td>{new Date(c.recorded_at).toLocaleString('zh-CN',{timeZone:'Asia/Singapore'})}</td><td>{c.host} / {c.model}</td><td>{number(c.input)}</td><td>{number(c.output)}</td><td>{c.outcome || '进行中'}</td></tr>)}</tbody></table></div>}
      {count>50 && <div className="row"><button disabled={!offset} onClick={()=>setOffset(offset-50)}>上一页</button>{offset+1}–{Math.min(offset+50,count)} / {count}<button disabled={offset+50>=count} onClick={()=>setOffset(offset+50)}>下一页</button></div>}</>}</div>
  </section>;
}
