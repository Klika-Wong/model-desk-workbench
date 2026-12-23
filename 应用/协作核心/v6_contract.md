# 个人中台 V6 统一架构与前后端冻结契约

### 自适应上下文与收益

任务对话可选 context_mode 取 auto（默认）、light、full、no_memory。仅改变常驻预览和长交接。自动按目标与问题长度、文件及验收数量分配 240、600、1200 个常驻正文字符。Antigravity 上报占用达到 80% 或输入超过 4000 字时自动降到 240。阶段按提示与上下文、依赖数选档，手动资料单独装配。长交接按整行抽取，保留 revision、author，摘录含 truncated、original_chars 和 full。重点超限返回原文。workbench_task_handoff 可选 view=compact 只读，默认 full 保留原读写和修订检查。workbench_project_brief 的 memory_budget 另支持 auto，task_id 隔离回执，remaining_chars 可将自动正文限制在剩余字符的四分之一。工具和资料仍可按需选择。

GET workspace/task-progress 仅 context=1 附带 context_stats。取本任务及宿主最近 60 个 chat 记录中具备指标的 completed 轮。reference_bytes 按未精简且不复用的工作台附加块计，no_memory 两边排除常驻。sent_bytes 按实际装配的 UTF-8 附加块计，均含分隔符，不含问题、宿主内部提示和传输封装。reused 数未变块，shortened 数实际附加摘录轮，last_budget 为最近预算。rounds 为有效轮数，input_tokens 合计与 first_ms 中位数分别附 reported 和 timed 样本数。按需合并原生补录。无模型调用或额外轮询。


`GET /api/v6/workspace/guide` 返回安装目录中的功能与目录说明，content 为 Markdown 正文。传 project 时把该项目已有的目录导航放在首段，目录与当前项目不一致返回 409。

`GET /api/v6/workspace/resources/{skills|magpie|calls}?project=工程绝对路径` 按当前项目读取技能文件、Magpie 实际分配或调用元数据；calls 的 offset 按 20 条翻页。POST workspace/resources/magpie 接受 project、skill、agents，复用 Magpie 的项目分配和读回验证。切换项目后旧请求返回 409。

`GET /api/v6/runs/{id}/benefit?project=工程绝对路径` 返回当前任务已计量 Token、调用数、已验收阶段数、历史样本数值与会话标识、中位数、范围、用量节省百分比和整任务验收差值（百分点）。跨项目返回 409，未知值为 null。该读取不触发采集或模型推理。`GET workspace/cooperative-tasks` 列出当前项目最近 50 项协作任务；`GET workspace/cooperative-tasks/{id}/benefit` 以相同结构返回有归属依据的局部用量，partial 为 true。这两个接口均要求 project 参数。收益响应的 by_model 按执行端和型号汇总 calls 及 tokens。WorkBuddy MCP 的 task_id 可选；无任务 ID 的消息归入项目调用记录。输入和输出合计不含单列的缓存计量。连接器估算的 turn_count 是反重力任务消息登记数，pending_turns 是尚无原生计量记录的登记数。POST agy/prompt 可传当前项目 task_id；agy/agent 保留 MCP 传入的 task_id。调用列表按原生事件 ID 去重并显示已核对的任务归属。

桌面「首次使用」绑定打开时的项目。程序发现和记忆发现分别报告；用户级与手动登记来源仅供桌面显式选择。导入复用候选、来源与去重记录。first_use.py 提供 inspect / connect / register 命令。网络设置由当前 Windows 用户持有。GET / POST network/settings 的响应含 settings、gateway_url 和 warning。配置损坏时返回系统代理、关闭桌面网关和恢复提示，保存前保留原文件。关闭设置会通知本安装的桌面网关退出并等待端口释放，独立实例通过其控制台管理。

项目记忆页使用 memory/setup（POST project）、memory/agent-sources（GET project）、memory/import-agents（POST project, paths）。配置返回逐客户端状态（clients）与最近一次成功 MCP 读取的工具及时间（reads）；扫描返回 client/path；导入返回 added/updated/duplicate/review/errors。仅接受当前项目的已发现来源。Antigravity ACP 用项目路径派生的服务名绑定记忆，避免与本机已有的全局 personal-workbench 重名。

