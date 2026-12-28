import {atDesk,dismiss,proximity,releaseCell,turn,type Observer} from './attention'
import {links,pathAt,callRoute,boardingY,type Passage} from './atrium'
import {rig} from './rig'
// One clock drives contact points, pose frames, waypoints and furniture layers.
// Never mutate the model or assign work here. All coordinates are in design pixels.
import {aroundTable,ground,seatY,station,footprint} from './scene'
import type {Pref,Cabin} from './model'
import {captions,invitation,type SceneKind} from './exchange'
import {ContactScene,placement,soloPose} from './contact'
import {clearDuty,paintDuty,actorTrait,specialties} from './cast'
import {personaOf} from './persona'
export const W=780,H=404, GAP=110, ROW=470
export function geo(i:number){return {x:44+(i%2)*(W+GAP),y:69+Math.floor(i/2)*ROW}}
export const shaft=44+W+GAP/2
const lenses=rig.grid.frames
export type Point={x:number;y:number}
type Leg=Point&{kind:string;hold:number;room:number}
type Actor=Observer&{pendingSheet?:HTMLImageElement;dutyArt?:HTMLImageElement;solo?:HTMLImageElement;cast?:string;geometry?:string;z?:number;visit?:boolean;el:HTMLButtonElement;art:HTMLElement;key:string;i:number;j:number;route:Leg[];home:Point;point:Point;persona:ReturnType<typeof personaOf>;
 time:number;dist:number;wait:number;cycle:number;pose:string;state:string;at:number;room:number;auto:boolean;last:string;seed:number}
