/** Run with node --expose-gc tests/verify_canvas_history.mjs. No UI or backend. */
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';
const source = new URL(existsSync(new URL('./CanvasHistory.ts', import.meta.url))
  ? './CanvasHistory.ts' : '../src/components/CanvasHistory.ts', import.meta.url);
const {canvasSnapshot} = await import(source.href);

const layout = JSON.stringify({
  nodes:Array.from({length:1200}, (_, i) => ({
    id:'m'+i, type:'memory', parentId:'folder', position:{x:i%2*234+20,y:44+Math.floor(i/2)*136},
    style:{width:214}, data:{}
  })),
  edges:[{id:'link',source:'m0',target:'m1',style:{strokeWidth:2}}]
});

function reopen(i) {
  const value = JSON.parse(layout);
  value.nodes[0].position.x += i;
  value.nodes.unshift({id:'folder',type:'folder',position:{x:0,y:0},data:{label:'root',folded:false}});
  for (const node of value.nodes) {
    if (node.type==='memory') node.data.entry = {id:node.id,text:'private-preview-'+i};
  }
  return value;
}

// The previous implementation shares by object identity only.
function oldSnapshot(value, _, geometry) {
  const nodes = value.nodes.map(node => {
    if (node.type !== 'memory') return node;
    if (!geometry.has(node)) geometry.set(node,{...node,data:{}});
    return geometry.get(node);
  });
  return {nodes, edges:value.edges};
}

function exercise(snapshot) {
  global.gc?.();
  const initial = process.memoryUsage().heapUsed;
  const history = [];
  const cache = new WeakMap();
  for (let i=0; i<30; i++) {
    history.push(snapshot(reopen(i), history.at(-1), snapshot===oldSnapshot ? cache : new WeakMap()));
  }
  global.gc?.();
  const retained = global.gc ? process.memoryUsage().heapUsed - initial : null;
  const unique = new Set(history.flatMap(h=>h.nodes.filter(n=>n.type==='memory'))).size;
  for (let i=0; i<history.length; i++) {
    assert.equal(history[i].nodes[1].position.x,20+i);
    assert.ok(history[i].nodes.every(n=>!n.data.entry));
  }
  return {retained, unique};
}
const before = exercise(oldSnapshot);
const after = exercise(canvasSnapshot);
assert.equal(before.unique,36000);
assert.equal(after.unique,1229);
console.log(JSON.stringify({case:'30 reopens / 1200 cards / one moved each time',before,after}));

const first = canvasSnapshot(reopen(1),undefined,new WeakMap());
const same = canvasSnapshot(reopen(1),first,new WeakMap());
assert.equal(same.nodes,first.nodes);
assert.equal(same.edges,first.edges);
const input = reopen(1);
input.nodes[0].data.folded = true;
input.nodes[2].style.width = 412;
input.nodes[3].parentId = 'other';
input.nodes[4].selected = true;
input.nodes.unshift({id:'other',type:'folder',position:{x:2,y:0},data:{label:'second'}});
input.edges[0].style.strokeWidth = 3;
const changed = canvasSnapshot(input,first,new WeakMap());
assert.deepEqual(changed,oldSnapshot(input,null,new WeakMap()));
assert.equal(first.nodes[0].data.folded,false);
assert.equal(first.nodes[2].style.width,214);
assert.equal(first.edges[0].style.strokeWidth,2);
assert.equal(changed.nodes[6],first.nodes[5]);
assert.equal(changed.nodes[1].data.folded,true);
assert.equal(changed.nodes[5].selected,true);
const restored = canvasSnapshot(reopen(1),changed,new WeakMap());
assert.deepEqual(restored,first);
console.log('PASS: structural reuse, order, reparenting, fold, style, selection, edge and undo geometry');
