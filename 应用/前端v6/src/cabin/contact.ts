import {rig,registration} from './rig'
import {performanceArt} from './specialFX'
import type {SceneKind} from './exchange'

/* Full-body cels use foot registration, never a head or face overlay.
   One transparent contact layer exists only while the two actors are on their marks.
   All times here are milliseconds on the Director clock. There is no private timer. */
type Brush=CanvasRenderingContext2D
type Face='chatgpt'|'claude'
type Side=-1|1
const cell=rig.partners.cell, ratio=0.58, width=380, height=238
// (body axis X, soles Y) within each cell. The left/right strides are asymmetric.
const register=rig.partners.pivots
const clamp=(n:number)=>Math.min(1,Math.max(0,n))
const smooth=(x:number)=>{const p=clamp(x);return p*p*(3-2*p)}
function phase(t:number,start:number,end:number){return smooth((t-start)/(end-start))}
const uniquePair=(a:string,b:string)=>(a==='chatgpt'&&b==='claude')||(b==='chatgpt'&&a==='claude')
function anchors(face:Face,kind:SceneKind){
 const dragon=face==='chatgpt'
 if(kind==='toast')return dragon?76:79
 if(kind==='readTogether')return dragon?77:59
 return dragon?71:69
}
export function placement(kind:SceneKind,a:HTMLElement,b:HTMLElement){
 const f=a.dataset.face||'',g=b.dataset.face||''
 const bespoke=kind!=='greet'&&kind!=='signature'&&a.dataset.cast==='standard'&&b.dataset.cast==='standard'&&uniquePair(f,g)
 if(kind==='signature'&&a.dataset.cast==='standard'){
  const reg=registration(f,'special',false)
  if(reg)return {bespoke:false,a:Math.round(Math.min(110,Math.max(72,reg.pinX-91+35))),b:83}
 }
 return {bespoke,a:bespoke?anchors(f as Face,kind):97,b:bespoke?anchors(g as Face,kind):97}
}

