import { useEffect, useRef, useState } from 'react';
import { request } from '../api/client';
import { uiText as t } from '../i18n';

export type GitHubBinding = {account:string;remote:string;branch:string;days:number;githubNeedsLogin?:boolean};
type Branches = {branches:string[];default:string};
type Props = {draft:GitHubBinding; saved?:GitHubBinding; busy:boolean; update:(fields:Partial<GitHubBinding>)=>void;
  act:(fn:()=>Promise<void>)=>Promise<void>};

export default function KnowledgeGitHub({draft,saved,busy,update,act}:Props) {
  const [names,setNames] = useState<string[]>([]);
  const [loaded,setLoaded] = useState<{key:string;refs:Branches}>();
  const [attempt,setAttempt] = useState(0);
  const [branchMessage,setBranchMessage] = useState('');
  const [reading,setReading] = useState(false);
  const currentBranch = useRef(draft.branch);
  currentBranch.current = draft.branch;
  const [notice,setNotice] = useState('');
  const account = draft.account || '';
  useEffect(()=>{
    const ctrl = new AbortController();
    request<{accounts:string[]}>('/knowledge/github/accounts',undefined,ctrl.signal)
      .then(r=>{if(!ctrl.signal.aborted)setNames(r.accounts);})
      .catch(e=>{if(!ctrl.signal.aborted)setNotice(String(e));});
    return ()=>ctrl.abort();
  },[]);
  function select(name:string) {
    setLoaded(undefined); setAttempt(0); setNotice(''); update({account:name});
  }
  async function connect(reconnect:boolean) {
    setNotice('请在系统浏览器中完成 GitHub 登录');
    try {
      const result = await request<{accounts:string[];selected:string}>('/knowledge/github/login',{account:reconnect?account:''});
      setNames(result.accounts); select(result.selected);
      setNotice(result.selected?'GitHub 授权完成，请保存绑定':'请选择本知识库使用的账号');
    } catch(e) {setNotice(''); throw e;}
  }
  const remote = draft.remote.trim().replace(/\/+$/, '');
  const key = account + '|' + remote;
  const refs = loaded?.key === key ? loaded.refs : undefined;
  const needsBranches = !!account && !!remote && (saved?.account !== account || saved?.remote !== remote);
  const validRemote = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+$/.test(remote);
  useEffect(()=>{
    setLoaded(undefined); setBranchMessage(''); setReading(false);
    if (!account || !validRemote || (!needsBranches && !attempt)) return;
    const ctrl = new AbortController();
    const timer = window.setTimeout(async()=>{
      setReading(true);
      try {
        const data = await request<Branches>('/knowledge/github/branches',{account,remote},ctrl.signal);
        if (ctrl.signal.aborted) return;
        const preferred = currentBranch.current;
        const branch = !needsBranches && data.branches.includes(preferred)
          ? preferred : data.default || data.branches[0] || (needsBranches?'main':preferred) || 'main';
        setLoaded({key,refs:data}); update({branch});
        setBranchMessage(data.branches.length?'已读取远端分支':'仓库尚无分支，请填写首次上传的分支名');
      } catch(e) {
        if (!ctrl.signal.aborted) setBranchMessage(String(e));
      } finally {
        if (!ctrl.signal.aborted) setReading(false);
      }
    }, attempt ? 0 : 500);
    return ()=>{ctrl.abort();window.clearTimeout(timer);};
  },[account,remote,key,validRemote,needsBranches,attempt,update]);
  const choices = account && !names.includes(account) ? [account,...names] : names;
  return <fieldset disabled={busy} className="knowledge-form">
    <legend>{t('GitHub 连接')}</legend>
    <label>{t('GitHub 账号')}<select value={account} onChange={e=>select(e.target.value)}>
      <option value="">{t('选择账号')}</option>{choices.map(n=><option key={n} value={n}>@{n}</option>)}
    </select></label>
    <div className="row wrap"><button type="button" onClick={()=>void act(()=>connect(false))}>{t('连接 GitHub')}</button>
      {account && <button type="button" onClick={()=>void act(()=>connect(true))}>{t('重新授权')}</button>}
      {(account || draft.remote) && <button type="button" onClick={()=>{setLoaded(undefined);setAttempt(0);update({account:'',remote:'',branch:'main',days:0});setNotice('保存后解除知识库绑定并关闭定时同步');}}>{t('解除绑定')}</button>}</div>
    {notice && <small role="status">{t(notice)}</small>}
    <label>{t('GitHub 仓库')}<input placeholder="https://github.com/owner/repo" value={draft.remote}
      onChange={e=>{setAttempt(0);setNotice('');update({remote:e.target.value});}}/></label>
    {account && <button type="button" disabled={!validRemote || reading} onClick={()=>setAttempt(n=>n+1)}>{t('读取仓库分支')}</button>}
    {(reading || branchMessage) && <small role="status">{t(reading?'正在读取仓库分支…':branchMessage)}</small>}
    <label>{t('分支')}{refs?.branches.length ? <select value={draft.branch} onChange={e=>update({branch:e.target.value})}>
      {refs.branches.map(b=><option key={b} value={b}>{b}</option>)}</select> :
      needsBranches && !refs ? <select required value="" onChange={()=>{}}><option value="">{t('请先读取仓库分支')}</option></select> : <input required value={draft.branch} onChange={e=>update({branch:e.target.value})}/>}</label>
  </fieldset>;
}

