import {specialties} from './cast'

// Local choreography uses a few strokes in the existing meeting canvas. Coordinates
// start between the two sets of feet; positive x points towards the guest.
type C=CanvasRenderingContext2D
const arc=Math.PI*2
const limit=(n:number)=>Math.min(1,Math.max(0,n))
function dot(c:C,x:number,y:number,r:number,color:string,h=r){
 c.fillStyle=color;c.beginPath();c.ellipse(x,y,Math.max(.1,r),h,0,0,arc);c.fill()
}
function line(c:C,p:string,color:string,width=1.8){
 c.strokeStyle=color;c.lineWidth=width;c.stroke(new Path2D(p))
}
function fill(c:C,p:string,color:string){c.fillStyle=color;c.fill(new Path2D(p))}
function star(c:C,x:number,y:number,r:number,color:string){
 c.save();c.translate(x,y);c.scale(r,r)
 fill(c,'M0 -1 Q.13 -.13 .76 0 Q.13 .13 0 1 Q-.13 .13 -.76 0 Q-.13 -.13 0 -1',color);c.restore()
}
function petal(c:C,p:number,color:string){
 for(let i=0;i<5;i++){
  const u=(p+i*.192)%1
  c.save();c.translate(-25+u*64,Math.sin(u*8+i)*11-12*u)
  c.rotate(5*u+i);dot(c,0,0,2.4,color,5);c.restore()
 }
}
// On the standard art, follow the prop that is already held by the actor.
// No independent, floating duplicate of a lamp, board, kite or plate.
export function performanceArt(c:C,face:string,from:number,time:number,hand?:{x:number;y:number}){
 if(hand&&face!=='deepseek'){
  const t=limit((time-750)/2350),a=Math.sin(Math.PI*t),x=hand.x,y=hand.y
  c.save();c.scale(-from,1);c.translate(x,y)
  c.globalAlpha=a*.85
  const warm='#f4d8a5',cool='#c4d9de'
  if(face==='gemini'){
   const nodes=[[4,-2],[18,-15],[28,-9],[49,-22],[62,-10]]
   for(const [k,[x,y]] of nodes.entries()){
    if(k>t*8)break
    if(k)line(c,'M'+nodes[k-1].join(' ')+' L'+x+' '+y,'#acbfcb',.9)
    dot(c,x,y,2.2,warm)
   }
  }else if(face==='grok'){
   c.translate(4+57*t,-25*a+3*Math.sin(t*13));c.rotate(.2*Math.sin(t*15))
   for(const side of [-1,1]){
    c.save();c.scale(side*(.28+.72*Math.abs(Math.cos(t*18))),1)
    fill(c,'M0 0 Q3 -10 9 -8 Q13 -3 6 0 Q8 6 3 4 Z','#775339')
    fill(c,'M2 0 Q6 -8 8 -6 Q9 -2 2 0','#d3a46b');c.restore()
   }
  }else if(face==='glm'){
   dot(c,-5,-17+14*limit(t*2),3.4,'#292628')
   if(t>.55)dot(c,5,-11+12*limit((t-.55)*4),3.1,'#eae0c8')
  }else if(face==='kimi'||face==='chatgpt'){
   const color=face==='kimi'?warm:cool
   for(let i=4;i>0;i--){c.globalAlpha=a*.105;dot(c,0,0,i*8,color)}
   c.globalAlpha=a*.73
   for(let i=0;i<4;i++)dot(c,Math.sin(2*i+t*4)*18,-20*((t+i*.25)%1),1.2,color)
  }else if(face==='mistral'){
   c.rotate(t*7)
   for(const col of ['#a95347','#cda669','#629083','#678696']){
    fill(c,'M0 0 L-3 -14 Q6 -16 12 -12Z',col);c.rotate(Math.PI/2)
   }
   dot(c,0,0,2.2,warm)
  }else if(face==='minimax'){
   c.globalAlpha=a*.48
   for(let i=-1;i<=1;i++)line(c,'M'+(i*8)+' -4 q-4 -6 0 -11 t0 -10','#efe4cb',1.4)
  }else if(face==='ernie'||face==='metamuse'){
   c.setLineDash([64]);c.lineDashOffset=64*(1-limit(t*1.6))
   line(c,'M-11 4 L-6 -1 L-3 1 L2 -4 Q4 1 10 3 M-10 6 H10','#605449',1.3)
  }else if(face==='mimo'){
   c.translate(9,0);c.rotate(6*t)
   line(c,'M-1 0 L5 0 C12 -10 16 4 6 1 C9 10 18 1 6 0','#c59c58',1.9)
  }else if(face==='doubao'){
   c.rotate(.2*Math.sin(t*10));line(c,'M7 -2 q6 7 12 0','#d1a281',2.6)
  }else{
   c.scale(.6,.6);petal(c,t,face==='claude'?'#e4a382':'#b4c5d2')
  }
  c.restore();return
 }
 const p=hand?limit((time-750)/2350):limit((time-100)/2560),w=p*arc,s=Math.sin(w)
 const tint=specialties[face]?.tint||'#fff0cc'
 c.save();c.scale(-from,1);c.translate(0,-126)
 c.globalAlpha=limit(p*6)*limit((1-p)*6)
 switch(face){
 case 'deepseek':{
  const g=limit(1.8*p)
  c.translate(0,122)
  dot(c,0,0,19,'#23132366',5)
  fill(c,'M-13 -23 L13 -23 L9 -1 L-9 -1Z','#bf6740')
  dot(c,0,-23,15,'#ffd199',4);dot(c,0,-23,13,'#6b3725',3)
  c.save();c.translate(0,-22);c.scale(g,g)
  line(c,'M0 0 Q0 -11 5 -26','#84c487',3)
  fill(c,'M2 -11 Q-15 -9 -16 -24 Q2 -25 2 -11 M4 -20 Q6 -37 20 -31 Q17 -18 4 -20','#9ed391')
  if(p>.6){for(let k=0;k<5;k++)dot(c,5+5*Math.sin(k*arc/5),-27+5*Math.cos(k*arc/5),4,'#fff0be');dot(c,5,-27,3,'#ffc051')}
  c.restore()
  for(let j=0;j<4;j++){const u=(p*2+j*.25)%1;dot(c,(hand?.x??-34)*(1-u),(hand?hand.y+4:-117)*(1-u*u)-32*u*u,1.8,tint,2.6)}
  break
 }
 case 'gemini':{
  const points=[[-24,-19],[-10,-39],[4,-27],[24,-42],[32,-19]]
  for(const [i,[x,y]] of points.entries()){
   const v=limit(7*p-i)
   if(i&&v)line(c,'M'+points[i-1].join(' ')+' L'+x+' '+y,'#b1d4ff',1)
   star(c,x,y,v*(7+2*s),'#fffacd')
  }
  break
 }
 case 'grok':{
  c.translate(-24+p*58,-14-27*Math.sin(p*Math.PI)+Math.sin(w*3)*6);c.rotate(s*.45)
  for(const dir of [-1,1]){
   c.save();c.scale(dir*(.35+.65*Math.abs(Math.cos(4*w))),1)
   fill(c,'M0 2 Q-5 -23 -15 -10 Q-21 0 -9 3 Q-14 11 -7 12 Q0 12 0 2','#512f41')
   fill(c,'M-2 2 Q-15 -2 -13 -9 Q-8 -10 -2 2 M-3 4 Q-12 5 -7 10Z','#ffab57');c.restore()
  }
  break
 }
 case 'qwen':petal(c,p,'#bfe7ff');line(c,'M-25 5 Q16 -15 22 -6 Q23 2 14 -1','#d0e8ff',1);break
 case 'glm':{
  c.translate(0,21)
  c.fillStyle='#e5b57d';c.fillRect(-23,-14,46,32)
  for(let i=0;i<5;i++){line(c,'M'+(-18+9*i)+' -10 v24','#794739',1);line(c,'M-18 '+(-10+i*6)+' h36','#794739',1)}
  dot(c,-9,2,4,'#343442');dot(c,9,-4,4,'#fff5df')
  dot(c,0,-20+28*limit((p-.17)*4),4,'#28242b')
  if(p>.6)dot(c,9,2,4,'#fff5df');break
 }
 case 'kimi':{
  c.translate(0,2-25*p)
  dot(c,0,-3,25,'#ffd98722')
  fill(c,'M5 -24 A19 19 0 1 0 16 6 A17 17 0 0 1 5 -24','#ffe8a8')
  star(c,12,-12,5+2*s,'#fffcce');break
 }
 case 'doubao':{
  c.translate(0,-8+Math.abs(s)*-12);c.rotate(.15*s)
  dot(c,-7,-7,5,'#a36b55');dot(c,7,-7,5,'#a36b55')
  dot(c,0,0,11,'#e9bd90');dot(c,-4,-1,1.5,'#4d3028');dot(c,4,-1,1.5,'#4d3028')
  dot(c,0,4,2,'#6d3b2b');line(c,'M-6 10 L-14 19 M6 10 L14 '+(8+s*6),'#f7c692',4);break
 }
 case 'ernie':{
  c.fillStyle='#ffe7bc';c.fillRect(-22,-13,44,34)
  line(c,'M-23 -13 H23 M-23 21 H23','#9e6040',4)
  c.setLineDash([95]);c.lineDashOffset=95*(1-limit(p*1.5))
  line(c,'M-16 12 Q-11 3 -9 6 L-6 7 L0 -5 Q4 8 9 4 L17 12 M-17 15 H16','#2a3d55',2.5);break
 }
 case 'minimax':{
  c.translate(-24+48*p,-14*Math.sin(p*Math.PI));c.rotate(.32*s)
  fill(c,'M-12 -9 L14 -9 L0 16Z','#ffe188')
  line(c,'M-11 -9 Q0 -15 13 -9','#b95d31',5)
  dot(c,-3,-3,3,'#d65a41');dot(c,3,3,2,'#d65a41');break
 }
 case 'hunyuan':{
  c.translate(-12+p*34,-45*p+5*s);c.rotate(.2*s)
  line(c,'M0 12 Q3 26 14 29 T16 48','#fff0bd',1.5)
  fill(c,'M-13 0 L0 -11 L13 0 L0 17Z','#ea5e43');fill(c,'M0 0 L0 -11 L13 0 M-13 0 H0 V17','#ffe6a2');break
 }
 case 'metamuse':{
  c.fillStyle='#fff1d6';c.fillRect(-18,-18,36,40)
  c.setLineDash([150]);c.lineDashOffset=150*(1-limit(p*1.5))
  line(c,'M-10 -2 L-12 -12 L-4 -6 Q0 -8 5 -6 L12 -12 L10 -1 Q16 13 0 14 Q-15 13 -10 -2 M-6 3 h1 M5 3 h1 M-2 7 q2 3 4 0','#74433a');break
 }
 case 'mimo':{
  c.translate(-22+48*p,12-21*Math.abs(Math.sin(w*2)))
  dot(c,-4,-9,3,'#fff5e6',10);dot(c,4,-9,3,'#fff5e6',10);dot(c,0,3,10,'#fff5e6',8)
  dot(c,3,1,2,'#50332c');dot(c,-3,10,3,'#df7b3f');dot(c,5,10,3,'#df7b3f');break
 }
 case 'mistral':{
  line(c,'M0 0 V30','#c78b5e',3);c.rotate(w*2)
  for(const color of ['#eb6d50','#ffc759','#79cbb6','#9eb3e2']){fill(c,'M0 0 L-5 -19 L10 -14Z',color);c.rotate(Math.PI/2)}
  dot(c,0,0,3,'#fffaec');break
 }
 case 'claude':petal(c,p,'#ffb499');break
 default:
  c.translate(0,5*s)
  fill(c,'M0 -18 L11 -1 L0 16 L-11 -1Z','#88f2f1');fill(c,'M0 -18 V16 L-11 -1Z','#4689ae')
  star(c,10,-8,5+s*2,'#fffdd6')
 }
 c.restore()
}