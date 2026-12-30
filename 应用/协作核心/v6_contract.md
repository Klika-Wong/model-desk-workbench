# 个人中台 V6 统一架构与前后端冻结契约


### macOS 上的 V6 桌面服务

非 Windows 系统仍使用 `127.0.0.1`、随机端口和独立会话 nonce。即使窗口请求 `desktop_chat=True`，也不发布 Windows 桌面对话票据或启动托管网关。导入的网关开关在读取时按关闭返回，并附提示。保存代理且 `gateway=false` 可用，启用网关、保存手动密钥、请求 Magpie 兼容服务或切换相应线路会返回 HTTP 400 并说明平台限制。缺少 PowerShell 时终端请求失败，隔离 CMD 不回退到普通终端。

非 Windows 上的 `personal-workbench` 连接器将 `workbuddy_gateway.state` 标为 `unsupported_platform`，省略 WorkBuddy 和 Magpie 工具指针。工具目录不含这两组及 `workbench_antigravity`。`workbench_status` 返回 `conversation_wakeup=false`，`model_switch=manual`。

macOS 首次接入向导使用 POSIX Shell 和当前 Python 解释器。命令行 `connect` 与 `POST memory/setup` 将 Claude Code 自动登记结果标为 `unsupported_platform`，不查找 Windows 客户端或修改其个人配置。新增的项目指南省略依赖桌面授权的工具。`GET network/antigravity/models` 和 `GET network/client-models` 均在查询 Magpie 前返回 HTTP 400。

### Codex连接与首轮上下文

WORKBENCH_CODEX_RETRY_GUARD 默认 0。设为 1 时，Codex 只读、无执行预算的项目对话在同一轮连续收到至少 3 次连接重试通知，且从首次起已满 90 秒时，在该次重试通知处停止等待。收到有效输出或工具进展即重新计数。无重试通知的长推理仍按原上限等待。支持复用进程及无工作台 MCP 的 exec 路径。中断标记为结果未知，先核对原生会话，不补发。

WORKBENCH_CODEX_FIRST_CONTEXT 默认 0。设为 1 后，仅新 Codex 任务对话的 auto 首轮，在交接正文和提交摘要逐字相同、均未截断、长度至少 240 字且状态为 review、accepted 或 blocked 时，交接引用本轮 progress.summary。保留提交原文、独立证据、状态、作者、版本及完整回执。已有会话、已知窗口占用、显式上下文模式按原路径处理。两项均在启动服务前设置。

## Codex原生进程复用

Windows 上的 Codex 原生项目对话仅在只读、无执行预算且已核对 npm x64 0.154.0 启动器时可复用。未注入 MCP 时，默认 WORKBENCH_CODEX_WARM=auto 仅长交接首次触发，后续须同项目、会话、配置、型号、强度及原生用量。私有 stdio 进程每个后端最多保留一个，空闲 45 秒释放。0 关闭，1 将适用范围扩至符合前置条件的短对话。WORKBENCH_CODEX_NATIVE=0 禁用原生直启及进程复用，1 允许适用的只读对话单独直启。普通冷调用默认保留原启动器。

## Codex只读工具复用

WORKBENCH_CODEX_WARM_MCP 默认 0。实验启用须在启动服务前设为 1，WARM 取 auto 或 1 且原生直启可用。仅限同项目已授权的本地 stdio 服务，所有获准工具须明确只读、幂等、无破坏性且不访问开放环境。旧登记需在 MCP 管理重新测试以记录工具定义。含环境变量、密封值、账本、角色、写权限或 HTTP 的配置沿用原路径。

符合条件时短对话也可复用。首次等待全部服务就绪，初始化上限 30 秒，未确认就绪不派发。每次调用重新读取授权和工具定义，撤权或定义不符即拒绝，不复用查询结果。

预检不符或已过期时沿用 exec，续聊使用原生会话编号。发送前初始化最长 15 秒，正式执行仍限 1800 秒。仅接收匹配线程及轮次的完成事件和非空回答，用量按原生累计数差值记账。派发后取消、超时或结果未知均不自动补发。禁止用工具请求取得额外权限。写入、独立评审和受预算约束的执行沿用原路径。

### Codex只读工具提示

在已开启 WORKBENCH_CODEX_WARM_MCP 的会话中，WORKBENCH_CODEX_MCP_HINT=1 会在首轮读取当前线程工具清单。仅当用户明确提到服务、工具和参数名，且工作台只注入一个服务、该服务只有一个已授权的单字符串参数工具时，才附上调用提示。另设 WORKBENCH_CODEX_MCP_COMPACT=1 时，若输出声明为唯一必填的 result 字符串，则提示直接读取 structuredContent.result。两个开关均默认 0，启动后端前设置。用户原文和工具响应保留完整，每次重新查询。

原生复用进程明确标记为 commentary 的消息仅计作进度，缺少最终答复时不算成功。没有阶段标记的消息沿用原解析规则。

## 重复正文复用开关

启动服务前可分别设置环境变量。WORKBENCH_CODEX_REUSE_REVISION 默认 1，相同交接正文只传新版本。WORKBENCH_CODEX_REUSE_REVIEW 默认 0，显式设为 1 后允许只更新其他宿主状态时复用验收资料。设为 0 可分别关闭。既有的换行追加优化独立生效。WORKBENCH_CODEX_FOCUS_REVIEW 默认 1，设为 0 关闭按编号摘录。仅在下节进度复用条件成立，且提问明确指定一个数字编号、两份未截断资料均为至少三行且编号唯一的明细时，发送两条匹配原文及最新状态。无法匹配时默认发送完整变更，显式开启旧进度复用时沿用旧规则。

### 交接追加与提交去重

Codex 原生任务对话在 auto 下可复用同任务、宿主、型号、权限和会话内已完成的完整交接。原文至少 240 字，作者相同、版本连续、旧内容哈希完全匹配、正文未变或只在换行后追加且任务未变时，最多连续三次只传新版本与正文不变标记或追加段。截断、已知窗口用量、重同步或无法验证时沿用原策略。完整回执保留原文哈希。full 模式关闭追加优化。

同一 Codex 会话的 auto 模式下，若 review、accepted 或 blocked 的提交摘要与独立证据合计至少 240 字，仅其他宿主进度变化，最多连续三次沿用已送达的相同摘要和证据。每次保留任务状态、其他宿主最新记录、截断标记及待交接信息。证据、任务或状态变化时按原策略发送。full 关闭这两项优化。

POST workspace/task-dialogue 普通发送可带 submission_id（16 至 80 位英文字母、数字、下划线或短横线）。同项目内一次提交固定一个标识，绑定任务、宿主、型号、文本和上下文模式。已完成返回原回执，明确未发送才可原样重试，其余已有状态需核对，不再派发。主动再问须用新标识。省略时保留原行为。前端仅在当前对话组件内保留失败提交标识，重载后先查原轮次。此约定不适用于独立的 Antigravity 链路。

### 自适应上下文与收益

任务对话可选 context_mode 取 auto（默认）、light、full、no_memory。仅改变常驻预览和长交接。自动按目标与问题长度、文件及验收数量分配 240、600、1200 个常驻正文字符。Antigravity 上报占用达到 80% 或输入超过 4000 字时自动降到 240。阶段按提示与上下文、依赖数选档，显式输入不附常驻。长交接按整行抽取，保留 revision、author，摘录含 truncated、original_chars 和 full。重点超限返回原文。workbench_task_handoff 可选 view=compact 只读，默认 full 保留原读写和修订检查。workbench_project_brief 的 memory_budget 另支持 auto，task_id 隔离回执，remaining_chars 可将自动正文限制在剩余字符的四分之一。工具和资料仍可按需选择。

GET workspace/task-progress 仅 context=1 附带 context_stats。取本任务及宿主最近 60 个 chat 记录中具备指标的 completed 轮。reference_bytes 按未精简且不复用的工作台附加块计，no_memory 两边排除常驻。sent_bytes 按实际装配的 UTF-8 附加块计，均含分隔符，不含问题、宿主内部提示和传输封装。reused 数未变块，shortened 数实际附加摘录轮，last_budget 为最近预算。rounds 为有效轮数，input_tokens 合计与 first_ms 中位数分别附 reported 和 timed 样本数。按需合并原生补录。无模型调用或额外轮询。

### 跨 Agent 任务证据

绑定客户端的 workbench_context_window 成功后，在项目内保留每任务最近 32 次非空片段的定位元数据，不保存正文或搜索词。workbench_context_share(task_id,read_id,finding) 只允许原客户端与 Agent 标识分享、修改或撤回本人结论，最多 240 字，空串撤回。未绑定客户端不注册分享工具。标识用于工作流分区，不能替代系统身份认证。
workbench_context_plan 保留原字段，可选 evidence 列出至多三条当前任务、轮次、路由、项目摘要及文件哈希均匹配的分享。每条含 read_id、author、source、sha256、line、last_line、start、end、finding。校验的是来源版本，结论须独立判断。复用不伪造阅读回执，不动私有记忆，不自动写入任务验收。

### Harness 常驻记忆装配

workbench_project_brief() 保持原格式。可选 memory_budget 为常驻正文字符上限 0..1200，单条最多 400，标题最多 100，最多 5 条。可选 previous 为本会话上次成功应用的 receipt。full 返回原字段和回执。delta 仅在项目文档版本或导航变化时带项目字段，另带 shared_memory 更新、removed ID 和新回执。unchanged 只返回 mode。跨项目、客户端或 Agent 回执回退 full。调用方负责会话隔离，丢失上下文须重新请求。回执不授权访问，不写入原生会话，不推进 feed。
桌面任务与 MCP 共用项目索引内的常驻候选 ID、顺序及全文摘要哈希。仅投影已确认并固定的项目条目，读取时检查证据，失效时按顺序递补。连续追加不超过 128 个事件时，按条目定位并重放受影响的历史，在同一事务中维护全文检索、常驻候选和计数。证据状态变化也只重算对应条目。首次升级、版本链失效、保留期到期、时间回退、设置变化或超出批量上限时回退完整重建。任务原文、手选输入及各宿主的原生会话回执仍单独保留。

