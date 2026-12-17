import { uiError, uiText } from '../i18n';
import { useEffect, useState } from 'react';
import { enc, request } from '../api/client';
import { useWorkbench } from '../store';

type Note = {id:string; title:string; body:string; actor:string; stage:string};

export function PrivateNotes({onPropose}:{onPropose:()=>Promise<void>}) {
  const {data,act} = useWorkbench();
  const project = data?.active_project.path || '';
  const [client,setClient] = useState('codex'), [input,setInput] = useState(client);
  const [title,setTitle] = useState(''), [body,setBody] = useState('');
  const [notes,setNotes] = useState<Note[]>([]), [busy,setBusy] = useState(false);
  const [selectedId, setSelectedId] = useState('');
  const [refresh,setRefresh] = useState(0), [error,setError] = useState('');
  useEffect(()=>{
    const controller = new AbortController();
    setSelectedId('');setNotes([]);setError('');
    if (project) request<{entries:Note[]}>(`/memory/private?project=${enc(project)}&client=${enc(client)}`,undefined,controller.signal)
      .then(result=>{if(!controller.signal.aborted)setNotes(result.entries);})
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[project,client,refresh]);
  async function write(id?:string) {
    setBusy(true);
    try {
      await act(async()=>{
        await request('/memory/private', {project,client,action:id?'propose-project':'note',entry_id:id,title,body});
        if(id) await onPropose();
        else {setTitle('');setBody('');setRefresh(value=>value+1);}
      },id?'已提交到当前项目的待确认记忆':'已保存到所选客户端的私有分区');
    } finally {setBusy(false);}
  }
  const selected = notes.find(note => note.id === selectedId);
  return <div className="private-reader"><aside className="stack">
    <form className="stack" onSubmit={e=>{e.preventDefault();setClient(input.trim());setTitle('');setBody('');}}>
      <label>{uiText("客户端标识")}<input required disabled={busy} value={input} onChange={e=>setInput(e.target.value)} pattern={"[a-z][a-z0-9_\\-]{0,47}"} list="memory-clients"/></label>
      <datalist id="memory-clients">{[...new Set(['codex','workbuddy','gemini-cli',...Object.keys(data?.hosts || {})])].map(k=><option key={k} value={k}/>)}</datalist>
      <button disabled={busy || input===client}>{uiText("打开分区")}</button>
    </form>
    <h3>{client}{uiText(" · 私有笔记")}</h3>
    {error && <p role="alert">{uiError(error)}</p>}
    <button aria-pressed={!selected} onClick={() => setSelectedId('')}>{uiText("写入私有笔记")}</button>
    {notes.map(note => <button key={note.id} aria-pressed={note.id === selectedId}
      onClick={() => setSelectedId(note.id)}>{note.title}</button>)}
    {!notes.length && !error && <p className="muted">{uiText("当前分区暂无笔记。")}</p>}
    </aside><section className="stack">{selected ? <>
      <h3>{selected.title}</h3><p className="select-text">{selected.body}</p><small>{uiText("记录者 ·")}{selected.actor}</small>
      <button disabled={busy} onClick={() => void write(selected.id)}>{uiText("提交到项目待确认区")}</button>
    </> : <><h3>{uiText("写入私有笔记")}</h3>
      <label>{uiText("标题")}<input value={title} onChange={e=>setTitle(e.target.value)}/></label>
      <label>{uiText("内容")}<textarea rows={4} value={body} onChange={e=>setBody(e.target.value)}/></label>
      <button disabled={busy || !title.trim() || !body.trim()} onClick={()=>void write()}>{uiText("保存到")}{client}</button>
    </>}</section>
  </div>;
}
