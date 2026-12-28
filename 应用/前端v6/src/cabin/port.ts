import type {ReactNode} from 'react'
import type {Bootstrap} from '../types/v6'
import {hostId} from './binding'
import {normalize,type Project,type Snapshot,type Cabin,type RoomLook} from './model'

// The scene only sees registered folders, public events and host actions.
// No directory enumeration, project names, model connections or task execution here.
export {settingsForRooms,readBinding} from './binding'
export {rigFor,registration} from './rig'
export type RoomOrder={path:string;host:string;model:string;effort?:string;text:string}
// Fail closed on stale capabilities and duplicate host aliases. Never map an
// illustration or a family nickname to an execution target.
export function resolveOrder(data:Pick<Bootstrap,'pool'|'hosts'|'active_project'>,order:RoomOrder){
 if(!order.model||!order.host||order.path!==data.active_project?.path)return
 const rows=data.pool.entries.filter(row=>row.enabled&&row.dispatch_allowed&&row.host_installed!==false&&
    data.hosts[row.host]?.installed!==false&&[row.host,data.hosts[row.host]?.label||''].some(h=>h&&hostId(h)===hostId(order.host))&&
    row.model.toLowerCase()===order.model.toLowerCase())
 if(rows.length!==1)return
 const row=rows[0],hostLevels=data.hosts[row.host]?.efforts
 const levels=row.efforts?.length?row.efforts:hostLevels?.length?hostLevels:[row.default_effort||'default']
 if(order.effort&&!levels.includes(order.effort))return
 return {...row,default_effort:order.effort||row.default_effort}
}
export interface RoomPort {
 settings?:import('./binding').ModelSetting[]
 standard?:boolean
 setStandard?:(value:boolean)=>void
 dock?:HTMLElement|null
 reveal?:()=>void
 preview?:(path:string)=>void
 folders:Project[]
 current:Project
 revision:string|number
 connected:boolean
 switching:boolean
 read:(paths:string[],signal:AbortSignal)=>Promise<Snapshot>
 present:(p:Project,look:RoomLook,index:number,frame:Snapshot|undefined,error:string)=>Cabin
 select:(path:string)=>Promise<boolean>
 mount:()=>Promise<boolean>
 openWorkspace:()=>void
 openChat:()=>void
 refresh:()=>void
 notify:(message:string,error?:boolean)=>void
 taskEditor:(done:()=>void,order?:RoomOrder)=>ReactNode
}
export type FolderEntry={project:Project;lineage:Project[];descendants:number}
export function hierarchy(input:Project[]):FolderEntry[]{
 const byPath=new Map<string,Project>()
 for(const p of input)if(p.available!==false&&p.path)byPath.set(normalize(p.path),p)
 const base=(p:Project)=>{
  const declared=p.parent_path&&byPath.get(normalize(p.parent_path))
  if(declared&&declared!==p)return declared
  let path=normalize(p.path)
  while(path.length>1){
   const k=path.lastIndexOf('/')
   if(k<0)break
   path=path.slice(0,k)||'/'
   const parent=byPath.get(path)
   if(parent)return parent
  }
 }
 const entries=Array.from(byPath.values(),project=>({project,lineage:[] as Project[],descendants:0}))
 const index=new Map(entries.map(row=>[row.project,row]))
 for(const row of entries){
  let p=base(row.project)
  const seen=new Set([row.project])
  while(p&&!seen.has(p)){seen.add(p);row.lineage.unshift(p);p=base(p)}
  if(p)row.lineage=[]
  for(const ancestor of row.lineage)index.get(ancestor)!.descendants++
 }
 // Keep the registration order within a branch, and group siblings even if the host returns a flat list.
 const order=new Map(entries.map((row,i)=>[row.project,i]))
 return entries.sort((a,b)=>{
  const x=[...a.lineage,a.project],y=[...b.lineage,b.project]
  for(let i=0;i<Math.min(x.length,y.length);i++)if(x[i]!==y[i])return order.get(x[i])!-order.get(y[i])!
  return x.length-y.length
 })
}
export function branch(rows:FolderEntry[],path:string){
 if(!path||!rows.some(r=>r.project.path===path))return rows
 return rows.filter(r=>r.project.path===path||r.lineage.some(p=>p.path===path))
}