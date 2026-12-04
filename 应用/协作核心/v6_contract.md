# 个人中台 V6 统一架构与前后端冻结契约

本文档为 V6 重构的唯一冻结接口契约。后端引擎（`协作核心/v6_*.py` + `桌面程序/v6_window.py`）与现代前端（`前端v6/`）并行开发，严格按本契约对齐。

## 1. 安全与传输边界

- 服务仅绑定 `127.0.0.1`（桌面模式使用随机空闲端口，开发模式可用 `18776`）。
- 每次进程启动生成一次性随机 `nonce`（变量名统一用 `auth_nonce`，勿在源码或文档中写疑似硬编码密钥的字符串字面量）。
- 服务端渲染 `/`（`前端v6/dist/index.html`）时在 `<head>` 注入：
  ```html
  <script>window.__WB_BOOTSTRAP__ = {"apiBase": "", "nonce": "<runtime-hex>", "initialTheme": "dark"};</script>
  ```
- 前端所有 `fetch("/api/v6/...")` 请求头携带 `X-WB-Nonce: window.__WB_BOOTSTRAP__?.nonce || ""`；`EventSource` 连接 `/api/v6/events?nonce=...`。
- 严禁虚构 Token：原生计数缺失时保持 `null` 与 `quality: "unknown"`，绝不用字符/字节换算假 Token。
- 执行完成仅进入 `submitted`，绝不自动标记 `accepted`。
- 依赖阶段仅在全部上游人工验收为 `accepted` 后解锁；`auto_start` 在验收后自动继续就绪阶段。
- SSE 按连接建立时的项目隔离；切换项目后前端关闭旧连接并重连，忽略旧代次事件。

## 2. REST API 契约（全部返回 UTF-8 JSON，错误统一 `{ "ok": false, "error": "可读中文说明" }`）

### 2.1 全局引导与项目切换
- `GET /api/v6/bootstrap`
  返回：
  ```json
  {
    "ok": true,
    "active_project": { "name": "个人中台", "path": "..." },
    "projects": [{ "name": "个人中台", "path": "..." }],
    "hosts": {
      "codex": { "installed": true, "label": "Codex CLI", "efforts": ["low", "medium", "high", "xhigh"] },
      "opencode": { "installed": true, "label": "OpenCode CLI", "efforts": ["low", "medium", "high", "xhigh", "max"] },
      "gemini": { "installed": true, "label": "Gemini CLI", "efforts": ["default"] },
      "workbuddy": { "installed": true, "label": "WorkBuddy ACP", "efforts": ["default", "high", "enabled"] },
      "local": { "installed": false, "label": "Local 7B (Ollama)", "efforts": ["default"] }
    },
    "pool": {
      "entries": [
        {
          "id": "cx-astra",
          "host": "codex",
          "model": "gpt-6-astra",
          "tier": "flagship",
          "default_effort": "high",
          "efforts": ["low", "medium", "high", "xhigh"],
          "account_ref": "default",
          "priority": 100,
          "enabled": true,
          "host_installed": true,
          "dispatch_allowed": true,
          "reason": "允许派发",
          "quota_status": "available",
          "quota_source": "manual",
          "quota_updated_at": ""
        }
      ],
      "workflow": {
        "enabled": true,
        "paid_allowed": true,
        "enforce_paid_budget": false,
        "enforce_model_call_limit": false,
        "task_budget_cny": 1.0,
        "daily_budget_cny": 5.0,
        "max_model_calls": 20,
        "model_scope": "all",
        "today_calls_actual": 0,
        "today_tokens_actual": 0
      }
    },
    "runs": [],
    "worktrees": [],
    "memory_counts": { "active": 0, "candidate": 0, "needs_review": 0, "discarded": 0, "total": 0 },
    "context_status": { "total_blocks": 0, "total_chars": 0, "tier_counts": { "0": 0, "1": 0, "2": 0, "3": 0 }, "token_quality": "unknown" }
  }
  ```
- `POST /api/v6/projects/select`
  请求：`{ "path"?: "...", "pick_dialog"?: true }`
  返回：`{ "ok": true, "active_project": { "name": "...", "path": "..." }, "projects": [...] }`（若用户取消弹窗则返回 `{ "ok": false, "cancelled": true, "error": "已取消选择" }`）
- `POST /api/v6/projects/remove`
  请求：`{ "path": "..." }` -> `{ "ok": true, "projects": [...] }`

