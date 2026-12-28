import {strict as assert} from 'node:assert'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
const out=await build({entryPoints:[fileURLToPath(new URL('../src/cabin/contact.ts',import.meta.url))],write:false,bundle:true,format:'esm',platform:'node'})
const {ContactScene}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))

const signals=[]
const results=[]
let closed=0,images=0
globalThis.Image=class{
 complete=true
 naturalWidth=1448
 naturalHeight=1086
 constructor(){images++}
 decode(){return Promise.resolve()}
}
globalThis.fetch=async(path,{signal})=>{
 assert.equal(path,'./cabin/partners-12.webp')
 signals.push(signal)
 return {ok:true,blob:async()=>({})}
}
globalThis.createImageBitmap=()=>new Promise((yes,no)=>results.push({
 ok(){yes({width:1448,height:1086,close(){closed++}})},fail(){no(Error('decode failed'))}
}))
const settle=()=>new Promise(done=>setImmediate(done))
function prepare(){
 const fx={dataset:{},ownerDocument:{createElement:()=>({getContext:()=>({setTransform(){}}),remove(){}})},appendChild(){}}
 const person=face=>({dataset:{face,cast:'standard'}})
 return new ContactScene(fx,'toast',true,person('chatgpt'),person('claude'))
}
const a=prepare(),b=prepare()
assert.equal(signals.length,1)
assert(!a.ready(12))
await settle()
assert.equal(results.length,1)
results.shift().ok()
await settle()
assert(a.ready(12)&&b.ready(12))
a.mount();b.mount()
assert.equal(a.fx.dataset.render,'partners')
assert.equal(a.image,b.image)
a.release();a.release()
assert.equal(closed,0)
assert(!signals[0].aborted)
b.release()
assert.equal(closed,1)
assert(signals[0].aborted)
const early=prepare()
early.release()
await settle()
assert(signals[1].aborted)
assert.equal(results.length,0)
const delayed=prepare()
await settle()
delayed.release()
results.shift().ok()
await settle()
assert.equal(closed,2)
assert.equal(images,0)
const fallback=prepare()
await settle()
results.shift().fail()
await settle()
assert(fallback.ready(12))
fallback.mount()
assert.equal(fallback.fx.dataset.render,'partners')
assert.equal(images,1)
fallback.release()
const stalled=prepare()
await settle()
assert(!stalled.ready(395))
assert(stalled.ready(5))
stalled.mount()
assert.equal(stalled.fx.dataset.render,'table')
stalled.release()
results.shift().ok()
await settle()
assert.equal(closed,3)
assert(signals.every(x=>x.aborted))
console.log('PASS one shared decoded image, last-owner release, stale loads, fallback and stalled decode')