### 按需检索与关联验收

GET /workspace/resources/references 传当前 project、query（最多 160 字）、offset，返回 total、has_more、items，最多六项，含 id、kind、start、end 和可选评价、验收计数。带原词和 item_id 返回 item 详情，过期项需重查。MCP workbench_skill_catalog 增加可选 view=search 和 item_id。默认模式不变。无自动执行或写入模型上下文。
候选上限为 64 份技能清单、32 条示例、24 种组合（最近 48 条记录中至少两次不同运行且运行和阶段均验收）、64 条本项目生效经验（正文前 480 字）。total 为候选内匹配数。完整技能用原目录。
桌面 POST 同路径传 project、query、item_id、rating（1、-1、0 撤销），按项目、规范化词摘要和条目覆盖，保留最近 128 项。workbench_submit 可附最多三个 reference_ids，在原领取校验和事务内覆盖本次关联，重交省略则清空。仅统计最近 256 对任务与参考项中当前 accepted 和 blocked 状态，关联由提交方声明。仅同相关档依次按评价、平滑验收净值和历史频次加权排序。

### V6 任务执行边界

POST runs 可选 execution_policy 对象，仅接受下列字段。
- POST pool/workflow 修改 v6_only_isolated 时必须传当前 project 完整路径。只接受布尔值，旧配置缺省 false。V6 任务模型池、创建、启动、自动复审及实际调用前复核当前项目设置。启用时仅允许已登记且满足原门禁的 local gguf/ 隔离任务，禁止旧任务、只读或指定资料模式降级执行。独立对话、终端和其他客户端不在此门禁内。此项是任务应用层策略，不能防止有项目写权限的外部进程修改配置。已放行的调用不被中断。
- process_isolation 可选布尔值，默认 false。local 下 gguf/名称:标签 强制启用，拒绝混合其他执行端，isolate_worktree 传 false，不支持文件产物或自动转交。任务级强制 read_only 和 explicit_inputs，阶段 input_audit.process_isolation 标识装配策略。仅允许归档、文本和明确的上游输出。API 中模型标识不可使用路径。终端接口拒绝此字段为 true。GET 模型池按型号核对可用性，POST pool/catalog-refresh 的 local 预览包括隔离型号，普通刷新不自动登记。
- Windows 下使用 .runtime/gguf-b13358 的 llama-completion CPU 组件。权重源为 Ollama library 清单中的单个 GGUF 层，不加载 Ollama 的模板、服务配置或外接适配器。最大 8 GiB，临时盘保留 1 GiB，SHA-256 核对后于新 AppContainer 启动。仅文本，输入先限 16 KiB，模型上下文 4096 token，输出至多 512 token，仍受总时间和输出预算约束。每次至少两个进程。同一中台进程至多一个离线调用。启动或运行失败均不转交其他执行端。
- 有预算的 Windows 任务进程组在启动前检查物理内存可用量 2048 MiB 和可提交余量 1024 MiB；离线模型另需权重大小加 384 MiB。运行时约每 400 ms 采样，连续三次低于 1536 MiB 物理或 512 MiB 可提交余量，停止本任务进程组，execution_stats 标记 low_memory。不会停止其他应用或远端服务。
- explicit_inputs 可选布尔值，默认 false。启用后仅附加用户指定资料和阶段依赖。中台不自动附加项目配置、固定记忆与引导、上次输出、错误或验收记录，重试只追加新备注。保留任务目标、预期产物、显式归档块和上游阶段输出。任务保存时关闭自动转移，启动时拒绝重新打开，限制模型和宿主。拒绝 auto-review，保留人工验收。阶段 input_audit.explicit_inputs 记录该选择。此选项与 read_only 独立，不改变原生模型会话、宿主工具权限或 Windows 文件 ACL。终端不支持启用此字段。
预算须为整数。已有任务缺省使用同样的默认值。任务详情返回已保存的策略。阶段重试沿用策略，复审强制只读。未明确要求只读的任务沿用原有工作区权限。

| 字段 | 默认值 | 允许范围 |
| --- | --- | --- |
| read_only | false | 布尔 |
| cpu_percent | 75 | 1–100 |
| memory_mb | 4096 | 64–32768 MiB |
| processes | 64 | 1–256 |
| seconds | 1800 | 1–1800 |
| output_kib | 16384 | 16–65536 KiB |

V6 实施或复审创建的本地 CLI 进程在 Windows 上先挂起，加入各自的 Job 并核对 CPU、内存与活动进程数，再启动。时间按每次启动计，输出按一次尝试中 stdout 和 stderr 的解码文本合计，超限终止该进程树。阶段详情及复审记录的 execution_stats 包含进程号、限额读回值、进程组提交峰值和退出状态。超时、超量输出、检测到原生异常时不自动重放，实施结果进入待恢复。内存与进程数由 Windows 限制新分配或创建，不能仅靠峰值认定故障原因。

Windows 下每个本地 CLI 和终端命令分别使用独立 Job。共享的 WorkBuddy 网关和本地模型只约束当前请求，最长等待 min(seconds, 180) 秒，输出按 UTF-8 字节计。WorkBuddy 原生管道按返回文本片段校验输出，完成后复核整体结果。超时不保证远端已停止。其他客户端不在此 Job 内。任务只读由宿主执行，无法承诺只读的 WorkBuddy 网关拒绝只读任务。中台验证目录归属、工作树路径与 Git 分支登记，拒绝将内部目录、链接及特殊路径用作任务产物。未更改 Windows 用户 ACL，直接在原目录执行仍共享该目录。

项目技能目录和 workbench_skill_catalog 可按需取本项目的工具组合。识别 Codex 与 OpenCode 的完成事件，以及 Claude 和 Gemini 同一轮内可匹配的工具调用和成功回执，连续相同类别合并，保留 2–8 步的已验收样本。只读近 48 行组合记录，至少两项不同的已验收任务具有相同组合和交付类型才展示。无正文、命令、参数和原始工具名。普通查询至多两条起点和结果，“参考 项目经验”补充步骤。无关键字不向模型附带示例。旧任务缺少事件时不推测历史步骤。

### 当前项目访问控制

HTTP 先经原有回环地址、来源及会话认证。GET bootstrap 返回与快照同一次取值的整数 project_epoch。项目请求带 X-WB-Project-Epoch 十进制字符串。GET events 使用 project_epoch 查询参数，重连也需校验。首次启动版本 0，缺省只匹配 0。切到其他项目或移除当前项目导致切换时单调递增，即使切回原项目也不复用。projects/select 和 projects/remove 成功响应包含新版本，连续选择时先更新版本。原有 project、expected_project 等业务校验保留。

旧版本或格式错误返回 409。刷新快照并核对项目，不自动重放操作。已受理的请求和已连接事件流仍绑定原上下文，不会重定向到新项目。前端切换时关闭旧订阅并丢弃迟到响应。版本只防过期请求，不能作为身份凭证。bootstrap、机器级设置、跨项目总览及独立绑定的连接器仍按各自原有权限处理。版本不进入模型提示和 Skill。

Windows V6 原生壳仅在页面脚本确认工作区已挂载后启用页面操作。HTML 导航完成不等于挂载完成；导航和挂载各限 5 秒，任一阶段超时显示手动重载入口。旧导航的回调不影响新页面；渲染进程退出仍按原有规则报告和限频恢复。
`GET /api/v6/workspace/guide` 返回安装目录中的功能与目录说明，content 为 Markdown 正文。传 project 时把该项目已有的目录导航放在首段，目录与当前项目不一致返回 409。

`GET /api/v6/workspace/resources/{skills|magpie|calls}?project=工程绝对路径` 按当前项目读取技能文件、Magpie 实际分配或调用元数据；calls 的 offset 按 20 条翻页。POST workspace/resources/magpie 接受 project、skill、agents，复用 Magpie 的项目分配和读回验证。切换项目后旧请求返回 409。

`GET /api/v6/runs/{id}/benefit?project=工程绝对路径` 返回当前任务已计量 Token、调用数、已验收阶段数、历史样本数值与会话标识、中位数、范围、用量节省百分比和整任务验收差值（百分点）。跨项目返回 409，未知值为 null。该读取不触发采集或模型推理。`GET workspace/cooperative-tasks` 列出当前项目最近 50 项协作任务；`GET workspace/cooperative-tasks/{id}/benefit` 以相同结构返回有归属依据的局部用量，partial 为 true。这两个接口均要求 project 参数。收益响应的 by_model 按执行端和型号汇总 calls 及 tokens。收益和用量地图读取同一校正口径；保留原始回执，部分实测仍为未知，完整的实测零值为 0。WorkBuddy MCP 的 task_id 可选；无任务 ID 的消息归入项目调用记录。输入和输出合计不含单列的缓存计量。连接器估算的 turn_count 是反重力任务消息登记数，pending_turns 是尚无原生计量记录的登记数。POST agy/prompt 可传当前项目 task_id；agy/agent 保留 MCP 传入的 task_id。调用列表按原生事件 ID 去重并显示已核对的任务归属。

桌面「首次使用」绑定打开时的项目。程序发现和记忆发现分别报告；用户级与手动登记来源仅供桌面显式选择。导入复用候选、来源与去重记录。first_use.py 提供 inspect / connect / register 命令。网络设置由当前 Windows 用户持有。GET / POST network/settings 的响应含 settings、gateway_url 和 warning。配置损坏时返回系统代理、关闭桌面网关和恢复提示，保存前保留原文件。关闭设置会通知本安装的桌面网关退出并等待端口释放，独立实例通过其控制台管理。

项目记忆页使用 memory/setup（POST project）、memory/agent-sources（GET project）、memory/import-agents（POST project, paths）。配置返回逐客户端状态（clients）与最近一次成功 MCP 读取的工具及时间（reads）；扫描返回 client/path；导入返回 added/updated/duplicate/review/errors。仅接受当前项目的已发现来源。Antigravity ACP 用项目路径派生的服务名绑定记忆，避免与本机已有的全局 personal-workbench 重名。

