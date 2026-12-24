import { uiText } from '../i18n';
import { Handle, Position, NodeResizer, type Node, type NodeProps } from '@xyflow/react';
import { Folder } from 'lucide-react';
import type { MemoryEntry } from '../types/v6';

export function frameLabel(id:string,label:string) {
  return ['frame-parent','frame-public','frame-local','frame-project'].includes(id) ? uiText(label) : label;
}
export function Frame({id,data,selected}:NodeProps) {
  return <div className="studio-frame"><NodeResizer isVisible={selected} minWidth={180} minHeight={90}/><Handle type="target" position={Position.Left}/><Handle type="source" position={Position.Right}/><strong><Folder size={13}/>{frameLabel(id,String(data.label))}</strong></div>;
}
export function chain(node:Node,nodes:Node[]) {
  const path:Node[] = [], seen = new Set([node.id]);
  let parent = nodes.find(n=>n.id===node.parentId);
  while(parent && !seen.has(parent.id)) {
    path.unshift(parent); seen.add(parent.id);
    parent=nodes.find(n=>n.id===parent!.parentId);
  }
  return path;
}
// One lookup per parent instead of rescanning the entire canvas for every layer.
// Keep the first ID and terminate cycles just as chain() does for saved layouts.
export function frameInfo(nodes: Node[]) {
  const byId = new Map<string, Node>();
  for (const node of nodes) if (!byId.has(node.id)) byId.set(node.id, node);
  const info = new Map<Node, { depth: number; folded: boolean }>();
  const seen = new Set<string>();
  for (const node of nodes) {
    seen.clear();
    seen.add(node.id);
    let depth = 0, folded = false;
    let parent = node.parentId === undefined ? undefined : byId.get(node.parentId);
    while (parent && !seen.has(parent.id)) {
      seen.add(parent.id);
      depth++;
      if (parent.data.folded) folded = true;
      parent = parent.parentId === undefined ? undefined : byId.get(parent.parentId);
    }
    info.set(node, {depth, folded});
  }
  return info;
}
export function absolute(n:Node,all:Node[]) {
  return chain(n,all).reduce((p,a)=>({x:p.x+a.position.x,y:p.y+a.position.y}),{...n.position});
}
export function reparent(node:Node,all:Node[]) {
  const pos=absolute(node,all);
  const candidates=all.filter(f=>{
    if(f.id===node.id || f.type!=='folder' || f.data.folded || chain(f,all).some(a=>a.id===node.id || a.data.folded)) return false;
    const p=absolute(f,all);
    return pos.x>=p.x && pos.y>=p.y && pos.x<p.x+Number(f.measured?.width||f.style?.width||560) && pos.y<p.y+Number(f.measured?.height||f.style?.height||380);
  }).sort((a,b)=>chain(b,all).length-chain(a,all).length);
  const parent=candidates[0];
  if(parent?.id===node.parentId) return all;
  const origin=parent?absolute(parent,all):{x:0,y:0};
  const updated=all.map(n=>n.id===node.id?{...n,parentId:parent?.id,position:{x:pos.x-origin.x,y:pos.y-origin.y}}:n)
    .sort((a,b)=>Number(b.type==='folder')-Number(a.type==='folder'));
  const info = frameInfo(updated);
  return updated.sort((a,b)=>info.get(a)!.depth-info.get(b)!.depth);
}
export function initialLayout(entries:MemoryEntry[],name:string):Node[] {
  const nodes:Node[]=[];
  let x=30,maxHeight=190;
  const groups = new Map<string,MemoryEntry[]>();
  for(const entry of entries) {
    const key=entry.pool_source?.scope || 'project';
    const group = groups.get(key);
    if (group) group.push(entry);
    else groups.set(key,[entry]);
  }
  if(!groups.size) groups.set('project',[]);
  for(const [scope,items] of groups) {
    const id='frame-'+scope, cols=Math.min(2,Math.max(1,items.length));
    const width=cols*234+32,height=Math.max(150,Math.ceil(items.length/cols)*136+58);
    const label=({parent:'上级定向导入',public:'公共池导入',local:'本地池导入',project:'项目记忆'} as Record<string,string>)[scope] || '历史导入';
    nodes.push({id,parentId:'frame-root',type:'folder',position:{x,y:60},style:{width,height},data:{label}});
    items.forEach((entry,i)=>nodes.push({id:entry.id,parentId:id,type:'memory',position:{x:20+(i%cols)*234,y:44+Math.floor(i/cols)*136},style:{width:214},data:{entry}}));
    x+=width+30;maxHeight=Math.max(maxHeight,height);
  }
  nodes.unshift({id:'frame-root',type:'folder',position:{x:0,y:0},style:{width:x,height:maxHeight+96},data:{label:name}});
  return nodes;
}
