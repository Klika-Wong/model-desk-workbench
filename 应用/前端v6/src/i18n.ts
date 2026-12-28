let phrases:Record<string,string> | undefined;
export async function prepareUiLanguage() {
  if (!phrases && document.documentElement.lang === 'en') {
    phrases = (await import('../../文档/界面英文.json')).default;
  }
}
export function uiLocale() {
  return phrases && typeof document!=='undefined' && document.documentElement.lang==='en' ? 'en' : 'zh-CN';
}
export function uiText(value:string):string;
export function uiText<T>(value:T):T;
export function uiText(value:unknown) {
  if(!phrases || typeof value!=='string' || uiLocale()!=='en' || !value)return value;
  const key=value.trim();
  let translated=phrases[key];
  if (!translated && key.startsWith('Error: ')) {
    const message = key.slice(7), local = uiText(message);
    if (message !== local) translated = 'Error: ' + local;
  }
  if (!translated && /^请求失败 \(\d{3}\)$/.test(key)) {
    translated = key.replace('请求失败 (', phrases['请求失败 (']);
  }
  if(typeof translated!=='string')return value;
  const left=value.length-value.trimStart().length, right=value.length-value.trimEnd().length;
  return value.slice(0,left)+translated+(right?value.slice(-right):'');
}

// These messages come from local services. Captures are identifiers, paths or diagnostic details.
const serviceErrors: [RegExp,string][] = [
  [/^WorkBuddy Gateway SSE 未返回 id=(.+) 响应$/, 'WorkBuddy Gateway SSE returned no response for id=$1'],
  [/^(.+) 含有不安全的路径字符$/, '$1 contains unsafe path characters'],
  [/^请选择 1-(\d+) 个归档压缩块$/, 'Select 1 to $1 compressed archive blocks'],
  [/^(.+) 必须为数组$/, '$1 must be an array'],
  [/^(.+) 未确认成功完成本轮，请核对原生执行记录。$/, '$1 did not confirm completion. Check the native execution record.'],
  [/^(.+) 正文应为 1 至 (\d+) 字符$/, '$1 must contain 1 to $2 characters'],
  [/^(.+) 中的工作台指引已被编辑，请先核对$/, 'The workbench guide in $1 was edited. Review it first.'],
  [/^(.+) 字段不一致，停止迁移$/, 'Migration stopped because the fields in $1 differ'],
  [/^阶段缺少 (.+)$/, 'The stage is missing $1'],
  [/^目标含未登记的修改，停止部署：(.+)$/, 'Deployment stopped because the target contains unregistered changes: $1'],
  [/^无法读取提交中的产物：(.+)$/, 'Cannot read the artifact from the commit: $1'],
  [/^预期产物不存在：(.+)$/, 'Expected artifact missing: $1'],
  [/^章节名称重复或格式错误：(.+)$/, 'Duplicate or invalid section name: $1'],
  [/^Gemini CLI 当前未列出型号：(.+)$/, 'Gemini CLI does not currently list this model: $1'],
  [/^Magpie 操作失败（(.+)，退出码 (-?\d+)）$/, 'Magpie operation $1 failed (exit code $2)'],
  [/^Gateway 状态不可读：(.+)$/s, 'Cannot read gateway status: $1'],
  [/^(.+)锁文件异常$/, 'Invalid lock file for $1'],
  [/^无法锁定(.+)文件，请稍后重试$/, 'Could not lock the $1 file. Try again later.'],
  [/^可选章节：/, 'Available sections: '],
  [/^中台暂缓本次 Codex 调用：/, 'The workbench deferred this Codex call: '],
  [/^阶段归档选择包含未知字段：/, 'The stage archive selection contains unknown fields: '],
  [/^工作台记录目录 \.model-desk 由工作台管理，不能列为可写目标：/, 'The workbench manages .model-desk. It cannot be a writable target: '],
  [/^工作台记录写入保护证据无法读取：/, 'Could not read workbench write protection evidence: '],
  [/^WorkBuddy 未确认本轮配置：/, 'WorkBuddy did not confirm this turn’s configuration: '],
  [/^文件未列入本任务的写入范围$/, 'This file is outside the write scope of the task'],
  [/^文件未列入本任务的读取范围$/, 'This file is outside the read scope of the task'],
];

export function uiError<T>(value:T):T|string {
  if (typeof value !== 'string' || uiLocale() !== 'en') return value;
  const label=uiText(value);
  if (label !== value) return label;
  const prefix=value.startsWith('Error: ') ? 'Error: ' : '';
  const message=value.slice(prefix.length);
  for (const [pattern, replacement] of serviceErrors) {
    if (pattern.test(message)) return prefix + message.replace(pattern,replacement);
  }
  return value;
}
