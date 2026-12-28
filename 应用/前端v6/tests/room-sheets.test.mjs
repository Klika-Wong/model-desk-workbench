import {strict as assert} from 'node:assert'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
const bundle=await build({entryPoints:[fileURLToPath(new URL('../src/cabin/cast.ts',import.meta.url))],write:false,bundle:true,format:'esm',platform:'node'})
const {paintDuty,clearDuty}=await import('data:text/javascript;base64,'+Buffer.from(bundle.outputFiles[0].contents).toString('base64'))
const timers=new Map()
let uid=0
globalThis.window={setTimeout:fn=>{timers.set(++uid,fn);return uid}}
globalThis.clearTimeout=id=>timers.delete(id)
class Element{
 dataset={}
 style={setProperty(){}}
 getAttribute(k){return this[k]}
 setAttribute(k,v){this[k]=v}
 remove(){this.removed=true}
}
globalThis.Image=class extends Element{
 naturalWidth=156
 decode(){return new Promise(resolve=>{this.ready=resolve})}
}
const makeActor=()=>{
 const el=Object.assign(new Element(),{isConnected:true,appendChild(){},ownerDocument:{createElement:()=>new Element()}})
 el.dataset={cast:'standard',face:'gemini',phase:'busy',state:'image'}
 const art=new Element()
 art.dataset.sheet='./cabin/standard/gemini.webp'
 return {el,art,pose:'photo'}
}
const u=makeActor()
paintDuty(u)
assert.equal(u.art.style.backgroundImage,undefined)
u.dutyArt.onload()
assert.equal(u.el.dataset.duty,'image')
assert.equal(u.art.style.backgroundImage,undefined)
assert.equal(timers.size,0)
u.pose='walk';paintDuty(u)
const pending=u.pendingSheet
pending.onload()
assert.equal(pending.src,u.art.dataset.sheet)
assert.equal(u.el.dataset.duty,'image')
paintDuty(u)
assert.equal(u.pendingSheet,pending)
const old=u.dutyArt
pending.ready()
await Promise.resolve()
assert.equal(u.el.dataset.duty,undefined)
assert.equal(old.removed,true)
assert.equal(u.art.style.backgroundImage,'url("./cabin/standard/gemini.webp")')
assert.equal(u.el.dataset.direct,undefined)
const v=makeActor()
paintDuty(v);v.dutyArt.onload()
v.pose='walk';paintDuty(v);const stale=v.pendingSheet;stale.onload()
v.pose='photo';paintDuty(v)
stale.ready();await Promise.resolve()
assert.equal(v.el.dataset.duty,'image')
assert.equal(v.art.style.backgroundImage,undefined)
v.pose='walk';paintDuty(v)
const afterDispose=v.pendingSheet
afterDispose.onload()
clearDuty(v)
afterDispose.ready();await Promise.resolve()
assert.equal(v.art.style.backgroundImage,undefined)
assert.equal(v.dutyArt,undefined)
const failed=makeActor()
paintDuty(failed);failed.dutyArt.onerror()
assert.match(failed.art.style.backgroundImage,/gemini\.webp/)
clearDuty(failed)
const sleeper=makeActor()
sleeper.el.dataset.phase='idle';sleeper.pose='sleep'
paintDuty(sleeper)
assert.equal(sleeper.art.dataset.bound,'./cabin/rest/gemini.webp')
assert.equal(sleeper.art.style.backgroundSize,'100% 100%')
sleeper.pose='walk'
paintDuty(sleeper)
const wake=sleeper.pendingSheet
wake.onload()
assert.equal(sleeper.art.dataset.bound,'./cabin/rest/gemini.webp')
wake.ready();await Promise.resolve()
assert.equal(sleeper.art.dataset.bound,sleeper.art.dataset.sheet)
assert.equal(sleeper.art.style.backgroundSize,'')
clearDuty(sleeper)
const fallback=makeActor()
fallback.el.dataset.phase='idle';fallback.pose='sleep';paintDuty(fallback)
fallback.dutyArt.onerror()
assert.equal(fallback.art.dataset.bound,fallback.art.dataset.sheet)
clearDuty(fallback)
for(const [pose,mode] of [['typing','chibi'],['sleep','standard'],['look','standard']]){
 const a=makeActor();a.el.dataset.cast=mode;a.pose=pose
 if(mode==='chibi')a.art.dataset.sheet='./cabin/compact/gemini.webp'
 paintDuty(a);assert.equal(a.art.dataset.bound,a.art.dataset.sheet)
 clearDuty(a)
}
assert.equal(timers.size,0)
console.log('PASS direct full-size poses, decode-before-swap, interruption, stale decode, teardown, fallback, chibi and sleeping actors')