本文档为 V6 重构的唯一冻结接口契约。后端引擎（`协作核心/v6_*.py` + `桌面程序/v6_window.py`）与现代前端（`前端v6/`）并行开发，严格按本契约对齐。

Windows 桌面启动及选择项目时，向 Claude Code 登记项目级本地 stdio 服务。MCP 的 workbench_connection 返回 project、next_tool、when_no_task、workbuddy_gateway；目录可达与推理验收分别记录。

桌面「设置 → 首次使用」中 WorkBuddy 行的「切换型号」操作读取本机窗口控件，选中的菜单原文须与实时条目一致，回读当前型号后确认。

Claude Code 的网页设计预览使用 Vite 的 design 模式，在 127.0.0.1:5176 渲染相同的 React 源码。此模式从内置示例读取工作区与概览，未提供的接口及写操作返回 403。正式桌面服务继续使用会话认证。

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
项目切换在目标项目初始化、接入配置和目录登记完成后发布。准备期间，任务列表、bootstrap 和新建的事件连接继续使用当前项目；登记失败时保留原选择。选择和移除目录在同一服务内串行。

已登记的目录在 bootstrap 和 projects/select 的 active_project.name 返回登记名称。挂载时创建 .workbench/项目导航.md，已有导航和项目自写摘要保留。项目 MCP 的 workbench_project_brief 在导航存在时返回相对路径 project_map。

项目列表统一使用 bootstrap.projects。首次升级将 desktop/workspace.json 中可访问、尚未登记的绝对路径并入 .workbench/roots.json；之后以工作目录登记为准。
工作区概览不再返回 old_projects 和 legacy_spaces。任务队列和项目记忆档案在展开时分别 GET workspace/legacy-tasks 和 workspace/legacy-memory，传入 project 可校验当前目录，目录已切换时返回 409。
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
- `bootstrap.projects` 为已登记路径的平面列表，附 `parent_path`（最近已登记祖先）、`relative_label`、`primary`、`available`。失效登记可移除。主工作台置顶。
- `POST /api/v6/projects/open` 接收 `path`，在资源管理器打开已登记目录，返回 `path`。
- `POST /api/v6/projects/remove` 接收 `path`，仅移除该登记，返回 `active_project` 和 `projects`。移除当前项回到最近可用的已登记祖先或主工作台；子项保留，主工作台不可移除。
- 当前项目的文件树规则与任务派发按主工作台、已登记祖先、当前项目及项目内目录逐字段覆盖并记录来源。环境在所属顶层登记范围内就近查找。任务与记忆仍按当前项目路径读写。

### 2.2 统一任务与多阶段 DAG 流水线（Mission Control）
桌面端的任务写请求（创建、取消和各阶段操作）携带 `expected_project`，值为点击时所属项目的完整路径。服务在调用执行器前核对路径，项目已切换时返回 HTTP 409。旧客户端可省略此字段。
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
  同一临时或已登记项目可由多个实例打开。执行、复审和重做按任务互斥。重开时保留仍由其他实例执行的阶段；执行进程退出后，再次进入项目会把遗留的 running 或 reviewing 阶段标为 pending_recovery，并记录 interrupted_from。重开本身不派发任务。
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
  - `submit`：确认当前轮次的真实派发回执、核验声明的产物且至少一项不同于派发前基线后，可恢复到 submitted。不调用模型，不自动验收。调用预留或上一轮产物不能代替本轮证据。
  - 已提交或复审中断的阶段可以凭原调用和未变更的提交快照重新打开验收。没有可验证回执或产物的旧记录须显式重试；同一产物在人工验收时再次核对哈希。
  - 上游仍须 accepted；已关闭/丢失的隔离工作区、已有执行结果的下游阶段禁止原地重做。
  - `dispatch_receipt` 记录本轮调用 ID（`call_id`）、轮次（`attempt`）、是否已交给执行端（`handed_off`）和派发前各声明文件的 SHA-256（`before`，新文件对应 null）。重做时清空回执。
  - Stage 增加 `attempt`（初始 1，旧数据缺省为 1）、`attempt_history`（历史阶段快照）、`recovery_log`（操作、说明、原状态、时间、轮次）、`verdict_notes`。
