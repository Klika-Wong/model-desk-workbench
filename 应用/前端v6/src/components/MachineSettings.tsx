import { applyResourcePolicy } from '../resourcePolicy';
import { pollWhileVisible } from '../pollWhileVisible';
import { uiError, uiText } from '../i18n';
import { useEffect, useRef, useState } from 'react';
import { Cpu, MemoryStick } from 'lucide-react';
import { request } from '../api/client';

import NetworkReadings, {Trace,type Reading} from './NetworkReadings';
import ResourcePanel, {type WorkbenchResources} from './ResourcePanel';
type Sample = Reading & {workbench?: WorkbenchResources};
type Harness={enabled:boolean;installed:boolean;running:boolean};
export function MachineSettings() {
  const [sample,setSample]=useState<Sample>(),[harness,setHarness]=useState<Harness>(),[busy,setBusy]=useState(false);
  const [history,setHistory]=useState<Reading[]>([]);
  const cacheRevision=useRef(0);
  const [error,setError]=useState(''),[hError,setHError]=useState('');
  useEffect(()=>{
    const ctrl=new AbortController();
    void request<Harness>('/machine/harness',undefined,ctrl.signal)
      .then(value=>{if(!ctrl.signal.aborted)setHarness(value);})
      .catch(e=>{if(!ctrl.signal.aborted)setHError(String(e));});
    const stop = pollWhileVisible(async signal => {
      try {
        const revision=cacheRevision.current;
        const value = await request<Sample>('/machine/resources',undefined,signal);
        if (!signal.aborted) {
          const {workbench, ...reading} = value;
          if (workbench) applyResourcePolicy(workbench);
          // A read started before manual reclamation can arrive after its receipt.
          const stale=revision!==cacheRevision.current;
          setSample(old=>stale && old?.workbench && workbench
            ? {...reading,workbench:{...workbench,cache:old.workbench.cache}} : value);
          setHistory(old=>[...old.slice(-39),reading]);
          setError('');
        }
        return Math.max(3000,value.workbench?.sample_interval_ms??3000);
      } catch (e) {
        if (!signal.aborted) { setError((e as Error).message); setSample(undefined); }
      }
      return 3000;
    }, e=>setError(e.message),3000);
    return () => {ctrl.abort(); stop();};
  },[]);
  async function harnessAction(enabled?:boolean) {
    setBusy(true);
    try {setHarness(await request<Harness>('/machine/harness',enabled===undefined?undefined:{enabled}));setHError('');}
    catch(e){setHError(String((e as Error).message));}finally{setBusy(false);}
  }
  const ram=sample?.memory_total && sample.memory_used!=null ? Math.round(sample.memory_used*100/sample.memory_total):null;
  const gb=(value:number)=>(value/1073741824).toFixed(1);
  return <section className="machine-panel">
    <header className="machine-sampling"><h2>{uiText("本机运行")}</h2>
      <p>{uiText("打开本页时自动采样")} · {Math.max(3000,sample?.workbench?.sample_interval_ms??3000)/1000} s</p>
    </header>
    <div className="machine-grid"><section><h3><Cpu size={17}/>CPU</h3><strong>{sample?.cpu_percent==null?uiText('采样中'):sample.cpu_percent+'%'}</strong>
    {sample?.cpu_percent!=null && <meter aria-label={uiText("整机 CPU 使用率")} min={0} max={100} value={sample.cpu_percent}/>}<Trace label="CPU" ceiling={100} values={history.map(s=>s.cpu_percent)}/></section>
    <section><h3><MemoryStick size={17}/>{uiText("物理内存")}</h3><strong>{ram==null?uiText('等待采样'):ram+'%'}</strong>
    {ram!=null && sample?.memory_total && <><meter aria-label={uiText("整机物理内存使用率")} min={0} max={100} value={ram}/><small>{gb(sample.memory_used!)} / {gb(sample.memory_total)} GiB</small></>}<Trace label={uiText("物理内存")} ceiling={100} values={history.map(s=>s.memory_total && s.memory_used!=null?s.memory_used*100/s.memory_total:null)}/></section></div>
    {error && <p role="alert">{uiError(error)}</p>}
    <ResourcePanel resources={sample?.workbench} onCache={cache=>{
      cacheRevision.current++;
      setSample(old=>old?.workbench && old.workbench.cache.reclaimed<=cache.reclaimed
        ? {...old,workbench:{...old.workbench,cache}} : old);
    }}/>
    <section className="machine-detail"><h3>DeepSeek Harness</h3><p>{!harness?uiText('正在检测安装与进程…'):!harness.installed?uiText('未检测到安装'):harness.running?uiText('运行中'):uiText('已安装 · 未运行')}</p>
    <label><input type="checkbox" role="switch" checked={harness?.enabled ?? false} disabled={!harness?.installed||busy} onChange={e=>void harnessAction(e.target.checked)}/>{uiText(" 随工作台启动")}</label>
    <button disabled={busy} onClick={()=>void harnessAction()}>{uiText("刷新进程状态")}</button>{hError && <p role="alert">{uiError(hError)}</p>}</section>
    <NetworkReadings history={history}/>
  </section>;
}
