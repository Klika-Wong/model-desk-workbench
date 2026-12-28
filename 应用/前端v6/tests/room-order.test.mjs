import {strict as assert} from 'node:assert'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
const out=await build({entryPoints:[fileURLToPath(new URL('../src/cabin/port.ts',import.meta.url))],write:false,bundle:true,format:'esm',platform:'node'})
const {resolveOrder}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'))

const project={path:'C:/临时项目'}
const host={label:'Claude Code',installed:true,efforts:['low','high']}
const row={host:'claude',model:'Claude-Example',enabled:true,dispatch_allowed:true,default_effort:'low'}
const order={path:project.path,host:'Claude Code',model:'claude-example',effort:'high'}
const data={hosts:{claude:host},pool:{entries:[row]},active_project:project}
const resolve=(change={},rows=[row])=>resolveOrder({...data,pool:{entries:rows}},{...order,...change})
assert.equal(resolve().default_effort,'high')
assert.equal(row.default_effort,'low')
assert.equal(resolve({effort:''}).default_effort,'low')
assert.equal(resolve({effort:'extreme'}),undefined)
assert.equal(resolve({},[{...row,efforts:['low']}]),undefined)
assert.equal(resolve({model:'claude'}),undefined)
assert.equal(resolve({host:'other'}),undefined)
assert.equal(resolve({path:'other'}),undefined)
assert.equal(resolve({},[row,{...row}]),undefined)
assert.equal(resolve({},[row,{...row,host:'other'}]).host,'claude')
assert.equal(resolve({},[{...row,host_installed:false}]),undefined)
assert.equal(resolve({},[{...row,dispatch_allowed:false}]),undefined)
assert.equal(resolve({},[{...row,enabled:false}]),undefined)
host.installed=false
assert.equal(resolve(),undefined)
console.log('PASS exact host/model, effort, host capability, live policy, missing and ambiguous selection, project switch')