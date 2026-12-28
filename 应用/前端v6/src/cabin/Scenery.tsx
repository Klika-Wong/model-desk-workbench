import {memo,type CSSProperties,type SyntheticEvent} from 'react'

// Never mount a second texture for the selected room. Older packs can use
// the original decor via a single fallback if the built material is missing.
function restore(e:SyntheticEvent<HTMLImageElement>){
 const img=e.currentTarget,source=img.getAttribute('src')||''
 if(!source.includes('/palette/'))return
 img.dataset.original='yes'
 img.src=source.replace('/palette/','/decor/')
}
const material=(src:string)=>src.replace('/decor/','/palette/')
export const Scenery=memo(function Scenery({layer,src,rear,style}:{
 layer:'c-scenery'|'c-desk'|'c-lip';src:string;rear?:string;style?:CSSProperties
}){
 return <div className={layer+' c-plane'} style={style} aria-hidden="true">
  {rear&&<img key={rear} draggable={false} alt="" src={material(rear)} onError={restore}/>}
  <img key={src} draggable={false} alt="" src={material(src)} onError={restore}/>
  {rear&&<i className="c-light"/>}
 </div>
})
/** One continuous walkway per floor. The scenery is inert except for the
 * brass call button, which is offered only when there is a local animation. */
export function Concourse({count,call,ring}:{count:number;call:string;ring:()=>void}){
 return <>
  {count>1&&<div className="c-shaft">
   <div className="c-lift" aria-hidden="true"><i/><i/></div>
   {call&&<button type="button" className="c-call" aria-label={call} title={call} onClick={e=>{e.stopPropagation();ring()}}>
    <svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
     <path d="M5 16h14l-2-3V9a5 5 0 0 0-10 0v4zM10 19q2 3 4 0M12 4V2"/>
    </svg>
   </button>}
  </div>}
  {(count>2?[0,1]:[0]).map(level=>
   <div key={level} aria-hidden="true" className="c-concourse" data-level={level}>
    <div className="c-deck"/><div className="c-rail-edge"><i/><i/><i/><i/></div>
   </div>)}
  {count===3&&<div className="c-loggia" aria-hidden="true">
   <span/><span/><span/><b/><i/><em/><em/>
  </div>}
 </>
}