import { useResourcePolicy } from '../resourcePolicy';
import { useLayoutEffect, useRef, useState } from 'react';
import type { Node } from '@xyflow/react';
import { uiText } from '../i18n';
import { frameLabel } from './MemoryFrames';
import type { MemoryEntry } from '../types/v6';

const rowHeight = 32;
type Props = {
  rows: Node[];
  info: Map<Node, {depth:number; folded:boolean}>;
  toggle: (node:Node)=>void;
  open: (node:Node)=>void;
};

export default function MemoryLayers({rows,info,toggle,open}:Props) {
  const pane = useRef<HTMLElement>(null);
  const focusFrame = useRef<number | undefined>(undefined);
  const [top,setTop] = useState(0);
  const [height,setHeight] = useState(800);
  const {virtualAbove, overscan} = useResourcePolicy();
  const virtual = rows.length > virtualAbove;
  useLayoutEffect(() => {
    const el = pane.current;
    if (!el || !virtual) return;
    const measure = () => {setHeight(el.clientHeight); setTop(el.scrollTop);};
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    measure();
    return () => {
      observer.disconnect();
      if (focusFrame.current !== undefined) cancelAnimationFrame(focusFrame.current);
      focusFrame.current = undefined;
    };
  },[virtual]);
  const length = Math.ceil(height/rowHeight) + 2*overscan;
  const first = virtual ? Math.max(0,Math.min(rows.length-length,Math.floor(top/rowHeight)-overscan)) : 0;
  const end = virtual ? Math.min(rows.length,first+length) : rows.length;
  function focusRow(index:number) {
    const el=pane.current;
    if(!el || index<0 || index>=rows.length) return;
    el.scrollTop = Math.max(0, index*rowHeight-height/2);
    setTop(el.scrollTop);
    if (focusFrame.current !== undefined) cancelAnimationFrame(focusFrame.current);
    focusFrame.current = requestAnimationFrame(()=>{
      focusFrame.current = undefined;
      el.querySelector<HTMLButtonElement>('[data-index="'+index+'"] button[title]')?.focus();
    });
  }
  return <aside ref={pane} className={'studio-layers'+(virtual?' virtual-layers':'')}
    onScroll={e=>{if(virtual)setTop(e.currentTarget.scrollTop);}}>
    <h3>{uiText('图层')}</h3>
    {first>0 && <div aria-hidden="true" style={{height:first*rowHeight}}/>}
    {rows.slice(first,end).map((n,i)=>{
      const title=frameLabel(n.id,String(n.data.label || (n.data.entry as MemoryEntry)?.title));
      const index=first+i;
      return <div key={n.id} data-index={index} style={{paddingLeft:Math.min(4,info.get(n)!.depth)*9,height:virtual?rowHeight:undefined}}
        onKeyDown={event=>{
          if(!virtual)return;
          const next = ({ArrowDown:index+1, ArrowUp:index-1, Home:0, End:rows.length-1} as Record<string,number>)[event.key];
          if (next!==undefined) {event.preventDefault();focusRow(next);}
        }}>
        {n.type==='folder' && <button aria-label={uiText("展开或折叠分组")} onClick={()=>toggle(n)}>{n.data.folded?'▸':'▾'}</button>}
        <button title={title} onClick={()=>open(n)}>{title}</button>
      </div>;
    })}
    {end<rows.length && <div aria-hidden="true" style={{height:(rows.length-end)*rowHeight}}/>}
  </aside>;
}
