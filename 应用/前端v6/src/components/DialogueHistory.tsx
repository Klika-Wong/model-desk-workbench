import { useTranscriptOutput } from './useTranscriptOutput';
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { enc, request } from '../api/client';
import { uiError, uiText } from '../i18n';
import { pollWhileVisible } from '../pollWhileVisible';
import type { ToolStep } from './ExecutionSteps';
import SaveToKnowledge from './SaveToKnowledge';
import './dialogue-history.css';

type Answer = { answer: string; answer_offset: number; answer_more: boolean };
export type Turn = Answer & {
  id: string; seq: number; model: string; status: string; question: string; first_ms: number | null;
  actual_model?: string; model_source?: string; steps?: ToolStep[]; steps_omitted?: boolean;
  usage: { input_tokens?: number; output_tokens?: number }; changed: string[];
};
type Page = { turns: Turn[]; has_more: boolean };
const size = 12;

// The live tail owns sending, recovery and polling. Browsing retains only one additional page.
export function useDialogueHistory(url: string, active: boolean, refresh: number, busy: RefObject<boolean>) {
  const [live, setLive] = useState<Page>();
  const latest = useRef<Page | undefined>(undefined);
  const [past, setPast] = useState<Page>();
  const [readError, setReadError] = useState('');
  const [pageError, setPageError] = useState('');
  const [loading, setLoading] = useState(false);
  const navigation = useRef<AbortController | null>(null);
  const output = useTranscriptOutput();
  const follow = useRef(true);
  const positions = useRef(new Map<string, number>());
  const restore = useRef<'top' | 'bottom' | 'latest' | null>(null);
  const current = past ?? live;
  const last = live?.turns.at(-1);
  const key = current?.turns[0]?.id;
  const path = url + '&limit=' + size;

  useEffect(() => {
    if (!active) return;
    return pollWhileVisible(async signal => {
      const old = latest.current;
      const cursor = old?.turns.at(-1)?.seq;
      let next = await request<Page>(path + (cursor == null ? '' : '&since=' + cursor), undefined, signal);
      if (signal.aborted) return;
      if (old && cursor != null) {
        if (next.has_more || next.turns[0]?.seq !== cursor) {
          // Many arrivals, or a deleted cursor. One fresh tail bounds catch-up work.
          next = await request<Page>(path, undefined, signal);
          if (signal.aborted) return;
        } else {
          const rows = [...old.turns.slice(0,-1), ...next.turns];
          next = { turns: rows.slice(-size), has_more: old.has_more || rows.length > size };
        }
      }
      latest.current = next;
      setLive(next);
      setReadError('');
      if (busy.current || next.turns.at(-1)?.status === 'pending') return 1000;
    }, e => setReadError(e.message), 1000);
  }, [path, active, refresh, busy]);

  useEffect(() => {
    setLoading(false);
    return () => { navigation.current?.abort(); navigation.current = null; };
  }, [path, active]);

  useLayoutEffect(() => {
    const el = output.current;
    if (!el || !active) return;
    const target = restore.current;
    restore.current = null;
    if (target) {
      const saved = key && target !== 'latest' ? positions.current.get(key) : undefined;
      el.scrollTop = saved ?? (target === 'top' ? 0 : el.scrollHeight);
      follow.current = !past && el.scrollHeight - el.clientHeight - el.scrollTop < 40;
    } else if (!past && follow.current) el.scrollTop = el.scrollHeight;
  }, [current, active]);

  function remember() {
    if (!key || !output.current) return;
    const saved = positions.current;
    saved.delete(key);
    saved.set(key, output.current.scrollTop);
    if (saved.size > 12) saved.delete(saved.keys().next().value!);
  }

  function showLatest() {
    navigation.current?.abort();
    navigation.current = null;
    setLoading(false); setPageError('');
    if (past) { remember(); restore.current = 'latest'; setPast(undefined); }
    else if (output.current) output.current.scrollTop = output.current.scrollHeight;
    follow.current = true;
  }

  async function move(older: boolean) {
    const cursor = current?.turns.at(older ? 0 : -1)?.seq;
    if (cursor == null || !active || navigation.current) return;
    const ctrl = navigation.current = new AbortController();
    setLoading(true); setPageError('');
    try {
      const page = await request<Page>(path + (older ? '&before=' : '&after=') + cursor, undefined, ctrl.signal);
      if (ctrl.signal.aborted) return;
      remember();
      if (!older && !page.has_more) {
        restore.current = 'top';
        setPast(undefined);
      } else if (page.turns.length) {
        restore.current = older ? 'bottom' : 'top';
        setPast({ turns: page.turns, has_more: older ? page.has_more : true });
      }
    } catch (e) {
      if (!ctrl.signal.aborted) setPageError(String(e));
    } finally {
      if (navigation.current === ctrl) { navigation.current = null; setLoading(false); }
    }
  }

  const showPages = !!past || !!live?.has_more;
  const controls = showPages && <nav className="dialogue-pages" aria-label={uiText('对话历史')} aria-busy={loading}>
    <button type="button" data-page="older" disabled={!active || loading || !current?.has_more}
      onClick={()=>void move(true)}>{uiText('上一页')}</button>
    <button type="button" data-page="newer" disabled={!active || loading || !past}
      onClick={()=>void move(false)}>{uiText('下一页')}</button>
    <span role="status">{uiText(loading ? '读取中…' : past ? '历史消息' : '最新消息')}</span>
    <button type="button" data-page="latest" disabled={!active} onClick={showLatest}>{uiText('回到最新')}</button>
  </nav>;
  return { turns: current?.turns, last, output, follow, controls, showLatest, past: !!past, readError, pageError };
}