本文档为 V6 重构的唯一冻结接口契约。后端引擎（`协作核心/v6_*.py` + `桌面程序/v6_window.py`）与现代前端（`前端v6/`）并行开发，严格按本契约对齐。

Windows 桌面启动时仅为当前项目向 Claude Code 登记本地 stdio 服务，其他项目在选中时登记。并发登记去重，关闭窗口后不再发起下一项检查。MCP 的 workbench_connection 返回 project、next_tool、when_no_task、workbuddy_gateway；目录可达与推理验收分别记录。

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
  - 仅普通任务的 `retry` 可附带 `retry_config` 对象，字段为 `host`、`model`、`effort`。先校验模型池、强度及权限，再保留旧轮次配置并在原工作区重新执行该阶段。指定资料、进程隔离、恢复已有产物均禁止切换。未指定时沿用原配置。
  请求：`{ "action": "retry" | "submit", "expected_attempt": 1, "notes": "重做要求或产物核对说明", "confirmed_turn_id"?: "..." }`
  返回：`{ "ok": true, "run": RunItem }`
  - `retry`：失败、退回或中断阶段归档旧结果并增加轮次，在原工作区发起一次新执行；退回意见与本次说明注入提示词。重复点击的旧轮次请求被拒绝。
  - 若阶段带 `unresolved_turn_id`，重做前须先核对上次 Codex 实施会话已结束，显式回传同一个 `confirmed_turn_id`。核对与推进轮次在同一事务内生效，恢复为待验收无需重发。读取证据期间任务已改变时，恢复和验收均需刷新重试。
  - `submit`：确认当前轮次的真实派发回执、核验声明的产物且至少一项不同于派发前基线后，可恢复到 submitted。不调用模型，不自动验收。调用预留或上一轮产物不能代替本轮证据。
  - 已提交或复审中断的阶段可以凭原调用和未变更的提交快照重新打开验收。没有可验证回执或产物的旧记录须显式重试；同一产物在人工验收时再次核对哈希。
  - 上游仍须 accepted；已关闭/丢失的隔离工作区、已有执行结果的下游阶段禁止原地重做。
  - `dispatch_receipt` 记录本轮调用 ID（`call_id`）、轮次（`attempt`）、是否已交给执行端（`handed_off`）和派发前各声明文件的 SHA-256（`before`，新文件对应 null）。重做时清空回执。在产物取证或记录预留期间已收到取消的，进入执行端前再次检查；未进入执行端的预留计零次请求，不作为派发成功。
  - Stage 增加 `attempt`（初始 1，旧数据缺省为 1）、`attempt_history`（历史阶段快照）、`recovery_log`（操作、说明、原状态、时间、轮次）、`verdict_notes`。
- `POST /api/v6/runs/{run_id}/cancel`
  Gateway jobs 的 applied_config 保留创建回执及轮询中的最后有效型号和强度，不用请求值补齐未知字段。轮询或正文读取失败时，该观测仍进入返回结果与调用台账；未确认作业结束时 result_unknown 为 true，不因回报型号存在而判成功或自动重发。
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

隔离工作区关闭后只保留历史变更，不再读取工作区源码或接受新的验收与复审。指定 path 时只展示该文件的 Diff；文本无末尾换行时标记该条件并分开显示增删。关闭前已保存且无法可靠区分文件的旧快照返回空 Diff，不读取现有源码补造历史。已提交阶段重开时，可用同一批文件字节计算旧格式摘要；只有精确匹配原摘要才允许重开。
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
桌面记忆页 GET /api/v6/memory 可选 view。auto 在超过 100 条时进入 list，否则使用 canvas。list 按 stage、q（标题加空格加正文，忽略大小写的连续子串）筛选，candidate 同时含 needs_review，offset 从 0 起，每页 50 条。返回 view、entries、count（项目总量）、total（筛选总量）、offset、limit、settings 和 counts。列表仅含元数据，canvas 返回完整节点关系与最多 240 字符预览，matches 按 q 返回全阶段 ids，detail 按 id 返回 entry 和 related，context 返回 context_blocks（160 字符预览，chars 为原长）。POST memory/mutate 可选 response=compact 返回 saved=true，需自行刷新。省略新参数时沿用完整旧响应。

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

bootstrap 新增 supports_worktree，表示当前目录有 .git 标记，不保证存在初始提交。普通目录的可写任务先在界面确认原地执行，独立于模型与工具选择。权限与预算按次提交，成功后恢复默认。
终端 exec 可选 execution_policy，沿用任务预算，拒绝 read_only=true。terminal_exit 包含 execution_stats。下一条命令仅延续有效的项目内工作目录。默认 shell 为 powershell，使用当前系统用户权限。目录回退不限制普通 PowerShell 能访问的路径。

Windows 平台显式传 shell="isolated_cmd" 启动一个新 AppContainer，限定单行 CMD 指令。input_file 为可选项目相对路径，只接受一个普通文件（≤ 1 MiB），拒绝内部目录、点开头的组件、链接和特殊路径。隔离进程仅获得该输入的只读副本 input.txt。默认不复制任何项目文件。随机配置单次使用，未请求网络能力，启动时核对进程身份和 Job 归属，失败不切换普通权限。该进程仍可访问 Windows 对应用容器开放的系统资源及自身私有存储。结束或取消时回收临时副本和配置，桌面被强制结束时可能残留。独立命令之间不延续目录或文件。隔离模式不适用于模型 CLI 和共享网关。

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
阶段记录的 `input_audit` 保存派发前准备的上下文块标识、来源、字符数、摘要哈希、上游阶段及目录规则。可选 `shared_memory` 记录项目常驻记忆。界面列出标题和标识，不展示记忆正文。资料快照不能证明已派发或模型已读。重做时连同该轮产物归档。

V6 分次执行记录按各自宿主和型号计入任务收益。执行前取消且有实测零请求回执时，保留调用审计，排除该次预留的每日额度、任务收益、用量日历和用量地图统计。执行中预留继续占用额度。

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

POST projects/select 对选中目录配置项目级 MCP，返回 clients（按宿主的 configured、not_installed 或需处理的具体状态）。同名冲突保留原配置。项目 MCP 的 workbench_connection 返回协作说明。workbench_handbook 可列目录或读取章节，workbench_task_handoff 按项目与任务读写带版本的交接摘要。workbench_antigravity 的 task_id 映射为会话主题，发送时附上最新交接。POST agy/connect 支持 topic、fresh、resume_id。会话状态返回 topic、session。POST agy/agent 供本机 MCP 桥使用，按桥接请求的已登记项目定位独立会话，无须在前台选中，开放 state、connect、model、prompt。MCP 的 ask 组合连接、选型和一次 prompt，state 查询实际回复。

工作台 PowerShell 终端维持原请求和执行限额，超出 Windows 命令行容量时改走同进程标准输入。差异读取保留既有文件状态、内容、patch_ranges 与历史摘要协议。

MCP workbench_antigravity 的 ask、prompt、state 与 agy/agent 的 prompt、state 可传 view=turn。默认 full 保留原响应。turn 的 messages 从本轮用户消息开始，含完整问答，附 view、turn_id、previous_messages。仅有非空字符串标识、状态为 completed 且 detail 超过 512 字符的工具行置 detail 为空，附 detail_omitted=true 和 detail_chars。state 的非全量视图要求原 session 和匹配的 topic，可带 turn_id 防止跨轮。state 的 view=tool 必须同时传 turn_id 和 tool_id，不带等待，messages 仅返回本轮该工具的原始保留行，原详情上限 24000 字符。权限、错误和执行状态照常返回。会话或轮次不符报冲突，工具不存在报错。MCP 与 agy/agent 的 state 支持 wait_seconds 整数 0 至 6，默认 0。运行中等待至完成、错误、需授权或超时，超时返回当前状态。主题、指定会话或等待中的任务切换报冲突。最多同时等待 4 个查询，满载时立即返回快照。其他动作不接受非零等待。不得据超时重发。项目接入遇到文件并发更新或短时占用时，每个客户端独立重试一次。桌面聊天发现票据由当前 Windows 用户的 DPAPI 加密，绑定发布进程及其创建时间。连接器先在回环连接上向同一路径发送 HEAD 核验服务实例，核验通过后在原连接发送已认证的 POST。实例退出只撤销本次发布。旧版票据需重新打开桌面更新。工具授权沿用桌面流程。

## Gemini终端

POST gemini/open 接收 project，必须等于桌面当前选中的绝对路径。成功返回 project 和 pid。Antigravity 原生 MCP 服务只为已挂载项目提供 open_gemini_cli。交互窗口仅支持 Windows，其他平台在查找程序和读取绑定凭据前返回不支持提示。

## 本机今日用量

GET usage/companies/today 按 UTC+8 返回可读取的本机调用。companies 按模型所属公司分组，可展开 models（含 host）；calls、input、output 和对应 known 记录数分别统计。errors 表示部分来源读取失败。托盘、今日详情共用这一读数。

## 本机连接检测

V6 桌面设置按当前 Windows 用户保存开关。开启时后台读取本机诊断，工作台 Codex 阶段在新进程启动前核对冷却期。桌面按需启动用户选择的 Antigravity 程序并核对窗口。检测启用时，底栏提供最近报错入口，合并 Codex 最近 24 小时的 429 和本次桌面会话检测到的异常，按时间倒序展示最多 20 条。

### 项目模型与本机运行

macOS 使用 psutil 的系统可用内存估值和工作台既有分档，压力反映工作台的剩余容量阈值。进程树内存按 RSS 求和，无法提供 Windows 专用提交量时返回 private_mb=null、partial=true。缺少采样支持时保留 unknown 压力和原刷新策略。

GET machine/policy 只读取系统压力，返回 pressure、profile、sample_interval_ms、poll_multiplier。界面可见时每 30 秒刷新。balanced、economy、constrained 对应 3000/5000/10000 毫秒和 1/2/4 倍非关键刷新间隔。恢复需越过阈值 15% 且连续两次满足条件。

