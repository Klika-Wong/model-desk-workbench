import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { uiError, uiLocale, uiText as t } from '../i18n';
import './mcp-center.css';

type Service = {
  name:string; kind:'stdio'|'http'; command?:string; args?:string[]; url?:string;
  revision:string; hosts:string[]; allowed:string[]; enabled:boolean; checked:number;
  env:string[]; missing:string[]; saved:string[]; tools:{name:string;readOnly:boolean}[];
};
type Snapshot = {servers:Service[];hosts:string[];calls:{at:number;server:string;host:string;tool:string;status:string;ms:number}[]};
type Update = (action:string, fields:Record<string,unknown>)=>Promise<void>;
const labels:Record<string,string> = {codex:'Codex',antigravity:'Antigravity',workbuddy:'WorkBuddy',claude:'Claude Code',opencode:'OpenCode'};
const flip = (list:string[], key:string) => list.includes(key) ? list.filter(n=>n!==key) : [...list,key];
const stamp = (seconds:number) => new Date(seconds*1000).toLocaleString(uiLocale(),{hour12:false});
const display = (name:string) => name==='website_review' ? 'Website Review' : name;

function AddService({update,cancel}:{update:Update;cancel:()=>void}) {
  const [kind,setKind]=useState('stdio');
  return <form className="mcp-add" onSubmit={e=>{
    e.preventDefault();
    const data=new FormData(e.currentTarget);
    const value=(field:string)=>String(data.get(field)||'').trim();
    void update('add',{name:value('name'),kind,env:value('env').split(/[\s,，]+/).filter(Boolean),
      ...(kind==='http'?{url:value('url')}:{command:value('command'),args:value('args').split(/\r?\n/).filter(Boolean)})});
  }}>
    <h3>{t('添加 MCP 服务')}</h3>
    <label>{t('服务标识')}<input name="name" required pattern="[a-zA-Z][a-zA-Z0-9_\-]{0,39}" placeholder="my_server"/></label>
    <label>{t('连接方式')}<select value={kind} onChange={e=>setKind(e.target.value)}>
      <option value="stdio">{t('本机程序 · stdio')}</option><option value="http">Streamable HTTP</option>
    </select></label>
    {kind==='stdio'?<>
      <label>{t('可执行文件绝对路径')}<input required name="command" placeholder="C:\Program Files\nodejs\node.exe"/></label>
      <label>{t('启动参数，每行一个')}<textarea name="args" rows={3} placeholder="D:\tools\server.mjs"/></label>
    </>:<label>{t('服务地址')}<input type="url" name="url" required placeholder="https://example.org/mcp"/></label>}
    <label>{t(kind==='stdio'?'环境变量名，用逗号分隔':'Bearer 令牌的环境变量名')}<input name="env" autoComplete="off" placeholder="MY_SERVICE_KEY"/></label>
    <p>{t('连接测试会启动程序或访问服务。仅添加可信来源，勿在参数或地址中填写密钥。')}</p>
    <div className="row"><button className="primary">{t('测试并添加')}</button><button type="button" onClick={cancel}>{t('取消')}</button></div>
  </form>;
}

