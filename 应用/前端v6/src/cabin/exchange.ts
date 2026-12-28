import type {RawRoom,Worker} from './model'
export type Social='signature'|'greet'|'toast'|'readTogether'
export type WorkCue={kind:'assist'|'returned'|'approved';source:number;id:string}
export type SceneKind=Social|WorkCue['kind']
export const captions:Record<SceneKind,string>={
 signature:'碰面',greet:'打招呼',toast:'一起喝茶',readTogether:'一起看书',assist:'协作中',returned:'已退回',approved:'验收通过'
}

// A title or two people sitting together is never evidence of a handoff.
// Only a real parent edge or a fresh named decision can trigger work animation.
export function recordedPair(visible:Worker[],sessions:Worker[],room:RawRoom|undefined,now:number):WorkCue|undefined{
 if(!room||room.issue||visible.length!==2||visible.some(w=>w.phase!=='busy'||w.action==='waiting'))return
 const recent=(at:number)=>Number.isFinite(at)&&at>=now-30&&at<=now+3
 const name=(s:string)=>(s||'').trim().toLowerCase()
 function unique(model:string){
  const m=name(model)
  if(!m||/未记录|未知|待确认/.test(m))return -1
  if(sessions.filter(w=>w.phase==='busy'&&name(w.model)===m).length!==1)return -1
  return visible.findIndex(w=>name(w.model)===m)
 }
 let latest=0,cue:WorkCue|undefined
 function decision(kind:'returned'|'approved',v:{at:number;model:string;reviewer?:string;title:string}){
  if(!recent(v.at)||v.at<=latest||!v.reviewer||!v.title)return
  const source=unique(v.reviewer),author=unique(v.model)
  if(source<0||author<0||source===author||visible[author].task!==v.title)return
  if(visible[source].task&&visible[source].task!==v.title)return
  latest=v.at
  cue={kind,source,id:kind+'-'+v.at}
 }
 for(const v of room.reviews||[])if(v.state==='rejected')decision('returned',v)
 for(const v of room.activities||[])if(v.action==='验收通过')decision('approved',v)
 if(cue)return cue
 for(const [index,w] of visible.entries()){
  // A merged live turn carries its start time. Use the native edge's own
  // observation clock, even when a long-running turn started much earlier.
  const edge=room.agents?.find(row=>row.key===w.key)
  if(w.child&&w.parent&&w.parent===visible[1-index].key&&w.key!==w.parent&&
    (!edge||edge.child&&edge.parent===w.parent&&edge.phase==='busy')&&recent((edge||w).stamp))
    return {kind:'assist',source:1-index,id:'assist'}
 }
}
export function invitation(tea:boolean,turn:number):Social{
 return (Number(tea)+turn)%2?'toast':'readTogether'
}