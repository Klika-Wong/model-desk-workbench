import { defaultLimits, isolatedModel, LimitsDialog, validLimits, type Limits } from './LimitsDialog';
import { uiLocale, uiText } from '../i18n';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { ArrowUp, AtSign, GitBranch, Hash, Plus, ShieldCheck, Trash2, Workflow } from 'lucide-react';
import { useWorkbench } from '../store';
import { request } from '../api/client';
import type { Block, Bootstrap, Config, FileTree, PoolEntry, Run } from '../types/v6';
import { Modal } from './ui';

type ConfigFilter = {
  excludeHost?: string;
  onlyIsolated?: boolean;
  excludeReadOnlyUnsupported?: boolean;
};

function getAvailableEntries(data: Bootstrap | null, filter?: ConfigFilter): PoolEntry[] {
  return (data?.pool.entries || []).filter(e => {
    if (!e.enabled || data?.hosts[e.host]?.installed === false || e.host_installed === false) return false;
    if (filter?.excludeHost && e.host === filter.excludeHost) return false;
    if (filter?.onlyIsolated && !isolatedModel(e.host, e.model)) return false;
    if (filter?.excludeReadOnlyUnsupported && e.host === 'workbuddy') return false;
    return true;
  });
}

function getModelsForHost(entries: PoolEntry[], host: string): PoolEntry[] {
  const byModel = new Map<string, PoolEntry>();
  for (const item of entries) {
    if (item.host !== host) continue;
    const prev = byModel.get(item.model);
    if (!prev || (!prev.dispatch_allowed && item.dispatch_allowed)) {
      byModel.set(item.model, item);
    }
  }
  return [...byModel.values()];
}

function getEffortsForEntry(data: Bootstrap | null, host: string, entry?: PoolEntry): string[] {
  if (!host || !entry) return ['default'];
  const hostEfforts = data?.hosts[host]?.efforts;
  const raw = entry.efforts?.length ? entry.efforts : hostEfforts?.length ? hostEfforts : [entry.default_effort || 'default'];
  const unique = [...new Set(raw.filter(Boolean))];
  return unique.length ? unique : ['default'];
}

function findMatchingEntry(entries: PoolEntry[], host: string, model: string): PoolEntry | undefined {
  const matches = entries.filter(e => e.host === host && e.model === model);
  return matches.find(e => e.dispatch_allowed) || matches[0];
}

function normalizeConfig(current: Config, entries: PoolEntry[], data: Bootstrap | null): Config {
  if (!entries.length) return { host: '', model: '', effort: 'default' };
  const hosts = [...new Set(entries.map(e => e.host))];
  const preferred = entries.find(e => e.dispatch_allowed) || entries[0];
  const nextHost = hosts.includes(current.host) ? current.host : preferred.host;
  const hostModels = getModelsForHost(entries, nextHost);
  const entry = hostModels.find(m => m.model === current.model)
    || hostModels.find(m => m.dispatch_allowed)
    || hostModels[0];
  if (!entry) return { host: '', model: '', effort: 'default' };
  const efforts = getEffortsForEntry(data, entry.host, entry);
  const sameTarget = entry.host === current.host && entry.model === current.model;
  const nextEffort = sameTarget
    ? (efforts.includes(current.effort) ? current.effort : efforts.includes(entry.default_effort) ? entry.default_effort : efforts[0])
    : (efforts.includes(entry.default_effort) ? entry.default_effort : efforts.includes(current.effort) ? current.effort : efforts[0]);
  return { host: entry.host, model: entry.model, effort: nextEffort };
}

function isSameLimits(a: Limits, b: Limits): boolean {
  return a.process_isolation === b.process_isolation
    && a.read_only === b.read_only
    && a.explicit_inputs === b.explicit_inputs
    && a.cpu_percent === b.cpu_percent
    && a.memory_mb === b.memory_mb
    && a.processes === b.processes
    && a.seconds === b.seconds
    && a.output_kib === b.output_kib;
}

function buildStagePrompt(prompt: string, selectedFiles: string[]): string {
  return prompt + (selectedFiles.length ? `\n\n项目文件引用：\n${selectedFiles.map(p => `@${p}`).join('\n')}` : '');
}

function parseArtifacts(raw: string): string[] {
  return raw.split('\n').map(v => v.trim()).filter(Boolean);
}

