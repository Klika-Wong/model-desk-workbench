/* memory_and_pool.js — 记忆与共享池：共享池分级树复制导入 + 流动式记忆流。
   挂载到 #memoryModuleMount，仅 createElement / textContent 防 XSS。 */
(function () {
  "use strict";

  var MOUNT = "#memoryModuleMount";

  var STAGES = ["active", "candidate", "needs_review", "discarded"];

  function api(path, opts) {
    return fetch(path, opts).then(function (res) {
      return res.json().then(function (body) {
        return { ok: res.ok, status: res.status, body: body };
      });
    });
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function setText(node, text) {
    node.textContent = text;
  }

  function stateBox(message, isError) {
    return el("div", "wb2-state" + (isError ? " is-error" : ""), message);
  }

  /* 全局状态 */
  var state = {
    pool: null,
    memory: null,
    stage: null,      // null 表示全部
    q: "",
    checkedPaths: {}
  };

  /* ---------- 左侧：共享池分级文件夹树 ---------- */
  function renderPoolTree(card, pool) {
    card.appendChild(el("h3", "wb2-card-title", "共享池分级文件夹"));
    card.appendChild(el("p", "wb2-card-sub", "默认与项目记忆隔离，勾选条目后复制导入到本项目。"));

    var tree = el("div", "wb2-tree");

    function renderNode(node, depth) {
      var row = el("div", "wb2-tree-row");
      row.style.paddingLeft = (depth * 20) + "px";

      if (node.children && node.children.length) {
        var toggle = el("button", "wb2-tree-toggle", "▾");
        toggle.type = "button";
        toggle.addEventListener("click", function () {
          children.hidden = !children.hidden;
          toggle.textContent = children.hidden ? "▸" : "▾";
        });
        row.appendChild(toggle);
      } else {
        var spacer = el("span", "wb2-tree-toggle", "");
        spacer.textContent = "\u00a0";
        row.appendChild(spacer);
      }

      var label = el("label", "wb2-tree-label");
      var isFolder = node.children && node.children.length;
      if (node.path != null && node.children == null) {
        var cb = el("input");
        cb.type = "checkbox";
        cb.checked = !!state.checkedPaths[node.path];
        cb.addEventListener("change", function () {
          if (cb.checked) state.checkedPaths[node.path] = true;
          else delete state.checkedPaths[node.path];
        });
        label.appendChild(cb);
      }
      label.appendChild(el("span", "wb2-tree-name" + (isFolder ? " is-folder" : ""), node.name || node.path || "-"));
      row.appendChild(label);
      tree.appendChild(row);

      if (node.children && node.children.length) {
        var children = el("div", "wb2-tree-children");
        node.children.forEach(function (c) {
          children.appendChild(renderNode(c, depth + 1));
        });
        tree.appendChild(children);
        return row; // children appended separately; return row for structure
      }
      return row;
    }

    function buildTree(pool) {
      // pool 可能直接是 tree 结构，或含 tree 字段
      var root = pool && pool.tree ? pool.tree : pool;
      if (Array.isArray(root)) {
        root.forEach(function (n) { tree.appendChild(renderNode(n, 0)); });
      } else if (root && root.children) {
        tree.appendChild(renderNode(root, 0));
      } else if (root && (root.name || root.path)) {
        tree.appendChild(renderNode(root, 0));
      } else {
        tree.appendChild(el("div", "wb2-pool-note", "共享池为空或结构未知"));
      }
    }

    buildTree(pool);

    var importBtn = el("button", "btn", "复制导入到本项目");
    importBtn.type = "button";
    var importMsg = el("p", "wb2-msg");

    importBtn.addEventListener("click", function () {
      var paths = Object.keys(state.checkedPaths);
      if (!paths.length) {
        importMsg.className = "wb2-msg is-error";
        setText(importMsg, "请先勾选要导入的条目");
        return;
      }
      importBtn.disabled = true;
      api("/api/workbench/v2/pool/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: paths })
      }).then(function (r) {
        if (r.ok) {
          importMsg.className = "wb2-msg is-ok";
          setText(importMsg, "已导入 " + paths.length + " 个条目");
          state.checkedPaths = {};
          refreshAll();
        } else {
          importMsg.className = "wb2-msg is-error";
          setText(importMsg, "导入失败：" + ((r.body && r.body.error) || ("HTTP " + r.status)));
        }
      }).catch(function (err) {
        importMsg.className = "wb2-msg is-error";
        setText(importMsg, "请求异常：" + err.message);
      }).finally(function () {
        importBtn.disabled = false;
      });
    });

    var actions = el("div", "wb2-actions");
    actions.appendChild(importBtn);
    card.appendChild(tree);
    card.appendChild(actions);
    card.appendChild(importMsg);
  }

  /* ---------- 右侧：流动式记忆流 ---------- */
  function renderMemory(card, memory) {
    card.appendChild(el("h3", "wb2-card-title", "流动式记忆流"));

    // 设置栏
    var settings = memory.settings || {};
    var settingsBar = el("div", "wb2-memory-settings");
    settingsBar.appendChild(el("span", "wb2-memory-settings-item",
      "版本控制: " + (settings.version_control || "-")));
    settingsBar.appendChild(el("span", "wb2-memory-settings-item",
      "保留天数: " + (settings.retention_days != null ? settings.retention_days : "-")));
    var grantBtn = el("button", "btn", "签发单次授权");
    grantBtn.type = "button";
    var grantResult = el("span", "wb2-memory-settings-item");
    grantBtn.addEventListener("click", function () {
      grantBtn.disabled = true;
      api("/api/workbench/v2/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "issue_grant" })
      }).then(function (r) {
        if (r.ok) {
          setText(grantResult, "授权码: " + ((r.body && (r.body.token || r.body.grant_token)) || "已签发"));
        } else {
          setText(grantResult, "签发失败: " + ((r.body && r.body.error) || ("HTTP " + r.status)));
        }
      }).catch(function (err) {
        setText(grantResult, "请求异常: " + err.message);
      }).finally(function () {
        grantBtn.disabled = false;
      });
    });
    settingsBar.appendChild(grantBtn);
    settingsBar.appendChild(grantResult);
    card.appendChild(settingsBar);

    // 授权修改设置表单
    var settingsForm = el("form", "wb2-propose-form");
    settingsForm.addEventListener("submit", function (e) { e.preventDefault(); });
    var grantCodeInput = el("input", "wb2-input");
    grantCodeInput.placeholder = "授权码";
    var retentionInput = el("input", "wb2-input");
    retentionInput.placeholder = "保留天数";
    retentionInput.type = "number";
    var vcSel = el("select", "wb2-select");
    ["git", "snapshot", "none"].forEach(function (v) {
      var o = el("option", null, v);
      o.value = v;
      vcSel.appendChild(o);
    });
    vcSel.value = settings.version_control || "git";
    var settingsMsg = el("p", "wb2-msg");
    var settingsSubmit = el("button", "btn", "修改保留天数 / 版本方式");
    settingsSubmit.type = "submit";
    settingsSubmit.addEventListener("click", function () {
      settingsSubmit.disabled = true;
      var payload = { action: "update_settings", grant_token: grantCodeInput.value };
      if (retentionInput.value !== "") payload.retention_days = parseInt(retentionInput.value, 10);
      payload.version_control = vcSel.value;
      api("/api/workbench/v2/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (r) {
        if (r.ok) {
          settingsMsg.className = "wb2-msg is-ok";
          setText(settingsMsg, "设置已更新");
          refreshAll();
        } else {
          settingsMsg.className = "wb2-msg is-error";
          setText(settingsMsg, "更新失败: " + ((r.body && r.body.error) || ("HTTP " + r.status)));
        }
      }).catch(function (err) {
        settingsMsg.className = "wb2-msg is-error";
        setText(settingsMsg, "请求异常: " + err.message);
      }).finally(function () {
        settingsSubmit.disabled = false;
      });
    });
    settingsForm.appendChild(grantCodeInput);
    settingsForm.appendChild(retentionInput);
    settingsForm.appendChild(vcSel);
    settingsForm.appendChild(settingsSubmit);
    settingsForm.appendChild(settingsMsg);
    card.appendChild(settingsForm);

    // 阶段筛选
    var stageFilter = el("div", "wb2-stage-filter");
    function makeStageBtn(label, val) {
      var b = el("button", "wb2-stage-btn" + (state.stage === val ? " is-active" : ""), label);
      b.type = "button";
      b.addEventListener("click", function () {
        state.stage = val;
        renderMemoryList(memoryListWrap, memory);
      });
      return b;
    }
    stageFilter.appendChild(makeStageBtn("全部", null));
    STAGES.forEach(function (s) { stageFilter.appendChild(makeStageBtn(s, s)); });
    card.appendChild(stageFilter);

    // 搜索
    var searchInput = el("input", "wb2-input");
    searchInput.placeholder = "关键词搜索";
    searchInput.value = state.q;
    searchInput.addEventListener("input", function () {
      state.q = searchInput.value;
      renderMemoryList(memoryListWrap, memory);
    });
    card.appendChild(searchInput);

    // 新增事实/约定表单
    var proposeForm = el("form", "wb2-propose-form");
    proposeForm.addEventListener("submit", function (e) { e.preventDefault(); });
    var kindInput = el("input", "wb2-input");
    kindInput.placeholder = "类型（如 fact / agreement）";
    var bodyText = el("textarea", "wb2-input");
    bodyText.placeholder = "内容";
    bodyText.rows = 3;
    var proposeMsg = el("p", "wb2-msg");
    var proposeBtn = el("button", "btn", "新增事实/约定");
    proposeBtn.type = "submit";
    proposeBtn.addEventListener("click", function () {
      proposeBtn.disabled = true;
      api("/api/workbench/v2/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "propose", kind: kindInput.value, payload: bodyText.value })
      }).then(function (r) {
        if (r.ok) {
          proposeMsg.className = "wb2-msg is-ok";
          setText(proposeMsg, "已提议");
          kindInput.value = "";
          bodyText.value = "";
          refreshAll();
        } else {
          proposeMsg.className = "wb2-msg is-error";
          setText(proposeMsg, "提议失败: " + ((r.body && r.body.error) || ("HTTP " + r.status)));
        }
      }).catch(function (err) {
        proposeMsg.className = "wb2-msg is-error";
        setText(proposeMsg, "请求异常: " + err.message);
      }).finally(function () {
        proposeBtn.disabled = false;
      });
    });
    proposeForm.appendChild(kindInput);
    proposeForm.appendChild(bodyText);
    proposeForm.appendChild(proposeBtn);
    proposeForm.appendChild(proposeMsg);
    card.appendChild(proposeForm);

    // 记忆列表容器
    var memoryListWrap = el("div");
    card.appendChild(memoryListWrap);
    renderMemoryList(memoryListWrap, memory);
  }

  function renderMemoryList(container, memory) {
    container.textContent = "";
    var entries = memory.entries || memory.items || memory.results || [];
    var list = el("ul", "wb2-memory-list");

    var filtered = entries.filter(function (e) {
      if (state.stage && e.stage !== state.stage) return false;
      if (state.q) {
        var hay = ((e.kind || "") + " " + (e.payload || "") + " " + (e.text || "")).toLowerCase();
        if (hay.indexOf(state.q.toLowerCase()) === -1) return false;
      }
      return true;
    });

    if (!filtered.length) {
      list.appendChild(el("li", null, "暂无匹配条目"));
    }

    filtered.forEach(function (e) {
      var li = el("li", "wb2-memory-item" + (e.stage === "discarded" ? " is-discarded" : ""));
      var head = el("div", "wb2-memory-head");
      head.appendChild(el("span", "wb2-memory-kind", (e.kind || "条目") + (e.id ? " · " + e.id : "")));
      if (e.stage) {
        head.appendChild(el("span", "wb2-badge" + (e.stage === "active" || e.stage === "candidate" ||
          e.stage === "needs_review" || e.stage === "discarded" ? " is-" + e.stage : ""), e.stage));
      }
      li.appendChild(head);
      var body = e.payload || e.text || e.body || "";
      if (typeof body === "object") body = JSON.stringify(body);
      li.appendChild(el("div", "wb2-memory-body", body));
      var metaParts = [];
      if (e.actor) metaParts.push("作者: " + e.actor);
      if (e.fact_time && e.fact_time !== "unknown") metaParts.push("事实时间: " + e.fact_time);
      if (e.pool_source) metaParts.push("来源: " + e.pool_source);
      if (metaParts.length) li.appendChild(el("div", "wb2-memory-meta", metaParts.join(" · ")));

      var actions = el("div", "wb2-memory-actions");
      function memAction(label, action) {
        var b = el("button", "btn", label);
        b.type = "button";
        b.addEventListener("click", function () {
          b.disabled = true;
          api("/api/workbench/v2/memory", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: action, entry_id: e.id || e.entry_id })
          }).then(function (r) {
            if (r.ok) refreshAll();
            else {
              b.disabled = false;
              var msg = el("p", "wb2-msg is-error", (r.body && r.body.error) || ("HTTP " + r.status));
              li.appendChild(msg);
            }
          }).catch(function (err) {
            b.disabled = false;
            var msg = el("p", "wb2-msg is-error", "请求异常: " + err.message);
            li.appendChild(msg);
          });
        });
        actions.appendChild(b);
      }
      if (e.stage === "discarded") {
        memAction("恢复", "restore");
      } else {
        memAction("确认", "confirm");
        memAction("钉住", "pin");
      }
      li.appendChild(actions);
      list.appendChild(li);
    });

    container.appendChild(list);
  }

  /* ---------- 整体渲染 ---------- */
  function render() {
    var mount = document.querySelector(MOUNT);
    if (!mount) return;
    mount.textContent = "";

    var layout = el("div", "wb2-memory-layout");
    var poolCard = el("section", "wb2-card");
    var memoryCard = el("section", "wb2-card");

    if (state.pool) renderPoolTree(poolCard, state.pool);
    else poolCard.appendChild(stateBox("共享池加载中…"));

    if (state.memory) renderMemory(memoryCard, state.memory);
    else memoryCard.appendChild(stateBox("记忆流加载中…"));

    layout.appendChild(poolCard);
    layout.appendChild(memoryCard);
    mount.appendChild(layout);
  }

  function refreshAll() {
    var p1 = api("/api/workbench/v2/memory?stage=&q=").then(function (r) {
      if (r.ok) state.memory = r.body;
    });
    var p2 = api("/api/workbench/v2/pool").then(function (r) {
      if (r.ok) state.pool = r.body;
    });
    Promise.all([p1, p2]).then(function () {
      render();
    }).catch(function () {
      render();
    });
  }

  refreshAll();
})();
