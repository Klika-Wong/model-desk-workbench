import type {Cabin} from './model'

// Logical seats and paths stay in the original coordinates. Only the
// architecture grows with the viewport, leaving feet and faces undistorted.
export function section(width:number,height:number,count:number){
 const floors=count>2?2:1,w=count>1?1758:868,h=floors===2?966:498
 const free=(height*(w+18)/Math.max(1,width)-h-14)/floors
 const extra=Math.round(Math.max(0,Math.min(floors===2?274:304,free)))
 const up=Math.round(extra*.54)
 return {w,h:h+floors*extra,extra,up,apron:extra-up}
}
export function links(rooms:Cabin[]){
 const known=new Map<string,number>()
 const result=new Map<string,{from:number;to:number;face:string;ambient:boolean}>()
 const empty:number[]=[]
 const ordered=Array.from(rooms.entries()).sort(([,a],[,b])=>a.project.path<b.project.path?-1:a.project.path===b.project.path?0:1)
 for(const [i,r] of ordered){
  if(r.issue)continue
  for(const w of r.people){
   if(w.key==='resident'){empty.push(i);continue}
   if(w.phase!=='busy'||w.action==='waiting')continue
   const id=w.model?.trim().toLowerCase()
   if(!id||/未知|未记录|待确认|未指定/.test(id)||id===w.host?.toLowerCase())continue
   const other=known.get(id)
   if(other===undefined)known.set(id,i)
   else if(other!==i)result.set(i+'::'+w.key,{from:other,to:i,face:w.face,ambient:false})
  }
 }
 if(!result.size&&empty.length>=2){
  for(const [n,from] of empty.entries()){
   const to=empty[(n+1)%empty.length]
   result.set(n?'residents-'+n:'residents',{from,to,face:rooms[from].people[0].face,ambient:true})
  }
 }
 return result
}
export const boardingY=407
export type Passage={from:number;to:number;face:string;ambient:boolean}
// Move only along the common galleries and through the central lift.
export function pathAt(p:Passage,t:number,extra:number,up:number){
 const sx=(i:number)=>i%2?1449:309
 const sy=(i:number)=>boardingY+up+(i>1?470+extra:0)
 const x0=sx(p.from),x1=sx(p.to),y0=sy(p.from),y1=sy(p.to),mid=879
 const a=Math.abs(mid-x0),b=Math.abs(y1-y0)*.59,c=Math.abs(x1-mid)
 const dist=Math.max(0,Math.min(1,t))*(a+b+c)
 const walkY=(floor:number,d:number)=>floor+(17+(extra-up)*.6)*(b?Math.min(1,d/215):1)
 if(dist<a)return {x:x0+Math.sign(mid-x0)*dist,y:walkY(y0,a-dist),dir:mid>x0?1:2,lift:false}
 if(b&&dist<a+b)return {x:mid,y:y0+(y1-y0)*(dist-a)/b,dir:0,lift:true}
 return {x:mid+Math.sign(x1-mid)*Math.max(0,Math.min(c,dist-a-b)),y:walkY(y1,dist-a-b),dir:x1>mid?1:2,lift:false}
}
/** Select a real, visible pair. A manual call favours another storey.
 * Extra candidates are kept out of links() so automatic visits stay sparse. */
export function callRoute(routes:Passage[],next:number):Passage|undefined {
 if(!routes.length)return
 const route=routes[next%routes.length]
 if(!route.ambient)return route
 const across=routes.find(p=>p.ambient&&(p.from>1)!==(route.from>1))
 const partner=across||routes.find(p=>p.ambient&&p.from!==route.from)
 return partner?{...route,to:partner.from}:undefined
}