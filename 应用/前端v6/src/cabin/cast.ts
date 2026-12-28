import {faces} from './persona'
import {registration,rigFor} from './rig'

export type Specialty={invite:string;reply:'nod'|'wave'|'look'|'stretch'|'jump';tint:string}
export const specialties:Record<string,Specialty>={
 chatgpt:{invite:'点亮龙晶',reply:'nod',tint:'#b4efef'},
 claude:{invite:'交换花签',reply:'wave',tint:'#ffbc99'},
 deepseek:{invite:'一起浇花',reply:'nod',tint:'#93e4ff'},
 gemini:{invite:'一起观星',reply:'look',tint:'#cab7ff'},
 grok:{invite:'放飞蝴蝶',reply:'jump',tint:'#ffb477'},
 qwen:{invite:'共赏扇画',reply:'nod',tint:'#a3cdff'},
 glm:{invite:'对弈一局',reply:'nod',tint:'#f5eaca'},
 kimi:{invite:'点亮月灯',reply:'look',tint:'#ded8ff'},
 doubao:{invite:'演一出偶戏',reply:'jump',tint:'#ffc8e4'},
 ernie:{invite:'一起题字',reply:'nod',tint:'#b0dbe6'},
 minimax:{invite:'分享披萨',reply:'stretch',tint:'#ffc478'},
 hunyuan:{invite:'一起放风筝',reply:'wave',tint:'#ff9483'},
 metamuse:{invite:'展示速写',reply:'look',tint:'#ffe1bb'},
 mimo:{invite:'启动发条兔',reply:'jump',tint:'#ffc286'},
 mistral:{invite:'让风车转起来',reply:'wave',tint:'#ffad72'}
}
export const jobNames={special:'招牌互动',image:'读图',code:'写代码',review:'复核',returned:'退回'}
export type Cel=keyof typeof jobNames
export const plateKind=(action:string)=>action==='edit'?'code':action
export function celURL(face:string,cel:Cel){
 if(!faces.includes(face)||!Object.hasOwn(jobNames,cel))return ''
 const role=rigFor(face)
 return role?'./cabin/'+role.poses[cel].url:''
}
export function duty(pose:string,state?:string):Cel|undefined{
 if((pose==='photo'||pose==='typing')&&state==='image')return 'image'
 if(pose==='typing'&&(state==='edit'||state==='code'))return 'code'
 if((pose==='inspect'||pose==='typing')&&state==='review')return 'review'
 if(pose==='return'&&state==='returned')return 'returned'
}
type OnStage={el:HTMLElement;pose:string;dutyArt?:HTMLImageElement;detail?:HTMLElement
 art?:HTMLElement;pendingSheet?:HTMLImageElement;readyTimer?:number}