export function Grants({service:s, hosts:choices, update}:{service:Service;hosts:string[];update:Update}) {
  const [hosts,setHosts]=useState(s.hosts), [allowed,setAllowed]=useState(s.allowed);
  const [filter,setFilter]=useState(''), [confirm,setConfirm]=useState('');
  const [variable,choose]=useState('');
  const id={name:s.name, revision:s.revision};
  const apply=(enabled:boolean)=>update('grant',{...id,enabled,hosts,allowed});
  const unsafe=s.tools.some(v=>!v.readOnly && allowed.includes(v.name) && (!s.enabled || !s.allowed.includes(v.name) || hosts.some(h=>!s.hosts.includes(h))));
  const dirty=JSON.stringify([hosts,allowed])!==JSON.stringify([s.hosts,s.allowed]);
  const matches=s.tools.filter(v=>v.name.toLowerCase().includes(filter.toLowerCase()));
  return <section className="mcp-detail" onChange={()=>setConfirm('')}>
    <div className="mcp-heading"><h3>{display(s.name)}</h3>
      <div className="row wrap"><button onClick={()=>void update('test',id)}>{t('测试连接')}</button>
        {s.enabled && <button onClick={()=>void update('grant',{...id,enabled:false,hosts:s.hosts,allowed:s.allowed})}>{t('停用')}</button>}
        <button onClick={()=>setConfirm('delete')}>{t('移除服务')}</button></div>
    </div>
    {confirm==='delete' && <div role="alert" className="row wrap">{t('确定从当前项目移除服务及授权？')}
      <button className="danger" onClick={()=>void update('delete',id)}>{t('确认移除')}</button>
      <button onClick={()=>setConfirm('')}>{t('取消')}</button></div>}
    <p className="mono">{s.name} · {s.kind==='http'?s.url:[s.command,...s.args||[]].join(' ')}</p>
    <p>{t('上次发现工具')} · {stamp(s.checked)}</p>
    {!!s.env.length && <div className="mcp-env">{s.env.map(v=><span key={v}>{v} · {t(s.saved.includes(v)?'本机加密':s.missing.includes(v)?'未设置':'系统环境')}</span>)}
      <button disabled={dirty} aria-expanded={!!variable} onClick={()=>choose(variable?'':s.env[0])}>{t('配置变量')}</button></div>}
    {variable && <form className="mcp-vars" onSubmit={e=>{
      e.preventDefault(); const input=e.currentTarget.elements.namedItem('value') as HTMLInputElement;
      void update('save_value',{...id,variable,value:input.value});input.value='';
    }}>
      <div className="row wrap">
        <select aria-label={t('环境变量')} value={variable} onChange={e=>choose(e.target.value)}>{s.env.map(v=><option key={v}>{v}</option>)}</select>
        <input type="password" key={variable} name="value" autoComplete="new-password" required maxLength={8192} aria-label={t('变量值')} placeholder={t('输入新值')}/>
        <button disabled={dirty}>{t('加密保存')}</button>
        {s.saved.includes(variable)&&<button type="button" disabled={dirty} onClick={()=>confirm==='clear'?void update('clear_value',{...id,variable}):setConfirm('clear')}>{t(confirm==='clear'?'确认清除':'清除本地值')}</button>}
        <button type="button" onClick={()=>choose('')}>{t('取消')}</button></div>
      <p>{t('仅当前 Windows 用户和项目使用。清除后恢复系统环境变量。')}</p>
    </form>}
    {s.name==='website_review' && s.missing.includes('EVAL_API_KEY') && <p className="mcp-note">{t('可读取技能说明。正式测评需设置 EVAL_API_KEY，并核对 EVAL_BASE_URL。')}</p>}
    <h4>{t('允许调用的 Agent')}</h4>
    <div className="mcp-hosts">{choices.map(h=><label key={h}><input type="checkbox" checked={hosts.includes(h)} onChange={()=>setHosts(flip(hosts,h))}/>{labels[h]||h}</label>)}</div>
    <p>{t('授权仅对当前项目生效。常驻会话修改后需重连。只读任务只加载声明只读的工具。')}</p>
    <div className="mcp-heading"><h4>{t('工具授权')} · {allowed.length} / {s.tools.length}</h4>
      <div className="row wrap"><input type="search" aria-label={t('搜索工具')} placeholder={t('搜索工具')} value={filter} onChange={e=>setFilter(e.target.value)}/>
        <button onClick={()=>setAllowed(s.tools.filter(v=>v.readOnly).map(v=>v.name))}>{t('仅选只读')}</button>
        <button onClick={()=>setAllowed(s.tools.map(v=>v.name))}>{t('全选')}</button></div>
    </div>
    <div className="mcp-tools scroll">{matches.map(v=><label key={v.name}>
      <input type="checkbox" checked={allowed.includes(v.name)} onChange={()=>setAllowed(flip(allowed,v.name))}/>
      <code>{v.name}</code><small>{t(v.readOnly?'声明只读':'未声明只读')}</small>
    </label>)}{!matches.length && <p>{t('没有匹配的工具')}</p>}</div>
    {confirm==='grant' && <p role="alert">{t('所选工具可能修改数据或产生费用。确认后，已选 Agent 可直接调用这些工具。')}</p>}
    <div className="row wrap mcp-save"><button className="primary" disabled={!hosts.length||!allowed.length||(!dirty&&s.enabled)}
      onClick={()=>unsafe&&confirm!=='grant'?setConfirm('grant'):void apply(true)}>{t(confirm==='grant'?'确认授权':s.enabled?'保存授权':'启用并授权')}</button>
      {confirm==='grant' && <button onClick={()=>setConfirm('')}>{t('取消')}</button>}
      <span>{t(dirty?'授权变更尚未保存':s.enabled?'已启用':'已停用')}</span></div>
  </section>;
}