桌面隐藏后在第 2、3、5 分钟复用系统内存读数，按相邻两次实际压力判定，连续 critical 可在第 3 分钟、连续 high 或更高可在第 5 分钟探测休眠。普通或未知压力等到第 10 分钟。正在写入、忙碌、页面未就绪或存在未保护编辑时保留页面。仅在同一匿名窗口的本地应用地址交接已收起的对话草稿，键为项目路径、宿主、任务三元组。上限 64 条且序列化后不超过 262144 个 UTF-16 码元，超限不截断。恢复确认前保留内存副本并禁止输入。无需 HTTP 接口，不落盘。

GET machine/resources 增加 workbench（含上述策略、total_mb、available_mb、used_percent、tree_mb、private_mb、process_count、unreadable_count、partial、sampled_at、groups、cache）。内存值以 MiB 计，工作集之和可能重复计算共享页。groups 的 host、renderer、qt_other、executors、other 含 count、working_set_mb、private_mb。只枚举本进程树，未能确认的归属保留在其他项。

POST machine/reclaim 仅接受空对象，返回本次 reclaimed 和 cache。cache 含 total、protected、idle、累计 reclaimed、limit、ttl_seconds。选择、移除及每 30 秒触发空闲检查，三档保留上限分别为 3/1/0，过期时间为 900/300/0 秒。忙碌、锁库及活动项目不回收，不停止进程。仅保留最近 128 个释放路径提示用于同一次运行中重开时跳过重复的 Git 初始化提交，存储检查和写入版本控制照常执行。
项目快照的 pool_refresh_pending 为 true 时，宿主探测或模型池写入仍在进行。界面暂用最近一次完整视图，首次没有视图时模型列表为空，未观测的安装状态为 null。桌面会重读当前项目的模型池；实际派发会在探测后持写锁重新核对开关和当日用量，再预留调用。

模型池写操作可传 project 校验项目；catalog-refresh 加 preview=true 仅返回 host 和 models，不启用候选。原调用保持兼容。
GET machine/resources 返回 cpu_percent、memory_total 和 memory_used（字节），首次 CPU 采样为空。GET machine/harness 返回 installed、running、enabled；POST machine/harness 接收布尔 enabled，仅保存启动偏好。未保存偏好时 enabled=false，不附带启动 Harness；已保存的布尔选择保持生效。
GET network/antigravity 返回 gateway、managed、external、available；GET network/antigravity/models 返回本机 Magpie 可选型号。POST network/antigravity 接收 model（目录内型号或 null 恢复原生），返回重新读取的线路状态。

GET network/client-routes 查询各客户端的接口接管记录；GET network/client-models?client= 查询可选兼容型号；POST network/client-routes 接收 client、model（null 表示恢复）。GET/POST network/compatible 读写回环转发目标。密钥只写入，读取返回 authenticated。

GET machine/resources 返回 CPU、物理内存、活动网卡上下行字节/秒、代理模式与端口、最近错误。POST machine/proxy-check 手工测试一个不带用户数据的 HTTPS CONNECT。

GET memory/merge-public?project= 返回只读来源对照 review（文件、相同条目、同题差异、共同引用）并生成预览，POST memory/merge-public 接收 project 和选中 ids，重新校验后写入公共池并返回写入与已存在数量。

项目记忆优先开关：POST memory/priority，字段 project、enabled，回执 enabled。配置读取见 memory/setup 的 priority。 enabled / priority 仅在 AGENTS.md、CLAUDE.md、GEMINI.md 三个托管指引均有效时为 true；新增 priority_status（enabled、state、clients），state 为 enabled / partial / disabled，clients 按文件名给出 enabled / disabled / needs_review。链接、不可读和非普通文件指引仅报告 needs_review，不阻断连接查询，修改仍拒绝。旧前端仍只展示布尔值，不新增部分开启指示；部分开启可重新启用补齐缺失指引，也可通过 API 明确关闭，已编辑或不安全指引需先核对。MCP workbench_connection 每次查询当前状态（project_memory_priority、project_memory_priority_status），project_memory_priority_reconnect_required 为 true 时表示启动指引与当前全局开关不同，应重新连接；这不会撤回模型已读取的上下文。

## 项目 MCP 管理
在 POSIX 系统，带有 pyvenv.cfg 的 Python 虚拟环境通过 bin/python 或带版本号的同名符号链接启动时，保留该入口，登记时记录解释器实际路径，连接前重新核对。环境标记缺失或解释器指向改变时停止连接。该内部记录不进入 GET 响应。

GET workspace/mcp 返回当前项目的 servers、hosts 及最近 50 条 calls。POST 必须携带当前 project、name 和 action。add 传 kind=stdio（command 绝对路径及 args 数组）或 http（url），env 只接收变量名数组，HTTP 可指定一个 Bearer 来源。发现工具后默认停用。test、grant、delete 需附最新 revision。grant 传 enabled、hosts、allowed，授权仅适用于本项目。test 重新发现时移除已消失或只读标记变化的授权。每次更新使旧中继失效。每项目保存最近 500 条调用元数据，不保存参数、输出或凭据。项目对话按授权工具调用，V6 只读阶段额外校验 readOnlyHint，限定输入和进程隔离不注入。常驻 ACP 连接修改授权后需重连。

save_value 和 clear_value 使用当前 revision 和 variable，仅限登记过的环境变量名。save_value 接收 value 后使用 Windows DPAPI 加密，按当前用户、项目、服务与变量隔离。响应只返回 saved 与 missing 名称列表。清除本地值后回到系统环境变量。已连接的中继需重连。

本机 Handoff Ledger 的可选上下文块为 ledger-route。仅当本项目本宿主的本地服务已授权 handoff_status、task_handoff 和 task_resume 时提供。按任务或执行阶段生成稳定话题，普通任务对话与反重力任务会话区分静态协议说明与动态信号（写回版本、文件标记、敏感跳过/受限计数、待补交接提醒）：冷启、重同步、重连新连接身份、切换模式/角色或 MCP 授权 revision 变化时发送完整说明并提示核对 handoff_status；同原生会话热轮无变化时不重发，仅动态信号变化时只发精简增量（保留敏感路径提醒、待补交接和冲突重读约束），引导优先用 task_resume 一次取版本、文件变化与摘要，确需全文/检查明细再读 task_handoff，禁止把本地提示或缓存当作审批、验收或写依据；同目录可写执行阶段仅在支持的 CLI 注入。关闭记忆的对话、隔离、限定输入和只读执行阶段不加此块。默认隔离模式（ledger_mode=isolated，handoff_status 报 connection_mode=isolated、private_scope=connection、context_scope=connection）为每个独立服务分配临时身份与临时存储，断开即清。工作台可信启动端（mcp_center.servers/acp 或 grant 授权参数）可选开启共享安全模式（shared=true / ledger_mode=shared，状态报 connection_mode=shared，private_scope、context_scope 与 archive_policy 均为 disabled），中继在工具列表与直接调用两侧仅放行共享交接与项目工具，禁止私有笔记（private_note/private_recall）、原始归档（context_capture/compress/search/expand/status）、增量游标（memory_feed）及单代理片段分享（context_share）；或为单个已验证本机服务显式绑定持久角色（role / ledger_mode=role，小写字母开头 1–48 位，拒绝保留名 author、worker*、shared*，与 shared 互斥），由可信启动端调用各项目绑定的 server.serve（工作台沿用其已安装版本，开发目录沿用 isolated-r1） 仅将具名私有笔记持久化于工作台本地角色目录（状态报 connection_mode=role、private_scope=persistent），原始归档仍绑定单次连接临时目录并在断开时销毁（context_scope=connection），禁止读取项目共享原始归档，拒绝模型通过工具参数切换角色。数字版本提示保留旧回执格式兼容；正式开发任务的可写轮次附无隐私关联编号（hl-12位十六进制，亦支持启动端 turn_ref 绑定），声明文件变更但本轮无匹配有效回执时生成可查待补交接状态（shared_progress.pending_handoff 含 ref/refs 及 ledger-route 提醒）。清除待办要求有效 author、receipt.ok=true、receipt.verified=true、明确 unchanged 文件覆盖且版本严格递增；临时身份必须匹配对应 hl- 关联编号方可消除该轮待办，避免同宿主其他独立连接、其他智能体、旧回执或残缺结果误清；未发送、已取消、中途撤权、no_memory、只读与停用服务均不产生待办、不展示提醒。此提示不代表调用成功，不改变工作台权限、审批、验收或已有记忆存储。

## 项目任务对话

### OpenCode 原生会话发现与转交

OpenCode 服务发现独立于 workbuddy_gateway。按消息 ID 查 state 时，若该轮最后一条助手消息报告了型号，返回 turn_model（仅 providerID、id、variant），model 仍为当前会话配置。仅该轮以 failed 结束时返回 failure={code,hint}，使用固定提示，code 为 insufficient_quota、authentication、access_denied、rate_limit、provider_network、provider_unavailable 或 unknown。优先识别额度错误，不回传供应商原文、响应头或响应体。查询不触发重试或切换。

MCP `workbench_connection` 返回 `opencode_discovery=workbench_opencode`、`opencode_identity=native_session`；`workbench_status.opencode` 说明发现与发送能力。`workbench_opencode` 支持 `list`（默认）、`state`、`prompt`。通过已安装 OpenCode V2 CLI 的 `api` 命令复用本机服务发现和认证，不读写模型 API Key，不按 Key 或型号缓存会话。首次调用不自动派发。

- `list(cursor="",limit=20)` 查询执行目录的非归档根会话；`limit` 为 1–50，返回 `sessions`、`next_cursor`。每项包含原生 `session`、标题、目录、当前型号、`activity`（running/idle/unknown）与时间。即使游标携带其他筛选条件，也逐项复核规范目录。没有打开桌面窗口的持久原生会话仍可列出，idle 不表示窗口在线。活动状态查询失败时保留目录列表并标记 unknown。连接失败不伪装为空列表。
- `state(session,message_id="")` 先核对原生会话确实存在且属于当前执行目录。默认只读会话元数据；指定 `message_id` 时先查收件箱，再按最新优先最多读取 250 条消息找到准确用户消息，止于下一用户/合成消息或 idle 边界。返回公开 text 回复（最多 12000 字符及截短标记），不回传推理、工具详情、凭据或其他轮次。`status` 为 queued/running/succeeded/failed/interrupted/superseded/unknown；窗口未命中保持 unknown，并返回历史截短提示。
- `prompt(session,prompt,request_id,task_id="")` 必须指定会话及 1–100 位稳定请求标识；绑定客户端后才可发送。可选 task_id 必须存在于绑定项目，附上共享任务 ID、标题、当前状态、交接版本和读取提示；不复制原宿主私有对话。原生模型和权限沿用目标会话，`delivery=queue` 不抢占正在执行的轮次。消息 ID 来自项目、会话、客户端、请求标识，原生服务对同 ID 去重；新任务使用新标识。返回 queued 仅确认入队，传输异常为 unknown，沿原 session/message_id 查询，禁止自动重放或换标识重发。此入口不创建新会话，不变更任务领取、提交与控制端验收。

