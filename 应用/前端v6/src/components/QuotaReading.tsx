import { uiText } from '../i18n';

type Props = { value: number | null; label: string; max?: number; text?: string };

export default function QuotaReading({ value, label, max = 100, text }: Props) {
  if (value == null || !Number.isFinite(value)) return <span className="muted">{uiText('未提供')}</span>;
  return <span className="quota-reading">
    {max > 0 && <meter aria-label={label} min={0} max={max} value={Math.min(max, Math.max(0, value))}/>}
    <span>{text ?? value+'%'}</span>
  </span>;
}