export default function McpCenter({project,openChat}:{project:string;openChat:()=>void}) {
  const [data,setData]=useState<Snapshot>();
  const [selected,select]=useState(''), [adding,add]=useState(false);
  const [error,setError]=useState(''), [message,note]=useState(''), [busy,setBusy]=useState(true);
  const active=data?.servers.find(s=>s.name===selected)||data?.servers[0];
  async function refresh(signal?:AbortSignal) {
    setBusy(true);setError('');note('');
    try {
      const result=await request<Snapshot>('/workspace/mcp',undefined,signal);
      if(!signal?.aborted) setData(result);
    } catch(e) {if(!signal?.aborted)setError(uiError(String(e)));}
    finally {if(!signal?.aborted)setBusy(false);}
  }
  useEffect(()=>{const ctrl=new AbortController(); void refresh(ctrl.signal);return ()=>ctrl.abort();},[project]);
  const update:Update=async(action,fields)=>{
    setBusy(true);setError('');note('');
    try {
      const next=await request<Snapshot>('/workspace/mcp',{project,action,...fields});
      setData(next);select(action==='delete'?'':String(fields.name));add(false);
      note(t(action==='delete'?'已移除服务':action.endsWith('_value')?'本地变量已更新':action==='grant'?'已更新当前项目授权':action==='add'?'连接成功，请选择 Agent 和工具':'连接成功，已刷新工具目录'));
    } catch(e) {setError(uiError(String(e)));}
    finally {setBusy(false);}
  };
  return <section className="mcp-center" aria-label={t('MCP 管理')}>
    <div className="mcp-heading"><div><h2>{t('MCP 服务')}</h2><p>{t('为当前项目的 Agent 选择可直接调用的工具。')}</p></div>
      <div className="row wrap"><button disabled={busy} onClick={()=>void refresh()}>{t('刷新')}</button>
        <button disabled={busy||adding} onClick={()=>{add(true);note('');setError('');}}>{t('添加服务')}</button>
        <button disabled={busy} onClick={openChat}>{t('项目对话')}</button></div>
    </div>
    {error && <p role="alert">{error}</p>}
    {(busy||message)&&<p role="status">{busy?t('正在读取 MCP 服务…'):message}</p>}
    <fieldset disabled={busy} className="mcp-layout">
      <nav aria-label={t('MCP 服务')}>{data?.servers.map(s=><button key={s.name} aria-pressed={!adding&&active===s}
        onClick={()=>{select(s.name);add(false);note('');setError('');}}>
        <strong>{display(s.name)}</strong>
        <small><span className={s.enabled?'success':''}>{t(s.enabled?'已启用':'已停用')}</span> · {s.kind==='http'?'HTTP':'stdio'} · {s.allowed.length}/{s.tools.length}</small>
      </button>)}{!data?.servers.length && <p>{t('当前项目暂无 MCP 服务')}</p>}</nav>
      {adding?<AddService update={update} cancel={()=>add(false)}/>:active&&data?
        <Grants key={active.revision} service={active} hosts={data.hosts} update={update}/>:
        !busy&&<button onClick={()=>add(true)}>{t('添加 MCP 服务')}</button>}
    </fieldset>
    <h3>{t('最近调用')}</h3>
    {!data?.calls.length?<p>{t('尚无调用记录。测试连接仅发现工具。')}</p>:
      <div className="scroll"><table><thead><tr>{['时间','服务','Agent','工具','状态','耗时'].map(k=><th key={k}>{t(k)}</th>)}</tr></thead>
      <tbody>{data.calls.map((c,i)=><tr key={i}>
        <td>{stamp(c.at)}</td><td>{display(c.server)}</td><td>{labels[c.host]||c.host}</td><td><code>{c.tool}</code></td>
        <td className={c.status==='completed'?'success':''}>{t(c.status==='completed'?'已完成':c.status==='denied'?'未授权':'失败')}</td><td>{c.ms} ms</td>
      </tr>)}</tbody></table></div>}
  </section>;
}
