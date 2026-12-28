import {strict as assert} from 'node:assert'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
const source=fileURLToPath(new URL('../src/cabin/',import.meta.url))
const result=await build({stdin:{contents:"export * from './scene';export * from './port'",resolveDir:source},write:false,bundle:true,format:'esm',platform:'node'})
const {hierarchy,branch,aroundTable,seatY,footprint,ground,station}=await import('data:text/javascript;base64,'+Buffer.from(result.outputFiles[0].contents).toString('base64'))
const folders=['Q:/Atlas/one/Draft','Q:/Atlas','Q:/Atlas2','Q:/Atlas/one','Q:/Orbit/one','Q:/Orbit'].map(path=>({name:path.split('/').at(-1),path}))
const tree=hierarchy([...folders,{name:'lost',path:'Q:/Atlas/hidden',available:false},{name:'one',path:'q:\\atlas\\one'}])
assert.equal(tree.length,6)
assert.deepEqual(branch(tree,'Q:/Atlas').map(a=>a.project.name),['Atlas','one','Draft'])
assert.equal(tree.find(r=>r.project.name==='Draft').lineage.length,2)
assert.equal(branch(tree,'Q:/Orbit').length,2)
assert.equal(branch(tree,'Q:/Atlas2').length,1)
assert.equal(hierarchy([{path:'/Proof',name:'Proof'},{path:'/proof',name:'proof'}]).length,2)
assert.equal(hierarchy([{path:'/p',name:'parent',parent_path:'/c'},{path:'/c',name:'child',parent_path:'/p'}]).length,2)
const anchors=[{x:103,y:279},{x:677,y:283},{x:280,y:seatY},{x:502,y:seatY}]
for(let i=0;i<4;i++){
 const s=station(i)
 assert(!/[13]d-places/.test(s.asset))
 anchors.push(...Object.values(s.stops))
}
for(let x=0;x<=800;x+=80)for(const y of [0,320,350,405])anchors.push(ground(x,y))
let segments=0
for(const a of anchors)for(const b of anchors.slice(2)){
 let p=a
 for(const q of aroundTable(a,b)){
   segments++
   for(let n=0;n<=100;n++){
      const x=p.x+(q.x-p.x)*n/100,y=p.y+(q.y-p.y)*n/100
      assert(!(x>=footprint.left&&x<=footprint.right&&y>footprint.back&&y<footprint.front),'foot inside desk')
   }
   p=q
 }
 assert.deepEqual(p,b)
}
console.log('PASS generic folder branches, same names, cycles, unavailable folders, desk avoidance',anchors.length*(anchors.length-2),'paths',segments,'segments')