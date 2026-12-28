import { Search, X } from 'lucide-react';
import { useRef } from 'react';
import { uiText } from '../i18n';

type Counts = Record<string, number>;
type Props = {
  counts?: Counts; stage: string; query: string;
  select: (stage: string) => void; search: (query: string) => void;
};

export function memoryStages(counts?: Counts) {
  // The V6 candidate query includes records whose supporting evidence changed.
  const pending = counts && (counts.candidate ?? 0) + (counts.needs_review ?? 0);
  return [
    {id: 'active', label: '有效', count: counts?.active},
    {id: 'candidate', label: '待确认', count: pending},
    {id: 'needs_review', label: '待复核', count: counts?.needs_review, optional: true},
    {id: 'superseded', label: '已替代', count: counts?.superseded, optional: true},
    {id: 'discarded', label: '回收区', count: counts?.discarded},
    {id: 'all', label: '全部', count: counts?.total},
  ];
}

export default function MemoryFilters({counts,stage,query,select,search}: Props) {
  const input = useRef<HTMLInputElement>(null);
  const clear = () => {search(''); input.current?.focus();};
  return <div className="memory-filters">
    <div role="group" aria-label={uiText('按记忆状态筛选')} className="memory-stages">
      {memoryStages(counts).filter(item => !item.optional || item.count || item.id === stage).map(item =>
        <button key={item.id} type="button" aria-pressed={item.id===stage} data-stage={item.id}
          title={item.id==='candidate' && counts?.needs_review ? uiText('待确认包含证据变化后待复核的记忆') : undefined}
          onClick={()=>select(item.id)}>
          {uiText(item.label)}
          {!query.trim() && item.count != null && <span>{item.count}</span>}
        </button>)}
    </div>
    <div className="search-field">
      <Search size={15} aria-hidden="true"/>
      <input ref={input} placeholder={uiText('搜索记忆…')} aria-label={uiText('搜索记忆')}
        value={query} onChange={event=>search(event.target.value)}/>
      {query && <button type="button" className="icon-button" aria-label={uiText('清除搜索')}
        onClick={clear}><X size={15}/></button>}
    </div>
  </div>;
}
