(() => {
  "use strict";

  if (window.__workbenchShellLoaded) {
    if (typeof window.workbenchShellRefresh === "function") window.workbenchShellRefresh();
    return;
  }
  window.__workbenchShellLoaded = true;

  const doc = document;
  const state = {
    connected: false,
    info: null,
    summary: null,
    error: null,
  };
  let bridge = null;
  let rawBridge = null;
  let projectGeneration = 0;
  let switchingProject = false;
  const selectedProjects = new Map();
  const foldedProjectGroups = new Set();
  let modelCardLimit = 8;
  let showDisabledModels = false;

  // Guard every callback (including mutations) against an earlier binding.
  function guardedBridge(target) {
    return new Proxy(target, { get(object, name) {
      const value = object[name];
      if (typeof value !== "function") return value;
      return (...args) => {
        if (switchingProject) return;
        const generation = projectGeneration;
        const last = args.length - 1;
        if (typeof args[last] === "function") {
          const callback = args[last];
          args[last] = (...results) => {
            if (!switchingProject && generation === projectGeneration) callback(...results);
          };
        }
        return value.apply(object, args);
      };
    }});
  }

  function renderProjects() {
    const host = byId("projectList");
    if (!host) return;
    host.replaceChildren();
    const groups = new Map();
    selectedProjects.forEach((info, root) => {
      const parent = root.replace(/[\\/]+$/, "").replace(/[\\/][^\\/]+$/, "") || root;
      if (!groups.has(parent)) groups.set(parent, []);
      groups.get(parent).push([info, root]);
    });
    groups.forEach((projects, parent) => {
      const folder = doc.createElement("button");
      folder.type = "button";
      folder.className = "side-root shell-project-folder";
      folder.textContent = (foldedProjectGroups.has(parent) ? "▸ " : "▾ ") +
        (parent.split(/[\\/]/).filter(Boolean).pop() || parent) + " (" + projects.length + ")";
      folder.title = parent;
      folder.addEventListener("click", () => {
        if (foldedProjectGroups.has(parent)) foldedProjectGroups.delete(parent);
        else foldedProjectGroups.add(parent);
        renderProjects();
      });
      host.appendChild(folder);
      if (foldedProjectGroups.has(parent)) return;
      projects.forEach(([info, root]) => {
        const button = doc.createElement("button");
        button.type = "button";
        button.className = "side-root shell-project-child" + (state.info && state.info.project_root === root ? " on" : "");
        button.textContent = info.project;
        button.title = root;
        button.disabled = switchingProject;
        button.addEventListener("click", () => switchProject(root));
        host.appendChild(button);
      });
    });
  }

  function switchProject(root = "") {
    if (!state.connected || switchingProject) return;
    switchingProject = true;
    ++projectGeneration;
    renderProjects();
    setNote("正在选择并绑定项目目录…", false);
    rawBridge.selectProject(root, (raw) => {
      switchingProject = false;
      let result;
      try { result = JSON.parse(raw); }
      catch (_) { result = { ok: false, error: "项目切换返回格式异常" }; }
      if (result.ok) {
        state.summary = null;
        state.snapshot = null;
        applyInfo(result.info);
        ++fileRequest; ++treeRequest; ++memoryRequest;
        liveFile = null; liveTree = [];
        ["taskListHost", "stageDetailHost", "shellModelMatrix", "terminalLog", "hourList"].forEach((id) => {
          const node = byId(id); if (node) node.replaceChildren();
        });
        doc.querySelectorAll("#calGrid .cell-total").forEach((node) => { node.textContent = "—"; });
        doc.querySelectorAll("#calGrid .cell").forEach((node) => { node.style.background = ""; });
        ["shellMetricTasks", "shellMetricMemory", "shellMetricUsage", "shellMetricModel"].forEach((id) => setText(id, "读取中…"));
        setText("chartDateTitle", "当前项目用量");
        const composer = doc.querySelector("#page-tasks .composer-card");
        if (composer) composer.replaceChildren();
        setText("modelPlanStatus", "正在读取当前项目模型…");
      }
      renderProjects();
      refreshSummary();
      if (!result.ok && !result.cancelled) setNote(result.error || "项目切换失败", true);
    });
  }

  function installProjectSelection() {
    window.renderProjectList = renderProjects;
    renderProjects();
    const old = byId("mountProjectBtn");
    if (old) {
      const button = old.cloneNode(true);
      old.replaceWith(button);
      button.textContent = "选择已有项目目录";
      button.addEventListener("click", () => switchProject());
    }
  }

  const STATE_LABELS = {
    queued: "待领取",
    running: "执行中",
    submitted: "已提交",
    accepted: "已验收",
    rejected: "已退回",
    failed: "失败",
    canceled: "已取消",
    cancelled: "已取消",
    waiting: "等待",
    ready: "就绪",
    pending_recovery: "待恢复",
    in_flight: "执行中",
  };

  function byId(id) {
    return doc.getElementById(id);
  }

  function setText(id, text) {
    const node = byId(id);
    if (node) node.textContent = text;
  }

  function formatNumber(value) {
    return typeof value === "number" && isFinite(value)
      ? value.toLocaleString("zh-CN")
      : "—";
  }

  function shortTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function setNote(text, isError) {
    const bar = byId("shellLivebar");
    if (bar) bar.classList.toggle("is-error", !!isError);
    setText("shellLiveNote", text);
  }

  function setMetric(id, label, value, title, isOff) {
    const node = byId(id);
    if (!node) return;
    node.textContent = "";
    node.append(label + " ");
    const strong = doc.createElement("b");
    strong.textContent = value;
    node.append(strong);
    node.title = title || "";
    node.classList.toggle("is-off", !!isOff);
  }

  function ensureLivebar() {
    let bar = byId("shellLivebar");
    if (bar) return bar;
    const main = doc.querySelector("main.main");
    const topbar = doc.querySelector("header.topbar");
    if (!main || !topbar) return null;

    bar = doc.createElement("div");
    bar.id = "shellLivebar";
    bar.className = "shell-livebar";
    bar.setAttribute("role", "status");
    bar.setAttribute("aria-live", "polite");
    bar.innerHTML = [
      '<div class="shell-live-project">',
      '<span class="shell-live-dot" aria-hidden="true"></span>',
      '<span class="shell-live-label">当前项目</span>',
      '<strong id="shellProjectName">读取中…</strong>',
      '<span class="shell-demo-badge" id="shellModeBadge" title="已接入本地真实模型门禁、单次运行与协作阶段">实时桥接 · 门禁受控</span>',
      "</div>",
      '<div class="shell-live-metrics">',
      '<span class="shell-metric" id="shellMetricTasks">任务 <b>…</b></span>',
      '<span class="shell-metric" id="shellMetricMemory">记忆 <b>…</b></span>',
      '<span class="shell-metric" id="shellMetricUsage">用量 <b>…</b></span>',
      '<span class="shell-metric" id="shellMetricModel">可用模型 <b>…</b></span>',
      "</div>",
      '<div class="shell-live-actions">',
      '<button type="button" class="shell-btn" id="shellRefreshBtn">刷新状态</button>',
      '<button type="button" class="shell-btn" id="shellOpenNativeBtn">打开原生工作台</button>',
      "</div>",
      '<div class="shell-live-note" id="shellLiveNote">正在连接本地桥接…</div>',
    ].join("");
    topbar.insertAdjacentElement("afterend", bar);

    byId("shellRefreshBtn").addEventListener("click", refreshSummary);
    byId("shellOpenNativeBtn").addEventListener("click", openNativeWorkbench);
    return bar;
  }

  function ensureNativeEntry() {
    const btn = byId("shellOpenNativeBtn");
    if (btn) btn.disabled = !state.connected;
  }

  function markDemoSurfaces() {
    const proto = doc.querySelector(".proto-badge");
    if (proto) proto.textContent = "v5 · 实机";

    const workspace = doc.querySelector(".workspace-status span:last-child");
    if (workspace) workspace.textContent = "WebShell · 已连接项目桥接";
  }

  let fileRequest = 0;
  let treeRequest = 0;
  let memoryRequest = 0;
  let liveFile = null;
  let liveTree = [];
  let fileTab = "diff";
  let selectedFilePath = "";
  const foldedFolders = new Set();

  function readPage(method, args, done) {
    if (!state.connected || !bridge || typeof bridge[method] !== "function") {
      done({ ok: false, error: "项目桥接未连接，请连接后刷新。" });
      return;
    }
    try {
      bridge[method](...args, (raw) => {
        let result;
        try { result = JSON.parse(raw); }
        catch (_) { result = { ok: false, error: "后端返回格式异常，请重试。" }; }
        done(result || { ok: false, error: "后端未返回数据。" });
      });
    } catch (_) {
      done({ ok: false, error: "读取请求失败，请重试。" });
    }
  }

  function renderLiveFile() {
    const host = byId("shellFileContent");
    host.replaceChildren();
    const content = liveFile ? (fileTab === "src" ? liveFile.content :
      (liveFile.diff || "无可用 Diff（未修改或当前目录没有 Git 差异）。")) : "请选择文件。";
    if (fileTab !== "diff" || !liveFile || !liveFile.diff) {
      host.textContent = content;
      return;
    }
    content.split("\n").forEach((line) => {
      const row = doc.createElement("span");
      row.className = "shell-diff-line" + (line.startsWith("+") && !line.startsWith("+++") ? " added" :
        line.startsWith("-") && !line.startsWith("---") ? " removed" :
        line.startsWith("@@") ? " hunk" : "");
      row.textContent = line;
      host.appendChild(row);
    });
  }

  function renderLiveTree() {
    const host = byId("shellFileTree");
    host.replaceChildren();
    const changed = byId("shellOnlyChanged").checked;
    let foldedDepth = -1;
    liveTree.forEach((entry) => {
      if (foldedDepth >= 0 && entry.depth > foldedDepth) return;
      foldedDepth = -1;
      if (entry.kind === "directory" && foldedFolders.has(entry.path)) foldedDepth = entry.depth;
      if (changed && !entry.status && entry.kind === "file") return;
      const row = doc.createElement("button");
      row.className = entry.kind === "file" ? "btn sm" : "btn sm shell-folder";
      row.style.cssText = "display:block;margin:4px 0;text-align:left;overflow-wrap:anywhere";
      row.style.marginLeft = (entry.depth * 12) + "px";
      row.textContent = (entry.kind === "directory" ? (foldedFolders.has(entry.path) ? "▸ " : "▾ ") : "") + entry.name +
        (entry.status ? " · " + entry.status : "");
      row.title = entry.path;
      row.type = "button";
      if (entry.kind === "file") {
        row.addEventListener("click", () => {
          const request = ++fileRequest;
          liveFile = null;
          selectedFilePath = entry.path;
          setText("shellFileTitle", entry.path);
          setText("shellFileContent", "正在读取文件…");
          setText("shellFileStatus", "");
          readPage("workspaceFile", [entry.path], (result) => {
            if (request !== fileRequest) return;
            if (!result.ok) {
              setText("shellFileContent", result.error || "文件读取失败。");
              return;
            }
            liveFile = result;
            setText("shellFileStatus", result.status + " · " + result.size + " bytes · " +
              result.tracking_mode + (result.truncated ? " · 预览已截断" : ""));
            renderLiveFile();
          });
        });
      } else {
        row.addEventListener("click", () => {
          if (foldedFolders.has(entry.path)) foldedFolders.delete(entry.path);
          else foldedFolders.add(entry.path);
          renderLiveTree();
        });
      }
      host.appendChild(row);
    });
    if (!host.childElementCount) host.textContent = changed ? "当前返回范围内没有改动文件。" : "没有可预览文件。";
  }

  function refreshFiles() {
    const request = ++treeRequest;
    ++fileRequest;
    liveFile = null;
    liveTree = [];
    selectedFilePath = "";
    setText("shellFileTitle", "文件");
    setText("shellFileStatus", "");
    renderLiveFile();
    setText("shellFilesStatus", "正在读取当前项目目录…");
    renderLiveTree();
    readPage("workspaceTree", [], (result) => {
      if (request !== treeRequest) return;
      if (!result.ok) {
        setText("shellFilesStatus", result.error || "目录读取失败。");
        return;
      }
      liveTree = result.entries || [];
      setText("shellFilesStatus", "当前绑定项目 · " + result.tracking_mode +
        " · 深度上限 4 / 条目上限 500" + (result.truncated ? " · 结果已截断" : ""));
      renderLiveTree();
    });
  }

  function refreshMemory() {
    const request = ++memoryRequest;
    setText("shellMemoryStatus", "正在读取当前项目记忆…");
    setText("shellMemoryCounts", "");
    byId("shellMemoryEntries").replaceChildren();
    readPage("memoryPage", [byId("shellMemoryStage").value, byId("shellMemorySearch").value], (result) => {
      if (request !== memoryRequest) return;
      if (!result.ok) {
        setText("shellMemoryStatus", result.error || "记忆读取失败。");
        return;
      }
      setText("shellMemoryStatus", "匹配 " + result.total + " 条 · 最多显示 100 条，每条摘要最多 500 字符" +
        (result.truncated ? " · 结果已截断，请缩小搜索范围" : ""));
      setText("shellMemoryCounts", Object.entries(result.counts || {}).map(([key, value]) => key + ": " + value).join(" · "));
      const host = byId("shellMemoryEntries");
      (result.entries || []).forEach((entry) => {
        const card = doc.createElement("div");
        card.className = "card";
        const title = doc.createElement("strong");
        title.textContent = entry.title || entry.entry_id;
        const meta = doc.createElement("p");
        meta.className = "tiny";
        meta.textContent = [entry.stage, entry.kind, entry.actor, entry.updated_at, entry.pinned ? "已固定" : ""].filter(Boolean).join(" · ");
        const preview = doc.createElement("pre");
        preview.className = "code-pre";
        preview.textContent = entry.preview;
        card.append(title, meta, preview);
        host.appendChild(card);
      });
      if (!host.childElementCount) host.textContent = "当前项目没有符合条件的记忆。";
    });
  }

  function installLiveReadPages() {
    // Keep prototype DOM anchors for its global navigation/keyboard handlers,
    // but retire demo renderers and controls on these two pages.
    ["renderFileTree", "renderFileViewer", "renderFigmaCanvas", "renderMemEntries",
      "updateMemPoolCounts", "syncMemoryRootWithProject"].forEach((name) => { window[name] = () => {}; });
    window.memoryView = "list";
    window.selectedNodeId = null;
    window.selectedEdgeId = null;
    ["files", "memory"].forEach((name) => {
      const page = byId("page-" + name);
      Array.from(page.children).forEach((child) => {
        child.style.setProperty("display", "none", "important");
        child.inert = true;
      });
      const live = doc.createElement("div");
      live.id = "shellLive" + name;
      page.appendChild(live);
    });
    byId("shellLivefiles").innerHTML =
      '<div class="row"><button class="btn sm" id="shellFilesRefresh">刷新目录</button>' +
      '<label><input type="checkbox" id="shellOnlyChanged">仅看改动</label>' +
      '<button class="btn sm shell-native-write">在原生工作台管理文件与规则</button></div>' +
      '<p id="shellFilesStatus" role="status"></p><div class="files-split">' +
      '<div class="card files-tree-card" id="shellFileTree"></div><div class="card file-viewer-card">' +
      '<strong id="shellFileTitle">文件</strong><p class="tiny" id="shellFileStatus"></p>' +
      '<div class="row"><button class="btn sm" id="shellShowDiff">差异 Diff</button>' +
      '<button class="btn sm" id="shellShowSource">只读源码</button></div>' +
      '<pre class="code-pre shell-diff" id="shellFileContent" role="status">请选择文件。</pre>' +
      '<div class="row"><input class="text-in" id="shellFileFeedback" maxlength="1000" style="flex:1;min-width:180px" placeholder="对此文件的反馈或审查要求">' +
      '<button class="btn sm" id="shellFileToTask">带上下文去任务</button></div>' +
      '<p class="tiny" id="shellFileFeedbackStatus"></p></div></div>';
    byId("shellLivememory").innerHTML =
      '<div class="row"><select class="select" id="shellMemoryStage"><option value="">全部状态</option>' +
      '<option value="active">有效</option><option value="captured">已采集</option><option value="candidate">候选</option>' +
      '<option value="needs_review">待复核</option><option value="discarded">回收区</option>' +
      '<option value="rejected">已拒绝</option><option value="superseded">已替代</option></select>' +
      '<input class="text-in" id="shellMemorySearch" maxlength="200" placeholder="搜索当前项目记忆…">' +
      '<button class="btn sm" id="shellMemoryRefresh">刷新 / 重试</button>' +
      '<button class="btn sm shell-native-write">在原生工作台编辑、导入或重建</button></div>' +
      '<p id="shellMemoryStatus" role="status"></p><p class="tiny" id="shellMemoryCounts"></p>' +
      '<div id="shellMemoryEntries"></div>';
    byId("shellFilesRefresh").addEventListener("click", refreshFiles);
    byId("shellOnlyChanged").addEventListener("change", renderLiveTree);
    byId("shellShowDiff").addEventListener("click", () => { fileTab = "diff"; renderLiveFile(); });
    byId("shellShowSource").addEventListener("click", () => { fileTab = "src"; renderLiveFile(); });
    byId("shellFileToTask").addEventListener("click", () => {
      const note = byId("shellFileFeedback").value.trim();
      const prompt = byId("shellDispatchPrompt");
      if (!liveFile || !selectedFilePath || !note) {
        setText("shellFileFeedbackStatus", "先选择文件并填写反馈。");
        return;
      }
      if (!prompt) {
        setText("shellFileFeedbackStatus", "任务页尚未就绪，请刷新后重试。");
        return;
      }
      const selected = window.getSelection ? window.getSelection() : null;
      const viewer = byId("shellFileContent");
      const selection = selected && viewer.contains(selected.anchorNode) && viewer.contains(selected.focusNode)
        ? String(selected).slice(0, 2000).trim() : "";
      const context = ["请审查当前项目文件：" + selectedFilePath, "反馈：" + note,
        selection ? "选中内容：\n" + selection : "", "请给出问题、依据和建议；不要自动判定验收通过。"].filter(Boolean).join("\n\n");
      prompt.value = context;
      doc.querySelector('.navbtn[data-page="tasks"]').click();
      prompt.focus();
      setText("shellFileFeedbackStatus", "已写入当前项目任务草稿，尚未派发。");
    });
    byId("shellMemoryRefresh").addEventListener("click", refreshMemory);
    byId("shellMemoryStage").addEventListener("change", refreshMemory);
    let searchTimer;
    byId("shellMemorySearch").addEventListener("input", () => {
      ++memoryRequest;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(refreshMemory, 300);
    });
    doc.querySelectorAll(".shell-native-write").forEach((button) => button.addEventListener("click", openNativeWorkbench));
    setText("shellFilesStatus", "等待项目桥接连接…");
    setText("shellMemoryStatus", "等待项目桥接连接…");
  }

  function applyInfo(info) {
    state.info = info;
    if (info && info.project_root) selectedProjects.set(info.project_root, info);
    renderProjects();
    const project = info && info.project ? String(info.project) : "未命名项目";
    setText("shellProjectName", project);
    doc.title = project + " · 原型 v5";

    const badge = byId("activeProjBadge");
    if (badge) {
      badge.textContent = "📁 " + project;
      badge.title = info.project_root || "当前绑定项目";
    }
  }

  function taskStateText(states) {
    if (!states || typeof states !== "object") return "";
    return Object.keys(states)
      .sort()
      .map((key) => (STATE_LABELS[key] || key) + " " + formatNumber(states[key]))
      .join(" · ");
  }

  function applySummary(summary) {
    state.summary = summary;
    const tasks = summary.tasks || {};
    const memory = summary.memory || {};
    const usage = summary.usage || {};

    const states = taskStateText(tasks.states);
    setMetric(
      "shellMetricTasks",
      "任务",
      tasks.available ? formatNumber(tasks.total) : "未接入",
      tasks.available
        ? [tasks.note || "项目任务库只读计数", states].filter(Boolean).join("；")
        : tasks.note || "当前项目尚无可用任务摘要",
      !tasks.available
    );

    setMetric(
      "shellMetricMemory",
      "记忆",
      memory.available ? formatNumber(memory.total_blocks) + " 块" : "原生查看",
      memory.note || "上下文档案摘要；请在原生记忆页查看原文。",
      !memory.available
    );

    const usageTitle = usage.available
      ? [usage.note || "项目调用台账只读计数", usage.latest ? "最近 " + shortTime(usage.latest) : ""]
          .filter(Boolean)
          .join("；")
      : usage.note || "当前项目尚无可用用量摘要";
    setMetric(
      "shellMetricUsage",
      "用量",
      usage.available ? formatNumber(usage.calls) + " 条" : "未接入",
      usageTitle,
      !usage.available
    );

    const bits = ["已连接当前项目真实台账"];
    if (summary.generated_at) bits.push("读取于 " + shortTime(summary.generated_at));
    if (summary.warnings && summary.warnings.length) {
      bits.push("提示：" + summary.warnings.join("；"));
    }
    setNote(bits.join(" · "), false);
  }

  const EFFORT_LABELS = {
    low: "低思考 (low)",
    medium: "中思考 (medium)",
    high: "高思考 (high)",
    xhigh: "极高 (xhigh)",
    default: "默认 (default)",
    enabled: "开启 (enabled)",
  };

  function escHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function appendTerminalLog(text, cls) {
    const host = byId("terminalLog");
    if (!host) return;
    const row = doc.createElement("div");
    if (cls) row.className = cls;
    row.textContent = "[" + new Date().toLocaleTimeString("zh-CN", { hour12: false }) + "] " + text;
    host.appendChild(row);
    host.scrollTop = host.scrollHeight;
  }

  function renderModelAvailabilityMatrix(snap) {
    const models = snap.models || [];
    const usable = models.filter((m) => m.dispatch_allowed && m.host_installed);
    const enabledCount = models.filter((m) => m.enabled).length;

    setMetric(
      "shellMetricModel",
      "可用模型",
      usable.length + "/" + models.length,
      "本机已安装且允许派发：" + (usable.map((m) => m.host + "/" + m.model).join("、") || "无"),
      usable.length === 0
    );

    const poolPage = byId("page-pool");
    if (!poolPage) return;
    let matrix = byId("shellModelMatrix");
    if (!matrix) {
      matrix = doc.createElement("div");
      matrix.id = "shellModelMatrix";
      matrix.className = "card";
      matrix.style.marginBottom = "12px";
      poolPage.insertBefore(matrix, poolPage.firstChild);
    }

    const visible = models.filter((m) => m.enabled || showDisabledModels).slice(0, modelCardLimit);
    const rowsHtml = visible.map((m) => {
      const ok = m.dispatch_allowed && m.host_installed;
      const badgeCls = ok ? "g" : (m.enabled ? "a" : "n");
      const badgeTxt = ok ? "允许派发" : (!m.enabled ? "已禁用" : "宿主未就绪");
      const effortsHtml = (m.efforts || []).map((ef) => {
        const label = EFFORT_LABELS[ef] || ef;
        return '<option value="' + escHtml(ef) + '"' + (ef === m.default_effort ? ' selected' : '') + '>' + escHtml(label) + '</option>';
      }).join(" ");
      return (
        '<article class="shell-model-card">' +
        '<div class="shell-model-card-top"><b>' + escHtml(m.host_label || m.host) + '</b><span class="tag ' + badgeCls + '">' + badgeTxt + '</span></div>' +
        '<code class="mono shell-model-name">' + escHtml(m.model) + '</code>' +
        '<p class="tiny shell-model-reason">' + escHtml(ok ? (m.host === "opencode" ? "CLI 已找到；推理结果与 Google 项目额度另行核验" : "已通过项目派发门禁") : m.reason) + '</p>' +
        '<div class="shell-model-card-actions"><select class="select shell-model-effort" aria-label="思考档次">' + effortsHtml + '</select>' +
        '<button type="button" class="btn sm shell-pick-model" data-host="' + escHtml(m.host) + '" data-model="' + escHtml(m.model) + '"' + (ok ? '' : ' disabled') + '>去派发</button>' +
        '<button type="button" class="btn sm shell-toggle-model" data-card-id="' + escHtml(m.id) + '" data-enabled="' + String(!!m.enabled) + '">' + (m.enabled ? "禁用" : "启用") + "</button>" +
        '</div></article>'
      );
    }).join("");

    matrix.innerHTML =
      '<div class="row shell-model-toolbar">' +
      '<div><strong style="font-size:13.5px">本机可用模型与思考档次（高中低）</strong> ' +
      '<span class="muted">可派发 ' + usable.length + ' 个 · 已启用卡 ' + enabledCount + ' 个</span></div>' +
      '<div class="row"><button type="button" class="btn sm" id="shellModelLess" title="减少显示">−</button>' +
      '<button type="button" class="btn sm" id="shellModelMore" title="增加显示">＋</button>' +
      '<label class="tiny"><input type="checkbox" id="shellShowDisabled"' + (showDisabledModels ? ' checked' : '') + '> 显示已禁用</label>' +
      '<button type="button" class="btn sm" id="shellAddOpenCode">添加 OpenCode 型号</button></div></div>' +
      '<div id="shellAddPicker"></div>' +
      '<div class="shell-model-grid">' + (rowsHtml || '<div class="muted">没有选用的模型卡。</div>') + '</div>' +
      '<p class="tiny">只展示当前项目选用的型号；新增型号从本机 OpenCode 目录选择。</p>';

    byId("shellModelLess").addEventListener("click", () => { modelCardLimit = Math.max(1, modelCardLimit - 1); renderModelAvailabilityMatrix(snap); });
    byId("shellModelMore").addEventListener("click", () => { modelCardLimit = Math.min(models.length, modelCardLimit + 1); renderModelAvailabilityMatrix(snap); });
    byId("shellShowDisabled").addEventListener("change", (event) => { showDisabledModels = event.target.checked; renderModelAvailabilityMatrix(snap); });
    byId("shellAddOpenCode").addEventListener("click", () => {
      readPage("openCodeCatalog", [], (result) => {
        if (!result.ok) { window.alert(result.error || "目录读取失败"); return; }
        const picker = byId("shellAddPicker");
        picker.replaceChildren();
        const row = doc.createElement("div");
        row.className = "row shell-model-picker";
        const select = doc.createElement("select");
        select.className = "select";
        select.setAttribute("aria-label", "OpenCode 型号目录");
        (result.models || []).forEach((name) => select.add(new Option(name, name)));
        if ((result.models || []).includes("google/gemini-4-hydrogen")) select.value = "google/gemini-4-hydrogen";
        const level = doc.createElement("select");
        level.className = "select";
        ["low", "medium", "high", "xhigh"].forEach((name) => level.add(new Option(EFFORT_LABELS[name] || name, name)));
        level.value = "medium";
        const save = doc.createElement("button");
        save.type = "button"; save.className = "btn sm primary"; save.textContent = "加入选用卡片";
        save.addEventListener("click", () => bridge.addOpenCodeCard(select.value, level.value, (raw) => {
          const saved = JSON.parse(raw);
          if (saved.ok) { modelCardLimit = Math.max(modelCardLimit, enabledCount + 1); refreshSummary(); }
          else window.alert(saved.error || "添加失败");
        }));
        const cancel = doc.createElement("button");
        cancel.type = "button"; cancel.className = "btn sm"; cancel.textContent = "取消";
        cancel.addEventListener("click", () => picker.replaceChildren());
        row.append(select, level, save, cancel);
        picker.appendChild(row);
      });
    });

    matrix.querySelectorAll(".shell-pick-model").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nav = doc.querySelector('.navbtn[data-page="tasks"]');
        if (nav) nav.click();
        const hostSel = byId("shellDispatchHost");
        const modelSel = byId("shellDispatchModel");
        const effortSel = byId("shellDispatchEffort");
        if (hostSel && modelSel && effortSel) {
          hostSel.value = btn.dataset.host;
          hostSel.dispatchEvent(new Event("change"));
          modelSel.value = btn.dataset.model;
          modelSel.dispatchEvent(new Event("change"));
          effortSel.value = btn.closest(".shell-model-card").querySelector(".shell-model-effort").value;
          const inp = byId("shellDispatchPrompt");
          if (inp) inp.focus();
        }
      });
    });
    matrix.querySelectorAll(".shell-toggle-model").forEach((btn) => {
      btn.addEventListener("click", () => {
        btn.disabled = true;
        bridge.setModelCardEnabled(btn.dataset.cardId, JSON.stringify(btn.dataset.enabled !== "true"), (raw) => {
          let result;
          try { result = JSON.parse(raw); }
          catch (_) { result = { ok: false, error: "更新模型卡失败" }; }
          if (result.ok) refreshSummary();
          else {
            btn.disabled = false;
            window.alert(result.error || "更新模型卡失败");
          }
        });
      });
    });

    const badge = byId("poolLiveBadge");
    if (badge) badge.textContent = usable.length + " 可用";
  }

  function renderRealTasksAndDispatch(snap) {
    const models = snap.models || [];
    const usable = models.filter((m) => m.dispatch_allowed && m.host_installed);
    const singleTasks = snap.single_tasks || [];
    const stageGoals = snap.stage_goals || [];

    const navCount = byId("taskNavCount");
    if (navCount) navCount.textContent = String(stageGoals.length + singleTasks.length);

    const listHost = byId("taskListHost");
    const detailHost = byId("stageDetailHost");
    if (listHost && detailHost) {
      const itemsHtml = [];
      stageGoals.forEach((g) => {
        itemsHtml.push(
          '<div class="task-row shell-goal-row" data-gid="' + escHtml(g.goal_id) + '">' +
          '<div class="task-row-top"><b>' + escHtml(g.title) + '</b><span class="tag b">' + escHtml(g.status) + "</span></div>" +
          '<div class="tiny">协作目标 · ' + g.stages.length + " 个阶段</div></div>"
        );
      });
      singleTasks.forEach((t) => {
        const cls = t.state === "accepted" ? "g" : (t.state === "review" ? "a" : "n");
        itemsHtml.push(
          '<div class="task-row">' +
          '<div class="task-row-top"><b class="mono" style="font-size:11.5px">' + escHtml(t.task_id.slice(0, 12)) + '</b><span class="tag ' + cls + '">' + escHtml(t.state) + "</span></div>" +
          '<div>' + escHtml(t.title || "") + "</div></div>"
        );
      });
      listHost.innerHTML = itemsHtml.join("") || '<div class="muted">暂无真实任务记录。</div>';

      const renderGoalDetail = (g) => {
        if (!g) {
          detailHost.innerHTML = '<h2>协作阶段与运行输出</h2><p class="muted">在下方派发一次「单次运行」或「协作阶段」任务，此处将实时显示结果。</p><pre class="code-pre" id="shellDispatchOutput" style="margin-top:8px">等待派发…</pre>';
          return;
        }
        const stagesHtml = g.stages.map((s) => {
          const btns = [];
          if (s.state === "ready" || s.state === "failed") {
            btns.push('<button type="button" class="btn sm primary shell-run-stage" data-gid="' + escHtml(g.goal_id) + '" data-sid="' + escHtml(s.stage_id) + '">' + (s.executor === "gemini-desktop" ? "复制阶段提示并打开 Gemini" : "运行此阶段") + '</button>');
          }
          if (s.executor === "gemini-desktop" && s.state === "in_flight") {
            btns.push('<textarea class="text-in shell-desktop-response" rows="8" placeholder="粘贴 Gemini 的完整回复；提交后等待人工验收"></textarea>');
            btns.push('<button type="button" class="btn sm primary shell-submit-desktop" data-gid="' + escHtml(g.goal_id) + '" data-sid="' + escHtml(s.stage_id) + '" data-dispatch="' + escHtml(s.active_dispatch_id) + '">提交桌面回复（用量未知）</button>');
          }
          if (s.state === "submitted") {
            btns.push('<button type="button" class="btn sm primary shell-accept-stage" data-gid="' + escHtml(g.goal_id) + '" data-sid="' + escHtml(s.stage_id) + '">验收通过</button>');
            btns.push('<button type="button" class="btn sm shell-reject-stage" data-gid="' + escHtml(g.goal_id) + '" data-sid="' + escHtml(s.stage_id) + '">退回</button>');
          }
          return (
            '<div class="stage-step">' +
            '<div class="row" style="justify-content:space-between"><b>' + escHtml(s.title) + '</b><span class="tag b">' + escHtml(s.state) + "</span></div>" +
            '<div class="tiny" style="margin-top:4px">' + escHtml(s.executor + " / " + s.model + " (" + s.effort + ")") + (s.handoff_sha256 ? " · sha=" + escHtml(s.handoff_sha256.slice(0, 12)) : "") + "</div>" +
            (s.output ? '<pre class="code-pre" style="margin-top:6px;max-height:140px">' + escHtml(s.output) + "</pre>" : "") +
            (s.error ? '<div class="t-err" style="margin-top:4px;font-size:12px">' + escHtml(s.error) + "</div>" : "") +
            (btns.length ? '<div class="row" style="margin-top:6px">' + btns.join("") + "</div>" : "") +
            "</div>"
          );
        }).join("");
        detailHost.innerHTML = '<h2>' + escHtml(g.title) + '</h2>' + stagesHtml + '<pre class="code-pre" id="shellDispatchOutput" style="margin-top:8px">准备就绪</pre>';

        detailHost.querySelectorAll(".shell-run-stage").forEach((b) => {
          b.addEventListener("click", () => {
            bridge.runStage(b.dataset.gid, b.dataset.sid, (raw) => {
              const r = JSON.parse(raw);
              const out = byId("shellDispatchOutput");
              if (!r.accepted) {
                if (out) out.textContent = "派发拦截：" + (r.error || "");
                return;
              }
              if (r.manual) {
                refreshSummary();
                window.alert(r.message);
                return;
              }
              if (out) out.textContent = "阶段运行中，请稍候…";
              appendTerminalLog("[web-stage] 开始运行 " + b.dataset.gid + "/" + b.dataset.sid, "t-ok");
            });
          });
        });
        detailHost.querySelectorAll(".shell-submit-desktop").forEach((button) => {
          button.addEventListener("click", () => {
            const response = button.closest(".stage-step").querySelector(".shell-desktop-response").value;
            button.disabled = true;
            bridge.submitDesktopResponse(button.dataset.gid, button.dataset.sid, button.dataset.dispatch, response, (raw) => {
              const result = JSON.parse(raw);
              if (result.ok) {
                refreshSummary();
                window.alert("桌面回复已提交，等待人工验收；Token 用量未知。");
              } else {
                button.disabled = false;
                window.alert(result.error || "提交失败");
              }
            });
          });
        });
        detailHost.querySelectorAll(".shell-accept-stage").forEach((b) => {
          b.addEventListener("click", () => {
            const path = window.prompt("请输入已核对的项目内产物路径（例如 .workbench/stage-outputs/...）：", ".workbench/stage-outputs/");
            if (!path) return;
            bridge.acceptStage(b.dataset.gid, b.dataset.sid, path, (raw) => {
              const r = JSON.parse(raw);
              appendTerminalLog(r.ok ? "[web-stage] 已验收通过" : "[web-stage] 验收失败：" + r.error, r.ok ? "t-ok" : "t-err");
              refreshSummary();
            });
          });
        });
        detailHost.querySelectorAll(".shell-reject-stage").forEach((b) => {
          b.addEventListener("click", () => {
            const reason = window.prompt("请输入退回原因：", "需要补充修改");
            if (reason == null) return;
            bridge.rejectStage(b.dataset.gid, b.dataset.sid, reason, () => refreshSummary());
          });
        });
      };

      renderGoalDetail(stageGoals[0] || null);
      listHost.querySelectorAll(".shell-goal-row").forEach((row) => {
        row.addEventListener("click", () => {
          const found = stageGoals.find((x) => x.goal_id === row.dataset.gid);
          renderGoalDetail(found);
        });
      });
    }

    const composer = doc.querySelector("#page-tasks .composer-card");
    if (composer && !byId("shellDispatchHost")) {
      composer.innerHTML =
        '<h2>真实任务派发（门禁受控 · 写入本地台账）</h2>' +
        '<div class="row" style="margin-bottom:8px">' +
        '<select class="select" id="shellDispatchMode"><option value="single">单次运行</option><option value="stage">新建协作阶段</option></select>' +
        '<select class="select" id="shellDispatchHost"></select>' +
        '<select class="select" id="shellDispatchModel"></select>' +
        '<select class="select" id="shellDispatchEffort"></select>' +
        '<span class="tiny" id="shellDispatchAvailability"></span>' +
        "</div>" +
        '<div class="row" id="shellStageExtraRow" hidden style="margin-bottom:8px">' +
        '<input class="text-in" id="shellStageTitle" style="flex:1" placeholder="协作目标标题">' +
        '<input class="text-in" id="shellStageArtifact" style="flex:1" placeholder="预期产物相对路径（如 .runtime/tasks/out.md）">' +
        "</div>" +
        '<div class="row">' +
        '<input class="text-in" id="shellDispatchPrompt" style="flex:1;min-width:240px" placeholder="输入真实任务指令（例如：请只回复 OK）">' +
        '<button type="button" class="btn primary" id="shellDispatchBtn">派发执行</button>' +
        "</div>";

      const modeSel = byId("shellDispatchMode");
      const hostSel = byId("shellDispatchHost");
      const modelSel = byId("shellDispatchModel");
      const effortSel = byId("shellDispatchEffort");
      const availLbl = byId("shellDispatchAvailability");

      const syncHosts = () => {
        const list = state.snapshot ? (state.snapshot.models || []) : [];
        const uniqueHosts = Array.from(new Set(list.map((m) => m.host)));
        hostSel.innerHTML = uniqueHosts.map((h) => '<option value="' + escHtml(h) + '">' + escHtml(h) + "</option>").join("");
        if (usable.length) hostSel.value = usable[0].host;
      };
      const syncModelsForHost = () => {
        const list = (state.snapshot ? (state.snapshot.models || []) : []).filter((m) => m.host === hostSel.value);
        modelSel.innerHTML = list.map((m) => {
          const tag = (m.dispatch_allowed && m.host_installed) ? " [可用]" : (m.enabled ? " [宿主未就绪]" : " [已禁用]");
          return '<option value="' + escHtml(m.model) + '">' + escHtml(m.model + tag) + "</option>";
        }).join("");
      };
      const syncEffortsForModel = () => {
        const list = state.snapshot ? (state.snapshot.models || []) : [];
        const m = list.find((x) => x.host === hostSel.value && x.model === modelSel.value);
        if (!m) {
          effortSel.innerHTML = '<option value="medium">中思考 (medium)</option>';
          availLbl.textContent = "";
          return;
        }
        effortSel.innerHTML = (m.efforts || []).map((ef) => '<option value="' + escHtml(ef) + '">' + escHtml(EFFORT_LABELS[ef] || ef) + "</option>").join("");
        if (m.default_effort) effortSel.value = m.default_effort;
        const ok = m.dispatch_allowed && m.host_installed;
        availLbl.textContent = ok ? "门禁通过 · 可直接派发" : ("不可派发：" + (m.reason || "宿主未就绪"));
        availLbl.style.color = ok ? "var(--green)" : "var(--red)";
      };

      modeSel.addEventListener("change", () => {
        byId("shellStageExtraRow").hidden = modeSel.value !== "stage";
      });
      hostSel.addEventListener("change", () => { syncModelsForHost(); syncEffortsForModel(); });
      modelSel.addEventListener("change", syncEffortsForModel);
      syncHosts();
      syncModelsForHost();
      syncEffortsForModel();

      byId("shellDispatchBtn").addEventListener("click", () => {
        const prompt = byId("shellDispatchPrompt").value.trim();
        const host = hostSel.value;
        const model = modelSel.value;
        const effort = effortSel.value;
        const out = byId("shellDispatchOutput");
        if (modeSel.value === "single" && host === "gemini-desktop") {
          if (out) out.textContent = "Gemini Desktop 使用人工交接，请选择「新建协作阶段」。";
          return;
        }
        if (modeSel.value === "single") {
          bridge.dispatchSingleTask(host, model, effort, prompt, (raw) => {
            const res = JSON.parse(raw);
            if (!res.accepted) {
              if (out) out.textContent = "派发失败：" + (res.error || "");
              appendTerminalLog("[web-single] 拦截：" + (res.error || ""), "t-err");
              return;
            }
            if (out) out.textContent = "正在运行 " + host + " / " + model + " (" + effort + ")…";
            appendTerminalLog("[web-single] 已启动 " + host + " / " + model + " (" + effort + ")", "t-ok");
          });
        } else {
          const title = byId("shellStageTitle").value.trim() || "Web 新建协作目标";
          const art = byId("shellStageArtifact").value.trim();
          bridge.createStageGoal(title, host, model, effort, prompt, art, (raw) => {
            const res = JSON.parse(raw);
            if (!res.ok) {
              if (out) out.textContent = "创建失败：" + (res.error || "");
              return;
            }
            appendTerminalLog("[web-stage] 已创建协作目标 " + res.goal.goal_id, "t-ok");
            refreshSummary();
          });
        }
      });
    }
  }

  function renderRealUsage(snap) {
    const days = snap.usage_days || {};
    const monthLbl = byId("monthLbl");
    const grid = byId("calGrid");
    if (!monthLbl || !grid) return;
    const prefix = monthLbl.textContent.trim();
    grid.querySelectorAll(".cell").forEach((cell) => {
      const d = cell.querySelector(".d");
      const tot = cell.querySelector(".cell-total");
      if (!d || !tot) return;
      const key = prefix + "-" + String(d.textContent.trim()).padStart(2, "0");
      if (Object.prototype.hasOwnProperty.call(days, key)) {
        const cnt = days[key];
        tot.textContent = cnt + " 次";
        cell.style.background = cnt >= 10 ? "var(--heat-4)" : (cnt >= 4 ? "var(--heat-2)" : "var(--heat-1)");
      }
    });
    const hours = snap.usage_hours || {};
    const hList = byId("hourList");
    const hTitle = byId("chartDateTitle");
    if (snap.latest_usage_date && hList && hTitle) {
      hTitle.textContent = snap.latest_usage_date + " 真实台账分时记录";
      const keys = Object.keys(hours).sort((a, b) => Number(a) - Number(b));
      if (keys.length) {
        hList.innerHTML = keys.map((hr) => {
          const map = hours[hr];
          const detail = Object.keys(map).map((h) => escHtml(h) + ": " + map[h] + " 次").join(" · ");
          return '<div class="hour-item"><b>' + String(hr).padStart(2, "0") + ':00</b><span>' + detail + "</span></div>";
        }).join("");
      }
    }
  }

  function installRealModelSettings() {
    ["cfgHost", "applyModelPlan", "refreshWbBtn", ...Array.from(doc.querySelectorAll("[data-quick-brain]")).map((_, i) => "quickBrain" + i)].forEach((id) => {
      const old = id.startsWith("quickBrain") ? doc.querySelectorAll("[data-quick-brain]")[Number(id.slice(10))] : byId(id);
      if (old) old.replaceWith(old.cloneNode(true));
    });
    const host = byId("cfgHost");
    const model = byId("cfgModel");
    const effort = byId("cfgEffort");
    const sync = () => {
      const previous = model.value;
      const cards = (state.snapshot && state.snapshot.models || []).filter((m) => m.enabled && m.host === host.value);
      model.replaceChildren(...cards.map((m) => new Option(m.model, m.model)));
      if (cards.some((m) => m.model === previous)) model.value = previous;
      const chosen = cards.find((m) => m.model === model.value);
      effort.replaceChildren(...((chosen && chosen.efforts) || []).map((e) => new Option(EFFORT_LABELS[e] || e, e)));
      if (chosen && chosen.default_effort) effort.value = chosen.default_effort;
    };
    window.workbenchSyncModelSettings = () => {
      const hosts = Array.from(new Set((state.snapshot && state.snapshot.models || []).filter((m) => m.enabled).map((m) => m.host)));
      const previous = host.value;
      host.replaceChildren(...hosts.map((h) => new Option(h, h)));
      if (hosts.includes(previous)) host.value = previous;
      sync();
    };
    host.addEventListener("change", sync);
    model.addEventListener("change", sync);
    doc.querySelectorAll("[data-quick-brain]").forEach((button) => button.addEventListener("click", () => {
      byId("cfgRole").value = "brain";
      host.value = button.dataset.quickBrain;
      sync();
      byId("applyModelPlan").click();
    }));
    byId("applyModelPlan").addEventListener("click", () => {
      if (!state.connected || !model.value) { setText("switchSpecOut", "当前项目没有可用的已启用型号。"); return; }
      bridge.modelSwitchSpec(byId("cfgRole").value, host.value, model.value, effort.value, (raw) => {
        const result = JSON.parse(raw);
        if (!result.ok) { setText("switchSpecOut", result.error || "方案生成失败"); return; }
        const spec = result.spec;
        setText("switchSpecOut", spec.mode === "manual_guided"
          ? "手动交接方案（尚未在宿主生效）\n" + spec.steps.join("\n")
          : "脚本生成的执行参数（尚未派发）\n" + spec.host + " " + spec.model + " " + spec.effort + "\n" + (spec.cli_args || []).join(" "));
        setText("modelPlanStatus", "方案 · " + spec.model + " (" + spec.effort + " · 未确认)");
      });
    });
    byId("refreshWbBtn").addEventListener("click", () => {
      if (!state.connected) { setText("switchSpecOut", "项目桥接未连接。"); return; }
      setText("switchSpecOut", "正在通过脚本读取 WorkBuddy 目录…");
      bridge.refreshWorkBuddyCatalog((raw) => {
        const result = JSON.parse(raw);
        setText("switchSpecOut", result.ok ? "真实目录型号：" + (result.models || []).join("、") : result.error);
        if (result.ok) refreshSummary();
      });
    });
    const usage = doc.createElement("div");
    usage.className = "tiny";
    usage.innerHTML = '<div class="row"><button type="button" class="btn sm" id="shellOpenCodeUsage">读取 OpenCode 近 30 日用量</button>' +
      '<button type="button" class="btn sm" data-google-usage="usage">Google 用量</button>' +
      '<button type="button" class="btn sm" data-google-usage="rate">速率限额</button>' +
      '<button type="button" class="btn sm" data-google-usage="spend">费用与余额</button></div>' +
      '<p id="shellOpenCodeUsageResult">API Key 的 Google 项目余量请在 Google AI Studio 的 Usage / Rate Limits / Spend 核对；本地统计只覆盖 OpenCode 记录。</p>';
    byId("switchSpecOut").after(usage);
    usage.querySelectorAll("[data-google-usage]").forEach((button) => button.addEventListener("click", () => {
      if (state.connected) bridge.openGoogleUsage(button.dataset.googleUsage, () => {});
    }));
    byId("shellOpenCodeUsage").addEventListener("click", () => {
      setText("shellOpenCodeUsageResult", "正在读取本地统计…");
      readPage("openCodeUsage", [], (result) => {
        if (!result.ok) { setText("shellOpenCodeUsageResult", result.error); return; }
        const rows = (result.models || []).filter((m) => m.model === model.value);
        setText("shellOpenCodeUsageResult", rows.length ? rows.map((m) => {
          const tokens = m.tokens || {};
          return m.model + " #" + m.variant + " · " + m.steps + " 步 · 输入 " + (tokens.input ?? "—") +
            " / 输出 " + (tokens.output ?? "—") + " / 思考 " + (tokens.reasoning ?? "—") +
            " Token · 本地估算费用 " + (m.estimated_cost ?? "—");
        }).join("；") :
          "近 30 日当前项目没有该型号的 OpenCode 调用记录；Google 项目总用量请查 AI Studio Usage。");
      });
    });
  }

  function applyLiveSnapshot(snap) {
    state.snapshot = snap;
    renderModelAvailabilityMatrix(snap);
    if (window.workbenchSyncModelSettings) window.workbenchSyncModelSettings();
    renderRealTasksAndDispatch(snap);
    renderRealUsage(snap);
    const plan = byId("modelPlanStatus");
    const usable = (snap.models || []).filter((m) => m.dispatch_allowed && m.host_installed);
    if (plan && usable.length) {
      plan.textContent = "可用执行端 · " + usable.map((m) => m.host + "/" + m.model).join(" | ");
    }
  }

  function refreshSummary() {
    if (!state.connected || !bridge) return;
    refreshFiles();
    refreshMemory();
    setNote("正在读取当前项目的实时状态与可用模型…", false);
    bridge.projectInfo((raw) => {
      try {
        applyInfo(JSON.parse(raw));
      } catch (exc) {
        setNote("项目信息解析失败：" + (exc && exc.message ? exc.message : String(exc)), true);
      }
    });
    bridge.projectSummary((raw) => {
      try {
        applySummary(JSON.parse(raw));
      } catch (exc) {
        setNote("状态摘要解析失败：" + (exc && exc.message ? exc.message : String(exc)), true);
      }
    });
    if (typeof bridge.liveSnapshot === "function") {
      bridge.liveSnapshot((raw) => {
        try {
          applyLiveSnapshot(JSON.parse(raw));
        } catch (exc) {
          setNote("实时快照解析失败：" + (exc && exc.message ? exc.message : String(exc)), true);
        }
      });
    }
  }

  function openNativeWorkbench() {
    if (!state.connected || !bridge) {
      setNote("桥接未连接，无法打开原生工作台。当前仅显示原型页面。", true);
      return;
    }
    try {
      bridge.openNativeWorkbench();
      setNote("已请求打开原生工作台；尚未迁移的动作请在原生窗口完成。", false);
    } catch (exc) {
      setNote("打开原生工作台失败：" + (exc && exc.message ? exc.message : String(exc)), true);
    }
  }

  function bridgeError(message) {
    state.connected = false;
    state.error = message;
    refreshFiles();
    refreshMemory();
    const bar = ensureLivebar();
    if (bar) bar.classList.add("is-error");
    setNote("桥接未连接：" + message + "。当前仅显示原型页面。", true);
    const native = byId("shellOpenNativeBtn");
    if (native) native.disabled = true;
    const sideNative = byId("shellSideNativeBtn");
    if (sideNative) sideNative.disabled = true;
  }

  function connectBridge(attempt) {
    if (window.QWebChannel && window.qt && window.qt.webChannelTransport) {
      try {
        new QWebChannel(window.qt.webChannelTransport, (channel) => {
          rawBridge = channel.objects.workbench;
          bridge = rawBridge ? guardedBridge(rawBridge) : null;
          if (!bridge) {
            bridgeError("桥接对象 workbench 缺失");
            return;
          }
          state.connected = true;
          state.error = null;
          const bar = ensureLivebar();
          if (bar) bar.classList.remove("is-error");
          const native = byId("shellOpenNativeBtn");
          if (native) native.disabled = false;
          const sideNative = byId("shellSideNativeBtn");
          if (sideNative) sideNative.disabled = false;
          if (bridge.singleRunCompleted && bridge.singleRunCompleted.connect) {
            bridge.singleRunCompleted.connect((raw) => {
              try {
                const res = JSON.parse(raw);
                if (switchingProject || !state.info || res.binding_id !== state.info.binding_id) return;
                const out = byId("shellDispatchOutput");
                const txt = res.output || res.error || res.reason || JSON.stringify(res);
                if (out) out.textContent = "outcome=" + (res.outcome || "unknown") + " · task_id=" + (res.task_id || "-") + "\n\n" + txt;
                appendTerminalLog("[web-single] 完成 outcome=" + (res.outcome || "unknown"), res.outcome === "completed" ? "t-ok" : "t-warn");
              } catch (_e) {}
              refreshSummary();
            });
          }
          if (bridge.stageRunCompleted && bridge.stageRunCompleted.connect) {
            bridge.stageRunCompleted.connect((raw) => {
              try {
                const res = JSON.parse(raw);
                if (switchingProject || !state.info || res.binding_id !== state.info.binding_id) return;
                const out = byId("shellDispatchOutput");
                if (out) out.textContent = res.ok ? JSON.stringify(res.result, null, 2) : ("阶段运行失败：" + (res.error || ""));
                appendTerminalLog(res.ok ? "[web-stage] 阶段运行完成" : "[web-stage] 阶段失败：" + (res.error || ""), res.ok ? "t-ok" : "t-err");
              } catch (_e) {}
              refreshSummary();
            });
          }
          refreshSummary();
        });
      } catch (exc) {
        bridgeError(exc && exc.message ? exc.message : String(exc));
      }
      return;
    }

    if (attempt >= 40) {
      bridgeError("QWebChannel 未就绪");
      return;
    }
    setTimeout(() => connectBridge(attempt + 1), 100);
  }

  window.workbenchShellRefresh = refreshSummary;
  window.workbenchOpenNative = openNativeWorkbench;
  window.workbenchShellState = state;

  installProjectSelection();
  installRealModelSettings();
  markDemoSurfaces();
  installLiveReadPages();
  ensureNativeEntry();
  ensureLivebar();
  connectBridge(0);
})();