- `POST /api/v6/runs/{run_id}/cancel`
  WorkBuddy 本地 ACP 网关等待响应头或流式正文时也响应取消。提示词已发送时，执行器向该会话发送一次停止通知，随后关闭该连接。账本记录中断，宿主侧的执行结果仍可能未知。
  请求：`{ "reason": "用户停止" }` -> `{ "ok": true, "run": RunItem }`
  取消写入项目 SQLite 后返回；执行该任务的实例会将停止事件送达当前执行器或复审器。响应表示取消请求已提交，执行器的退出还需完成。其他任务和显式重做的新轮次有各自的停止事件。
- `GET /api/v6/runs/{run_id}/diff?path=`
  返回：`{ "ok": true, "worktree_branch": "...", "files": [{ "path": "...", "status": "M", "additions": 10, "deletions": 2 }], "diff": "...", "content": "..." }`
- `POST /api/v6/runs/{run_id}/stages/{stage_id}/auto-review`
  请求：`{ "reviewer_host": "opencode", "reviewer_model": "openai/gpt-6-astra", "reviewer_effort": "high" }`
  功能：启动非执行者模型在只读模式下独立审查本次 Diff 与验收标准，完成后更新 `stage.review = { "reviewer_host", "reviewer_model", "verdict": "accepted" | "rejected" | "inconclusive", "summary", "evidence_sha256", "reviewed_at" }`，但最终 Stage 状态仍留待用户点击验收确认或采纳！
  返回：`{ "ok": true, "run": RunItem }`
- `POST /api/v6/runs/{run_id}/stages/{stage_id}/verdict`
  请求：`{ "action": "accept" | "reject", "merge_worktree"?: false, "discard_worktree"?: false, "notes"?: "...", "artifact_paths"?: [], "expected_snapshot"?: "..." }`
  返回：`{ "ok": true, "run": RunItem }`

隔离工作区关闭后只保留历史变更，不再读取工作区源码或接受新的验收与复审。指定 path 时只展示该文件的 Diff；无法可靠区分文件的旧快照返回空 Diff。
变更接口返回整个文件清单的 `snapshot`，查看单文件与全部变更使用同一摘要。桌面验收携带 `expected_snapshot`；旧客户端省略时按阶段提交的文件清单核对。已变更的复审记录转为 inconclusive，刷新 Diff 后可人工确认或重新复审。无 Git 的项目须明确关闭隔离，变更页只能核对已声明的产物。
合并前保存本次验收的备注、证据、产物摘要、源提交和目标提交。目标分支更新后，如 SQLite 回执事务失败，重启或再次发送同一阶段的 accept（包括桌面默认未勾选合并的重试） 会按原始验收资料补写回执。重复请求沿用已保存的回执。`acceptance_receipt.merged_commit` 是已验收的任务提交，`merge_commit` 是证明它已合入的目标提交（已包含源提交时为目标分支当时的 HEAD）。恢复核对原目标分支的历史。
合并成功后若 `cleanup_pending` 为 true，保留工作树路径，`cleanup_error` 记录清理错误。解除占用后可 `POST /api/v6/runs/{run_id}/cleanup`（携带 expected_project）仅重试清理。

工作树原目录已移走时，已合并任务可重试清理；已提交阶段可以显式发送 `action: "reject", discard_worktree: true` 丢弃任务工作树，并沿用已有变更证据。清理按 Git 登记的完整原路径和任务分支定位；锁定或分支不符时返回清理错误。其他工作树的登记和移走的目录保留。

