# 工作台 macOS 离线回归基线（#30）

**回归未通过。** 对干净的 `main` 提交 `9aa4c593b9e688fe9ee992e39926f14ee6b4ac04` 运行合成离线回归。实际得出结果的 1,149 项中，1,117 项通过、18 项断言失败、14 项发生错误。另有 45 项由框架跳过，204 项未执行。两个模块未能导入，涉及的方法归入未执行。首轮构建被采样上限中断。后续在完整检出中单独构建，主线 dist 与仓库一致。

| 范围 | 总数 | 通过 | 失败 | 错误 | 跳过 | 未执行 | 秒 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 核心 unittest（165 个文件） | 1317 | 1078 | 18 | 14 | 45 | 162 | 294.454 |
| 桌面 unittest（8 个文件） | 38 | 0 | 0 | 0 | 0 | 38 | — |
| 前端托盘 unittest | 3 | 0 | 0 | 0 | 0 | 3 | — |
| 前端契约 | 39 | 39 | 0 | 0 | 0 | 0 | 2.121 |
| 可选 ReviewPanel 组件 | 1 | 0 | 0 | 0 | 0 | 1 | — |
| **合计** | **1398** | **1117** | **18** | **14** | **45** | **204** | **296.575** |

共 194 条模块或步骤记录，正式运行各步骤耗时相加为 317.105 秒，退出码 1。含独立检查和构建，不含依赖准备、试跑、失败复跑及对照实验。从 Python 源码盘点出 1,358 个方法。45 项跳过中，40 项有 Windows 平台条件、2 项需要 PySide6、2 项需要已安装的 handoff-ledger、1 项需要真实 OpenCode。203 项 Python 未执行中，147 项受桌面依赖限制、47 项需要真实端口、2 项要求终端、2 项要求安装器、1 项主动触发原生崩溃，另有 4 项因模块导入中断。其余 1 项未执行是锁文件外的可选 React 组件测试。

## 四个基线入口与独立检查

| 仓库入口 | 本次结果 | 秒 | 退出码 |
|---|---|---:|---:|
| `test_v6_backend.py` | 57 项中 51 通过、2 跳过、4 未执行。按安全清单筛选后运行 | 27.351 | 0 |
| `model_guide.py --check` | 通过 | 0.083 | 0 |
| `npm test` | 包装进程被内存保护终止。直接运行同一契约脚本 39/39 通过 | 1.348 / 2.121 | -9 / 0 |
| `npm run build` | 包装进程被内存保护终止。拆开重试后两步均受限 | 1.130 | -9 |

npm 首次试跑的现场记录（未留逐步 JSONL）以 265 MiB 为停止阈值，先后在采样值 265、280 MiB 处终止，未取得完整套件或构建结果。正式运行省去 npm 常驻进程，将停止阈值下调到 251 MiB。契约和构建使用带有同级 `文档` 的临时前端副本。TypeScript 和 Vite 的采样值分别为 252、251 MiB。-9 表示监督进程发出 SIGKILL，不代表编译器报告了源码错误。首轮未能核验 dist，后续单独复核见下。以下 19 步独立计量，17 步通过、2 步因资源限制中断。

| 脚本步骤 | 检查内容 | 秒 | 退出码 |
|---|---|---:|---:|
| `guide` | 校验模型手册章节与篇幅 | 0.083 | 0 |
| `types` | tsc -b，jitless、单线程，内存受限 | 5.501 | -9 |
| `bundle` | Vite build --configLoader runner，no-opt、单线程，内存受限 | 2.299 | -9 |
| `room-attention` | 前端 tests/room-attention.test.mjs 顶层断言 | 0.284 | 0 |
| `room-bitmap` | 前端 tests/room-bitmap.test.mjs 顶层断言 | 0.296 | 0 |
| `room-camera` | 前端 tests/room-camera.test.mjs 顶层断言 | 0.253 | 0 |
| `room-cast` | 前端 tests/room-cast.test.mjs 顶层断言 | 0.251 | 0 |
| `room-contact` | 前端 tests/room-contact.test.mjs 顶层断言 | 0.140 | 0 |
| `room-exchange` | 前端 tests/room-exchange.test.mjs 顶层断言 | 0.250 | 0 |
| `room-layout` | 前端 tests/room-layout.test.mjs 顶层断言 | 0.212 | 0 |
| `room-order` | 前端 tests/room-order.test.mjs 顶层断言 | 0.163 | 0 |
| `room-persona` | 前端 tests/room-persona.test.mjs 顶层断言 | 0.215 | 0 |
| `room-sheets` | 前端 tests/room-sheets.test.mjs 顶层断言 | 0.144 | 0 |
| `verify_room_cache` | ASGI 校验仓库 dist 中 169 个房间资源、缓存头、认证与错误响应 | 1.604 | 0 |
| `verify_room_meter` | 合成日界、增量和索引校验，另重复执行计量套件 7 项 | 0.423 | 0 |
| `verify_rooms_data` | 临时 SQLite 的房间状态、评审与路径边界 | 0.350 | 0 |
| `verify_canvas_history` | Node --expose-gc，1,200 张卡片 × 30 次重开与撤销 | 0.350 | 0 |
| `verify_resource_lifecycle` | 默认 12 个临时项目 × 4 轮，检查缓存释放与持久化 | 5.467 | 0 |
| `benchmark` | 工具/性能基准/任务与采集.py，合成估算与索引一致性 | 2.245 | 0 |

## main 与接续候选版本

| 对比项 | main · 9aa4c59 | 候选提交 | 变化 |
|---|---:|---|---|
| 通过 / 失败 / 错误 | 1117 / 18 / 14 | 待 #29 | 未知 |
| 跳过 / 未执行 | 45 / 204 | 待 #29 | 未知 |
| 导入中断的模块 | 2 | 待 #29 | 未知 |
| 契约通过 | 39 / 39 | 待 #29 | 未知 |
| 构建与 dist 一致性 | 首轮受限，另测一致 | 待 #29 | 未知 |
| 三端原生方向 | 0 / 6 已验 | 待 #33 | 未知 |

