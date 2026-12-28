import {Interior,DecorPicker,Performer,roomView,taskIdeas} from './World'
import type {RoomOrder} from './port'
import {Concourse} from './Scenery'
import {links} from './atrium'
import {readBinding,effortLabel} from './binding'
import {rigFor} from './rig'
import {actorTrait,celURL,jobNames,plateKind,type Cel} from './cast'
import {family} from './persona'
import {useMemo,useEffect,useLayoutEffect,useRef,useState} from 'react'
import type {MouseEvent as Mouse,ReactNode} from 'react'
import {hierarchy,branch,type RoomPort} from './port'
import type {Project} from './model'
import {type Pref,type RoomLook,type Snapshot,type Cabin,actionName,faces,portraits,sprite,skyNames,motionNames,layoutNames,gestures} from './model'
import {station,ground} from './scene'
import {Camera} from './camera'
import {Director,geo} from './director'
import {createPortal} from 'react-dom'
import Group from './Group'
import {personaOf,personLabel} from './persona'
import './habitat.css'
import './persona.css'
import './studio.css'
import './exchange.css'
import './cast.css'
type Props={prefs:Pref;update:(p:Partial<Pref>)=>void;port:RoomPort;obscured:boolean}
type Menu={x:number;y:number;i:number;uuid?:string;mode:'room'|'stage'|'person'|'new'|'travel'|'actions'|'replies'}
type Panel='projects'|'appearance'|'settings'|'guide'|'create'|'task'|'activity'|'returns'|'actors'|''
function options<T extends string>(values:Record<T,string>,value:T,select:(key:T)=>void){
 return <div className="c-options">{(Object.keys(values) as T[]).map(k=><button type="button" key={k} aria-pressed={k===value} onClick={()=>select(k)}>{values[k]}</button>)}</div>
}
export default function Habitat({prefs,update,port,obscured}:Props){
 const {current,revision,connected,switching,notify,refresh}=port
 const standard=port.standard!==false
 const [hidden,setHidden]=useState(()=>document.hidden)
 const [active,setActive]=useState(()=>!document.hidden&&document.hasFocus())
 useEffect(()=>{
  const hide=()=>setActive(false)
  const show=()=>{setHidden(document.hidden);setActive(!document.hidden&&document.hasFocus())}
  window.addEventListener('blur',hide)
  window.addEventListener('focus',show)
  document.addEventListener('visibilitychange',show)
  return ()=>{window.removeEventListener('blur',hide);window.removeEventListener('focus',show);document.removeEventListener('visibilitychange',show)}
 },[])
 const tree=useMemo(()=>hierarchy(port.folders),[port.folders])
 const [scope,setScope]=useState('')
 const scoped=tree.find(x=>x.project.path===scope)
 const all=branch(tree,scope).map(r=>r.project)
 const index=(p:Project)=>{const n=prefs.order.indexOf(p.path);return n>=0?n:9999}
 const sorted=all.slice().sort((a,b)=>index(a)-index(b))
 const pageSize=prefs.layout==='tower'?4:prefs.layout==='gallery'?2:1
 const pages=Math.max(1,Math.ceil(sorted.length/pageSize))
 const lastProject=useRef(current.path)
 const [page,setPage]=useState(()=>Math.max(0,Math.floor(sorted.findIndex(p=>p.path===current.path)/pageSize)))
 const pos=Math.min(page,pages-1)*pageSize
 const list=sorted.slice(pos,pos+pageSize)
 const paths=JSON.stringify(list.map(p=>p.path))
 const [selected,setSelected]=useState(Math.max(0,list.findIndex(p=>p.path===current.path)))
 const sel=Math.min(selected,Math.max(0,list.length-1))
 const [snap,setSnap]=useState<Snapshot>(),[fault,setFault]=useState('')
 const [panel,setPanel]=useState<Panel>(prefs.guided?'':'guide'),[menu,setMenu]=useState<Menu>()
 const [pending,setPending]=useState(''),[focus,setFocus]=useState(-1),[search,setSearch]=useState('')
 const [wallpaper,setWallpaper]=useState(''),[look,setLook]=useState<RoomLook>({})
 const [chosen,setChosen]=useState('')
 const [seatAction,setSeatAction]=useState(-1)
 const [touch,setTouch]=useState('')
 const [order,setOrder]=useState<RoomOrder>()
 const pressure=useRef<HTMLSpanElement>(null)
 const flares=useRef<Animation[]>([])
 function hit(e:React.PointerEvent){
  const stage=viewport.current,point=pressure.current
  if(silent||!stage||!point||e.button!==0)return
  const rect=stage.getBoundingClientRect()
  point.style.left=e.clientX-rect.left+'px';point.style.top=e.clientY-rect.top+'px'
  for(const f of flares.current)f.cancel()
  flares.current=[point.animate([{opacity:.95,transform:'scale(.32)'},{opacity:0,transform:'scale(1.1)'}],{duration:380,easing:'ease-out'})]
 }
 useLayoutEffect(()=>{
  const node=surface.current
  return ()=>{
   for(const f of flares.current)f.cancel()
   flares.current=[]
   // Only release a detached instance. React may reuse a connected scene
   // during strict-mode checks, room filtering and project switches.
   queueMicrotask(()=>{
    if(!node||node.isConnected)return
    for(const img of node.querySelectorAll('img'))img.removeAttribute('src')
    node.querySelectorAll<HTMLElement>('.c-art,.c-courier,.c-image').forEach(n=>n.style.backgroundImage='none')
   })
  }
 },[])
 const dragging=useRef<{x:number;y:number;id:number;moving:boolean}|null>(null),ignoreTap=useRef(0)
 const marker=useRef<HTMLDivElement>(null)
 const world=useRef<HTMLDivElement>(null),viewport=useRef<HTMLDivElement>(null),meter=useRef<HTMLButtonElement>(null)
 const director=useRef<Director|null>(null),camera=useRef<Camera|null>(null)
 const popup=useRef<HTMLDivElement>(null),surface=useRef<HTMLDivElement>(null)
 const drawer=panel==='activity'||panel==='returns'||panel==='actors'
 const modal=!!panel&&!drawer
 const paused=!active||modal||switching||obscured
 const rooms=list.map((p,i)=>port.present(p,prefs.custom[p.path]||{},tree.findIndex(e=>e.project===p),snap,!connected?'连接待确认':fault))
 // An empty snapshot is not a lighting choice. During the first read, keep
 // the shell and desks visible without decoding both sets of wall textures.
 const waitingForLight=connected&&!snap&&!fault
 const [fallbackLight,setFallbackLight]=useState('')
 useEffect(()=>{
  if(!waitingForLight||paused)return
  const id=window.setTimeout(()=>setFallbackLight(paths),450)
  return ()=>clearTimeout(id)
 },[paths,waitingForLight,paused])
 const routes=links(rooms)
 const room=rooms[sel] as Cabin|undefined
 useLayoutEffect(()=>{port.preview?.(room?.project.path||'')},[port.preview,room?.project.path])
 const silent=prefs.motion==='still'||matchMedia('(prefers-reduced-motion: reduce)').matches
 useEffect(()=>{
  setSnap(undefined);setFault('')
 },[paths,prefs.external,revision,connected])
 useEffect(()=>{
  if(!list.length||paused||!connected)return
  let done=false,timer=0,ctrl:AbortController|undefined
  async function poll(){
   if(done||document.hidden||ctrl)return
   const c=ctrl=new AbortController()
   let expiry=window.setTimeout(()=>c.abort(),9000)
   try{
    const next=await port.read(JSON.parse(paths),c.signal)
    if(!done&&!c.signal.aborted){
     setSnap(prev=>prev && JSON.stringify(next.rooms)===JSON.stringify(prev.rooms)?prev:next)
     setFault('')
    }
   }catch{if(!done&&!document.hidden){setSnap(undefined);setFault('记录暂不可用')}}
   finally{clearTimeout(expiry);ctrl=undefined;if(!done&&!document.hidden)timer=window.setTimeout(poll,prefs.motion==='quiet'?12000:5500)}
  }
  void poll()
  return ()=>{done=true;ctrl?.abort();clearTimeout(timer)}
 },[paths,paused,connected,prefs.external,prefs.motion,revision])
 useLayoutEffect(()=>{
  if(!world.current||!viewport.current)return
  const d=director.current=new Director(world.current)
  const c=camera.current=new Camera(viewport.current,world.current,n=>{const label=meter.current?.firstChild;if(label)label.nodeValue=n+'%'},(extra,up)=>d.resize(extra,up))
  c.count=list.length;c.resize()
  return ()=>{d.dispose();c.dispose()}
 },[paths])
 useLayoutEffect(()=>{
  const cam=camera.current
  if(!cam)return
  cam.still=silent
  cam.cover=surface.current?.querySelector<HTMLElement>('.c-drawer')?.offsetWidth||0
  if(focus<0)cam.home(true,true)
  else cam.enter(focus)
 },[focus,drawer,paths,silent])
 useLayoutEffect(()=>{if(!active)camera.current?.stop()},[active])
 useLayoutEffect(()=>{director.current?.sync(prefs,paused,rooms,focus)})
 useEffect(()=>()=>{if(wallpaper)URL.revokeObjectURL(wallpaper)},[wallpaper])
 useLayoutEffect(()=>{
  if(!menu||!popup.current)return
  const box=popup.current,r=box.getBoundingClientRect()
  box.style.left=Math.max(8,Math.min(menu.x,innerWidth-r.width-8))+'px'
  box.style.top=Math.max(8,Math.min(menu.y,innerHeight-r.height-8))+'px'
  box.querySelector('button')?.focus({preventScroll:true})
  const dismiss=(e:PointerEvent)=>{if(!box.contains(e.target as Node))setMenu(undefined)}
  window.addEventListener('pointerdown',dismiss,true)
  return ()=>window.removeEventListener('pointerdown',dismiss,true)
 },[menu])
 function home(){
  setFocus(-1);setMenu(undefined);setPanel('');setChosen('')
  if(focus<0)camera.current?.home()
 }
 function center(i:number,show=true){
  if(!rooms[i])return
  if(show)port.reveal?.()
  setMenu(undefined);setSelected(i);setFocus(i);setPanel(show?'activity':'');setChosen('')
  if(focus===i&&drawer===show)camera.current?.enter(i)
 }
 function go(n:number){
  port.reveal?.();setPage(Math.max(0,Math.min(pages-1,n)));setSelected(0);home()
 }
 // Selections made in the original directory rail must also move the room viewport.
 useEffect(()=>{
  if(switching||lastProject.current===current.path)return
  const n=sorted.findIndex(p=>p.path===current.path)
  if(n<0&&scope){setScope('');return}
  lastProject.current=current.path
  if(n<0)return
  setPage(Math.floor(n/pageSize));setSelected(n%pageSize)
  setChosen('');setMenu(undefined)
  setFocus(drawer?n%pageSize:-1)
  if(!pending&&modal&&panel!=='guide')setPanel('')
 },[current.path,switching,scope])
 function viewBranch(path:string){setScope(path);setSearch('');go(0)}
 function find(path:string){
  const n=sorted.findIndex(p=>p.path===path);if(n<0)return
  port.reveal?.();setPage(Math.floor(n/pageSize));setSelected(n%pageSize);setPanel('activity');setFocus(n%pageSize);setSearch('')
 }
 function close(){
  if(panel==='guide')update({guided:true})
  if(drawer){home();return}
  setPanel('');setMenu(undefined)
 }
 useEffect(()=>{
  const keys=(e:KeyboardEvent)=>{
   if((e.target as Element)?.closest?.('.project-dock,.workflow-dock'))return
   if(e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey)return
   if(document.querySelector('dialog[open],.modal-backdrop,[role="dialog"][aria-modal="true"]:not(.c-box)'))return
   if(e.key==='Escape'){
    e.preventDefault()
    if(menu)setMenu(undefined);else if(panel)close();else home()
    return
   }
   if(modal||menu||(e.target as Element)?.closest('input,textarea,select,[contenteditable=true]'))return
   if(/^[1-4]$/.test(e.key))center(+e.key-1)
   if(e.key==='0')home()
   if(['+','='].includes(e.key))camera.current?.zoom(1.23)
   if(e.key==='-')camera.current?.zoom(.812)
   if(e.key==='PageDown')go(page+1)
   if(e.key==='PageUp')go(page-1)
  }
  window.addEventListener('keydown',keys)
  return ()=>window.removeEventListener('keydown',keys)
 })
 function panelFor(p:Panel,i=sel){
  setMenu(undefined);setSelected(i);setPanel(p)
  if(p==='appearance'&&rooms[i])setLook({...rooms[i].look,decor:roomView(rooms[i])})
  if(p==='projects')setSearch('')
 }
 function showMenu(e:Mouse,mode:Menu['mode'],i=sel,uuid?:string){
  e.preventDefault();e.stopPropagation()
  const b=e.currentTarget.getBoundingClientRect()
  director.current?.deferSocial()
  setMenu({x:e.clientX||b.x+18,y:e.clientY||b.bottom,i,mode,uuid})
 }
 function pin(i:number,diff=0){
  const a=sorted.map(p=>p.path),from=pos+i,to=diff?Math.max(0,Math.min(a.length-1,from+diff)):0
  a.splice(to,0,...a.splice(from,1))
  const ids=new Set(a)
  const order=tree.map(row=>row.project).sort((a,b)=>index(a)-index(b)).map(p=>p.path)
  let j=0
  update({order:order.map(id=>ids.has(id)?a[j++]:id)});go(Math.floor(to/pageSize));setSelected(to%pageSize)
 }
 async function projectAction(p:Project,kind:'task'|'open',draft?:RoomOrder){
  if(pending||switching)return
  setMenu(undefined);setPending(kind)
  try{
   if(p.path!==current.path&&!await port.select(p.path))return
   if(kind==='task'){setOrder(draft);setPanel('task')}
   else port.openWorkspace()
  }finally{setPending('')}
 }
 async function mount(){
  if(pending||switching)return
  setPending('pick')
  try{if(await port.mount()){home();setSearch('');setPending('mounted');return}}finally{setPending(s=>s==='mounted'?s:'')}
 }
 useEffect(()=>{
  if(pending==='mounted'&&!switching&&sorted.some(p=>p.path===current.path)){find(current.path);setPending('')}
 },[pending,current.path,switching,scope])
 function dragTo(e:React.PointerEvent<HTMLButtonElement>,key:string,finish=false){
  const drag=dragging.current,m=marker.current
  if(!drag||e.pointerId!==drag.id||!m||!world.current)return
  if(finish)dragging.current=null
  if(Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<7&&!drag.moving)return
  drag.moving=true
  const worldRect=world.current.getBoundingClientRect(),scale=worldRect.width/world.current.offsetWidth
  const x=(e.clientX-worldRect.x)/scale,py=(e.clientY-worldRect.y)/scale,cam=camera.current
  const shift=(i:number)=>cam?.offset(i)||0
  const dest=rooms.findIndex((_,i)=>{const b=geo(i),y=py-shift(i);return x>=b.x&&x<=b.x+780&&y>=b.y-39-(cam?.up||0)&&y<=b.y+404+(cam?.extra||0)-(cam?.up||0)})
  m.hidden=finish||dest<0
  if(finish)ignoreTap.current=performance.now()+230
  if(dest<0)return
  const y=py-shift(dest)
  const b=geo(dest),{x:tx,y:ty}=ground(x-b.x,y-b.y)
  const friend=director.current?.dropTarget(key,x,y)
  if(friend){
   m.dataset.invite=director.current?.suggestion(key)?.label||'打招呼'
   m.style.transform='translate('+friend.point.x+'px,'+(friend.point.y+shift(dest)-206)+'px)'
  }else{
   delete m.dataset.invite
   m.style.transform='translate('+(tx+b.x)+'px,'+(ty+b.y+shift(dest))+'px)'
  }
  if(!finish)return
  const d=director.current,a=d?.units.get(key)
  if(!a||!d||silent)return
  setSelected(a.i)
  if(dest!==a.room)travel(key,dest)
  else{if(!d.dropOn(key,x,y))d.walk(a,tx,ty);setChosen(key)}
 }
 function play(key:string,n:number){
  setMenu(undefined);setTouch('');setSeatAction(-1)
  if(silent){notify('请先开启动作，或关闭系统的减少动态效果。');return}
  const actor=director.current?.units.get(key)
  if(actor)setSelected(actor.i)
  director.current?.play(key,n);setChosen(key)
 }
 function travel(key:string,i:number){
  if(director.current?.trip(key,i)){home();setChosen(key)}else notify('当前无法串门，请检查动作开关或等电梯空闲。')
  setMenu(undefined)
 }
 const actorKey=(r:Cabin,n:number)=>r.project.path+'::'+r.people[n]?.key
 const activeIndex=room?.people.findIndex((_,j)=>actorKey(room,j)===chosen)??-1
 const performer=room?.people[activeIndex]
 function interact(i:number,j:number,area=-1,label=''){
  const r=rooms[i],actor=r?.people[j]
  if(!actor){center(i);return}
  const key=actorKey(r,j),d=director.current
  port.reveal?.();setMenu(undefined);setSelected(i);setChosen(key);setSeatAction(area)
  setPanel('activity')
  if(focus>=0&&focus!==i)setFocus(i)
  const a=d?.units.get(key)
  const joined=a&&d?.meetings.get(a.room)
  // An explicit destination overrides a social gesture. Merely inspecting the
  // actor must let both participants finish, including cross-floor rides.
  const inFlight=(area<0&&!!joined)||d?.elevator===key
  const ordinary=actor.key==='resident'?personaOf(actor.face).trait:actor.task||actor.label
  setTouch(inFlight?'正在互动，动作结束后可继续安排。':label||ordinary||'')
  if(silent)return
  if(inFlight){if(area<0)d?.respond(key);return}
  if(area===4)d?.inspectSite(key)
  else if(area>=0)d?.play(key,[4,5,7,6][area])
  else d?.respond(key)
 }
 const target=menu?rooms[menu.i]:room
 const primary=room?.people[0]
 const config=panel==='appearance'&&primary&&primary.key!=='resident'?readBinding(primary,port.settings,look.actor,standard):null
 const previewFace=look.actor||family(room?.people[0]?.model||'')||faces[(room?.skin||0)%faces.length]
 const openNew=(e:Mouse)=>showMenu(e,'new')
 function renderMenu(m:Menu){
  const key=m.uuid||'',i=m.i
  if(m.mode==='travel')return rooms.map((r,n)=><button key={r.project.path} onClick={()=>travel(key,n)}>{n===i?'返回工位':'去 '+r.title}</button>)
  if(m.mode==='replies')return ['♪　哼歌','✓　收到','!　惊喜','…　发呆','♡　谢谢'].map((g,n)=><button key={g} onClick={()=>{setMenu(undefined);director.current?.reply(key,n)}}>{g}</button>)
  if(m.mode==='actions')return gestures.map((g,n)=><button key={g} onClick={()=>play(key,n)}>{g}</button>)
  if(m.mode==='person'){
   const invitation=!silent&&director.current?.suggestion(key)
   const solo=director.current?.units.get(key)
   return <>{invitation?<button onClick={()=>{
    setMenu(undefined)
    if(director.current?.invite(key,invitation.other)){setSelected(i);setChosen(key)}
    else notify('同伴已离开或正在等你确认。')
   }}>{invitation.label}</button>:solo&&director.current?.available(solo)?<button disabled={silent} onClick={()=>play(key,10)}>{actorTrait(solo.el.dataset.face||'')}</button>:<button onClick={()=>play(key,0)}>打个招呼</button>}<button onClick={()=>setMenu({...m,mode:'actions'})}>做个动作　›</button><button disabled={silent} onClick={()=>setMenu({...m,mode:'replies'})}>回应　›</button>{rooms.length>1&&<button onClick={()=>setMenu({...m,mode:'travel'})}>串门　›</button>}<button onClick={()=>{center(i);setPanel('actors')}}>查看成员</button><button onClick={()=>panelFor('appearance',i)}>更换形象</button></>
  }
  if(m.mode==='new')return <><button onClick={()=>panelFor('create')}>新建 / 添加项目</button>{room&&<button onClick={()=>void projectAction(room.project,'task')}>新建任务 · {room.title}</button>}</>
  if(m.mode==='room'&&target)return <><button onClick={()=>center(i)}>查看群聊</button><button onClick={()=>void projectAction(target.project,'task')}>新建任务</button><button onClick={()=>void projectAction(target.project,'open')}>打开项目工作区</button><hr/><button onClick={()=>panelFor('appearance',i)}>布置房间</button><button onClick={()=>pin(i)}>置顶此项目</button>{tree.some(r=>r.project.path===target.project.path&&r.descendants>0)&&<button onClick={()=>viewBranch(target.project.path)}>查看下级文件夹</button>}<button disabled={!pos&&!i} onClick={()=>pin(i,-1)}>往前移</button><button disabled={pos+i===sorted.length-1} onClick={()=>pin(i,1)}>往后移</button></>
  return <><button onClick={()=>panelFor('create')}>新建 / 添加项目</button><button onClick={()=>panelFor('projects')}>全部项目</button><button onClick={()=>panelFor('settings')}>背景与布局</button><button onClick={()=>update({motion:prefs.motion==='still'?'normal':'still'})}>{prefs.motion==='still'?'开启动作':'暂停动作'}</button><button onClick={home}>恢复全景</button></>
 }
 function fileChange(file?:File){
  if(!file)return
  if(!['image/jpeg','image/webp','image/png'].includes(file.type)||file.size>4194304){notify('请选 4 MB 内的 PNG、JPG 或 WebP。',true);return}
  const url=URL.createObjectURL(file),img=new Image();img.src=url
  img.decode().then(()=>{if(img.naturalWidth*img.naturalHeight>8000000)throw Error();setWallpaper(url)}).catch(()=>{URL.revokeObjectURL(url);notify('图片无法读取或超过 800 万像素。',true)})
 }
 const invitation=performer&&!silent&&prefs.reactions?director.current?.suggestion(chosen):undefined
 const group=room&&<div className="c-drawer" inert={switching||modal}>
  <Group settings={port.settings} key={room.project.path} room={room} tab={panel==='actors'||panel==='returns'?panel:'activity'} standard={standard}
   choose={p=>setPanel(p)} interact={n=><button onClick={e=>showMenu(e,'person',sel,actorKey(room,n))}>互动</button>}>
   {performer&&<Performer actor={performer} station={seatAction} action={touch} duet={invitation?.label}
    more={e=>showMenu(e,'person',sel,chosen)}
    individual={()=>play(chosen,10)}
    invite={()=>{if(director.current?.invite(chosen))setTouch(invitation?.label||'')}}
    work={()=>void projectAction(room.project,'task',{path:room.project.path,host:performer.host,model:performer.key==='resident'?'':performer.model,
     effort:performer.effort,text:taskIdeas[seatAction]||''})}/>}
   <div className="c-actions"><button onClick={()=>void projectAction(room.project,'open')}>工作区</button><button onClick={()=>void projectAction(room.project,'task')}>新建任务</button></div>
  </Group>
 </div>
 const panelTitles:Partial<Record<Panel,string>>={settings:'场景设置',appearance:'布置房间',projects:'全部项目',guide:'第一次进房间',create:'新建 / 添加项目',task:'新建任务'}
 function dialogBody():ReactNode{
  if(panel==='guide')return <><strong>浏览和互动不消耗 Token</strong>
  <p>点房间看进展，点人物选择模型，点书本准备整理资料，点茶杯休息，从右侧邀请同伴。预览后仍需确认才会派发。把角色拖到同伴身上，松手前会显示这次的邀请，拖到别的房间去串门。右键可互动或布置。切回左侧工作区就会关闭房间，任务仍然继续。</p>
  <p>群聊和动作由本机整理。主子协作与验收结果来自工作记录。跨项目分身、送档案和串门只改变画面，不传文件、不发消息、不转派工作。</p>
  <p>只有在执行端实际调用模型时才可能消耗 Token，例如派发任务、发送项目对话和复核。扩展实况默认关闭。</p>
  <div className="c-actions"><button onClick={()=>{close();port.openWorkspace()}}>返回工作区</button><button className="accent" onClick={close}>进入房间</button></div></>
  if(panel==='task')return <><p>{current.name}　·　预览免费，确认派发后可能消耗 Token</p>{port.taskEditor(()=>{setPanel('activity');setFocus(sel)},order)}</>
  if(panel==='create')return <><p>在系统窗口里选择已有文件夹，或点击「新建文件夹」创建项目。选定后会挂载为工作目录、应用原有工作台接入配置，并生成对应房间。</p><p>这里只登记项目，不派发任务。</p><div className="c-actions"><button onClick={close}>取消</button><button className="accent" onClick={()=>void mount()} disabled={!!pending}>选择文件夹</button></div></>
  if(panel==='projects')return <>
    <input autoFocus placeholder="按文件夹名称或路径查找" value={search} onChange={e=>setSearch(e.target.value)}/>
    {scoped&&<div className="c-actions"><button onClick={()=>viewBranch('')}>显示全部文件夹</button></div>}
    <div className="c-list">{branch(tree,scope).filter(({project:p})=>(p.name+p.path+(prefs.custom[p.path]?.name||'')).toLowerCase().includes(search.toLowerCase())).map(({project:p,lineage,descendants})=>
     <div key={p.path} className="c-folder" style={{paddingLeft:Math.min(6,Math.max(0,lineage.length-(scoped?.lineage.length||0)))*16}}>
      <button onClick={()=>find(p.path)} title={p.path}><b>{lineage.length&&p.path!==scope?'└　':''}{prefs.custom[p.path]?.name||p.name}</b><small>{p.path}</small></button>
      {!!descendants&&p.path!==scope&&<button className="c-branch" onClick={()=>viewBranch(p.path)} title="仅显示这个文件夹与已挂载的下级">查看下级 · {descendants}</button>}
     </div>)}</div>
    <div className="c-actions"><button onClick={()=>void refresh()}>刷新目录</button><button className="accent" onClick={()=>panelFor('create')}>添加文件夹</button></div></>
  if(panel==='appearance'&&room)return <>
    <label>房间名 · 不修改目录<input value={look.name||''} placeholder={room.project.name} maxLength={28} onChange={e=>setLook({...look,name:e.target.value})}/></label>
    <h4>室内布置</h4><DecorPicker index={look.decor??roomView(room)} change={decor=>setLook({...look,decor})}/>
    <label className="c-check"><input type="checkbox" checked={look.plant!==false} onChange={e=>setLook({...look,plant:e.target.checked})}/>显示前景装饰</label>
    <label>角色形象<select value={look.actor||''} onChange={e=>setLook({...look,actor:e.target.value})}><option value="">跟随型号</option>{faces.map((face,n)=><option key={face} value={face}>{portraits[n]}</option>)}</select></label>
    <div className="c-lineup" aria-label="标准版动作预览">
      <div>标准版预览 · {personaOf(previewFace).name}<small>仅展示动作</small></div>
      {(Object.keys(jobNames) as Cel[]).map(cel=><figure key={cel}><img alt="" draggable={false} src={celURL(previewFace,cel)}/><figcaption>{cel==='special'?actorTrait(previewFace):jobNames[cel]}</figcaption></figure>)}
    </div>
    <details className="c-binding"><summary>模型与动作信息</summary>
     {config&&<small>{config.host} · {config.model} · {effortLabel(config)}</small>}
     <small>{look.actor?'自定义形象':config?.role?'按型号匹配':'房间伙伴'} · {personaOf(previewFace).name}　{personaOf(previewFace).trait}</small>
     <small>{rigFor(previewFace)?.costume} · 足底或轮椅定位，原图像素</small>
     {Object.entries(rigFor(previewFace)?.poses||{}).map(([job,frame])=><small key={job}>{jobNames[job as Cel]}　{frame.size.join(' × ')}　落点 {frame.pivot.join(', ')}　领口 {frame.collar.join(', ')}　道具 {frame.pin.join(', ')}</small>)}
    </details>
    <div className="c-actions"><button onClick={()=>{const custom={...prefs.custom};delete custom[room.project.path];update({custom});close()}}>恢复默认</button><button className="accent" onClick={()=>{update({custom:{...prefs.custom,[room.project.path]:look}});close()}}>保存布置</button></div></>
  const sample=room?.people[0]?.face || room?.look.actor || faces[0]
  return <>{port.setStandard&&<><h4>角色画风</h4><div className="c-options c-cast">
   {[true,false].map(full=><button type="button" key={String(full)} aria-pressed={full===standard} onClick={()=>port.setStandard?.(full)}>
    <i className="c-cast-sample" aria-hidden="true" style={{backgroundImage:'url('+sprite(sample,full)+')'}}/>{full?'标准版':'Q 版'}
   </button>)}</div></>}
    <details className="c-advanced"><summary>背景与布局</summary><h4>窗外景色</h4>{options(skyNames,prefs.sky,sky=>{setWallpaper('');update({sky})})}
    <label className="c-file">本次使用本地背景<input type="file" accept="image/png,image/webp,image/jpeg" onChange={e=>fileChange(e.target.files?.[0])}/></label>
    <h4>每屏布局</h4>{options(layoutNames,prefs.layout,layout=>{update({layout});setFocus(-1);setPage(0);setSelected(0)})}
    </details><details className="c-advanced"><summary>动作与实况</summary><h4>动作频率</h4>{options(motionNames,prefs.motion,motion=>update({motion}))}
    {([['labels','显示工位和模型'],['reactions','自主走动和互动'],['external','扩展实况 · 读取本机 Codex、OpenCode 和调用台账']] as const).map(([k,label])=><label className="c-check" key={k}><input type="checkbox" checked={prefs[k]} onChange={e=>update({[k]:e.target.checked})}/>{label}</label>)}
    <small>仅当前页已挂载项目。实况只读事件摘要、文件名和验收原因。不会派发任务。基础角色来自 llm-pet 的 ZipZipPipe，DeepSeek 原设上善。角色动作含 AI 补绘，播放时不调用模型，限非商业使用。</small></details>
    <div className="c-actions"><button onClick={()=>panelFor('guide')}>使用与计费</button><button onClick={()=>{update({order:[]});setPage(0);setSelected(0);setFocus(-1)}}>恢复排序</button><button className="accent" onClick={close}>完成</button></div></>
 }
 return <div className={'habitat '+(hidden?'c-hidden ':'')+(!active?'c-offscreen ':'')+(paused?'c-paused ':'')+(silent?'c-static ':'')+(prefs.motion==='quiet'?'c-quiet':'')} ref={surface} data-sky={prefs.sky}>
  <div className="c-top" inert={modal||switching}>
   <button className="c-title" onClick={()=>panelFor('projects')}>{scoped?scoped.project.name:'项目房间'} <small>{sorted.length}　⌄</small></button>
   {scoped&&<button onClick={()=>viewBranch('')}>全部文件夹</button>}
   <span className="c-signal">{switching?'正在切换':!connected?'正在重连':fault||(!snap?'同步中':prefs.external?'扩展实况':'工作台实况')}</span>
   <div className="c-flex"/><span className="w-count">{rooms.reduce((total,r)=>total+r.busy,0)} 人工作中</span>
   <button className="w-arrange" onClick={()=>panelFor('appearance')} disabled={!room}>换景</button><button className="c-add" title="新建项目或任务" aria-label="新建项目或任务" onClick={openNew}>＋</button>
   <button onClick={()=>panelFor('settings')}>布置</button>

  </div>
  <div className="c-viewport" ref={viewport} onPointerDownCapture={hit} inert={modal||switching} onContextMenu={e=>showMenu(e,'stage')} onClick={e=>{if(!(e.target as Element).closest('.c-bay'))home()}}>
   <span ref={pressure} aria-hidden="true" className="w-hit"/>
   {wallpaper?<div className="c-sky c-image" style={{backgroundImage:'url("'+wallpaper+'")'}}/>:<><div className="c-sky"/><div className="c-port"/><div className="c-weather"/></>}
   <div className="c-world" data-unlit={waitingForLight&&fallbackLight!==paths&&rooms.length>0&&rooms.every(r=>!r.people.length)?'yes':undefined} data-detail={focus>=0||rooms.length===1?"on":"off"} ref={world} style={{width:rooms.length>1?1758:868,minHeight:rooms.length>2?966:498}}>
    <div ref={marker} className="c-waypoint" hidden/>
    <span aria-hidden="true" className="c-courier" hidden><i/><b/></span>
    <Concourse count={rooms.length} call={focus<0&&!silent&&prefs.reactions&&prefs.motion==='normal'&&routes.size?
      (routes.has('residents')?'邀请伙伴串门':'让分身送一趟档案'):''} ring={()=>director.current?.ring()}/>
    {rooms.map((r,i)=>{
     const b=geo(i),ambient=r.people[0]?.key==='resident',night=r.people.length>0&&!ambient&&!r.busy&&r.people.every(w=>w.phase==='idle')
     const lit=!!r.people.length||!waitingForLight||fallbackLight===paths
     const furniture=station(r.skin)
     const seat=Math.max(0,r.people.findIndex((_,j)=>actorKey(r,j)===chosen))
     return <article key={r.project.path} data-view={roomView(r)} data-state={r.busy?'active':night?'sleep':'rest'} className={'c-bay'+(focus>=0&&focus!==i?' c-distant':'')+(sel===i?' selected':'')+(night?' night':'')} aria-label={r.title} style={{left:b.x,top:b.y,marginTop:i>=2?'calc(var(--up) + var(--step))':'var(--up)'}} onContextMenu={e=>showMenu(e,'room',i)} onClick={e=>{
       if(focus===i){
        const rect=e.currentTarget.getBoundingClientRect()
        const x=(e.clientX-rect.left)*780/rect.width,y=(e.clientY-rect.top)*404/rect.height
        if(y>=294){director.current?.floor(i,x,y);return}
        if(port.dock){home();return}
       }
       center(i)
     }}>
      <Interior view={roomView(r)} lit={lit} night={night} adorn={r.look.plant!==false} visit={label=>interact(i,seat,4,label)}/>
      <button className="c-sign" data-bay={String(pos+i+1).padStart(2,'0')} data-busy={!!r.busy} title={r.project.path} onClick={e=>{e.stopPropagation();center(i)}}><span>{r.title}</span>{r.returned>0&&<em>退回 {r.returned}</em>}<small>{r.status}</small></button>
      {(['look','work','tea','book'] as const).map((kind,n)=>{
       const [left,top,width,height]=furniture.hit[kind]
       return <button key={kind} style={{left,top,width,height}} className={'c-prop '+kind} aria-label={['窗边','工作桌','茶歇','读书'][n]} title={['看看窗外','回到工位','喝杯茶','读一会书'][n]} onClick={e=>{
       e.stopPropagation();interact(i,seat,n,['窗边 · 梳理项目','工作桌 · 安排任务','茶歇 · 休息片刻','翻阅项目资料'][n])
      }}/>})}
      {r.people.map((w,j)=>{
       const echo=routes.has(i+'::'+w.key)
       const id=actorKey(r,j)
       return <button key={id} className="c-person" data-echo={echo?'yes':undefined} data-cast={standard?'standard':'chibi'} data-face={w.face} data-uuid={id} data-chosen={chosen===id?'yes':undefined} data-skin={r.skin} data-idx={i} data-slot={j} data-phase={ambient?'resident':w.phase} data-state={w.action} data-pair={r.people.length>1?'yes':'no'}
        aria-label={w.key==='resident'?'房间伙伴':w.model+' · '+w.seat+' · '+actionName(w)} title={(echo?'跨项目分身 · 仅作展示　':'')+personaOf(w.face).name+' · '+personaOf(w.face).trait+'　'+personLabel(w)+(w.effort?' · '+w.effort:'')+'　'+(w.key==='resident'?'':actionName(w))+'　拖到同伴身上互动 · 右键更多'}
        onPointerDown={e=>{if(e.button===0&&e.pointerType==='mouse'&&!silent){
         e.currentTarget.setPointerCapture(e.pointerId);dragging.current={id:e.pointerId,x:e.clientX,y:e.clientY,moving:false}
        }}}
        onPointerMove={e=>dragTo(e,id)} onPointerUp={e=>dragTo(e,id,true)}
        onLostPointerCapture={()=>{dragging.current=null;if(marker.current)marker.current.hidden=true}}
        onClick={e=>{e.stopPropagation();if(performance.now()<ignoreTap.current)return;interact(i,j)}} onContextMenu={e=>showMenu(e,'person',i,id)}>
         <span className="c-art" data-sheet={sprite(w.face,standard)}/>
         <span className="c-object"><i/></span><span className="c-origin">{r.title} 来访</span>
        </button>})}
      <span className="c-exchange" data-rendezvous={i} aria-hidden="true"/>
      {prefs.labels&&<div className="c-plates">{r.people.map((w,j)=><button key={w.key} data-doing={w.phase==='busy'?plateKind(w.action):undefined} onClick={e=>{e.stopPropagation();interact(i,j)}} onContextMenu={e=>showMenu(e,'person',i,actorKey(r,j))}>{w.key==='resident'?'房间伙伴':(routes.has(i+'::'+w.key)?'分身 · ':'')+personLabel(w)+' · '+actionName(w)}</button>)}</div>}
     </article>
    })}
    {rooms.length===3&&<button style={{left:1230,top:501,marginTop:'var(--step)'}} className="c-vacant" onClick={()=>panelFor('create')}>＋ 添加项目</button>}
   </div>
   {!rooms.length&&<button className="c-empty" onClick={()=>panelFor('create')}>添加第一个项目</button>}
  </div>
  {port.dock?createPortal(group,port.dock):drawer&&group}
  <div className="c-bottom" inert={modal||switching}>
    <button disabled={!pos} onClick={()=>go(page-1)} aria-label="上一页">‹</button>
    <button onClick={()=>panelFor('projects')}>{Math.min(page+1,pages)} / {pages} 层</button>
    <button disabled={page>=pages-1} onClick={()=>go(page+1)} aria-label="下一页">›</button>
    <span className="c-flex"/>{chosen?<button className="c-hint" onClick={e=>showMenu(e,'person',sel,chosen)}>角色互动　›</button>:<small className="c-hint">点人物互动　·　拖动串门　·　滚轮缩放</small>}<span className="c-flex"/>
    {!port.dock&&room&&<button onClick={()=>center(sel)}>群聊</button>}
    <button aria-label="缩小" onClick={()=>camera.current?.zoom(.8)}>−</button><button ref={meter} onClick={home} title="全景">100%</button><button aria-label="放大" onClick={()=>camera.current?.zoom(1.25)}>＋</button>
  </div>
  {menu&&<div ref={popup} role="menu" className="c-menu" onContextMenu={e=>e.preventDefault()} onKeyDown={e=>{
   if(e.key==='ArrowUp'||e.key==='ArrowDown'){e.preventDefault();const a=Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));a[(a.indexOf(e.target as HTMLButtonElement)+(e.key==='ArrowUp'?-1:1)+a.length)%a.length]?.focus()}
  }}>{renderMenu(menu)}</div>}
  {modal&&<div className="c-veil" onMouseDown={e=>{if(e.target===e.currentTarget&&panel!=='task'&&panel!=='guide')close()}}><div className={'c-box '+(panel==='task'?'c-taskbox':'')} role="dialog" aria-modal="true" aria-label={panelTitles[panel]}>
    <div className="c-drawer-head"><strong>{panelTitles[panel]}</strong><button disabled={!!pending} onClick={close} aria-label="关闭">×</button></div>
    {dialogBody()}
  </div></div>}
 </div>
}
