import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';

type Skill = {name: string; source: string; scope: string; path: string};
type Magpie = {available: string[]; assigned: Record<string, string[]>; registered: boolean};
type Invocation = {id: string; at: string; task: string; host: string; model: string; applied_model?: string | null; origin: string | null;
  outcome: string | null; duration_ms: number | null; observations: {metric: string; value: number | null; quality: string}[]};
type Calls = {calls: Invocation[]; total: number};
const pageSize = 20;

export default function ProjectResources({project, openMemory, openUsage}: {
  project: string; openMemory: () => void; openUsage: () => void;
}) {
  const [view, setView] = useState<'skills' | 'calls' | 'magpie' | null>(null);
  const [editing, edit] = useState(''), [targets, setTargets] = useState(''), [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [skills, setSkills] = useState<Skill[]>([]);
  const [magpie, setMagpie] = useState<Magpie | null>(null);
  const [calls, setCalls] = useState<Calls | null>(null);
  const [query, setQuery] = useState(''), [offset, setOffset] = useState(0);
  const [error, setError] = useState(''), [loading, setLoading] = useState(false), [rev, refresh] = useState(0);
  useEffect(() => {
    if (!view) return;
    const ctrl = new AbortController();
    async function read() {
      setError(''); setLoading(true);
      const path = '/workspace/resources/' + view + '?project=' + enc(project);
      try {
        if (view === 'skills') {
          const r = await request<{skills: Skill[]}>(path, undefined, ctrl.signal);
          if (!ctrl.signal.aborted) setSkills(r.skills);
        } else if (view === 'magpie') {
          const r = await request<Magpie>(path, undefined, ctrl.signal);
          if (!ctrl.signal.aborted) setMagpie(r);
        } else {
          const r = await request<Calls>(path + '&offset=' + offset, undefined, ctrl.signal);
          if (!ctrl.signal.aborted) setCalls(r);
        }
      } catch (e) { if (!ctrl.signal.aborted) setError(String(e)); }
      finally { if (!ctrl.signal.aborted) setLoading(false); }
    }
    void read();
    return () => ctrl.abort();
  }, [project, view, offset, rev]);
  async function saveAssignment() {
    setSaving(true); setSaveError('');
    try {
      const result = await request<Magpie>('/workspace/resources/magpie', {
        project, skill: editing, agents: [...new Set(targets.split(/[,，\s]+/).filter(Boolean))],
      });
      setMagpie(result); edit('');
    } catch (e) { setSaveError(String(e)); }
    finally { setSaving(false); }
  }
  const filtered = skills.filter(s => (s.name + ' ' + s.source + ' ' + s.scope).toLowerCase().includes(query.trim().toLowerCase()));
  return <section className="hub-sources"><div className="section-heading"><h2>项目资源</h2>
    {view && <button onClick={() => refresh(v => v + 1)}>刷新</button>}</div>
    <nav className="row wrap" aria-label="项目资源">
      {([['skills','技能目录'],['magpie','Magpie 分配'],['calls','调用记录']] as const).map(([id, label]) =>
        <button key={id} aria-pressed={view === id} onClick={() => setView(view === id ? null : id)}>{label}</button>)}
      <button onClick={openUsage}>采集用量</button><button onClick={openMemory}>项目记忆</button>
    </nav>
    {view && (error ? <p role="alert">{error}</p> : loading ? <p>正在读取…</p> : <>
      {view === 'skills' && <><input aria-label="搜索技能" placeholder="搜索技能名称或来源" value={query} onChange={e => setQuery(e.target.value)}/>
        <p>匹配 {filtered.length} / {skills.length} 个技能文件</p>
        <div className="source-list scroll" style={{maxHeight: 270}}>{filtered.map(s =>
          <details key={s.path}><summary>{s.name} · {s.scope} · {s.source}</summary><code>{s.path}</code></details>)}</div></>}
      {view === 'magpie' && magpie && <><p>{magpie.registered ? '本项目已登记' : '本项目尚未登记'} · 技能库 {magpie.available.length} 项</p>
        <div className="source-list scroll" style={{maxHeight: 270}}>{magpie.available.map(name =>
          <div key={name}>{name} · {magpie.assigned[name]?.join('、') || '未分配到本项目'} <button disabled={saving} onClick={() => {
            edit(name); setTargets((magpie.assigned[name] || []).join(', ')); setSaveError('');
          }}>编辑分配</button></div>)}</div>
        {editing && <form onSubmit={e => {e.preventDefault(); void saveAssignment();}}>
          <label>{editing} 的客户端 ID（逗号分隔，留空解除分配）
            <input value={targets} onChange={e => setTargets(e.target.value)}/></label>
          <button disabled={saving}>保存分配</button><button type="button" disabled={saving} onClick={() => edit('')}>取消</button>
          {saveError && <p role="alert">{saveError}</p>}
        </form>}</>}
      {view === 'calls' && calls && <><p>当前项目共 {calls.total} 条调用记录</p>
        <div className="source-list scroll" style={{maxHeight: 300}}>{calls.calls.map(c => <details key={c.id}>
          <summary>{c.at.slice(0, 19).replace('T',' ')} · {c.host} · {c.model}</summary>
          {c.applied_model && c.applied_model !== c.model && <p>请求型号 {c.model} · 宿主返回型号 {c.applied_model}</p>}
          <p>任务 {c.task} · 调用 {c.id} · 来源 {c.origin || '未标记'} · {c.outcome || '未结束'}</p>
          {c.observations.map((o,i) => <span key={i}>{o.metric} {o.value ?? '未知'}（{o.quality}） </span>)}</details>)}</div>
        <div className="row"><button disabled={offset === 0} onClick={() => setOffset(offset-pageSize)}>上一页</button>
        <button disabled={offset+pageSize >= calls.total} onClick={() => setOffset(offset+pageSize)}>下一页</button></div></>}
    </>)}
  </section>;
}
