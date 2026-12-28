import { lazy, Suspense, useEffect, useState, useMemo } from 'react'
import { request, readLocal, saveLocal } from '../api/client'
import type { Activity } from '../components/PendingPermissions'
import { useWorkbench } from '../store'
import { defaults, type Pref } from './model'
import Habitat from './Habitat'
import {ClassicPack} from './World'
import './dock.css'
import {resolveOrder,settingsForRooms,type RoomOrder,type RoomPort} from './port'
import type {Snapshot} from './model'
import {makeRoom} from './v6Record'
const Compose=lazy(()=>import('../components/Composer'))

function TaskDraft({order,done}:{order?:RoomOrder;done:()=>void}){
 const {data,upsertRun}=useWorkbench()
 const [manual,setManual]=useState(false)
 const template=useMemo(()=>order?.text?{id:1,text:order.text}:null,[order])
 const exact=useMemo(()=>data&&order&&!manual?resolveOrder(data,order):undefined,
  [data?.pool.entries,data?.hosts,data?.active_project?.path,order,manual])
 if(!data||order&&order.path!==data.active_project?.path)return <p>项目已切换，请回到对应房间重新选择。</p>
 if(order?.model&&!manual&&!exact)return <p>当前没有唯一可派发的 {order.host} · {order.model}{order.effort?` · ${order.effort}`:''} 配置。<button type="button" onClick={()=>setManual(true)}>手动选择执行模型</button></p>
 return <Compose key={data.active_project.path} template={template} preferred={exact} roomTarget={!!exact}
  reviewId="" onCreated={r=>{upsertRun(r);done()}}/>
}
// Keep writes ordered even if the user navigates away and immediately returns.
let saves: Promise<unknown> = Promise.resolve()
type PageProps=Pick<RoomPort,'dock'|'reveal'|'preview'> & {feed:Activity[]; navigate:(n:number)=>void; openChat:()=>void; obscured:boolean}
export default function RoomPage(props: PageProps) {
  const [standard,showStandard]=useState(()=>readLocal('room-standard-art',true))
  const [classic,setClassic]=useState(false)
  const [prefs,setPrefs]=useState<Pref>()
  const {notify,switching,data,runs,connected,refresh,selectProject}=useWorkbench()
  useEffect(()=>{
    if (prefs || switching) return
    const ctrl=new AbortController()
    void saves.then(async()=>{
      if (ctrl.signal.aborted) return
      const {preferences,classic}=await request<{preferences: Partial<Pref>;classic?:boolean}>('/habitat/preferences',undefined,ctrl.signal)
      if (!ctrl.signal.aborted) {setClassic(!!classic); setPrefs({...defaults,...preferences})}
    }).catch(()=>{ if (!ctrl.signal.aborted) setPrefs(defaults) })
    return ()=>ctrl.abort()
  },[!!prefs,switching])
  function update(patch:Partial<Pref>){
    setPrefs(p=>({...p||defaults,...patch}))
    saves=saves.then(()=>request('/habitat/preferences',patch)).catch(()=>{
      notify('房间布置未能保存，本次浏览仍可使用。',true)
    })
  }
  const settings=useMemo(()=>data?settingsForRooms(data):[],[data?.pool,data?.hosts])
  if(!prefs)return <div className="loading-state">正在读取房间布置…</div>
  if(!data)return null
  const port:RoomPort={
    settings,standard,setStandard:v=>{showStandard(v);saveLocal('room-standard-art',v)},
    dock:props.dock,reveal:props.reveal,preview:props.preview,
    current:data.active_project,folders:data.projects||[],revision:data.project_epoch,connected,switching,notify,refresh,
    read:(paths,signal)=>request<Snapshot>('/habitat/snapshot',{paths},signal),
    present:(p,look,index,snap,error)=>makeRoom(p,look,index,snap,connected?props.feed:[],
      connected&&data.active_project.path===p.path?runs:[],error),
    select:path=>selectProject({path}),mount:()=>selectProject({pick_dialog:true}),
    openWorkspace:()=>props.navigate(0),openChat:props.openChat,
    taskEditor:(done,order)=><Suspense fallback={<p>正在读取任务设置…</p>}>
      <TaskDraft key={data.active_project.path} order={order} done={done}/>
    </Suspense>
  }
  return <ClassicPack.Provider value={classic}><Habitat prefs={prefs} update={update} port={port} obscured={props.obscured}/></ClassicPack.Provider>
}