import {strict as assert} from 'node:assert'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import {readFileSync} from 'node:fs'
const entry=fileURLToPath(new URL('../src/cabin/attention.ts',import.meta.url))
const out=await build({entryPoints:[entry],write:false,bundle:true,format:'esm',platform:'node'})
const {atDesk,dismiss,frame,proximity,releaseCell,turn}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))
const u={key:'one',pose:'sleep',el:{dataset:{face:'gemini'},ownerDocument:{createElement(){}},appendChild(i){this.active=i}}}
assert.equal(frame(u,0),'doze')
turn(u,0)
assert.deepEqual([0,210,1240,1540,1700].map(t=>frame(u,t)),['stir','attend','attend','stir','doze'])
dismiss(u)
assert(!proximity(u,2500,'b',260,0,-2,0))
const seated={key:'resting',pose:'sleep'}
assert(proximity(seated,999,'visitor',-230,85,16,0))
assert.equal(frame(seated,1000),'stir')
assert.equal(frame(seated,1400),'glance')
assert.equal(frame(seated,2400),'doze')
assert(!proximity(u,2500,'b',122,142,-2,0))
assert(!proximity(u,2500,'b',122,0,2,0))
assert(proximity(u,2500,'b',-150,40,2,0))
assert.equal(frame(u,2790),'glance')
assert.equal(u.attention.side,-1)
proximity(u,3000,'b',0,40,2,0)
assert.equal(frame(u,3000),'attend')
proximity(u,3200,'b',60,40,2,0)
assert.equal(u.attention.side,1)
dismiss(u)
assert(!proximity(u,3999,'b',150,40,-2,0))
u.pose='typing'
turn(u,4100)
assert.equal(frame(u,4100),'attend')
assert.equal(frame(u,5900),undefined)
assert.equal(u.pose,'typing')
dismiss(u)
const loads=[]
globalThis.Image=class {
 style={}
 naturalWidth=368
 set src(s){this.url=s;loads.push(this)}
 getAttribute(){return this.url}
 remove(){this.removed=true}
 decode(){return Promise.resolve()}
}
u.pose='sleep'
const paint=t=>atDesk(u,t,()=>assert.fail())
paint(6200)
assert.equal(loads.length,1)
assert(loads[0].url.endsWith('gemini-doze.webp'))
loads[0].onload();await Promise.resolve()
assert.equal(u.el.dataset.expression,'doze')
turn(u,6250)
paint(6250)
assert.equal(u.el.dataset.expression,'doze')
paint(6340)
loads[1].onload();await Promise.resolve()
assert.equal(u.el.dataset.expression,'stir')
paint(6670)
assert.equal(u.el.dataset.expression,'attend')
assert.equal(loads.length,2)
paint(8200)
loads[2].onload()
releaseCell(u)
await Promise.resolve()
assert.equal(u.el.dataset.expression,undefined)
assert.equal(u.cell,undefined)
for(const id of ["deepseek","gemini","grok","qwen","glm","kimi","doubao","ernie","minimax","hunyuan","metamuse","mimo","mistral","chatgpt","claude"]){
 for(const [name,w,h] of [['doze',368,234],['notice',1104,328]]){
  const bytes=readFileSync(new URL('../public/cabin/cast/'+id+'-'+name+'.webp',import.meta.url))
  assert.equal(bytes.toString('ascii',12,16),'VP8L')
  assert.equal(1+(bytes.readUInt32LE(21)&16383),w)
  assert.equal(1+((bytes.readUInt32LE(21)>>>14)&16383),h)
 }
}
console.log('PASS 60 registered cels, gaze timeline, approach, retreat, cooldown, late decode, work continuity')