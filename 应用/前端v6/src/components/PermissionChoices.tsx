import { uiText } from '../i18n';

export type Permission = { receipt?: string; turn?: string; can_grant?: boolean; id: string | number;
  title: string; detail: string; options: { id: string; name: string; kind?: string }[] };

export default function PermissionChoices({ item, busy, decide }: {
  item: Permission; busy: boolean; decide: (choice: string | null, scope?: 'turn') => void;
}) {
  const once = item.options.find(o => o.kind === 'allow_once');
  return <>
    <div className="row wrap">
      {item.options.map(o => <button key={o.id} disabled={busy} onClick={() => decide(o.id)}>
        {uiText(o.kind === 'allow_once' ? '允许一次' : o.kind === 'reject_once' ? '拒绝一次' : o.name)}
      </button>)}
      {once && item.can_grant && <button className="primary" disabled={busy} onClick={() => decide(once.id,'turn')}>
        {uiText('本任务都允许')}</button>}
      {!item.options.some(o => o.kind === 'reject_once') && <button disabled={busy} onClick={() => decide(null)}>{uiText('取消此次操作')}</button>}
    </div>
    {once && item.can_grant && <small className="muted">{uiText('仅限本次发送，含后续命令。未隔离时可能访问目录外文件，可随时撤回。')}</small>}
  </>;
}