// Independent cel sequences: the second character sees the invitation before responding.
export function drawing(face:Face,kind:SceneKind,t:number,initiator:boolean){
 const dragon=face==='chatgpt',offset=dragon?0:1
 if(kind==='toast'){
  const u=t-(initiator?0:135)
  if(u<80||u>2820)return 8+offset
  if(u<750)return offset
  if(u<1490)return 2+offset
  if(u<1710)return offset
  if(u<2460)return 4+offset
  return offset
 }
 if(kind==='readTogether'){
  if(t<(dragon?310:840)||t>(dragon?2750:2320))return 8+offset
  return 6+offset
 }
 if(t<(initiator?620:910)||t>(initiator?1750:2100))return 8+offset
 return 10+offset
}
function actor(c:Brush,img:CanvasImageSource,n:number,x:number,side:Side){
 const [axis,feet]=register[n]
 c.save()
 c.translate(x,0)
 const mirrored=(n%2===0)!==(side===-1)
 if(mirrored)c.scale(-1,1)
 c.drawImage(img,n%4*cell,Math.floor(n/4)*cell,cell,cell,-axis*ratio,-feet*ratio,cell*ratio,cell*ratio)
 c.restore()
}
function oval(c:Brush,x:number,y:number,rx:number,ry:number,fill:string){
 c.beginPath();c.ellipse(x,y,rx,ry,0,0,Math.PI*2);c.fillStyle=fill;c.fill()
}
function path(c:Brush,p:string,fill:string,stroke?:string){
 const shape=new Path2D(p);c.fillStyle=fill;c.fill(shape)
 if(stroke){c.strokeStyle=stroke;c.lineWidth=1.2;c.stroke(shape)}
}
function shine(c:Brush,x:number,y:number,t:number,at:number){
 const f=(t-at)/600
 if(f<0||f>1)return
 c.save();c.translate(x,y)
 const s=Math.sin(Math.PI*f)
 c.globalAlpha=s
 for(let i=0;i<5;i++){
  const a=Math.PI*(1+.25*i),r=5+18*f
  c.save();c.translate(Math.cos(a)*r,Math.sin(a)*r-3);c.scale(s,s)
  path(c,'M0 -6 Q1 -1 4 0 Q1 1 0 6 Q-1 1 -4 0 Q-1 -1 0 -6','#fff3c1','#d5924d')
  c.restore()
 }
 c.restore()
}
function steam(c:Brush,x:number,y:number,t:number){
 c.save();c.translate(x,y)
 for(let j=0;j<2;j++){
  const f=((t+(j+1)*530)%1130)/1130
  c.globalAlpha=.68*Math.sin(Math.PI*f)
  c.beginPath();c.moveTo(j*5-3,-2-f*11)
  c.bezierCurveTo(j*5+4,-8-f*11,j*5-8,-10-f*11,j*5,-17-f*11)
  c.lineWidth=1.55;c.strokeStyle='#fff3d8';c.stroke()
 }
 c.restore()
}
function letter(c:Brush,kind:SceneKind,x:number,y:number,angle:number,t:number){
 c.save();c.translate(x,y);c.rotate(angle)
 const red=kind==='returned'
 const ink=red?'#ae4731':'#237869'
 c.globalAlpha=phase(t,60,235)*(1-phase(t,2730,3020))
 c.shadowColor='#4d2e2a66';c.shadowOffsetY=1.5;c.shadowBlur=3
 const g=c.createLinearGradient(0,-24,0,0)
 g.addColorStop(0,'#fffde6');g.addColorStop(1,'#e5ba7b')
 c.fillStyle=g;c.beginPath();c.roundRect(-19,-24,38,24,2);c.fill();c.shadowBlur=0;c.shadowOffsetY=0
 c.strokeStyle='#765335';c.lineWidth=1.2;c.stroke()
 path(c,'M-18 -23 L0 -9 L18 -23 Z','#fff4d6','#b68450')
 oval(c,0,-10.5,5.1,5.1,ink)
 c.strokeStyle='#fff3cf';c.lineWidth=1.3
 c.stroke(new Path2D(red?'M-3 -11 L0 -14 M-3 -11 L0 -8 M-3 -11 L3 -11 L3 -9':
   kind==='approved'?'M-3 -11 L-1 -9 L3 -13':'M-2 -11 L0 -13 L2 -11 L0 -9 Z'))
 c.restore()
}
export function pass(t:number){
 // The seal is first supported by the sender, then both palms, then the receiver.
 const out=phase(t,520,825),receive=phase(t,1960,2250)
 return {x: -47+39*out+16*phase(t,1040,1650)+39*receive,
  y:-140+3*out-3*receive,angle:-.13*(1-out)+.13*receive}
}
function tailored(c:Brush,img:CanvasImageSource,kind:SceneKind,a:Face,b:Face,from:Side,t:number){
 const da=drawing(a,kind,t,true),db=drawing(b,kind,t,false)
 const xa=from*anchors(a,kind),xb=-from*anchors(b,kind)
 actor(c,img,da,xa,from);actor(c,img,db,xb,from===1?-1:1)
 if(kind==='toast'){
  for(const [n,x] of [[da,xa],[db,xb]]){
   if(n<4)steam(c,n<2?x-Math.sign(x)*19:Math.sign(x)*11,-162,t)
  }
  shine(c,0,-164,t,945)
 }else if(kind==='readTogether'){
  // A glint follows the exact line the reader indicates.
  if(t>900&&t<2290){
   const sign=a==='chatgpt'?-from:from
   const p=phase(t,980,2060)
   c.save();c.globalAlpha=Math.sin(Math.PI*clamp((t-900)/1390))
   const x=sign*(3+11*p),y=-150-5*p
   oval(c,x,y,5,3,'#ffd77055');oval(c,x,y,1.6,1.6,'#fff5be');c.restore()
  }
 }else{
  const {x,y,angle}=pass(t)
  letter(c,kind,-from*x,y,-from*angle,t)
  if(kind==='approved')shine(c,-from*53,-171,t,2140)
 }
}
// Other casts retain their own proportions. A shared table provides a contact
// surface even when we don't have reliable finger positions for a costume.
function table(c:Brush,t:number){
 const f=phase(t,0,330)*(1-phase(t,2740,3090))
 c.globalAlpha=f
 oval(c,0,-2,53,8,'#25162a50')
 const metal='#f8c790',shade='#563739'
 path(c,'M-5 -71 L5 -71 L8 -24 Q8 -13 34 -10 L36 -4 Q0 -8 -36 -4 L-34 -10 Q-8 -13 -8 -24 Z','#906045',shade)
 path(c,'M-3 -63 L-1 -63 L-1 -22 L-13 -12 L-5 -22 Z',metal)
 oval(c,0,-63,11,4,metal);oval(c,0,-21,10,3,metal)
 const wood=c.createLinearGradient(-56,0,56,0)
 wood.addColorStop(0,'#5a3633');wood.addColorStop(.4,'#bd7852');wood.addColorStop(1,'#67403c')
 c.fillStyle=wood;c.beginPath();c.roundRect(-57,-76,114,14,7);c.fill()
 oval(c,0,-75,57,12,shade);oval(c,0,-76,56,11,metal)
 oval(c,0,-76,53,9,'#8b5040');oval(c,0,-76,49,8,'#356967')
 path(c,'M-16 -67 Q0 -65 16 -67 L14 -49 L0 -41 L-14 -49 Z','#31534f',metal)
 path(c,'M0 -59 L4 -54 L0 -49 L-4 -54 Z',metal)
}
function setCup(c:Brush,side:Side,t:number){
 c.save();c.translate(side*24,-76);c.scale(side,1)
 oval(c,0,0,17,3,'#d3af80');oval(c,0,-1,16,2,'#fff6da')
 c.lineWidth=2.7;c.strokeStyle='#f8ce91'
 c.beginPath();c.ellipse(10,-9,5,4,-.4,0,Math.PI*2);c.stroke()
 path(c,'M-11 -14 Q-11 -1 0 -1 Q11 -1 11 -14 Z','#ffefd6','#96613b')
 oval(c,0,-14,11,3,'#ebc48d');oval(c,0,-14,9,1.9,'#a04e26')
 path(c,'M0 -11 L2 -8 L0 -5 L-2 -8 Z',side===1?'#bf7541':'#527d81')
 steam(c,0,-16,t);c.restore()
}
function folio(c:Brush,t:number){
 c.save();c.translate(0,-76)
 for(const side of [-1,1]){
  c.save();c.scale(side,1)
  path(c,'M0 1 L34 -3 L33 -36 Q19 -39 0 -33 Z','#663928','#35202a')
  path(c,'M0 -2 L31 -6 L30 -37 Q16 -37 0 -32 Z','#fff0cd','#dba879')
  c.strokeStyle='#9d7454';c.lineWidth=1.2
  for(let i=0;i<4;i++){c.beginPath();c.moveTo(5,-26+i*5);c.lineTo(26-i%2*5,-29+i*5);c.stroke()}
  c.restore()
 }
 const f=phase(t,940,1930),x=30*Math.cos(Math.PI*f),h=10*Math.sin(Math.PI*f)
 if(f>0&&f<1)path(c,'M0 -2 L'+x+' -6 Q'+x+' -26 '+x+' '+(-37-h)+' Q'+(x*.44)+' '+(-36-h)+' 0 -32 Z','#ffe9ba','#e1b477')
 c.restore()
}
function shared(c:Brush,kind:SceneKind,from:Side,t:number){
 table(c,t)
 if(kind==='toast'){setCup(c,-1,t);setCup(c,1,t);shine(c,0,-110,t,930)}
 else if(kind==='readTogether')folio(c,t)
 else{
  const x=from*(28-56*phase(t,680,2090))
  letter(c,kind,x,-76,x*.002,t)
  if(kind==='approved')shine(c,-from*26,-107,t,1820)
 }
}