### 2.2 统一任务与多阶段 DAG 流水线（Mission Control）
- `GET /api/v6/runs` -> `{ "ok": true, "runs": [ RunItem, ... ] }`
  `RunItem` 结构：
  ```json
  {
    "run_id": "run-...",
    "kind": "single",
    "title": "...",
    "state": "queued",
    "created_at": "2026-12-03T10:00:00+08:00",
    "updated_at": "2026-12-03T10:00:00+08:00",
    "isolate_worktree": true,
    "worktree_branch": "wb-task/run-...",
    "worktree_path": "...",
    "allow_failover": true,
    "stages": [
      {
        "stage_id": "s1",
        "seq": 1,
        "title": "...",
        "depends_on": null,
        "host": "codex",
        "model": "gpt-6-astra",
        "effort": "high",
        "prompt": "...",
        "expected_artifacts": [],
        "context_block_ids": [],
        "state": "ready",
        "call_id": "",
        "duration_ms": null,
        "output": "",
        "stderr": "",
        "error": "",
        "requested_config": { "host": "codex", "model": "gpt-6-astra", "effort": "high" },
        "applied_config": null,
        "failover_attempts": [],
        "usage": { "input_tokens": null, "output_tokens": null, "reasoning_tokens": null, "quality": "unknown" },
        "handoff_sha256": "",
        "changed_files": [],
        "review": null
      }
    ]
  }
  ```
  注：`state` 取值集合：
  - Run 级：`queued | running | submitted | reviewing | accepted | rejected | failed | cancelled | pending_recovery`
  - Stage 级：`waiting | ready | running | submitted | reviewing | accepted | rejected | failed | cancelled | pending_recovery`
- `POST /api/v6/runs`
  请求：
  ```json
  {
    "title": "...",
    "auto_start": true,
    "isolate_worktree": true,
    "allow_failover": true,
    "stages": [
      {
        "stage_id": "s1",
        "title": "...",
        "depends_on": null,
        "host": "codex",
        "model": "gpt-6-astra",
        "effort": "high",
        "prompt": "...",
        "expected_artifacts": [],
        "context_block_ids": []
      }
    ]
  }
  ```
  返回：`{ "ok": true, "run": RunItem }`
- `POST /api/v6/runs/{run_id}/stages/{stage_id}/start`
  请求：`{ "allow_failover"?: true }` -> `{ "ok": true, "run": RunItem }`
- `POST /api/v6/runs/{run_id}/stages/{stage_id}/recover`
  请求：`{ "action": "retry" | "submit", "expected_attempt": 1, "notes": "重做要求或产物核对说明" }`
  返回：`{ "ok": true, "run": RunItem }`
  - `retry`：失败、退回或中断阶段归档旧结果并增加轮次，在原工作区发起一次新执行；退回意见与本次说明注入提示词。重复点击的旧轮次请求被拒绝。
  - `submit`：待恢复或停止阶段核对产物后回到 submitted，不调用模型，不自动验收。失败/退回阶段不走此路径。
  - 已停止任务中原本 submitted 的阶段可用 submit 重新打开验收。未执行的已停止阶段恢复依赖等待状态。
  - 上游仍须 accepted；已关闭/丢失的隔离工作区、已有执行结果的下游阶段禁止原地重做。
  - Stage 增加 `attempt`（初始 1，旧数据缺省为 1）、`attempt_history`（历史阶段快照）、`recovery_log`（操作、说明、原状态、时间、轮次）、`verdict_notes`。
- `POST /api/v6/runs/{run_id}/cancel`
  请求：`{ "reason": "用户停止" }` -> `{ "ok": true, "run": RunItem }`
- `GET /api/v6/runs/{run_id}/diff?path=`
  返回：`{ "ok": true, "worktree_branch": "...", "files": [{ "path": "...", "status": "M", "additions": 10, "deletions": 2 }], "diff": "...", "content": "..." }`
- `POST /api/v6/runs/{run_id}/stages/{stage_id}/auto-review`
  请求：`{ "reviewer_host": "opencode", "reviewer_model": "openai/gpt-6-astra", "reviewer_effort": "high" }`
  功能：启动非执行者模型在只读模式下独立审查本次 Diff 与验收标准，完成后更新 `stage.review = { "reviewer_host", "reviewer_model", "verdict": "accepted" | "rejected" | "inconclusive", "summary", "evidence_sha256", "reviewed_at" }`，但最终 Stage 状态仍留待用户点击验收确认或采纳！
  返回：`{ "ok": true, "run": RunItem }`
- `POST /api/v6/runs/{run_id}/stages/{stage_id}/verdict`
  请求：`{ "action": "accept" | "reject", "merge_worktree"?: false, "discard_worktree"?: false, "notes"?: "...", "artifact_paths"?: [] }`
  返回：`{ "ok": true, "run": RunItem }`

