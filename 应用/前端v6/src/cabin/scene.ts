// One coordinate space for the picture, hit areas, navigation and depth sorting.
export type XY={x:number;y:number}
export type Station='look'|'work'|'tea'|'book'
export const desk={left:132,top:14,width:516,height:278}
export const footprint={left:150,right:630,back:267,front:294}
export const floor={left:92,right:688,min:315,max:357}
export const seatY=258
export const aisle=[103,677] as const
const clamp=(v:number,lo:number,hi:number)=>Math.max(lo,Math.min(v,hi))
export function ground(x:number,y:number):XY {
 return {x:clamp(x,floor.left,floor.right),y:clamp(y,floor.min,floor.max)}
}
export function station(skin:number){
 const lamp=skin===2||skin===1
 return {
  // Art independent of folder names. Both desk styles work in every room.
  asset:'./cabin/decor/'+(lamp?2:0)+'d-places1-desk.webp',
  stops:{look:{x:105,y:316},work:{x:391,y:seatY},tea:{x:lamp?480:414,y:seatY},book:{x:lamp?376:310,y:seatY}},
  hit:{look:[62,54,92,135],work:[154,231,469,62],book:[lamp?311:247,191,120,40],tea:[lamp?458:390,177,48,54]}
 }
}
export function aroundTable(a:XY,b:XY):XY[]{
 // Keep the character's feet off the furniture. The only depth changes are in the side aisles.
 const rearA=a.y<footprint.back, rearB=b.y<footprint.back
 if(rearA===rearB && (rearA || a.y>=footprint.front))return [b]
 const side=a.y>=footprint.back&&a.y<footprint.front?(a.x<390?aisle[0]:aisle[1]):
  Math.abs(a.x-aisle[0])+Math.abs(b.x-aisle[0])<=Math.abs(a.x-aisle[1])+Math.abs(b.x-aisle[1])?aisle[0]:aisle[1]
 const path:XY[]=[]
 if(a.y<footprint.back||a.y>=footprint.front)path.push({x:side,y:rearA?seatY:floor.min})
 path.push({x:side,y:rearB?seatY:floor.min},b)
 return path
}