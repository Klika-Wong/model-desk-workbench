(function () {
  "use strict";

  const VIEW_TITLES = {
    project: "项目",
    files: "文件与规则",
    tasks: "任务",
    models: "模型与看板",
    memory: "记忆与共享池",
    usage: "用量",
    handoff: "交接"
  };

  const QUALITY_LABELS = {
    actual: "实测",
    estimated: "估算",
    mixed: "混合（不合计）",
    unknown: "未知",
    nodata: "无观测"
  };

  const today = new Date();
  const state = {
    activeView: "usage",
    loadStatus: "loading", // loading | ok | missing | empty | error
    errorMessage: "",
    rawData: null,
    projectName: "个人中台",
    fullProjectPath: "",
    groups: [], // [{ agent, model, metric }]
    selectedAgent: "",
    selectedModel: "",
    selectedMetric: "",
    viewYear: today.getFullYear(),
    viewMonth: today.getMonth() + 1, // 1..12
    selectedDate: null,
    focusedDate: formatDate(today.getFullYear(), today.getMonth() + 1, today.getDate()),
    showOnlyRecordedHours: true,
    workbenchConnected: false,
    workbenchTasks: [],
    workbenchCounts: {},
    selectedTaskId: null,
    handoffSnapshot: null,
    taskFormOpen: false,
    taskFormSubmitting: false,
    taskFormRequestId: null,
    taskFormFingerprint: "",
    taskCreateSuccessMsg: "",
    callsStatus: "idle", // idle | loading | loaded | empty | disconnected | error
    callsError: "",
    calls: [],
    callsTotal: 0,
    callsLimit: 50,
    callsOffset: 0,
    callsProject: "",
    callsRequestSeq: 0,
    selectedCallId: null,
    treeConnected: false,
    treeData: null,
    treeFilterChanged: false,
    collapsedDirs: {},
    selectedTreePath: ".",
    selectedFileData: null,
    fileTab: "diff"
  };

  // DOM refs
  const els = {
    sidebar: document.getElementById("sidebar"),
    sidebarBackdrop: document.getElementById("sidebarBackdrop"),
    openSidebarBtn: document.getElementById("openSidebarBtn"),
    closeSidebarBtn: document.getElementById("closeSidebarBtn"),
    navItems: Array.from(document.querySelectorAll(".nav-item")),
    views: {
      project: document.getElementById("view-project"),
      files: document.getElementById("view-files"),
      tasks: document.getElementById("view-tasks"),
      models: document.getElementById("view-models"),
      memory: document.getElementById("view-memory"),
      usage: document.getElementById("view-usage"),
      handoff: document.getElementById("view-handoff")
    },
    sidebarProjectName: document.getElementById("sidebarProjectName"),
    topbarProject: document.getElementById("topbarProject"),
    topbarTitle: document.getElementById("topbarTitle"),
    dataStatusPill: document.getElementById("dataStatusPill"),
    reloadDataBtn: document.getElementById("reloadDataBtn"),
    prevMonthBtn: document.getElementById("prevMonthBtn"),
    currentMonthBtn: document.getElementById("currentMonthBtn"),
    nextMonthBtn: document.getElementById("nextMonthBtn"),
    monthLabel: document.getElementById("monthLabel"),
    agentSelectWrap: document.getElementById("agentSelectWrap"),
    agentSelect: document.getElementById("agentSelect"),
    modelSelect: document.getElementById("modelSelect"),
    metricSelect: document.getElementById("metricSelect"),
    usageEmptyState: document.getElementById("usageEmptyState"),
    emptyStateTitle: document.getElementById("emptyStateTitle"),
    emptyStateDesc: document.getElementById("emptyStateDesc"),
    emptyRetryBtn: document.getElementById("emptyRetryBtn"),
    usageMainGrid: document.getElementById("usageMainGrid"),
    monthSummaryBar: document.getElementById("monthSummaryBar"),
    calendarGrid: document.getElementById("calendarGrid"),
    detailEmpty: document.getElementById("detailEmpty"),
    detailContent: document.getElementById("detailContent"),
    detailDateTitle: document.getElementById("detailDateTitle"),
    detailMetaLine: document.getElementById("detailMetaLine"),
    detailIdLine: document.getElementById("detailIdLine"),
    detailQualityBadge: document.getElementById("detailQualityBadge"),
    detailSummaryBox: document.getElementById("detailSummaryBox"),
    detailSources: document.getElementById("detailSources"),
    toggleAllHoursBtn: document.getElementById("toggleAllHoursBtn"),
    detailHoursList: document.getElementById("detailHoursList"),
    projectViewName: document.getElementById("projectViewName"),
    projectPathDisclosure: document.getElementById("projectPathDisclosure"),
    projectFullPath: document.getElementById("projectFullPath"),
    projectViewDataStatus: document.getElementById("projectViewDataStatus"),
    projectWorkbenchStatus: document.getElementById("projectWorkbenchStatus"),
    projectTaskSummary: document.getElementById("projectTaskSummary"),
    tasksDisconnectedState: document.getElementById("tasksDisconnectedState"),
    tasksRetryBtn: document.getElementById("tasksRetryBtn"),
    tasksConnectedLayout: document.getElementById("tasksConnectedLayout"),
    tasksRefreshBtn: document.getElementById("tasksRefreshBtn"),
    tasksCountBar: document.getElementById("tasksCountBar"),
    tasksList: document.getElementById("tasksList"),
    taskCreateOpenBtn: document.getElementById("taskCreateOpenBtn"),
    taskCreateForm: document.getElementById("taskCreateForm"),
    taskTitleInput: document.getElementById("taskTitleInput"),
    taskGoalInput: document.getElementById("taskGoalInput"),
    taskFilesInput: document.getElementById("taskFilesInput"),
    taskAcceptanceInput: document.getElementById("taskAcceptanceInput"),
    taskTitleError: document.getElementById("taskTitleError"),
    taskGoalError: document.getElementById("taskGoalError"),
    taskFilesError: document.getElementById("taskFilesError"),
    taskAcceptanceError: document.getElementById("taskAcceptanceError"),
    taskCreateSubmitBtn: document.getElementById("taskCreateSubmitBtn"),
    taskCreateCancelBtn: document.getElementById("taskCreateCancelBtn"),
    taskCreateErrorMsg: document.getElementById("taskCreateErrorMsg"),
    taskCreateStatusMsg: document.getElementById("taskCreateStatusMsg"),
    taskClaimBox: document.getElementById("taskClaimBox"),
    taskClaimStatePill: document.getElementById("taskClaimStatePill"),
    taskClaimHint: document.getElementById("taskClaimHint"),
    taskClaimText: document.getElementById("taskClaimText"),
    taskDetailEmpty: document.getElementById("taskDetailEmpty"),
    taskDetailContent: document.getElementById("taskDetailContent"),
    taskDetailTitle: document.getElementById("taskDetailTitle"),
    taskDetailMeta: document.getElementById("taskDetailMeta"),
    taskDetailStatePill: document.getElementById("taskDetailStatePill"),
    taskDetailBody: document.getElementById("taskDetailBody"),
    taskRecoverBox: document.getElementById("taskRecoverBox"),
    taskRecoverReason: document.getElementById("taskRecoverReason"),
    taskRequeueBtn: document.getElementById("taskRequeueBtn"),
    taskCancelBtn: document.getElementById("taskCancelBtn"),
    taskRecoverMsg: document.getElementById("taskRecoverMsg"),
    handoffStatusPill: document.getElementById("handoffStatusPill"),
    handoffSummaryBox: document.getElementById("handoffSummaryBox"),
    handoffRefreshBtn: document.getElementById("handoffRefreshBtn"),
    handoffCopyBtn: document.getElementById("handoffCopyBtn"),
    handoffCopyMsg: document.getElementById("handoffCopyMsg"),
    callsSection: document.getElementById("callsSection"),
    callsStatusPill: document.getElementById("callsStatusPill"),
    callsRefreshBtn: document.getElementById("callsRefreshBtn"),
    callsRangeBar: document.getElementById("callsRangeBar"),
    callsLoadingState: document.getElementById("callsLoadingState"),
    callsUnconnectedState: document.getElementById("callsUnconnectedState"),
    callsEmptyState: document.getElementById("callsEmptyState"),
    callsErrorState: document.getElementById("callsErrorState"),
    callsBody: document.getElementById("callsBody"),
    callsList: document.getElementById("callsList"),
    callsDetailEmpty: document.getElementById("callsDetailEmpty"),
    callsDetailContent: document.getElementById("callsDetailContent"),
    callsDetailTitle: document.getElementById("callsDetailTitle"),
    callsDetailMeta: document.getElementById("callsDetailMeta"),
    callsDetailId: document.getElementById("callsDetailId"),
    callsDetailFlags: document.getElementById("callsDetailFlags"),
    callsDetailBody: document.getElementById("callsDetailBody"),
    callsPrevBtn: document.getElementById("callsPrevBtn"),
    callsNextBtn: document.getElementById("callsNextBtn"),
    callsPageLabel: document.getElementById("callsPageLabel")
  };

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function formatDate(year, month, day) {
    return `${year}-${pad2(month)}-${pad2(day)}`;
  }

  function parseDate(dateStr) {
    const parts = String(dateStr || "").split("-");
    if (parts.length !== 3) return null;
    const y = Number(parts[0]);
    const m = Number(parts[1]);
    const d = Number(parts[2]);
    if (!Number.isInteger(y) || !Number.isInteger(m) || !Number.isInteger(d)) return null;
    return { year: y, month: m, day: d };
  }

  function addDays(dateStr, delta) {
    const p = parseDate(dateStr);
    if (!p) return dateStr;
    const dt = new Date(p.year, p.month - 1, p.day + delta);
    return formatDate(dt.getFullYear(), dt.getMonth() + 1, dt.getDate());
  }

  function formatNumber(val) {
    if (typeof val !== "number" || Number.isNaN(val)) return "—";
    if (Number.isInteger(val)) return val.toLocaleString("zh-CN");
    return Number(val.toFixed(2)).toLocaleString("zh-CN");
  }

  function normalizeQuality(q) {
    if (q === "actual" || q === "estimated" || q === "unknown") return q;
    return "unknown";
  }

  function extractShortProjectName(rawProject) {
    if (!rawProject || typeof rawProject !== "string") return "个人中台";
    const trimmed = rawProject.trim().replace(/[\\/]+$/, "");
    if (!trimmed) return "个人中台";
    const segments = trimmed.split(/[\\/]/).filter(Boolean);
    return segments.length > 0 ? segments[segments.length - 1] : trimmed;
  }

  const METRIC_LABELS = {
    output_tokens: "输出 Token",
    completion_tokens: "输出 Token",
    input_tokens: "输入 Token",
    prompt_tokens: "输入 Token",
    total_tokens: "总 Token",
    tokens: "Token 用量",
    cached_tokens: "缓存 Token",
    cache_read_tokens: "缓存读取 Token",
    cached_input_tokens: "缓存输入 Token",
    reasoning_tokens: "推理 Token",
    thinking_tokens: "思考 Token",
    requests: "请求次数",
    request_count: "请求次数",
    cost: "费用",
    cost_usd: "费用 (USD)",
    quota: "额度",
    quota_used: "已用额度",
    quota_percent: "额度占比"
  };

  function formatMetricLabel(metricId) {
    if (!metricId) return "未指定指标";
    const key = String(metricId).trim().toLowerCase();
    if (METRIC_LABELS[key]) return METRIC_LABELS[key];
    return String(metricId);
  }

  const MODEL_TOKEN_MAP = {
    deepseek: "DeepSeek",
    gpt: "GPT",
    claude: "Claude",
    gemini: "Gemini",
    codex: "Codex",
    qwen: "Qwen",
    llama: "Llama",
    flash: "Flash",
    pro: "Pro",
    mini: "Mini",
    lite: "Lite",
    turbo: "Turbo",
    sonnet: "Sonnet",
    opus: "Opus",
    haiku: "Haiku",
    hydrogen: "Hydrogen",
    helium: "Helium"
  };

  function formatModelLabel(modelId) {
    if (!modelId) return "未指定模型";
    const raw = String(modelId).trim();
    if (raw === "opencode-go/deepseek-v4.1-flash") return "DeepSeek 4.1 Flash";
    if (!/[_-]/.test(raw)) return raw;
    return raw
      .split(/[-_]+/)
      .filter(Boolean)
      .map((part) => {
        const lower = part.toLowerCase();
        if (MODEL_TOKEN_MAP[lower]) return MODEL_TOKEN_MAP[lower];
        if (/^[a-z]+$/i.test(part)) {
          return part.charAt(0).toUpperCase() + part.slice(1);
        }
        return part;
      })
      .join(" ");
  }

  function formatObservation(obs) {
    if (obs == null) return "";
    if (typeof obs === "string") return obs;
    if (typeof obs === "object") {
      if (obs.source && obs.detail) return `${obs.source}: ${obs.detail}`;
      if (obs.source) return String(obs.source);
      if (obs.label) return String(obs.label);
      return JSON.stringify(obs);
    }
    return String(obs);
  }

  // Sidebar responsive controls
  function setSidebarOpen(open) {
    els.sidebar.classList.toggle("is-open", open);
    els.sidebarBackdrop.hidden = !open;
    els.openSidebarBtn.setAttribute("aria-expanded", String(open));
  }

  function switchView(viewName) {
    if (!els.views[viewName]) return;
    state.activeView = viewName;
    els.topbarTitle.textContent = VIEW_TITLES[viewName] || viewName;
    Object.keys(els.views).forEach((key) => {
      els.views[key].hidden = key !== viewName;
      els.views[key].classList.toggle("is-active", key === viewName);
    });
    els.navItems.forEach((btn) => {
      const active = btn.dataset.view === viewName;
      btn.classList.toggle("is-active", active);
      if (active) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });
    setSidebarOpen(false);
  }

  // Extract real supported (agent, model, metric) combinations from calendar.json
  function extractSupportedGroups(data) {
    const map = new Map();
    const addGroup = (agent, model, metric) => {
      if (!model && !metric && !agent) return;
      const a = agent || "";
      const m = model || "";
      const k = metric || "";
      const key = `${a}|||${m}|||${k}`;
      if (!map.has(key)) {
        map.set(key, { agent: a, model: m, metric: k });
      }
    };

    if (data && (data.agent || data.model || data.metric)) {
      addGroup(data.agent, data.model, data.metric);
    }

    if (data && Array.isArray(data.days)) {
      for (const day of data.days) {
        if (day && Array.isArray(day.hours)) {
          for (const h of day.hours) {
            if (h && (h.agent || h.model || h.metric)) {
              addGroup(
                h.agent ?? data.agent ?? "",
                h.model ?? data.model ?? "",
                h.metric ?? data.metric ?? ""
              );
            }
          }
        }
      }
    }

    return Array.from(map.values());
  }

  function syncSelectorsFromGroups() {
    const groups = state.groups;
    if (!groups.length) {
      els.agentSelectWrap.hidden = true;
      els.modelSelect.innerHTML = '<option value="">暂无可用模型</option>';
      els.metricSelect.innerHTML = '<option value="">暂无可用指标</option>';
      els.modelSelect.disabled = true;
      els.metricSelect.disabled = true;
      state.selectedAgent = "";
      state.selectedModel = "";
      state.selectedMetric = "";
      return;
    }

    const agents = Array.from(new Set(groups.map((g) => g.agent).filter(Boolean)));
    if (agents.length > 1) {
      els.agentSelectWrap.hidden = false;
      els.agentSelect.innerHTML = agents
        .map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a)}</option>`)
        .join("");
      if (!agents.includes(state.selectedAgent)) {
        state.selectedAgent = agents[0];
      }
      els.agentSelect.value = state.selectedAgent;
    } else {
      els.agentSelectWrap.hidden = true;
      state.selectedAgent = agents[0] || "";
    }

    updateModelOptions();
  }

  function updateModelOptions() {
    const filteredByAgent = state.selectedAgent
      ? state.groups.filter((g) => g.agent === state.selectedAgent || !g.agent)
      : state.groups;
    const models = Array.from(new Set(filteredByAgent.map((g) => g.model || "未指定模型")));

    els.modelSelect.innerHTML = models
      .map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(formatModelLabel(m))}</option>`)
      .join("");
    els.modelSelect.disabled = models.length === 0;

    if (!models.includes(state.selectedModel)) {
      state.selectedModel = models[0] || "";
    }
    els.modelSelect.value = state.selectedModel;

    updateMetricOptions();
  }

  function updateMetricOptions() {
    const filtered = state.groups.filter((g) => {
      const matchAgent = !state.selectedAgent || g.agent === state.selectedAgent || !g.agent;
      const modelLabel = g.model || "未指定模型";
      return matchAgent && modelLabel === state.selectedModel;
    });
    const metrics = Array.from(new Set(filtered.map((g) => g.metric || "未指定指标")));

    els.metricSelect.innerHTML = metrics
      .map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(formatMetricLabel(m))}</option>`)
      .join("");
    els.metricSelect.disabled = metrics.length === 0;

    if (!metrics.includes(state.selectedMetric)) {
      state.selectedMetric = metrics[0] || "";
    }
    els.metricSelect.value = state.selectedMetric;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function matchesActiveGroup(itemAgent, itemModel, itemMetric) {
    const data = state.rawData || {};
    const a = itemAgent ?? data.agent ?? "";
    const m = (itemModel ?? data.model ?? "") || "未指定模型";
    const k = (itemMetric ?? data.metric ?? "") || "未指定指标";
    if (state.selectedAgent && a && a !== state.selectedAgent) return false;
    if (state.selectedModel && m !== state.selectedModel) return false;
    if (state.selectedMetric && k !== state.selectedMetric) return false;
    return true;
  }

  // Resolve a single day's semantics without mixing actual + estimated or turning missing into 0
  function resolveDaySummary(dateStr) {
    const data = state.rawData;
    if (!data || !Array.isArray(data.days)) {
      return {
        date: dateStr,
        status: "nodata",
        actualSum: null,
        estimatedSum: null,
        hasZeroActual: false,
        observations: [],
        hours: []
      };
    }

    const dayRecord = data.days.find((d) => d && d.date === dateStr);
    if (!dayRecord) {
      return {
        date: dateStr,
        status: "nodata",
        actualSum: null,
        estimatedSum: null,
        hasZeroActual: false,
        observations: [],
        hours: []
      };
    }

    const rawHours = Array.isArray(dayRecord.hours) ? dayRecord.hours : [];
    const matchingHours = rawHours.filter((h) =>
      h && matchesActiveGroup(h.agent, h.model, h.metric)
    );

    const dayObs = Array.isArray(dayRecord.observations) ? dayRecord.observations : [];

    if (matchingHours.length > 0) {
      let actualSum = 0;
      let actualCount = 0;
      let estimatedSum = 0;
      let estimatedCount = 0;
      let unknownCount = 0;
      const allObs = [...dayObs];

      for (const h of matchingHours) {
        const q = normalizeQuality(h.quality ?? dayRecord.quality ?? data.quality);
        if (Array.isArray(h.observations)) {
          allObs.push(...h.observations);
        }
        if (q === "unknown") {
          unknownCount += 1;
        } else if (typeof h.value === "number" && !Number.isNaN(h.value)) {
          if (q === "actual") {
            actualSum += h.value;
            actualCount += 1;
          } else if (q === "estimated") {
            estimatedSum += h.value;
            estimatedCount += 1;
          }
        }
      }

      let status = "nodata";
      if (actualCount > 0 && estimatedCount > 0) {
        status = "mixed";
      } else if (actualCount > 0) {
        status = "actual";
      } else if (estimatedCount > 0) {
        status = "estimated";
      } else if (unknownCount > 0) {
        status = "unknown";
      }

      return {
        date: dateStr,
        status,
        actualSum: actualCount > 0 ? actualSum : null,
        estimatedSum: estimatedCount > 0 ? estimatedSum : null,
        hasZeroActual: status === "actual" && actualSum === 0,
        observations: allObs,
        hours: matchingHours
      };
    }

    // Fallback to day-level record if it belongs to the active root group
    if (!matchesActiveGroup(data.agent, data.model, data.metric)) {
      return {
        date: dateStr,
        status: "nodata",
        actualSum: null,
        estimatedSum: null,
        hasZeroActual: false,
        observations: [],
        hours: []
      };
    }

    const dayQ = normalizeQuality(data.quality);
    if (dayQ === "unknown" && dayRecord.value == null &&
        (dayObs.length > 0 || (typeof dayRecord.observations === "number" && dayRecord.observations > 0))) {
      return {
        date: dateStr,
        status: "unknown",
        actualSum: null,
        estimatedSum: null,
        hasZeroActual: false,
        observations: dayObs,
        hours: []
      };
    }

    if (typeof dayRecord.value === "number" && !Number.isNaN(dayRecord.value)) {
      if (dayQ === "actual") {
        return {
          date: dateStr,
          status: "actual",
          actualSum: dayRecord.value,
          estimatedSum: null,
          hasZeroActual: dayRecord.value === 0,
          observations: dayObs,
          hours: []
        };
      }
      if (dayQ === "estimated") {
        return {
          date: dateStr,
          status: "estimated",
          actualSum: null,
          estimatedSum: dayRecord.value,
          hasZeroActual: false,
          observations: dayObs,
          hours: []
        };
      }
      return {
        date: dateStr,
        status: "unknown",
        actualSum: null,
        estimatedSum: null,
        hasZeroActual: false,
        observations: dayObs,
        hours: []
      };
    }

    return {
      date: dateStr,
      status: dayObs.length > 0 ? "unknown" : "nodata",
      actualSum: null,
      estimatedSum: null,
      hasZeroActual: false,
      observations: dayObs,
      hours: []
    };
  }

  function renderProjectIdentity() {
    const name = state.projectName || "个人中台";
    els.sidebarProjectName.textContent = name;
    els.topbarProject.textContent = name;
    els.projectViewName.textContent = name;

    const hasLongPath = Boolean(state.fullProjectPath && state.fullProjectPath !== name);
    els.projectPathDisclosure.hidden = !hasLongPath;
    if (hasLongPath) {
      els.projectFullPath.textContent = state.fullProjectPath;
    }

    if (state.loadStatus === "ok") {
      const range =
        state.rawData && state.rawData.start && state.rawData.end
          ? `${state.rawData.start} 至 ${state.rawData.end}`
          : "已加载";
      els.projectViewDataStatus.textContent = `已读取本地数据（范围：${range}）`;
    } else {
      els.projectViewDataStatus.textContent =
        state.loadStatus === "missing"
          ? "未找到本地数据文件"
          : state.errorMessage || "暂无可用数据";
    }
  }

  function updateStatusPill() {
    const pill = els.dataStatusPill;
    pill.className = "status-pill";
    if (state.loadStatus === "loading") {
      pill.classList.add("is-neutral");
      pill.textContent = "读取中…";
    } else if (state.loadStatus === "ok") {
      pill.classList.add("is-ok");
      pill.textContent = "已读取本地数据";
    } else if (state.loadStatus === "empty") {
      pill.classList.add("is-warn");
      pill.textContent = "数据为空";
    } else {
      pill.classList.add("is-warn");
      pill.textContent = "未读取到数据";
    }
  }

  function renderUsageView() {
    els.monthLabel.textContent = `${state.viewYear}年${state.viewMonth}月`;
    updateStatusPill();
    renderProjectIdentity();
    const groupInfo = document.getElementById("calendarGroupInfo");
    groupInfo.textContent = "";
    const group = ((state.rawData && state.rawData.groups) || []).find((g) => g.agent === state.selectedAgent || g.id === state.selectedAgent);
    if (group) groupInfo.textContent = `执行入口：${group.execution_agent || "未知"} · 计量口径：${group.usage_profile || "未知"} · 版本：${group.version || "未知，按调用隔离"} · 账号：${group.account_alias || "未知，按调用隔离"} · 来源：${group.source || "未知"}`;

    const hasValidData = state.loadStatus === "ok" && state.groups.length > 0;
    els.usageEmptyState.hidden = hasValidData;
    els.usageMainGrid.hidden = !hasValidData;

    if (!hasValidData) {
      if (state.loadStatus === "missing") {
        els.emptyStateTitle.textContent = "未找到 calendar.json";
        els.emptyStateDesc.innerHTML =
          "同目录下暂无 <code>calendar.json</code>。请由数据模块生成后重试读取，本原型不会构造假数据。";
      } else if (state.loadStatus === "empty") {
        els.emptyStateTitle.textContent = "本月暂无可定位的调用观测";
        els.emptyStateDesc.textContent =
          "历史导入的登记日期不能代替调用发生日期；可在下方调用记录中追溯这些条目。";
      } else if (state.loadStatus === "error") {
        els.emptyStateTitle.textContent = "日历数据读取失败";
        els.emptyStateDesc.textContent =
          state.errorMessage || "请确认通过本地静态服务访问本目录，且 JSON 格式合法。";
      } else if (state.loadStatus === "ok") {
        els.emptyStateTitle.textContent = "本月暂无可定位的调用观测";
        els.emptyStateDesc.textContent = "历史导入的登记日期不能代替调用发生日期；可在下方调用记录中追溯这些条目。";
      }
      return;
    }

    renderCalendar();
    renderDetailPanel();
  }

  function renderCalendar() {
    const year = state.viewYear;
    const month = state.viewMonth;
    const firstDay = new Date(year, month - 1, 1);
    const daysInMonth = new Date(year, month, 0).getDate();
    // Monday-first: Mon=0 .. Sun=6
    const mondayOffset = (firstDay.getDay() + 6) % 7;
    const totalCells = Math.ceil((mondayOffset + daysInMonth) / 7) * 7;
    const gridStartDate = new Date(year, month - 1, 1 - mondayOffset);

    const todayStr = formatDate(today.getFullYear(), today.getMonth() + 1, today.getDate());

    const cellModels = [];
    let maxActual = 0;
    let monthActualSum = 0;
    let monthActualDays = 0;
    let monthEstimatedSum = 0;
    let monthEstimatedDays = 0;
    let monthMixedDays = 0;
    let monthUnknownDays = 0;
    let monthNoDataDays = 0;

    for (let i = 0; i < totalCells; i += 1) {
      const dt = new Date(
        gridStartDate.getFullYear(),
        gridStartDate.getMonth(),
        gridStartDate.getDate() + i
      );
      const y = dt.getFullYear();
      const m = dt.getMonth() + 1;
      const d = dt.getDate();
      const dateStr = formatDate(y, m, d);
      const inCurrentMonth = y === year && m === month;
      const summary = resolveDaySummary(dateStr);

      if (inCurrentMonth) {
        if (summary.status === "actual") {
          monthActualSum += summary.actualSum;
          monthActualDays += 1;
        } else if (summary.status === "estimated") {
          monthEstimatedSum += summary.estimatedSum;
          monthEstimatedDays += 1;
        } else if (summary.status === "mixed") {
          monthMixedDays += 1;
        } else if (summary.status === "unknown") {
          monthUnknownDays += 1;
        } else {
          monthNoDataDays += 1;
        }
      }

      if (summary.actualSum != null && summary.actualSum > maxActual) {
        maxActual = summary.actualSum;
      }

      cellModels.push({
        dateStr,
        dayNum: d,
        inCurrentMonth,
        isToday: dateStr === todayStr,
        summary
      });
    }

    // Ensure focusedDate is inside visible grid
    if (!cellModels.some((c) => c.dateStr === state.focusedDate)) {
      const firstInMonth = cellModels.find((c) => c.inCurrentMonth);
      state.focusedDate = firstInMonth ? firstInMonth.dateStr : cellModels[0].dateStr;
    }

    // Month summary bar (never sums actual + estimated)
    const summaryParts = [
      `<span class="summary-metric">实测合计：<strong>${
        monthActualDays > 0 ? formatNumber(monthActualSum) : "—"
      }</strong>（${monthActualDays}天）</span>`,
      `<span class="summary-metric">估算合计：<strong>${
        monthEstimatedDays > 0 ? formatNumber(monthEstimatedSum) : "—"
      }</strong>（${monthEstimatedDays}天）</span>`
    ];
    if (monthMixedDays > 0) {
      summaryParts.push(
        `<span class="summary-metric">混合日（不合计）：<strong>${monthMixedDays}天</strong></span>`
      );
    }
    summaryParts.push(
      `<span class="summary-metric">未知：<strong>${monthUnknownDays}天</strong></span>`,
      `<span class="summary-metric">无观测：<strong>${monthNoDataDays}天</strong></span>`
    );
    els.monthSummaryBar.innerHTML = summaryParts.join("");

    // Render grid cells
    els.calendarGrid.innerHTML = "";
    const fragment = document.createDocumentFragment();

    for (const cell of cellModels) {
      const { dateStr, dayNum, inCurrentMonth, isToday, summary } = cell;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "day-cell";
      btn.setAttribute("role", "gridcell");
      btn.dataset.date = dateStr;
      btn.tabIndex = dateStr === state.focusedDate ? 0 : -1;

      if (!inCurrentMonth) btn.classList.add("is-outside-month");
      if (isToday) btn.classList.add("is-today");
      if (dateStr === state.selectedDate) {
        btn.classList.add("is-selected");
        btn.setAttribute("aria-selected", "true");
      } else {
        btn.setAttribute("aria-selected", "false");
      }

      let qTag = "";
      let valText = "—";
      let ariaDesc = "无观测";

      if (summary.status === "actual") {
        if (summary.actualSum === 0) {
          btn.classList.add("q-zero");
          qTag = "实测";
          valText = "0";
          ariaDesc = "实测为 0";
        } else {
          const ratio = maxActual > 0 ? summary.actualSum / maxActual : 0;
          const level = ratio > 0.75 ? 4 : ratio > 0.45 ? 3 : ratio > 0.2 ? 2 : 1;
          btn.classList.add(`q-actual-${level}`);
          qTag = "实测";
          valText = formatNumber(summary.actualSum);
          ariaDesc = `实测 ${valText}`;
        }
      } else if (summary.status === "estimated") {
        btn.classList.add("q-estimated");
        qTag = "估算";
        valText = formatNumber(summary.estimatedSum);
        ariaDesc = `估算 ${valText}`;
      } else if (summary.status === "mixed") {
        btn.classList.add("q-mixed");
        qTag = "混合";
        valText = `${formatNumber(summary.actualSum)} / ${formatNumber(summary.estimatedSum)}`;
        ariaDesc = `实测 ${formatNumber(summary.actualSum)}，估算 ${formatNumber(summary.estimatedSum)}，不合计`;
      } else if (summary.status === "unknown") {
        btn.classList.add("q-unknown");
        qTag = "未知";
        valText = "?";
        ariaDesc = "未知";
      } else {
        btn.classList.add("q-nodata");
        valText = "—";
        ariaDesc = "无观测";
      }

      btn.setAttribute("aria-label", `${dateStr}，${ariaDesc}`);
      btn.innerHTML = `
        <span class="day-top">
          <span class="day-num">${dayNum}</span>
          ${qTag ? `<span class="day-q-tag">${qTag}</span>` : ""}
        </span>
        <span class="day-value">${valText}</span>
      `;

      btn.addEventListener("click", () => {
        state.focusedDate = dateStr;
        state.selectedDate = dateStr;
        if (!inCurrentMonth) {
          const p = parseDate(dateStr);
          if (p) {
            state.viewYear = p.year;
            state.viewMonth = p.month;
          }
        }
        renderUsageView();
      });

      fragment.appendChild(btn);
    }

    els.calendarGrid.appendChild(fragment);
  }

  function renderDetailPanel() {
    if (!state.selectedDate) {
      els.detailEmpty.hidden = false;
      els.detailContent.hidden = true;
      return;
    }

    els.detailEmpty.hidden = true;
    els.detailContent.hidden = false;

    const summary = resolveDaySummary(state.selectedDate);
    els.detailDateTitle.textContent = summary.date;
    els.detailMetaLine.textContent = [
      state.selectedAgent,
      formatModelLabel(state.selectedModel),
      formatMetricLabel(state.selectedMetric)
    ]
      .filter(Boolean)
      .join(" · ");

    const rawIds = [state.selectedAgent, state.selectedModel, state.selectedMetric].filter(Boolean);
    els.detailIdLine.textContent = rawIds.length > 0 ? `精确 ID: ${rawIds.join(" / ")}` : "";

    const badge = els.detailQualityBadge;
    badge.className = `quality-badge is-${summary.status}`;
    badge.textContent = QUALITY_LABELS[summary.status] || summary.status;

    // Summary rows
    const rows = [];
    if (summary.status === "actual") {
      rows.push(
        `<div class="detail-summary-row"><span>实测合计</span><strong>${formatNumber(
          summary.actualSum
        )}</strong></div>`
      );
    } else if (summary.status === "estimated") {
      rows.push(
        `<div class="detail-summary-row"><span>估算合计</span><strong>${formatNumber(
          summary.estimatedSum
        )}</strong></div>`
      );
    } else if (summary.status === "mixed") {
      rows.push(
        `<div class="detail-summary-row"><span>实测部分</span><strong>${formatNumber(
          summary.actualSum
        )}</strong></div>`,
        `<div class="detail-summary-row"><span>估算部分</span><strong>${formatNumber(
          summary.estimatedSum
        )}</strong></div>`,
        `<div class="detail-summary-row"><span>说明</span><span>实测与估算不混合合计</span></div>`
      );
    } else if (summary.status === "unknown") {
      rows.push(
        `<div class="detail-summary-row"><span>数值状态</span><strong>未知 (unknown)</strong></div>`
      );
    } else {
      rows.push(
        `<div class="detail-summary-row"><span>数值状态</span><strong>无观测（缺失 ≠ 0）</strong></div>`
      );
    }
    els.detailSummaryBox.innerHTML = rows.join("");

    // Observations / sources
    const uniqueObs = Array.from(
      new Set(summary.observations.map(formatObservation).filter(Boolean))
    );
    if (uniqueObs.length > 0) {
      els.detailSources.innerHTML = `<ul class="source-list">${uniqueObs
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join("")}</ul>`;
    } else if (summary.status === "nodata") {
      els.detailSources.textContent = "当日无观测记录。";
    } else {
      els.detailSources.textContent = "本次汇总未保留来源详情";
    }

    // Hours breakdown (vertical list, never 24-col horizontal table)
    const hourMap = new Map();
    for (const h of summary.hours) {
      if (typeof h.hour === "number" && h.hour >= 0 && h.hour <= 23) {
        if (!hourMap.has(h.hour)) hourMap.set(h.hour, []);
        hourMap.get(h.hour).push(h);
      }
    }

    els.toggleAllHoursBtn.textContent = state.showOnlyRecordedHours
      ? "显示全部 24 小时"
      : "仅看有记录时段";

    const hourRows = [];
    for (let hr = 0; hr < 24; hr += 1) {
      const items = hourMap.get(hr) || [];
      if (state.showOnlyRecordedHours && items.length === 0) continue;

      if (items.length === 0) {
        hourRows.push(`
          <div class="hour-row is-empty-hour">
            <span class="hour-time">${pad2(hr)}:00</span>
            <span class="hour-val">—</span>
            <span class="hour-meta">无观测</span>
          </div>
        `);
      } else {
        for (const item of items) {
          const q = normalizeQuality(item.quality);
          const qText = QUALITY_LABELS[q] || q;
          const valStr =
            q === "unknown"
              ? "?"
              : typeof item.value === "number"
              ? formatNumber(item.value)
              : "—";
          const obsText = Array.isArray(item.observations) && item.observations.length > 0
            ? item.observations.map(formatObservation).filter(Boolean).join("；")
            : "本次汇总未保留来源详情";
          hourRows.push(`
            <div class="hour-row">
              <span class="hour-time">${pad2(hr)}:00</span>
              <span class="hour-val">${escapeHtml(valStr)}</span>
              <span class="hour-meta">${escapeHtml(qText)} · ${escapeHtml(obsText)}</span>
            </div>
          `);
        }
      }
    }

    if (hourRows.length === 0) {
      els.detailHoursList.innerHTML =
        '<div class="hour-row is-empty-hour"><span class="hour-time">--:--</span><span class="hour-val">—</span><span class="hour-meta">当日无小时级记录（可点击上方切换查看 24 小时）</span></div>';
    } else {
      els.detailHoursList.innerHTML = hourRows.join("");
    }
  }

  function shiftMonth(delta) {
    const dt = new Date(state.viewYear, state.viewMonth - 1 + delta, 1);
    state.viewYear = dt.getFullYear();
    state.viewMonth = dt.getMonth() + 1;
    state.focusedDate = formatDate(state.viewYear, state.viewMonth, 1);
    loadCalendarData();
  }

  function jumpToCurrentMonth() {
    const now = new Date();
    state.viewYear = now.getFullYear();
    state.viewMonth = now.getMonth() + 1;
    state.focusedDate = formatDate(state.viewYear, state.viewMonth, now.getDate());
    loadCalendarData();
  }

  function moveCalendarFocus(newDateStr) {
    const p = parseDate(newDateStr);
    if (!p) return;
    state.focusedDate = newDateStr;
    if (p.year !== state.viewYear || p.month !== state.viewMonth) {
      state.viewYear = p.year;
      state.viewMonth = p.month;
      loadCalendarData().then(() => {
        const button = els.calendarGrid.querySelector(`[data-date="${newDateStr}"]`);
        if (button) button.focus();
      });
      return;
    }
    renderUsageView();
    const targetBtn = els.calendarGrid.querySelector(`[data-date="${newDateStr}"]`);
    if (targetBtn) targetBtn.focus();
  }

  let calendarRequest = 0;
  async function loadCalendarData() {
    const request = ++calendarRequest;
    const start = formatDate(state.viewYear, state.viewMonth, 1);
    const end = formatDate(state.viewYear, state.viewMonth, new Date(state.viewYear, state.viewMonth, 0).getDate());
    const provenance = document.getElementById("calendarProvenance");
    state.loadStatus = "loading";
    state.errorMessage = "";
    provenance.textContent = "正在读取调用台账日历…";
    renderUsageView();

    try {
      let resp = await fetch(`/api/workbench/calendar?start=${start}&end=${end}`, { cache: "no-store" });
      let snapshot = false;
      if (request !== calendarRequest) return;
      if (resp.status === 404) {
        resp = await fetch("./calendar.json", { cache: "no-store" });
        snapshot = true;
      }
      if (request !== calendarRequest) return;
      if (!resp.ok) {
        provenance.textContent = snapshot ? "静态快照不可用。" : "台账日历读取失败，未用旧快照替代。";
        state.rawData = null;
        state.groups = [];
        state.loadStatus = resp.status === 404 ? "missing" : "error";
        state.errorMessage = `HTTP ${resp.status}`;
        syncSelectorsFromGroups();
        renderUsageView();
        return;
      }

      const data = await resp.json();
      if (request !== calendarRequest) return;
      if (!data || typeof data !== "object" || data.schema !== 1 ||
          typeof data.project !== "string" || !data.project.trim() || !Array.isArray(data.days)) {
        provenance.textContent = "日历数据格式不符合要求。";
        state.rawData = null;
        state.groups = [];
        state.loadStatus = "error";
        state.errorMessage = "calendar.json 缺少有效的 days 数组";
        syncSelectorsFromGroups();
        renderUsageView();
        return;
      }

      state.rawData = data;
      state.fullProjectPath = typeof data.project === "string" ? data.project : "";
      state.projectName = extractShortProjectName(data.project);
      state.groups = extractSupportedGroups(data);
      syncSelectorsFromGroups();

      const excluded = data.excluded_counts || {};
      const excludedTotal = Object.values(excluded).reduce((sum, value) => sum + (Number.isInteger(value) ? value : 0), 0);
      provenance.textContent = snapshot ? "静态快照 calendar.json：不代表当前实时调用。" :
        `来自当前项目调用台账，按调用登记时刻归入新加坡时间；排除 ${excludedTotal} 条导入、进行中或范围外记录。${data.note || "仅覆盖已接入的调用，不代表模型质量或剩余额度。"}`;
      provenance.title = snapshot ? "" : JSON.stringify(excluded);

      if (data.days.length === 0 || state.groups.length === 0) {
        state.loadStatus = "empty";
        renderUsageView();
        return;
      }

      state.loadStatus = "ok";

      // If current view month has no days in data, jump to end/start month of data on initial load
      const hasDaysInViewMonth = data.days.some((d) => {
        const p = parseDate(d && d.date);
        return p && p.year === state.viewYear && p.month === state.viewMonth;
      });
      if (!hasDaysInViewMonth) {
        const anchor = parseDate(data.end) || parseDate(data.days[data.days.length - 1].date);
        if (anchor) {
          state.viewYear = anchor.year;
          state.viewMonth = anchor.month;
          state.focusedDate = formatDate(anchor.year, anchor.month, anchor.day);
        }
      }

      renderUsageView();
    } catch (err) {
      if (request !== calendarRequest) return;
      provenance.textContent = "台账日历读取失败，未用旧快照替代。";
      state.rawData = null;
      state.groups = [];
      state.loadStatus = "error";
      state.errorMessage = err && err.message ? err.message : "无法读取 calendar.json";
      syncSelectorsFromGroups();
      renderUsageView();
    }
  }

  // Event bindings
  els.openSidebarBtn.addEventListener("click", () => setSidebarOpen(true));
  els.closeSidebarBtn.addEventListener("click", () => setSidebarOpen(false));
  els.sidebarBackdrop.addEventListener("click", () => setSidebarOpen(false));

  els.navItems.forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  // Project identity may change when calendar.json is reloaded: drop stale ledger
  // rows immediately, then re-validate against the new project path.
  const reloadCalendarAndCalls = () => {
    clearCallsData();
    state.callsStatus = "loading";
    renderCallsSection();
    return loadCalendarData().then(loadCallsData).catch(() => loadCallsData());
  };
  els.reloadDataBtn.addEventListener("click", reloadCalendarAndCalls);
  els.emptyRetryBtn.addEventListener("click", reloadCalendarAndCalls);

  els.prevMonthBtn.addEventListener("click", () => shiftMonth(-1));
  els.nextMonthBtn.addEventListener("click", () => shiftMonth(1));
  els.currentMonthBtn.addEventListener("click", jumpToCurrentMonth);

  els.agentSelect.addEventListener("change", () => {
    state.selectedAgent = els.agentSelect.value;
    updateModelOptions();
    renderUsageView();
  });

  els.modelSelect.addEventListener("change", () => {
    state.selectedModel = els.modelSelect.value;
    updateMetricOptions();
    renderUsageView();
  });

  els.metricSelect.addEventListener("change", () => {
    state.selectedMetric = els.metricSelect.value;
    renderUsageView();
  });

  els.toggleAllHoursBtn.addEventListener("click", () => {
    state.showOnlyRecordedHours = !state.showOnlyRecordedHours;
    renderDetailPanel();
  });

  // Keyboard navigation on calendar grid
  els.calendarGrid.addEventListener("keydown", (e) => {
    const target = e.target.closest(".day-cell");
    if (!target) return;
    const current = target.dataset.date;
    if (!current) return;

    switch (e.key) {
      case "ArrowLeft":
        e.preventDefault();
        moveCalendarFocus(addDays(current, -1));
        break;
      case "ArrowRight":
        e.preventDefault();
        moveCalendarFocus(addDays(current, 1));
        break;
      case "ArrowUp":
        e.preventDefault();
        moveCalendarFocus(addDays(current, -7));
        break;
      case "ArrowDown":
        e.preventDefault();
        moveCalendarFocus(addDays(current, 7));
        break;
      case "PageUp":
        e.preventDefault();
        shiftMonth(-1);
        break;
      case "PageDown":
        e.preventDefault();
        shiftMonth(1);
        break;
      case "Home":
        e.preventDefault();
        moveCalendarFocus(formatDate(state.viewYear, state.viewMonth, 1));
        break;
      case "End": {
        e.preventDefault();
        const lastDay = new Date(state.viewYear, state.viewMonth, 0).getDate();
        moveCalendarFocus(formatDate(state.viewYear, state.viewMonth, lastDay));
        break;
      }
      case "Enter":
      case " ":
        e.preventDefault();
        state.selectedDate = current;
        renderUsageView();
        break;
      default:
        break;
    }
  });

  // Escape closes narrow-screen sidebar or selected date detail
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (els.sidebar.classList.contains("is-open")) {
        setSidebarOpen(false);
        els.openSidebarBtn.focus();
      } else if (state.activeView === "usage" && state.selectedDate) {
        state.selectedDate = null;
        renderUsageView();
        const focusedBtn = els.calendarGrid.querySelector(`[data-date="${state.focusedDate}"]`);
        if (focusedBtn) focusedBtn.focus();
      }
    }
  });

  const TASK_STATE_LABELS = {
    queued: "待领取",
    running: "执行中",
    review: "待复审",
    accepted: "已验收",
    blocked: "受阻",
    cancelled: "已取消"
  };

  function taskStateClass(st) {
    if (st === "accepted") return "is-ok";
    if (st === "blocked" || st === "cancelled") return "is-error";
    if (st === "running" || st === "review") return "is-warning";
    return "is-neutral";
  }

  // ---- Task creation form ----

  function splitNonEmptyLines(text) {
    return String(text || "")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
  }

  function isSafeRelativePath(pathValue) {
    if (!pathValue) return false;
    if (/^[a-zA-Z]:/.test(pathValue)) return false; // drive letter
    if (pathValue.startsWith("/") || pathValue.startsWith("\\")) return false; // absolute
    const segments = pathValue.split(/[\\/]+/);
    if (segments.some((seg) => seg === "" || seg === "." || seg === "..")) return false;
    return true;
  }

  function setFieldError(errorEl, inputEl, message) {
    if (errorEl) errorEl.textContent = message || "";
    if (inputEl) inputEl.setAttribute("aria-invalid", message ? "true" : "false");
  }

  function readTaskFormValues() {
    return {
      title: (els.taskTitleInput.value || "").trim(),
      goal: (els.taskGoalInput.value || "").trim(),
      filesRaw: els.taskFilesInput.value || "",
      acceptanceRaw: els.taskAcceptanceInput.value || ""
    };
  }

  function validateTaskForm(values) {
    const errors = { title: "", goal: "", files: "", acceptance: "" };

    if (!values.title) {
      errors.title = "请填写标题。";
    } else if (values.title.length > 160) {
      errors.title = "标题不能超过 160 字符。";
    }

    if (!values.goal) {
      errors.goal = "请填写任务目标。";
    } else if (values.goal.length > 8000) {
      errors.goal = "目标不能超过 8000 字符。";
    }

    const files = splitNonEmptyLines(values.filesRaw);
    if (files.length === 0) {
      errors.files = "请至少填写 1 个文件路径（每行一个）。";
    } else if (files.length > 30) {
      errors.files = `文件路径最多 30 个，当前 ${files.length} 个。`;
    } else {
      const bad = files.filter((f) => !isSafeRelativePath(f));
      if (bad.length > 0) {
        errors.files = `以下路径不是合法的项目相对路径：${bad.slice(0, 3).join("、")}${bad.length > 3 ? " 等" : ""}`;
      } else {
        const dup = files.filter((f, idx) => files.indexOf(f) !== idx);
        if (dup.length > 0) {
          errors.files = `存在重复路径：${dup.slice(0, 3).join("、")}`;
        }
      }
    }

    const acceptance = splitNonEmptyLines(values.acceptanceRaw);
    if (acceptance.length === 0) {
      errors.acceptance = "请至少填写 1 条验收条件。";
    } else if (acceptance.length > 20) {
      errors.acceptance = `验收条件最多 20 条，当前 ${acceptance.length} 条。`;
    } else {
      const tooLongIdx = acceptance.findIndex((item) => item.length > 500);
      if (tooLongIdx >= 0) {
        errors.acceptance = `第 ${tooLongIdx + 1} 条验收条件超过 500 字符。`;
      }
    }

    return {
      errors,
      ok: !errors.title && !errors.goal && !errors.files && !errors.acceptance,
      files,
      acceptance
    };
  }

  function formFingerprint(values) {
    return JSON.stringify([
      values.title,
      values.goal,
      splitNonEmptyLines(values.filesRaw),
      splitNonEmptyLines(values.acceptanceRaw)
    ]);
  }

  function ensureRequestId(fingerprint) {
    if (!state.taskFormRequestId || state.taskFormFingerprint !== fingerprint) {
      state.taskFormRequestId = crypto.randomUUID();
      state.taskFormFingerprint = fingerprint;
    }
    return state.taskFormRequestId;
  }

  function setTaskFormSubmitting(submitting) {
    state.taskFormSubmitting = submitting;
    if (els.taskCreateSubmitBtn) {
      els.taskCreateSubmitBtn.disabled = submitting;
      els.taskCreateSubmitBtn.textContent = submitting ? "提交中…" : "提交任务";
    }
    if (els.taskCreateForm) els.taskCreateForm.setAttribute("aria-busy", String(submitting));
    if (els.taskCreateCancelBtn) els.taskCreateCancelBtn.disabled = submitting;
    if (els.taskCreateOpenBtn) els.taskCreateOpenBtn.disabled = submitting;
  }

  function setTaskFormOpen(open) {
    state.taskFormOpen = open;
    if (els.taskCreateForm) els.taskCreateForm.hidden = !open;
    if (els.taskCreateOpenBtn) {
      els.taskCreateOpenBtn.setAttribute("aria-expanded", String(open));
      els.taskCreateOpenBtn.textContent = open ? "收起表单" : "新建任务";
    }
    if (!open) {
      hideTaskStatusMsg();
      return;
    }
  }

  // Visible feedback lives OUTSIDE the (collapsible) form so it can never be
  // hidden together with the form when a submit finishes. Two separate nodes:
  // the error line is tied to form validation/request failures (kept visible
  // with the retained content), the status line reports success.
  function showTaskStatusMsg(text) {
    if (!els.taskCreateStatusMsg) return;
    els.taskCreateStatusMsg.textContent = text || "";
    els.taskCreateStatusMsg.hidden = !text;
  }

  function hideTaskStatusMsg() {
    if (!els.taskCreateStatusMsg) return;
    els.taskCreateStatusMsg.textContent = "";
    els.taskCreateStatusMsg.hidden = true;
  }

  function showTaskErrorMsg(text) {
    if (!els.taskCreateErrorMsg) return;
    els.taskCreateErrorMsg.textContent = text || "";
  }

  function hideTaskErrorMsg() {
    if (!els.taskCreateErrorMsg) return;
    els.taskCreateErrorMsg.textContent = "";
  }

  function clearTaskFormErrors() {
    setFieldError(els.taskTitleError, els.taskTitleInput, "");
    setFieldError(els.taskGoalError, els.taskGoalInput, "");
    setFieldError(els.taskFilesError, els.taskFilesInput, "");
    setFieldError(els.taskAcceptanceError, els.taskAcceptanceInput, "");
  }

  function resetTaskForm() {
    els.taskTitleInput.value = "";
    els.taskGoalInput.value = "";
    els.taskFilesInput.value = "";
    els.taskAcceptanceInput.value = "";
    clearTaskFormErrors();
    hideTaskErrorMsg();
    state.taskFormRequestId = null;
    state.taskFormFingerprint = "";
  }

  async function submitTaskForm() {
    if (state.taskFormSubmitting) return;

    const values = readTaskFormValues();
    const result = validateTaskForm(values);
    clearTaskFormErrors();
    setFieldError(els.taskTitleError, els.taskTitleInput, result.errors.title);
    setFieldError(els.taskGoalError, els.taskGoalInput, result.errors.goal);
    setFieldError(els.taskFilesError, els.taskFilesInput, result.errors.files);
    setFieldError(els.taskAcceptanceError, els.taskAcceptanceInput, result.errors.acceptance);

    hideTaskStatusMsg();
    hideTaskErrorMsg();

    if (!result.ok) {
      showTaskErrorMsg("请先修正表单中的错误。");
      const firstInvalid = [
        [result.errors.title, els.taskTitleInput],
        [result.errors.goal, els.taskGoalInput],
        [result.errors.files, els.taskFilesInput],
        [result.errors.acceptance, els.taskAcceptanceInput]
      ].find(([msg]) => msg);
      if (firstInvalid && firstInvalid[1]) firstInvalid[1].focus();
      return;
    }

    const fingerprint = formFingerprint(values);
    const requestId = ensureRequestId(fingerprint);

    setTaskFormSubmitting(true);
    showTaskErrorMsg("正在提交任务…");

    try {
      const resp = await fetch("/api/workbench/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          request_id: requestId,
          title: values.title,
          goal: values.goal,
          files: result.files,
          acceptance: result.acceptance
        })
      });

      let data = null;
      try {
        data = await resp.json();
      } catch (_err) {
        data = null;
      }

      if (resp.status === 201 && data && data.ok && data.task) {
        const newTaskId = data.task.id;
        resetTaskForm();
        setTaskFormSubmitting(false);
        setTaskFormOpen(false);
        state.taskCreateSuccessMsg = "已创建，等待 Agent 领取";
        if (newTaskId) state.selectedTaskId = newTaskId;
        await loadWorkbenchData();
        if (newTaskId) {
          state.selectedTaskId = newTaskId;
          renderWorkbenchViews();
        }
        showTaskStatusMsg(state.taskCreateSuccessMsg);
        if (els.taskCreateOpenBtn) els.taskCreateOpenBtn.focus();
        return;
      }

      const errorText =
        data && typeof data.error === "string" && data.error
          ? data.error
          : `提交失败（HTTP ${resp.status}）`;
      setTaskFormSubmitting(false);
      showTaskErrorMsg(`${errorText} 表单内容已保留，可再次提交（同一内容沿用同一 request_id，不会自动重试）。`);
    } catch (err) {
      setTaskFormSubmitting(false);
      showTaskErrorMsg(
        `请求失败：${err && err.message ? err.message : "网络错误"}，表单内容已保留，可再次提交（不会自动重试）。`
      );
    }
  }

  function buildClaimInstruction(task) {
    const projectPath = state.fullProjectPath || "";
    const title = (task.body && task.body.title) || task.id;
    const body = task.body || {};
    const files = Array.isArray(body.files) ? body.files : [];
    const acceptance = Array.isArray(body.acceptance) ? body.acceptance : [];
    const isQueued = task.state === "queued";

    const lines = [];
    lines.push("# 任务信息（只读展示）");
    lines.push(`任务 ID：${task.id}`);
    lines.push(`任务标题：${title}`);
    lines.push(`当前状态：${TASK_STATE_LABELS[task.state] || task.state || "未知"}`);
    lines.push(`绑定项目路径：${projectPath || "（未获取到项目路径，请以工作台 status 返回为准）"}`);
    lines.push(`白名单文件：${files.length} 个`);
    if (files.length > 0) {
      files.forEach((f) => lines.push(`  - ${f}`));
    }
    lines.push("");
    if (isQueued) {
      lines.push("领取步骤（请先在 Antigravity 原生界面手动新建对话并切换到上述项目；本页不会自动启动或唤醒任何模型）：");
      lines.push("1. 调用 workbench_status，核对返回的 project 与上面的绑定项目路径一致；");
      lines.push(`2. 调用 workbench_get 读取任务，任务 ID 使用完整值 ${task.id}；`);
      lines.push("3. 调用 workbench_claim 领取该任务（若已被他人领取会失败，不得重复派发）；");
      lines.push("4. 如需项目资料，调用 workbench_context_plan(task_id)，再按返回的路径和两个哈希调用 workbench_context_read；只读所需来源，避免扫描全库。新增工具需原生应用重载 MCP 后确认可用。");
      lines.push("5. 仅在白名单文件内修改，完成后调用 workbench_submit 回传结果并等待主脑复审。");
    } else {
      lines.push("该任务当前不是待领取状态，不得重复派发或重复领取；此处仅保留任务信息用于追溯。");
    }
    if (acceptance.length > 0) {
      lines.push("");
      lines.push("验收条件：");
      acceptance.forEach((item, idx) => lines.push(`${idx + 1}. ${item}`));
    }
    return lines.join("\n");
  }

  function renderClaimBox(task) {
    if (!task) {
      els.taskClaimBox.hidden = true;
      return;
    }
    els.taskClaimBox.hidden = false;
    els.taskClaimText.textContent = buildClaimInstruction(task);

    const st = task.state;
    els.taskClaimStatePill.className = "status-pill " + taskStateClass(st);
    els.taskClaimStatePill.textContent = TASK_STATE_LABELS[st] || st || "未知状态";

    if (st === "queued") {
      els.taskClaimHint.textContent = "当前任务处于待领取状态，可由一个 Agent 按下方步骤领取；请勿多人重复派发。";
    } else if (st === "running") {
      els.taskClaimHint.textContent = "该任务已被领取并执行中，不得再次派发或重复领取；此处仅展示任务信息。";
    } else if (st === "review") {
      els.taskClaimHint.textContent = "该任务已提交，等待主脑复审，不得重复派发；此处仅展示任务信息。";
    } else if (st === "accepted") {
      els.taskClaimHint.textContent = "该任务已验收，不得重复派发；此处仅保留任务信息用于追溯。";
    } else if (st === "blocked") {
      els.taskClaimHint.textContent = "该任务受阻，需先按恢复流程处理，不得直接重复派发。";
    } else if (st === "cancelled") {
      els.taskClaimHint.textContent = "该任务已取消，不得重复派发；此处仅保留任务信息用于追溯。";
    } else {
      els.taskClaimHint.textContent = "当前状态不提供领取建议，不得重复派发。";
    }
  }

  function renderWorkbenchViews() {
    const counts = state.workbenchCounts || {};
    const summaryText = `待领取 ${counts.queued || 0} / 执行中 ${counts.running || 0} / 待复审 ${counts.review || 0} / 已验收 ${counts.accepted || 0} / 受阻 ${counts.blocked || 0} / 已取消 ${counts.cancelled || 0}`;

    if (els.projectWorkbenchStatus) {
      if (state.workbenchConnected) {
        els.projectWorkbenchStatus.innerHTML = '<span class="status-pill is-ok">已连接</span> 本地工作台服务在线（127.0.0.1）';
      } else {
        els.projectWorkbenchStatus.innerHTML = '<span class="status-pill is-unconnected">静态预览</span> 未连接工作台接口（仅展示日历原型）';
      }
    }
    if (els.projectTaskSummary) {
      els.projectTaskSummary.textContent = state.workbenchConnected ? summaryText : "未连接本地工作台服务";
    }

    if (els.tasksDisconnectedState && els.tasksConnectedLayout) {
      els.tasksDisconnectedState.hidden = state.workbenchConnected;
      els.tasksConnectedLayout.hidden = !state.workbenchConnected;
    }

    if (!state.workbenchConnected) {
      if (els.taskCreateOpenBtn) {
        els.taskCreateOpenBtn.disabled = true;
        els.taskCreateOpenBtn.setAttribute("aria-expanded", "false");
      }
      if (els.taskCreateForm) els.taskCreateForm.hidden = true;
      state.taskFormOpen = false;
    } else if (els.taskCreateOpenBtn && !state.taskFormSubmitting) {
      els.taskCreateOpenBtn.disabled = false;
    }

    if (state.workbenchConnected && els.tasksList) {
      if (els.tasksCountBar) {
        els.tasksCountBar.innerHTML = `<span class="summary-metric">共 <strong>${state.workbenchTasks.length}</strong> 项任务（${summaryText}）</span>`;
      }
      els.tasksList.innerHTML = "";
      if (state.workbenchTasks.length === 0) {
        const empty = document.createElement("p");
        empty.className = "empty-desc";
        empty.textContent = "当前项目暂无排队或历史任务。";
        els.tasksList.appendChild(empty);
      } else {
        state.workbenchTasks.forEach((task) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "task-card" + (task.id === state.selectedTaskId ? " is-selected" : "");
          const top = document.createElement("div");
          top.className = "task-card-top";
          const title = document.createElement("span");
          title.className = "task-card-title";
          title.textContent = (task.body && task.body.title) || task.id;
          const pill = document.createElement("span");
          pill.className = "status-pill " + taskStateClass(task.state);
          pill.textContent = TASK_STATE_LABELS[task.state] || task.state;
          top.append(title, pill);

          const meta = document.createElement("div");
          meta.className = "task-card-meta";
          const filesCount = task.body && Array.isArray(task.body.files) ? task.body.files.length : 0;
          meta.textContent = `ID: ${task.id.slice(0, 12)} · 执行者: ${task.worker || "未领取"} · 白名单文件: ${filesCount}`;
          btn.append(top, meta);
          btn.addEventListener("click", () => {
            state.selectedTaskId = task.id;
            renderWorkbenchViews();
          });
          els.tasksList.appendChild(btn);
        });
      }

      const selected = state.workbenchTasks.find((t) => t.id === state.selectedTaskId) || null;
      if (!selected) {
        els.taskDetailEmpty.hidden = false;
        els.taskDetailContent.hidden = true;
        if (els.taskClaimBox) els.taskClaimBox.hidden = true;
      } else {
        els.taskDetailEmpty.hidden = true;
        els.taskDetailContent.hidden = false;
        els.taskDetailTitle.textContent = (selected.body && selected.body.title) || selected.id;
        els.taskDetailMeta.textContent = `任务 ID: ${selected.id} · 执行者: ${selected.worker || "未领取"}`;
        els.taskDetailStatePill.className = "status-pill " + taskStateClass(selected.state);
        els.taskDetailStatePill.textContent = TASK_STATE_LABELS[selected.state] || selected.state;

        els.taskDetailBody.innerHTML = "";
        const addBlock = (label, content, isList) => {
          const box = document.createElement("div");
          box.className = "task-detail-block";
          const strong = document.createElement("strong");
          strong.textContent = label;
          box.appendChild(strong);
          if (isList && Array.isArray(content)) {
            const ul = document.createElement("ul");
            content.forEach((item) => {
              const li = document.createElement("li");
              li.textContent = String(item);
              ul.appendChild(li);
            });
            box.appendChild(ul);
          } else {
            const p = document.createElement("div");
            p.textContent = content || "—";
            box.appendChild(p);
          }
          els.taskDetailBody.appendChild(box);
        };

        addBlock("目标", selected.body && selected.body.goal, false);
        addBlock("白名单文件", (selected.body && selected.body.files) || [], true);
        addBlock("验收条件", (selected.body && selected.body.acceptance) || [], true);
        if (selected.result && selected.result.summary) {
          addBlock("回传摘要", selected.result.summary, false);
        }
        if (selected.review) {
          addBlock("独立复审结论", `${selected.review.verdict || ""}：${selected.review.independent_evidence || ""}`, false);
        }
        const history = selected.body && selected.body.recovery_history;
        if (Array.isArray(history) && history.length > 0) {
          addBlock("恢复记录", history.map((h) => `${h.at} [${h.from_state} -> ${h.action}] ${h.reason}`), true);
        }
        renderContextAudit(selected.id);

        const canRecover = selected.state === "running" || selected.state === "blocked";
        els.taskRecoverBox.hidden = !canRecover;
        if (els.taskRecoverMsg) els.taskRecoverMsg.textContent = "";
        renderClaimBox(selected);
      }
    }

    if (els.handoffSummaryBox && els.handoffStatusPill && els.handoffCopyBtn) {
      if (state.handoffSnapshot && state.handoffSnapshot.summary_text) {
        els.handoffStatusPill.className = "status-pill is-ok";
        els.handoffStatusPill.textContent = "已生成";
        els.handoffSummaryBox.textContent = state.handoffSnapshot.summary_text +
          (state.handoffSnapshot.sha256 ? `\n快照 SHA-256：${state.handoffSnapshot.sha256}` : "");
        els.handoffCopyBtn.disabled = false;
      } else {
        els.handoffStatusPill.className = "status-pill is-unconnected";
        els.handoffStatusPill.textContent = "未连接服务";
        els.handoffSummaryBox.textContent = "未连接本地工作台服务（/api/workbench/handoff），请通过 project_connector.py ui 启动后再生成可校验交接摘要。";
        els.handoffCopyBtn.disabled = true;
      }
    }
  }

  function renderContextAudit(taskId) {
    const box = document.createElement("section");
    box.className = "task-detail-block context-audit";
    const heading = document.createElement("strong");
    heading.textContent = "资料读取记录";
    const note = document.createElement("p");
    note.textContent = "仅记录经本项目上下文工具成功返回的读取；不代表模型实际理解，也不覆盖其他工具。字节数不等于 Token。";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = "查看读取记录";
    const output = document.createElement("div");
    output.setAttribute("aria-live", "polite");
    box.append(heading, note, button, output);
    els.taskDetailBody.appendChild(box);
    button.addEventListener("click", async () => {
      button.disabled = true;
      output.textContent = "正在读取审计元数据…";
      try {
        const response = await fetch(`/api/workbench/context-audit?task_id=${encodeURIComponent(taskId)}`, { cache: "no-store" });
        if (!response.ok) throw new Error("audit unavailable");
        const audit = await response.json();
        if (audit.task_id !== taskId || !Array.isArray(audit.loaded)) throw new Error("audit mismatch");
        if (!box.isConnected || state.selectedTaskId !== taskId) return;
        output.textContent = audit.loaded_total === 0 ? "尚无成功读取记录。" : `共 ${audit.loaded_total} 次成功读取，显示最近 ${audit.loaded.length} 条（上限 ${audit.loaded_limit}）。`;
        const list = document.createElement("ul");
        audit.loaded.forEach((read) => {
          const row = document.createElement("li");
          row.textContent = `${read.source}\n${callTimeText(read.recorded_at)} · ${read.bytes} 字节\n来源 SHA-256：${read.sha256}\n说明书 SHA-256：${read.brief_sha256}\n读取 ID：${read.id}`;
          list.appendChild(row);
        });
        output.appendChild(list);
        button.textContent = "刷新读取记录";
      } catch (_) {
        if (box.isConnected && state.selectedTaskId === taskId) output.textContent = "读取记录暂不可用，请确认服务版本后重试。";
      } finally {
        button.disabled = false;
      }
    });
  }

  async function loadWorkbenchData() {
    try {
      const [statusResp, handoffResp] = await Promise.all([
        fetch("/api/workbench/status", { cache: "no-store" }),
        fetch("/api/workbench/handoff", { cache: "no-store" })
      ]);
      if (!statusResp.ok) {
        state.workbenchConnected = false;
        state.workbenchTasks = [];
        state.workbenchCounts = {};
        state.handoffSnapshot = null;
        renderWorkbenchViews();
        return;
      }
      const statusData = await statusResp.json();
      state.workbenchConnected = Boolean(statusData && statusData.connected);
      state.workbenchTasks = Array.isArray(statusData.tasks) ? statusData.tasks : [];
      state.workbenchCounts = statusData.counts || {};
      if (statusData.project && !state.fullProjectPath) {
        state.fullProjectPath = statusData.project;
        state.projectName = extractShortProjectName(statusData.project);
      }
      if (!state.selectedTaskId && state.workbenchTasks.length > 0) {
        state.selectedTaskId = state.workbenchTasks[0].id;
      }
      state.handoffSnapshot = handoffResp.ok ? await handoffResp.json() : null;
      renderWorkbenchViews();
    } catch (_err) {
      state.workbenchConnected = false;
      state.workbenchTasks = [];
      state.workbenchCounts = {};
      state.handoffSnapshot = null;
      renderWorkbenchViews();
    }
  }

  async function recoverSelectedTask(action) {
    if (!state.selectedTaskId) return;
    const reason = (els.taskRecoverReason.value || "").trim();
    if (!reason) {
      els.taskRecoverMsg.textContent = "请先填写恢复原因。";
      return;
    }
    els.taskRecoverMsg.textContent = "正在提交恢复请求…";
    try {
      const resp = await fetch("/api/workbench/recover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: state.selectedTaskId, action, reason,
          expected_claim: (state.workbenchTasks.find((t) => t.id === state.selectedTaskId) || {}).claim })
      });
      const data = await resp.json();
      if (!resp.ok) {
        els.taskRecoverMsg.textContent = `操作被拒绝：${data.error || resp.status}`;
        return;
      }
      els.taskRecoverReason.value = "";
      els.taskRecoverMsg.textContent = action === "requeue" ? "已重新入队（等待领取）。" : "已取消该任务。";
      await loadWorkbenchData();
    } catch (err) {
      els.taskRecoverMsg.textContent = `请求失败：${err && err.message ? err.message : "网络错误"}`;
    }
  }

  // ---- Read-only call ledger (/api/workbench/calls) ----
  // Invariants: never sum observations into totals, never treat a finished
  // invocation as a quality pass, never rank models by native counts.
  // Missing / null renders as 未知; a real numeric 0 stays 0.

  const CALLS_LIMIT = 50;
  const UNKNOWN = "未知";

  const CALL_FIELD_LABELS = {
    task_id: "任务 ID",
    phase: "阶段",
    attempt: "尝试次数",
    agent: "Agent",
    model: "模型",
    usage_profile: "usage_profile",
    version: "版本",
    record_origin: "记录来源",
    outcome: "执行状态",
    duration_ms: "耗时",
    cost: "费用",
    provider_request_count: "供应商请求数"
  };

  const CALL_KNOWN_PHASES = ["plan", "implement", "review", "verify", "execute", "handoff"];

  const CALL_PHASE_LABELS = {
    calibration: "校准",
    repair: "整改",
    unknown: "未知",
    plan: "计划",
    implement: "实现",
    review: "复审",
    verify: "验证",
    execute: "执行",
    handoff: "交接"
  };

  const CALL_VERDICT_LABELS = {
    inconclusive: "证据不足",
    pass: "通过",
    passed: "通过",
    ok: "通过",
    approved: "通过",
    accepted: "通过",
    fail: "未通过",
    failed: "未通过",
    rejected: "未通过",
    changes_requested: "要求修改",
    pending: "待定"
  };

  const CALL_OBS_QUALITY_LABELS = {
    actual: "实测",
    estimated: "估算",
    unknown: "未知",
    reported: "上报",
    measured: "实测"
  };

  function callText(value) {
    if (value == null) return UNKNOWN;
    if (typeof value === "string") return value.trim() ? value : UNKNOWN;
    if (typeof value === "number") return Number.isFinite(value) ? String(value) : UNKNOWN;
    return UNKNOWN;
  }

  function callCount(value) {
    if (typeof value === "number" && Number.isFinite(value)) return formatNumber(value);
    if (typeof value === "string" && value.trim()) return value;
    return UNKNOWN;
  }

  function callModelLabel(model) {
    if (model == null || model === "") return UNKNOWN;
    return formatModelLabel(String(model));
  }

  function callAgentLabel(agent) {
    if (agent == null || agent === "") return UNKNOWN;
    return String(agent);
  }

  function callPhaseText(phase) {
    if (phase == null || phase === "") return UNKNOWN;
    const raw = String(phase);
    return CALL_PHASE_LABELS[raw] ? `${CALL_PHASE_LABELS[raw]}（${raw}）` : raw;
  }

  function callAttemptText(attempt) {
    if (attempt == null || attempt === "") return UNKNOWN;
    return `第 ${attempt} 次`;
  }

  function callOutcomeLabel(result) {
    if (result == null || typeof result !== "object") return "未终结";
    const raw = result.outcome;
    if (raw == null || raw === "") return UNKNOWN;
    return String(raw);
  }

  function callOutcomeClass(result) {
    if (result == null || typeof result !== "object") return "is-neutral";
    const raw = String(result.outcome || "").toLowerCase();
    if (raw === "success" || raw === "succeeded" || raw === "ok" || raw === "completed") return "is-ok";
    if (raw === "failed" || raw === "error" || raw === "failure") return "is-error";
    return "is-neutral";
  }

  function callVerdictLabel(review) {
    if (review == null || typeof review !== "object") return "未验收";
    const raw = review.verdict;
    if (raw == null || raw === "") return UNKNOWN;
    return CALL_VERDICT_LABELS[String(raw).toLowerCase()] || String(raw);
  }

  function callTimeText(recordedAt) {
    if (recordedAt == null || recordedAt === "") return UNKNOWN;
    const str = String(recordedAt);
    const date = new Date(str);
    if (Number.isNaN(date.getTime())) return str;
    return new Intl.DateTimeFormat("zh-CN", {timeZone:"Asia/Singapore",year:"numeric",
      month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false}).format(date) + "（新加坡）";
  }

  function compareProjectPath(a, b) {
    if (typeof a !== "string" || typeof b !== "string") return null;
    const na = a.trim().replace(/[\\/]+/g, "/").replace(/\/+$/, "");
    const nb = b.trim().replace(/[\\/]+/g, "/").replace(/\/+$/, "");
    if (!na || !nb) return null;
    // Path comparison on the local desktop is case-insensitive (Windows paths);
    // the connector serves on the same machine, so normalise to lower case.
    return na.toLowerCase() === nb.toLowerCase();
  }

  function callsPageCount() {
    const lim = state.callsLimit > 0 ? state.callsLimit : CALLS_LIMIT;
    if (!(state.callsTotal > 0)) return 0;
    return Math.ceil(state.callsTotal / lim);
  }

  function callsPageIndex() {
    const lim = state.callsLimit > 0 ? state.callsLimit : CALLS_LIMIT;
    return Math.floor(state.callsOffset / lim) + 1;
  }

  function renderCallsSection() {
    if (!els.callsSection) return;

    const status = state.callsStatus;
    const pill = els.callsStatusPill;
    pill.className = "status-pill";
    if (status === "loading") {
      pill.classList.add("is-neutral");
      pill.textContent = "读取中…";
    } else if (status === "loaded" || status === "empty") {
      pill.classList.add("is-ok");
      pill.textContent = status === "empty" ? "已连接 · 暂无记录" : "已连接 · 只读";
    } else if (status === "disconnected") {
      pill.classList.add("is-unconnected");
      pill.textContent = "未连接";
    } else if (status === "error") {
      pill.classList.add("is-error");
      pill.textContent = "读取失败";
    } else {
      pill.classList.add("is-neutral");
      pill.textContent = "等待加载";
    }

    const isLoading = status === "loading";
    if (els.callsRefreshBtn) {
      els.callsRefreshBtn.disabled = isLoading;
      els.callsRefreshBtn.textContent = isLoading ? "读取中…" : "刷新调用记录";
    }

    els.callsLoadingState.hidden = !isLoading;
    els.callsUnconnectedState.hidden = status !== "disconnected";
    els.callsEmptyState.hidden = status !== "empty";
    els.callsErrorState.hidden = status !== "error";
    if (status === "error") {
      els.callsErrorState.textContent = state.callsError || "读取调用记录失败。";
    } else {
      els.callsErrorState.textContent = "";
    }

    const showBody = status === "loaded" || status === "empty";
    els.callsBody.hidden = !showBody;

    els.callsRangeBar.textContent = buildCallsRangeText();

    const pageCount = callsPageCount();
    const hasPagination = showBody && pageCount > 1;
    const prevDisabled = !hasPagination || state.callsOffset <= 0;
    const nextDisabled = !hasPagination || state.callsOffset + state.callsLimit >= state.callsTotal;
    els.callsPrevBtn.disabled = prevDisabled;
    els.callsNextBtn.disabled = nextDisabled;
    if (showBody && pageCount > 1) {
      els.callsPageLabel.textContent = `第 ${callsPageIndex()} / ${pageCount} 页`;
    } else {
      els.callsPageLabel.textContent = "";
    }

    if (showBody) {
      renderCallsList();
      renderCallsDetail();
    } else {
      els.callsList.innerHTML = "";
    }

    els.callsSection.setAttribute("aria-busy", String(isLoading));
  }

  function buildCallsRangeText() {
    const total = state.callsTotal;
    const shown = Array.isArray(state.calls) ? state.calls.length : 0;
    if (state.callsStatus === "loading") return "正在读取项目调用台账…";
    if (state.callsStatus === "disconnected") return "未连接工作台服务，无法读取调用记录。";
    if (state.callsStatus === "error") return "读取失败，未展示任何旧记录。";
    if (state.callsStatus === "empty") return "项目共 0 条调用记录。";
    if (!(total > 0)) return "未获取到调用总数。";
    if (shown === 0) {
      return state.callsOffset > 0
        ? "当前页没有记录（可能已超出最新数据范围），请返回上一页或刷新。"
        : "本页无记录。";
    }
    const start = state.callsOffset + 1;
    const end = state.callsOffset + shown;
    if (shown < total) {
      return `展示第 ${start}–${end} 条，项目共 ${total} 条（最新在前，每页 ${CALLS_LIMIT} 条）。`;
    }
    return `展示全部 ${total} 条调用记录（第 ${start}–${end} 条）。`;
  }

  function buildCallsChip(labelText, valueText) {
    const chip = document.createElement("span");
    chip.className = "call-chip";
    const label = document.createElement("span");
    label.className = "call-chip-label";
    label.textContent = labelText;
    const value = document.createElement("span");
    value.className = "call-chip-value";
    value.textContent = valueText;
    chip.append(label, value);
    return chip;
  }

  function buildCallsPill(text, cls) {
    const pill = document.createElement("span");
    pill.className = "status-pill " + (cls || "is-neutral");
    pill.textContent = text;
    return pill;
  }

  function renderCallsList() {
    const list = els.callsList;
    list.innerHTML = "";
    const calls = Array.isArray(state.calls) ? state.calls : [];

    if (calls.length === 0) {
      const li = document.createElement("li");
      li.className = "calls-list-empty";
      li.textContent = "当前页没有可展示的调用记录。";
      list.appendChild(li);
      return;
    }

    const fragment = document.createDocumentFragment();
    calls.forEach((call) => {
      const meta = (call && call.metadata) || {};
      const result = call && call.result != null ? call.result : null;
      const review = call && call.review != null ? call.review : null;

      const li = document.createElement("li");
      li.className = "calls-list-item";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "call-card" + (call && call.id === state.selectedCallId ? " is-selected" : "");
      if (call && call.id === state.selectedCallId) btn.setAttribute("aria-current", "true");

      const top = document.createElement("div");
      top.className = "call-card-top";
      const timeEl = document.createElement("span");
      timeEl.className = "call-time";
      timeEl.textContent = callTimeText(call && call.recorded_at);
      const pills = document.createElement("span");
      pills.className = "call-card-pills";
      pills.append(
        buildCallsPill(callOutcomeLabel(result), callOutcomeClass(result)),
        buildCallsPill("验收：" + callVerdictLabel(review), review == null ? "is-unconnected" : "is-neutral")
      );
      top.append(timeEl, pills);

      const chips = document.createElement("div");
      chips.className = "call-card-chips";
      chips.append(buildCallsChip("模型", callModelLabel(meta.model)));
      const agentChip = buildCallsChip("Agent", callAgentLabel(meta.agent));
      agentChip.classList.add("call-chip-basis");
      chips.append(agentChip);
      chips.append(buildCallsChip("阶段", callPhaseText(meta.phase)));
      chips.append(buildCallsChip("尝试", callAttemptText(meta.attempt)));
      chips.append(buildCallsChip("耗时", durationText(result)));

      btn.append(top, chips);

      const ariaParts = [
        callTimeText(call && call.recorded_at),
        "模型 " + callModelLabel(meta.model),
        "Agent " + callAgentLabel(meta.agent),
        "阶段 " + callPhaseText(meta.phase),
        "尝试 " + callAttemptText(meta.attempt),
        "执行状态 " + callOutcomeLabel(result),
        "验收 " + callVerdictLabel(review),
        "耗时 " + durationText(result)
      ];
      btn.setAttribute("aria-label", ariaParts.join("，"));

      btn.addEventListener("click", () => {
        state.selectedCallId = call.id;
        renderCallsSection();
        const detailHead = els.callsDetailContent.querySelector(".calls-detail-head");
        if (detailHead) detailHead.focus({ preventScroll: true });
      });

      li.appendChild(btn);
      fragment.appendChild(li);
    });
    list.appendChild(fragment);
  }

  function durationText(result) {
    if (result == null || typeof result !== "object") return UNKNOWN;
    const ms = result.duration_ms;
    if (typeof ms !== "number" || !Number.isFinite(ms)) return UNKNOWN;
    if (ms < 1000) return `${Math.round(ms)} ms`;
    return `${(ms / 1000).toFixed(2)} 秒（${Math.round(ms)} ms）`;
  }

  function renderCallsDetail() {
    const selected = (state.calls || []).find((c) => c && c.id === state.selectedCallId) || null;
    if (!selected) {
      els.callsDetailEmpty.hidden = false;
      els.callsDetailContent.hidden = true;
      return;
    }
    els.callsDetailEmpty.hidden = true;
    els.callsDetailContent.hidden = false;

    const meta = selected.metadata || {};
    const result = selected.result != null ? selected.result : null;
    const review = selected.review != null ? selected.review : null;

    els.callsDetailTitle.textContent = `${callModelLabel(meta.model)} · ${callAgentLabel(meta.agent)}`;
    els.callsDetailMeta.textContent = `${callTimeText(selected.recorded_at)} · ${callPhaseText(meta.phase)} · ${callAttemptText(meta.attempt)} · 执行状态：${callOutcomeLabel(result)} · 耗时：${durationText(result)}`;
    els.callsDetailId.textContent = `call_id: ${callText(selected.id)}`;

    // Flags: record_origin / termination / verdict. Kept visually separate from
    // execution outcome so "finished" is never read as "quality passed".
    els.callsDetailFlags.innerHTML = "";
    const origin = meta.record_origin;
    if (origin != null && origin !== "") {
      const imp = /import/i.test(String(origin));
      els.callsDetailFlags.append(
        buildCallsPill(imp ? `历史导入（${origin}）` : `记录来源：${origin}`, imp ? "is-warn" : "is-neutral"),
        buildTextNote(imp ? "该条目为历史导入的已埋点记录，非本次实时调用。" : "该条目为埋点实时记录。")
      );
    } else {
      els.callsDetailFlags.append(buildCallsPill("历史导入标记：未知", "is-unconnected"));
    }
    els.callsDetailFlags.append(
      buildCallsPill(result == null ? "未终结（result 缺失）" : "已终结", result == null ? "is-warn" : "is-neutral"),
      buildCallsPill(review == null ? "未验收（review 缺失）" : "独立验收：" + callVerdictLabel(review), review == null ? "is-warn" : "is-unconnected")
    );

    const body = els.callsDetailBody;
    body.innerHTML = "";

    // Identity / metadata block
    const metaBlock = document.createElement("div");
    metaBlock.className = "task-detail-block calls-detail-block";
    const metaStrong = document.createElement("strong");
    metaStrong.textContent = "标识与版本";
    metaBlock.appendChild(metaStrong);
    const metaList = document.createElement("dl");
    metaList.className = "calls-kv-list";
    [
      ["task_id", callText(meta.task_id)],
      ["call_id", callText(selected.id)],
      ["版本", callText(meta.version)],
      ["usage_profile", callText(meta.usage_profile)],
      ["模型", callModelLabel(meta.model)],
      ["执行入口（Agent）", callAgentLabel(meta.agent)],
      ["阶段", callPhaseText(meta.phase)],
      ["尝试", callAttemptText(meta.attempt)],
      ["记录时间", callTimeText(selected.recorded_at)]
    ].forEach(([k, v]) => {
      const dt = document.createElement("dt");
      dt.textContent = CALL_DT_LABELS[k] || CALL_FIELD_LABELS[k] || k;
      const dd = document.createElement("dd");
      dd.textContent = v;
      if (k === "task_id" || k === "call_id") dd.className = "calls-mono";
      metaList.append(dt, dd);
    });
    metaBlock.appendChild(metaList);
    body.appendChild(metaBlock);

    // Execution result block
    const execBlock = document.createElement("div");
    execBlock.className = "task-detail-block calls-detail-block";
    const execStrong = document.createElement("strong");
    execStrong.textContent = "执行结果（与质量验收分离）";
    execBlock.appendChild(execStrong);
    if (result == null) {
      const p = document.createElement("p");
      p.className = "calls-note";
      p.textContent = "result 缺失：该调用尚未终结，执行状态、耗时与计数均为未知。";
      execBlock.appendChild(p);
    } else {
      const execList = document.createElement("dl");
      execList.className = "calls-kv-list";
      [
        ["执行状态", callOutcomeLabel(result)],
        ["耗时", durationText(result)],
        ["费用", result.cost == null ? UNKNOWN : callCount(result.cost)],
        ["供应商请求数", result.provider_request_count == null ? UNKNOWN : callCount(result.provider_request_count)]
      ].forEach(([k, v]) => {
        const dt = document.createElement("dt");
        dt.textContent = k;
        const dd = document.createElement("dd");
        dd.textContent = v;
        execList.append(dt, dd);
      });
      execBlock.appendChild(execList);
    }
    body.appendChild(execBlock);

    // Observations block: each one shown separately, never aggregated
    const obsBlock = document.createElement("div");
    obsBlock.className = "task-detail-block calls-detail-block";
    const obsStrong = document.createElement("strong");
    obsStrong.textContent = "分项观测（逐项展示，不求和）";
    obsBlock.appendChild(obsStrong);
    const observations = result && Array.isArray(result.observations) ? result.observations : [];
    if (observations.length === 0) {
      const p = document.createElement("p");
      p.className = "calls-note";
      p.textContent = result == null ? "未终结，无分项观测。" : "该调用未提供分项观测。";
      obsBlock.appendChild(p);
    } else {
      const ul = document.createElement("ul");
      ul.className = "calls-obs-list";
      observations.forEach((obs) => {
        const li = document.createElement("li");
        li.className = "calls-obs-item";
        const nameEl = document.createElement("span");
        nameEl.className = "calls-obs-metric";
        nameEl.textContent = obs && obs.metric != null ? String(obs.metric) : UNKNOWN;
        const valEl = document.createElement("span");
        valEl.className = "calls-obs-value";
        valEl.textContent = obs && obs.value != null ? callCount(obs.value) : UNKNOWN;
        const qRaw = obs && obs.quality != null ? String(obs.quality) : "";
        const qEl = document.createElement("span");
        qEl.className = "calls-obs-quality";
        qEl.textContent = qRaw ? CALL_OBS_QUALITY_LABELS[qRaw.toLowerCase()] || qRaw : UNKNOWN;
        const srcEl = document.createElement("span");
        srcEl.className = "calls-obs-source";
        srcEl.textContent = obs && obs.source != null && obs.source !== "" ? String(obs.source) : UNKNOWN;
        li.append(nameEl, valEl, qEl, srcEl);
        if (obs && obs.id != null) li.title = "observation id: " + String(obs.id);
        ul.appendChild(li);
      });
      obsBlock.appendChild(ul);
      const p = document.createElement("p");
      p.className = "calls-note";
      p.textContent = "以上为逐项观测，页面不计算总和；不同指标与质量口径不可相加。";
      obsBlock.appendChild(p);
    }
    body.appendChild(obsBlock);

    // Independent review block
    const reviewBlock = document.createElement("div");
    reviewBlock.className = "task-detail-block calls-detail-block";
    const reviewStrong = document.createElement("strong");
    reviewStrong.textContent = "独立验收";
    reviewBlock.appendChild(reviewStrong);
    if (review == null) {
      const p = document.createElement("p");
      p.className = "calls-note";
      p.textContent = "review 缺失：该调用尚未经过独立验收。执行完成不等于质量通过。";
      reviewBlock.appendChild(p);
    } else {
      const reviewList = document.createElement("dl");
      reviewList.className = "calls-kv-list";
      const verdict = review.verdict;
      const digest = review.evidence_digest;
      [
        ["验收结论", verdict == null || verdict === "" ? UNKNOWN : `${callVerdictLabel(review)}（${verdict}）`],
        ["证据摘要", digest == null || digest === "" ? UNKNOWN : String(digest)]
      ].forEach(([k, v]) => {
        const dt = document.createElement("dt");
        dt.textContent = k;
        const dd = document.createElement("dd");
        dd.textContent = v;
        if (k === "证据摘要") dd.className = "calls-mono";
        reviewList.append(dt, dd);
      });
      reviewBlock.appendChild(reviewList);
    }
    body.appendChild(reviewBlock);
  }

  const CALL_DT_LABELS = {
    model: "模型",
    agent: "执行入口（Agent）",
    phase: "阶段",
    attempt: "尝试"
  };

  function buildTextNote(text) {
    const note = document.createElement("span");
    note.className = "calls-flag-note";
    note.textContent = text;
    return note;
  }

  function clearCallsData() {
    state.calls = [];
    state.callsTotal = 0;
    state.callsProject = "";
    state.selectedCallId = null;
    els.callsList.innerHTML = "";
    els.callsDetailEmpty.hidden = false;
    els.callsDetailContent.hidden = true;
  }

  function validateCallsPayload(data) {
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      return "接口返回格式无效。";
    }
    if (data.schema !== 1) {
      return `接口 schema 不受支持（期望 1，实际 ${callText(data.schema)}）。`;
    }
    if (typeof data.project !== "string" || !data.project.trim()) {
      return "接口未返回 project，无法确认所属项目。";
    }
    if (!Array.isArray(data.calls)) {
      return "接口返回缺少 calls 数组。";
    }
    if (data.granularity !== "client_invocation") {
      return `接口 granularity 不符（期望 client_invocation，实际 ${callText(data.granularity)}）。`;
    }
    if (typeof data.total !== "number" || !Number.isFinite(data.total) || data.total < 0) {
      return "接口返回的 total 无效。";
    }
    return "";
  }

  async function loadCallsData() {
    const seq = state.callsRequestSeq + 1;
    state.callsRequestSeq = seq;

    state.callsStatus = "loading";
    clearCallsData();
    renderCallsSection();

    try {
      const url = `/api/workbench/calls?limit=${CALLS_LIMIT}&offset=${state.callsOffset}`;
      const resp = await fetch(url, { cache: "no-store", headers: { Accept: "application/json" } });
      if (seq !== state.callsRequestSeq) return;

      // Non-JSON responses (e.g. static server 404 HTML) count as not connected.
      let data = null;
      let parseFailed = false;
      try {
        data = await resp.json();
      } catch (_parseErr) {
        parseFailed = true;
      }
      if (seq !== state.callsRequestSeq) return;

      if (parseFailed || resp.status === 404 || resp.status === 405) {
        state.callsStatus = "disconnected";
        clearCallsData();
        renderCallsSection();
        return;
      }

      if (!resp.ok) {
        let msg = "";
        if (data && typeof data.error === "string") msg = data.error;
        if (!msg && data && data.error && typeof data.error.message === "string") msg = data.error.message;
        state.callsStatus = "error";
        state.callsError = `读取调用记录失败（HTTP ${resp.status}${msg ? "：" + msg : ""}）。未展示任何旧记录。`;
        clearCallsData();
        renderCallsSection();
        return;
      }

      const invalid = validateCallsPayload(data);
      if (invalid) {
        state.callsStatus = "error";
        state.callsError = invalid + " 未展示任何旧记录。";
        clearCallsData();
        renderCallsSection();
        return;
      }

      // Project guard: the ledger must belong to the project this page knows about.
      const knownProject = state.fullProjectPath || "";
      if (!knownProject) {
        state.callsStatus = "error";
        state.callsError = "页面尚未确认当前项目（calendar.json 未成功读取），为避免串项目，暂不展示调用记录。";
        clearCallsData();
        renderCallsSection();
        return;
      }
      const sameProject = compareProjectPath(data.project, knownProject);
      if (sameProject !== true) {
        state.callsStatus = "error";
        state.callsError = `接口返回的 project（${data.project}）与页面已知项目（${knownProject}）不一致，已拒绝展示，避免串项目。`;
        clearCallsData();
        renderCallsSection();
        return;
      }

      const lim = CALLS_LIMIT;
      state.callsProject = data.project;
      state.callsLimit = lim;
      state.callsTotal = data.total;
      state.calls = data.calls.filter((c) => c && typeof c === "object");

      if (state.selectedCallId && !state.calls.some((c) => c.id === state.selectedCallId)) {
        state.selectedCallId = null;
      }

      state.callsStatus = state.callsTotal === 0 ? "empty" : "loaded";
      renderCallsSection();
    } catch (err) {
      if (seq !== state.callsRequestSeq) return;
      // Network failure (e.g. no workbench server on the origin) → not connected.
      state.callsStatus = "disconnected";
      state.callsError = "";
      clearCallsData();
      renderCallsSection();
    }
  }

  function shiftCallsPage(delta) {
    const pageCount = callsPageCount();
    if (pageCount <= 1) return;
    const nextOffset = state.callsOffset + delta * state.callsLimit;
    if (nextOffset < 0) return;
    if (nextOffset >= state.callsTotal) return;
    state.callsOffset = nextOffset;
    state.selectedCallId = null;
    loadCallsData();
  }

  // Init
  async function loadProjectBrief() {
    const status = document.getElementById("projectBriefStatus");
    const summary = document.getElementById("projectBriefSummary");
    const details = document.getElementById("projectBriefDetails");
    const content = document.getElementById("projectBriefContent");
    const meta = document.getElementById("projectBriefMeta");
    summary.textContent = ""; content.textContent = ""; meta.textContent = "";
    details.hidden = true;
    status.textContent = "正在读取项目说明…";
    try {
      const response = await fetch("/api/workbench/project-context", {cache:"no-store"});
      if (!response.ok) throw new Error("项目说明暂不可用，请检查本地服务和文件。");
      const brief = await response.json();
      if (!state.fullProjectPath || compareProjectPath(brief.project, state.fullProjectPath) !== true)
        throw new Error("项目身份不一致，已拒绝显示说明。");
      if (!brief.available) {
        status.textContent = "项目尚无 PROJECT_CONTEXT.md。添加说明后可在这里读取，无需扫描其他目录。";
        return;
      }
      if (typeof brief.summary !== "string" || typeof brief.content !== "string" || typeof brief.sha256 !== "string")
        throw new Error("项目说明格式不完整。");
      status.textContent = "已读取项目说明。资料按需加载；当前未自动注入任务。";
      summary.textContent = brief.summary;
      content.textContent = brief.content;
      meta.textContent = `来源：${brief.source} · ${brief.bytes} 字节 · Token 未测量 · SHA-256：${brief.sha256}`;
      details.hidden = false;
    } catch (error) {
      status.textContent = error.message || "项目说明读取失败。";
    }
  }
  document.getElementById("projectBriefRefresh").addEventListener("click", loadProjectBrief);
  // The project guard needs the project path from calendar.json, so the ledger
  // loads after the calendar finishes (success or failure both resolve).
  reloadCalendarAndCalls();
  loadWorkbenchData().then(loadProjectBrief);
  if (els.callsRefreshBtn) els.callsRefreshBtn.addEventListener("click", loadCallsData);
  if (els.callsPrevBtn) els.callsPrevBtn.addEventListener("click", () => shiftCallsPage(-1));
  if (els.callsNextBtn) els.callsNextBtn.addEventListener("click", () => shiftCallsPage(1));
  renderCallsSection();
  if (els.reloadDataBtn) els.reloadDataBtn.addEventListener("click", loadWorkbenchData);
  if (els.tasksRetryBtn) els.tasksRetryBtn.addEventListener("click", loadWorkbenchData);
  if (els.tasksRefreshBtn) els.tasksRefreshBtn.addEventListener("click", loadWorkbenchData);
  if (els.handoffRefreshBtn) els.handoffRefreshBtn.addEventListener("click", loadWorkbenchData);
  if (els.taskRequeueBtn) els.taskRequeueBtn.addEventListener("click", () => recoverSelectedTask("requeue"));
  if (els.taskCancelBtn) els.taskCancelBtn.addEventListener("click", () => recoverSelectedTask("cancel"));

  if (els.taskCreateOpenBtn && els.taskCreateForm) {
    els.taskCreateOpenBtn.setAttribute("aria-controls", "taskCreateForm");
    els.taskCreateOpenBtn.setAttribute("aria-expanded", "false");
    els.taskCreateOpenBtn.addEventListener("click", () => {
      const next = !state.taskFormOpen;
      setTaskFormOpen(next);
      if (next) {
        els.taskTitleInput.focus();
      } else {
        els.taskCreateOpenBtn.focus();
      }
    });
    els.taskCreateForm.addEventListener("submit", (e) => {
      e.preventDefault();
      submitTaskForm();
    });
    els.taskCreateForm.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        if (!state.taskFormSubmitting) setTaskFormOpen(false);
      }
    });
    els.taskCreateCancelBtn.addEventListener("click", () => {
      if (state.taskFormSubmitting) return;
      state.taskCreateSuccessMsg = "";
      resetTaskForm();
      setTaskFormOpen(false);
      els.taskCreateOpenBtn.focus();
    });
    [
      [els.taskTitleInput, els.taskTitleError],
      [els.taskGoalInput, els.taskGoalError],
      [els.taskFilesInput, els.taskFilesError],
      [els.taskAcceptanceInput, els.taskAcceptanceError]
    ].forEach(([inputEl, errorEl]) => {
      inputEl.addEventListener("input", () => {
        state.taskCreateSuccessMsg = "";
        hideTaskStatusMsg();
        // Content changed: clear stale field error + error line so the next
        // submit re-validates from scratch (a new request_id is generated).
        setFieldError(errorEl, inputEl, "");
        hideTaskErrorMsg();
      });
    });
  }

  if (els.handoffCopyBtn) {
    els.handoffCopyBtn.addEventListener("click", async () => {
      if (!state.handoffSnapshot || !state.handoffSnapshot.summary_text) return;
      try {
        await navigator.clipboard.writeText(els.handoffSummaryBox.textContent);
        els.handoffCopyMsg.textContent = "已复制到剪贴板";
      } catch (_err) {
        els.handoffCopyMsg.textContent = "复制失败，请手动选中上方文本复制";
      }
    });
  }

  // --- P1: Workspace Tree, Rule Inheritance & File Diff Viewer ---
  const fileEls = {
    disconnected: document.getElementById("filesDisconnectedState"),
    retryBtn: document.getElementById("filesRetryBtn"),
    layout: document.getElementById("filesConnectedLayout"),
    filterBtn: document.getElementById("filesFilterChangedBtn"),
    refreshBtn: document.getElementById("filesRefreshBtn"),
    summary: document.getElementById("filesTreeSummary"),
    treeRoot: document.getElementById("filesTreeRoot"),
    rulesHeading: document.getElementById("rulesScopeHeading"),
    rulesBadge: document.getElementById("rulesProjectBadge"),
    rulesKv: document.getElementById("rulesKvList"),
    viewerEmpty: document.getElementById("fileViewerEmpty"),
    viewerContent: document.getElementById("fileViewerContent"),
    viewerTitle: document.getElementById("fileViewerTitle"),
    viewerMeta: document.getElementById("fileViewerMeta"),
    viewerPill: document.getElementById("fileViewerStatusPill"),
    tabDiff: document.getElementById("fileTabDiffBtn"),
    tabSource: document.getElementById("fileTabSourceBtn"),
    viewerPre: document.getElementById("fileViewerPre")
  };

  const RULE_FIELD_LABELS = {
    retention_days: "记忆保留天数",
    version_control: "版本管理方式",
    pool_isolation: "共享池默认隔离",
    allowed_agents: "允许的执行端"
  };

  function renderRulesInspector(rulesObj) {
    if (!fileEls.rulesKv || !rulesObj || !rulesObj.values) return;
    const dirLabel = rulesObj.directory === "." ? "项目根目录 (.)" : rulesObj.directory;
    fileEls.rulesHeading.textContent = `生效规则：${dirLabel}`;
    const isProj = Boolean(rulesObj.values.is_project);
    fileEls.rulesBadge.className = "status-pill " + (isProj ? "is-ok" : "is-neutral");
    fileEls.rulesBadge.textContent = isProj ? "项目节点" : "子目录（继承）";
    fileEls.rulesKv.innerHTML = "";
    Object.keys(RULE_FIELD_LABELS).forEach((key) => {
      const dt = document.createElement("dt");
      dt.textContent = RULE_FIELD_LABELS[key];
      const dd = document.createElement("dd");
      const rawVal = rulesObj.values[key];
      const valStr = Array.isArray(rawVal)
        ? rawVal.join(", ")
        : typeof rawVal === "boolean"
        ? (rawVal ? "开启" : "关闭")
        : key === "retention_days"
        ? `${rawVal} 天`
        : String(rawVal);
      const src = (rulesObj.sources && rulesObj.sources[key]) || "default";
      const srcLabel = src === "default" ? "系统默认" : `继承自 ${src}`;
      dd.textContent = `${valStr} （${srcLabel}）`;
      fileEls.rulesKv.append(dt, dd);
    });
  }

  function renderFileViewer() {
    if (!fileEls.viewerEmpty || !fileEls.viewerContent) return;
    const fd = state.selectedFileData;
    if (!fd) {
      fileEls.viewerEmpty.hidden = false;
      fileEls.viewerContent.hidden = true;
      return;
    }
    fileEls.viewerEmpty.hidden = true;
    fileEls.viewerContent.hidden = false;
    fileEls.viewerTitle.textContent = fd.path;
    fileEls.viewerMeta.textContent = `${fd.size} 字节 · SHA-256: ${String(fd.sha256 || "").slice(0, 16)}…`;
    const st = fd.status || "clean";
    fileEls.viewerPill.className = "status-pill " + (st === "clean" ? "is-neutral" : "is-warning");
    fileEls.viewerPill.textContent = st === "clean" ? "未修改" : `已变动 (${st})`;

    const hasDiff = Boolean(fd.diff && fd.diff.trim());
    fileEls.tabDiff.disabled = !hasDiff;
    const useTab = state.fileTab === "diff" && hasDiff ? "diff" : "source";
    fileEls.tabDiff.classList.toggle("is-active", useTab === "diff");
    fileEls.tabSource.classList.toggle("is-active", useTab === "source");
    fileEls.viewerPre.textContent = useTab === "diff" ? fd.diff : fd.content;
  }

  function renderWorkspaceTree() {
    if (!fileEls.disconnected || !fileEls.layout) return;
    fileEls.disconnected.hidden = state.treeConnected;
    fileEls.layout.hidden = !state.treeConnected;
    if (!state.treeConnected || !state.treeData || !state.treeData.tree) return;

    const rootNode = state.treeData.tree;
    const modeLabel = state.treeData.tracking_mode === "git" ? "Git 工作树状态" : "哈希基线对比";
    fileEls.summary.textContent = `${modeLabel} · 当前变动文件 ${rootNode.changed_count || 0} 个 · 最大深度 ${state.treeData.max_depth} 层`;
    fileEls.filterBtn.classList.toggle("is-active", state.treeFilterChanged);
    fileEls.filterBtn.setAttribute("aria-pressed", String(state.treeFilterChanged));

    fileEls.treeRoot.innerHTML = "";

    function appendNode(node, depth) {
      if (state.treeFilterChanged) {
        if (node.kind === "directory" && node.path !== "." && !node.changed_count) return;
        if (node.kind === "file" && !node.status) return;
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tree-row" + (state.selectedTreePath === node.path ? " is-selected" : "");
      btn.style.paddingLeft = `${8 + depth * 14}px`;

      const left = document.createElement("span");
      left.className = "tree-row-label";
      if (node.kind === "directory") {
        const collapsed = Boolean(state.collapsedDirs[node.path]);
        left.textContent = `${collapsed ? "▸" : "▾"} 📁 ${node.name}`;
      } else {
        left.textContent = `📄 ${node.name}`;
      }
      btn.appendChild(left);

      const rightWrap = document.createElement("span");
      rightWrap.className = "files-toolbar";
      if (node.kind === "directory" && node.is_project) {
        const pBadge = document.createElement("span");
        pBadge.className = "tree-badge tree-badge-proj";
        pBadge.textContent = "项目";
        rightWrap.appendChild(pBadge);
      }
      if (node.kind === "directory" && node.changed_count > 0) {
        const cBadge = document.createElement("span");
        cBadge.className = "tree-badge tree-badge-m";
        cBadge.textContent = String(node.changed_count);
        rightWrap.appendChild(cBadge);
      } else if (node.kind === "file" && node.status) {
        const sBadge = document.createElement("span");
        const cls = node.status === "M" ? "tree-badge-m" : "tree-badge-a";
        sBadge.className = `tree-badge ${cls}`;
        sBadge.textContent = node.status;
        rightWrap.appendChild(sBadge);
      }
      btn.appendChild(rightWrap);

      btn.addEventListener("click", () => {
        state.selectedTreePath = node.path;
        if (node.kind === "directory") {
          if (node.path !== ".") {
            state.collapsedDirs[node.path] = !state.collapsedDirs[node.path];
          }
          renderRulesInspector(node.rules);
          renderWorkspaceTree();
        } else {
          openWorkspaceFile(node.path);
        }
      });

      fileEls.treeRoot.appendChild(btn);

      if (node.kind === "directory" && !state.collapsedDirs[node.path] && Array.isArray(node.children)) {
        node.children.forEach((child) => appendNode(child, depth + 1));
      }
    }

    appendNode(rootNode, 0);
    if (!state.selectedFileData && rootNode.rules) {
      renderRulesInspector(rootNode.rules);
    }
    renderFileViewer();
  }

  async function loadWorkspaceTree() {
    try {
      const resp = await fetch("/api/workbench/tree?max_depth=4", { cache: "no-store" });
      if (!resp.ok) {
        state.treeConnected = false;
        state.treeData = null;
        renderWorkspaceTree();
        return;
      }
      state.treeData = await resp.json();
      state.treeConnected = true;
      renderWorkspaceTree();
    } catch (_err) {
      state.treeConnected = false;
      state.treeData = null;
      renderWorkspaceTree();
    }
  }

  async function openWorkspaceFile(relPath) {
    try {
      const resp = await fetch(`/api/workbench/file?path=${encodeURIComponent(relPath)}`, { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      state.selectedFileData = data;
      state.fileTab = data.diff && data.diff.trim() ? "diff" : "source";
      if (data.rules) renderRulesInspector(data.rules);
      renderWorkspaceTree();
    } catch (_err) {
      // Keep previous selection on transient error
    }
  }

  if (fileEls.refreshBtn) fileEls.refreshBtn.addEventListener("click", loadWorkspaceTree);
  if (fileEls.retryBtn) fileEls.retryBtn.addEventListener("click", loadWorkspaceTree);
  if (fileEls.filterBtn) {
    fileEls.filterBtn.addEventListener("click", () => {
      state.treeFilterChanged = !state.treeFilterChanged;
      renderWorkspaceTree();
    });
  }
  if (fileEls.tabDiff) {
    fileEls.tabDiff.addEventListener("click", () => {
      state.fileTab = "diff";
      renderFileViewer();
    });
  }
  if (fileEls.tabSource) {
    fileEls.tabSource.addEventListener("click", () => {
      state.fileTab = "source";
      renderFileViewer();
    });
  }
  loadWorkspaceTree();
})();
