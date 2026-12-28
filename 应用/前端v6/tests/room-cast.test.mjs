import {strict as assert} from 'node:assert'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
import {readFileSync} from 'node:fs'
import {createHash} from 'node:crypto'
const out=await build({stdin:{contents:"export * from './director';export * from './cast';export * from './persona';export * from './specialFX';export * from './atrium';export * from './rig';export * from './binding';export * from './v6Record'",resolveDir:fileURLToPath(new URL('../src/cabin/',import.meta.url))},write:false,bundle:true,format:'esm',platform:'node'})
const {links,pathAt,section,boardingY,callRoute,makeRoom,rig,registration,settingsForRooms,readBinding,effortLabel,Director,faces,duty,celURL,specialties,jobNames,paintDuty,clearDuty,performanceArt}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))
assert.equal(faces.length,15)
assert.deepEqual(Object.keys(specialties).sort(),[...faces].sort())
assert.equal(new Set(faces.map(f=>specialties[f].invite)).size,15)
assert.equal(celURL('../unknown','code'),'')
assert.equal(celURL('glm','constructor'),'')
const unique=new Set()
let bytes=0,decoded=0
for(const face of faces){
 for(const job of Object.keys(jobNames)){
  const data=readFileSync(new URL('../public/'+celURL(face,job),import.meta.url))
  const frame=rig.roles[face].poses[job]
  for(const right of [true,false]){
   const c=registration(face,job,right)
   const scale=c.height/frame.size[1]
   assert(Math.abs(c.top+frame.pivot[1]*scale-195)<.001)
   assert(Math.abs(c.left+c.axis-91)<.001)
   assert(c.pinX>0&&c.pinX<182&&c.pinY>0&&c.pinY<198)
   assert(Math.abs(c.neckY-(195-rig.roles[face].neckDrop))<.001)
   assert(c.height>=173&&c.height<=212)
   assert.equal(c.mirrored,job!=='review'&&right!==frame.flip)
  }
  assert.equal(data.toString('ascii',8,16),'WEBPVP8X')
  assert(data[20]&16)
  const w=data.readUIntLE(24,3)+1,h=data.readUIntLE(27,3)+1
  assert.deepEqual(frame.size,[w,h])
  assert(h===246&&w>60&&w<=246,face+' '+job)
  decoded=Math.max(decoded,4*w*h)
  unique.add(createHash('sha256').update(data).digest('hex'))
  bytes+=data.length
 }
}
assert.equal(unique.size,75)
assert(bytes<3*1024*1024)
globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
globalThis.document={hidden:false,addEventListener(){},removeEventListener(){}}
let nextFrame=0
const pending=new Set()
globalThis.requestAnimationFrame=()=>{pending.add(++nextFrame);return nextFrame}
globalThis.cancelAnimationFrame=id=>pending.delete(id)
globalThis.Path2D=class{constructor(p){assert(!/NaN|undefined|Infinity/.test(p))}}
for(const face of faces){
 let saves=0
 const ctx=new Proxy({save(){saves++},restore(){saves--}}, {get(obj,name){return obj[name]??((...args)=>{for(const n of args)if(typeof n==='number')assert(Number.isFinite(n))})}})
 for(const dir of [-1,1])for(let t=0;t<=3100;t+=80){
  performanceArt(ctx,face,dir,t)
  performanceArt(ctx,face,dir,t,{x:-30,y:-105})
  assert.equal(saves,0)
 }
}
const d=new Director({})
d.begin=()=>true
const actor=(face,key)=>({room:0,key,el:{dataset:{face,phase:'busy',state:'image',cast:'standard'}}})
for(const first of faces)for(const second of faces){
 const a=actor(first,'a'),b=actor(second,'b')
 d.units=new Map([['a',a],['b',b]])
 let ordered=[first,second]
 const classic=[first,second].sort().join('/')==='chatgpt/claude'
 for(const who of ['a','b']){
  d.sequence.clear()
  if(classic){
   for(const label of ['一起喝茶','一起看书']){
    assert.equal(d.suggestion(who).label,label)
    assert(d.invite(who))
   }
  }
  const labels=[]
  for(let i=0;i<2;i++){
   const choice=d.suggestion(who)
   assert.equal(choice.kind,'signature')
   labels.push(choice.label);assert(d.invite(who))
  }
  assert.deepEqual(labels.sort(),ordered.map(f=>specialties[f].invite).sort())
  a.el.dataset.phase='idle'
  assert.equal(d.suggestion(who),undefined)
  a.el.dataset.phase='busy'
 }
}
const pair=['chatgpt','claude'].map((f,i)=>actor(f,String(i)))
d.units=new Map(pair.map(a=>[a.key,a]))
assert(d.invite('1'))
assert.equal(d.suggestion('0').kind,'readTogether')
for(const a of pair)a.el.dataset.cast='chibi'
assert.equal(d.suggestion('1').kind,'toast')
d.dispose()
assert.equal(duty('typing','image'),'image')
assert.equal(duty('typing','review'),'review')
assert.equal(duty('typing','edit'),'code')
assert.equal(duty('return','review'),undefined)
const nodes=new Set()
class Node{
 dataset={}
 style={setProperty(){}}
 remove(){nodes.delete(this)}
 setAttribute(){}
 getAttribute(k){return this[k]}
}
globalThis.Image=class extends Node {naturalWidth=156}
const el={isConnected:true,ownerDocument:{createElement(){return new Node()}},dataset:{face:'gemini',cast:'standard',phase:'busy',state:'image'},appendChild(n){nodes.add(n)}}
const u={el,pose:'photo'}
paintDuty(u)
const slow=u.dutyArt.onload
el.dataset.state='code';u.pose='typing';paintDuty(u)
slow();assert.equal(nodes.size,0)
u.dutyArt.onload()
assert.equal(nodes.size,2);assert.equal(el.dataset.duty,'code')
for(let i=0;i<100;i++)paintDuty(u)
assert.equal(nodes.size,2)
el.dataset.phase='idle';paintDuty(u)
assert.equal(nodes.size,0)
el.dataset.phase='busy';el.dataset.cast='chibi';paintDuty(u)
assert.equal(u.dutyArt,undefined)
el.dataset.cast='standard';paintDuty(u);u.dutyArt.onerror()
assert.equal(el.dataset.duty,undefined);assert.equal(nodes.size,0)
clearDuty(u)
console.log('PASS 225 ordered pairs in both directions, 15 routines, 75 unique cels, cast changes, slow decode, error and cleanup', {bytes,maxRGBA:decoded})

