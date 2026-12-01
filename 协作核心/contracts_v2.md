# 个人中台 v2 模块与接口契约（冻结版）

本契约供 Codex、OpenCode、WorkBuddy 三端并行实现与主脑联调共同遵守，严禁越出各自白名单文件。

## 1. 环境与运行基线
- 项目根：`C:\Users\LENOVO\Documents\ChatGPT\个人中台`
- C 盘自包含 Python：`.runtime\venv\Scripts\python.exe`（Python 3.12 + 官方 `mcp` SDK，标准库优先，不引入额外第三方包）
- UI 服务默认端口：`18771`（仅绑定 `127.0.0.1`）

## 2. 后端模块职责与函数签名

### 2.1 工单 1（Codex）：`env_resolver.py` + `model_strength_switch.py` + `executor_bridge.py`
1. `协作核心/env_resolver.py`：
   - `resolve_environment(workspace_root, target_rel_dir="") -> dict`
     - 按就近链解析执行环境：`target_dir/.venv|venv` -> 上级目录直至 `workspace_root` 的 `.venv|venv` -> C 盘工作台 `.runtime/venv` -> `sys.executable`。
     - 返回 `{"directory", "strategy": "reuse_nearest"|"workbench_runtime"|"isolated_hardlink", "python_executable", "source_dir", "ram_overhead_mb": 0, "disk_cloned": False, "uv_available": bool}`。
   - `plan_isolated_env(target_dir) -> dict`：仅生成 `uv venv --link-mode=hardlink` 计划说明，不静默全盘克隆。
2. `协作核心/model_strength_switch.py`：
   - 常量：`TIERS = ("flagship", "standard", "fast", "local")`，`EFFORTS = ("default", "off", "low", "medium", "high", "xhigh")`。
   - `recommend_strength(role: str, task_kind: str, risk: str) -> dict`：`role` 为 `"brain"` 或 `"worker"`，返回建议的 `tier` 与 `effort` 及理由。
   - `build_switch_spec(host: str, role: str, model: str, effort: str = "default", checkpoint_sha256: str | None = None) -> dict`：
     - `host == "codex"` -> `mode="auto_cli"`, `cli_args=["-c", f'model="{model}"', "-c", f'model_reasoning_effort="{effort}"']`（`effort=="default"` 时省略后者）。
     - `host == "opencode"` -> `mode="auto_cli"`, `cli_args=["-m", f"{model}#{effort}" if effort not in ("default","off") else model]`。
     - `host == "workbuddy"` -> `mode="auto_acp"`, `acp_options=[{"configId": "model", "value": model}, {"configId": "thought_level", "value": "high" if effort in ("high","xhigh") else "enabled"}]`（不支持 `low`/`off` 时若显式请求须返回明确拒绝而非伪装生效）。
     - `host == "antigravity"` -> `mode="manual_guided"`，返回带 `checkpoint_sha256` 的双维（型号 + 思考档次）手动切换步骤与待确认结构。
   - `discover_workbuddy_models(wb_home: str, wb_profile: str) -> dict`：
     - 动态查找 `wb_profile/cache/acc-product-config-v3*.json` 最新文件注入 `ACC_PRODUCT_CONFIG_PATH`，解析 `availableModels` + `configOptions`（含 `model`、`thought_level`、`context_window`），允许合法 `/` 模型 ID，返回过滤审计列表，绝不读取认证存储正文。
3. `协作核心/executor_bridge.py`：
   - 在项目的 `.workbench-connector/exchange.sqlite3` 中维护 `brain_leases` 表（`task_id`, `primary_brain`, `reviewer_brain`, `mode` (`single`|`dual`), `lease_token`, `verdict_a`, `verdict_b`, `status`）。
   - `assign_brains(project, task_id, primary_brain: dict, reviewer_brain: dict | None = None) -> dict`
   - `record_brain_verdict(project, task_id, brain_id: str, actor_worker: str | None, verdict: str, evidence: str) -> dict`：
     - 禁止执行者自己验收自己的产出；双主脑模式下若 `verdict_a != verdict_b`，状态自动转为 `"awaiting_user_verdict"`，不得互相覆盖。

### 2.2 工单 2（OpenCode）：`memory_flow.py` + `pool_import.py`
1. `协作核心/memory_flow.py`：
   - 存储根：`<project>/.workbench-memory/`（含 `events/<actor>.jsonl`、`index.sqlite3` FTS5、`settings.json`、`grants.json`，以及 `version_control == "git"` 时该子目录内独立的 `.git` 仓库）。
   - `MemoryFlow(project)`：
     - `append_event(actor, event_type, kind, payload, *, entry_id=None, evidence=None, fact_time="unknown", grant_token=None) -> dict`
       - 项目内 `capture` / `propose` / `cite` / `verify` 及 `fact|lesson|risk` 的 `confirm` 免授权；
       - 修改已生效的 `decision` / `agreement` 或调用 `update_settings` **必须校验并单次核销 `grant_token`**（过期、已用或目标不符一律抛 `MemoryFlowError`）。
     - `issue_grant(target: str, ttl_seconds: int = 600) -> dict`：签发单次授权令牌。
     - `rebuild_index() -> dict`：从全部 JSONL 重建当前投影与 FTS5 索引；自动检测引用证据文件 SHA-256 变化并标为 `"needs_review"`；超过 `retention_days`（默认 30 天）未引用/未验证且未 `pin` 的条目自动标为 `"discarded"`（软废弃，可 `restore`）。
     - `query(stage: str | None = None, q: str = "", limit: int = 50) -> dict`
     - `feed(reader_id: str, advance: bool = True) -> dict`：按游标返回增量事件。
2. `协作核心/pool_import.py`：
   - 共享池根目录显式传入（默认 `<project>/.workbench-pool-demo` 或用户配置路径，默认与项目记忆完全隔离）。
   - `scan_pool_tree(pool_root) -> dict`：返回分级文件夹与记忆条目树。
   - `import_to_project(pool_root, rel_paths: list[str], memory_flow: MemoryFlow, actor: str = "user") -> dict`：**复制**导入到项目记忆流，自动打上 `pool_source` 与快照哈希。
   - `export_to_pool(entry: dict, pool_root, folder: str) -> dict`：执行路径、API Key/Token、邮箱正则脱敏扫描，命中敏感信息直接拒绝导出。

## 3. HTTP v2 路由契约（由主脑在 `api_v2_routes.py` 组装，供前端模块调用）

- `GET /api/workbench/v2/overview` -> 返回项目绑定、环境解析状态（`env_resolver`）、主脑与执行端模型/强度状态、各状态任务计数、记忆计数及额度快照（未知标 `null` + `observed_at`）。
- `POST /api/workbench/v2/switch` -> `{host, role, model, effort, confirm_manual?}` -> 返回切换计划或生效结果。
- `POST /api/workbench/v2/leases` -> `{task_id, action: "assign"|"verdict", ...}` -> 多主脑分配与交叉裁决。
- `GET /api/workbench/v2/memory?stage=&q=` -> 返回记忆条目列表、统计计数、当前设置（`retention_days`, `version_control`）。
- `POST /api/workbench/v2/memory` -> `{action: "propose"|"confirm"|"pin"|"restore"|"issue_grant"|"update_settings", ...}`。
- `GET /api/workbench/v2/pool` & `POST /api/workbench/v2/pool/import` -> 共享池分级树与勾选复制导入。
