import {createContext,useContext,memo,type MouseEvent} from 'react'
import {actionName,decorNames,type Cabin,type Person} from './model'
import {personLabel,personaOf} from './persona'
import {Scenery} from './Scenery'
import {desk,station} from './scene'
import './world.css'

export const ClassicPack=createContext(false)
export const roomView=(r:Cabin)=>r.look.decor??(r.skin+4)
export const viewFile=(i:number)=>'./cabin/views/view-'+(i%4)+'.webp'
const tabletop={...desk,top:desk.top+130,height:desk.height-130}
const atmosphere=['枝影','海风','雨声','星轨']
const landmarks=['听一会湖风','去看海上的帆','去听雨声','去望远镜旁']
export const stationNames=['窗景','工位','茶歇','资料']
export const taskIdeas=['梳理当前项目的进展，列出最需要我决定的一件事。','','','请根据我选择的项目资料，整理要点和有待核实的地方。']
export const Interior=memo(function Interior({view,lit,night,adorn,visit}:{
 view:number;lit:boolean;night:boolean;adorn:boolean;visit:(name:string)=>void
}){
 const classic=useContext(ClassicPack)
 const id=view%4,modern=view>=4||!classic
 const src=(part:string)=>'./cabin/decor/'+id+(night?'n':'d')+'-'+part+'.webp'
 if(!modern)return <>
  {lit?<Scenery layer="c-scenery" rear={src('rear')} src={src('wall')}/>:<div className="c-scenery" aria-hidden="true"/>}
  <Scenery layer="c-desk" src={station(id).asset} style={desk}/>
  {lit&&adorn&&<Scenery layer="c-lip" src={src('lip')}/>}
 </>
 return <>
  <Scenery layer="c-scenery" rear={viewFile(id)} src="./cabin/views/light.webp"/>
  <Scenery layer="c-desk" style={tabletop} src={'./cabin/views/desk-'+id+'.webp'}/>
  {adorn&&<span className="w-air" aria-hidden="true"><i/><i/><i/></span>}
  {!night&&<span className="w-steam" aria-hidden="true" style={{left:id===1||id===2?480:414}}/>}
  <button className="w-site" title={landmarks[id]} aria-label={landmarks[id]} onClick={e=>{e.stopPropagation();visit(atmosphere[id])}}>
   <span>{atmosphere[id]}</span>
  </button>
 </>
})
export function DecorPicker({index,change}:{index:number;change:(n:number)=>void}){
 const classic=useContext(ClassicPack)
 const grid=(start:number)=><div className="c-themes">{decorNames.slice(start,start+4).map((name,k)=>{
  const id=start+k
  return <button key={name} aria-pressed={(classic?index:index%4+4)===id} onClick={()=>change(id)}>
   <div style={{backgroundImage:start?'url('+viewFile(k)+')':'url(./cabin/decor/'+k+'d-wall.webp),url(./cabin/decor/'+k+'d-rear.webp)'}}/>{name}
  </button>
 })}</div>
 return <>{grid(4)}{classic&&<details open={index<4||undefined}><summary>经典布置</summary>{grid(0)}</details>}</>
}
const soloLabel:Record<string,string>={
 chatgpt:'点亮龙晶',claude:'挑选花签',deepseek:'浇花',gemini:'辨认星座',grok:'放飞蝴蝶',
 qwen:'展扇',glm:'落子',kimi:'点灯',doubao:'演木偶戏',ernie:'题字',minimax:'切披萨',
 hunyuan:'放风筝',metamuse:'画速写',mimo:'上发条',mistral:'转风车'
}
export function Performer({actor,station,duet,action,individual,invite,more,work}:{
 actor:Person;station:number;duet?:string;action:string;individual:()=>void;invite:()=>void;more:(e:MouseEvent)=>void;work:()=>void
}){
 const role=personaOf(actor.face)
 const local=actor.key==='resident'
 return <section className="w-actor" aria-label="当前角色">
  <header><strong>{local?role.name:personLabel(actor)}</strong><small>{local?'房间伙伴':actionName(actor)}</small></header>
  <p>{action||role.trait}</p>
  <div>
    <button title={role.name+' · 个人动作'} onClick={individual}>{soloLabel[actor.face]||'个人动作'}</button>
    {duet&&<button title="邀请房间里的同伴" onClick={invite}>{duet.startsWith('一起')?duet:'邀请'+duet}</button>}
    <button onClick={more}>更多</button>
  </div>
  <button className="w-assign" onClick={work}>{station===3?'整理资料':station===0?'梳理项目':local?'新建项目任务':'交给这个模型'}<span>预览　↗</span></button>
 </section>
}