assert.deepEqual(rig,JSON.parse(readFileSync(new URL('../public/cabin/rig.json',import.meta.url))))
const base={host:'codex',model:'gemini-pro-2.5',enabled:true,default_effort:'medium',notForRooms:'ignored'}
const settings=settingsForRooms({hosts:{codex:{label:'Codex',efforts:['low','medium','high']}},pool:{entries:[base,{...base,enabled:false},{...base,host:'other',default_effort:'low'}]}})
assert.equal(settings.length,2)
assert(!JSON.stringify(settings).includes('ignored'))
const w={host:'Codex',model:'gemini-pro-2.5',effort:'high'}
const live=readBinding(w,settings)
assert.equal(live.face,'gemini')
assert.equal(live.effort,'high')
assert.equal(live.defaultEffort,'medium')
assert.equal(effortLabel(live),'high')
assert.equal(effortLabel(readBinding({...w,effort:''},settings)),'默认 medium')
assert.equal(readBinding(w,settings,'glm',false).sheet.url,'compact/glm.webp')
assert.equal(readBinding(w,settings,'glm',false).frames,null)
assert.equal(readBinding(w,[...settings,settings[0]]).defaultEffort,null)
assert.equal(readBinding({...w,model:'gemini-pro-2.6'},settings).defaultEffort,null)
assert.equal(readBinding({...w,host:'unknown'},settings).defaultEffort,null)
const project={path:'/temporary',name:'demo'}
const t=Date.now()/1000
const feed={project:project.path,turn:'1',started:t,...w,steps:[{label:'查看图片'}]}
const applied_config={host:'codex',model:w.model,effort:'low'}
const run={run_id:'run',updated_at:new Date().toISOString(),stages:[{state:'running',stage_id:'1',title:'review',applied_config}]}
const room=(f,r)=>makeRoom(project,{},0,undefined,f,r,'')
assert.equal(room([feed],[run]).sessions[0].effort,'high')
assert.equal(room([],[run]).sessions[0].effort,'low')
assert.equal(room([{...feed,effort:undefined},{...feed,turn:'2',effort:undefined}],[run]).sessions.filter(s=>s.effort).length,0)
run.stages[0].state='reviewing'
assert.equal(room([],[run]).sessions[0].effort,undefined)
console.log('PASS 150 anchor projections, manifest, model and host scope, actual vs default efforts, review separation, duplicate sessions')