工作树连接仅能发现和转交当前执行目录的会话。旧 MCP 进程重新连接后加载新工具；无需随模型 Key 轮换重新登记。`opencode_bridge.py --project <目录> list|state|prompt` 是相同实现的 CLI 入口，prompt 从 stdin 读取正文，供尚未重连的客户端使用。

GET workspace/task-dialogue 每轮增加 steps（按首次出现排序的 {label, status} 数组）和 steps_omitted（超过 64 项时为 true）。同一工具调用更新原行，状态为 running、completed、failed、cancelled 或 unknown。轮次结束仍无结果的操作显示 unknown。旧记录或宿主未提供工具事件时返回空数组。仅保存固定操作类别与状态，不保存工具参数、输出和调用标识。Antigravity 沿用 agy/state 的 messages 工具行与详情。

在 /api/v6/workspace/task-dialogue 下，GET 按 project、task_id 和 host 返回最近 60 轮持久回执；POST 接收 project、task_id、host、model、text 发起任务对话。host 可选 codex（默认）、workbuddy、opencode、claude、gemini。Claude Code 和 Gemini CLI 首轮使用新 UUID，续轮传 --resume 和同一个 UUID，并核对初始化回执。Claude Code 的可写轮次允许在当前工作目录使用文件编辑工具，只读轮次关闭工具。Claude Code 的 ollama/ 前缀仅指向回环 Ollama。未获得有效回复时不录入对比表。OpenCode 续聊前验证会话所属目录，WorkBuddy 使用原生 ACP 的 session/load 并忽略历史回放。Antigravity 沿用 agy/connect 与 agy/prompt。任务和当前项目须一致。首个正文事件记为 first_ms；usage 记录该轮的原生计数。replay 和推理事件不计入首字。恢复同一会话时发送变更块和移除键。相同任务的在途或未知轮次不自动重放。

桌面收起时保留服务、宿主及原任务。GET agy/pending 的 activity 还包括正在准备的对话、连接、选型（kind=setup，status 为 preparing、connecting、selecting）、正在执行的阶段、复审和终端（kind 为 stage、review、terminal）。这些临时记录仅在工作进行中展示，终端记录不带命令和输出。托盘读取内存中的在途状态，等待授权与运行数量按任务计。普通关窗在保存前后检查所有项目及正在接收的派发，确实退出时停止接收新任务。明确退出仍按既有流程保存并停止服务。

桌面端 GET agy/pending 返回待授权 items 及当前桌面会话的 activity。每个 Antigravity 会话保留最近一次发送，其他原生项目对话保留在途及最近 12 条结束记录。activity 提供 project、topic、可选 task_title、host、model、turn、status、started、ended（Unix 秒）、steps 和 omitted。Antigravity 还返回 workdir、session、waiting、granted、automatic 及短时只读续权状态 read_granted、read_expires_at、read_remaining_seconds、read_automatic；轮次已结束但短时只读续权仍有效时，托盘视图单列 status=idle_read_lease 供空闲查看与随时撤回。仅汇总操作标签及状态，未回传结果的授权不代表工具执行成功。

POST agy/pending 传原 project、workdir、session、id、receipt、title、detail 及 choice。agy/permission 和 agy/pending 默认仅一次。仅 can_grant 为真时，桌面可附原 turn 和 scope=turn，须匹配本次 receipt 及唯一 allow_once。工作台对本轮已排队和后续符合条件的请求分别回复各自的 allow_once，含命令。不会选择永久权限。未隔离宿主可访问目录外内容。明确标记为 delete、move 的请求、隔离文件代理和无唯一单次允许的请求不纳入授权。隔离管线仅对已核对身份的 execute 请求提供本轮授权，既有目录内读写规则不变。仅 can_grant_read 为真时，独立桌面托盘（source=tray）可显式传 scope=task_read 开启内存限时的短时只读续权（默认关闭，15 分钟到期，不升级单次或单轮授权，agy/permission 与 agy/agent 不可开启）：绑定同项目、执行目录、已绑定活跃任务、原生会话、型号与连接实例，每次自动回复 allow_once 前重新核验原始 ACP 结构与参数白名单——仅限与当前连接及授权 revision 一致的 ledger_antigravity 只读调用（空参 handoff_status，或 task_id 精确等于当前任务话题且仅含可选整数 remaining_chars 的 task_resume），以及非隔离同任务已声明普通非敏感单链接文本源码单文件的结构化 kind=read（无 diff 内容，仅含唯一路径与可选整数行/字节范围，locations 指向同一文件，拒绝越界、链接、敏感路径、命令及一切写入/变更/决策）。POST agy/pending 带 action=revoke（可选 scope=turn|task_read）或 POST agy/revoke 在运行中及轮次结束空闲时均可立即撤回；切换项目/目录/主题/会话/型号、取消、出错、断连、超时或任务结束均使只读续权立即失效。agy/agent 无授权和撤回权限。

GET usage/account-limits 按当前项目返回 Codex 原生窗口读数和 OpenCode 最近同步的预算；实测来源附观测时间。

GET agy/workdirs 列出当前项目及经 Git 确认的工作树。连接时可显式传 workdir；会话恢复按目录与主题匹配。宿主以 --sandbox 启动。未启用系统隔离时，原生文件工具可读取工作树以外的文件。按项目和执行目录登记的 Windows AppContainer 模式使用独立宿主身份、配置目录与会话绑定，禁用通用 MCP。启动或认证失败时不回退。当前工作树内的普通文本读取以宿主隔离令牌打开并校验同一文件句柄。已明确范围的原生文件读取和编辑自动选择 allow_once；混合路径、命令和不明确的工具请求仍须审核。沙箱会话可通过 ACP fs/read_text_file 申请单个非隐藏、单链接的 UTF-8 文件。工作台核对原请求、会话、项目、路径及文件身份后仅回传一次，大小上限为 64 KiB。此操作不修改 ACL，拒绝、取消与重启均不保留许可。scoped 表示当前选择的管线，模型可用性另取决于握手和真实回复。

GET agy/workdirs 只返回允许连接的执行目录。agy/state 的可选 connection_step 区分 authentication、session、catalog 和 ready。桌面同源链接 /desktop/antigravity-login 仅为当前项目、工作树和主题开启原生授权窗口。授权码直接写入此隔离进程的标准输入。 配置无凭据的本机 HTTP 代理后，已隔离目录的主按钮为「通过本地中转连接」（network_route=local-relay），需要可运行的 Node.js。工作台仅为本次会话转发允许的 Google TLS 连接。 已启用系统透明中转时，在隔离目录点击「通过系统路由连接（TUN）」。该连接使用 network_route=system，跳过进程代理，由操作系统决定出口。按钮本身不启停虚拟网卡。

### 历史与缓存

在当前项目调用 `GET history/retention` 或 `GET history/tasks`，可传 query.project。后者按任务/宿主汇总最近 100 组续聊回执，返回 turns、updated_at、消息及增量上下文载荷 bytes、原生 cache_read_tokens 与 cache_write_tokens（缺失为 null）。`POST history/retention` 需 project、mode（manual / quarterly / custom / never）和 days（1–3650）。quarterly 每 3 个自然月运行，保留期为 90 天。自定义的间隔与保留期均为 days。never 取消排期并禁止预览与清理；策略变更后需重新预览。工作台运行中每小时检查已登记项目，重开会补查到期策略。

`POST history/preview` 需 project、days，返回 cutoff、token、eligible、total_bytes 与分类 groups。bytes 是主要记录的载荷大小，不等于释放的磁盘空间。15 分钟内以相同 project、days 和 token 调用 `POST history/cleanup`；过期或候选变化须重做预览。清理已结束 V6 运行及连接器任务、子记录、对话、计量、已关闭反馈、原生统计特征和到期上下文。保留未结束/待审任务、结果未明的轮次、开放工作树、仍引用的原文与采集去重游标。保留外部客户端文件、公开报告、手工归档和持久记忆。

### 客户端密钥绑定

GET / POST network/harness-keys 返回 hosts 列表，各项含 id、label、mode、source、sources（来源的 id 与 label）。POST 接收 host（claude 或 gemini）、mode。auto 指定 source，manual 提交 key，off 清除该绑定。来源按供应商限制，手动密钥使用当前用户的 Windows DPAPI 存放。响应只包含绑定状态和来源标识。工作台沿用已配置的网络代理，密钥只传到相应宿主的新进程，Claude 的 Ollama 模型使用本机认证。云端绑定可能产生供应商费用。

当 host 为 antigravity 时，POST workspace/task-dialogue 仅支持核对中断轮次。服务端向桌面查询原会话，限定当前项目、主题、会话、型号、最后一条用户轮次标记一致，状态 ready，无执行活动、待授权、未完成工具或错误。仅对最后一轮 pending 或 unknown 记录置为 reconciled，保留原生证据，不代为发送消息或授权。

POST workspace/task-dialogue 可传 project、task_id、host、action=reconcile、turn_id，人工确认原生会话已结束后解除最后一轮 pending/unknown。执行仍占用该任务和宿主时返回冲突；保留原文与用量，状态为 reconciled，不触发模型调用。后续相同配置复用已绑定会话并重新提供任务上下文。

