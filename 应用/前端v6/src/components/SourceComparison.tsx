import {uiText} from '../i18n';

type Origin = { client: string; path: string; scope: string; count: number; skipped: number };
export type SourceReview = {
  files: Origin[];
  duplicates: {title: string; files: string[]}[];
  conflicts: {title: string; variants: string[][]}[];
  references: {target: string; files: string[]}[];
};
const scopeLabels: Record<string,string> = {
  project: '项目来源', reference: '登记的参考资料', private: '独立私有目录 · 仅列文件', workbench: '已生效的项目记忆'
};
export function SourceComparison({review}: {review: SourceReview}) {
  return <section className="settings-section">
    <h3>{uiText('本地来源对照')}</h3>
    <p>{uiText('完全重复')} {review.duplicates.length} · {uiText('同题内容不同')} {review.conflicts.length} · {uiText('共同引用')} {review.references.length}</p>
    {review.duplicates.map(item=><details key={item.title+item.files.join('|')}><summary>{uiText('完全重复')} · {item.title}</summary>{item.files.map(path=><p key={path}>{path}</p>)}</details>)}
    {review.conflicts.map(item=><details key={item.title}><summary>{uiText('同题内容不同')} · {item.title}</summary>{item.variants.map((files,i)=><p key={i}>{uiText('版本')} {i+1} · {files.join(' / ')}</p>)}</details>)}
    {review.references.map(item=><details key={item.target} open><summary>{uiText('共同引用')} · {item.target}</summary>{item.files.map(file=><div key={file}>{file}</div>)}</details>)}
    <details><summary>{uiText('查看识别的来源')} ({review.files.length})</summary>
      {review.files.map(f=><p key={f.path}><strong>{uiText(f.client)}</strong> · {uiText(scopeLabels[f.scope])}<br/>{f.path} · {uiText('已对照段落')} {f.count}{f.skipped>0 && <> · {uiText('已跳过')} {f.skipped}</>}</p>)}
    </details>
  </section>;
}