### 2.3 实时事件流（SSE）
- `GET /api/v6/events?nonce=...` (`Content-Type: text/event-stream`)
  每条消息以标准 `event: <type>\ndata: <json>\n\n` 发送：
  - `ping`: `{ "ts": "..." }`
  - `run_chunk`: `{ "run_id": "...", "stage_id": "...", "attempt": 1, "stream": "stdout" | "stderr" | "thinking" | "tool", "text": "...", "ts": "..." }`
  - `run_updated`: `{ "run": RunItem }`
  - `terminal_chunk`: `{ "session_id": "default", "stream": "stdout" | "stderr" | "system", "text": "...", "cwd": "..." }`
  - `terminal_started`: 新命令开始时发送 `session_id` 与 `cwd`。
  - `stream_reset`: 单个订阅者积压超过 512 条或重连游标超出保留范围时，服务端发送当前项目的 `runs` 列表及默认终端的 `terminal`（含 `session_id`、`cwd`、`running`）。客户端替换任务快照，提示跳过的实时输出，随后继续接收事件。事件 ID 标记快照边界；此边界及更早的实时片段均已跳过。读取期间若任务状态变化或终端命令开始、退出，服务端重新取快照。其他订阅者独立消费。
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
- `GET /api/v6/usage/native`
  读取当前项目最近保存的采集结果。返回 `{ "ok": true, "opencode": null, "report": null }`。两个字段分别取最近的 OpenCode 快照和采集报告，尚无对应记录时为 null。读取不会启动采集。
- `POST /api/v6/usage/collect-native`
  增量采集当前项目。可传 `{ "project": "当前项目绝对路径" }` 核对项目。成功响应在顶层返回 `ok`、`opencode` 和下列报告字段。GET 返回的 `report` 使用相同字段。
  - `imported_calls` 为本次新增调用数，`observed_at` 为观测时间。
  - `sources` 为逐来源列表。每项包含 `name`、`note` 和 `imported`（数值或 null），可选 `input_tokens`、`output_tokens` 为该来源的项目累计值。
  - `sources_scanned` 为扫描的来源标识列表，`note` 为采集摘要。

### 2.6 记忆画布、上下文归档与本地 7B 自动摘要（Context Studio）
- `GET /api/v6/memory?stage=&q=`
  返回：`{ "ok": true, "counts": {...}, "settings": { "retention_days": 30, "version_control": "git" }, "entries": [{ "id": "...", "stage": "active", "kind": "fact", "title": "...", "text": "...", "actor": "user", "updated_at": "...", "pinned": false }], "canvas_layout": { "version": 1, "nodes": [...], "edges": [...] }, "context_blocks": [{ "id": "...", "tier": 0, "content": "...", "chars": 120, "task_id": null, "created_at": "..." }], "context_status": {...} }`
- `POST /api/v6/memory/mutate`
  请求：`{ "project": "操作发起时的项目绝对路径", "action": "propose" | "confirm" | "pin" | "unpin" | "discard" | "restore" | "update_settings", "kind"?: "fact", "text"?: "...", "title"?: "...", "entry_id"?: "...", "retention_days"?: 30, "version_control"?: "git" }`
  返回：`{ "ok": true, "counts": {...}, "entries": [...] }`
  写入若缺少项目或项目已切换，返回 HTTP 409；软废弃的条目恢复到废弃前的状态，不代替确认。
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

界面默认使用 `source=live`，按 UTC+8 自然年、日或小时读取各宿主原生请求及登记项目的本地执行记录。年度响应的 available_projects 包含来源标注的项目，@unassigned 表示缺少目录。年度请求及带 day 的分时请求分别返回全年和选中日期的 billing，按模型公司返回 amounts（按来源单位）、calls 和 missing。errors 标明读取不完整的宿主。未提供的金额与实测零分别处理。