Gemini 的 POST workspace/task-dialogue 成功回执包含 requested_model、actual_model 和 model_source。native_session 表示当前项目和完整原生会话 ID 匹配，本次启动后追加的助手记录与可见回复一致。仅有初始化型号时 model_source 为 request_only，actual_model 为空。
GET workspace/task-dialogue 的 Gemini 历史保留 model 作为请求型号，另返回 actual_model、model_source。没有原生证据的旧轮次只显示请求型号。

workbench_skill_catalog 可选 view="hints" 仅按目标返回至多两组 start、end，空目标返回空。view="index" 按名称分页，保留 name、source、scope，每页 20 个，refresh=true 强制重读。默认 full 保留原有字段。桌面 GET workspace/resources/skills?view=index 把路径前后缀及来源存入 roots，条目的 root 为下标，路径按 prefix + name + suffix 还原。refresh=1 刷新目录。索引最多缓存三个项目各 2048 条、15 秒，超量不缓存。共享变更和实际访问须独立核验。技能与示例只供参考，可跳过或重组。

工作台技能 workbench-reference 在 GET workspace/resources/skills 中可带 examples。每项包含 start、end、shortcut、detail。MCP 的 workbench_skill_catalog 默认只列技能，query 使用“参考 ”加目标关键词时只查简表，最多返回两项 examples，base 为详情所在的技能目录。没有匹配项时返回空列表。参考内容不改变工具权限和任务状态。

history/tasks 的 cache_write_tokens 是本组所有留存轮次的宿主写缓存总量。Claude 的 cache_creation_input_tokens、OpenCode 的 tokens.cache.write 和 WorkBuddy 的 cachedWriteTokens 或原生助手回执可提供该字段，缺失用 null，明确零值保留 0。独立历史补记仅接受相同项目、会话、提示摘要、助手回复和既有计数一致的已完成轮次。清理所属任务时一并清理补充回执。


## 任务摘要、提交与技能参考

- GET bootstrap、GET runs 和 GET events 的 stream_reset 支持 view=summary。不传参数仍返回完整任务。摘要有 summary=true，保留队列和协作图所需的任务信息、阶段状态、依赖与配置。GET runs/{id}/detail?project=... 按当前项目返回完整 run，项目不符时拒绝。实时 run_updated 保持原格式。
- POST runs 可带 submission_id，建议用随机 UUID。同项目同标识且同请求返回原任务，禁止二次自动启动。标识复用且请求变化时拒绝。新建任务生成新标识。保留既有轮次与人工恢复门禁。
- workbench_skill_catalog 的非空普通查询仍然按名称列技能，命中意图时首页可额外返回最多两条仅含 start、end 的 examples。total 只计算名称结果。显式“参考 ”查询保持旧字段和分页。桌面参考项增加 tags 用于本地查找，折叠展示方法。

## 资料取证问答

GET workspace/catalog/question-models 返回默认账号下支持的 Codex 项目模型卡与取证方式。本机管家卡不列入候选，直接提交其 modelId 也会被拒绝。POST workspace/catalog/question 接受 question、modelId、fact 和 rule。modelId 缺省或为 auto 时先分步，证实存在待核的原文时允许一次高档复核。显式模型 ID 固定选型。结果的 route 为实际调用型号路径，routeReason 记录升级线索，toolReads 为高档原生工具取段次数；mode=review 表示高档复核。两项来源均为 source、relative、version。回答含 status（answered 或 insufficient）、answer、evidence、reads、mode 和 model。排除其他编号时，所引事实行用 purpose=excluded 标记，不能作为本件条件。其他引用保留原格式。同一 role 的 evidence 可以有多行，逐行给出原文、版本及行号。answered 的 answer 是所选结论，insufficient 的 answer 说明缺项，missing 数组列出各缺项，已核实引用可保留。过期版本、权限与调用错误按原接口报错。

## 文件与记忆

GET workspace/catalog 接受 q、source、group、offset，按最近修改时间返回 50 项文件元数据及总数。范围为当前项目、已挂载目录和个人知识库已收录的文件类型。POST workspace/catalog/reveal 接受 source、relative、path，按当前绑定重新验证文件后打开父目录。项目记忆沿用 memory 的 list 和 detail 视图。GET workspace/catalog/window 接收 source、relative、query、cursor、size、version。POST workspace/catalog/reference 接收 source、relative、version、cursor，返回供本项目 MCP 使用的 reference 和 cursor。文本窗口用 Unicode 字符偏移，行号从 1 开始，换版须重新引用。

## 个人知识库

对 ds7b-fast 的适用分节资料，在已授权快照中识别唯一标题及部分常见标题缩写，优先给每个明确对象分配一段，其余位置按对象轮流补齐，仍以五段为上限。最多四个对象，按对象分别选择原文并校验字段和量纲，单个对象明确缺证可导致整问拒答。未走该路径的自由回答也会对部分明确字段检查引用。短文、表格、歧义或无明确标题沿用其他路径。多对象会增加推理时延。此策略不能保证任意比较推断、单位换算或数量计算正确。

ds7b-fast 对可识别的独立分问在同一授权快照内分别选句，支持明确标题或单资料范围、最多四问。每问编号限于本问候选，最终引用仍指向同一份最多五段的来源列表。缺失可逐项提示。逐问记录允许的来源、实际引文和缺项，核对引用范围与原文一致性。对明确的同字段两项差值、合计和同日分钟差可作保守复算。对 ds7b-fast 通用生成路径校验回显、部分数字、否定及引文覆盖，未通过时尝试回退到有明确锚点的原句。仍可能遗漏同义表达或混淆限定条件。缺证时可按数值形态或地点短语补查，逐篇引用支持唯一相同地点的判断。比较同一句中具名且同单位的数值时，可复算绝对差。上述处理不增加模型调用。明确标题和单位时，可从原文提取次数乘单量并进行单位换算、加总、求均值或比较。可直接计算的分支无须生成调用。对可识别的多来源汇总保留逐篇算式和引用，遇到缺项则不计算合并结论。枚举和并列字段在同一段补查。自由表述、隐含主体与多义数据仍需复核。多个明确文档共用「分别」问法时可逐篇取证。分问对部分时间、数值、单位及主体做句内核对，依据不足时以字段重排该问所绑定来源中的原句，最多一次，不追加模型调用。结果仍可能因省略或近义表达误判。单篇明确标题短文也可逐句取证。单文档可对原句中两个唯一标注、同单位的确定数值做差或求整倍数，保留引用原句。跨篇比较、表格、无法拆分的多篇短文沿用联合问答。程序优先保留问题中各数值的原句，核对部分明确所问属性与数量单位。两个字段或两份资料中仅有可比的同单位明确数值时，可计算合计、绝对差或判断相等。自由生成的跨来源合计、差值问答额外核对显式数值、单位、引用和复算结果，无法核实的数字表达可拒答。歧义、近义表达、约数与范围仍需核对原文。

ds7b-fast 对适用的分节资料从融合候选中优先保留分问、版本命中的段落，从最多五段中选取短摘录。程序验证模型所选编号并可按文字重合补选，按原始来源序号引用，检查部分明确的单位、属性、版本和平台要求。对特定日期问法校验完整数字日期及其出处。保留已有表格及明确引用链路径。以上检查不保证覆盖口语、省略、近义词或所有限定条件。

当原文摘录与行号矛盾时，可用问题和已摘录内容与段落重合度检查出处。对于唯一、明确的 Markdown 表格行列交点，可直接按原值返回。两行均定位且所求为单列非负整数时，可核对合计与绝对差值。

明确的双标题条件选择先查两段各自的冲突条款，在两者均有文字依据时可修正模型判断。第一轮提示资料不足时可追加一次本机推理，按符合、不符合或未知分别检查两项。任一项未知则保留资料不足提示。结论与原文一起返回，最多额外调用一次。

检索优先按唯一标题选章，在已授权库的同一快照内沿明确引用、标题或配置名最多串联四篇，遇到分叉、循环停止。ds7b-fast 对首段完整的 Markdown 表按列名组织候选行并校验编号，对可定位的长文摘取相关上下文，关联链可直接引用多段。短文多问若选段与摘录矛盾，可依原文重合及问题线索恢复。所有策略保持 API 字段和检索上限不变。

ds7b-fast 在问答阶段核对所问属性及双方案条件的明文覆盖。可用唯一匹配的现行条款恢复长文证据。首段表格按前两列组合绑定行，明确的单列合计、两行绝对差与平均值由 Decimal 计算并列出来源行。缺值、行键冲突或不能确认必要属性时可返回已有资料不足提示。双标题条件可按双方的明确逐项依据校验选项。分节文档可在关键词和向量候选内按标题和稀有词调整段落顺序，模型按编号选取短段并由本地程序引用。长文生成达到上限时，丢弃残缺 JSON，允许从唯一匹配的条款补证。仅覆盖受支持的问法，不保证处理跨段表格、单位换算或任意自然语言算式。

search 和 ask 最多返回 5 段。SQLite FTS5 前 5 与向量前 12（点积至少 0.35）按零起始名次 r 融合，得分为各路权重除以 (2+r) 再求和，权重依次为 0.25 和 1。再提升唯一代码标识符、明确标题和首段直接关联资料。无 FTS5 或向量调用失败时以 warning 提示降级。

ds7b-fast 单项整数查询可从首段选择数值。普通问答前两段各不超过 200 字符时，模型选择事实短语和资料编号，后端校验并按原文返回。直接关联或双标题对照可合并两段。未命中上述路径时使用常规生成，校验引用范围和中文长答重合度。该检查不能验证事实。其他模型沿用文本引用。字段和授权范围不变。

已认证的 /api/v6/knowledge 下，GET status 返回 config、docs、pending，GET models 枚举本机 Ollama 型号，GET read 接受 path 与可选 version。POST save 接受 title、text、source；attach 接受 name、content（Base64），返回 path、skipped。同名同内容跳过，同名不同内容报错。Markdown 存入条目目录，其他支持的类型存入附件目录；open 打开受控的库内文件。POST settings 配置 folder、remote、branch、days（0/1/7）、hour、model、embedding、agentAccess。POST sync 执行手动同步；启动后后台检查到期计划。POST search 与 ask 接受 query，返回 sources、answer、warning。每段原文包含 path、n、version、heading、text。MCP workbench_knowledge_search 按绑定项目检查授权，只读取用户收录的内容。