### 2.3 实时事件流（SSE）
- `GET /api/v6/events?nonce=...` (`Content-Type: text/event-stream`)
  每条消息以标准 `event: <type>\ndata: <json>\n\n` 发送：
  - `ping`: `{ "ts": "..." }`
  - `run_chunk`: `{ "run_id": "...", "stage_id": "...", "attempt": 1, "stream": "stdout" | "stderr" | "thinking" | "tool", "text": "...", "ts": "..." }`
  - `run_updated`: `{ "run": RunItem }`
  - `terminal_chunk`: `{ "session_id": "default", "stream": "stdout" | "stderr" | "system", "text": "...", "cwd": "..." }`
  - `terminal_exit`: `{ "session_id": "default", "exit_code": 0, "cwd": "..." }`

### 2.4 文件树与目录规则继承
- `GET /api/v6/files/tree?only_changed=false`
  返回：`{ "ok": true, "tracking_mode": "git", "changed_count": 0, "rules": { "directory": ".", "values": {}, "sources": {} }, "env": { "strategy": "...", "python_executable": "..." }, "entries": [{ "path": "...", "name": "...", "kind": "directory" | "file", "status": "", "depth": 0 }] }`
- `GET /api/v6/files/read?path=...`
  返回：`{ "ok": true, "path": "...", "status": "", "size": 0, "content": "...", "diff": "...", "truncated": false, "rules": {} }`

### 2.5 统一模型池与原生用量日历（Pool & Metering）
- `POST /api/v6/pool/upsert`
  请求：`{ "id"?: "...", "host": "...", "model": "...", "tier"?: "standard", "default_effort"?: "medium", "account_ref"?: "default", "priority"?: 10, "enabled": true, "quota_status"?: "unknown" }`
  返回：`{ "ok": true, "pool": { "entries": [...], "workflow": {...} } }`
- `POST /api/v6/pool/workflow`
  请求：`{ "enabled": true, "paid_allowed": true, "enforce_paid_budget": false, "enforce_model_call_limit": false, "task_budget_cny": 1.0, "daily_budget_cny": 5.0, "max_model_calls": 20, "model_scope": "all" }`
  返回：`{ "ok": true, "workflow": {...} }`
- `POST /api/v6/pool/catalog-refresh`
  请求：`{ "host": "opencode" | "workbuddy" | "gemini" | "local" }`
  返回：`{ "ok": true, "host": "...", "models": ["..."], "pool": { "entries": [...], "workflow": {...} } }`
- `GET /api/v6/usage/calendar?year=2026&month=12&metric=output_tokens&date=`
  返回：
  ```json
  {
    "ok": true,
    "year": 2026,
    "month": 12,
    "metric": "output_tokens",
    "available_metrics": ["output_tokens", "input_tokens", "reasoning_tokens", "cache_read_tokens", "requests", "duration_ms"],
    "total_records": 0,
    "groups": [{ "key": "codex::gpt-6-astra", "host": "codex", "agent": "codex", "model": "gpt-6-astra", "color": "#10b981" }],
    "days": [
      {
        "date": "2026-12-03",
        "state": "actual" | "zero" | "estimated" | "unknown" | "none",
        "actual_total": 1200,
        "has_unknown": false,
        "has_estimated": false,
        "intensity": 0.65,
        "badge": "",
        "is_weekend": false,
        "is_today": true,
        "shares": [{ "key": "codex::gpt-6-astra", "color": "#10b981", "fraction": 1.0, "value": 1200 }],
        "hours": [{ "hour": 14, "key": "codex::gpt-6-astra", "model": "gpt-6-astra", "agent": "codex", "value": 1200, "quality": "actual" }]
      }
    ],
    "calls": [
      { "id": "...", "recorded_at": "...", "agent": "...", "model": "...", "task_id": "...", "outcome": "completed", "duration_ms": 1200, "observations": [], "review": null, "route": null }
    ]
  }
  ```
- `POST /api/v6/usage/collect-native`
  返回：`{ "ok": true, "imported_calls": 0, "sources_scanned": ["codex_jsonl", "opencode_stats"], "note": "..." }`

### 2.6 记忆画布、上下文归档与本地 7B 自动摘要（Context Studio）
- `GET /api/v6/memory?stage=&q=`
  返回：`{ "ok": true, "counts": {...}, "settings": { "retention_days": 30, "version_control": "git" }, "entries": [{ "id": "...", "stage": "active", "kind": "fact", "title": "...", "text": "...", "actor": "user", "updated_at": "...", "pinned": false }], "canvas_layout": { "version": 1, "nodes": [...], "edges": [...] }, "context_blocks": [{ "id": "...", "tier": 0, "content": "...", "chars": 120, "task_id": null, "created_at": "..." }], "context_status": {...} }`
- `POST /api/v6/memory/mutate`
  请求：`{ "action": "propose" | "confirm" | "pin" | "unpin" | "discard" | "restore" | "update_settings", "kind"?: "fact", "text"?: "...", "title"?: "...", "entry_id"?: "...", "retention_days"?: 30, "version_control"?: "git" }`
  返回：`{ "ok": true, "counts": {...}, "entries": [...] }`
