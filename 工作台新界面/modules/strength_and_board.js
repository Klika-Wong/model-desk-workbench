/* strength_and_board.js — 模型看板：环境/负载、主脑与执行端切换、双主脑裁决、进度与额度。
   挂载到 #modelsModuleMount，仅 createElement / textContent 防 XSS。 */
(function () {
  "use strict";

  var MOUNT = "#modelsModuleMount";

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
    var box = el("div", "wb2-state" + (isError ? " is-error" : ""), message);
    return box;
  }

  /* ---------- 卡片 (a) 当前环境与负载 ---------- */
  function renderEnv(card, env) {
    card.appendChild(el("h3", "wb2-card-title", "当前环境与负载"));
    var dl = el("dl", "wb2-kv");
    var rows = [
      ["解析策略", env.strategy || "-"],
      ["Python 可执行", env.python_executable || "-"],
      ["常驻内存开销", (env.ram_overhead_mb || 0) + " MB"],
      ["uv 可用", env.uv_available ? "是" : "否"]
    ];
    rows.forEach(function (r) {
      var dt = el("dt", null, r[0]);
      var dd = el("dd", r[0] === "Python 可执行" ? "wb2-mono" : "", r[1]);
      dl.appendChild(dt);
      dl.appendChild(dd);
    });
    card.appendChild(dl);
  }

  /* ---------- 卡片 (b) 模型 + 思考档次切换台 ---------- */
  function renderSwitch(card, overview) {
    card.appendChild(el("h3", "wb2-card-title", "主脑与执行端模型切换"));

    var catalog = overview.catalog || {};
    var hosts = ["antigravity", "codex", "opencode", "workbuddy", "api"];

    function field(labelText) {
      var f = el("div", "wb2-field");
      f.appendChild(el("label", "wb2-field-label", labelText));
      return f;
    }

    var roleSel = el("select", "wb2-select");
    ["brain", "worker"].forEach(function (r) {
      var o = el("option", null, r);
      o.value = r;
      roleSel.appendChild(o);
    });
    var roleField = field("角色");
    roleField.appendChild(roleSel);

    var hostSel = el("select", "wb2-select");
    hosts.forEach(function (h) {
      var o = el("option", null, h);
      o.value = h;
      hostSel.appendChild(o);
    });
    var hostField = field("宿主");
    hostField.appendChild(hostSel);

    var modelSel = el("select", "wb2-select");
    var modelField = field("目标型号");
    modelField.appendChild(modelSel);

    var effortField = field("思考档次");
    var segmented = el("div", "wb2-segmented");
    effortField.appendChild(segmented);
    var efforts = ["default", "off", "low", "medium", "high", "xhigh"];
    var activeEffort = "default";

    function refreshModels() {
      modelSel.textContent = "";
      var list = catalog[hostSel.value] || [];
      list.forEach(function (m) {
        var o = el("option", null, m);
        o.value = m;
        modelSel.appendChild(o);
      });
    }

    function refreshEfforts() {
      segmented.textContent = "";
      efforts.forEach(function (e) {
        var b = el("button", "wb2-seg-btn" + (e === activeEffort ? " is-active" : ""), e);
        b.type = "button";
        b.addEventListener("click", function () {
          activeEffort = e;
          refreshEfforts();
        });
        segmented.appendChild(b);
      });
    }

    hostSel.addEventListener("change", refreshModels);
    refreshModels();
    refreshEfforts();

    var resultBox = el("div", "wb2-result");
    resultBox.hidden = true;
    var submit = el("button", "btn", "提交切换");
    submit.type = "button";

    function clearManual() {
      var existing = card.querySelector(".wb2-manual-wrap");
      if (existing) existing.remove();
    }

    function renderManualGuided(payload) {
      clearManual();
      var wrap = el("div", "wb2-manual-wrap");
      if (payload && payload.steps) {
        var ol = el("ol", "wb2-steps");
        payload.steps.forEach(function (s) {
          ol.appendChild(el("li", null, typeof s === "string" ? s : JSON.stringify(s)));
        });
        wrap.appendChild(ol);
      }
      if (payload && payload.checkpoint_sha256) {
        wrap.appendChild(el("div", "wb2-checkpoint", "检查点: " + payload.checkpoint_sha256));
      }
      var confirmBtn = el("button", "btn", "已在原生界面手动切换确认");
      confirmBtn.type = "button";
      confirmBtn.addEventListener("click", function () {
        doSwitch(true, payload && payload.checkpoint_sha256);
      });
      wrap.appendChild(confirmBtn);
      card.appendChild(wrap);
    }

    function doSwitch(confirmManual, checkpoint) {
      submit.disabled = true;
      setText(submit, "切换中…");
      var payload = {
        host: hostSel.value,
        role: roleSel.value,
        model: modelSel.value,
        effort: activeEffort
      };
      if (confirmManual) payload.confirm_manual = true;
      if (checkpoint) payload.checkpoint_sha256 = checkpoint;

      api("/api/workbench/v2/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (r) {
        resultBox.hidden = false;
        resultBox.className = "wb2-result";
        if (r.ok) {
          if (r.body && r.body.manual_guided) {
            resultBox.className = "wb2-result";
            setText(resultBox, "需要手动切换，请按下方步骤操作。");
            renderManualGuided(r.body);
          } else {
            resultBox.className = "wb2-result is-ok";
            setText(resultBox, "切换已生效：" + JSON.stringify(r.body, null, 2));
            clearManual();
          }
        } else if (r.status === 400) {
          resultBox.className = "wb2-result is-rejected";
          setText(resultBox, "宿主拒绝该档次：" + (r.body && (r.body.error || r.body.reason || r.body.detail)) || "未知原因");
          clearManual();
        } else {
          resultBox.className = "wb2-result is-rejected";
          setText(resultBox, "切换失败：" + (r.body && r.body.error) || ("HTTP " + r.status));
          clearManual();
        }
      }).catch(function (err) {
        resultBox.hidden = false;
        resultBox.className = "wb2-result is-rejected";
        setText(resultBox, "请求异常：" + err.message);
      }).finally(function () {
        submit.disabled = false;
        setText(submit, "提交切换");
      });
    }

    submit.addEventListener("click", function () { doSwitch(false, null); });

    card.appendChild(roleField);
    card.appendChild(hostField);
    card.appendChild(modelField);
    card.appendChild(effortField);
    var actions = el("div", "wb2-actions");
    actions.appendChild(submit);
    card.appendChild(actions);
    card.appendChild(resultBox);
  }

  /* ---------- 卡片 (c) 双主脑分配与分歧裁决 ---------- */
  function renderLeases(card, overview) {
    card.appendChild(el("h3", "wb2-card-title", "双主脑分配与分歧裁决"));

    var taskIdInput = el("input", "wb2-input");
    taskIdInput.placeholder = "任务 ID";
    var brainAInput = el("input", "wb2-input");
    brainAInput.placeholder = "主脑 A（标识）";
    var brainBInput = el("input", "wb2-input");
    brainBInput.placeholder = "主脑 B（可选，标识）";

    var f1 = el("div", "wb2-field");
    f1.appendChild(el("label", "wb2-field-label", "任务 ID"));
    f1.appendChild(taskIdInput);
    var f2 = el("div", "wb2-field");
    f2.appendChild(el("label", "wb2-field-label", "主脑 A"));
    f2.appendChild(brainAInput);
    var f3 = el("div", "wb2-field");
    f3.appendChild(el("label", "wb2-field-label", "主脑 B"));
    f3.appendChild(brainBInput);

    var assignBtn = el("button", "btn", "分配主脑");
    assignBtn.type = "button";
    var leaseMsg = el("p", "wb2-msg");
    var leaseList = el("ul", "wb2-lease-list");

    function refreshLeases() {
      leaseList.textContent = "";
      var leases = overview.leases || [];
      if (!leases.length) {
        leaseList.appendChild(el("li", null, "暂无租约"));
        return;
      }
      leases.forEach(function (lease) {
        var li = el("li", "wb2-lease-item" + (lease.status === "awaiting_user_verdict" ? " is-conflict" : ""));
        var head = el("div", "wb2-lease-head");
        head.appendChild(el("span", "wb2-lease-title", lease.task_id || "-"));
        head.appendChild(el("span", "wb2-badge", lease.status || "-"));
        li.appendChild(head);
        var metaParts = [];
        if (lease.primary_brain) metaParts.push("主脑 A: " + lease.primary_brain);
        if (lease.reviewer_brain) metaParts.push("主脑 B: " + lease.reviewer_brain);
        if (lease.mode) metaParts.push("模式: " + lease.mode);
        li.appendChild(el("div", "wb2-lease-meta", metaParts.join(" · ")));
        if (lease.verdict_a || lease.verdict_b) {
          var v = [];
          if (lease.verdict_a) v.push("A 裁决: " + lease.verdict_a);
          if (lease.verdict_b) v.push("B 裁决: " + lease.verdict_b);
          li.appendChild(el("div", "wb2-lease-meta", v.join(" · ")));
        }
        if (lease.status === "awaiting_user_verdict") {
          var vactions = el("div", "wb2-verdict-actions");
          var approve = el("button", "btn", "通过");
          approve.type = "button";
          approve.addEventListener("click", function () {
            userResolve(lease.task_id, true);
          });
          var reject = el("button", "btn", "驳回");
          reject.type = "button";
          reject.addEventListener("click", function () {
            userResolve(lease.task_id, false);
          });
          vactions.appendChild(approve);
          vactions.appendChild(reject);
          li.appendChild(vactions);
        }
        leaseList.appendChild(li);
      });
    }

    function userResolve(taskId, approve) {
      api("/api/workbench/v2/leases", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: taskId, action: "user_resolve", approve: approve })
      }).then(function (r) {
        if (r.ok) {
          leaseMsg.className = "wb2-msg is-ok";
          setText(leaseMsg, "裁决已提交");
          overview.leases = r.body.leases || overview.leases;
          refreshLeases();
        } else {
          leaseMsg.className = "wb2-msg is-error";
          setText(leaseMsg, "裁决失败：" + (r.body && r.body.error) || ("HTTP " + r.status));
        }
      }).catch(function (err) {
        leaseMsg.className = "wb2-msg is-error";
        setText(leaseMsg, "请求异常：" + err.message);
      });
    }

    assignBtn.addEventListener("click", function () {
      assignBtn.disabled = true;
      var payload = { task_id: taskIdInput.value, action: "assign" };
      if (brainAInput.value) payload.primary_brain = brainAInput.value;
      if (brainBInput.value) payload.reviewer_brain = brainBInput.value;
      api("/api/workbench/v2/leases", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (r) {
        if (r.ok) {
          leaseMsg.className = "wb2-msg is-ok";
          setText(leaseMsg, "分配成功");
          overview.leases = r.body.leases || overview.leases;
          refreshLeases();
        } else {
          leaseMsg.className = "wb2-msg is-error";
          setText(leaseMsg, "分配失败：" + (r.body && r.body.error) || ("HTTP " + r.status));
        }
      }).catch(function (err) {
        leaseMsg.className = "wb2-msg is-error";
        setText(leaseMsg, "请求异常：" + err.message);
      }).finally(function () {
        assignBtn.disabled = false;
      });
    });

    card.appendChild(f1);
    card.appendChild(f2);
    card.appendChild(f3);
    var actions = el("div", "wb2-actions");
    actions.appendChild(assignBtn);
    card.appendChild(actions);
    card.appendChild(leaseMsg);
    card.appendChild(leaseList);
    refreshLeases();
  }

  /* ---------- 卡片 (d) 进度与剩余额度看板 ---------- */
  function renderBoard(card, overview) {
    card.appendChild(el("h3", "wb2-card-title", "进度与剩余额度"));
    var tc = overview.task_counts || {};
    var rows = [
      ["任务总数", tc.total != null ? String(tc.total) : "0"],
      ["进行中", tc.in_progress != null ? String(tc.in_progress) : "0"],
      ["已完成", tc.completed != null ? String(tc.completed) : "0"],
      ["累计调用", overview.calls_total != null ? String(overview.calls_total) : "0"]
    ];
    rows.forEach(function (r) {
      var row = el("div", "wb2-board-row");
      row.appendChild(el("span", "wb2-board-label", r[0]));
      row.appendChild(el("span", "wb2-board-value", r[1]));
      card.appendChild(row);
    });

    var quotas = overview.quotas || [];
    if (quotas.length) {
      card.appendChild(el("div", "wb2-board-label", "额度："));
      quotas.forEach(function (q) {
        var row = el("div", "wb2-board-row");
        var label = q.name || q.label || q.kind || "额度";
        row.appendChild(el("span", "wb2-board-label", label));
        if (q.remaining === null || q.remaining === undefined) {
          var val = el("span", "wb2-board-value is-unknown");
          val.textContent = "未知";
          if (q.observed_at) val.textContent += " · " + q.observed_at;
          row.appendChild(val);
        } else {
          row.appendChild(el("span", "wb2-board-value", String(q.remaining)));
        }
        card.appendChild(row);
      });
    }
  }

  /* ---------- 加载与挂载 ---------- */
  function render(overview) {
    var mount = document.querySelector(MOUNT);
    if (!mount) return;
    mount.textContent = "";

    var mod = el("div", "wb2-module");
    var grid = el("div", "wb2-grid");

    var envCard = el("section", "wb2-card");
    renderEnv(envCard, overview.env || {});
    grid.appendChild(envCard);

    var switchCard = el("section", "wb2-card");
    renderSwitch(switchCard, overview);
    grid.appendChild(switchCard);

    var leaseCard = el("section", "wb2-card wb2-card-full");
    renderLeases(leaseCard, overview);
    grid.appendChild(leaseCard);

    var boardCard = el("section", "wb2-card wb2-card-full");
    renderBoard(boardCard, overview);
    grid.appendChild(boardCard);

    mod.appendChild(grid);
    mount.appendChild(mod);
  }

  function load() {
    var mount = document.querySelector(MOUNT);
    if (!mount) return;
    mount.textContent = "";
    mount.appendChild(stateBox("正在加载看板数据…"));

    api("/api/workbench/v2/overview").then(function (r) {
      if (r.ok) {
        render(r.body);
      } else {
        var msg = (r.body && r.body.error) ? ("加载失败：" + r.body.error) : ("加载失败：HTTP " + r.status);
        var box = stateBox(msg, true);
        var retry = el("button", "btn", "重试");
        retry.type = "button";
        retry.addEventListener("click", load);
        var wrap = el("div", "wb2-actions");
        wrap.appendChild(retry);
        mount.textContent = "";
        mount.appendChild(box);
        mount.appendChild(wrap);
      }
    }).catch(function (err) {
      var box = stateBox("请求异常：" + err.message, true);
      var retry = el("button", "btn", "重试");
      retry.type = "button";
      retry.addEventListener("click", load);
      var wrap = el("div", "wb2-actions");
      wrap.appendChild(retry);
      mount.textContent = "";
      mount.appendChild(box);
      mount.appendChild(wrap);
    });
  }

  load();
})();