let recent:WeakRef<HTMLImageElement>|undefined
function loadSheet(){
 const active=recent?.deref()
 if(active&&(!active.complete||valid(active)))return active
 const image=new Image()
 recent=new WeakRef(image)
 image.decoding='async'
 image.src='./cabin/partners-12.webp'
 void image.decode().catch(()=>{}) // Failed or incomplete sheets never replace an actor.
 return image
}
function valid(img?:HTMLImageElement){
 return !!img?.complete&&img.naturalWidth===1448&&img.naturalHeight===1086
}
// HTMLImageElement.decode() does not guarantee that the first accelerated
// canvas draw will reuse the decoded pixels. Prepare the original atlas off the
// paint path during the approach. Only concurrent meetings share its lifetime.
type PartnerArt={refs:number;ctrl:AbortController;bitmap?:ImageBitmap;fallback?:HTMLImageElement}
let sharedArt:PartnerArt|undefined
function requestArt():PartnerArt{
 if(sharedArt){sharedArt.refs++;return sharedArt}
 const art:PartnerArt={refs:1,ctrl:new AbortController()}
 sharedArt=art
 if(typeof createImageBitmap!=='function'||typeof fetch!=='function'){
  art.fallback=loadSheet()
  return art
 }
 void fetch('./cabin/partners-12.webp',{signal:art.ctrl.signal})
   .then(r=>{if(!r.ok)throw Error('missing contact atlas');return r.blob()})
   .then(blob=>art.refs?createImageBitmap(blob):undefined)
   .then(bitmap=>{
    if(!bitmap)return
    if(art.refs&&bitmap.width===cell*4&&bitmap.height===cell*3)art.bitmap=bitmap
    else bitmap.close()
   })
   .catch(()=>{if(art.refs)art.fallback=loadSheet()})
 return art
}
function releaseArt(art:PartnerArt){
 if(--art.refs)return
 if(sharedArt===art)sharedArt=undefined
 art.ctrl.abort()
 art.bitmap?.close()
 art.bitmap=undefined;art.fallback=undefined
}
type Solo={el:HTMLElement;art:HTMLElement;pose:string;time:number;solo?:HTMLImageElement}
export function soloCell(face:string,pose:string,t:number){
 if(face==='chatgpt'&&pose==='book')return 6
 if((face==='chatgpt'||face==='claude')&&pose==='tea'){
  return (face==='claude'?1:0)+(t>=620&&t<1760?4:0)
 }
 return -1
}
export function soloPose(u:Solo,allowed:boolean){
 const {el,art}=u
 const cellId=allowed&&el.dataset.cast==='standard'&&!el.dataset.duet
  ?soloCell(el.dataset.face||'',u.pose,u.time):-1
 if(cellId<0){
  if(u.solo||el.dataset.solo){
   delete el.dataset.solo
   u.solo=undefined
   art.style.removeProperty('--cel')
  }
  return
 }
 const image=u.solo??=loadSheet()
 if(!valid(image)||el.dataset.solo===String(cellId))return
 const [axis,y]=register[cellId]
 const x0=98-(axis+cellId%4*cell)*ratio
 const y0=210-(y+Math.floor(cellId/4)*cell)*ratio
 art.style.setProperty('--cel','url("'+image.src+'") '+x0+'px '+y0+'px / '+(cell*ratio*4)+'px '+(cell*ratio*3)+'px no-repeat')
 el.dataset.solo=String(cellId)
}