- `POST /api/v6/memory/canvas`
  请求：`{ "layout": { "version": 1, "nodes": [...], "edges": [...] } }` -> `{ "ok": true }`
- `GET /api/v6/memory/scan-pool?pool_dir=` -> `{ "ok": true, "pool_dir": "...", "tree": {...} }`
- `POST /api/v6/memory/import-pool` `{ "pool_dir": "...", "paths": [...] }` -> `{ "ok": true, "imported": 1 }`
- `POST /api/v6/context/capture` `{ "content": "...", "task_id"?: "...", "source_label"?: "..." }` -> `{ "ok": true, "block": {...} }`
- `POST /api/v6/context/compress` `{ "block_ids": ["..."], "summary"?: "", "auto_7b": true, "task_id"?: "..." }` -> `{ "ok": true, "block": {...}, "summary_origin": "ollama:ds7b-fast:latest" | "extractive_fallback" | "manual" }`
- `GET /api/v6/context/expand?block_id=...&task_id=` -> `{ "ok": true, "expanded": {...} }`

### 2.7 真实交互终端与反馈/交接
- `POST /api/v6/terminal/exec` `{ "session_id": "default", "command": "..." }` -> `{ "ok": true, "started": true, "cwd": "..." }`（异步经 SSE `terminal_chunk` / `terminal_exit` 推送真实输出）
- `POST /api/v6/terminal/kill` `{ "session_id": "default" }` -> `{ "ok": true }`
- `GET /api/v6/handoff` -> `{ "ok": true, "summary_text": "...", "sha256": "...", "feedback": [...] }`
- `POST /api/v6/feedback` `{ "action": "create" | "update", "id"?: "...", "title"?: "...", "detail"?: "...", "state"?: "resolved", "note"?: "..." }` -> `{ "ok": true, "items": [...] }`

### 跨项目用量地图

`GET /api/v6/usage/atlas?month=YYYY-MM&source=workbench` 按 UTC+8 汇总登记目录的 SQLite 调用台账。
`source=native` 单独查询已导入的宿主日志。月份内每个项目返回逐日调用数、实测输入与输出合计及有计量的条数。
传入登记项目的完整 `project` 路径后返回该项目逐次记录，支持 `day=YYYY-MM-DD` 和 `offset`，每页 50 条。
查看明细不会切换工作目录。空台账、读取失败、实测零值和未知 Token 分别返回。
阶段记录的 `input_audit` 保存派发时的上下文块标识、来源、字符数、摘要哈希、上游阶段及目录规则。重做时连同该轮产物归档。

年度图传入 `view=contributions`、`month=YYYY-01` 和 `metric`，按项目、UTC+8 日期、宿主及型号返回 `days`。分时图使用 `view=hours&month=YYYY-MM&day=YYYY-MM-DD` 返回当日小时组。六个指标为 requests、input_tokens、output_tokens、reasoning_tokens、cache_read_tokens、duration_ms。组内附 calls、measured、value，全部缺失时 value 为 null。

画布保存支持提交当前 project 和布局以校验目标。共享池列出及导入均支持 scope 为 public、parent 或 local。通过 MCP 接入的客户端可用 workbench_shared_catalog 查看这些来源。私有笔记绑定于 MCP 服务启动时传入的项目与客户端。详细步骤见[模型手册](模型手册.md)。

桌面所有者使用 `GET /api/v6/memory/private?project=…&client=…` 读取选定分区，POST 同一路径并传入 `action=note` 或 `propose-project` 来写笔记或按 entry_id 提交项目候选。查询项目日明细可附 `hour=0..23`。

Token 年度和小时统计支持 `quality=actual|estimated`。默认仅累计实测值；选择 estimated 后 value 与 measured 分别为该口径的和及有值的记录数。逐次明细的输入输出始终为实测值。

年度视图附 `model_slots`，键为型号、值为持久化的配色编号。桌面按色相自上而下排布，地图和折线按同一型号合并宿主。模型颜色与日用量亮度在浅、深主题中共用。

### 产物恢复核验

`recover(action=submit)` 保存本次调用 ID、原异常、读取端 PID、路径及预期产物的 SHA-256。在有原调用 ID 且每个预期文件均有原始变更哈希的失败阶段，可提交相同文件供人工验收。恢复只读取产物。Windows 文件占用或权限拒绝时，阶段保留原状态并记录 evidence_failure。用户接受阶段时重新校验已恢复文件，成功后 acceptance_receipt 保存调用 ID、目标分支和文件哈希。artifact_acceptance.py 支持从桌面外复查同一次操作。