function useSheet(u:OnStage){
 const art=u.art,url=art?.dataset?.sheet
 if(art&&url&&art.dataset.bound!==url){
  art.style.backgroundSize=''
  art.style.backgroundImage='url("'+url+'")'
  art.dataset.bound=url
 }
 if(u.el.dataset.direct)delete u.el.dataset.direct
}
function cancelSheet(u:OnStage){
 if(u.readyTimer!==undefined){clearTimeout(u.readyTimer);u.readyTimer=undefined}
 if(u.pendingSheet){u.pendingSheet.onload=u.pendingSheet.onerror=null;u.pendingSheet=undefined}
}
export function clearDuty(u:OnStage){
 cancelSheet(u)
 if(u.el.dataset.direct)delete u.el.dataset.direct
 if(u.detail){u.detail.remove();u.detail=undefined}
 const old=u.dutyArt
 if(old){old.onload=null;old.onerror=null;old.remove();u.dutyArt=undefined}
 if(u.el.dataset.duty)delete u.el.dataset.duty
}
// A working actor starts on a dedicated full-resolution pose. Load its 72-frame
// atlas only on the first transition that uses it. Keep the last decoded body
// until the sheet can be painted, including a transition during a pointer drag.
function handoff(u:OnStage){
 const {el}=u,url=u.art?.dataset?.sheet
 const resting=u.art?.dataset?.bound?.startsWith('./cabin/rest/')
 if(!url||(!resting&&(!el.dataset.direct||!el.dataset.duty))||el.dataset.cast!=='standard'||el.dataset.act)return false
 if(u.pendingSheet)return true
 const next=u.pendingSheet=new Image()
 const finish=()=>{
  if(u.pendingSheet!==next)return
  useSheet(u)
  clearDuty(u)
 }
 next.decoding='async'
 next.onload=()=>{void next.decode().then(finish,finish)}
 next.onerror=finish
 next.src=url
 u.readyTimer=window.setTimeout(finish,300)
 return true
}
// A single WebP per visible action. An old onload must not replace a more recent job.
export function paintDuty(u:OnStage){
 const {el,pose}=u
 const {face,cast,state,phase,duet}=el.dataset
 // Sleeping uses the same source cell, anchor, tilt and CSS effects. An actor
 // that has already walked can keep using its existing full sheet.
 const art=u.art
 if(pose==='sleep'&&phase==='idle'&&cast==='standard'&&!el.dataset.act&&face&&faces.includes(face)
    &&art?.dataset?.sheet&&art.dataset.bound!==art.dataset.sheet&&el.ownerDocument){
  const cell='./cabin/rest/'+face+'.webp'
  if(u.pendingSheet)cancelSheet(u)
  if(art.dataset.bound===cell&&!el.dataset.duty&&!el.dataset.direct)return
  clearDuty(u)
  const image=u.dutyArt=new Image()
  image.onerror=()=>{if(u.dutyArt===image){useSheet(u);clearDuty(u)}}
  image.src=cell
  art.style.backgroundSize='100% 100%'
  art.style.backgroundImage='url("'+cell+'")'
  art.dataset.bound=cell
  return
 }
 const job=cast!=='standard'||el.dataset.act?undefined:pose==='special'?'special':
  duet==='returned'&&pose==='return'?'returned':
  phase==='busy'&&!duet?duty(pose,state):undefined
 if(!job||!face||!el.ownerDocument){
  if(!face||!el.ownerDocument||!handoff(u)){useSheet(u);clearDuty(u)}
  return
 }
 if(u.pendingSheet)cancelSheet(u)
 const url=celURL(face,job)
 if(!url){useSheet(u);clearDuty(u);return}
 if(u.dutyArt?.getAttribute('src')===url)return
 const first=u.art?.dataset?.sheet&&u.art.dataset.bound!==u.art.dataset.sheet&&!duet
 clearDuty(u)
 const img=u.dutyArt=new Image()
 if(first){
  el.dataset.direct='yes'
  u.readyTimer=window.setTimeout(()=>{
   if(u.dutyArt===img&&!el.dataset.duty)useSheet(u)
   u.readyTimer=undefined
  },450)
 }
 img.className='c-duty-art';img.draggable=false;img.alt='';img.decoding='async'
 img.onload=()=>{
  if(u.dutyArt!==img||!el.isConnected||!img.naturalWidth)return
  cancelSheet(u)
  const side=el.dataset.side
  const target=registration(face,job,side?side==='right':el.dataset.slot==='1')
  if(!target){useSheet(u);return}
  Object.assign(img.style,{width:target.width+'px',height:target.height+'px',
   left:target.left+'px',top:target.top+'px',transformOrigin:target.axis+'px 100%',
   transform:target.mirrored?'scaleX(-1)':'none'})
  img.dataset.pivot='91,195'
  el.appendChild(img);el.dataset.duty=job
  if(job==='special'||job==='returned')return
  const mark=u.detail=el.ownerDocument.createElement('i')
  mark.className='c-duty-detail';mark.setAttribute('aria-hidden','true')
  mark.style.setProperty('--px',target.pinX+'px')
  mark.style.setProperty('--py',target.pinY+'px')
  el.appendChild(mark)
 }
 img.onerror=()=>{if(u.dutyArt===img){cancelSheet(u);useSheet(u);img.onload=null}}
 img.src=url
}
export function actorTrait(face:string){
 return specialties[face]?.invite||'打招呼'
}