尚无 [#29 的候选提交](https://github.com/Klika-Wong/model-desk-workbench/issues/29) 可比较。此基线不含 global_relay_mcp.py 和 native_relay.py。取得候选版本后使用相同工具链、限额、筛选和脚本，先比 `problems` 中的完整用例名与异常类型，再比收集错误、跳过、未执行和新增模块。未跑、原来没有或仍未收集到的用例不能判作修复或新增回归。

## 失败与错误复现

表内第一列可直接用作脚本的单项参数。每个参数只跑一个方法，行号指向基线源码。模块导入失败时只给模块名。[#30](https://github.com/Klika-Wong/model-desk-workbench/issues/30) 跟踪回归，[#37](https://github.com/Klika-Wong/model-desk-workbench/issues/37) 涉及 macOS 的 Windows 依赖。下表按已有问题归类，未向远端新建缺陷。下表中，test_evidence_question、test_recovery_metering、test_roots_concurrency、test_stage_context_concurrency、test_stage_context_recovery 的 18 项为 AssertionError，其余 14 项为执行错误。

| 最小复跑参数 | 预期 | 实际 | 关联 |
|---|---|---|---|
| `test_connector_acceptance.test_mcp_claim_submit_and_controller_review`（L57） | stdio 领取、提交并由控制者审核 | 握手中断，子进程导入 win32crypt 失败，外层 ExceptionGroup | #37 |
| `test_context_archive.test_exchange_project_binding_in_tool_bodies`（L195） | 工具绑定当前项目 | 注册阶段经 magpie_tools 导入 win32crypt 失败 | #37 |
| `test_context_archive.test_mcp_registration_and_call_through_fake_server`（L151） | 模拟服务器注册并调用归档工具 | 注册阶段经 magpie_tools 导入 win32crypt 失败 | #37 |
| `test_context_flow.test_distinct_agents_over_stdio`（L96） | 相同项目不同代理的笔记隔离 | 握手中断，子进程导入 win32crypt 失败，外层 ExceptionGroup | #37 |
| `test_evidence_question.test_appendix_for_other_grade_is_not_an_upgrade`（L157） | 乙规格附表匹配时调用模拟回答两次 | 实际仅一次，隔离环境中高档宿主不可用 | #30 |
| `test_evidence_question.test_auto_uses_only_verified_material_for_all_missing_fields`（L126） | 材料补齐全部缺项时调用模拟回答两次 | 实际仅一次，隔离环境中高档宿主不可用 | #30 |
| `test_feedback_regressions.test_web_stage_runs_using_real_controller`（L92） | WebStageRunJob 完成模拟阶段 | 导入 web_shell 缺 PySide6 | #30 |
| `test_first_use.test_windows_exceptions_merge_with_environment`（L68） | 合并系统与环境代理例外项 | 模拟注册表前找不到 winreg | #37 |
| `test_harness_keys.test_interactive_gemini_launch_uses_child_environment`（L123） | 模拟启动仅把变量传给子进程 | 缺 subprocess.CREATE_NEW_CONSOLE，触发 AttributeError | #37 |
| `test_harness_keys.test_invalid_sources_or_secrets_leave_state_intact`（L32） | 非法输入触发 ValueError 并保留配置 | 校验手动输入前先导入 win32crypt 失败 | #37 |
| `test_mcp_center.test_real_stdio_and_revocation`（L120） | 发现本地模拟工具，并在撤权后阻止调用 | 注册时发现失败，返回 MCP 连接错误 ValueError | #30 |
| `test_project_connector.test_handshake_tools_and_status`（L336） | 握手后读工具和状态 | 握手中断，子进程导入 win32crypt 失败，外层 ExceptionGroup | #37 |
| `test_project_connector.test_memory_partitions_across_stdio_clients`（L368） | 多客户端按权限隔离记忆 | 握手中断，子进程导入 win32crypt 失败，外层 ExceptionGroup | #37 |
| `test_recovery_metering.test_cannot_reconcile_a_live_send`（L141） | 发送进入阻塞后应拒绝并行核对 | 2 秒内没有进入模拟函数。hold 不接受新增的 submission 关键字 | #30 |
| `test_recovery_metering.test_codex_recovers_old_negative_cursor_once`（L162） | 重新导入两条合成记录，再次扫描为零 | 首次只导入一条。POSIX 将带 Windows 扩展前缀的路径当作相对路径 | #30 |
| `test_roots_concurrency.test_exit_before_replace_releases_writer`（L84） | 模拟写入者退出 31 后仍可登记 | 子进程提前退出 1，未到模拟退出位置 | #30 |
| `test_roots_concurrency.test_remove_overlaps_desktop_import`（L56） | 并发删除与导入完成 | 首个写入者未在 10 秒内发出 prepared 信号 | #30 |
| `test_roots_concurrency.test_two_additions`（L56） | 并发登记保留两个目录 | 首个写入者未在 10 秒内发出 prepared 信号 | #30 |
| `test_stage_context_concurrency.test_clear_then_save`（L70） | 先清除后保存，写入者退出 0 | 写入者提前退出 1，未通过暂停点检查 | #30 |
| `test_stage_context_concurrency.test_process_exit_before_replace_releases_lock`（L70） | 模拟退出 27 后释放锁 | 写入者提前退出 1 | #30 |
| `test_stage_context_concurrency.test_save_then_clear`（L70） | 先保存后清除，写入者退出 0 | 写入者提前退出 1，未通过暂停点检查 | #30 |
| `test_stage_context_concurrency.test_two_stages_saved`（L70） | 两个阶段均保存，写入者退出 0 | 写入者提前退出 1，未通过暂停点检查 | #30 |
| `test_stage_context_concurrency.test_writer_paused_immediately_before_replace`（L70） | 替换前暂停并串行提交，写入者退出 0 | 写入者提前退出 1，未通过暂停点检查 | #30 |
| `test_stage_context_recovery.test_busy_orphan_retried_on_next_read`（L38） | 写入者退出 27 后验证忙文件稍后重试 | 准备孤立文件时进程已退出 1 | #30 |
| `test_stage_context_recovery.test_context_read_removes_orphan`（L38） | 写入者退出 27 后验证读时回收孤立文件 | 准备孤立文件时进程已退出 1 | #30 |
| `test_stage_context_recovery.test_first_save_interrupted_before_file_exists`（L38） | 写入者退出 27 后验证首存中断不留下目标文件 | 准备孤立文件时进程已退出 1 | #30 |
| `test_stage_context_recovery.test_reopen_during_active_write_leaves_live_file`（L38） | 写入者退出 27 后验证重开保留活跃文件 | 准备孤立文件时进程已退出 1 | #30 |
| `test_stage_context_recovery.test_select_previously_open_project_cleans_orphan`（L38） | 写入者退出 27 后验证再选项目时回收 | 准备孤立文件时进程已退出 1 | #30 |
| `test_stage_context_recovery.test_service_open_cleans_orphan_and_keeps_last_commit`（L38） | 写入者退出 27 后验证服务重开保留最后提交 | 准备孤立文件时进程已退出 1 | #30 |
| `test_startup_lifetime.test_pipe_close_during_read`（L185） | 模拟管道在读取中关闭且句柄只释放一次 | WindowsPipe 在非 Windows 平台抛 HostUnavailable | #37 |
| `test_task_benefit.test_workbuddy_connector_records_once_and_preserves_response`（L157） | 保留模拟响应并只记一次 WorkBuddy 调用 | 导入 workbuddy_gateway 时缺 win32api | #37 |
| `test_warm_mcp.test_relay_rechecks_grants_and_reads_live`（L71） | 只读转发读取更新值并重新核验授权 | 注册本地 stdio 服务时返回 MCP 连接错误 ValueError | #30 |

### 导入中断

| 最小复跑参数 | 预期 | 实际 | 关联 |
|---|---|---|---|
| `test_launcher_concurrency` | 收集两个已选的启动器状态测试 | 导入 workbuddy_gateway 时缺 win32api，另两个用例已按风险排除 | #37 |
| `test_workbuddy_gateway` | 收集 Windows 条件跳过及进程内模拟上游两个用例 | 同一 win32api 导入错误，另三个用例需真实端口 | #37 |

### 复核结论

32 个失败或错误方法逐项复跑，异常类型和源码行号均与首次相同。两个导入错误也均可重现。以下对照只调整了临时夹具，未修改被测源码，也不并入基线统计。

- 14 项并发与恢复失败均在子进程重建 SemLock 时遇到 FileNotFoundError。test_roots_concurrency、test_stage_context_concurrency、test_stage_context_recovery 都把临时 Event 直接传给 spawn 的子进程。对照时在父进程里用列表保留 spawn 上下文创建的所有 Event 到测试结束，三个模块的 15 个方法全部通过。该结果支持夹具对象过早释放的判断，原始 14 项仍列失败。
- 两个取证用例都用模拟函数代替模型调用，高档复核仍检查宿主可用性。仅将 V6Store.hosts 模拟为 Codex 已安装，两项均通过。未安装、启动或调用真实客户端。
- `task_dialogue.native_chat` 向测试替身传递 submission 引发 TypeError，事件未置位。另一项采集失败的夹具混用了 POSIX 项目路径和 Windows 扩展路径前缀。两者都不能作为原生接续失败的证据。
- 两项 stdio 本地发现错误发生在 `mcp_center.manage` 添加服务阶段。它把解释器路径解析为符号链接目标，当前 venv 可找到 mcp，解析后的系统解释器找不到。底层错误由发现逻辑隐藏，故将此项记录为可能原因。其余四个握手中断复跑均确认子进程缺 win32crypt。

## 单独复核前端构建与测试入口

以完整的主线 Git 工作树复测，保留根目录的忽略规则和已提交的 dist。使用 macOS arm64、Node 22.20.0 和本机 npm 缓存，设置 Node 老生代堆上限 640 MiB、GOMAXPROCS 和 RAYON_NUM_THREADS 均为 2。未套用首轮 251 MiB 的进程树限制。下列命令只应在临时工作树中执行，最后两步会暂存生成的文件并比较内容。

```sh
cd 应用/前端v6
npm ci --ignore-scripts --no-audit --no-fund
npm run build
git add --force -A -- dist
git diff --cached --exit-code --stat HEAD -- dist
```

主线 TypeScript、Vite 构建均成功，暂存区与 HEAD 的 dist 差异为零。一个单独导出前端和文档的副本曾产生不同的哈希，不能用于判断仓库产物是否过期。以上结果只代表 Mac 本机的完整检出。

主线 npm test 在 Node 22.20.0 编译成功，测试阶段因不支持 --test-isolation=none 而退出。仅改用同一隔离模式的实验参数 --experimental-test-isolation=none 后，内置 Response 在 --jitless 下触发 WebAssembly 异步错误。虽然汇总显示 39 项通过，进程仍然以 1 退出。此分支仅在 Node 22 的测试阶段采用 --no-opt 配合上述实验参数，编译参数不变。保留共享截止时间、进程退出状态、完整结束标识和数量检查。修复后同一测试入口在 Node 22.20.0 与 24.15.0 各通过 39 项，均无跳过，两个进程退出码均为 0。Node 22 再重复两轮，退出码也均为 0。以上复跑不重复计入首轮总数。

## 复跑

从仓库根目录运行 [macos_offline.py](../../工具/项目维护/macos_offline.py)。本次对照的是 [公开 main](https://github.com/Klika-Wong/model-desk-workbench/tree/9aa4c593b9e688fe9ee992e39926f14ee6b4ac04)，采用 Apple Silicon、macOS 27.3.1、CPython 3.13.0（python.org）、Apple Git 2.39.5、Node 24.15.0（安装在 `/usr/local/bin`）、npm 11.12.1。只借用独立 venv 的解释器和依赖，未写入该环境。轻量环境包含主线锁定的 mcp 1.30.0、httpx 0.29.0、starlette 1.10.0，另装原锁之外的采样依赖 psutil 7.2.2。未装 pywin32、PySide6 系列、shiboken6 及下方过滤的其他包。现有 pip 为 24.2，测试不调用 pip。

以下准备命令用于新的 macOS 检出，依赖下载单独进行。实际复跑可复用满足依赖的虚拟环境并跳过安装。基线提交没有复跑脚本，可把本分支的脚本保存在检出目录外，再设置 `runner` 指向该文件。复跑前核对目标版本的新增测试、依赖及风险，特别是客户端、进程、网络和用户目录访问。

```sh
set -e
scratch="$(mktemp -d)"
export HOME="$scratch/home" TMPDIR="$scratch/tmp" npm_config_cache="$scratch/npm" PIP_CACHE_DIR="$scratch/pip"
mkdir -p "$HOME" "$TMPDIR"
python3.13 -m venv "$scratch/venv"
py="$scratch/venv/bin/python"
grep -Ev '^(PySide6_|pywin32==|shiboken6==|pip==|httpcore2==|httpx2==|mcp-types==|opentelemetry-api==|truststore==|psutil==)' .runtime/requirements.lock > "$scratch/offline.lock"
"$py" -m pip install --no-deps -r "$scratch/offline.lock" psutil==7.2.2
npm --prefix 应用/前端v6 ci --ignore-scripts --no-fund --no-audit --maxsockets=2
runner=工具/项目维护/macos_offline.py
"$py" -IB "$runner" --work "$scratch/jobs" > "$scratch/main.jsonl"
```

脚本串行执行各模块。每个模块在新的临时目录下使用独立 HOME、TMP、LocalAppData 和空白 Git 配置。进程仅继承指定变量。macOS `sandbox-exec` 拒绝网络和临时目录外的文件写入，限制个人目录读取及可执行文件。Git 传输只允许 file 协议，知识库同步用例使用临时裸仓库。运行的 HTTP 测试使用进程内 ASGI 或模拟传输。仅为本地标准输入输出夹具设置 `RUN_MCP_STDIO=1`。并发回归内部保留其合成线程或子进程。每 40 ms 采样子进程树 RSS，达到 251 MiB 或超过 100 秒终止该组，为控制进程及采样间隔预留空间。该阈值是采样保护，不能保证瞬时峰值。

重跑单个用例时在命令末尾加下表的模块和方法，例如 `"$py" -IB "$runner" --work "$scratch/jobs" test_evidence_question.test_appendix_for_other_grade_is_not_an_upgrade`。也可只给模块名或步骤名。逐行 JSON 只包含统计、用例标识、异常类型、源码行号及控制信息。遇到用例失败、错误、收集不完整、限额中断或步骤失败，脚本继续其余模块，最终返回非零。筛选掉的项见 `omitted`，框架主动跳过的项见 `skipped_ids`。

## 入口及重复收集

- `应用/协作核心/test_*.py` 按文件独立 discovery，再按方法筛选。V6 已含在核心总数。借用 `test_v6_backend` 的夹具只计算调用者自己声明的测试。计数单位为测试方法，同一方法多个 subTest 不重复计数。遇到导入失败，按源码声明的方法数记录未执行，另列收集错误。test_single_run 等文件在模块加载时即要求 PySide6，文件内的纯逻辑方法也受此限制。
- `应用/前端v6/package.json` 的 test 调用 `node tests/run-contract.mjs`。该入口预编译后运行 `contract.cases.mjs`，并检查完整结束标记。test:standard 与 test:diagnostic 通过 `contract.test.mjs` 运行相同用例，分别使用普通模式和 jitless，未另跑。10 个 `room-*.test.mjs` 只有顶层断言，各按一次脚本检查记录。它们没有被 npm test 收集。
- `verify_room_meter.py` 以 RoomCompanyUsage 重载 `test_company_usage` 的 7 项，复跑结果只列在脚本步骤。画布和桌面验证脚本引用 `MemoryViewTests` 作夹具，不能再次计入核心单测。
- `应用/桌面程序/test_*.py` 和 `应用/前端v6/tests/test_usage_tray_hidden.py` 依赖 Qt。桌面入口为 `启动工作台.cmd` → `start-workbench.ps1` → `launch.py`，要求 Windows x64、Python 3.12、pywin32、PySide6 和 Qt WebEngine。仅测启动策略、日志和模拟后端。网关入口 `启动模型网关.cmd` 也未启动。
- ZIP 随仓库提供 `应用/前端v6/dist`。Windows 的 `.github/workflows/frontend-build.yml` 使用 Node 22，安装、重建后强制暂存 dist 并对 HEAD 比较。未在当前工作树暂存产物。备份白名单与交接 ZIP 的离线入口为 `test_github_backup` 和 `test_recovery_pack`。安装中断恢复查 `test_install_retry`，目录升级、去重及卸载查 `test_workspace_hub`，旧项目数据查 `test_project_isolation`。实际部署与迁移脚本 `deploy_workspace.py`、`migrate_workspace_records.py`、`legacy_migration.py` 可能写入项目或历史库，未对用户数据执行。

## 单独授权或另备环境的验证

下列步骤均未执行，耗时和退出码不适用。未将脚本数计入 unittest。前端文件以 `应用/前端v6/tests/` 为根，核心文件以 `应用/协作核心/` 为根。

| 入口 | 依赖和未执行原因 |
|---|---|
| `verify_d02_review_panel.mjs` | 1 项组件测试，需要与 React 匹配的 react-test-renderer，锁文件未提供。 |
| `verify_project_navigation.py`、`verify_canvas_navigation.py`、`verify_dialogue_pages.py`、`verify_usage_today.py` | 需要 dist、Qt WebEngine 与页面导航。 |
| `verify_mission_reading.py`、`verify_review_states.py` | Qt 页面和 HTTP 夹具需要本地监听。 |
| `verify_background_activity.py`、`verify_desktop_settings.py`、`verify_session_save.py` | 需要真实窗口、截图或 Qt 设置与保存生命周期。 |
| `verify_canvas_abrupt_exit.py` | 需要 Qt 子进程并模拟异常退出。 |
| `verify_harness_keys.py`、`verify_tray_permissions.py` | Qt 密钥表单和托盘授权交互。 |
| `verify_scoped_file_approval.py` | 需要 Qt、Windows 权限隔离、登记的项目和兄弟工作树。 |
| `verify_canvas_resources.py`、`verify_desktop_memory.py`、`verify_project_cycles.py` | Qt WebEngine、大画布、内存与循环切换负载。 |
| `verify_resource_panel.py`、`verify_renderer_heap.py` | 资源面板及渲染进程堆监测，依赖 Qt WebEngine。 |
| `verify_idle_window.py`、`verify_renderer_standby.py` | 冷启动、驻留、托盘和待机。后者由前者的 --standby 调用。 |
| `verify_v6_workflow.py` | 默认模式仍需 Git、Qt、WebEngine 和临时桌面项目。--live-codex 另需真实额度及授权。 |
| `check_workbench.py`、`verify_windows_project_scope.py` | 前者连接本机 HTTP 服务，后者依赖 Windows AppContainer 和目录授权，涉及跨目录边界。 |
| `工具/项目维护/受限复测.py`、`受限前端检查.py` | Windows Job、pywin32 与 Windows 进程管理。后者重复类型、构建及契约步骤，配置 740 MiB 预算。 |
| `check_workbuddy_gateway.py`、`run_gateway_acceptance.py` | 已登录网关、凭据、真实网络和可能计费的调用。 |
| 原生客户端与安装态 | 保持 RUN_OPENCODE_BRIDGE_LIVE 关闭。未接入已安装的 handoff-ledger、宿主账号、历史会话、模型服务或设备。 |

实机覆盖按 [#28](https://github.com/Klika-Wong/model-desk-workbench/issues/28) 和 [#33](https://github.com/Klika-Wong/model-desk-workbench/issues/33) 的矩阵另验。Codex ↔ WorkBuddy、Codex ↔ Antigravity、WorkBuddy ↔ Antigravity 共六个方向，全部未验证。开发版曾测的 94 项不并入本表。

## Python 模块明细

方法名在最后一列省去 `test_` 前缀。退出码 0 仅说明选入部分通过或由框架跳过，1 表示执行中有失败或错误，2 表示收集中断。整模块未启动用「—」标示。下表的错误列只计进入方法后的错误，两个收集错误已在上文单列。模块名对应同名 .py 文件。

### 应用/协作核心

| 模块 | 总数 | 通过 | 失败 | 错误 | 跳过 | 未执行 | 秒 | 退出码 | 未执行与跳过原因 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `test_agy_recovery` | 1 | 1 | 0 | 0 | 0 | 0 | 0.776 | 0 | — |
| `test_antigravity_acp` | 5 | 4 | 0 | 0 | 0 | 1 | 3.306 | 0 | `offscreen_usage_tray_read_lease_and_idle_revoke` 需 Qt 或桌面模块 |
| `test_antigravity_switch` | 68 | 67 | 0 | 0 | 1 | 0 | 0.394 | 0 | Windows 限定 |
| `test_batch1_boundaries` | 4 | 4 | 0 | 0 | 0 | 0 | 5.726 | 0 | — |
| `test_batch_reads` | 3 | 2 | 0 | 0 | 1 | 0 | 0.828 | 0 | Windows 限定 |
| `test_benefit_measured_receipts` | 4 | 4 | 0 | 0 | 0 | 0 | 1.638 | 0 | — |
| `test_cache_write_counts` | 2 | 2 | 0 | 0 | 0 | 0 | 0.992 | 0 | — |
| `test_calendar_data` | 10 | 10 | 0 | 0 | 0 | 0 | 0.486 | 0 | — |
| `test_call_ledger` | 8 | 8 | 0 | 0 | 0 | 0 | 0.556 | 0 | — |
| `test_call_ledger_ui` | 3 | 2 | 0 | 0 | 0 | 1 | 0.347 | 0 | `http_readonly_endpoint_and_origin` 需监听或连接端口 |
| `test_candidate_policy` | 9 | 9 | 0 | 0 | 0 | 0 | 0.122 | 0 | — |
| `test_capture_local` | 20 | 20 | 0 | 0 | 0 | 0 | 0.906 | 0 | — |
| `test_capture_opencode` | 3 | 3 | 0 | 0 | 0 | 0 | 0.284 | 0 | — |
| `test_checkpoints` | 37 | 37 | 0 | 0 | 0 | 0 | 0.296 | 0 | — |
| `test_checkpoints_independent` | 7 | 7 | 0 | 0 | 0 | 0 | 0.353 | 0 | — |
| `test_cli_dialogue` | 4 | 4 | 0 | 0 | 0 | 0 | 0.588 | 0 | — |
| `test_codex_mcp_hint` | 6 | 6 | 0 | 0 | 0 | 0 | 0.432 | 0 | — |
| `test_codex_transport_context` | 8 | 8 | 0 | 0 | 0 | 0 | 1.127 | 0 | — |
| `test_codex_warm` | 10 | 10 | 0 | 0 | 0 | 0 | 0.595 | 0 | — |
| `test_company_usage` | 7 | 7 | 0 | 0 | 0 | 0 | 0.418 | 0 | — |
| `test_connector_acceptance` | 3 | 2 | 0 | 1 | 0 | 0 | 2.067 | 1 | — |
| `test_context_archive` | 10 | 8 | 0 | 2 | 0 | 0 | 2.804 | 1 | — |
| `test_context_archive_ui` | 2 | 0 | 0 | 0 | 0 | 2 | — | — | 需 Qt 或桌面模块 |
| `test_context_audit_ui` | 3 | 2 | 0 | 0 | 0 | 1 | 0.526 | 0 | `http_query_origin_and_read_only_behavior` 需监听或连接端口 |
| `test_context_flow` | 5 | 4 | 0 | 1 | 0 | 0 | 3.703 | 1 | — |
| `test_context_policy` | 6 | 6 | 0 | 0 | 0 | 0 | 1.518 | 0 | — |
| `test_context_routes` | 32 | 32 | 0 | 0 | 0 | 0 | 0.376 | 0 | — |
| `test_context_task_acceptance` | 5 | 5 | 0 | 0 | 0 | 0 | 0.505 | 0 | — |
| `test_conversation_delta` | 7 | 7 | 0 | 0 | 0 | 0 | 2.072 | 0 | — |
| `test_d01_dispatch_lifecycle` | 9 | 9 | 0 | 0 | 0 | 0 | 5.372 | 0 | — |
| `test_d02_history_memory` | 5 | 5 | 0 | 0 | 0 | 0 | 3.858 | 0 | — |
| `test_d03_desktop_readiness` | 7 | 0 | 0 | 0 | 0 | 7 | — | — | 需 Qt 或桌面模块 |
| `test_d03_response` | 7 | 7 | 0 | 0 | 0 | 0 | 0.301 | 0 | — |
| `test_d03_transcript_evidence` | 2 | 2 | 0 | 0 | 0 | 0 | 0.394 | 0 | — |
| `test_desktop_chat_ticket` | 9 | 0 | 0 | 0 | 9 | 0 | 0.672 | 0 | Windows 限定 |
| `test_desktop_fault_log` | 3 | 2 | 0 | 0 | 0 | 1 | 0.66 | 0 | `native_fault_leaves_trace_without_console` 主动触发原生崩溃 |
| `test_desktop_memory_view` | 4 | 4 | 0 | 0 | 0 | 0 | 1.469 | 0 | — |
| `test_desktop_save_close` | 8 | 0 | 0 | 0 | 0 | 8 | — | — | 需 Qt 或桌面模块 |
| `test_desktop_shutdown` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_desktop_stages` | 11 | 0 | 0 | 0 | 0 | 11 | — | — | 需 Qt 或桌面模块 |
| `test_desktop_wait` | 5 | 5 | 0 | 0 | 0 | 0 | 2.89 | 0 | — |
| `test_dialogue_steps` | 5 | 5 | 0 | 0 | 0 | 0 | 1.158 | 0 | — |
| `test_dialogue_submissions` | 7 | 7 | 0 | 0 | 0 | 0 | 2.185 | 0 | — |
| `test_dispatch_policy` | 10 | 0 | 0 | 0 | 0 | 10 | — | — | 需 Qt 或桌面模块 |
| `test_evidence` | 50 | 50 | 0 | 0 | 0 | 0 | 0.924 | 0 | — |
| `test_evidence_independent` | 3 | 3 | 0 | 0 | 0 | 0 | 0.291 | 0 | — |
| `test_evidence_question` | 13 | 11 | 2 | 0 | 0 | 0 | 3.511 | 1 | — |
| `test_execution_boundaries` | 15 | 9 | 0 | 0 | 6 | 0 | 1.999 | 0 | Windows 限定 |
| `test_feedback_regressions` | 7 | 5 | 0 | 1 | 1 | 0 | 0.762 | 1 | Windows 限定 |
| `test_first_use` | 5 | 3 | 0 | 1 | 0 | 1 | 1.018 | 1 | `desktop_gateway_hands_port_to_standalone` 需监听或连接端口 |
| `test_first_use_layout` | 1 | 0 | 0 | 0 | 0 | 1 | — | — | 需 Qt 或桌面模块 |
| `test_gateway_boundaries` | 15 | 15 | 0 | 0 | 0 | 0 | 1.353 | 0 | — |
| `test_gateway_stream_cancel` | 10 | 0 | 0 | 0 | 0 | 10 | — | — | 需监听或连接端口 |
| `test_gemini_transport` | 2 | 2 | 0 | 0 | 0 | 0 | 0.91 | 0 | — |
| `test_gemini_turn_model` | 3 | 3 | 0 | 0 | 0 | 0 | 0.278 | 0 | — |
| `test_github_backup` | 4 | 4 | 0 | 0 | 0 | 0 | 0.584 | 0 | — |
| `test_guardian_meter` | 2 | 2 | 0 | 0 | 0 | 0 | 0.638 | 0 | — |
| `test_handoff_append` | 3 | 3 | 0 | 0 | 0 | 0 | 1.57 | 0 | — |
| `test_harness_context` | 5 | 5 | 0 | 0 | 0 | 0 | 0.783 | 0 | — |
| `test_harness_continuity` | 6 | 6 | 0 | 0 | 0 | 0 | 3.649 | 0 | — |
| `test_harness_keys` | 9 | 5 | 0 | 2 | 2 | 0 | 1.882 | 1 | Windows 限定 |
| `test_harness_startup` | 3 | 3 | 0 | 0 | 0 | 0 | 0.246 | 0 | — |
| `test_heatmap` | 4 | 4 | 0 | 0 | 0 | 0 | 0.142 | 0 | — |
| `test_history_retention` | 6 | 6 | 0 | 0 | 0 | 0 | 1.824 | 0 | — |
| `test_history_settings` | 3 | 0 | 0 | 0 | 0 | 3 | — | — | 需 Qt 或桌面模块 |
| `test_idle_launcher` | 2 | 2 | 0 | 0 | 0 | 0 | 0.168 | 0 | — |
| `test_incremental_harness` | 7 | 7 | 0 | 0 | 0 | 0 | 0.846 | 0 | — |
| `test_input_scope` | 6 | 6 | 0 | 0 | 0 | 0 | 2.687 | 0 | — |
| `test_install_retry` | 2 | 0 | 0 | 0 | 0 | 2 | — | — | Windows 安装器、HTTP、终止进程 |
| `test_knowledge_alignment` | 7 | 7 | 0 | 0 | 0 | 0 | 0.229 | 0 | — |
| `test_knowledge_binding` | 3 | 3 | 0 | 0 | 0 | 0 | 0.256 | 0 | — |
| `test_knowledge_context` | 9 | 9 | 0 | 0 | 0 | 0 | 0.235 | 0 | — |
| `test_knowledge_evidence` | 9 | 9 | 0 | 0 | 0 | 0 | 0.447 | 0 | — |
| `test_knowledge_github` | 7 | 7 | 0 | 0 | 0 | 0 | 1.029 | 0 | — |
| `test_knowledge_library` | 6 | 6 | 0 | 0 | 0 | 0 | 3.364 | 0 | — |
| `test_knowledge_matrix` | 8 | 8 | 0 | 0 | 0 | 0 | 0.349 | 0 | — |
| `test_knowledge_obligations` | 8 | 8 | 0 | 0 | 0 | 0 | 0.323 | 0 | — |
| `test_knowledge_passages` | 14 | 14 | 0 | 0 | 0 | 0 | 0.254 | 0 | — |
| `test_knowledge_ranking` | 9 | 9 | 0 | 0 | 0 | 0 | 0.351 | 0 | — |
| `test_knowledge_steps` | 7 | 7 | 0 | 0 | 0 | 0 | 0.305 | 0 | — |
| `test_knowledge_subqueries` | 7 | 7 | 0 | 0 | 0 | 0 | 0.423 | 0 | — |
| `test_knowledge_verify` | 9 | 9 | 0 | 0 | 0 | 0 | 0.268 | 0 | — |
| `test_knowledge_witness` | 9 | 9 | 0 | 0 | 0 | 0 | 0.32 | 0 | — |
| `test_launcher_concurrency` | 4 | 0 | 0 | 0 | 0 | 4 | 0.457 | 2 | `two_desktop_entries_restore_one_window` 需 Qt 或桌面模块。`foreign_owner_and_concurrent_gateway_starts` 需监听或连接端口。导入错误，其他方法均未进入 |
| `test_ledger_calendar` | 13 | 13 | 0 | 0 | 0 | 0 | 0.246 | 0 | — |
| `test_ledger_calendar_acceptance` | 5 | 4 | 0 | 0 | 0 | 1 | 0.238 | 0 | `real_http_ledger_snapshot_and_parameter_errors` 需监听或连接端口 |
| `test_ledger_route` | 12 | 10 | 0 | 0 | 2 | 0 | 2.63 | 0 | 需本地 handoff-ledger 0.4.0 |
| `test_legacy_gemini_stop` | 2 | 0 | 0 | 0 | 0 | 2 | — | — | 需 Qt 或桌面模块 |
| `test_mcp_center` | 6 | 3 | 0 | 1 | 1 | 1 | 1.038 | 1 | `http_discovery` 需监听或连接端口。Windows 限定 |
| `test_memory_flow` | 22 | 22 | 0 | 0 | 0 | 0 | 6.438 | 0 | — |
| `test_merge_conflict_cleanup` | 2 | 2 | 0 | 0 | 0 | 0 | 1.504 | 0 | — |
| `test_merge_pool` | 1 | 1 | 0 | 0 | 0 | 0 | 1.488 | 0 | — |
| `test_merge_receipt_recovery` | 14 | 13 | 0 | 0 | 0 | 1 | 22.717 | 0 | `receipt_restored_in_new_service_process` 需监听或连接端口 |
| `test_mixed_shells` | 1 | 0 | 0 | 0 | 0 | 1 | — | — | 需 Qt 或桌面模块 |
| `test_model_pool` | 9 | 9 | 0 | 0 | 0 | 0 | 0.338 | 0 | — |
| `test_model_pool_ui` | 10 | 0 | 0 | 0 | 0 | 10 | — | — | 需 Qt 或桌面模块 |
| `test_native_atlas` | 4 | 3 | 0 | 0 | 1 | 0 | 0.275 | 0 | Windows 限定 |
| `test_native_pipe_and_hooks` | 3 | 3 | 0 | 0 | 0 | 0 | 0.341 | 0 | — |
| `test_network_concurrency` | 10 | 0 | 0 | 0 | 0 | 10 | — | — | 需监听或连接端口 |
| `test_network_diagnostics` | 2 | 0 | 0 | 0 | 0 | 2 | — | — | 需监听或连接端口 |
| `test_offline_model` | 9 | 8 | 0 | 0 | 1 | 0 | 1.948 | 0 | Windows 限定 |
| `test_opencode_bridge` | 18 | 17 | 0 | 0 | 1 | 0 | 0.409 | 0 | 需原生 OpenCode |
| `test_owned_process_tree` | 3 | 0 | 0 | 0 | 3 | 0 | 0.849 | 0 | Windows 限定 |
| `test_p1_backlog_ui` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_pipeline_lifecycle` | 5 | 4 | 0 | 0 | 1 | 0 | 2.097 | 0 | Windows 限定 |
| `test_pool_concurrency` | 7 | 0 | 0 | 0 | 0 | 7 | — | — | 需监听或连接端口 |
| `test_project_brief` | 5 | 4 | 0 | 0 | 0 | 1 | 0.347 | 0 | `http_bound_project_and_utf8` 需监听或连接端口 |
| `test_project_cache` | 8 | 8 | 0 | 0 | 0 | 0 | 3.252 | 0 | — |
| `test_project_connector` | 17 | 15 | 0 | 2 | 0 | 0 | 4.112 | 1 | — |
| `test_project_isolation` | 7 | 7 | 0 | 0 | 0 | 0 | 2.613 | 0 | — |
| `test_project_memory_priority` | 6 | 6 | 0 | 0 | 0 | 0 | 1.121 | 0 | — |
| `test_project_onboarding` | 5 | 4 | 0 | 0 | 0 | 1 | 1.154 | 0 | `two_stdio_clients_reach_selected_desktop` 需监听或连接端口 |
| `test_quota_failover` | 17 | 17 | 0 | 0 | 0 | 0 | 0.701 | 0 | — |
| `test_quota_report` | 11 | 11 | 0 | 0 | 0 | 0 | 1.554 | 0 | — |
| `test_quota_timeline` | 4 | 4 | 0 | 0 | 0 | 0 | 0.145 | 0 | — |
| `test_rc_ledger` | 2 | 2 | 0 | 0 | 0 | 0 | 1.147 | 0 | — |
| `test_recovery_metering` | 8 | 6 | 2 | 0 | 0 | 0 | 4.567 | 1 | — |
| `test_recovery_pack` | 6 | 6 | 0 | 0 | 0 | 0 | 0.345 | 0 | — |
| `test_reference_search` | 6 | 6 | 0 | 0 | 0 | 0 | 0.641 | 0 | — |
| `test_remote_cancellation` | 5 | 5 | 0 | 0 | 0 | 0 | 6.033 | 0 | — |
| `test_report_hub` | 13 | 13 | 0 | 0 | 0 | 0 | 0.256 | 0 | — |
| `test_report_integration_independent` | 3 | 3 | 0 | 0 | 0 | 0 | 0.183 | 0 | — |
| `test_resource_bounds` | 4 | 4 | 0 | 0 | 0 | 0 | 2.663 | 0 | — |
| `test_resource_control` | 2 | 2 | 0 | 0 | 0 | 0 | 1.525 | 0 | — |
| `test_resource_state` | 7 | 7 | 0 | 0 | 0 | 0 | 0.11 | 0 | — |
| `test_reviewed_batch_evidence` | 6 | 6 | 0 | 0 | 0 | 0 | 3.945 | 0 | — |
| `test_roots_concurrency` | 3 | 0 | 3 | 0 | 0 | 0 | 20.49 | 1 | — |
| `test_run_ownership` | 8 | 8 | 0 | 0 | 0 | 0 | 9.729 | 0 | — |
| `test_scoped_file_read` | 4 | 0 | 0 | 0 | 4 | 0 | 0.254 | 0 | Windows 限定 |
| `test_scoped_google_relay` | 6 | 6 | 0 | 0 | 0 | 0 | 0.434 | 0 | — |
| `test_shared_memory` | 2 | 2 | 0 | 0 | 0 | 0 | 1.253 | 0 | — |
| `test_shell_alignment` | 14 | 0 | 0 | 0 | 0 | 14 | — | — | 需 Qt 或桌面模块 |
| `test_single_run` | 16 | 0 | 0 | 0 | 0 | 16 | — | — | 需 Qt 或桌面模块 |
| `test_skill_index` | 4 | 4 | 0 | 0 | 0 | 0 | 0.405 | 0 | — |
| `test_stage_audit_atomic` | 8 | 6 | 0 | 0 | 2 | 0 | 2.495 | 0 | Windows 限定 |
| `test_stage_context_archive` | 10 | 10 | 0 | 0 | 0 | 0 | 2.322 | 0 | — |
| `test_stage_context_concurrency` | 6 | 1 | 5 | 0 | 0 | 0 | 33.213 | 1 | — |
| `test_stage_context_recovery` | 6 | 0 | 6 | 0 | 0 | 0 | 2.997 | 1 | — |
| `test_stage_controller` | 9 | 9 | 0 | 0 | 0 | 0 | 0.442 | 0 | — |
| `test_stage_flow` | 6 | 6 | 0 | 0 | 0 | 0 | 4.794 | 0 | — |
| `test_stale_task_worktree` | 6 | 6 | 0 | 0 | 0 | 0 | 1.991 | 0 | — |
| `test_startup_lifetime` | 12 | 7 | 0 | 1 | 1 | 3 | 0.327 | 1 | `closed_workbuddy_does_not_spawn_helper`、`project_probes_are_serial_and_cancel_on_close`、`stop_suppresses_late_health_results` 需 Qt 或桌面模块。Windows 限定 |
| `test_strength_and_bridge` | 14 | 14 | 0 | 0 | 0 | 0 | 0.797 | 0 | — |
| `test_task_benefit` | 7 | 6 | 0 | 1 | 0 | 0 | 2.096 | 1 | — |
| `test_task_creation` | 9 | 5 | 0 | 0 | 0 | 4 | 0.407 | 0 | `http_create_retry_invalid_fields_and_cross_origin` 需监听或连接端口。`project_pinned_at_start_and_unknown_tokens_not_fake_zero`、`start_failure_and_timeout_record_failed_ledger_and_recover_task`、`cancel_records_interrupted_ledger_and_cancelled_task` 需 Qt 或桌面模块 |
| `test_task_dialogue` | 8 | 8 | 0 | 0 | 0 | 0 | 2.045 | 0 | — |
| `test_task_history` | 6 | 6 | 0 | 0 | 0 | 0 | 1.553 | 0 | — |
| `test_task_policy` | 6 | 4 | 0 | 0 | 2 | 0 | 1.898 | 0 | Windows 限定 |
| `test_token_periods` | 2 | 2 | 0 | 0 | 0 | 0 | 0.979 | 0 | — |
| `test_transcript_window` | 4 | 4 | 0 | 0 | 0 | 0 | 0.171 | 0 | — |
| `test_turn_views` | 2 | 2 | 0 | 0 | 0 | 0 | 1.207 | 0 | — |
| `test_usage_import` | 29 | 29 | 0 | 0 | 0 | 0 | 0.325 | 0 | — |
| `test_usage_pipeline_independent` | 3 | 3 | 0 | 0 | 0 | 0 | 0.472 | 0 | — |
| `test_usage_resources` | 5 | 5 | 0 | 0 | 0 | 0 | 0.448 | 0 | — |
| `test_v2_routes_integration` | 1 | 0 | 0 | 0 | 0 | 1 | — | — | 需监听或连接端口 |
| `test_v5_web_close` | 5 | 0 | 0 | 0 | 0 | 5 | — | — | 需 Qt 或桌面模块 |
| `test_v6_backend` | 57 | 51 | 0 | 0 | 2 | 4 | 27.351 | 0 | `real_terminal_stdout_stderr_cwd_and_process_tree_kill`、`http_run_controls_review_pool_and_terminal_contract` PowerShell 终端或进程树终止。`live_http_sse_and_clean_server_shutdown`、`server_initializes_without_console_streams` 需监听或连接端口。Windows 限定 |
| `test_warm_mcp` | 3 | 2 | 0 | 1 | 0 | 0 | 1.241 | 1 | — |
| `test_workbench_resources` | 8 | 6 | 0 | 0 | 2 | 0 | 0.183 | 0 | Windows 限定 |
| `test_workbench_ui_and_recovery` | 6 | 5 | 0 | 0 | 0 | 1 | 0.733 | 0 | `handoff_snapshot_and_ui_server_roundtrip` 需监听或连接端口 |
| `test_workbuddy_gateway` | 5 | 0 | 0 | 0 | 0 | 5 | 0.582 | 2 | `prebound_gateway_port_has_one_owner_and_can_be_reused`、`slow_stream_and_truncated_response`、`tools_and_stream` 需监听或连接端口。导入错误，其他方法均未进入 |
| `test_workbuddy_layout` | 7 | 7 | 0 | 0 | 0 | 0 | 0.575 | 0 | — |
| `test_workspace_hub` | 7 | 7 | 0 | 0 | 0 | 0 | 2.509 | 0 | — |
| `test_workspace_tree` | 3 | 2 | 0 | 0 | 0 | 1 | 0.294 | 0 | `git_diff_and_http_endpoints` 需监听或连接端口 |
| `test_worktree_and_desktop` | 6 | 4 | 0 | 0 | 2 | 0 | 1.097 | 0 | 无 PySide6 |
| **小计** | 1317 | 1078 | 18 | 14 | 45 | 162 | 294.454 | — | — |

### 应用/桌面程序

| 模块 | 总数 | 通过 | 失败 | 错误 | 跳过 | 未执行 | 秒 | 退出码 | 未执行与跳过原因 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `test_adaptive_standby` | 12 | 0 | 0 | 0 | 0 | 12 | — | — | 需 Qt 或桌面模块 |
| `test_deferred_desktop` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_hidden_graphics` | 5 | 0 | 0 | 0 | 0 | 5 | — | — | 需 Qt 或桌面模块 |
| `test_main_panel_loading` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_render_memory` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_renderer_standby` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_standby_drafts` | 4 | 0 | 0 | 0 | 0 | 4 | — | — | 需 Qt 或桌面模块 |
| `test_worker_exit_guard` | 1 | 0 | 0 | 0 | 0 | 1 | — | — | 需 Qt 或桌面模块 |
| **小计** | 38 | 0 | 0 | 0 | 0 | 38 | — | — | — |

### 应用/前端v6/tests

| 模块 | 总数 | 通过 | 失败 | 错误 | 跳过 | 未执行 | 秒 | 退出码 | 未执行与跳过原因 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `test_usage_tray_hidden` | 3 | 0 | 0 | 0 | 0 | 3 | — | — | 需 Qt 或桌面模块 |
| **小计** | 3 | 0 | 0 | 0 | 0 | 3 | — | — | — |
