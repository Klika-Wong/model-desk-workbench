import type {Bootstrap} from '../types/v6'
import {family} from './persona'
import {rig,rigFor} from './rig'
import type {Worker} from './model'

// A read-only projection of settings, never the pool row or credentials.
export type ModelSetting={host:string;hostLabel:string;model:string;defaultEffort:string;efforts:string[]}
export function settingsForRooms(data:Pick<Bootstrap,'hosts'|'pool'>):ModelSetting[]{
 return (data.pool?.entries||[]).filter(e=>e.enabled&&!!e.model).map(e=>{
  const host=data.hosts?.[e.host]
  const levels=e.efforts?.length?e.efforts:host?.efforts
  return {host:e.host,hostLabel:host?.label||e.host,model:e.model,defaultEffort:e.default_effort||'',
   efforts:[...new Set(levels?.length?levels:e.default_effort?[e.default_effort]:[])]}
 })
}
const norm=(s:string)=>s.trim().toLowerCase()
export const hostId=(s:string)=>norm(s)==='claude code'?'claude':norm(s)
export function readBinding(w:Pick<Worker,'host'|'model'|'effort'|'levels'|'window'|'modalities'>,
 settings:ModelSetting[]=[],override='',standard=true){
 const host=hostId(w.host)
 const rows=settings.filter(s=>(hostId(s.host)===host||hostId(s.hostLabel)===host)&&norm(s.model)===norm(w.model))
 const exact=rows.length===1?rows[0]:undefined
 const auto=family(w.model),face=override||auto||''
 const role=rigFor(face)
 const current=w.effort?.trim()||null
 return {model:w.model,host:w.host,effort:current,defaultEffort:exact?.defaultEffort||null,
  efforts:w.levels?.length?[...w.levels]:exact?.efforts.slice()||[],
  match:rows.length>1?'ambiguous':exact?'exact':'none',
  contextWindow:w.window||null,inputs:w.modalities?.slice()||[],
  face,source:override?'custom':auto?'model':'unmatched',
  role:role?.name||null,sheet:role?.body[standard?'standard':'compact']||null,
  frames:standard&&role?role.poses:null,grid:rig.grid,scene:rig.scene}
}
export function effortLabel(x:ReturnType<typeof readBinding>){
 return x.effort|| (x.defaultEffort?'默认 '+x.defaultEffort:'档位未记录')
}