`GET /api/v6/usage/atlas?month=YYYY-MM&source=workbench` 按 UTC+8 汇总登记目录的 SQLite 调用台账。
`view=token-totals&source=live|native|workbench&month=YYYY-MM&day=YYYY-MM-DD` 返回所选来源截至该日的实测 Token 汇总，可加 `project` 筛选。当日按 UTC+8 计算。`as_of` 是该日，`periods.today/week/month` 分别从当日、当周周一和当月一日开始；每个期间含起止日期 `start/end`（含当日）、`calls`、`input`、`output`、`total` 与 `partial`。合计只累加已知输入和输出，不另加缓存、推理或估算。任何一侧缺失或有源读取失败时标记 `partial=true`；整段完全缺少计量时为 null，成功读取且无调用时为 0。live 另返回 by_host（每项含 host 和同结构的 periods）及 coverage_note；各来源与总计共用同一批去重后的记录。live 按宿主格式合并互斥项：OpenCode V2 的缓存读写计入输入，推理计入输出；Claude 的缓存读写和 AntiGravity 单列的缓存读取计入输入；Gemini 的独立思考量按宿主总量核对。已含缓存、推理的输入输出不再叠加。
`source=native` 单独查询已导入的宿主日志。月份内每个项目返回逐日调用数、实测输入与输出合计及有计量的条数。
传入登记项目的完整 `project` 路径后返回该项目逐次记录，支持 `day=YYYY-MM-DD` 和 `offset`，每页 50 条。
查看明细不会切换工作目录。空台账、读取失败、实测零值和未知 Token 分别返回。
阶段记录的 `input_audit` 保存派发时的上下文块标识、来源、字符数、摘要哈希、上游阶段及目录规则。重做时连同该轮产物归档。

年度图传入 `view=contributions`、`month=YYYY-01` 和 `metric`，按项目、UTC+8 日期、宿主及型号返回 `days`。分时图使用 `view=hours&month=YYYY-MM&day=YYYY-MM-DD` 返回当日小时组。六个指标为 requests、input_tokens、output_tokens、reasoning_tokens、cache_read_tokens、duration_ms。组内附 calls、measured、value，全部缺失时 value 为 null。旧单任务降级的 Token 图按实际执行候选的观测分组。请求数、总耗时和明细保留一条逻辑调用，以箭头标出涉及的宿主和型号。缺少逐次观测的旧回执以整条路径显示已记录数值。

画布保存支持提交当前 project 和布局以校验目标。共享池列出及导入均支持 scope 为 public、parent 或 local。通过 MCP 接入的客户端可用 workbench_shared_catalog 查看这些来源。私有笔记绑定于 MCP 服务启动时传入的项目与客户端。详细步骤见[模型手册](模型手册.md)。

桌面所有者使用 `GET /api/v6/memory/private?project=…&client=…` 读取选定分区，POST 同一路径并传入 `action=note` 或 `propose-project` 来写笔记或按 entry_id 提交项目候选。查询项目日明细可附 `hour=0..23`。

Token 年度和小时统计支持 `quality=actual|estimated`。默认仅累计实测值；选择 estimated 后 value 与 measured 分别为该口径的和及有值的记录数。逐次明细的输入输出始终为实测值。

年度视图附 `model_slots`，键为型号、值为持久化的配色编号。桌面按色相自上而下排布，地图和折线按同一型号合并宿主。模型颜色与日用量亮度在浅、深主题中共用。

### 本机模型接入

模型入口只监听 127.0.0.1:18779，通过 DPAPI 保管本机凭据。项目连接器按需读取桌面或供应商目录。服务在转发 Messages、模型目录或计量请求前验证固定上游 127.0.0.1:3425 的监听程序和 Windows 出站规则，验证失败返回 503 offline_policy。客户端状态检查只查询工作台回环地址。云推理和联网绘画在此模式下不可用。

工作台 MCP 的技能接口面向已绑定项目。workbench_magpie_skills 按需返回名称、分配和 Magpie 登记的落地位置。workbench_magpie_set_skill 使用 Magpie 的项目命令管理显式指定的完整客户端列表。绘画接口连接 3425 的 /mcp/magpie/image，使用独立的当前用户 DPAPI 凭据，仅授权 magpie-image/generate_image 和 magpie-image/generation_result。发起绘画时，专用密钥的模型范围设为本机图片设置中的具体型号。workbench_magpie_draw 只传提示和显式配置的绘画型号；异步任务 ID 绑定到当前项目。大图链接指向原回环服务。workbench_magpie_image_status 只做发现。WorkBuddy 推理密钥继续禁用 MCP。

### 产物恢复核验