export function ConfigSelect({
  value,
  onChange,
  excludeHost,
  onlyIsolated = false,
  excludeReadOnlyUnsupported = false,
}: {
  value: Config;
  onChange: (config: Config) => void;
  excludeHost?: string;
  onlyIsolated?: boolean;
  excludeReadOnlyUnsupported?: boolean;
}) {
  const { data } = useWorkbench();
  const entries = useMemo(
    () => getAvailableEntries(data, { excludeHost, onlyIsolated, excludeReadOnlyUnsupported }),
    [data, excludeHost, onlyIsolated, excludeReadOnlyUnsupported]
  );
  const hosts = useMemo(() => [...new Set(entries.map(e => e.host))], [entries]);
  const activeHost = hosts.includes(value.host) ? value.host : '';
  const models = useMemo(() => (activeHost ? getModelsForHost(entries, activeHost) : []), [entries, activeHost]);
  const entry = useMemo(() => models.find(e => e.model === value.model), [models, value.model]);
  const activeModel = entry ? entry.model : '';
  const efforts = useMemo(() => getEffortsForEntry(data, activeHost, entry), [data, activeHost, entry]);
  const activeEffort = entry && efforts.includes(value.effort) ? value.effort : (efforts[0] || 'default');

  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  useEffect(() => {
    if (!data) return;
    const next = normalizeConfig(value, entries, data);
    if (next.host !== value.host || next.model !== value.model || next.effort !== value.effort) {
      onChangeRef.current(next);
    }
  }, [data, entries, value.host, value.model, value.effort]);

  function handleHostChange(nextHost: string) {
    const hostModels = getModelsForHost(entries, nextHost);
    const target = hostModels.find(m => m.dispatch_allowed) || hostModels[0];
    if (!target) {
      onChange({ host: '', model: '', effort: 'default' });
      return;
    }
    const nextEfforts = getEffortsForEntry(data, target.host, target);
    const nextEffort = nextEfforts.includes(target.default_effort)
      ? target.default_effort
      : nextEfforts.includes(value.effort)
        ? value.effort
        : nextEfforts[0];
    onChange({ host: target.host, model: target.model, effort: nextEffort });
  }

  function handleModelChange(nextModel: string) {
    const target = models.find(m => m.model === nextModel);
    if (!target) return;
    const nextEfforts = getEffortsForEntry(data, target.host, target);
    const nextEffort = nextEfforts.includes(target.default_effort)
      ? target.default_effort
      : nextEfforts.includes(value.effort)
        ? value.effort
        : nextEfforts[0];
    onChange({ host: target.host, model: target.model, effort: nextEffort });
  }

  function handleEffortChange(nextEffort: string) {
    if (!entry || !efforts.includes(nextEffort)) return;
    onChange({ host: entry.host, model: entry.model, effort: nextEffort });
  }

  return (
    <div className="config-select">
      <label className="config-field config-field-host">
        <span className="config-field-label">{uiText("执行宿主")}</span>
        <select aria-label={uiText("执行宿主")} disabled={!hosts.length} value={activeHost} onChange={e => handleHostChange(e.target.value)}>
          <option value="" disabled>{uiText(hosts.length ? "选择宿主" : "无可用宿主")}</option>
          {hosts.map(h => <option key={h} value={h}>{uiText(data?.hosts[h]?.label || h)}</option>)}
        </select>
      </label>
      <label className="config-field config-field-model">
        <span className="config-field-label">{uiText("型号")}</span>
        <select aria-label={uiText("型号")} disabled={!models.length} value={activeModel} onChange={e => handleModelChange(e.target.value)}>
          <option value="" disabled>{uiText(activeHost ? "选择型号" : "选择宿主")}</option>
          {models.map(m => (
            <option key={m.id} value={m.model} disabled={m.dispatch_allowed === false && m.model !== activeModel}>
              {m.model}{m.dispatch_allowed === false ? ` (${uiText(m.reason || '不可派发')})` : ''}
            </option>
          ))}
        </select>
      </label>
      <label className="config-field config-field-effort">
        <span className="config-field-label">{uiText("思考档次")}</span>
        <select aria-label={uiText("思考档次")} disabled={!entry} value={activeEffort} onChange={e => handleEffortChange(e.target.value)}>
          {efforts.map(e => <option key={e} value={e}>{e}</option>)}
        </select>
      </label>
    </div>
  );
}

type Draft = Config & { stage_id: string; title: string; depends_on: string | null; prompt: string; artifacts: string };
const empty = (id: string, config: Config): Draft => ({ ...config, stage_id: id, title: '', depends_on: null, prompt: '', artifacts: '' });