const projectWith=(path,model,state='busy',key=path)=>({project:{path},people:[{key,model,host:'Codex',face:'chatgpt',phase:state,action:'code'}]})
const first=projectWith('/a','gpt-6.3'),second=projectWith('/b','GPT-6.3')
assert.equal(links([first,second]).get('1::/b').from,0)
assert.equal(links([second,first]).get('0::/b').from,1)
assert.equal(links([first,projectWith('/b','gpt-6.4')]).size,0)
assert.equal(links([first,projectWith('/b','gpt-6.3','idle')]).size,0)
assert.equal(links([first,{...second,issue:'不可用'}]).size,0)
assert.equal(links([projectWith('/a','','idle','resident'),projectWith('/b','','idle','resident')]).get('residents').ambient,true)
for(const [w,h] of [[936,694],[1280,720],[1514,920],[1040,720]]){
 const plan=section(w,h,4)
 const scale=Math.min(w/(plan.w+18),h/(plan.h+14))
 assert(plan.h*scale>h*.9)
 for(let from=0;from<4;from++)for(let to=0;to<4;to++){
  if(from===to)continue
  const route={from,to}
  for(let k=0;k<=100;k++){
   const p=pathAt(route,k/100,plan.extra,plan.up)
   if(p.lift)assert.equal(p.x,879)
   assert(p.x>=309&&p.x<=1449&&p.y>380&&p.y<plan.h)
  }
 }
}
console.log('PASS outfit seam, stable echoes, resident visits, two floors, 4 viewport fits and 48 routes')
assert.equal(callRoute([],0),undefined)
const free=Array.from(links(['A','B','C','D'].map(name=>projectWith(name,'','idle','resident'))).values())
for(let n=0;n<8;n++){
 const route=callRoute(free,n)
 assert.notEqual(route.from>1,route.to>1)
}
const active=Array.from(links([first,second]).values())
assert.deepEqual(callRoute(active,3),active[0])
for (const height of [510,694,861,1120]){
 const {extra,up}=section(945,height,4)
 for(const [from,to] of [[0,2],[3,1],[1,2],[2,0]]){
  const top=boardingY+up,bottom=top+470+extra
  let rides=0
  for(let t=0;t<=1;t+=.001){
   const current=pathAt({from,to},t,extra,up)
   if(!current.lift)continue
   rides++
   assert(current.y>=top&&current.y<=bottom)
   const car=Math.round((current.y-top)/(470+extra)*470*(1+extra/470))
   assert(Math.abs(car+top-current.y)<.51)
  }
  assert(rides>100)
 }
}
console.log('PASS resident and model bell routes, 16 cross-floor journeys, landing alignment')

assert.equal(callRoute([free[0]],0),undefined)
assert.equal(callRoute([free[1],free[2]],0).to,2)
assert.equal(callRoute([free[1],free[0]],0).to,0)
const manual=new Director({})
manual.passages=free
manual.raf=requestAnimationFrame(manual.tick)
manual.units=new Map(free.map(p=>[String(p.from),{i:p.from,room:p.from,auto:p.from!==0,key:String(p.from),el:{dataset:{phase:'resident'}}}]))
let trip
manual.trip=(key,to)=>{trip=[key,to];return true}
manual.ring()
assert.equal(pending.size,1)
assert(pending.has(manual.raf))
assert.deepEqual(trip,['1',2])
const runner={dataset:{dir:'0',route:'echo'},style:{}}
manual.delivery={runner,p:{from:0,to:2}}
manual.socialAt=0
manual.elapsed=200
manual.socialize()
assert.equal(manual.socialAt,0)
manual.setCar=()=>{}
manual.endDelivery()
assert.equal(runner.dataset.dir,undefined)
assert.equal(runner.hidden,true)
manual.dispose()
assert.equal(pending.size,0)
console.log('PASS ring skips a waving resident, automatic visit waits, lift state clears on interrupt')

const schedule=new Director({})
const seated={auto:true,i:0,room:0,key:'job',route:[],wait:4400,el:{dataset:{phase:'busy',state:'code'}}}
const arrival={auto:true,i:1,room:1,key:'neighbor',route:[],wait:0,cycle:0,el:{dataset:{phase:'resident'}}}
schedule.units=new Map([[seated.key,seated],[arrival.key,arrival]])
schedule.wanderer=seated.key
assert.equal(schedule.spotlight(),arrival)
schedule.elevator='neighbor'
assert.equal(schedule.spotlight(),undefined)
schedule.dispose()
console.log('PASS resident can move while desk workers have a long hold')