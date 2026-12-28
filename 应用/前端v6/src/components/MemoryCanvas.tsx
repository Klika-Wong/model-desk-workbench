import {useLayoutEffect, useMemo, useRef, type Dispatch, type SetStateAction, type RefObject} from 'react';
import {ReactFlow, Background, BackgroundVariant, Controls, Handle, Position, NodeResizer,
  addEdge, applyEdgeChanges, applyNodeChanges, type Node, type Edge, type NodeProps,
  type ReactFlowInstance, type Viewport} from '@xyflow/react';
import {FileText, Pin, Folder} from 'lucide-react';
import { uiText, uiLocale } from '../i18n';
import type {MemoryEntry} from '../types/v6';
import {frameLabel,reparent} from './MemoryFrames';
import {Badge} from './ui';
import {kinds} from './memoryKinds';

export function Frame({id,data,selected}:NodeProps) {
  return <div className="studio-frame"><NodeResizer isVisible={selected} minWidth={180} minHeight={90}/><Handle type="target" position={Position.Left}/><Handle type="source" position={Position.Right}/><strong><Folder size={13}/>{frameLabel(id,String(data.label))}</strong></div>;
}
function MemoryNode({ data }: NodeProps) { const entry = data.entry as MemoryEntry | undefined; return <div className="memory-node"><Handle type="target" position={Position.Left}/><div className="row spread"><span className="node-kind"><FileText size={12}/>{uiText(kinds[entry?.kind || '']) || entry?.kind || uiText('记忆')}</span>{entry?.pinned && <Pin size={12}/>}</div><strong>{entry?.title || String(data.label || uiText('记忆节点'))}</strong><p>{entry?.text.startsWith(entry.title+'\n') ? entry.text.slice(entry.title.length).trimStart() : entry?.text || ''}</p><div className="row spread"><Badge state={entry?.stage || 'candidate'}/><small>{entry?.updated_at ? new Date(entry.updated_at).toLocaleDateString(uiLocale()) : ''}</small></div><Handle type="source" position={Position.Right}/></div>; }
const nodeTypes = { memory: MemoryNode, folder: Frame };

// React Flow mounts even off-screen nodes when their port geometry is unknown.
// Supply the two side ports for memory cards only. Use actual measurements
// once visible. These display hints never enter the persisted layout.
function initialPorts(node:Node): Node {
  if(node.type !== 'memory' || node.handles) return node;
  const width=node.measured?.width ?? node.width ?? node.initialWidth ?? 214;
  const height=node.measured?.height ?? node.height ?? node.initialHeight ?? 148;
  const y=height/2-3;
  return {...node,handles:[
    {type:'target',position:Position.Left,x:-3,y,width:6,height:6},
    {type:'source',position:Position.Right,x:width-3,y,width:6,height:6},
  ]};
}

type Props = {
  ready:(value:boolean)=>void;
  instance:RefObject<Pick<ReactFlowInstance,'setCenter'|'fitView'>|null>;
  viewport:RefObject<Viewport|null>;
  tool:'select'|'hand';
  checkpoint:()=>void;
  changed:()=>void;
  canvasNodes:Node[];
  edges:Edge[];
  setNodes:Dispatch<SetStateAction<Node[]>>;
  setEdges:Dispatch<SetStateAction<Edge[]>>;
  openEntry:(item:Pick<MemoryEntry,'id'>)=>void;
};

export default function MemoryCanvas({ready,instance,viewport,tool,checkpoint,changed,
  canvasNodes,edges,setNodes,setEdges,openEntry}:Props) {
  const mounted=useRef(false);
  const displayed=useMemo(()=>canvasNodes.length>100 ? canvasNodes.map(initialPorts) : canvasNodes,[canvasNodes]);
  useLayoutEffect(()=>{
    mounted.current=true;
    return ()=>{mounted.current=false;instance.current=null;};
  },[instance]);
  return <ReactFlow<Node,Edge>
    onlyRenderVisibleElements={canvasNodes.length > 100}
    onInit={flow=>{if(mounted.current){instance.current=flow;ready(true);}}} nodesDraggable={tool==="select"} panOnDrag={tool==="hand" ? true : [1,2]} selectionOnDrag={tool==="select"}
    onNodeDragStart={checkpoint} nodes={displayed} edges={edges} nodeTypes={nodeTypes}
    onNodesChange={changes => { setNodes(all => applyNodeChanges(changes, all)); if (changes.some(c => c.type === 'dimensions' && c.resizing === false)) changed(); if (changes.some(c => ['position', 'remove', 'add', 'replace'].includes(c.type))) changed(); }}
    onEdgesChange={changes => { setEdges(all => applyEdgeChanges(changes, all)); if (changes.some(c => c.type !== 'select')) changed(); }}
    onConnect={connection => { checkpoint(); setEdges(all => addEdge(connection, all)); changed(); }}
    onNodeClick={(_, node) => { if (node.type === 'memory') openEntry(node.data.entry as MemoryEntry); }}
    onNodeDragStop={(_,node)=>{setNodes(all=>reparent(node,all));changed();}} minZoom={0.25} maxZoom={2} defaultViewport={viewport.current ?? {x:12,y:36,zoom:0.93}}
    onMoveEnd={(_,value)=>{if(mounted.current)viewport.current=value;}} fitView={!viewport.current && canvasNodes.length <= 100} fitViewOptions={{ padding: 0.3 }} deleteKeyCode={['Backspace', 'Delete']} proOptions={{ hideAttribution: true }}><Background variant={BackgroundVariant.Dots} gap={22} size={1}/><Controls showInteractive={false}/></ReactFlow>;
}