`recover(action=submit)` 保存本次调用 ID、原异常、读取端 PID、路径及预期产物的 SHA-256。在有原调用 ID 且每个预期文件均有原始变更哈希的失败阶段，可提交相同文件供人工验收。恢复只读取产物。Windows 文件占用或权限拒绝时，阶段保留原状态并记录 evidence_failure。用户接受阶段时重新校验已恢复文件，成功后 acceptance_receipt 保存调用 ID、目标分支和文件哈希。artifact_acceptance.py 支持从桌面外复查同一次操作。

### Antigravity 账号额度

`GET /api/v6/usage/antigravity-quota` 查询当前 Windows 用户已登录的 Antigravity 桌面进程。`groups` 含原生分组名称 `name`、百分比 `5h` 和 `weekly`，未提供的窗口为 null。`refreshed_at` 为服务成功读取的 UTC 时间。离线或失败时返回空组、空时间及 `error`。优先查桌面账号；无可用窗口时在个人账号线路调用 agy usage --json。source 为 desktop、cli 或 null，保留宿主原生的共享额度分组。

## Antigravity 项目会话

GET agy/state?project=当前项目绝对路径。POST agy/connect、agy/model、agy/prompt、agy/permission、agy/cancel、agy/close 传 project，除 connect 外传 state 返回的 session。model 和 prompt 传相同的目录型号 ID，prompt 另传 text。permission 传请求 id 和一次性 choice，null 取消。所有操作使用 V6 本地授权；项目冲突返回 409。响应包含 phase、session、models、model、messages、permissions、usage 和 error。连接和发送前检查本机网关配置。已启用的自定义网关返回明确错误；个人会话关闭额外积分消费。连接使用个人账号 OAuth；目录按宿主返回的 Gemini、Claude、Orchestrator 筛选。中台持久保存会话绑定，断开后按项目和主题恢复。

## 项目接入与跨端对话

POST projects/select 对选中目录配置项目级 MCP，返回 clients（按宿主的 configured、not_installed 或需处理的具体状态）。同名冲突保留原配置。项目 MCP 的 workbench_connection 返回协作说明。workbench_handbook 可列目录或读取章节，workbench_task_handoff 按项目与任务读写带版本的交接摘要。workbench_antigravity 的 task_id 映射为会话主题，发送时附上最新交接。POST agy/connect 支持 topic、fresh、resume_id。会话状态返回 topic、session。POST agy/agent 供本机 MCP 桥使用，按桥接请求的已登记项目定位独立会话，无须在前台选中，开放 state、connect、model、prompt。MCP 的 ask 组合连接、选型和一次 prompt，state 查询实际回复。项目接入遇到文件并发更新或短时占用时，每个客户端独立重试一次。桌面聊天发现票据由当前 Windows 用户的 DPAPI 加密，绑定发布进程及其创建时间。连接器先在回环连接上向同一路径发送 HEAD 核验服务实例，核验通过后在原连接发送已认证的 POST。实例退出只撤销本次发布。旧版票据需重新打开桌面更新。工具授权沿用桌面流程。

## Gemini终端

POST gemini/open 接收 project，必须等于桌面当前选中的绝对路径。成功返回 project 和 pid。Antigravity 原生 MCP 服务只为已挂载项目提供 open_gemini_cli。

## 本机今日用量

GET usage/companies/today 按 UTC+8 返回可读取的本机调用。companies 按模型所属公司分组，可展开 models（含 host）；calls、input、output 和对应 known 记录数分别统计。errors 表示部分来源读取失败。托盘、今日详情共用这一读数。

## 本机连接检测

V6 桌面设置按当前 Windows 用户保存开关。开启时后台读取本机诊断，工作台 Codex 阶段在新进程启动前核对冷却期。桌面按需启动用户选择的 Antigravity 程序并核对窗口。检测启用时，底栏提供最近报错入口，合并 Codex 最近 24 小时的 429 和本次桌面会话检测到的异常，按时间倒序展示最多 20 条。

### 项目模型与本机运行
项目快照的 pool_refresh_pending 为 true 时，宿主探测或模型池写入仍在进行。界面暂用最近一次完整视图，首次没有视图时模型列表为空，未观测的安装状态为 null。桌面会重读当前项目的模型池；实际派发会在探测后持写锁重新核对开关和当日用量，再预留调用。

