import {useLayoutEffect,useRef,type ReactNode} from 'react'
import {actionName,faces,family,type Cabin} from './model'
import {readBinding,effortLabel,type ModelSetting} from './binding'
import {personLabel,personaOf} from './persona'
type Tab='activity'|'actors'|'returns'
const date=new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})
const time=(s:number)=>s?date.format(s*1000):'—'
export function iconPosition(face:string){
 const i=faces.indexOf(face),n=i<0?15:i
 return {backgroundPosition:(n%4)*100/3+'% '+Math.floor(n/4)*100/3+'%'}
}
export default function Group({room,settings,tab,choose,standard,interact,children}:{
 room:Cabin;settings?:ModelSetting[];tab:Tab;choose:(tab:Tab)=>void;standard:boolean;interact?:(index:number)=>ReactNode;children?:ReactNode
}){
 const log=useRef<HTMLDivElement>(null),follow=useRef(true)
 useLayoutEffect(()=>{follow.current=true},[tab,room.project.path])
 useLayoutEffect(()=>{
  if(log.current && follow.current && tab!=='actors')log.current.scrollTop=log.current.scrollHeight
 },[tab,room.project.path,room.messages.length,room.messages[0]?.time])
 const faceFor=(label:string,key?:string)=>room.people.find(p=>p.key===key)?.face||family(label)||''
 function badge(face:string,label:string){
  return face?<i className={standard?'talk-sprite standard':'talk-sprite'} style={iconPosition(face)} aria-hidden="true"/>:<i className="talk-initial" aria-hidden="true">{label.trim().slice(0,1).toUpperCase()||'·'}</i>
 }
 return <><div className="c-drawer-head"><strong title={room.project.path}>{room.title}</strong><small>{room.status}</small></div>
 <nav className="c-tabs">{(['activity','returns','actors'] as const).map((q,n)=><button key={q} aria-pressed={tab===q} onClick={()=>choose(q)}>{['进展','退回 '+(room.returned||''),'成员'][n]}</button>)}</nav>
 <div className="c-log scroll" ref={log} onScroll={e=>{const el=e.currentTarget;follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<40}} key={room.project.path+tab}>
 {room.issue&&<p>{room.issue}</p>}
 {tab==='actors'?<>{!room.sessions.length&&<p>暂时没有会话记录。房间伙伴仅作陪伴，不能代表正在运行的模型。</p>}
 {room.sessions.map((w,n)=>{
 const chosen=room.people[0]?.key===w.key?room.look?.actor:''
 const info=readBinding(w,settings,chosen,standard)
 return <div className="c-member" key={w.key}><div className="talk-by">{badge(faceFor(w.model,w.key),w.model)}<b>{personLabel(w)} · {effortLabel(info)}</b></div>{faceFor(w.model,w.key)&&<span>{personaOf(faceFor(w.model,w.key)).name} · {personaOf(faceFor(w.model,w.key)).trait}</span>}<span>{w.host}　{w.child?'子智能体 · ':''}{actionName(w)}</span>{w.task&&<span>{w.task}</span>}{w.parent&&<small>所属会话　{room.sessions.find(z=>z.key===w.parent)?.model||'未记录'}</small>}<details className="c-binding"><summary>模型与形象</summary>
 <small>执行档位　{info.effort||'未记录'}</small>
 <small>默认档位　{info.match==='ambiguous'?'多条配置，未采用':info.defaultEffort||'未设置'}</small>
 {info.efforts.length>0&&<small>可选档位　{info.efforts.join(' / ')}</small>}
 <small>形象　{info.source==='custom'?'自定义':info.source==='model'?'自动匹配':'通用占位'} · {info.role||'暂未匹配'}</small>
 {info.contextWindow&&<small>上下文　{info.contextWindow.toLocaleString()} Token</small>}
 {info.inputs.length>0&&<small>支持输入　{info.inputs.join(' / ')}</small>}
 </details>{room.people[n]?.key===w.key&&interact?.(n)}</div>})}</>:
 <>{!room.messages.some(v=>tab==='activity'||v.returned)&&<p>{tab==='returns'?'可读记录中没有当前退回。':'还没有可展示的进展。任务产生新记录后会出现在这里。'}</p>}
 {room.messages.filter(v=>tab==='activity'||v.returned).reverse().map((v,n)=><div className={'c-msg'+(v.returned?' rejected':'')} key={n}><header><div className="talk-by">{badge(faceFor(v.who,v.actor),v.who)}<b>{v.who}</b></div><time>{time(v.time)}</time></header><div>{v.body}{v.reason&&<p>原因　{v.reason}</p>}</div></div>)}</>}
 </div>{children}</>
}