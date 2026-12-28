import {faces} from './persona'

type Look = 'doze'|'stir'|'attend'|'glance'
type Notice = {at:number; until:number; peer?:string; side:number; asleep:boolean}
type Cell = {face:string; image:HTMLImageElement; next?:HTMLImageElement; want:Look; side:number}
export type Observer={
 el:HTMLButtonElement; pose:string; key:string
 attention?:Notice; cell?:Cell; notBefore?:number; waitingForLook?:boolean; failedFace?:string
}

export function dismiss(u:Observer){
 u.attention=undefined
 u.waitingForLook=false
}
export function releaseCell(u:Observer){
 const c=u.cell
 if(!c)return
 if(c.next){c.next.onload=c.next.onerror=null}
 c.image.remove()
 delete u.el.dataset.expression
 u.cell=undefined
}

export function turn(u:Observer, now:number, peer?:string, dx=0){
 const asleep=u.pose==='sleep'||u.pose==='nap'
 u.attention={at:now,until:now+(peer?1280:1680),peer,side:Math.sign(dx),asleep}
 u.notBefore=now+(peer?4400:2300)
 u.waitingForLook=false
}

// Only approaching walkers produce an event. Keep the same target when it
// crosses the centreline and avoid oscillating near the edge of the radius.
export function proximity(u:Observer,now:number,walker:string,dx:number,dy:number,vx:number,vy:number){
 // Visitors stop 205–207 units from a single sleeper. The wider hearing
 // radius gives the sitter time to stir before a visitor comes to a halt.
 const radius=u.pose==='sleep'||u.pose==='nap'?254:195
 if(Math.abs(dy)>123||Math.abs(dx)>radius)return false
 if(u.attention){
  if(u.attention.peer===walker)u.attention.side=Math.abs(dx)<43?0:Math.sign(dx)
  return false
 }
 if((u.notBefore??0)>now||dx*vx+dy*vy>=0)return false
 turn(u,now,walker,dx)
 return true
}
export function frame(u:Observer,now:number):Look|undefined{
 const a=u.attention
 if(!a||now>=a.until)return u.pose==='sleep'||u.pose==='nap'?'doze':undefined
 if(a.asleep&&(now-a.at<182||a.until-now<216))return 'stir'
 return a.peer&&a.side?'glance':'attend'
}
function present(u:Observer,c:Cell){
 const look=c.want
 if(u.el.dataset.expression!==look)u.el.dataset.expression=look
 const style=c.image.style
 const objectPosition=look==='glance'?'100% 100%':look==='attend'?'50% 100%':'0% 100%'
 if(style.objectPosition!==objectPosition)style.objectPosition=objectPosition
 const transform=look==='glance'&&c.side<0?'scaleX(-1)':'none'
 if(style.transform!==transform)style.transform=transform
}

// The change of action never blanks the current frame while the new strip
// decodes. No prefetch of notice strips or full walking sheets for sleepers.
export function atDesk(u:Observer,now:number,onFailure:()=>void){
 const face=u.el.dataset.face,look=frame(u,now)
 if(!look||!face||u.failedFace===face||!faces.includes(face)||!u.el.ownerDocument?.createElement){
  releaseCell(u)
  return false
 }
 if(u.cell&&u.cell.face!==face)releaseCell(u)
 const side=u.attention?.side??0
 const c:Cell=u.cell??(u.cell={face,image:new Image(),want:look,side})
 c.want=look;c.side=side
 const url='./cabin/cast/'+face+(look==='doze'?'-doze':'-notice')+'.webp'
 if(c.next?.getAttribute('src')===url)return true
 if(c.next){c.next.onload=c.next.onerror=null;c.next=undefined}
 if(c.image.getAttribute('src')===url){present(u,c);return true}
 const img=c.next=new Image()
 img.className='c-attention';img.draggable=false;img.alt='';img.decoding='async'
 const commit=()=>{
  if(u.cell!==c||img!==c.next)return
  img.onload=img.onerror=null;c.next=undefined
  if(!img.naturalWidth){releaseCell(u);u.failedFace=face;onFailure();return}
  c.image.remove();c.image=img
  u.el.appendChild(img)
  present(u,c)
 }
 img.onload=()=>{void img.decode().then(commit,commit)}
 img.onerror=commit
 img.src=url
 return true
}