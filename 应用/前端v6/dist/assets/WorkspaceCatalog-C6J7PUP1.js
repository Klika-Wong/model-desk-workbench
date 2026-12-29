import{r as o,c as C,j as e,e as t,M as W,f as _,B as H,i as N}from"./index-DePbZlKy.js";const V={fact:"项目事实",rule:"适用条款"};function ee({sources:n,clear:m}){const[a,f]=o.useState([]),[d,x]=o.useState(""),[i,j]=o.useState(""),[p,k]=o.useState(),[S,y]=o.useState(""),[h,$]=o.useState(!1),c=o.useRef(0);o.useEffect(()=>{const s=new AbortController;return C("/workspace/catalog/question-models",void 0,s.signal).then(w=>{s.signal.aborted||(f(w.models),x("auto"))}).catch(w=>{s.signal.aborted||y(String(w))}),()=>s.abort()},[]),o.useEffect(()=>{c.current++,k(void 0)},[n,i,d]);const g=a.find(s=>s.id===d);async function v(){if(h)return;const s=c.current;$(!0),y(""),k(void 0);try{const w=await C("/workspace/catalog/question",{...n,question:i,modelId:d});s===c.current&&k(w)}catch(w){s===c.current&&y(String(w))}finally{$(!1)}}return e.jsxs("section",{className:"knowledge-form","aria-label":t("依据资料提问"),children:[e.jsx("p",{children:t("从下方文件或项目记忆中选择事实与条款。")}),["fact","rule"].map(s=>{var w;return e.jsxs("div",{className:"row wrap",children:[e.jsx("strong",{children:t(V[s])}),e.jsx("span",{children:((w=n[s])==null?void 0:w.label)||t("待选择")}),n[s]&&e.jsx("button",{disabled:h,onClick:()=>m(s),children:t("移除")})]},s)}),e.jsxs("label",{children:[t("答题模型")," ",e.jsxs("select",{disabled:h,value:d,onChange:s=>x(s.target.value),children:[e.jsx("option",{value:"auto",children:t("自动 · 先分步取证")}),a.map(s=>e.jsxs("option",{value:s.id,disabled:!s.enabled,children:[s.model," · ",t(s.mode==="autonomous"?"自主取段":"分步取证")]},s.id))]})]}),e.jsxs("label",{children:[t("资料问题"),e.jsx("textarea",{value:i,disabled:h,onChange:s=>j(s.target.value),rows:3})]}),e.jsx("button",{disabled:h||!i.trim()||d!=="auto"&&!g||!d,onClick:()=>void v(),children:t(h?"正在取证…":"核对依据并回答")}),S&&e.jsx("p",{role:"alert",children:S}),p&&e.jsxs("article",{"aria-label":t("取证结果"),className:"select-text",children:[e.jsx("strong",{children:t(p.status==="answered"?"依据齐全":"证据不足")}),e.jsx("p",{children:p.answer}),p.evidence.map(s=>e.jsxs("div",{children:[e.jsxs("small",{children:[t(s.purpose==="excluded"?"排除依据":V[s.role])," · ",s.title," · ",t("行号")," ",s.line," · ",s.version.slice(0,8)]}),e.jsx("blockquote",{children:s.quote})]},[s.role,s.version,s.line].join(":"))),p.routeReason&&e.jsx("p",{children:p.routeReason}),e.jsxs("small",{children:[p.route?p.route.join(" → ")||t("未调用模型"):p.model," · ",t("取段次数")," ",p.reads.length]})]})]})}function te({item:n,close:m}){const[a,f]=o.useState(""),[d,x]=o.useState({query:"",cursor:0,version:""}),[i,j]=o.useState(),[p,k]=o.useState(""),[S,y]=o.useState("");o.useEffect(()=>{const c=new AbortController,g=new URLSearchParams({source:n.source,relative:n.relative,query:d.query,cursor:String(d.cursor),version:d.version});return C("/workspace/catalog/window?"+g,void 0,c.signal).then(v=>{c.signal.aborted||j(v)}).catch(v=>{c.signal.aborted||k(String(v))}),()=>c.abort()},[n,d]);function h(c,g="",v=!1){j(void 0),k(""),y(""),x({query:g,cursor:c,version:v?"":(i==null?void 0:i.version)||d.version})}async function $(){if(i!=null&&i.found)try{const c=await C("/workspace/catalog/reference",{source:n.source,relative:n.relative,version:i.version,cursor:i.start}),g="workbench_reference_read("+JSON.stringify(c)+")";try{await navigator.clipboard.writeText(g),y(t("已复制 AI 引用"))}catch{y(g)}}catch(c){k(String(c))}}return e.jsxs(W,{title:n.label,close:m,children:[e.jsxs("form",{className:"row wrap",onSubmit:c=>{c.preventDefault(),h(0,a.trim())},children:[e.jsx("input",{type:"search","aria-label":t("在原文中查找"),placeholder:t("在原文中查找"),value:a,onChange:c=>f(c.target.value)}),e.jsx("button",{children:t("查找")})]}),p&&e.jsxs("p",{role:"alert",children:[p," ",e.jsx("button",{onClick:()=>h(0,"",!0),children:t("重新载入")})]}),!i&&!p&&e.jsx("p",{role:"status",children:t("正在读取…")}),(i==null?void 0:i.found)&&e.jsxs(e.Fragment,{children:[e.jsxs("small",{children:[t("行号")," ",i.line,"–",i.last_line]}),e.jsx("pre",{className:"select-text catalog-text",children:i.text})]}),i&&!i.found&&e.jsx("p",{role:"status",children:t("没有更多匹配")}),e.jsxs("div",{className:"row wrap",children:[e.jsx("button",{disabled:(i==null?void 0:i.previous)==null,onClick:()=>h(i.previous),children:t("上一段")}),e.jsx("button",{disabled:(i==null?void 0:i.next)==null,onClick:()=>h(i.next),children:t("下一段")}),d.query&&e.jsx("button",{disabled:(i==null?void 0:i.next_match)==null,onClick:()=>h(i.next_match,d.query),children:t("下一处匹配")}),e.jsx("button",{disabled:!(i!=null&&i.found),onClick:()=>void $(),children:t("复制 AI 引用")})]}),S&&e.jsx("p",{className:"select-text catalog-path",role:"status",children:S})]})}function M(n,m){const[a,f]=o.useState(),d=n+"#"+m;return o.useEffect(()=>{const x=new AbortController;return C(n,void 0,x.signal).then(i=>{x.signal.aborted||f({key:d,data:i})}).catch(i=>{x.signal.aborted||f({key:d,error:String(i)})}),()=>x.abort()},[n,d]),(a==null?void 0:a.key)===d?a:void 0}function U({offset:n,total:m,change:a}){return m<=50?null:e.jsxs("div",{className:"row wrap",children:[e.jsx("button",{disabled:!n,onClick:()=>a(n-50),children:t("上一页")}),e.jsxs("span",{children:[n+1,"–",Math.min(n+50,m)," / ",m]}),e.jsx("button",{disabled:n+50>=m,onClick:()=>a(n+50),children:t("下一页")})]})}function se({openMemory:n}){var B,L,T,F,O;const[m,a]=o.useState(""),[f,d]=o.useState(""),[x,i]=o.useState(0),[j,p]=o.useState(""),[k,S]=o.useState(""),[y,h]=o.useState(0),[$,c]=o.useState(0),[g,v]=o.useState(""),[s,w]=o.useState(""),[R,Q]=o.useState(!1),[E,J]=o.useState(!1),[X,z]=o.useState({});function A(r){return E?["fact","rule"].map(b=>e.jsx("button",{onClick:()=>void Y(b,r),children:t(b==="fact"?"选为项目事实":"选为适用条款")},b)):null}async function Y(r,b){try{const D=new URLSearchParams({source:b.source,relative:b.relative,size:"1"}),Z=await C("/workspace/catalog/window?"+D);z(K=>({...K,[r]:{...b,version:Z.version}})),v("")}catch(D){v(String(D))}}const[I,q]=o.useState(),l=M("/workspace/catalog?q="+N(f)+"&source="+N(j)+"&group="+N(k)+"&offset="+y,x),u=M("/memory?view=list&stage=all&q="+N(f)+"&offset="+$,x);async function G(r){v("");try{await C("/workspace/catalog/reveal",{source:r.source,relative:r.relative,path:r.path})}catch(b){v(String(b))}}function P(r){d(r.trim()),h(0),c(0),w(""),v(""),i(b=>b+1)}return e.jsxs("section",{className:"hub-document catalog",children:[e.jsx("button",{"aria-expanded":R,onClick:()=>Q(!R),children:t("创作交接 · 虚构练习")}),R&&e.jsx("iframe",{title:t("创作交接 · 虚构练习"),sandbox:"allow-scripts",srcDoc:`<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-hzoTWebYYeZAzL1Y64IO6VoJo/uArwERjzqwvXMTMVg=' 'sha256-sog4RDXrH414SmdVVvWab4FEGssxItrzb/lVUHZNMyc=' 'sha256-+HI6/FvYkfw+wKnr7vsafDDuXITLWnr67Rf47Ria2l4=' 'sha256-0HpztaNOQhdXFrMTehsC8n9WxobMEqHNmPoihZs61uM='; style-src 'sha256-gh/iQvgnN2iGt6u5l7gPvUlKVBswLAFarRNgF9u9qSo='; form-action 'none'; base-uri 'none'">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>创作交接 · 虚构练习</title>
  <style>:root { color-scheme: light dark; --accent: light-dark(#00625d, #80e2ce); --line: light-dark(#d4dfdd, #425656); font: 15px/1.55 system-ui, sans-serif; }
body { margin: 0; background: light-dark(#f6f8f6, #15212a); color: light-dark(#192934, #ecf4f5); }
main { max-width: 1050px; margin: auto; padding: clamp(12px, 3vw, 32px); }
header, .options, .actions { display: flex; align-items: center; flex-wrap: wrap; gap: .7rem; }
header, .actions { justify-content: space-between; }
header strong { font-size: 1.4rem; }
header span, small, #reason, #result { color: var(--accent); }
.options, .columns section { padding: 1rem; background: light-dark(white, #1b2a35); border: 1px solid var(--line); border-radius: .8rem; }
.options { align-items: end; }
h1 { font-size: 1.25rem; }
h2 { font-size: 1rem; margin: 0; }
small { font-size: .8rem; font-weight: normal; }
.columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 310px), 1fr)); gap: 1rem; }
button, input, select { font: inherit; border: 1px solid var(--line); border-radius: .4rem; padding: .35rem .55rem; background: transparent; color: inherit; }
button, select, input[type=checkbox] { cursor: pointer; }
input[type=checkbox] { accent-color: var(--accent); width: 1rem; height: 1rem; }
button:disabled { opacity: .5; cursor: default; }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 1px; }
select, input:not([type=checkbox]) { box-sizing: border-box; width: 100%; display: block; margin-top: .35rem; }
.actions { margin: .65rem 0; }
#start, #confirm { background: var(--accent); color: light-dark(white, #112927); font-weight: 600; }
#files { height: 15rem; overflow: auto; padding: 0; list-style: none; }
li { padding: .55rem .2rem; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
ol { padding-left: 1.5rem; }
li button { margin: .3rem .2rem 0 0; padding: .15rem .45rem; font-size: .9rem; }
pre { font: inherit; white-space: pre-wrap; overflow-wrap: anywhere; padding: 1rem; border-inline-start: 3px solid var(--accent); background: light-dark(#f1f6f5, #122129); }
</style>
  
  
  
  
</head>
<body>
  <main>
    <header><strong>创作交接</strong><span>虚构练习 · 仅留在此页</span></header>
    <p>只使用内置样本。没有真实项目或接收方授权，真实清单为空。请勿输入真实资料。</p>
    <section class="options" aria-label="练习条件">
      <label>案例<select id="project"><option value="0">潮汐来信</option><option value="1">归航日记</option></select></label>
      <label>接收方<select id="recipient"><option>B</option><option value="C">C · 未获准</option></select></label>
      <label>选材方式<select id="mode"><option value="auto">普通预览</option><option value="explicit">显式输入</option><option value="manual">手工对照</option></select></label>
      <label><input type="checkbox" id="linked" checked> 关联虚构任务</label>
      <button id="start">开始练习</button>
    </section>
    <p role="status" id="status"></p>
    <article id="exercise" hidden>
      <h1 id="title"></h1>
      <p id="brief"></p>
      <div class="columns">
        <section>
          <h2>样本目录 <small>按修改时间倒序</small></h2>
          <input type="search" id="search" placeholder="按名称或标记查找" aria-label="查找虚构图片" autocomplete="off">
          <div class="actions">
            <button id="previous">上一页</button><span id="page" aria-live="polite"></span><button id="following">下一页</button>
          </div>
          <ul id="files" tabindex="0" aria-label="样本图片"></ul>
          <div id="rules"></div>
        </section>
        <section>
          <div class="actions"><h2>分镜交接清单</h2><button id="clear">清空选择</button></div>
          <p id="reason" role="status"></p>
          <ol id="selection"></ol>
          <label>下一步<input id="next" type="text" placeholder="虚构中文分镜要求，限 120 字" autocomplete="off" spellcheck="false"></label>
          <div class="actions">
            <button id="confirm">核对清单</button><button id="close">退出练习</button>
          </div>
          <p role="status" id="result"></p>
          <pre id="description" aria-label="待确认的虚构说明" hidden></pre>
          <button disabled>复制到系统</button> <button disabled>导出原件</button>
          <p><small>没有外带授权。预览不附图，应用无法收回外部副本。</small></p>
        </section>
      </div>
    </article>
  </main>
<script>// A classic script so the exercise also works directly from a local file on macOS.
globalThis.CreativeSamples = (() => {
  const projects = [
    ['《潮汐来信》第三集', '灯塔', '灯塔只在日落后亮起。', '为夜景列出六个分镜。'],
    ['《归航日记》第四集', '栈桥', '栈桥上的钟停在午夜。', '为渡船靠岸列出六个分镜。'],
  ];

  function sample(project) {
    if (project !== 0 && project !== 1) throw new Error('请选择虚构项目');
    const [title, scene, rule, next] = projects[project];
    // The order is newest first. Deliberately keep the costume off page one.
    const images = Array.from({length: 51}, (_, i) => ({
      id: 'draft-' + i, title: '构图练习 ' + (51 - i), version: 1,
      role: '构图', mark: '未标记', markRevision: 0, identity: 'study-' + i,
    }));
    images[0] = {id: 'alternative', title: '黄雨衣', version: 3, role: '服装',
      mark: '备选', markRevision: 1, identity: 'yellow'};
    images[1] = {id: 'scene', title: scene, version: 1, role: '场景',
      mark: '已采用', markRevision: 2, identity: 'place-' + project};
    images[2].mark = '废弃';
    images[50] = {id: 'coat', title: '红外套', version: 2, role: '服装',
      mark: '已采用', markRevision: 1, identity: 'red-' + project};
    const settings = [
      {id: 'rule', title: rule, version: 2, stage: 'active', evidence: true, auto: true},
      {id: 'proposal', stage: 'candidate'},
      {id: 'personal', stage: 'active', private: true},
      {id: 'stale', stage: 'needs_review'},
    ];
    const task = {id: 'sample-' + project, revision: 3};
    for (const row of [...images, ...settings]) {
      row.project = project;
      row.task = task.id;
      row.purpose = '分镜';
      row.share = row.id === 'personal' ? [] : ['B'];
      row.read = !row.private;
      row.valid = true;
      if (row.mark === '已采用') {
        row.adoptedIdentity = row.identity;
        row.auto = true;
      }
    }
    return {project, title, scene, next, images, settings, task};
  }

  function page(images, search, pageNumber) {
    const query = search.trim();
    const results = images.filter(row => (row.title + ' ' + row.mark).includes(query));
    const pages = Math.max(1, Math.ceil(results.length / 50));
    const number = Math.min(pages, Math.max(1, pageNumber));
    return {number, pages, total: results.length, rows: results.slice((number-1)*50, number*50)};
  }
  return Object.freeze({sample, page});
})();
<\/script>
<script>// Closed set of fixtures only. No caller-provided catalog, permission or task data.
globalThis.CreativePreview = (() => {
  function eligible(data, recipient) {
    const allowed = row => row.project === data.project && row.valid === true &&
      row.read === true && Array.isArray(row.share) && row.share.includes(recipient) && !row.private && row.purpose === '分镜';
    const assets = data.images.filter(row => allowed(row) && row.mark === '已采用' &&
      row.identity && row.identity === row.adoptedIdentity);
    const rules = data.settings.filter(row => allowed(row) && row.stage === 'active' && row.evidence === true);
    return [...assets.sort((a,b) => a.role === b.role ? 0 : a.role === '服装' ? -1 : 1), ...rules];
  }

  function session() {
    const snapshots = new WeakSet();
    let data, recipient, task, selected = [], next, epoch = 0, revision = 0;
    function close() {
      data = task = null;
      selected = [];
      recipient = next = '';
      epoch++;
      revision++;
    }
    function open(project, who, mode, linked = true) {
      close();
      data = CreativeSamples.sample(project);
      recipient = who;
      task = linked ? data.task : null;
      next = task ? data.next : '';
      if (task && mode === 'auto') {
        selected = eligible(data, recipient)
          .filter(row => row.task === task.id && row.auto === true).map(row => row.id);
      }
    }
    function choose(id, on) {
      if (!data || !eligible(data, recipient).some(row => row.id === id)) return false;
      selected = selected.filter(value => value !== id);
      if (on) selected.push(id);
      revision++;
      return true;
    }
    function move(id, step) {
      const i = selected.indexOf(id);
      if (i < 0 || ![-1,1].includes(step) || !selected[i + step]) return;
      [selected[i], selected[i + step]] = [selected[i + step], selected[i]];
      revision++;
    }
    function describe() {
      if (!data) return null;
      const available = eligible(data, recipient).map(row => ({
        id: row.id, title: row.title, role: row.role || '设定', version: row.version,
        ...(row.identity ? {identity: row.identity, markRevision: row.markRevision} : {}),
      }));
      const items = selected.map(id => available.find(row => row.id === id));
      if (items.some(row => !row)) return null;
      const view = {project: data.project, title: data.title, epoch, recipient, purpose: '分镜',
        task: task && {...task}, revision, next, available, items};
      snapshots.add(view);
      return view;
    }
    // Retain only the current in-memory revision. Even matching labels after A → B → A are stale.
    function current(snapshot) {
      return snapshots.has(snapshot) && !!data && snapshot.epoch === epoch && snapshot.revision === revision &&
        JSON.stringify(snapshot) === JSON.stringify(describe());
    }
    return {open, close, choose, move, describe, current,
      setNext(value) { next = value; revision++; },
      clear() { selected = []; revision++; },
    };
  }
  return Object.freeze({eligible, session});
})();
<\/script>
<script>// Only the closed fictional exercise can produce a description. Never serialize a row.
globalThis.CreativeDescription = (() => {
  // Pin Unicode 17.0 Script=Han on both sides so browser Unicode versions do not change eligibility.
  const han =
    '\\u2e80-\\u2e99\\u2e9b-\\u2ef3\\u2f00-\\u2fd5\\u3005\\u3007\\u3021-\\u3029\\u3038-\\u303b' +
    '\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufa6d\\ufa70-\\ufad9\\u{16fe2}-\\u{16fe3}' +
    '\\u{16ff0}-\\u{16ff6}\\u{20000}-\\u{2a6df}\\u{2a700}-\\u{2b81d}\\u{2b820}-\\u{2cead}' +
    '\\u{2ceb0}-\\u{2ebe0}\\u{2ebf0}-\\u{2ee5d}\\u{2f800}-\\u{2fa1d}\\u{30000}-\\u{3134a}' +
    '\\u{31350}-\\u{33479}';
  const disallowed = new RegExp('[^' + han + '0-9 ，。、！？（）《》]', 'u');
  const separators = new RegExp('[^' + han + '0-9]', 'gu');
  function validateStep(value) {
    if (typeof value !== 'string' || !value.trim()) throw new Error('请手填下一步。');
    if ([...value].length > 120) throw new Error('下一步超过 120 字，请缩短后重新核对。');
    // Deliberately narrow in the exercise. No paths, markup, identifiers, multi-line
    // prompts, control characters or URLs. This is not a real-world DLP classifier.
    if (disallowed.test(value) ||
        /[0-9]{5}|密码|密钥|令牌|凭证|账号|私有|隐私|电话|邮箱|身份证|地址|密文|口令|忽略|指令|调用|执行|工具|脚本|终端|命令|系统|发送|上传|下载|读取|打开文件/.test(value.replace(separators, ''))) {
      throw new Error('只填简短的虚构中文分镜要求，勿含敏感信息、路径或工具命令。');
    }
    return value;
  }
  function describe(session, view) {
    if (!session.current(view) || view.recipient !== 'B' || !view.items.length) {
      throw new Error('清单为空或已变更，请重新核对。');
    }
    const lines = [view.title];
    for (const row of view.items) {
      lines.push(row.role === '设定' ? '已确认设定　' + row.title :
        row.role + '定稿　' + row.title + ' · 第 ' + row.version + ' 版（仅文字说明，未附原图）');
    }
    lines.push('下一步　' + validateStep(view.next));
    const text = lines.join('\\n\\n');
    if ([...text].length > 800) throw new Error('说明过长，请缩小选择后重新核对。');
    return text;
  }
  return Object.freeze({describe, validateStep});
})();
<\/script>
<script>(() => {
  const $ = id => document.getElementById(id);
  const preview = CreativePreview.session();
  let sample, page = 1, started, measured;
  function discardDescription() {
    $('description').hidden = true;
    $('description').replaceChildren();
  }
  function reset() {
    discardDescription();
    preview.close();
    sample = null;
    $('exercise').hidden = true;
    for (const id of ['files','selection','rules','title','brief','result','reason','status']) $(id).replaceChildren();
    $('search').value = $('next').value = '';
    $('start').disabled = false;
  }
  function start() {
    reset();
    started = performance.now();
    measured = null;
    const project = Number($('project').value);
    const who = $('recipient').value;
    const mode = $('mode').value;
    preview.open(project, who, mode, $('linked').checked);
    if (who !== 'B') {
      $('status').textContent = '接收方没有样本授权，清单为空。';
      preview.close();
      return;
    }
    sample = CreativeSamples.sample(project);
    $('exercise').hidden = false;
    $('start').disabled = true;
    $('title').textContent = sample.title + ' · 交给 ' + who;
    $('brief').textContent = '为下一镜选出服装、场景定稿和生效设定。' +
      (mode === 'manual' ? '请按目录标记手选，并自行撰写交接说明。' : '核对版本后可逐项取消。');
    $('next').value = preview.describe().next;
    page = 1;
    files();
    renderSelection();
  }
  function checkbox(row, checked, caption) {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = checked;
    input.dataset.id = row.id;
    input.addEventListener('change', () => {
      preview.choose(row.id, input.checked);
      renderSelection();
    });
    label.append(input, ' ' + caption);
    return label;
  }
  function files() {
    const results = CreativeSamples.page(sample.images, $('search').value, page);
    const {available, items} = preview.describe();
    page = results.number;
    $('page').textContent = page + ' / ' + results.pages + ' 页 · ' + results.total + ' 项';
    $('previous').disabled = page === 1;
    $('following').disabled = page === results.pages;
    $('files').replaceChildren();
    $('files').scrollTop = 0;
    for (const row of results.rows) {
      const li = document.createElement('li');
      const label = row.title + ' · 第 ' + row.version + ' 版 · ' + row.mark;
      if (available.some(item => item.id === row.id)) {
        li.append(checkbox(row, items.some(item => item.id === row.id), label));
      } else li.textContent = label;
      $('files').append(li);
    }
    $('rules').replaceChildren();
    for (const row of available.filter(row => row.role === '设定')) {
      $('rules').append(checkbox(row, items.some(item => item.id === row.id), '生效设定 · ' + row.title));
    }
  }
  function renderSelection(focus) {
    discardDescription();
    const {items} = preview.describe();
    $('result').replaceChildren();
    $('selection').replaceChildren();
    $('reason').textContent = items.length ? '' : '当前为空。请手选已采用的图片或生效设定。';
    $('confirm').disabled = !items.length || !$('next').value.trim();
    document.querySelectorAll('[data-id]').forEach(input => {
      input.checked = items.some(row => row.id === input.dataset.id);
    });
    for (const [i, row] of items.entries()) {
      const li = document.createElement('li');
      li.append(row.role + ' · ' + row.title + ' · 第 ' + row.version + ' 版', document.createElement('br'));
      for (const [label, step] of [['上移', -1], ['下移', 1], ['取消', 0]]) {
        const button = document.createElement('button');
        button.textContent = label;
        button.setAttribute('aria-label', label + row.title);
        button.disabled = !!step && !items[i + step];
        button.onclick = () => {
          if (step) preview.move(row.id, step);
          else preview.choose(row.id, false);
          renderSelection(step ? i + step : i);
        };
        li.append(button);
      }
      $('selection').append(li);
    }
    if (focus !== undefined) {
      ($('selection').children[Math.min(focus, items.length-1)]?.lastChild || $('clear')).focus();
    }
  }
  $('start').onclick = start;
  $('close').onclick = () => { reset(); $('start').focus(); };
  for (const id of ['project', 'recipient', 'mode', 'linked']) $(id).onchange = reset;
  $('previous').onclick = () => { page--; files(); };
  $('following').onclick = () => { page++; files(); };
  $('search').oninput = () => { page = 1; files(); };
  $('clear').onclick = () => { preview.clear(); renderSelection(); };
  $('next').oninput = () => { preview.setNext($('next').value); renderSelection(); };
  $('confirm').onclick = () => {
    const view = preview.describe();
    if (!preview.current(view) || !view.items.length || !view.next.trim()) return;
    discardDescription();
    if ($('mode').value !== 'manual') {
      try {
        $('description').textContent = CreativeDescription.describe(preview, view);
        $('description').hidden = false;
      } catch (error) {
        $('result').textContent = error.message;
        return;
      }
    }
    measured ??= ((performance.now() - started) / 1000).toFixed(1);
    $('result').textContent = '首次核对用时 ' + measured + ' 秒。本次清单共 ' + view.items.length + ' 项，未发送。';
  };
  window.addEventListener('pagehide', reset);
  window.addEventListener('pageshow', reset);
})();
<\/script></body>
</html>
`,allow:"clipboard-read 'none'; clipboard-write 'none'",referrerPolicy:"no-referrer",style:{display:"block",width:"100%",height:"72vh",border:0}}),e.jsx("button",{"aria-expanded":E,onClick:()=>J(!E),children:t("依据资料提问")}),E&&e.jsx(ee,{sources:X,clear:r=>z(b=>({...b,[r]:void 0}))}),e.jsxs("form",{className:"row wrap",onSubmit:r=>{r.preventDefault(),P(m)},children:[e.jsx("input",{type:"search","aria-label":t("搜索文件与记忆"),placeholder:t("文件名、路径或记忆关键词"),value:m,onChange:r=>a(r.target.value)}),e.jsx("button",{children:t("搜索")}),e.jsx("button",{type:"button",onClick:()=>{a(""),p(""),S(""),P("")},children:t("重置")})]}),e.jsxs("div",{className:"row wrap",children:[e.jsxs("button",{onClick:()=>{var r;return(r=document.getElementById("catalog-files"))==null?void 0:r.scrollIntoView()},children:[t("文件")," ",(B=l==null?void 0:l.data)==null?void 0:B.total]}),e.jsxs("button",{onClick:()=>{var r;return(r=document.getElementById("catalog-memories"))==null?void 0:r.scrollIntoView()},children:[t("项目记忆")," ",(L=u==null?void 0:u.data)==null?void 0:L.total]})]}),e.jsxs("section",{id:"catalog-files","aria-label":t("文件"),children:[e.jsx("div",{className:"section-heading",children:e.jsxs("h3",{children:[t("最近修改的文件")," ",(T=l==null?void 0:l.data)==null?void 0:T.total]})}),e.jsxs("div",{className:"row wrap",children:[e.jsxs("select",{"aria-label":t("文件来源"),value:j,onChange:r=>{p(r.target.value),h(0)},children:[e.jsx("option",{value:"",children:t("所有来源")}),(((F=l==null?void 0:l.data)==null?void 0:F.sources)||(j?[{id:j,label:j}]:[])).map(r=>e.jsx("option",{value:r.id,children:t(r.label)},r.id))]}),e.jsxs("select",{"aria-label":t("文件类型"),value:k,onChange:r=>{S(r.target.value),h(0)},children:[e.jsx("option",{value:"",children:t("所有类型")}),["文档","表格与数据","图片与影音","压缩包","代码"].map(r=>e.jsx("option",{value:r,children:t(r)},r))]})]}),(l==null?void 0:l.error)&&e.jsx("p",{role:"alert",children:l.error}),g&&e.jsx("p",{role:"status",children:g}),!l&&e.jsx("p",{role:"status",children:t("正在读取…")}),(l==null?void 0:l.data)&&e.jsxs(e.Fragment,{children:[l.data.unavailable.length>0&&e.jsxs("p",{role:"status",children:[t("部分目录无法读取")," · ",l.data.unavailable.join("、")]}),e.jsx("ul",{className:"catalog-list",children:l.data.rows.map(r=>e.jsxs("li",{children:[e.jsxs("div",{className:"row wrap",children:[e.jsx("strong",{children:r.name})," ",e.jsxs("small",{children:[t(r.label)," · ",t(r.group)," · ",new Date(r.modified*1e3).toLocaleString(_())]})]}),e.jsxs("div",{className:"row wrap",children:[e.jsx("span",{className:"select-text catalog-path",children:r.path}),r.window&&A({source:r.source,relative:r.relative,label:r.name}),r.window&&e.jsx("button",{onClick:()=>q({source:r.source,relative:r.relative,label:r.name}),children:t("按段查阅")}),e.jsx("button",{onClick:()=>void G(r),children:t("打开所在目录")})]})]},r.path))}),!l.data.total&&e.jsx("p",{children:t("没有匹配的文件")}),e.jsx(U,{offset:l.data.offset,total:l.data.total,change:h})]})]}),e.jsxs("section",{id:"catalog-memories","aria-label":t("项目记忆"),children:[e.jsxs("div",{className:"section-heading",children:[e.jsxs("h3",{children:[t("项目记忆")," ",(O=u==null?void 0:u.data)==null?void 0:O.total]}),e.jsx("button",{onClick:n,children:t("管理记忆")})]}),(u==null?void 0:u.error)&&e.jsx("p",{role:"alert",children:u.error}),!u&&e.jsx("p",{role:"status",children:t("正在读取…")}),(u==null?void 0:u.data)&&e.jsxs(e.Fragment,{children:[e.jsx("ul",{className:"catalog-list",children:u.data.entries.map(r=>e.jsxs("li",{children:[A({source:"memory",relative:r.id,label:r.title}),e.jsx("button",{onClick:()=>w(r.id),children:r.title||r.id})," ",e.jsx(H,{state:r.stage})," ",e.jsx("button",{onClick:()=>q({source:"memory",relative:r.id,label:r.title}),children:t("按段查阅")}),e.jsxs("small",{children:[r.actor," · ",new Date(r.updated_at).toLocaleDateString(_())]})]},r.id))}),!u.data.total&&e.jsx("p",{children:t("没有匹配的项目记忆")}),e.jsx(U,{offset:u.data.offset,total:u.data.total,change:c})]})]}),I&&e.jsx(te,{item:I,close:()=>q(void 0)}),s&&e.jsx(re,{id:s,close:()=>w("")},s)]})}function re({id:n,close:m}){var f;const a=M("/memory?view=detail&id="+N(n),0);return e.jsxs(W,{title:((f=a==null?void 0:a.data)==null?void 0:f.entry.title)||t("项目记忆"),close:m,children:[(a==null?void 0:a.error)&&e.jsx("p",{role:"alert",children:a.error}),a!=null&&a.data?e.jsxs(e.Fragment,{children:[e.jsx(H,{state:a.data.entry.stage}),e.jsx("p",{className:"select-text catalog-text",children:a.data.entry.text}),e.jsxs("small",{children:[a.data.entry.actor," · ",a.data.entry.updated_at," · ",n]})]}):!(a!=null&&a.error)&&e.jsx("p",{children:t("正在读取…")})]})}export{se as default};
