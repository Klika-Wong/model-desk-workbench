import {strict as assert} from 'node:assert'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
const source=fileURLToPath(new URL('../src/cabin/',import.meta.url))
const out=await build({stdin:{contents:"export * from './persona'; export * from './v6Record'; export * from './director'",resolveDir:source},write:false,bundle:true,format:'esm',platform:'node'})
const {family,faces,personaOf,personLabel,makeRoom,Director}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))
const aliases=['openai/o3-mini','claude-4-sonnet','codex/deepseek-r1','Gemini Pro','xai/grok-4','千问','智谱','moonshot/kimi','豆包','文心','MiniMax-M2','混元','meta-llama/llama-3','MiMo-V2','codestral']
assert.deepEqual(aliases.map(family),faces)
assert.equal(new Set(faces.map(f=>personaOf(f).name)).size,15)
assert.equal(family('unknown'),undefined)
assert.equal(family('codex/gemini-3.0'),'gemini')
assert.equal(family('qwen:qwen3-coder'),'qwen')

const project={path:'D:/Alpha',name:'Alpha'},second={path:'D:/Beta',name:'Beta'}
const worker={key:'a',model:'gpt-6',host:'Codex',phase:'busy',task:'处理资料',stamp:12,action:'code'}
const child={...worker,child:true,parent:'a',key:'b',stamp:15,action:'read'}
const snap={rooms:[{...project,agents:[child,worker]},{...second,agents:[worker]}]}
const first=makeRoom(project,{},0,snap,[],[],'')
const other=makeRoom(second,{},1,snap,[],[],'')
assert.deepEqual(first.people.map(personLabel),['gpt-6 · A1','gpt-6 · 子A2'])
assert.equal(personLabel(other.people[0]),'gpt-6 · B')
assert.deepEqual(first.messages.map(m=>m.who),['gpt-6 · 子A2','gpt-6 · A1'])
assert.equal(worker.instance,undefined)
worker.stamp=30
assert.deepEqual(makeRoom(project,{},0,snap,[],[],'').people.map(personLabel),first.people.map(personLabel))
const feed={project:project.path,turn:'one',host:'Codex',model:'gpt-6',task_title:worker.task,started:2,steps:[{label:'查看图片'}]}
const twins=[feed,{...feed,turn:'two'}]
assert.equal(makeRoom(project,{},0,undefined,twins,[],'').busy,2)
const merged=makeRoom(project,{},0,snap,twins,[],'')
assert.equal(merged.busy,2)
assert.equal(merged.people[1].parent,'a')
assert.equal(merged.people[0].action,'image')
assert.equal(makeRoom(project,{},0,undefined,[{...feed,kind:'terminal'}],[],'').busy,0)
const pair=makeRoom(project,{actor:'deepseek'},0,undefined,[feed,{...feed,turn:'two',model:'sonnet'}],[],'')
assert.deepEqual(pair.people.map(w=>w.face),['deepseek','claude'])
const stale={rooms:[{...project,agents:[{...worker,phase:'unknown'}]}]}
assert.equal(makeRoom(project,{},0,stale,[],[],'').people.length,0)
const reviewRun=[{run_id:'r',updated_at:new Date().toISOString(),stages:[{stage_id:'s',title:worker.task,state:'reviewing',applied_config:{host:'Codex',model:'gpt-6'}}]}]
const reviewSnap={rooms:[{...project,agents:[{...worker,model:'复审型号待确认',host:'工作台',action:'review'}]}]}
const pending=makeRoom(project,{},0,reviewSnap,[],reviewRun,'')
assert.equal(pending.busy,1)
assert.equal(pending.people[0].model,'复审型号待确认')
const liveReview=makeRoom(project,{},0,reviewSnap,[{...feed,host:'Claude',model:'sonnet',kind:'review'}],reviewRun,'')
assert.equal(liveReview.busy,1)
assert.equal(liveReview.people[0].model,'sonnet')
assert.equal(liveReview.people[0].face,'claude')

// Only the director's existing scheduler is needed. Sleep should release it.
let frames=0,timers=0
globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
globalThis.document={hidden:false,addEventListener(){},removeEventListener(){}}
globalThis.window={setTimeout(){timers++;return 1}}
globalThis.requestAnimationFrame=()=>++frames
globalThis.cancelAnimationFrame=()=>{}
const art={style:{}}
const dataset={uuid:'fixture',idx:'0',slot:'0',phase:'busy',state:'read',face:'claude',skin:'1'}
const el={dataset,style:{},querySelector:()=>art,classList:{toggle(){}}}
const d=new Director({querySelectorAll:()=>[el]})
const sync=()=>d.sync({motion:'normal',reactions:true},false)
sync()
assert.equal(dataset.pose,'book')
assert.equal(dataset.depth,'rear')
assert.match(art.style.backgroundPosition,/87\.5%$/)
dataset.state='code';sync();assert.equal(dataset.pose,'typing')
assert.match(art.style.backgroundPosition,/75%$/)
dataset.phase='idle';sync();d.tick(10)
assert.equal(dataset.pose,'sleep')
assert.equal(timers,0)
assert.equal(d.raf,0)
d.play('fixture',0)
assert.equal(dataset.pose,'wave')
assert(d.raf>0)
d.dispose()
console.log('PASS 15 local personas, simultaneous instances, seating, real progress, reading, typing, parked sleepers and wake-up')
