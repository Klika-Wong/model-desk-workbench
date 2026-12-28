import {hostId} from './binding'
import {recordedPair} from './exchange'
import type {Run} from '../types/v6'
import type {Activity} from '../components/PendingPermissions'
import {normalize,actionName,labels,family,faces,type Project,type RoomLook,type Snapshot,type Cabin,type Person,type Worker,type Message} from './model'
import {identify,personLabel} from './persona'
const taskLabel=(s:string)=>/图像|图片|读图|image/i.test(s)?'image':/写入|编辑|(?:编写|写|修改)代码|修改文件|edit|patch/i.test(s)?'code':/复核|审核|复审|review/i.test(s)?'review':/搜索|检索|search/i.test(s)?'search':/读取|看资料|read/i.test(s)?'read':'work'
const clip=(text:string,n=62)=>text.length>n?text.slice(0,n-1)+'…':text
export function makeRoom(p:Project,look:RoomLook,index:number,snap:Snapshot|undefined,feed:Activity[],runs:Run[],error:string):Cabin{
 const path=normalize(p.path)
 const room=snap?.rooms.find(r=>normalize(r.path)===path)
 const list:Worker[]=[...(room?.agents||[])]
 const messages:Message[]=[]
 const other=new Map<string,Set<string>>()
 function observe(model:string,project:string){
  const id=model.toLowerCase(),paths=other.get(id)||new Set<string>()
  paths.add(project);other.set(id,paths)
 }
 for(const r of snap?.rooms||[])if(r!==room){
  for(const a of r.agents)if(a.phase==='busy')observe(a.model,normalize(r.path))
 }
 const live=feed.filter(a=>{
  if(a.kind==='terminal'||a.kind==='setup'||(!a.model&&!a.host))return false
  const source=normalize(a.project)
  if(source===path)return true
  if(!a.ended)observe(a.model||a.host,source)
  return false
 })
 // One native row may overlap one live event. Never collapse two concurrent
 // turns just because their display names and task titles are identical.
 const matched=new Set<number>()
 const seenTurns=new Set<string>()
 for(const a of live){
  if(seenTurns.has(a.turn))continue
  seenTurns.add(a.turn)
  const step=a.steps?.at(-1)
  const action=a.ended?'idle':a.waiting?'waiting':a.kind==='review'?'review':taskLabel(step?.label||'')
  const effort=(a as Activity&{effort?:string}).effort
  const w:Worker={...(effort?{effort}:{}),key:'live-'+a.turn,model:a.model||a.host,host:a.host,phase:a.ended?'idle':'busy',label:labels[action],action,stamp:a.ended||a.started,task:a.task_title||''}
  const duplicate=room?.agents.findIndex((x,i)=>!matched.has(i)&&x.phase===w.phase&&(x.task||'')===w.task&&
   ((hostId(x.host)===hostId(w.host)&&x.model===w.model)||(a.kind==='review'&&x.model==='复审型号待确认')))??-1
  if(duplicate<0)list.push(w)
  else{
   matched.add(duplicate)
   if(!a.ended)list[duplicate]={...list[duplicate],...w,key:list[duplicate].key}
  }
 }
 const verdicts=room?.reviews||[]
 const covered=new Set<number>()
 for(const r of runs.slice(0,12)){
  for(const st of (r.stages||[])){
   const at=new Date(r.updated_at).getTime()/1000
   const who=st.applied_config?.model||st.model||st.host||'项目'
   if(st.state==='rejected'&&!verdicts.some(v=>v.state==='rejected'&&v.title===st.title)){
    messages.push({time:at,who:st.review?.reviewer_model||st.review?.reviewer_host||'复核人未记录',body:'退回 · '+st.title+' · '+who,reason:st.verdict_notes||st.review?.summary||'未记录原因',returned:true})
   }
   if(['accepted','completed','failed'].includes(st.state))messages.push({time:at,who,body:(st.state==='failed'?'未通过 · ':'完成 · ')+st.title})
   const age=Date.now()/1000-at
   if(['running','reviewing','executing'].includes(st.state)&&age>=-10&&age<180){
    // A reviewing stage's applied_config identifies its author, not its reviewer.
    const review=st.state==='reviewing'
    const i=list.findIndex((w,i)=>!covered.has(i)&&w.phase==='busy'&&(!w.task||w.task===st.title)&&
      (review?(w.action==='review'||w.model==='复审型号待确认'):w.model===who&&hostId(w.host)===hostId(st.applied_config?.host||st.host||w.host)))
    if(i>=0){
     covered.add(i)
     const applied=st.applied_config
     if(!review&&applied?.effort&&!list[i].effort&&hostId(applied.host)===hostId(list[i].host)&&list.filter(w=>w.phase==='busy'&&w.model===who&&hostId(w.host)===hostId(applied.host)&&(!w.task||w.task===st.title)).length===1)list[i]={...list[i],effort:applied.effort}
    }
    else{
     covered.add(list.length)
     list.push({key:r.run_id+':'+st.stage_id,model:review?'复审型号待确认':who,host:review?'工作台':st.applied_config?.host||st.host,effort:review?undefined:st.applied_config?.effort,
      stamp:at,action:review?'review':'work',label:review?'复核':'处理中',phase:'busy',task:st.title})
    }
   }
  }
 }
 for(const v of verdicts)if(v.state==='rejected'||v.state==='blocked'||v.state==='failed'||v.state==='submitted')
  messages.push({time:v.at,who:v.state==='rejected'?v.reviewer||'复核人未记录':v.model,body:(v.state==='rejected'?'退回 · ':v.state==='blocked'?'阻塞 · ':v.state==='failed'?'失败 · ':'待验收 · ')+v.title+(v.state==='rejected'?' · '+v.model:''),reason:v.reason||(v.state==='rejected'?'未记录原因':''),returned:v.state==='rejected'})
 for(const a of room?.activities||[])messages.push({time:a.at,who:a.reviewer||a.model||a.host,body:a.action+' · '+a.title})
 const rank=(a:Worker)=>a.phase==='busy'?0:a.phase==='idle'?1:2
 // Seat assignments remain constant when only timestamps change.
 const sessions=identify(list,path,other).sort((a,b)=>rank(a)-rank(b)||(a.phase==='busy'?
  Number(b.action==='waiting')-Number(a.action==='waiting')||Number(!!a.child)-Number(!!b.child)||a.key.localeCompare(b.key):b.stamp-a.stamp))
 for(const a of sessions){
  const who=personLabel(a)
  if(a.phase==='busy')messages.push({time:a.stamp,who,actor:a.key,body:actionName(a)+(a.task?' · '+clip(a.task):'')})
  for(const e of a.trail||a.items||[]){
   if(!labels[e.kind]||['command','tool'].includes(e.kind))continue
   messages.push({time:e.at,who,actor:a.key,body:(e.failed?'未完成 · ':'')+(e.text||labels[e.kind])+(e.target?' · '+clip(e.target):'')})
  }
 }
 const busy=sessions.filter(w=>w.phase==='busy').length
 const sleeping=sessions.filter(w=>w.phase==='idle')
 const issue=error||(!snap?'同步中':room?.issue||'')
 const unknown=list.some(w=>w.phase==='unknown')
 const persons=busy?sessions.slice(0,Math.min(2,busy)):sleeping.slice(0,1)
 const skin=(look.decor??index)%4
 const people:Person[]=persons.map((w,j)=>({...w,face:(!j&&look.actor)||family(w.model)||faces[(skin+j)%4],seat:j?'右座':'左座'}))
 if(!people.length&&!unknown&&!error&&snap){
  // This mascot has no model, session, activity or ability to execute tasks.
  people.push({key:'resident',model:'房间伙伴',host:'',face:look.actor||faces[skin],seat:'窗边',stamp:0,action:'idle',phase:'idle',label:'休息'})
 }
 const status=busy?busy+' 位工作中':unknown?'待确认':issue||(!list.length?'暂无任务':'休息中')
 const seen=new Set<string>(),compact:Message[]=[]
 let returned=0
 for(const m of messages.sort((a,b)=>b.time-a.time)){
  const key=JSON.stringify([m.time,m.who,m.body,m.actor,m.reason])
  if(seen.has(key))continue
  seen.add(key)
  if(m.returned)returned++
  if(compact.length<60)compact.push(m)
 }
 const cue=issue?undefined:recordedPair(people,sessions,room,Date.now()/1000)
 return {cue,title:look.name||p.name,project:p,look,skin,people,messages:compact,sessions,busy,returned,status,issue}
}