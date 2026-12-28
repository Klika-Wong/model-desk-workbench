import {strict as assert} from 'node:assert'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import {readFileSync} from 'node:fs'
const out=await build({entryPoints:[fileURLToPath(new URL('../src/cabin/contact.ts',import.meta.url))],write:false,bundle:true,format:'esm',platform:'node'})
const {drawing,soloCell,pass,placement,ContactScene,soloPose}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))
const sprite=readFileSync(new URL('../public/cabin/partners-12.webp',import.meta.url))
assert.equal(sprite.toString('ascii',8,16),'WEBPVP8X')
assert(sprite[20]&16)
assert.equal(sprite.readUIntLE(24,3)+1,362*4)
assert.equal(sprite.readUIntLE(27,3)+1,362*3)
function actor(face,cast='standard'){return {dataset:{face,cast}}}
const a=actor('chatgpt'),b=actor('claude')
for(const kind of ['toast','readTogether','approved','returned','assist']){
 const forward=placement(kind,a,b),reverse=placement(kind,b,a)
 assert(forward.bespoke)
 assert.deepEqual([forward.a,forward.b],[reverse.b,reverse.a])
 for(const other of [actor('deepseek'),a,actor('claude','chibi')])assert.equal(placement(kind,a,other).bespoke,false)
}
const used=new Set()
for(let t=0;t<3100;t+=20){
 for(const kind of ['toast','readTogether','assist','returned','approved']){
  const left=drawing('chatgpt',kind,t,true),right=drawing('claude',kind,t,false)
  assert.equal(left%2,0);assert.equal(right%2,1)
  used.add(left);used.add(right)
  if(kind==='assist'&&Math.abs(pass(t).x)<=7)assert.deepEqual([left,right],[10,11])
 }
 assert(pass(t).x<=pass(t+20).x)
}
assert.equal(used.size,12)
assert.equal(soloCell('chatgpt','book',220),6)
assert.equal(soloCell('claude','book',220),-1)
assert.equal(soloCell('chatgpt','tea',850),4)
assert.equal(soloCell('claude','tea',850),5)
let requested=0,mounted=0
globalThis.Image=class{constructor(){requested++}decode(){return Promise.reject(Error('fixture'))}}
const fx={dataset:{},ownerDocument:{createElement:()=>({getContext:()=>({setTransform(){}}),remove(){mounted--}})},appendChild(){mounted++}}
const fallback=new ContactScene(fx,'toast',true,a,b)
fallback.mount()
assert.equal(fx.dataset.render,'table');assert.equal(a.dataset.act,undefined)
fallback.release();assert.equal(mounted,0)
const q=new ContactScene(fx,'toast',true,actor('chatgpt','chibi'),actor('claude','chibi'))
q.mount();assert.equal(requested,1);q.release()
const unavailable={el:a,art:{style:{removeProperty(){}}},time:500,pose:'tea'}
soloPose(unavailable,true);assert.equal(a.dataset.solo,undefined)
soloPose(unavailable,false);assert.equal(unavailable.solo,undefined)
assert.equal(mounted,0)
console.log('PASS 12 cels used, reversed partners, contact timing, solo poses, Q mode, missing sheet and teardown')