模型池写操作可传 project 校验项目；catalog-refresh 加 preview=true 仅返回 host 和 models，不启用候选。原调用保持兼容。
GET machine/resources 返回 cpu_percent、memory_total 和 memory_used（字节），首次 CPU 采样为空。GET machine/harness 返回 installed、running、enabled；POST machine/harness 接收布尔 enabled，仅保存启动偏好。
GET network/antigravity 返回 gateway、managed、external、available；GET network/antigravity/models 返回本机 Magpie 可选型号。POST network/antigravity 接收 model（目录内型号或 null 恢复原生），返回重新读取的线路状态。

GET network/client-routes 查询各客户端的接口接管记录；GET network/client-models?client= 查询可选兼容型号；POST network/client-routes 接收 client、model（null 表示恢复）。GET/POST network/compatible 读写回环转发目标。密钥只写入，读取返回 authenticated。

GET machine/resources 返回 CPU、物理内存、活动网卡上下行字节/秒、代理模式与端口、最近错误。POST machine/proxy-check 手工测试一个不带用户数据的 HTTPS CONNECT。

GET memory/merge-public?project= 返回只读来源对照 review（文件、相同条目、同题差异、共同引用）并生成预览，POST memory/merge-public 接收 project 和选中 ids，重新校验后写入公共池并返回写入与已存在数量。

项目记忆优先开关：POST memory/priority，字段 project、enabled，回执 enabled。配置读取见 memory/setup 的 priority。 enabled / priority 仅在 AGENTS.md、CLAUDE.md、GEMINI.md 三个托管指引均有效时为 true；新增 priority_status（enabled、state、clients），state 为 enabled / partial / disabled，clients 按文件名给出 enabled / disabled / needs_review。链接、不可读和非普通文件指引仅报告 needs_review，不阻断连接查询，修改仍拒绝。旧前端仍只展示布尔值，不新增部分开启指示；部分开启可重新启用补齐缺失指引，也可通过 API 明确关闭，已编辑或不安全指引需先核对。MCP workbench_connection 每次查询当前状态（project_memory_priority、project_memory_priority_status），project_memory_priority_reconnect_required 为 true 时表示启动指引与当前全局开关不同，应重新连接；这不会撤回模型已读取的上下文。

## 项目任务对话
在 /api/v6/workspace/task-dialogue 下，GET 按 project、task_id 和 host 返回最近 60 轮持久回执；POST 接收 project、task_id、host、model、text 发起任务对话。host 可选 codex（默认）、workbuddy、opencode、claude、gemini。Claude Code 和 Gemini CLI 首轮使用新 UUID，续轮传 --resume 和同一个 UUID，并核对初始化回执。Claude Code 的可写轮次允许在当前工作目录使用文件编辑工具，只读轮次关闭工具。Claude Code 的 ollama/ 前缀仅指向回环 Ollama。未获得有效回复时不录入对比表。OpenCode 续聊前验证会话所属目录，WorkBuddy 使用原生 ACP 的 session/load 并忽略历史回放。Antigravity 沿用 agy/connect 与 agy/prompt。任务和当前项目须一致。首个正文事件记为 first_ms；usage 记录该轮的原生计数。replay 和推理事件不计入首字。恢复同一会话时发送变更块和移除键。相同任务的在途或未知轮次不自动重放。

桌面端 GET agy/pending 汇总已打开会话的待授权操作。POST agy/pending 需携带原项目、会话、请求 ID、标题、详情及本次选择，沿用宿主的有效选项。

GET usage/account-limits 按当前项目返回 Codex 原生窗口读数和 OpenCode 最近同步的预算；实测来源附观测时间。

GET agy/workdirs 列出当前项目及经 Git 确认的工作树。连接时可显式传 workdir；会话恢复按目录与主题匹配。宿主以 --sandbox 启动。未启用系统隔离时，原生文件工具可读取工作树以外的文件。按项目和执行目录登记的 Windows AppContainer 模式使用独立宿主身份、配置目录与会话绑定，禁用通用 MCP。启动或认证失败时不回退。当前工作树内的普通文本读取以宿主隔离令牌打开并校验同一文件句柄。已明确范围的原生文件读取和编辑自动选择 allow_once；混合路径、命令和不明确的工具请求仍须审核。沙箱会话可通过 ACP fs/read_text_file 申请单个非隐藏、单链接的 UTF-8 文件。工作台核对原请求、会话、项目、路径及文件身份后仅回传一次，大小上限为 64 KiB。此操作不修改 ACL，拒绝、取消与重启均不保留许可。scoped 表示当前选择的管线，模型可用性另取决于握手和真实回复。