export default function Composer({
  onCreated,
  preferred,
  roomTarget = false,
  template,
  reviewId,
}: {
  reviewId: string;
  onCreated: (run: Run) => void;
  preferred?: PoolEntry;
  roomTarget?: boolean;
  template: { text: string; id: number } | null;
}) {
  const { data, act, notify } = useWorkbench();
  const [mode, setMode] = useState(false);
  const [title, setTitle] = useState('');
  const [stages, setStages] = useState<Draft[]>([empty('s1', { host: '', model: '', effort: 'default' })]);
  const [index, setIndex] = useState(0);
  const [isolate, setIsolate] = useState(true);
  const [failover, setFailover] = useState(!roomTarget);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState<'files' | 'blocks' | null>(null);
  const [files, setFiles] = useState<FileTree['entries']>([]);
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [selectedFiles, setSelectedFiles] = useState<string[]>([]);
  const [selectedBlocks, setSelectedBlocks] = useState<string[]>([]);
  const [query, setQuery] = useState('');
  const [collapsed, setCollapsed] = useState(false);
  const [limits, setLimits] = useState(defaultLimits);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const pipelineId = useId();
  const promptId = useId();
  const artifactsId = useId();
  const serial = useRef(1);
  const input = useRef<HTMLTextAreaElement>(null);
  const submission = useRef<{ body: string; id: string } | null>(null);
  const sending = useRef(false);
  const preview = useRef('');

  const dirty = !!(
    title ||
    selectedFiles.length ||
    selectedBlocks.length ||
    stages.length > 1 ||
    stages.some(s => s.prompt || s.title || s.artifacts)
  );

  useEffect(() => {
    if (reviewId && !dirty) setCollapsed(true);
    if (!reviewId) setCollapsed(false);
  }, [reviewId]);

  useEffect(() => {
    setConfirming(false);
  }, [data?.active_project.path]);

  const required = data?.pool.workflow.v6_only_isolated === true;
  const strictIsolated = required || limits.process_isolation;
  const strictReadOnly = !strictIsolated && limits.read_only;

  const baseEntries = useMemo(() => getAvailableEntries(data), [data]);
  const policyEntries = useMemo(
    () => getAvailableEntries(data, { onlyIsolated: strictIsolated, excludeReadOnlyUnsupported: strictReadOnly }),
    [data, strictIsolated, strictReadOnly]
  );

  function resetDraft() {
    setLimits(defaultLimits);
    setIsolate(true);
    const nextConfig = normalizeConfig(stages[0], getAvailableEntries(data, { onlyIsolated: required }), data);
    setStages([empty('s1', nextConfig)]);
    setTitle('');
    setIndex(0);
    setMode(false);
    setSelectedFiles([]);
    setSelectedBlocks([]);
    setPicker(null);
    serial.current = 1;
  }

  const draft = stages[index] || stages[0];
  const patch = useCallback((update: Partial<Draft>) => {
    setStages(all => all.map((s, i) => (i === index ? { ...s, ...update } : s)));
  }, [index]);

  useEffect(() => {
    if (!preferred) return;
    setCollapsed(false);
    setStages(all => all.map((s, i) => {
      if (i !== 0) return s;
      const efforts = getEffortsForEntry(data, preferred.host, preferred);
      const effort = efforts.includes(preferred.default_effort) ? preferred.default_effort : efforts[0];
      return { ...s, host: preferred.host, model: preferred.model, effort };
    }));
    setIndex(0);
  }, [preferred]);

  useEffect(() => {
    if (!data) return;
    setStages(all => {
      let changed = false;
      const next = all.map(s => {
        const resolved = normalizeConfig(s, policyEntries, data);
        if (resolved.host !== s.host || resolved.model !== s.model || resolved.effort !== s.effort) {
          changed = true;
          return { ...s, ...resolved };
        }
        return s;
      });
      return changed ? next : all;
    });
  }, [data, policyEntries]);

  useEffect(() => {
    if (!template) return;
    setCollapsed(false);
    setStages(all => all.map((s, i) => (i === 0 ? { ...s, prompt: template.text } : s)));
    setIndex(0);
    requestAnimationFrame(() => input.current?.focus());
  }, [template]);

  const closePicker = useCallback(() => setPicker(null), []);
  const closeConfirm = useCallback(() => {
    if (!busy && !sending.current) setConfirming(false);
  }, [busy]);

  async function openPicker(type: 'files' | 'blocks') {
    setPicker(type);
    setQuery('');
    await act(async () => {
      if (type === 'files') setFiles((await request<FileTree>('/files/tree?only_changed=false')).entries);
      else setBlocks((await request<{ context_blocks: Block[] }>('/memory')).context_blocks || []);
    });
  }

  const used = mode ? stages : stages.slice(0, 1);
  const chosen = used.map(s => findMatchingEntry(baseEntries, s.host, s.model));
  const git = data?.supports_worktree !== false;
  const offline = used.some(s => isolatedModel(s.host, s.model));
  const locked = required || offline || limits.process_isolation;
  const effectivePolicy: Limits = locked
    ? { ...limits, process_isolation: true, read_only: true, explicit_inputs: true }
    : limits;
  const effectiveIsolateWorktree = !locked && git && isolate;
  const effectiveFailover = !locked && !limits.explicit_inputs && failover;

  function evaluateGate() {
    const limitsInvalid = !validLimits(limits);
    const isoErr = !locked
      ? ''
      : used.some(s => !isolatedModel(s.host, s.model))
        ? (required ? '项目要求隔离，请选择本机 gguf/ 型号' : '请选择本机 gguf/ 型号')
        : selectedFiles.length
          ? '请取消文件引用，改用上下文归档'
          : mode && used.some(s => s.artifacts.trim())
            ? '隔离推理仅返回文本'
            : '';
    const readOnlyBlocked = effectivePolicy.read_only && (
      used.some(s => s.host === 'workbuddy') ||
      (!policyEntries.length && baseEntries.some(e => e.host === 'workbuddy'))
    );
    const needDirConfirm = !locked && !git && isolate && !limits.read_only;

    if (limitsInvalid) return { ok: false, reason: '权限与预算超出允许范围' };
    if (isoErr) return { ok: false, reason: isoErr };
    if (readOnlyBlocked) return { ok: false, reason: 'WorkBuddy 不支持只读执行' };
    if (needDirConfirm) return { ok: false, reason: '请确认在当前目录执行' };
    if (!data || !data.active_project?.path) return { ok: false, reason: '等待项目连接' };
    if (!data.pool.workflow.enabled) return { ok: false, reason: '工作流已暂停' };

    for (let i = 0; i < used.length; i++) {
      const s = used[i];
      const entry = findMatchingEntry(policyEntries, s.host, s.model) || findMatchingEntry(baseEntries, s.host, s.model);
      if (i === 0 && roomTarget && preferred && (s.host !== preferred.host || s.model !== preferred.model)) {
        return { ok: false, reason: '当前执行策略不匹配所选角色，请检查型号或从新建任务另行选择。' };
      }
      if (!entry || !entry.dispatch_allowed) {
        return { ok: false, reason: entry?.reason || '请选择允许派发的型号' };
      }
      const legitEfforts = getEffortsForEntry(data, entry.host, entry);
      if (!legitEfforts.includes(s.effort)) {
        return { ok: false, reason: '思考档次与当前型号不匹配，请重新选择' };
      }
      if (mode && s.depends_on && !used.slice(0, i).some(prev => prev.stage_id === s.depends_on)) {
        return { ok: false, reason: '前置依赖阶段无效，请重新选择' };
      }
    }
    return { ok: true, reason: '门禁允许派发' };
  }

  const gateStatus = evaluateGate();
  const gate = gateStatus.reason;
  const allowed = gateStatus.ok;
  const hasEmptyPrompt = used.some(s => !s.prompt.trim());

  const resolvedTitle = (mode && title.trim()) || (used[0]?.prompt.trim().slice(0, 60) || '');

  function buildPayload(projectPath: string) {
    return {
      expected_project: projectPath,
      title: (mode && title.trim()) || used[0].prompt.trim().slice(0, 60),
      auto_start: true,
      isolate_worktree: effectiveIsolateWorktree,
      execution_policy: effectivePolicy,
      allow_failover: effectiveFailover,
      stages: used.map((s, i) => {
        const validDep = mode && s.depends_on && used.slice(0, i).some(prev => prev.stage_id === s.depends_on)
          ? s.depends_on
          : null;
        return {
          stage_id: s.stage_id,
          title: mode ? s.title || `阶段 ${i + 1}` : '单次指令',
          depends_on: validDep,
          host: s.host,
          model: s.model,
          effort: s.effort,
          prompt: buildStagePrompt(s.prompt, selectedFiles),
          expected_artifacts: mode ? parseArtifacts(s.artifacts) : [],
          context_block_ids: selectedBlocks,
        };
      }),
    };
  }

  function openConfirm() {
    if (busy || sending.current) return;
    if (used.some(s => !s.prompt.trim())) {
      notify(uiText('请填写每个阶段的任务说明。'), true);
      return;
    }
    const recheck = evaluateGate();
    if (!recheck.ok) {
      notify(uiText(recheck.reason), true);
      return;
    }
    if (!data?.active_project.path) return;
    preview.current = JSON.stringify(buildPayload(data.active_project.path));
    setConfirming(true);
  }

  async function dispatch() {
    if (busy || sending.current) return;
    if (used.some(s => !s.prompt.trim())) {
      notify(uiText('请填写每个阶段的任务说明。'), true);
      return;
    }
    const recheck = evaluateGate();
    if (!recheck.ok || !data?.active_project.path) {
      notify(uiText(recheck.reason), true);
      return;
    }
    const payload = buildPayload(data.active_project.path);
    const body = JSON.stringify(payload);
    if (!confirming || body !== preview.current) {
      setConfirming(false);
      notify(uiText('配置有变化，请重新预览。'), true);
      return;
    }
    if (submission.current?.body !== body) submission.current = { body, id: crypto.randomUUID() };
    const submission_id = submission.current.id;
    sending.current = true;
    setBusy(true);
    try {
      await act(async () => {
        const result = await request<{ run: Run }>('/runs', { ...payload, submission_id });
        submission.current = null;
        setConfirming(false);
        resetDraft();
        onCreated(result.run);
        notify(uiText('任务已派发'));
      });
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  const priorStages = stages.slice(0, index);
  const draftDependsOn = draft.depends_on && priorStages.some(s => s.stage_id === draft.depends_on) ? draft.depends_on : '';
  const selectedBlockChars = blocks.filter(b => selectedBlocks.includes(b.id)).reduce((n, b) => n + b.chars, 0);

  const directorySummary = locked
    ? uiText('独立只读副本（进程隔离）')
    : effectiveIsolateWorktree
      ? uiText('Worktree 分支隔离')
      : git
        ? uiText('当前工作目录直接执行（未启用 Worktree 分支隔离）')
        : uiText('在当前目录执行（非 Git）');

  const failoverSummary = effectiveFailover
    ? uiText('已启用（额度耗尽自动故障转移）')
    : locked || limits.explicit_inputs
      ? uiText('已关闭（隔离或指定资料模式固定执行端）')
      : uiText('已关闭');

  const permissionSummary = [
    effectivePolicy.process_isolation ? uiText('进程隔离 · 本机 GGUF') : uiText('常规进程'),
    effectivePolicy.read_only ? uiText('只读执行') : uiText('读写执行'),
    effectivePolicy.explicit_inputs ? uiText('仅附加指定资料（手动验收）') : uiText('附加常驻记忆与项目配置'),
  ].join(' · ');

  const budgetSummary = [
    `${uiText('CPU 上限')} ${effectivePolicy.cpu_percent}%`,
    `${uiText('内存上限')} ${effectivePolicy.memory_mb} MiB`,
    `${uiText('同时运行的进程')} ${effectivePolicy.processes} ${uiText('个')}`,
    `${uiText('最长运行时间')} ${effectivePolicy.seconds} ${uiText('秒')}`,
    `${uiText('输出上限')} ${effectivePolicy.output_kib} KiB`,
  ].join(' · ');

  return (
    <section inert={busy} className={`composer ${mode ? 'dag-mode' : ''} ${collapsed ? 'composer-collapsed' : ''}`}>
      <div className="composer-heading">
        <div className="segmented">
          <button type="button" className={!mode ? 'active' : ''} onClick={() => { setMode(false); setIndex(0); }}>
            {uiText("单次指令")}
          </button>
          <button type="button" className={mode ? 'active' : ''} onClick={() => setMode(true)}>
            <Workflow size={13}/>{uiText("多阶段 DAG")}
          </button>
        </div>
        <button type="button" className="composer-fold" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>
          {collapsed ? uiText('展开指令') : uiText('收起指令')}
        </button>
      </div>

      <div className="composer-body scroll" hidden={collapsed}>
        {mode && <>
          <label className="composer-field-label" htmlFor={pipelineId}>{uiText("流水线名称")}</label>
          <input id={pipelineId} className="full" placeholder={uiText("流水线名称")} aria-label={uiText("流水线名称")} value={title} onChange={e => setTitle(e.target.value)}/>
          <div className="stage-editor-tabs">
            {stages.map((s, i) => (
              <button type="button" className={index === i ? 'selected' : ''} key={s.stage_id} onClick={() => setIndex(i)}>
                {s.stage_id}<span>{s.title || (uiText("阶段 ") + (i + 1))}</span>
              </button>
            ))}
            <button type="button" aria-label={uiText("新增阶段")} onClick={() => {
              const id = `s${++serial.current}`;
              const nextConfig = normalizeConfig(draft, policyEntries, data);
              setStages(all => [...all, { ...empty(id, nextConfig), depends_on: all.at(-1)?.stage_id || null }]);
              setIndex(stages.length);
            }}><Plus size={14}/></button>
          </div>
          <div className="row stage-meta-row">
            <label className="composer-field">
              <span className="composer-field-label">{uiText("阶段名称")}</span>
              <input aria-label={uiText("阶段名称")} placeholder={uiText("阶段名称")} value={draft.title} onChange={e => patch({ title: e.target.value })}/>
            </label>
            <label className="composer-field">
              <span className="composer-field-label">{uiText("前置依赖阶段")}</span>
              <select aria-label={uiText("前置依赖阶段")} disabled={!priorStages.length} value={draftDependsOn} onChange={e => patch({ depends_on: e.target.value || null })}>
                <option value="">{uiText("无前置依赖")}</option>
                {priorStages.map(s => <option value={s.stage_id} key={s.stage_id}>{uiText("依赖")}{s.title || s.stage_id}</option>)}
              </select>
            </label>
            <button type="button" className="icon-button danger" aria-label={uiText("删除当前阶段")} disabled={stages.length === 1} onClick={() => {
              setStages(all => all.filter(s => s.stage_id !== draft.stage_id).map(s => s.depends_on === draft.stage_id ? { ...s, depends_on: draft.depends_on } : s));
              setIndex(Math.max(0, index - 1));
            }}><Trash2 size={14}/></button>
          </div>
        </>}

        <label className="composer-field-label" htmlFor={promptId}>{uiText("任务说明")}</label>
        <textarea
          id={promptId}
          ref={input}
          aria-label={uiText("任务说明")}
          placeholder={uiText("描述要完成的工作、约束与验收标准…")}
          rows={mode ? 3 : 4}
          value={draft.prompt}
          onChange={e => patch({ prompt: e.target.value })}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing) return;
            if (e.ctrlKey && e.key === 'Enter') {
              e.preventDefault();
              if (!e.repeat) openConfirm();
            }
          }}
        />

        {mode && <>
          <label className="composer-field-label" htmlFor={artifactsId}>{uiText("预期产物")}</label>
          <textarea
            id={artifactsId}
            aria-label={uiText("预期产物")}
            rows={2}
            placeholder={uiText("预期产物，每行一项（文件路径或验收证据）")}
            value={draft.artifacts}
            onChange={e => patch({ artifacts: e.target.value })}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing) return;
              if (e.ctrlKey && e.key === 'Enter') {
                e.preventDefault();
                if (!e.repeat) openConfirm();
              }
            }}
          />
        </>}

        <div className="attachment-row">
          <span className="composer-field-label">{uiText("资料引用")}</span>
          {!locked ? (
            <button type="button" onClick={() => void openPicker('files')}>
              <AtSign size={13}/>{uiText("引用项目文件")}{selectedFiles.length ? ` (${selectedFiles.length})` : ''}
            </button>
          ) : selectedFiles.length > 0 && (
            <button type="button" onClick={() => setSelectedFiles([])}>
              {uiText('取消文件引用')} · {selectedFiles.length}
            </button>
          )}
          <button type="button" onClick={() => void openPicker('blocks')}>
            <Hash size={13}/>{uiText("上下文归档")}{selectedBlocks.length ? ` (${selectedBlocks.length})` : ''}
          </button>
          {selectedBlocks.length > 0 && selectedBlockChars > 0 && (
            <span className="small muted">{selectedBlockChars.toLocaleString(uiLocale())}{uiText(" 字符")}</span>
          )}
        </div>

        <ConfigSelect
          value={draft}
          onChange={patch}
          onlyIsolated={strictIsolated}
          excludeReadOnlyUnsupported={strictReadOnly}
        />

        <div className="composer-options">
          <span className="composer-field-label">{uiText("隔离与转移")}</span>
          {locked ? (
            <span className="scope-status">
              {uiText(used.some(s => !isolatedModel(s.host, s.model)) ? '所选执行端不支持隔离' : '进程隔离 · 只读 · 指定资料 · 手动验收')}
            </span>
          ) : git ? (
            <label>
              <input type="checkbox" checked={isolate} onChange={e => setIsolate(e.target.checked)}/>
              <GitBranch size={12}/>{uiText("Worktree 分支隔离")}
            </label>
          ) : !limits.read_only && (
            <label className="dir-confirm">
              <input type="checkbox" checked={!isolate} onChange={e => setIsolate(!e.target.checked)}/>
              {uiText("在当前目录执行（非 Git）")}
            </label>
          )}
          {locked ? null : limits.explicit_inputs ? (
            <span className="scope-status">{uiText('仅指定资料 · 手动验收')}</span>
          ) : (
            <label>
              <input type="checkbox" checked={failover} onChange={e => setFailover(e.target.checked)}/>
              {uiText("额度耗尽自动故障转移")}
            </label>
          )}
        </div>
      </div>

      <div className="composer-footer" hidden={collapsed}>
        <span className={allowed && !hasEmptyPrompt ? 'success' : 'muted'} title={uiText(gate)}>
          <ShieldCheck size={13}/><span className="truncate">{uiText(allowed && hasEmptyPrompt ? '请先填写任务说明' : gate)}</span>
        </span>
        <button type="button" className="task-limits" aria-haspopup="dialog" onClick={() => setEditing(true)}>
          {uiText(locked ? '隔离与预算' : limits.read_only ? '只读 · 预算' : limits.explicit_inputs ? '资料与预算' : isSameLimits(limits, defaultLimits) ? '权限与预算' : '自定义预算')}
        </button>
        <button
          type="button"
          className="primary dispatch"
          aria-haspopup="dialog"
          disabled={busy || !allowed || hasEmptyPrompt}
          onClick={openConfirm}
        >
          {busy ? uiText('正在派发…') : uiText('预览派发')}<ArrowUp size={15}/>
        </button>
      </div>

      {editing && (
        <LimitsDialog
          required={required}
          offline={offline}
          value={limits}
          close={() => setEditing(false)}
          apply={value => {
            setLimits(value);
            setEditing(false);
          }}
        />
      )}

      {picker && (
        <Modal title={picker === 'files' ? uiText('@ 引用项目文件') : uiText('# 挂载上下文归档块')} close={closePicker}>
          <input className="full" aria-label={uiText("搜索引用")} placeholder={uiText("搜索名称或内容…")} value={query} onChange={e => setQuery(e.target.value)}/>
          <div className="picker-list">
            {picker === 'files'
              ? files.filter(f => f.kind === 'file' && f.path.toLowerCase().includes(query.toLowerCase())).map(f => (
                  <label key={f.path}>
                    <input
                      type="checkbox"
                      checked={selectedFiles.includes(f.path)}
                      onChange={e => setSelectedFiles(all => (e.target.checked ? [...all, f.path] : all.filter(p => p !== f.path)))}
                    />
                    <span className="mono">{f.path}</span>
                  </label>
                ))
              : blocks.filter(b => b.content.toLowerCase().includes(query.toLowerCase())).map(b => (
                  <label key={b.id}>
                    <input
                      type="checkbox"
                      checked={selectedBlocks.includes(b.id)}
                      onChange={e => setSelectedBlocks(all => (e.target.checked ? [...all, b.id] : all.filter(p => p !== b.id)))}
                    />
                    <span>
                      <strong>{uiText("层级")}{b.tier} · {b.chars.toLocaleString(uiLocale())}{uiText(" 字符")}</strong>
                      <small>{b.content.slice(0, 180)}</small>
                    </span>
                  </label>
                ))}
            {!(picker === 'files' ? files.length : blocks.length) && (
              <p className="muted">{uiText("暂无可选内容，请确认当前项目已连接。")}</p>
            )}
          </div>
          <div className="row spread">
            <span className="muted">{uiText("已选择")}{picker === 'files' ? selectedFiles.length : selectedBlocks.length}{uiText(" 项")}</span>
            <button type="button" className="primary" onClick={closePicker}>{uiText("完成挂载")}</button>
          </div>
        </Modal>
      )}

      {confirming && (
        <Modal wide title={uiText("确认派发执行")} close={closeConfirm}>
          <div className="dispatch-confirm stack select-text">
            <div className="dispatch-confirm-summary stack">
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("任务标题")}</span>
                <strong>{resolvedTitle}</strong>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("目标项目")}</span>
                <span className="mono">{data?.active_project.name ? `${data.active_project.name} (${data.active_project.path})` : data?.active_project.path || uiText('未连接')}</span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("执行方式")}</span>
                <span>{mode ? `${uiText("多阶段 DAG")} · ${used.length} ${uiText("个阶段")}` : uiText("单次指令")}</span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("执行目录")}</span>
                <span>{directorySummary}</span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("自动故障转移")}</span>
                <span>{failoverSummary}</span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("权限策略")}</span>
                <span>{permissionSummary}</span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("运行预算")}</span>
                <span className="mono small">{budgetSummary}</span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("引用项目文件")}</span>
                <span>
                  {selectedFiles.length
                    ? selectedFiles.map(p => <code key={p} className="mono confirm-chip">@{p}</code>)
                    : uiText("无")}
                </span>
              </div>
              <div className="confirm-kv">
                <span className="confirm-label">{uiText("上下文归档")}</span>
                <span>
                  {selectedBlocks.length ? (
                    <>
                      {selectedBlocks.map(id => {
                        const found = blocks.find(b => b.id === id);
                        return (
                          <code key={id} className="mono confirm-chip">
                            #{id}{found ? ` (${uiText("层级")}${found.tier} · ${found.chars.toLocaleString(uiLocale())}${uiText(" 字符")})` : ''}
                          </code>
                        );
                      })}
                    </>
                  ) : uiText("无")}
                </span>
              </div>
            </div>

            <div className="dispatch-confirm-stages stack">
              {used.map((s, i) => {
                const actualEntry = chosen[i];
                const depStage = mode && s.depends_on ? used.slice(0, i).find(prev => prev.stage_id === s.depends_on) : undefined;
                const stageName = mode ? (s.title.trim() || `${uiText("阶段 ")}${i + 1}`) : uiText("单次指令");
                const stageArtifacts = mode ? parseArtifacts(s.artifacts) : [];
                const hostLabel = s.host ? uiText(data?.hosts[s.host]?.label || s.host) : uiText("未选择宿主");
                const entryOk = !!actualEntry?.dispatch_allowed
                  && getEffortsForEntry(data, s.host, actualEntry).includes(s.effort)
                  && (!locked || isolatedModel(s.host, s.model))
                  && (!effectivePolicy.read_only || s.host !== 'workbuddy');
                return (
                  <article key={s.stage_id} className="confirm-stage-card stack">
                    <div className="row spread wrap confirm-stage-header">
                      <strong>{s.stage_id} · {stageName}</strong>
                      <span className="small muted confirm-stage-dep">
                        {uiText("前置依赖阶段")}：{depStage ? `${depStage.stage_id}（${depStage.title.trim() || `${uiText("阶段 ")}${used.indexOf(depStage) + 1}`}）` : uiText("无前置依赖")}
                      </span>
                    </div>
                    <div className={`confirm-stage-config mono small ${entryOk ? '' : 'danger'}`}>
                      <span>{uiText("执行宿主")}：{hostLabel}{s.host && hostLabel !== s.host ? ` (${s.host})` : ''}</span>
                      {' · '}
                      <span>{uiText("型号")}：{actualEntry?.model || s.model || uiText("未选择型号")}</span>
                      {' · '}
                      <span>{uiText("思考档次")}：{s.effort}</span>
                      {actualEntry?.account_ref ? ` · ${actualEntry.account_ref}` : ''}
                    </div>
                    {stageArtifacts.length > 0 && (
                      <div className="confirm-stage-artifacts small">
                        <span className="confirm-label">{uiText("预期产物")}：</span>
                        <span className="mono">{stageArtifacts.join('、')}</span>
                      </div>
                    )}
                    <div className="confirm-stage-prompt">
                      <div className="composer-field-label">{uiText("完整指令")}</div>
                      <pre className="confirm-prompt-pre">{buildStagePrompt(s.prompt, selectedFiles)}</pre>
                    </div>
                  </article>
                );
              })}
            </div>

            {(!allowed || hasEmptyPrompt) && (
              <p role="alert" className="error-inline">
                {uiText(hasEmptyPrompt ? '请填写每个阶段的任务说明。' : gate)}
              </p>
            )}

            <footer className="row spread confirm-actions">
              <button type="button" disabled={busy} onClick={closeConfirm}>{uiText("取消")}</button>
              <button
                type="button"
                data-autofocus
                className="primary confirm-dispatch"
                disabled={busy || !allowed || hasEmptyPrompt}
                onClick={() => void dispatch()}
              >
                {busy ? uiText('正在派发…') : uiText('确认派发')}<ArrowUp size={15}/>
              </button>
            </footer>
          </div>
        </Modal>
      )}
    </section>
  );
}