export function DialogueAnswer({turn, url, source, active}: {turn: Turn; url: string; source: string; active: boolean}) {
  const [part, setPart] = useState<(Answer & {start: number})>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const reading = useRef<AbortController | null>(null);
  const reader = useRef<HTMLDivElement>(null);
  const reposition = useRef(false);
  const answer = part ?? turn;
  const path = url + '&turn_id=' + enc(turn.id) + '&answer_offset=';
  const width = turn.answer_offset;
  useEffect(() => {
    setBusy(false);
    return () => { reading.current?.abort(); reading.current = null; };
  }, [path, active]);

  useLayoutEffect(() => {
    if (!reposition.current) return;
    reposition.current = false;
    const node = reader.current;
    const el = node?.closest('.agy-transcript');
    if (el && node) el.scrollTop += node.getBoundingClientRect().top - el.getBoundingClientRect().top;
  }, [part]);

  async function read(start: number) {
    if (!active || reading.current) return;
    setError('');
    if (!start) { reposition.current = true; setPart(undefined); return; }
    const ctrl = reading.current = new AbortController();
    setBusy(true);
    try {
      const next = await request<Answer>(path + start, undefined, ctrl.signal);
      if (!ctrl.signal.aborted) { reposition.current = true; setPart({...next, start}); }
    } catch (e) {
      if (!ctrl.signal.aborted) setError(String(e));
    } finally {
      if (reading.current === ctrl) { reading.current = null; setBusy(false); }
    }
  }

  // Fetch the whole reply only on explicit save. The library rejects files above this byte limit.
  async function fullAnswer(signal: AbortSignal) {
    const encoder = new TextEncoder();
    const chunks: string[] = [];
    let bytes = 0, segment: Answer = turn;
    for (;;) {
      bytes += encoder.encode(segment.answer).byteLength;
      if (bytes > 1_400_000) throw new Error('条目超出单文件大小限制');
      chunks.push(segment.answer);
      if (!segment.answer_more) return chunks.join('');
      const next = await request<Answer>(path + segment.answer_offset, undefined, signal);
      if (next.answer_offset <= segment.answer_offset) throw new Error('回复分段读取失败');
      segment = next;
    }
  }

  return <>
    <div ref={reader}>
    {turn.answer_more && <div className="dialogue-parts">
      <button type="button" disabled={!part || busy || !active}
        onClick={()=>void read(Math.max(0,(part?.start ?? 0)-width))}>{uiText('上一段')}</button>
      <span role="status">{uiText('回复分段')} {1 + Math.floor((part?.start ?? 0)/width)}</span>
      <button type="button" disabled={!answer.answer_more || busy || !active}
        onClick={()=>void read(answer.answer_offset)}>{uiText('下一段')}</button>
    </div>}
    {error && <p role="alert">{uiError(error)}</p>}
    <pre className="dialogue-answer">{answer.answer || uiText(turn.status === 'pending' ? '正在等待回复…' : turn.status === 'reconciled' ? '已人工核对结束' : turn.status === 'unavailable' ? '本轮线路不可用' : '本轮结果待核对')}</pre>
    </div>
    {turn.answer && !(turn.answer_more && turn.status === 'pending') &&
      <SaveToKnowledge title={turn.question} text={answer.answer} source={source} loadText={turn.answer_more ? fullAnswer : undefined}/>}
  </>;
}