勾选「同时收录所选目录及子目录中的 Markdown」可连接已有笔记库（settings.allMarkdown），文件保持原有相对路径。隐藏目录、隐藏文件及常用依赖与构建目录排除。

GET knowledge/github/accounts 仅返回 GitHub.com 已缓存的账号名。POST knowledge/github/login 可传 account 以重新授权，返回 accounts、selected。POST knowledge/github/branches 传 account、remote，返回 branches、default；空仓库可指定首个分支。settings 保存 account；认证过期时 githubNeedsLogin 为 true 并暂停定时重试。旧绑定可继续使用原有 Git 配置。

POST knowledge/sync 可附 expectedBinding（account、remote、branch、folder、allMarkdown），与锁内当前配置不同即终止。POST knowledge/settings 可附 expectedSettingsVersion（首次为 0），过期编辑须重新载入。settingsVersion 随设置保存增加。config.next 记录计划到期时间，retryAfter 单独记录失败退避，正常提前手动同步与无关设置保存沿用原计划。

## Agent 私有笔记与记忆分页

project_connector.py 的 config 和 serve 可在 --agent <客户端> 后追加 --agent-id <标识>，绑定私有笔记和增量游标。workbench_connection 返回 memory_client、agent_id，未指定返回 null。MCP 私有笔记工具不接受分区切换参数。桌面所有者的 GET 和 POST /api/v6/memory/private 可传 agent_id，格式为 [a-z][a-z0-9_-]{0,47}。省略或空字符串沿用旧分区。独立分区条目的项目候选保留 private_source.agent_id。

workbench_memory_feed 增加可选 limit（1 到 100）和 through_seq（非负整数，含本序号），返回 has_more。指定 limit 后仅保留 events，省略时还返回 items。advance=false 预览，true 只前进至实际返回的最后一条，不回退。writer.sqlite3 记录日志签名和序号到字节偏移的映射，原始 JSONL 仍为事实来源。常驻上下文按完整标题和正文去重，also_ids 记录其余 ID，预览被截短时附 truncated=true。最多 5 条，正文合计上限 1200 字符，标题单条上限 100，正文单条上限 400。

## 同任务跨宿主进度

GET /api/v6/workspace/task-progress 使用 project、task_id、host，返回 progress、handoff。progress.state 对应协作任务状态。提交和评审文本字段 summary、independent_evidence 分别取前 600 字符，截短时附同名 _truncated 布尔字段。other_hosts 只含其他宿主在本项目本任务最近一次非 not_sent 的 chat 回执元数据 host、seq、status，省略无记录和无可用信息的宿主。不会转发原生会话标识、原生问答、私有笔记或认领凭据。每次发起任务对话时重新读取，交接与进度分别参与原有增量校验。宿主会话复用规则不变。

POST 同一路径另需非空 summary（最多 4000 字符）和刚读到的 revision，成功返回更新后的交接。冲突须重读并合并。桌面写入者为 user，任务交接与 workbench_task_handoff 共用记录。

GET memory?view=detail 返回 versions，最多 5 个同标题、同类别、正文不同的其他有效项目条目，预览最多 400 字符。POST memory/mutate 支持 action=supersede，传 project、entry_id、entry_seq 指定旧条目，replacement_id、replacement_seq 指定替代条目。只允许已认证的本地桌面操作。写锁内重新核对状态、序号和两条内容的关联性。替代后旧条目退出常驻，保留 superseded_by，不允许用 confirm、pin 或 restore 恢复。替代不会变更新条目的常驻状态。

### 托盘操作

托盘收起时只读非阻塞摘要。展开时通过 activity_feed(tray=True, details=True) 读取各任务 steps、waiting、granted、automatic 和待授权请求。按选中项目、目录、会话和轮次显示步骤与操作，区分授权决定和执行结果。

复用 POST agy/pending，source=tray。允许一次或拒绝传 scope=once、project、workdir、session、turn、id、receipt、title、detail、choice。无拒绝选项时 choice 为空取消。仅对 can_grant 且有唯一 allow_once 的请求显示「本任务全部允许」，传 scope=turn，复用当前轮次授权检查。已排队和后续符合条件的请求使用单次批准选项，删除、移动等仍需单独确认。回执或请求不匹配时拒绝。

「撤回授权」传 source=tray、action=revoke、project、workdir、session、turn，即使无待审批请求也可撤回。校验现有授权与当前轮次绑定，拒绝过期或跨会话操作。撤回仅阻止后续自动批准，已放行的操作不回滚。轮次结束自动失效。


### 阶段并行与续接

在工作台多阶段任务中启用 Git Worktree，关闭自动故障转移，固定 Codex 和推理档位。以下标记单独写在阶段提示前 3 行。

两个互不依赖的首批阶段各写 [独立产物]，并分别填写不同的预期新增文件，父目录须已存在。自动启动时最多两路，独立工作区执行。内存不足、路径重叠、已有产物或未声明等情况沿用串行。结果仍要逐项验收。若独立分支多改文件或写入冲突，保留分支核对，不自动覆盖或重发。

资料块可用独占一行的 [stage:daily]、[stage:latest] 分段，首段之前及 [stage:all] 为公共内容。提示中引用所需标签。无明确匹配时保留全文。显式资料限制与进程隔离任务不做裁剪。

已验收单一上游的后续阶段可写 [沿用上游会话]。仅同一主工作区、同模型和权限、同资料与产物、没有分叉或外部续聊时尝试复用。隔离分支、重做、复审、带 MCP 服务或有独立路由的任务不跨阶段续聊。设置 WORKBENCH_STAGE_AUTO=0 可在新进程关闭以上优化。
保持原 runs、stages 与 verdict 接口。只有阶段提示明确标记才启用。根阶段并发上限 2，手动指定阶段保持串行，沿用项目调用门禁、取消、提交、人工验收与分支合并检查。并发只对启用隔离、首次派发、未指定资料边界的普通 Codex 开发任务开放。额外工作区只允许普通新增文件，单文件最多 2,000,000 字节，不允许提交到分支。副本核对完成后回收干净的临时工作区。异常仅保留现场。

阶段可选记录 lane、lane_closed、lane_complete。新增 input_audit.session_reused 及 sent_chars，分别表示调度时原生线程选择与装配提示字符数。blocks 中 original_chars 和 original_sha256 标识原始资料，chars 和 sha256 对应实际选段。验收以当前根工作区快照为准，复用须对照原生线程回执与累计用量。

### 对话分页与桌面资源

GET workspace/task-dialogue 保留 project、task_id、host 校验。无分页字段时兼容旧版最近 60 轮。带 limit 时默认每页 12 轮，范围 1 到 30。before、after、since 互斥，分别按 seq 取严格更早、严格更新、含游标的更新记录。turns 以 seq 升序返回，has_more 表示同方向仍有记录。轮次附带 seq、answer_offset 和 answer_more。首段与后续段最多 16,384 个 Unicode 码点。传 turn_id 与 answer_offset 单独读取后续段，返回 answer、answer_offset、answer_more。游标仍限定在同项目、任务和宿主。

GET agy/state 可传 view=window。返回 messages 和 history，含 id、start、end、total、version、unchanged。区间为左闭右开，最多 24 条，正文和工具详情合计软上限 96 Ki 字符，单条超长消息保证完整。携带 history_id 与 before 或 after 分别以独占终点或包含起点定位。连接更换时重置到最新。带 version 且内容不变时 messages 为空数组，调用方保留原消息并继续更新状态和权限。桌面操作 POST 可传 view=window。原有 full、turn、tool 以及外部调用默认行为保留。

Qt 匿名配置启动时将 HTTP 缓存上限限制在均衡 8、节省 4、受限 2 MiB。隐藏 60 秒并通过窗口与页面状态检查后，将 Qt 图像缓存上限降至最多 2 MiB，暂停可控的动画图片，显示或退出时还原设置。保留事件通道和原渲染进程。

## 轻量项目房间

两个接口都沿用 V6 桌面鉴权与项目 epoch 约束。

- GET 和 POST habitat/preferences 返回 preferences 和本机经典场景可用标识 classic。POST 局部更新 mode、sky、layout、motion、external、guided、labels、reactions、order、custom。保存在本机 PersonalWorkbench/project-rooms.json。order 和 custom 只用于显示，不授予目录权限。
- POST habitat/snapshot 只接受 paths 字符串数组。每页一至四个不重复且存在于工作区登记表的可用目录。按序返回 at 和 rooms。各项含 path、agents、reviews、activities、sources 和 issue。会话标识在当前页内有效。idle 表示有明确结束事件，unknown 和读取异常不能推断已完成。退回由 rejected 标记，历史拒绝和失败单列。默认 external 为 false。开启后才增加本机原生会话和调用台账摘要。该接口不写项目、不切换项目、不派发模型。
- 工作台窗口复用 agy/pending 的授权与实时活动、projects/select 的挂载与切换、runs 的预算及派发确认。仅显示的串门不修改项目绑定。
- RoomPort.dock 是可选群聊挂载元素。reveal 展开群聊，preview 仅报告目录供对话切换时校验，standard 与 setStandard 只控制本地全身图集选择，默认标准版。未提供时仍支持独立场景。独立群聊仅取当前目录的 snapshot，项目对话沿用原有写入和权限流程。消息和动作不创建模型调用。
- RoomPort.settings 可选。settingsForRooms 对已载入的 bootstrap.hosts 和 pool.entries 做字段筛选，仅保留已启用项的 host、hostLabel、model、defaultEffort、efforts。readBinding(worker, settings, override, standard) 按执行端与完整型号唯一匹配。effort 为记录的档位或 null，defaultEffort 为配置值或 null，二者互不回填。返回 face、source、sheet、frames、grid、scene。自定义形象不改执行设置。
- 静态文件 cabin/rig.json 采用 schema 1，坐标从左上起算。roles 下按角色名索引。body 含格子大小和底边，poses 含 WebP 尺寸、pivot、pin 和 flip。registration(face, job, right) 将脚底或轮椅接地点映射到 182 × 198 角色容器的 (91,195)，按相同变换计算道具位置。伙伴图集使用独立的 partners.pivots。仅标准版按需读取补绘单帧。未增加派发入口。