type Meeting={scene:ContactScene;a:Actor;b:Actor;room:number;kind:SceneKind;fx:HTMLElement;left:boolean;time:number;beat:number}
const clamp=(n:number,a:number,b:number)=>Math.max(a,Math.min(b,n))
const frames:Record<string,number>={wave:3,jump:4,nod:7,nap:5,look:0,work:7,book:6,tea:6,meet:3,stretch:4,sleep:5,scan:8,photo:6,think:0,typing:7,inspect:8,lift:0,land:4,alert:8}
const activity=['wave','jump','nod','nap','look','work','book','tea','meet','stretch']
function loc(i:number,x:number,y:number){const b=geo(i);return {x:x+b.x,y:y+b.y}}
function seat(i:number,j:number,pair:boolean){return loc(i,pair?(j?500:284):391,seatY)}
export class Director{
 units=new Map<string,Actor>()
 meetings=new Map<number,Meeting>()
 observed=new Set<string>()
 // Keep one small record per visible room. A change of cast, participants
 // or project starts a new sequence; status refreshes never reset it.
 sequence=new Map<number,{pair:string;turn:number;lead:string}>()
 lastCue=new Map<number,number>()
 extra=0;up=0
 private liftY=0
 private turn=0
 private wanderer=''
 private call?:Passage
 private setCar(offset:number){
  this.liftY=offset
  const car=this.root.querySelector<HTMLElement>('.c-lift')
  if(car)car.style.transform='translateY('+Math.round(offset*(1+this.extra/ROW))+'px)'
 }
 resize(extra:number,up:number){
  this.extra=extra;this.up=up
  this.root.style.setProperty('--boarding',boardingY+'px')
  this.setCar(this.liftY)
  for(const u of this.units.values())if(u.room!==u.i||u.pose==='lift')this.paint(u)
 }
 // The bell never queues real work. Ignore extra taps during a trip.
 ring(){
  if(this.focus>=0||this.paused||this.reduced()||this.budget!=='normal'||!this.react||
     this.elevator||this.meetings.size||this.delivery||this.call||this.queue.size)return
  const options=this.passages.filter(p=>!p.ambient||this.companion(p.from,true))
  const p=callRoute(options,this.passIndex)
  if(!p)return
  this.call=p;this.passAt=this.elapsed
  this.corridor()
  this.call=undefined
  this.wakeNow()
 }
 passages:Passage[]=[];passAt=3600;passIndex=0
 delivery?:{p:Passage;started:number;duration:number;runner:HTMLElement}
 focus=-1;socialAt=21500
 elapsed=0;last=0;raf=0;timer=0;stopped=false;paused=false;budget='normal';react=true
 queue=new Map<string,number>()
 elevator='';media=matchMedia('(prefers-reduced-motion: reduce)')
 constructor(public root:HTMLDivElement){
  document.addEventListener('visibilitychange',this.resume)
  this.media.addEventListener('change',this.resume)
 }
 dispose(){
  for(const m of this.meetings.values())m.scene.release()
  this.endDelivery()
  this.meetings.clear()
  for(const u of this.units.values()){releaseCell(u);clearDuty(u);u.solo=undefined}
  this.units.clear();this.queue.clear();this.passages=[];this.observed.clear();this.sequence.clear()
  this.stopped=true;clearTimeout(this.timer);cancelAnimationFrame(this.raf)
  document.removeEventListener('visibilitychange',this.resume)
  this.media.removeEventListener('change',this.resume)
 }
 sync(p:Pref,paused:boolean,rooms:Cabin[]=[],focus=-1){
  if(focus!==this.focus)this.deferSocial()
  this.focus=focus
  const park=(this.budget!==p.motion&&p.motion==='quiet')||(this.react&&!p.reactions)
  this.paused=paused;this.budget=p.motion;this.react=p.reactions
  const seen=new Set<string>()
  this.root.querySelectorAll<HTMLButtonElement>('.c-person').forEach(el=>{
   const {uuid:key='',state='',phase='',idx,slot}=el.dataset,i=Number(idx),j=Number(slot)
   seen.add(key)
   const home=phase==='resident'?loc(i,390,335):seat(i,j,el.dataset.pair==='yes')
   const prev=this.units.get(key)
   if(prev&&prev.cast!==el.dataset.cast){releaseCell(prev);this.interrupt(prev);prev.cast=el.dataset.cast;this.paint(prev)}
   if(prev&&prev.el===el&&prev.i===i&&prev.home.x===home.x&&this.meetings.has(prev.room)&&!prev.auto&&state!=='waiting'&&phase==='busy'&&prev.state.startsWith('busy/')&&prev.persona===personaOf(el.dataset.face)){
    prev.state=phase+'/'+state+'/'+el.dataset.face
    return
   }
   const changed=phase+'/'+state+'/'+el.dataset.face
   if(!prev||prev.el!==el||prev.i!==i||prev.state!==changed||prev.home.x!==home.x){
    if(prev){releaseCell(prev);clearDuty(prev);this.interrupt(prev)}
    let seed=17
    for(const c of key)seed=(seed*31+c.charCodeAt(0))%7919
    const u:Actor={el,key,cast:el.dataset.cast,art:el.querySelector('.c-art')!,i,j,time:0,dist:0,state:changed,home,room:i,point:{...home},wait:0,pose:'',cycle:0,at:0,auto:true,route:[],last:'',seed,persona:personaOf(el.dataset.face)}
    if(this.elevator===key)this.elevator=''
    this.units.set(key,u);this.reset(u)
   }
  })
  for(const [key,u] of this.units)if(!seen.has(key)){releaseCell(u);clearDuty(u);this.interrupt(u);this.units.delete(key);this.queue.delete(key);if(this.elevator===key)this.elevator=''}
  if(park||this.reduced())for(const u of this.units.values())this.reset(u)
  this.passages=Array.from(links(rooms).values())
  if(this.delivery){
   const {p}=this.delivery
   if(focus>=0||park||this.reduced()||!this.passages.some(q=>q.face===p.face&&q.from===p.from&&q.to===p.to&&q.ambient===p.ambient))this.endDelivery()
  }
  this.observe(rooms)
  if(!this.raf||paused||this.reduced()||park)this.resume()
 }
 // Inputs should never wait behind the next ambient timer. Keep a single
 // animation callback and the existing timeline, including active meetings.
 private wakeNow(){
  if(this.stopped||this.paused||this.reduced()||document.hidden)return
  clearTimeout(this.timer);cancelAnimationFrame(this.raf)
  this.raf=requestAnimationFrame(this.tick)
 }
 respond(key:string){
  const u=this.units.get(key)
  if(!u||this.stopped||this.paused||this.reduced())return
  if(!this.raf)this.last=0
  this.wakeNow()
  if(this.meetings.has(u.room)||this.elevator===key){u.waitingForLook=true;return}
  this.lookAtUser(u)
 }
 private lookAtUser(u:Actor){
  turn(u,this.elapsed)
  this.paint(u)
 }
 private noticeWalkers(){
  if(!this.react||this.budget!=='normal')return
  for(const w of this.units.values()){
   if(w.pose!=='walk'||!w.route.length||w.attention||this.meetings.has(w.room))continue
   const target=w.route[0]
   for(const u of this.units.values()){
    // During the final leg from the lift w.room still refers to the origin.
    if(u===w||(u.room!==w.room&&u.room!==target.room)||this.meetings.has(u.room)||u.route.length||u.pose==='lift'||u.pose==='jump'||u.pose==='special'||u.el.dataset.act)continue
    if(u.point.y!==geo(u.room).y+seatY&&u.pose!=='look')continue
    if(target.room!==w.room&&u.room===target.room&&Math.abs(w.point.x-geo(u.room).x-W/2)>W/2)continue
    proximity(u,this.elapsed,w.key,w.point.x-u.point.x,w.point.y-u.point.y,target.x-w.point.x,target.y-w.point.y)
   }
  }
 }
 reduced(){return this.budget==='still'||this.media.matches}
 resume=()=>{
  clearTimeout(this.timer);cancelAnimationFrame(this.raf);this.raf=0;this.last=0
  if(this.reduced()){this.endDelivery();for(const u of this.units.values())this.reset(u)}
  if(!(this.paused||document.hidden||this.stopped||this.reduced()))this.raf=requestAnimationFrame(this.tick)
 }
 reset(u:Actor){
  this.interrupt(u)
  if(this.elevator===u.key)this.elevator=''
  this.queue.delete(u.key);delete u.el.dataset.queued;delete u.el.dataset.trip
  u.route=[];u.point={...u.home};u.room=u.i;u.cycle=0;u.auto=true
  const firstWait=u.el.dataset.phase==='resident'?2360+u.seed%340:800+u.seed%2000
  this.pose(u,this.defaultPose(u),firstWait)
  this.paint(u)
 }
 defaultPose(u:Actor){
  if(u.el.dataset.phase==='idle')return 'sleep'
  if(u.el.dataset.phase==='resident')return 'look'
  const a=u.el.dataset.state||''
  return ({image:'photo',read:'book',edit:'typing',code:'typing',review:'inspect',returned:'return',search:'scan',waiting:'alert'} as Record<string,string>)[a]||'work'
 }
 pose(u:Actor,pose:string,wait:number){
  u.pose=pose;u.wait=wait;u.time=0
  u.el.dataset.pose=pose
 }
 enqueue(u:Actor,room:number,x:number,y:number,kind:string,hold:number){
  const b=geo(room)
  const start=u.route.at(-1)||u.point
  const target=y===seatY?{x,y}:ground(x,y)
  const path=aroundTable({x:start.x-b.x,y:start.y-b.y},target)
  for(const p of path){
   const end=p===target
   u.route.push({...loc(room,p.x,p.y),kind:end?kind:'turn',hold:end?hold:0,room})
  }
 }
 homeward(u:Actor,hold:number){
  this.enqueue(u,u.i,u.home.x-geo(u.i).x,u.home.y-geo(u.i).y,this.defaultPose(u),hold)
 }
 // One shared timeline per meeting. Both actors must reach their mark before
 // either presents a prop. Only this Director advances the timeline.
 available(u:Actor){
  return u.key!==this.elevator&&!this.queue.has(u.key)&&u.el.dataset.state!=='waiting'
   &&(u.el.dataset.phase==='busy'||u.el.dataset.phase==='resident')
 }
 partner(key:string){
  const a=this.units.get(key)
  if(!a||!this.available(a))return
  return [...this.units.values()].find(b=>a!==b&&a.room===b.room&&this.available(b))
 }
 pairKey(a:Actor,b:Actor){
  return JSON.stringify([a,b].map(u=>[u.key,u.el.dataset.face,u.el.dataset.cast]).sort(([x],[y])=>(x||'').localeCompare(y||'')))
 }
 suggestion(key:string){
  const a=this.units.get(key),b=this.partner(key)
  if(!a||!b)return
  const pair=this.pairKey(a,b),seq=this.sequence.get(a.room)
  const turn=seq?.pair===pair?seq.turn:0
  const first=a.el.dataset.face||'',second=b.el.dataset.face||''
  const classic=(first==='chatgpt'&&second==='claude')||(first==='claude'&&second==='chatgpt')
  if(classic&&turn%4<2){
   const kind=invitation(true,turn)
   return {kind,label:captions[kind],other:b.key,lead:key,pair,turn}
  }
  // Consecutive invitations hand the lead to the other person. The pair
  // chooses the activity; switching projects never alters a real job.
  const lead=seq?.pair===pair&&seq.lead===a.key?b:a
  return {kind:'signature' as const,label:actorTrait(lead.el.dataset.face||''),other:b.key,lead:lead.key,pair,turn}
 }
 invite(key:string,other?:string){
  const a=this.units.get(key),choice=this.suggestion(key)
  if(!a||!choice||other&&choice.other!==other)return false
  const b=this.units.get(choice.other)!
  if(!this.begin(choice.lead===a.key?a:b,choice.lead===a.key?b:a,choice.kind))return false
  this.sequence.set(a.room,{pair:choice.pair,turn:choice.turn+1,lead:choice.lead})
  return true
 }
 dropTarget(key:string,x:number,y:number){
  const b=this.partner(key)
  if(b&&Math.abs(b.point.x-x)<82&&y<=b.point.y+8&&y>=b.point.y-203)return b
 }
 dropOn(key:string,x:number,y:number){
  const b=this.dropTarget(key,x,y)
  return !!b&&this.invite(key,b.key)
 }
 begin(a:Actor,b:Actor,kind:SceneKind){
  if(this.reduced()||this.paused||this.stopped||a===b||a.room!==b.room||!this.available(a)||!this.available(b))return false
  const room=a.room
  const fx=this.root.querySelector<HTMLElement>('[data-rendezvous="'+room+'"]')
  if(!fx)return false
  this.interrupt(a);this.interrupt(b)
  if(this.meetings.has(room))return false
  const left=a.point.x<=b.point.x
  const marks=placement(kind,a.el,b.el)
  const scene=new ContactScene(fx,kind,left,a.el,b.el)
  const meeting={a,b,room,kind,fx,left,time:0,beat:-1,scene}
  this.meetings.set(room,meeting)
  this.socialAt=this.elapsed+90000
  for(const u of [a,b]){
   u.route=[];u.wait=0;u.auto=false;u.at=0
   delete u.el.dataset.reaction
   const offset=u===a?marks.a:marks.b
   this.enqueue(u,room,390+((a===u)===left?-offset:offset),333,'look',0)
  }
  this.wakeNow()
  return true
 }
 interrupt(u:Actor){
  dismiss(u)
  const m=this.meetings.get(u.room)
  if(m&&(m.a===u||m.b===u))this.finish(m)
 }
 finish(m:Meeting){
  m.scene.release()
  this.meetings.delete(m.room)
  delete m.fx.dataset.kind;delete m.fx.dataset.beat
  for(const u of [m.a,m.b]){
   delete u.el.dataset.duet;delete u.el.dataset.side
   if(this.units.get(u.key)!==u)continue
   u.route=[];u.wait=0;u.auto=true
   if(u.room===u.i)this.homeward(u,2700)
   else this.pose(u,'wave',500)
  }
 }
 updateMeeting(m:Meeting,dt:number){
  const {a,b,kind,fx,left}=m
  if(a.route.length||b.route.length||!m.scene.ready(dt))return
  m.time+=dt
  const [,start,respondAt,end]=rig.scene.beatsMs
  if(m.time>=end){this.finish(m);return}
  const beat=m.time<start?0:m.time<respondAt?1:2
  m.scene.paint(m.time)
  if(beat===m.beat)return
  m.beat=beat
  if(beat===0){
   a.el.dataset.side=left?'left':'right';b.el.dataset.side=left?'right':'left'
   a.el.dataset.duet=b.el.dataset.duet=kind
   fx.dataset.kind=kind;fx.dataset.direction=left?'right':'left'
   fx.dataset.label=kind==='signature'?actorTrait(a.el.dataset.face||''):captions[kind]
  }
  fx.dataset.beat=String(beat)
  const respond=(u:Actor)=>specialties[u.el.dataset.face||'']?.reply||'nod'
  const poses:Record<SceneKind,string[][]>={
   signature:[['look','look'],['special',respond(b)==='nod'?'nod':'look'],['special','look']],
   greet:[['wave','look'],['meet','meet'],['look',respond(b)]],
   toast:[['wave','look'],['tea','wave'],['tea','tea']],
   readTogether:[['book','look'],['book','nod'],['look','book']],
   assist:[['wave','look'],['book','look'],['look',respond(b)]],
   returned:[['return','look'],['return','look'],['look','book']],
   approved:[['wave','look'],['nod','wave'],['look',respond(b)]]
  }
  const [first,second]=poses[kind][beat]
  this.pose(a,first,0);this.pose(b,second,0)
 }
 // Called on a room refresh, never from an extra poller. Only short-lived,
 // opaque event identifiers are retained, never titles or conversation text.
 observe(rooms:Cabin[]){
  const enabled=!this.paused&&this.react&&this.budget==='normal'&&!this.reduced()&&!document.hidden
  for(const [i,room] of rooms.entries()){
   const cue=room.cue
   if(!cue||room.people.length!==2)continue
   const id=(n:number)=>room.project.path+'::'+room.people[n].key
   const a=this.units.get(id(cue.source)),b=this.units.get(id(1-cue.source))
   if(!a||!b)continue
   const key=JSON.stringify([a.key,b.key,cue.id])
   if(this.observed.has(key))continue
   this.observed.add(key)
   if(this.observed.size>96)this.observed.delete(this.observed.values().next().value!)
   if(!enabled||a.room!==i||b.room!==i)continue
   const meeting=this.meetings.get(i)
   if(cue.kind==='returned'&&meeting&&[meeting.a,meeting.b].every(u=>u===a||u===b))this.finish(meeting)
   if(!a.auto||!b.auto||this.meetings.has(i))continue
   if(this.elapsed-(this.lastCue.get(i)??-Infinity)<12000&&cue.kind==='assist')continue
   if(this.begin(a,b,cue.kind))this.lastCue.set(i,this.elapsed)
  }
 }
 deferSocial(){
  this.socialAt=Math.max(this.socialAt,this.elapsed+20000)
 }
 socialize(){
  if(!this.react||this.budget!=='normal'||this.delivery||this.meetings.size||this.elevator||this.elapsed<this.socialAt)return
  this.socialAt=this.elapsed+5500
  for(const a of this.units.values()){
   if(a.j!==0||a.i!==a.room||a.el.dataset.pair!=='yes'||(this.focus>=0&&a.i!==this.focus))continue
   const b=this.partner(a.key)
   if(!b||a.attention||b.attention||b.i!==a.i||!a.auto||!b.auto||a.route.length||b.route.length)continue
   if(a.pose!==this.defaultPose(a)||b.pose!==this.defaultPose(b))continue
   const seq=this.sequence.get(a.room)
   const source=seq?.pair===this.pairKey(a,b)&&seq.lead===a.key?b:a
   if(this.invite(source.key))break
  }
 }
 walk(u:Actor,x:number,y:number){
  if(this.elevator===u.key)return
  this.deferSocial()
  this.interrupt(u)
  this.wakeNow()
  u.route=[];u.wait=0;u.auto=false
  this.enqueue(u,u.room,x,y,'look',1400)
 }
 floor(i:number,x:number,y:number){
  if(this.reduced())return
  const b=[...this.units.values()].filter(u=>u.room===i&&u.key!==this.elevator).sort((a,b)=>Math.abs(a.point.x-geo(i).x-x)-Math.abs(b.point.x-geo(i).x-x))
  if(b[0])this.walk(b[0],x,y)
 }
 inspectSite(key:string){
  const u=this.units.get(key)
  if(!u||this.reduced()||this.elevator===key)return
  this.wakeNow()
  this.deferSocial()
  this.interrupt(u)
  u.route=[];u.auto=false;u.wait=0
  this.enqueue(u,u.room,670,330,'look',2850)
 }
 play(key:string,n:number){
  const u=this.units.get(key);if(!u||this.reduced()||this.elevator===key)return
  this.wakeNow()
  this.deferSocial()
  this.interrupt(u)
  u.route=[];u.auto=false
  const kind=activity[n]||'wave'
  if(n===10){
   u.wait=0;this.enqueue(u,u.room,390,333,'special',2500)
   return
  }
  if(kind==='meet'){
   const other=this.partner(key)
   if(other&&this.begin(u,other,'greet'))return
  }
  const scene=station(Number(u.el.dataset.skin))
  const positions:Record<string,Point>={...scene.stops,nap:{x:391,y:seatY}}
  const pt=positions[kind]
  if(pt){
   u.wait=0
   const pair=u.el.dataset.pair==='yes'
   const x=pair&&pt.y===seatY?(u.j?503:305):pt.x
   this.enqueue(u,u.room,x,pt.y,kind==='work'?'typing':kind,kind==='nap'?4300:3100)
  }
  else this.pose(u,kind,kind==='stretch'?1200:1070)
 }
 reply(key:string,n:number){
  const u=this.units.get(key)
  if(!u||this.reduced()||this.elevator===key)return
  this.play(key,[0,2,1,9,8][n])
  u.el.dataset.reaction=['♪','✓','!','…','♡'][n];u.at=this.elapsed+1450
 }
 trip(key:string,to:number){
  const u=this.units.get(key)
  if(!u||this.reduced())return false
  this.deferSocial()
  this.interrupt(u)
  if(this.elevator){
   this.queue.set(key,to);u.el.dataset.queued='true'
   return true
  }
  this.wakeNow()
  const from=u.room
  if(from===to){this.play(key,0);return true}
  u.el.dataset.trip=String(to)
  this.elevator=key;u.route=[];u.auto=false;u.wait=0
  const lower=from>1
  this.setCar(lower?ROW:0)
  if(u.point.y-geo(from).y<footprint.front)this.enqueue(u,from,from%2?103:677,338,'turn',0)
  const changesFloor=lower!==(to>1)
  u.route.push({x:shaft,y:boardingY+(lower?ROW:0),room:from,kind:changesFloor?'board':'turn',hold:changesFloor?160:0})
  if(changesFloor)u.route.push({x:shaft,y:boardingY+(to>1?ROW:0),room:to,kind:'lift',hold:100})
  this.enqueue(u,to,to%2?184:596,343,'wave',to===u.i?350:1650)
  return true
 }
 next(u:Actor){
  if(!u.auto){
   if(u.room!==u.i){this.pose(u,'look',2100);u.auto=true;return}
   u.auto=true;this.homeward(u,3500);return
  }
  if(u.room!==u.i){if(this.elevator||!this.trip(u.key,u.i))u.wait=600;return}
  const phase=u.el.dataset.phase
  const c=u.cycle++,side=u.j?1:-1,pair=u.el.dataset.pair==='yes'
  if(phase==='idle'){
   // A confirmed resting worker never wanders off on its own.
   this.pose(u,'sleep',4500+u.seed%3500);return
  }
  if(!this.react||this.budget==='quiet'){this.pose(u,this.defaultPose(u),4200);return}
  if(phase==='resident'){
   // Room companions have their own routine. Never synthesize messages or a busy model.
   const k=(Math.floor(c/2)+u.seed+u.i)%5
   const [x,y,kind,hold]=([
    [132,322,'look',2700],[320,seatY,'book',5200],[460,seatY,'tea',2500],
    [390,seatY,'nap',5400],[548,343,'scan',2300]
   ] as const)[k]
   if(c%2)this.pose(u,(['wave','nod','look','stretch','jump'] as const)[k],1090)
   else{
    const stops=station(Number(u.el.dataset.skin)).stops
    const pos=kind==='book'||kind==='tea'?stops[kind]:{x,y}
    this.enqueue(u,u.i,pos.x,pos.y,kind,hold+u.seed%830)
   }
   return
  }
  // Keep the real action readable. No unsolicited conversation, and no
  // idle excursions during a workflow that is waiting for the user.
  const normal=this.defaultPose(u)
  if(normal==='alert'){this.pose(u,normal,4400);return}
  if((c+u.seed%3)%4!==3){
   const hold=3400+u.persona.pace*4+u.seed%820
   if(u.pose===normal&&u.point.x===u.home.x&&u.point.y===u.home.y)u.wait=hold
   else this.homeward(u,hold)
   return
  }
  const habit=u.persona.habit
  if(habit==='look')this.enqueue(u,u.i,pair?390+side*230:120,332,'look',1400)
  else this.pose(u,habit,habit==='tea'?2150:1100)
 }
 advance(u:Actor,dt:number){
  u.time+=dt
  if(u.wait>0){u.wait-=dt;return}
  if(!u.route.length){
   const m=this.meetings.get(u.room)
   if(m&&(m.a===u||m.b===u))return
   this.next(u)
  }
  const leg=u.route[0]
  if(!leg)return
  const dx=leg.x-u.point.x,dy=leg.y-u.point.y,d=Math.hypot(dx,dy)
  const ride=leg.kind==='lift'
  const step=dt*(ride?.37:this.elevator===u.key?.48:.195)
  if(d<=step){
   u.route.shift();u.point={x:leg.x,y:leg.y};u.room=leg.room
   this.pose(u,leg.kind==='board'||ride?'lift':leg.kind==='turn'?'walk':leg.kind,leg.hold)
   if(ride)this.setCar(leg.y-boardingY)
   if(!u.route.length&&this.elevator===u.key){
    this.elevator='';delete u.el.dataset.trip
    if(u.room!==u.i&&this.react&&this.budget==='normal'&&!this.meetings.has(u.room)){
     const host=[...this.units.values()].find(a=>a!==u&&a.room===u.room&&a.i===u.room&&a.auto&&a.pose!=='sleep')
     if(host)this.begin(u,host,'signature')
    }
   }
  }else{
   if(u.pose!==(ride?'lift':'walk'))this.pose(u,ride?'lift':'walk',0)
   u.point.x+=dx/d*step;u.point.y+=dy/d*step;u.dist+=step
   if(ride)this.setCar(u.point.y-boardingY)
   else if(u.el.dataset.dir!==(dx>0?'1':'2'))u.el.dataset.dir=dx>0?'1':'2'
  }
 }
 paint(u:Actor){
  const {el,pose,point,art,time}=u,b=geo(u.i)
  const walking=pose==='walk',sleep=pose==='sleep',lift=pose==='lift'
  const localY=point.y-geo(u.room).y
  let row=walking?Number(el.dataset.dir||1):frames[pose]??0
  // The Claude atlas already contains a complete page turn on row 7.
  if(pose==='book')row=7
  if(u.persona.nativeBook&&pose==='typing')row=6
  let col=walking?Math.floor(u.dist/16)%8:Math.floor(time/(row===4?200:row===3?202:u.persona.pace))%lenses[row]
  const closed=u.persona.sleep??5
  if(sleep)col=closed
  if(pose==='nap')col=Math.min(closed,Math.floor(time/255))
  if(pose==='stretch'){row=4;col=[0,1,2,2,2,1,0][Math.min(6,Math.floor(time/158))]}
  if(pose==='look'&&time%2200>1820){row=8;col=2}
  const desk=localY===seatY&&!walking&&!lift&&pose!=='jump'&&!el.dataset.act&&!el.dataset.duet
  if(!desk)releaseCell(u)
  const resting=desk&&atDesk(u,this.elapsed,()=>this.paint(u))
  if(resting&&(sleep||pose==='nap')){
   if(u.dutyArt||u.pendingSheet)clearDuty(u)
  }else paintDuty(u)
  if(!desk&&u.attention&&pose!=='jump'){
   row=u.attention.side>0?1:u.attention.side<0?2:0
   col=0
  }
  soloPose(u,!this.reduced()&&!this.paused&&!document.hidden)
  const frame=row+'/'+col
  if((!el.dataset.duty||u.pendingSheet)&&!el.dataset.act&&!el.dataset.solo&&frame!==u.last){
   art.style.backgroundPosition=col*100/7+'% '+row*12.5+'%';u.last=frame
  }
  const homeBounds=point.x>=b.x&&point.x<=b.x+W&&point.y>=b.y&&point.y<=b.y+H
  const visit=!homeBounds&&(u.room!==u.i||this.elevator===u.key)
  const seated=localY<footprint.back&&!lift&&homeBounds
  if(el.dataset.depth!==(seated?'rear':'front'))el.dataset.depth=seated?'rear':'front'
  const scale=lift?.615:clamp(.91+(localY-265)*.00115,.9,1.05)
  // The sprites breathe and blink themselves. Keep stationary actors on whole pixels.
  const arc=clamp((time-150)/655,0,1)
  const rise=pose==='jump'?124*arc*(1-arc):0
  const level=lift?clamp((point.y-boardingY)/ROW,0,1):Number(u.room>=2)
  const depthOffset=(level-Number(u.i>=2))*this.extra
  const x=point.x-b.x,y=depthOffset+point.y-b.y-rise
  if(pose==='jump')el.style.setProperty('--rise',rise.toFixed(1)+'px')
  if(u.at&&this.elapsed>u.at){delete el.dataset.reaction;u.at=0}
  // A small weight shift towards the offered object, with the soles held
  // at the same point. No jumping or bouncing during a conversation.
  let lean=0
  if(el.dataset.duet==='signature'){
   const m=this.meetings.get(u.room)
   if(m&&m.b===u&&el.dataset.face!=='ernie'){
    const amount=specialties[el.dataset.face||'']?.reply==='look'?1.6:2.5
    lean=(el.dataset.side==='left'?1:-1)*amount*Math.sin(Math.PI*clamp((m.time-690)/1940,0,1))**2
   }
  }
  const geometry=Math.round(x)+'px,'+Math.round(y)+'px) scale('+scale.toFixed(3)+')'+(lean?' rotate('+lean.toFixed(1)+'deg)':'')
  const z=seated?2:visit?88:7+Math.floor(localY/15)
  if(u.geometry!==geometry||u.z!==z||u.visit!==visit){
   u.geometry=geometry;u.z=z;u.visit=visit
   el.style.transform='translate('+geometry
   el.style.zIndex=String(z)
   el.classList.toggle('c-visitor',visit)
  }
 }
 endDelivery(){
  if(!this.delivery)return
  const {runner:node,p}=this.delivery
  if(node.dataset.dir==='0'&&!this.elevator)this.setCar(p.to>1?ROW:0)
  node.hidden=true;node.style.backgroundImage='';delete node.dataset.route;delete node.dataset.dir
  this.delivery=undefined
 }
 private companion(i:number,ring:boolean){
  return [...this.units.values()].find(u=>u.i===i&&u.room===i&&u.auto&&u.el.dataset.phase==='resident'&&(ring||u.pose!=='nap'))
 }
 corridor(){
  if(!this.react||this.budget!=='normal'||this.focus>=0||this.elevator||this.meetings.size){
   if(this.delivery)this.endDelivery()
   return
  }
  if(!this.delivery){
   if(!this.passages.length||this.elapsed<this.passAt)return
   const p=this.call||this.passages[this.passIndex%this.passages.length]
   this.passIndex++
   if(p.ambient){
    // A free companion actually leaves her seat and meets the neighbour.
    // Only an overlapping live model may produce a translucent copy.
    const guest=this.companion(p.from,!!this.call),host=this.companion(p.to,!!this.call)
    this.passAt=this.elapsed+8000
    if(guest&&host&&this.trip(guest.key,p.to))this.passAt=this.elapsed+64000
    return
   }
   const runner=this.root.querySelector<HTMLElement>('.c-courier')
   if(!runner)return
   const actor=[...this.units.values()].find(u=>u.el.dataset.face===p.face)
   if(!actor)return
   if((p.from>1)!==(p.to>1))this.setCar(p.from>1?ROW:0)
   const sheet=actor.art.dataset?.sheet
   runner.style.backgroundImage=sheet?'url("'+sheet+'")':actor.art.style.backgroundImage
   runner.dataset.route='echo';runner.hidden=false
   this.delivery={p,started:this.elapsed,duration:(p.from>1)===(p.to>1)?6100:8100,runner}
   this.passAt=this.elapsed+49000
  }
  const {p,started,duration,runner}=this.delivery
  const t=(this.elapsed-started)/duration
  if(t>=1){this.endDelivery();return}
  const {x,y,lift,dir}=pathAt(p,t,this.extra,this.up)
  if(lift)this.setCar((y-boardingY-this.up)/(ROW+this.extra)*ROW)
  else if(runner.dataset.dir==='0')this.setCar(p.to>1?ROW:0)
  const frame=Math.floor((this.elapsed-started)/105)%(lift?6:8)
  const cell=frame*100/7+'% '+dir*12.5+'%'
  if(runner.style.backgroundPosition!==cell)runner.style.backgroundPosition=cell
  runner.style.opacity=String(.71*Math.min(1,t*11,(1-t)*11))
  runner.style.transform='translate('+Math.round(x)+'px,'+Math.round(y)+'px) scale('+(lift?.54:.82)+')'
  const side=String(dir)
  if(runner.dataset.dir!==side)runner.dataset.dir=side
 }
 // Software rendering merges distant dirty rectangles. Rotate discretionary
 // walks and blink frames through the visible cast. User input, returns and
 // meetings always advance immediately, even when another room has the turn.
 private spotlight(){
  const cast=[...this.units.values()]
  if(this.elevator||this.delivery||this.meetings.size||cast.some(u=>!u.auto||u.room!==u.i))return
  const old=this.units.get(this.wanderer)
  if(old&&old.auto&&old.route.length&&(this.focus<0||old.room===this.focus))return old
  const choices=cast.filter(u=>u.el.dataset.phase!=='idle'&&(this.focus<0||u.i===this.focus))
  if(!choices.length)return
  // A long-running desk pose should never block the first stroll. Reserve
  // one companion at a time after the overview has settled.
  const arrival=choices.find(u=>u.el.dataset.phase==='resident'&&u.cycle===0)
  if(arrival){this.wanderer=arrival.key;return arrival}
  if(old&&choices.includes(old)&&old.wait>0&&old.pose!==this.defaultPose(old))return old
  for(let n=0;n<choices.length;n++){
   const u=choices[this.turn++%choices.length]
   if(u.route.length||u.wait<=0){
    this.wanderer=u.key
    return u
   }
  }
  if(old&&choices.includes(old))return old
 }
 tick=(t:number)=>{
  if(this.stopped||document.hidden||this.paused||this.reduced())return
  const dt=this.last?Math.min(500,t-this.last):16
  this.elapsed+=dt;this.last=t
  if(!this.elevator&&this.queue.size){
   const [key,to]=this.queue.entries().next().value!
   this.queue.delete(key)
   const u=this.units.get(key)
   if(u){delete u.el.dataset.queued;this.trip(key,to)}
  }
  this.noticeWalkers()
  this.socialize()
  this.corridor()
  for(const m of this.meetings.values())this.updateMeeting(m,dt)
  const lead=this.spotlight()
  let fast=this.meetings.size>0||!!this.delivery,awake=false
  let looking=false
  for(const u of this.units.values()){
   if(u.waitingForLook&&!this.meetings.has(u.room)&&this.elevator!==u.key)this.lookAtUser(u)
   if(u.attention){
    if(this.elapsed<u.attention.until){
     this.paint(u);fast=true;awake=true;looking=true;continue
    }
    dismiss(u);this.paint(u)
   }
   if(this.budget==='quiet'&&u.auto&&!this.elevator&&u.room===u.i&&!u.route.length)continue
   if(u!==lead&&u.auto&&u.room===u.i&&!u.at&&!u.route.length&&u.pose===this.defaultPose(u)){
    if(u.pose!=='sleep'){
     u.wait=Math.max(0,u.wait-dt)
     awake=true
    }
    continue
   }
   this.advance(u,dt);this.paint(u)
   if(['walk','jump','lift','wave','meet'].includes(u.pose))fast=true
   if(u.pose!=='sleep'||u.route.length||u.at)awake=true
  }
  if(!looking&&this.budget==='quiet'&&[...this.units.values()].every(a=>a.auto&&a.room===a.i&&!a.route.length)){this.raf=0;return}
  if(!awake&&!this.queue.size){this.raf=0;return}
  this.timer=window.setTimeout(()=>{this.raf=requestAnimationFrame(this.tick)},fast?(this.focus<0&&!this.meetings.size?64:38):165)
 }
}