GET agy/workdirs 只返回允许连接的执行目录。agy/state 的可选 connection_step 区分 authentication、session、catalog 和 ready。桌面同源链接 /desktop/antigravity-login 仅为当前项目、工作树和主题开启原生授权窗口。授权码直接写入此隔离进程的标准输入。 配置无凭据的本机 HTTP 代理后，已隔离目录的主按钮为「通过本地中转连接」（network_route=local-relay），需要可运行的 Node.js。工作台仅为本次会话转发允许的 Google TLS 连接。 已启用系统透明中转时，在隔离目录点击「通过系统路由连接（TUN）」。该连接使用 network_route=system，跳过进程代理，由操作系统决定出口。按钮本身不启停虚拟网卡。

### 历史与缓存

在当前项目调用 `GET history/retention` 或 `GET history/tasks`，可传 query.project。后者按任务/宿主汇总最近 100 组续聊回执，返回 turns、updated_at、消息及增量上下文载荷 bytes、原生 cache_read_tokens 与 cache_write_tokens（缺失为 null）。`POST history/retention` 需 project、mode（manual / quarterly / custom / never）和 days（1–3650）。quarterly 每 3 个自然月运行，保留期为 90 天。自定义的间隔与保留期均为 days。never 取消排期并禁止预览与清理；策略变更后需重新预览。工作台运行中每小时检查已登记项目，重开会补查到期策略。

`POST history/preview` 需 project、days，返回 cutoff、token、eligible、total_bytes 与分类 groups。bytes 是主要记录的载荷大小，不等于释放的磁盘空间。15 分钟内以相同 project、days 和 token 调用 `POST history/cleanup`；过期或候选变化须重做预览。清理已结束 V6 运行及连接器任务、子记录、对话、计量、已关闭反馈、原生统计特征和到期上下文。保留未结束/待审任务、结果未明的轮次、开放工作树、仍引用的原文与采集去重游标。保留外部客户端文件、公开报告、手工归档和持久记忆。

### 客户端密钥绑定

GET / POST network/harness-keys 返回 hosts 列表，各项含 id、label、mode、source、sources（来源的 id 与 label）。POST 接收 host（claude 或 gemini）、mode。auto 指定 source，manual 提交 key，off 清除该绑定。来源按供应商限制，手动密钥使用当前用户的 Windows DPAPI 存放。响应只包含绑定状态和来源标识。工作台沿用已配置的网络代理，密钥只传到相应宿主的新进程，Claude 的 Ollama 模型使用本机认证。云端绑定可能产生供应商费用。

POST workspace/task-dialogue 可传 project、task_id、host、action=reconcile、turn_id，人工确认原生会话已结束后解除最后一轮 pending/unknown。执行仍占用该任务和宿主时返回冲突；保留原文与用量，状态为 reconciled，不触发模型调用。后续相同配置复用已绑定会话并重新提供任务上下文。

Gemini 的 POST workspace/task-dialogue 成功回执包含 requested_model、actual_model 和 model_source。native_session 表示当前项目和完整原生会话 ID 匹配，本次启动后追加的助手记录与可见回复一致。仅有初始化型号时 model_source 为 request_only，actual_model 为空。

history/tasks 的 cache_write_tokens 是本组所有留存轮次的宿主写缓存总量。Claude 的 cache_creation_input_tokens、OpenCode 的 tokens.cache.write 和 WorkBuddy 的 cachedWriteTokens 或原生助手回执可提供该字段，缺失用 null，明确零值保留 0。独立历史补记仅接受相同项目、会话、提示摘要、助手回复和既有计数一致的已完成轮次。清理所属任务时一并清理补充回执。
