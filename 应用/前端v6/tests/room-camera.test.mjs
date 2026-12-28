import {strict as assert} from 'node:assert'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'

const out=await build({entryPoints:[fileURLToPath(new URL('../src/cabin/camera.ts',import.meta.url))],write:false,bundle:true,format:'esm',platform:'node'})
const {Camera}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))
const frames=new Map(),timers=new Map()
let seq=0
globalThis.window={addEventListener(){},setTimeout(fn){timers.set(++seq,fn);return seq}}
globalThis.clearTimeout=n=>timers.delete(n)
globalThis.requestAnimationFrame=fn=>{frames.set(++seq,fn);return seq}
globalThis.cancelAnimationFrame=n=>frames.delete(n)
globalThis.ResizeObserver=class{observe(){}disconnect(){}}
function run(jobs){
 const pending=Array.from(jobs.values())
 jobs.clear()
 for(const cb of pending)cb(performance.now())
}
function setup(){
 let handler
 const log={reads:0,transforms:0,indicators:0,meter:0}
 const world={style:{setProperty(){},set transform(v){log.transforms++;assert(!/NaN|Infinity/.test(v))}}}
 const box={clientWidth:990,clientHeight:752,classList:{toggle(){log.indicators++}},
  getBoundingClientRect(){log.reads++;return {x:62,y:48}},
  addEventListener(kind,fn){if(kind==='wheel')handler=fn}}
 const cam=new Camera(box,world,s=>log.meter=s)
 cam.count=4;cam.resize()
 return {cam,log,input(x,y,dy){
  let handled=false
  handler({clientX:x+62,clientY:y+48,deltaMode:0,deltaY:dy,preventDefault(){handled=true}})
  assert(handled)
 }}
}
const a=setup(),b=setup()
assert(a.cam.fit>.5)
function compare(){
 for(const key of ['x','y','s'])assert(Math.abs(a.cam.view[key]-b.cam.view[key])<1e-7,key)
}
const {cam,log}=a
const snap={...log}
for(let i=0;i<80;i++){
 const x=100+i%25*22,y=82+i%21*13,delta=i%10<6?-35:29
 a.input(x,y,delta)
 b.cam.zoom(Math.exp(-delta*.00155),{x,y},{x,y},true)
 if(!i)compare()
}
assert.equal(log.reads-snap.reads,1)
assert.equal(log.transforms-snap.transforms,1)
assert.equal(frames.size,1)
run(frames)
compare()
assert.equal(log.transforms-snap.transforms,2)
assert.equal(log.indicators,snap.indicators)
run(timers)
assert.equal(log.meter,Math.round(cam.view.s/cam.fit*100))
assert(log.indicators>snap.indicators)
for(let i=0;i<120;i++)a.input(332,217,120)
run(frames);run(timers)
assert.equal(cam.view.s,cam.fit)
assert.equal(log.meter,100)
const pos=()=>[(349-cam.view.x)/cam.view.s,(278-cam.view.y)/cam.view.s]
const p=pos()
a.input(349,278,-80);a.input(349,278,-50)
run(frames);run(timers)
p.forEach((v,i)=>assert(Math.abs(v-pos()[i])<1e-6))
a.input(220,176,-30);a.input(220,176,-40)
cam.home(false)
run(frames);run(timers)
assert.deepEqual(cam.view,cam.base())
a.input(250,170,-122);a.input(250,170,-42)
cam.resize()
assert.deepEqual(cam.view,cam.base())
a.input(217,333,-88);a.input(217,333,-88)
cam.dispose();b.cam.dispose()
assert.equal(frames.size+timers.size,0)
console.log('PASS 80 same-frame inputs preserve every delta and anchor with 1 layout read, 2 transform writes, exact settle, resize, reset and teardown')