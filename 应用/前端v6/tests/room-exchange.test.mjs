import {strict as assert} from 'node:assert'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
const source=fileURLToPath(new URL('../src/cabin/',import.meta.url))
const out=await build({stdin:{contents:"export * from './exchange';export * from './director';export * from './v6Record'",resolveDir:source},write:false,bundle:true,format:'esm',platform:'node'})
const {recordedPair,makeRoom,Director}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))
const now=Date.now()/1000
const a={key:'a',phase:'busy',model:'GPT',host:'Codex',stamp:now,task:'界面检查',action:'code'}
const b={...a,key:'b',model:'Claude',action:'review'}
const child={...b,child:true,parent:a.key}
const verdict={at:now,model:'GPT',reviewer:'Claude',title:a.task,state:'rejected'}
const raw={path:'D:/room',agents:[a,b],reviews:[verdict]}
const pair=(people,room=raw,sessions=people)=>recordedPair(people,sessions,room,now)
assert.equal(pair([a,b]).kind,'returned')
assert.equal(pair([a,b]).source,1)
assert.equal(pair([b,a]).source,0)
assert.equal(pair([a,b],{activities:[{...verdict,action:'验收通过'}]}).kind,'approved')
for(const change of [{reviewer:''},{reviewer:'user'},{title:'不同任务'},{at:now-31},{at:now+60},{state:'submitted'},{state:'failed'},{state:'blocked'}]){
 assert.equal(pair([a,b],{reviews:[{...verdict,...change}]}),undefined)
}
assert.equal(pair([a,b],raw,[a,b,{...a,key:'c'}]),undefined)
assert.equal(pair([a,b],{}),undefined)
assert.equal(pair([a,child],{}).kind,'assist')
const early={...child,stamp:now-240}
assert.equal(pair([a,early],{agents:[a,child]}).kind,'assist')
assert.equal(pair([a,child],{agents:[a,early]}),undefined)
const merged=makeRoom({path:raw.path,name:'room'},{},0,{rooms:[{...raw,reviews:[],agents:[a,child]}]},
 [{turn:'live',project:raw.path,task_title:child.task,host:child.host,model:child.model,started:now-180}],[],'')
assert.equal(merged.cue.kind,'assist')
assert.equal(merged.people[1].stamp,now-180)
assert.equal(pair([a,{...child,model:'GPT'}],{}).kind,'assist')
assert.equal(pair([a,{...child,parent:'other'}],{}),undefined)
assert.equal(pair([a,{...child,stamp:now-600}],{}),undefined)
for(const change of [{phase:'idle'},{phase:'unknown'},{action:'waiting'}])assert.equal(pair([a,{...child,...change}]),undefined)
assert.equal(pair([a,b],{...raw,issue:'断线'}),undefined)
const room=makeRoom({path:raw.path,name:'room'},{},0,{rooms:[raw]},[],[],'')
assert.equal(room.cue.kind,'returned')
assert.equal(room.messages[0].returned,true)
assert(!JSON.stringify(room.cue).includes(a.task))

globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
globalThis.document={hidden:false,addEventListener(){},removeEventListener(){}}
globalThis.window={setTimeout(){return 1}}
globalThis.requestAnimationFrame=()=>1
globalThis.cancelAnimationFrame=()=>{}
const prefs={motion:'normal',reactions:true}
function boot(){
 const fx={dataset:{}}
 let els=[a,b].map((w,j)=>({dataset:{idx:'0',slot:String(j),uuid:raw.path+'::'+w.key,face:j?'claude':'chatgpt',phase:'busy',state:w.action,pair:'yes'},style:{},querySelector:()=>({style:{}}),classList:{toggle(){}}}))
 const director=new Director({querySelectorAll:()=>els,querySelector:()=>fx})
 const sync=(p=prefs,rooms=[],paused=false)=>director.sync(p,paused,rooms)
 sync()
 let t=0
 function run(ms){for(let elapsed=0;elapsed<ms;elapsed+=40)director.tick(t+=40)}
 return {d:director,sync,run,fx:fx.dataset,els,keys:els.map(e=>e.dataset.uuid)}
}
{
 const {d,sync,run,fx,els}=boot()
 sync(prefs,[room]);assert.equal(d.meetings.size,1)
 run(1700);assert.equal(fx.kind,undefined)
 run(1300);assert.equal(fx.kind,'returned');assert.equal(fx.direction,'left')
 assert.equal(els.filter(e=>e.dataset.duet==='returned').length,2)
 els[0].dataset.state='read';sync(prefs,[room]);run(5600)
 assert.equal(fx.kind,undefined);assert.equal(els[0].dataset.pose,'book')
 sync(prefs,[room]);assert.equal(d.meetings.size,0)
 assert.equal(els[1].dataset.pose,'inspect')
}
{
 const {d,run,fx,keys,els,sync}=boot()
 assert.equal(d.invite(keys[0]),true)
 run(3200);assert.equal(fx.kind,'toast')
 assert.equal(fx.beat,'1')
 d.play(keys[1],0);assert.equal(fx.kind,undefined)
 run(5300);assert(els.every(e=>e.dataset.depth==='rear'&&!e.dataset.duet))
 const b=d.units.get(keys[1])
 assert.equal(d.dropOn(keys[0],b.point.x,b.point.y-80),true)
 run(3500);assert.equal(fx.kind,'readTogether')
 els.pop();sync();assert.equal(d.meetings.size,0);assert.equal(fx.kind,undefined)
 run(6000);assert.equal(els[0].dataset.depth,'rear')
}
{
 const {d,sync,keys,els,run,fx}=boot()
 sync({motion:'quiet',reactions:true},[room]);run(40000)
 assert.equal(d.meetings.size,0);assert.equal(d.raf,0)
 assert.equal(d.invite(keys[1]),true);run(3100);assert.equal(fx.kind,'toast')
 sync({motion:'still',reactions:true});assert.equal(d.raf,0);assert.equal(d.invite(keys[1]),false)
 assert.equal(fx.kind,undefined)
 sync({motion:'normal',reactions:false});run(90000);assert.equal(d.meetings.size,0)
 els[0].dataset.state='waiting';sync();assert.equal(d.invite(keys[1]),false)
 els[0].dataset.phase='idle';els[0].dataset.state='idle';sync();run(40000)
 assert.equal(els[0].dataset.pose,'sleep');assert.equal(d.meetings.size,0)
}
{
 const {d,sync,run,fx}=boot()
 run(24500);assert.equal(fx.kind,'toast')
 sync(prefs,[],true);const time=d.elapsed;run(2500);assert.equal(d.elapsed,time)
 sync();run(9000);assert.equal(fx.kind,undefined)
 run(52000);assert.equal(d.meetings.size,0)
}
console.log('PASS explicit relationships, named verdicts, freshness, duplicate suppression, invitation, drag, interruptions, cooldown, motion preferences and sleep')