export class ContactScene {
 private layer?:HTMLCanvasElement
 private brush?:Brush
 private atlas?:PartnerArt
 private image?:CanvasImageSource
 private drawn=false
 private lastFrame=-1
 private waitForArt=0
 private side:Side
 constructor(private fx:HTMLElement,private kind:SceneKind,left:boolean,private a:HTMLElement,private b:HTMLElement){
  this.side=left?-1:1
  if(kind==='greet'||!fx.ownerDocument||!placement(kind,a,b).bespoke)return
  // Start during the approach. If loading fails, keep both original actors.
  this.atlas=requestArt()
 }
 // A drop directly onto a partner can skip the approach. Do not spend the
 // opening beats of a three-part exchange on a missing image.
 ready(dt:number){
  const a=this.atlas
  if(!a||a.bitmap||a.fallback?.complete)return true
  this.waitForArt+=dt
  return this.waitForArt>=400
 }
 private mount(){
  const {fx,atlas,a,b}=this
  this.image=atlas?.bitmap||(valid(atlas?.fallback)?atlas?.fallback:undefined)
  const layer=fx.ownerDocument.createElement('canvas')
  // A signature layer contains only props. Full-body partner cels and
  // close-ups keep their 2x surface. Never resize a surface during a gesture.
  const density=this.kind==='signature'&&fx.closest?.('.c-world[data-detail="off"]')?1.5:2
  layer.width=width*density;layer.height=height*density
  const c=layer.getContext('2d')
  if(!c)return
  this.layer=layer;this.brush=c
  this.drawn=!!this.image
    &&placement(this.kind,a,b).bespoke
  if(this.drawn){a.dataset.act=b.dataset.act='partners'}
  fx.dataset.render=this.kind==='signature'?'signature':this.drawn?'partners':'table'
  c.setTransform(density,0,0,density,width*density/2,(height-9)*density)
  c.imageSmoothingQuality='high';c.lineCap='round';c.lineJoin='round'
  fx.appendChild(layer)
 }
 paint(time:number){
  if(this.kind==='greet'||!this.fx.ownerDocument)return
  const frame=Math.floor(time/50)
  if(frame===this.lastFrame)return
  this.lastFrame=frame
  if(!this.layer)this.mount()
  const c=this.brush
  if(!c)return
  c.clearRect(-width/2,-height+9,width,height)
  c.save()
  if(this.kind==='signature'){
   const face=this.a.dataset.face||''
   if(this.a.dataset.cast==='standard'){
    const reg=registration(face,'special',false)
    if(reg&&this.a.dataset.duty==='special'){
     const x=-placement('signature',this.a,this.b).a+(reg.pinX-91)*.988
     performanceArt(c,face,this.side,time,{x,y:(reg.pinY-198)*.988})
    }
   }else performanceArt(c,face,this.side,time)
  }else if(this.drawn&&this.image){
   tailored(c,this.image,this.kind,this.a.dataset.face as Face,this.b.dataset.face as Face,this.side,time)
  }else shared(c,this.kind,this.side,time)
  c.restore()
 }
 release(){
  delete this.a.dataset.act;delete this.b.dataset.act;delete this.fx.dataset.render
  if(this.layer){
   this.layer.remove();this.layer.width=this.layer.height=0
  }
  this.layer=undefined;this.brush=undefined;this.image=undefined
  if(this.atlas){releaseArt(this.atlas);this.atlas=undefined}
 }
}