### Offline cost accounting

Python callers can pass a PriceCatalog to CallLedger and set billing_plan on begin. Supply recorded_at for historical data. An optional rate declares a separately billed meter and requires a measured count. Supplying a positive count without its rate leaves the estimate unknown. Rates and amounts use decimal strings. The price snapshot includes source, verification date, unit in tokens and native overlap rules. import_native requires one stable provider request ID per physical attempt. Keep the same account_alias across imports. Set session_id for session-local Codex meter events and AntiGravity step indexes. All other provider IDs are account-wide. A conflicting replay is rejected. The normalized company_usage path expects inclusive totals. Recalculation uses the stored snapshot, including after a catalog edit. task_costs returns known subtotals by category and unit with unknown counts. No UI, dispatch or network changes.

### Handoff usage imports

CallLedger.import_handoff accepts the decoded JSON of a complete hl usage --approval or --run export, or a team-status export. Supply a monotonic snapshot revision when team.revision is absent. Conflicting usage at one revision fails atomically. The connector database already scopes receipts by project. Within it, each kind uses (run, revision, agent), reserving the empty agent for the task total. hl 0.5.0 does not publish per-turn provider counts. benefits.ledger.task_receipts pairs an explicitly selected run with task costs without adding overlapping measures. Only the newest usage snapshot contributes to the displayed counters. Team statuses can advance, with no replay of actions or retention of answers and board content.

### Optional recommendation audit

Both the single-run failover path and V6 runner call pool_router.route_with_failover. The latter supplies its own project gate and pool. These dispatch paths remain unchanged by default. A Python integration may supply a shadow dictionary containing task, entries, checks, observations, catalog, at, optional override and a local sink callable. Entries follow the model pool shape. Capabilities declare ready, version, tasks, tools, effort_options and billing_plan. Checks keyed by (entry ID, effort) carry current gate allowance, permissions, exact candidate identity, ResourceSample and latency_ms. The caller verifies scope, freshness and native quota units. Native window percentages from account_limits alone cannot establish sufficient capacity. No additional probes run. shadow_router.recommend is pure and audit emits only the comparison. Missing evidence leads to abstention. An audit error does not alter any completed dispatch or trigger a retry.

### Deterministic local steps

dispatch_policy.step_route consumes a structured operation. choose_plan compares validated plans for one scope and unit. Its cost excludes handoff, which uses an explicit per-token rate. Any separately measured handoff time is added to latency. An unverified, slower, missing or costlier comparison retains a single step. executor_bridge.run_local_step requires a current task claim and a trusted, argument-free callable registered for the exact project, task and immutable Step. The host owns program isolation, authorization, data movement and acceptance checks. Only local dependencies with successful receipts can unlock another local step. The controller retains evidence locally and never auto-forwards it. A durable reservation precedes execution. Reusing the same task and step ID is refused even after a restart, failure or uncertain outcome. No dispatch or review permissions change.

## 原生会话核验

`POST history/continuation` 接收当前 project、task_id、source、client 和 action。只有 status 可以省略 revision，其他操作须提交 status 返回的原值。share 按任务、来源会话和接收端授权，archive 暂停接续，restore 重新核验原会话，revoke 删除授权，preview 只投影当前已共享的最新问答。返回 state（off、active、archived）及 revision，preview 另含 preview.state 和 preview.items。该接口不能操作原生客户端的归档。独立只读工具和撤销步骤见 docs/continuation.md。

`POST history/native-session` 只处理当前项目，要求 project、source、session 和 action。服务启动时通过 native_sessions 注入 native_sessions.Host，未接入时返回 api=unsupported。仅可信宿主的 authorize(target, action) 可授予精确项目、来源、会话、归档范围与动作的权限，正文、环境和请求参数都不能授权。适配器自行限制 RPC 时长，不传递原始错误或日志。
归档读取必须使用同一目标的显式授权回执；开始读取、每一页和结束复读都要确认项目、来源、会话、分组/任务（若适用）和 archive_state 一致。任何宿主能力缺失返回 `unsupported`，权限失败返回 `denied`，回执不完整、重复或归属变化返回 `unknown`/`unavailable`。工作台接续的 archive/restore 只改变共享授权状态，不能替代原生归档，也不能扫描或写入原生库。

source=codex 时，action=sync 对已核对的活跃根线程同步分区，check 仅查询（archived 可选布尔值）。codex_rpc(method, params) 对应已连接的 App Server，desktop_sections() 单独返回桌面可见的分区 ID 列表。响应 api 为 ok、unknown、unsupported 或 denied，member 为 verified 或 unknown，desktop 为 visible、pending_refresh、unsupported 或 unknown。archive_state 只在成员核验后指示 active 或 archived。归档及恢复由客户端自行操作。分区 ID 在工作台 v6_kv 按规范项目目录和宿主保存，创建回执丢失时保留 pending 并禁止自动重建。先在客户端确认后再由维护者核对映射。禁止从同名分区推断归属。

codex_rpc 返回解包后的结果对象，thread/section/move 成功时返回空对象。非空移动回执或带错误的响应保持未知。线程查询需唯一且无下一页，移动前后核对 id、cwd、sessionId、projectId（可空）、threadSource 与 source。

### 原生问答回溯

`POST history/native-session` 的 action=read 要求独立授权。start 从 0 计原始轮次，limit 默认为 20，范围为 1 至 20。Codex 使用已授权的 thread/list 按 ID 和目录核验 user 或 agent_created_thread 根会话，经 thread/turns/list 依次读取 full 项，再次核验身份和授权。不支持时不给原始文件兜底。turns 只含 index、question、answer。仅保留完整、单义、无审核遮挡的 userMessage 文本和 final_answer，回复总文本上限 192 KiB。skipped 记录省略轮数，next_start 为空时结束。api=unavailable 时查看 reason，不能把缺失回答当作任务成功。

核验期间来源字段或项目归属变化，或最后一次授权核对失败时，丢弃本次结果。轮次、提问、提问文本块或最终回答包含审核遮挡时，整轮计入 skipped。

### 分组归档

`POST history/native-session` 传 project 和 action=inventory。仅从 Host.archive_targets(project) 接收最多 32 条已登记的 Target。sessions 显示已授权状态，active 只保留核实活跃的会话。source=workbuddy 的单条 check 或 read 另传 session、group 和 task。归档、恢复均由原生客户端执行。兼容性入口不修改客户端数据库。

Host.archive_lookup(target) 应返回完整、精确匹配的元数据列表。仅接受唯一的 source、cwd、sessionId、groupId、taskId 与指定目标一致，root 为 true 且 archived 为布尔值的记录。不存在、重复或归属不明时返回 unknown，不能从活跃列表缺失推断已归档。宿主需单独确认归档状态权限。Host.archive_turns(target, start, limit) 只在单条 read 获授权后调用，返回同一元数据加 start、more（布尔值）、turns。宿主将公开完成轮次投影到与原生问答回溯相同的 typed items，禁止拼接工具输出。返回前再次核验授权和归属。未接入时保留未知状态。

成功的单条 read 也返回 archive_state。两次元数据核验和正文回执必须一致且无错误。否则丢弃问答并保持 unknown。

### Antigravity 归档来源

source=antigravity-cli 和 antigravity-desktop 各自核验项目与会话，不传 group 或 task。沿用归档核验和问答接口，元数据必须提供 source、cwd、sessionId、root 和 archived。服务端不根据一个来源推断另一来源。桌面全部视图把没有核验的来源标记为未知，仅活跃视图排除未知与已归档行。同来源身份候选不唯一时停止该会话读取。宿主适配器不可由 project 或 session 拼接任意文件路径。

### Codex 归档按 ID 回溯

仅 thread/list 的精确 ID、cwd、当前账号和 archived 条件全部核对后才能获取该线程的公开问答。默认活动查询空缺时，仅在具备单独 check 权限后核对该 ID 的归档元数据，不派发归档正文查询。返回 reason=archived、not_authorized 或 source_missing。显式 archived=true 的 read 必须另行获准，归档范围错误或中途变更时不返回正文。查询不更新工作台数据库和读取游标。

### Codex CLI 型号可用性

StreamingExecutor 的 Codex 结果可带 cli_status。使用 `codex_retry.diagnostic(model, cli_catalog, receipt)` 对照同一 CLI 的 model/list 页面和执行结果中的 cli_status。catalog_visible 为 true、false 或 null（缺目录或页未完）。invocation 为 untested、succeeded、rejected 或 unknown，仅匹配 source=codex-cli 且型号一致的回执。函数不主动发起模型请求或持久化提示和诊断文本。遇明确的型号拒绝，返回 retryable=false、ok=false、空 output 和固定提示，保持请求型号；不得退回其他传输重试。不把回答中提及的错误码当成失败。

仅核对错误回执、完成事件自带的 error 和标为错误的标准错误输出。嵌套 details 与 JSON 格式的 data.body 可携带拒绝原因。调试文字不构成拒绝。完成事件同时报告其他错误时，invocation 保持 unknown，丢弃本轮回答。

## 离线核验边界

目录导入在非 POSIX 系统上返回 available=false、reason=unsupported_platform。离线接续 check_chain 仅在方向列表非空、逐项匹配且无多余回执时返回 passed=true。native_verified 仍为 0。原生服务端轮次读取模块为 native_server_turns。

只读工具 workbench_global_resume(anchor) 支持“继续〈标题〉”和 resume <title>。中断列表接受“哪些对话中断了”或 list interrupted。仅对当前授权且绑定一致的中断轮次返回 interrupted 和 candidates，候选仅含工作区简称、标题、来源，items 为空。没有匹配时返回 none。

## 桌面按 ID 核验

WorkbenchService.desktop_native 仅接受桌面逐次确认。HTTP 仍只用已绑定 Host。回执快照带 evidence=snapshot，不更新实时状态或授权。Codex 列表来源为空时用同一 ID 复读元数据并核验身份。
