import { useState } from 'react';
import { createPortal } from 'react-dom';
import { uiText } from '../i18n';
import { Modal } from './ui';

export const defaultLimits = { process_isolation: false, read_only: false, explicit_inputs: false, cpu_percent: 75, memory_mb: 4096, processes: 64, seconds: 1800, output_kib: 16384 };
export type Limits = typeof defaultLimits;
const fields = [
  ['cpu_percent', 'CPU 上限', '%', 1, 100],
  ['memory_mb', '内存上限', 'MiB', 64, 32768],
  ['processes', '同时运行的进程', '个', 1, 256],
  ['seconds', '最长运行时间', '秒', 1, 1800],
  ['output_kib', '输出上限', 'KiB', 16, 65536]
] as const;

export function validLimits(value: Limits) {
  return fields.every(([key,,,min,max]) => Number.isInteger(value[key]) && value[key] >= min && value[key] <= max);
}

export function isolatedModel(host: string, model: string) {
  return host === 'local' && model.toLowerCase().startsWith('gguf/');
}

export function LimitsDialog({ value, close, apply, terminal = false, required = false, offline = false }: {
  required?: boolean; offline?: boolean;
  value: Limits; close: () => void; apply: (limits: Limits) => void; terminal?: boolean;
}) {
  const [draft, setDraft] = useState(value);
  const isolated = required || offline || draft.process_isolation;
  const invalid = fields.find(([key,,,min,max]) => !Number.isInteger(draft[key]) || draft[key] < min || draft[key] > max);
  return createPortal(<Modal title={uiText(terminal ? '终端运行预算' : '权限与预算')} close={close}>
    <form className="execution-limits" onSubmit={event => { event.preventDefault(); if (validLimits(draft)) apply(draft); }} noValidate>
      {!terminal && <label className="limit-readonly">
        <input data-autofocus type="checkbox" disabled={isolated} checked={isolated || draft.read_only}
          onChange={e => setDraft({ ...draft, read_only: e.target.checked })}/>
        {uiText('只读执行')}
      </label>}
      <p>{uiText(terminal ? '用于本项目接下来的终端命令，不改变正在运行的进程。' : isolated ? '在无网络授权的独立进程内执行，仅返回文本。' :
        '用于这次任务及重试。只读模式由执行端提供，WorkBuddy 不支持。')}</p>
      {!terminal && <section className="input-scope">
        <label className="limit-readonly">
          <input type="checkbox" disabled={isolated} checked={isolated || draft.explicit_inputs} aria-describedby="scope-hint"
            onChange={e => setDraft({ ...draft, explicit_inputs: e.target.checked })}/>
          {uiText('仅附加指定资料')}
        </label>
        <p id="scope-hint">{uiText(isolated ? '只带任务文本、指定归档和上游结果，需手动验收。' : '仅带指定资料和上游结果，固定执行端，手动验收。此项不限制宿主读文件。')}</p>
        <label className="limit-readonly">
          <input className="offline-limit" type="checkbox" checked={isolated} disabled={required || offline}
            onChange={e => setDraft({ ...draft, process_isolation: e.target.checked })} aria-describedby="offline-hint"/>
          {uiText('进程隔离 · 本机 GGUF')}
        </label>
        <p id="offline-hint">{uiText(required ? '项目已强制隔离。请选择本机 GGUF，其他执行端会被拦截。' : '选择 local 下的 gguf/ 型号。独立只读副本，无网络授权，仅返回文本。')}</p>
      </section>}
      <div className="limit-fields">
        {fields.map(([key, label, unit, min, max]) => <label key={key}>
          <span>{uiText(label)}</span>
          <input type="number" required min={min} max={max} step={1} value={Number.isNaN(draft[key]) ? '' : draft[key]}
            aria-label={uiText(label)} aria-invalid={invalid?.[0] === key}
            aria-describedby={invalid?.[0] === key ? 'limit-warning' : undefined}
            onChange={e => setDraft({ ...draft, [key]: e.target.valueAsNumber })}/>
          <span>{uiText(unit)}</span>
        </label>)}
      </div>
      {invalid && <p id="limit-warning" role="alert">{uiText(invalid[1])} · {uiText('请输入范围内的整数')} {invalid[3]}–{invalid[4]}</p>}
      {!terminal && !isolated && <p>{uiText('本地命令按进程树限额。共享服务只限制本次请求的时间和输出。')}</p>}
      <footer>
        <button type="button" onClick={() => setDraft(defaultLimits)}>{uiText('恢复默认')}</button>
        <button type="button" onClick={close}>{uiText('取消')}</button>
        <button className="primary" disabled={!!invalid} type="submit">{uiText('应用')}</button>
      </footer>
    </form>
  </Modal>, document.body);
}
