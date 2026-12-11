import { uiText, uiLocale } from '../i18n';
import { useMemo, useState } from 'react';
import { ReactFlow, Background, Controls, Position, MarkerType, type Node, type Edge } from '@xyflow/react';
import { useWorkbench } from '../store';
import { Badge } from './ui';
import { ModelLogo } from './ModelHosts';
import type { Run, Stage } from '../types/v6';

function parents(s:Stage) { return Array.isArray(s.depends_on)?s.depends_on:s.depends_on?[s.depends_on]:[]; }
function layout(run?:Run) {
  const stages=run?.stages || [], byId=new Map(stages.map(s=>[s.stage_id,s]));
  const depths=new Map<string,number>(), rows=new Map<number,number>();
  function depth(s:Stage, seen:Set<string>):number {
    const old=depths.get(s.stage_id);if(old!==undefined)return old;
    if(seen.has(s.stage_id)) return 0;
    const next=new Set(seen).add(s.stage_id);
    const upstream=parents(s).flatMap(id=>byId.has(id)?[byId.get(id)!]:[]);
    const d=upstream.length?1+Math.max(...upstream.map(p=>depth(p,next))):0;
    depths.set(s.stage_id,d);return d;
  }
  const nodes:Node[]=stages.map(s=>{
    const d=depth(s,new Set()), row=rows.get(d)||0; rows.set(d,row+1);
    const planned=s.requested_config || s, actual=s.applied_config;
    const different=actual && (actual.host!==planned.host || actual.model!==planned.model || actual.effort!==planned.effort);
    return {id:s.stage_id,position:{x:d*308,y:row*178},sourcePosition:Position.Right,targetPosition:Position.Left,
      className:'route-stage',data:{label:<div><small>{s.title}</small><div className="route-model"><small>{uiText("计划")}</small><ModelLogo host={planned.host} model={planned.model}/><strong title={planned.host+' · '+planned.model}>{planned.model}</strong></div>
        <div className="route-model"><small>{uiText("实际")}</small>{actual ? <><ModelLogo host={actual.host} model={actual.model}/><strong title={actual.host+' · '+actual.model}>{actual.model}</strong></> : <span>{s.state==='ready' || s.state==='waiting' ? uiText('待执行') : uiText('暂无型号记录')}</span>}</div>
        {different && <small className="route-changed">{uiText("执行配置已调整")}</small>}
        <small>{planned.host}{actual && ' → '+actual.host}</small><Badge state={s.state}/></div>}};
  });
  const edges:Edge[]=stages.flatMap(s=>parents(s).filter(id=>byId.has(id)).map(id=>({id:id+'→'+s.stage_id,source:id,target:s.stage_id,markerEnd:{type:MarkerType.ArrowClosed}})));
  return {nodes,edges,height:Math.min(510,Math.max(208,...Array.from(rows.values(),r=>r*178+38)))};
}
export default function CollaborationMap() {
  const {runs}=useWorkbench(), [id,setId]=useState('');
  const run=runs.find(r=>r.run_id===id)||runs[0];
  const locale=uiLocale();
  const graph=useMemo(()=>layout(run),[run,locale]);
  return <section className="collaboration-map"><div className="section-heading"><h3>{uiText("协作流程")}</h3>
    {run && <select aria-label={uiText("查看协作任务")} value={run.run_id} onChange={e=>setId(e.target.value)}>{runs.map(r=><option key={r.run_id} value={r.run_id}>{r.title}</option>)}</select>}</div>
    {!graph.nodes.length ? <p className="muted">{uiText("此项目尚无可展示的任务阶段。创建分阶段任务后，可在这里查看参与模型和依赖关系。")}</p> :
    <><p className="small muted">{uiText("箭头指向依赖上游结果的阶段。点开阶段明细可对照计划和执行记录。")}</p>
    <div className="route-canvas" style={{height:graph.height}}><ReactFlow key={run?.run_id} nodes={graph.nodes} edges={graph.edges} fitView fitViewOptions={{padding:0.12,maxZoom:1.1}} minZoom={0.18} maxZoom={1.4}
      nodesDraggable={false} nodesConnectable={false} deleteKeyCode={null} proOptions={{hideAttribution:true}}><Background/><Controls showInteractive={false}/></ReactFlow></div>
    <details open><summary>{uiText("阶段明细 ·")}{graph.nodes.length}</summary>{run?.stages.map(s=><p key={s.stage_id}><strong>{s.title}</strong> · {s.requested_config?.model || s.model} → {s.applied_config?.model || uiText('尚无执行型号记录')}{uiText(' · 上游 ')}{parents(s).map(id=>run.stages.find(x=>x.stage_id===id)?.title || id).join('、') || uiText('无')}</p>)}</details></>}
  </section>;
}

