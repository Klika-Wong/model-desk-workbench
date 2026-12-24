import { useEffect, useRef, useState } from 'react';
import { request } from '../api/client';
import { uiText as t } from '../i18n';
import type { ReferenceItem } from './ReferenceWindow';

export type EvidenceRole = 'fact' | 'rule';
export type ChosenSource = ReferenceItem & {version:string};
type Model = {id:string;model:string;host:string;mode:string;enabled:boolean};
type Result = {status:string;answer:string;model:string;mode:string;route?:string[];routeReason?:string;reads:{role:string;chars:number}[];
  evidence:{role:EvidenceRole;purpose?:"excluded";title:string;version:string;line:number;quote:string}[]};
export const roleNames = {fact:'项目事实',rule:'适用条款'};

export default function EvidenceQuestion({sources,clear}:{sources:Partial<Record<EvidenceRole,ChosenSource>>;
  clear:(role:EvidenceRole)=>void}) {
  const [models,setModels]=useState<Model[]>([]), [modelId,setModel]=useState('');
  const [question,setQuestion]=useState(''), [result,setResult]=useState<Result>(), [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const generation=useRef(0);
  useEffect(()=>{
    const ctrl=new AbortController();
    request<{models:Model[]}>('/workspace/catalog/question-models',undefined,ctrl.signal).then(data=>{
      if (ctrl.signal.aborted) return;
      setModels(data.models);setModel('auto');
    }).catch(e=>{if (!ctrl.signal.aborted) setError(String(e));});
    return ()=>ctrl.abort();
  },[]);
  useEffect(()=>{generation.current++;setResult(undefined);},[sources,question,modelId]);
  const model=models.find(m=>m.id===modelId);
  async function submit() {
    if (busy) return;
    const rev=generation.current;
    setBusy(true);setError('');setResult(undefined);
    try {
      const answer=await request<Result>('/workspace/catalog/question',{...sources,question,modelId});
      if (rev===generation.current) setResult(answer);
    } catch(e) {if(rev===generation.current)setError(String(e));} finally {setBusy(false);}
  }
  return <section className="knowledge-form" aria-label={t('依据资料提问')}>
    <p>{t('从下方文件或项目记忆中选择事实与条款。')}</p>
    {(['fact','rule'] as const).map(role=><div className="row wrap" key={role}><strong>{t(roleNames[role])}</strong>
      <span>{sources[role]?.label || t('待选择')}</span>{sources[role] && <button disabled={busy} onClick={()=>clear(role)}>{t('移除')}</button>}</div>)}
    <label>{t('答题模型')} <select disabled={busy} value={modelId} onChange={e=>setModel(e.target.value)}>
      <option value="auto">{t('自动 · 先分步取证')}</option>
      {models.map(m=><option key={m.id} value={m.id} disabled={!m.enabled}>{m.model} · {t(m.mode==='autonomous'?'自主取段':'分步取证')}</option>)}</select></label>
    <label>{t('资料问题')}<textarea value={question} disabled={busy} onChange={e=>setQuestion(e.target.value)} rows={3}/></label>
    <button disabled={busy||!question.trim()||(modelId!=='auto'&&!model)||!modelId} onClick={()=>void submit()}>{t(busy?'正在取证…':'核对依据并回答')}</button>
    {error && <p role="alert">{error}</p>}
    {result && <article aria-label={t('取证结果')} className="select-text"><strong>{t(result.status==='answered'?'依据齐全':'证据不足')}</strong>
      <p>{result.answer}</p>
      {result.evidence.map(e=><div key={[e.role,e.version,e.line].join(':')}><small>{t(e.purpose==='excluded'?'排除依据':roleNames[e.role])} · {e.title} · {t('行号')} {e.line} · {e.version.slice(0,8)}</small>
        <blockquote>{e.quote}</blockquote></div>)}
      {result.routeReason && <p>{result.routeReason}</p>}
      <small>{result.route ? (result.route.join(' → ') || t('未调用模型')) : result.model} · {t('取段次数')} {result.reads.length}</small></article>}
  </section>;
}
