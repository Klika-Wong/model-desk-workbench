import {section} from './atrium'
import {geo,H,W} from './director'
type P={x:number;y:number}
type View=P&{s:number}
const cap=(x:number,a:number,b:number)=>Math.max(a,Math.min(x,b))
export class Camera{
 view:View={x:0,y:0,s:1};target:View|null=null;raf=0;focus=-1;back:View|null=null
 up=0;extra=0
 offset(i:number){return this.up+(i>1?this.extra:0)}
 percent=0;cover=0;w=1;h=1;fit=1;sceneW=1;sceneH=1;still=false;count=1
 points=new Map<number,P>();drag?:P&{from:View;last:P;t:number;v:P;live:boolean}
 pinch?:P&{d:number};block=0
 private wheelFrame=0
 private wheelView?:View
 private wheelOrigin?:P
 private settleTimer=0
 private lastMeter=-Infinity
 private tiny?:boolean
 private near?:boolean
 observer:ResizeObserver;ctl=new AbortController()
 constructor(public box:HTMLElement,public world:HTMLElement,public update:(s:number)=>void,public adjust?:(extra:number,up:number)=>void){
  this.observer=new ResizeObserver(()=>this.resize())
  this.observer.observe(box)
  const opt={signal:this.ctl.signal}
  box.addEventListener('wheel',e=>{
    e.preventDefault()
    if(!e.deltaY)return
    // During one wheel burst the viewport stays fixed. The world beneath it
    // moves, but measuring the viewport after every move forces a layout.
    const r=this.wheelOrigin??=box.getBoundingClientRect()
    const pt={x:e.clientX-r.x,y:e.clientY-r.y}
    const f=Math.exp(cap(-e.deltaY*(e.deltaMode?16:1)*.00155,-.32,.32))
    const goal=this.scaled(this.wheelView||this.target||this.view,f,pt,pt)
    if(this.wheelFrame)this.wheelView=goal
    else{
     cancelAnimationFrame(this.raf);this.target=null
     this.paint(goal,true)
     this.wheelFrame=requestAnimationFrame(this.flushWheel)
    }
    clearTimeout(this.settleTimer)
    this.settleTimer=window.setTimeout(()=>this.endWheel(true),140)
  },{...opt,passive:false})
  box.addEventListener('pointerdown',e=>{
   if(e.button!==0||this.points.size>=2||(e.pointerType==='mouse'&&(e.target as Element).closest('.c-person')))return
   this.endWheel(true)
   const pt=this.point(e);this.points.set(e.pointerId,pt)
   if(this.points.size===2){
    this.stop();this.pinch=this.pair();this.drag=undefined
    this.points.forEach((_,id)=>box.setPointerCapture(id))
   }else this.drag={...pt,from:this.view,last:pt,t:performance.now(),live:false,v:{x:0,y:0}}
  },opt)
  window.addEventListener('pointermove',e=>{
   if(!this.points.has(e.pointerId))return
   const pt=this.point(e);this.points.set(e.pointerId,pt)
   if(this.pinch&&this.points.size===2){
    const n=this.pair();this.zoom(n.d/this.pinch.d,n,this.pinch,true);this.pinch=n;return
   }
   const d=this.drag
   if(!d)return
   const dx=pt.x-d.x,dy=pt.y-d.y
   if(!d.live&&Math.hypot(dx,dy)<5)return
   if(!d.live){d.live=true;this.stop();d.from=this.view;box.setPointerCapture(e.pointerId);box.classList.add('c-drag')}
   const t=performance.now(),dt=Math.max(9,t-d.t)
   d.v={x:cap((pt.x-d.last.x)/dt,-1.65,1.65),y:cap((pt.y-d.last.y)/dt,-1.65,1.65)}
   d.last=pt;d.t=t
   this.paint(this.limit({x:d.from.x+dx,y:d.from.y+dy,s:d.from.s},.28))
  },opt)
  const up=(e:PointerEvent)=>{
   if(!this.points.delete(e.pointerId))return
   if(this.pinch||this.drag?.live)this.block=performance.now()+125
   const d=this.drag
   if(d?.live){
    const coast=performance.now()-d.t<90?105:0
    this.move(this.limit({x:this.view.x+d.v.x*coast,y:this.view.y+d.v.y*coast,s:this.view.s}),340)
   }
   this.pinch=undefined;this.drag=undefined;box.classList.remove('c-drag')
   for(const p of this.points.values())this.drag={...p,from:this.view,last:p,t:performance.now(),live:false,v:{x:0,y:0}}
  }
  window.addEventListener('pointerup',up,opt);window.addEventListener('pointercancel',up,opt)
  box.addEventListener('click',e=>{if(performance.now()<this.block){e.stopPropagation();e.preventDefault()}},{...opt,capture:true})
 }
 point(e:PointerEvent){const r=this.box.getBoundingClientRect();return {x:e.clientX-r.x,y:e.clientY-r.y}}
 pair(){const [a,b]=Array.from(this.points.values());return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,d:Math.max(5,Math.hypot(a.x-b.x,a.y-b.y))}}
 private flushWheel=()=>{
  this.wheelFrame=0
  if(this.wheelView){const p=this.wheelView;this.wheelView=undefined;this.paint(p,true)}
 }
 private endWheel(commit:boolean){
  if(!this.wheelOrigin)return
  clearTimeout(this.settleTimer);cancelAnimationFrame(this.wheelFrame)
  this.wheelFrame=0;this.wheelOrigin=undefined
  const p=this.wheelView;this.wheelView=undefined
  if(commit){if(p)this.paint(p);else this.indicators(this.view,false)}
 }
 stop(){cancelAnimationFrame(this.raf);this.target=null;this.endWheel(false)}
 dispose(){this.stop();this.observer.disconnect();this.ctl.abort()}
 resize(){
  this.cover=this.box.parentElement?.querySelector<HTMLElement>('.c-drawer')?.offsetWidth||0;this.w=this.box.clientWidth;this.h=this.box.clientHeight
  const {w,h,extra,apron,up}=section(this.w,this.h,this.count)
  this.sceneW=w;this.sceneH=h;this.extra=extra;this.up=up
  this.world.style.height=h+'px'
  this.world.style.setProperty('--up',up+'px')
  this.world.style.setProperty('--step',extra+'px')
  this.world.style.setProperty('--apron',apron+'px')
  this.adjust?.(extra,up)
  this.fit=Math.min(this.w/(w+18),this.h/(h+14))
  if(this.fit<.01)return
  this.back=null
  this.focus>=0?this.enter(this.focus,false):this.home(false)
 }
 base(){return {x:(this.w-this.sceneW*this.fit)/2,y:(this.h-this.sceneH*this.fit)/2,s:this.fit}}
 home(smooth=true,back=false){
  this.focus=-1
  this.move(back&&this.back?this.back:this.base(),smooth?395:0);this.back=null
 }
 enter(i:number,smooth=true){
  if(this.focus<0&&smooth)this.back=this.view
  this.focus=i
  const b=geo(i),w=this.w-this.cover,s=Math.min(w/(W+48),this.h/(H+84))
  const top=Math.max(44,Math.min(51+this.up,this.h/(2*s)-(H*.5-17)-8))
  const bottom=Math.max(0,Math.min(this.extra-this.up,this.h/(2*s)+(H*.5-17)-H))
  this.world.style.setProperty('--close-sign',top+'px')
  this.world.style.setProperty('--close-floor',bottom+'px')
  this.move({s,x:w/2-s*(b.x+W*.5),y:this.h/2-s*(b.y+this.offset(i)+H*.5-17)},smooth?450:0)
 }
 limit(p:View,rubber=0){
  const ax=(x:number,span:number,scene:number)=>{
   const c=(span-scene*p.s)/2,leeway=Math.max(0,-c)+Math.min(62,Math.max(0,p.s/this.fit-1)*64)
   const q=cap(x,c-leeway,c+leeway)
   return q+cap((x-q)*rubber,-96,96)
  }
  return {s:p.s,x:ax(p.x,this.w,this.sceneW),y:ax(p.y,this.h,this.sceneH)}
 }
 private scaled(p:View,f:number,pt:P,old:P){
  const s=cap(p.s*f,this.fit,this.fit*3.25)
  return this.limit({s,x:pt.x-(old.x-p.x)*s/p.s,y:pt.y-(old.y-p.y)*s/p.s})
 }
 zoom(f:number,pt:P={x:this.w/2,y:this.h/2},old=pt,instant=false){
  this.move(this.scaled(this.wheelView||this.target||this.view,f,pt,old),instant?0:135)
 }
 move(goal:View,ms:number){
  this.stop()
  if(!ms||this.still){this.paint(goal);return}
  const t=performance.now(),from=this.view;this.target=goal
  const step=(now:number)=>{
   const u=cap((now-t)/ms,0,1),f=1-(1-u)**3*(1+1.3*u)
   this.paint({s:from.s+(goal.s-from.s)*f,x:from.x+(goal.x-from.x)*f,y:from.y+(goal.y-from.y)*f})
   if(u<1)this.raf=requestAnimationFrame(step)
   else{this.target=null;this.paint(goal)}
  }
  this.raf=requestAnimationFrame(step)
 }
 paint(p:View,rolling=false){
  this.view=p
  this.world.style.transform='matrix('+p.s+',0,0,'+p.s+','+p.x+','+p.y+')'
  this.indicators(p,rolling)
 }
 private indicators(p:View,rolling:boolean){
  // Keep room names and badges at one layout size through a wheel
  // crossover. Only the meter is sampled; pose and gesture clocks are independent.
  if(!rolling){
   const tiny=p.s<.53,near=this.focus>=0||p.s>1.05
   if(tiny!==this.tiny)this.box.classList.toggle('c-tiny',this.tiny=tiny)
   if(near!==this.near)this.box.classList.toggle('c-near',this.near=near)
  }
  const t=performance.now()
  if(rolling&&t-this.lastMeter<85)return
  this.lastMeter=t
  const percent=Math.round(p.s/this.fit*100)
  if(percent!==this.percent){this.percent=percent;this.update(percent)}
 }
}