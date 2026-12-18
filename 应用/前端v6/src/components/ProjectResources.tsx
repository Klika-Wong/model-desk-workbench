import { uiError, uiText } from '../i18n';
import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';

type Skill = {name: string; source: string; scope: string; path: string};
type Magpie = {available: string[]; assigned: Record<string, string[]>; registered: boolean};
type Invocation = {id: string; at: string; task: string; host: string; model: string; applied_model?: string | null; origin: string | null;
  outcome: string | null; duration_ms: number | null; observations: {metric: string; value: number | null; quality: string}[]};
type Calls = {calls: Invocation[]; total: number};
const pageSize = 20;

type ResourceView = 'skills' | 'magpie' | 'calls' | 'tasks';

export default function ProjectResources({project, openMemory, openUsage, view, setView}: {
  view: ResourceView; setView: (view: ResourceView) => void;
  project: string; openMemory: () => void; openUsage: () => void;
}) {
  const [editing, edit] = useState(''), [targets, setTargets] = useState(''), [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [skills, setSkills] = useState<Skill[]>([]);
  const [shared, setShared] = useState<Record<string, {source: string; status: string}>>({});
  const [skillTarget, setSkillTarget] = useState('codex');
  const [magpie, setMagpie] = useState<Magpie | null>(null);
  const [calls, setCalls] = useState<Calls | null>(null);
  const [query, setQuery] = useState(''), [offset, setOffset] = useState(0);
  const [error, setError] = useState(''), [loading, setLoading] = useState(false), [rev, refresh] = useState(0);
  useEffect(() => {
    if (view === 'tasks') return;
    const ctrl = new AbortController();
    async function read() {
      setError(''); setLoading(true);
      const path = '/workspace/resources/' + view + '?project=' + enc(project);
      try {
        if (view === 'skills') {
          const r = await request<{skills: Skill[]; shared: Record<string, {source: string; status: string}>}>(path, undefined, ctrl.signal);
          if (!ctrl.signal.aborted) { setSkills(r.skills); setShared(r.shared); }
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
  async function changeSkill(source: string, target: string, action: 'share' | 'update' | 'unshare') {
    setSaving(true); setSaveError('');
    try {
      const result = await request<{shared: Record<string, {source: string; status: string}>}>('/workspace/resources/skills', {
        project, source, target, action,
      });
      setShared(result.shared); refresh(v => v + 1);
    } catch (e) { setSaveError(String(e)); }
    finally { setSaving(false); }
  }
  const filtered = skills.filter(s => (s.name + ' ' + s.source + ' ' + s.scope).toLowerCase().includes(query.trim().toLowerCase()));
  return <section className="hub-sources"><div className="section-heading"><h2>{uiText("项目资源")}</h2>
    {view !== 'tasks' && <button onClick={() => refresh(v => v + 1)}>{uiText("刷新")}</button>}</div>
    <nav className="row wrap" aria-label={uiText("项目资源")}>
      {([['skills','技能目录'],['magpie','Magpie 分配'],['calls','调用记录'],['tasks','协作任务']] as const).map(([id, label]) =>
        <button key={id} aria-pressed={view === id} onClick={() => setView(id)}>{uiText(label)}</button>)}
    </nav>
    <div className="resource-links"><button onClick={openUsage}>{uiText("采集用量 ↗")}</button><button onClick={openMemory}>{uiText("项目记忆 ↗")}</button></div>
    {view !== 'tasks' && (error ? <p role="alert">{uiError(error)}</p> : loading ? <p>{uiText("正在读取…")}</p> : <>
      {view === 'skills' && <><input aria-label={uiText("搜索技能")} placeholder={uiText("搜索技能名称或来源")} value={query} onChange={e => setQuery(e.target.value)}/>
        <p>{uiText("匹配")}{filtered.length} / {skills.length}{uiText(" 个技能文件")}</p>
        <div className="source-list scroll" style={{maxHeight: 270}}>{filtered.map(s => {
          const item = shared[skillTarget + '/' + s.name];
          const managed = item?.source === s.path;
          return <details key={s.path}><summary>{s.name} · {uiText(s.scope)} · {s.source === '工作台' && s.scope === '工作台' ? uiText('工作台') : s.source}</summary><code>{s.path}</code>
            {(s.scope === '项目' || s.scope === '工作台') && <div className="row wrap"><label>{uiText('共享到')}
              <select value={skillTarget} onChange={e => setSkillTarget(e.target.value)}>
                {['antigravity','codex','claude','gemini','opencode','workbuddy'].map(name => <option key={name} value={name}>{name}</option>)}
              </select></label>
              {managed ? <><span>{uiText({ready: '已共享', update: '可更新', changed: '目标已变动'}[item.status]) || item.status}</span><button disabled={saving || item.status === 'changed'} onClick={() => void changeSkill(s.path, skillTarget, 'update')}>{uiText('更新')}</button>
                <button disabled={saving} onClick={() => void changeSkill(s.path, skillTarget, 'unshare')}>{uiText('取消共享')}</button></>
                : <button disabled={saving || !!item} onClick={() => void changeSkill(s.path, skillTarget, 'share')}>{uiText('共享')}</button>}
              {item && !managed && <span>{uiText('目标已有同名共享')}</span>}</div>}
          </details>;
        })}</div>{saveError && <p role="alert">{uiError(saveError)}</p>}</>}
      {view === 'magpie' && magpie && <><p>{magpie.registered ? uiText('本项目已登记') : uiText('本项目尚未登记')}{uiText(" · 技能库")}{magpie.available.length}{uiText(" 项")}</p>
        <div className="source-list scroll" style={{maxHeight: 270}}>{magpie.available.map(name =>
          <div key={name}>{name} · {magpie.assigned[name]?.join('、') || uiText('未分配到本项目')} <button disabled={saving} onClick={() => {
            edit(name); setTargets((magpie.assigned[name] || []).join(', ')); setSaveError('');
          }}>{uiText("编辑分配")}</button></div>)}</div>
        {editing && <form onSubmit={e => {e.preventDefault(); void saveAssignment();}}>
          <label>{editing}{uiText(" 的客户端 ID（逗号分隔，留空解除分配）")}<input value={targets} onChange={e => setTargets(e.target.value)}/></label>
          <button disabled={saving}>{uiText("保存分配")}</button><button type="button" disabled={saving} onClick={() => edit('')}>{uiText("取消")}</button>
          {saveError && <p role="alert">{uiError(saveError)}</p>}
        </form>}</>}
      {view === 'calls' && calls && <><p>{uiText("当前项目共 ")}{calls.total}{uiText(" 条调用记录")}</p>
        <div className="source-list scroll" style={{maxHeight: 300}}>{calls.calls.map(c => <details key={c.id}>
          <summary>{c.at.slice(0, 19).replace('T',' ')} · {c.host} · {c.model}</summary>
          {c.applied_model && c.applied_model !== c.model && <p>{uiText("请求型号")}{c.model}{uiText(" · 宿主返回型号")}{c.applied_model}</p>}
          <p>{uiText("任务")}{c.task}{uiText(" · 调用")}{c.id}{uiText(" · 来源")}{c.origin || uiText('未标记')} · {c.outcome || uiText('未结束')}</p>
          {c.observations.map((o,i) => <span key={i}>{o.metric} {o.value ?? uiText('未知')}（{o.quality}） </span>)}</details>)}</div>
        <div className="row"><button disabled={offset === 0} onClick={() => setOffset(offset-pageSize)}>{uiText("上一页")}</button>
        <button disabled={offset+pageSize >= calls.total} onClick={() => setOffset(offset+pageSize)}>{uiText("下一页")}</button></div></>}
    </>)}
  </section>;
}
