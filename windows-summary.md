# 工作台 6.1.0-preview.3 Windows 验收

[候选提交](https://github.com/Klika-Wong/model-desk-workbench/commit/5dac785c4f85aecd1deba94bb1a0c1e5794f7501) 为 `5dac785c4f85aecd1deba94bb1a0c1e5794f7501`。测试使用临时项目与合成数据。没有访问个人会话、调用计费模型或执行 Mac 作业。

## 结果与计数

[初测](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52756088195)、[同环境复测](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52758075320)、[最终全量](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52762166311) 的 Python 结果如下。每个 test_*.py 单独开进程。每行单独统计，不跨版本累加。[分模块明细](windows-results.csv) 包含跳过、未执行、耗时秒数和退出码。

阶段 | 提交 | 模块 | 收集 | 通过 | 失败 | 错误 | 跳过
---|---|---:|---:|---:|---:|---:|---:
main | 298e80 | 204 | 1603 | 1481 | 30 | 37 | 55
initial | 44e893 | 204 | 1606 | 1483 | 31 | 37 | 55
temp-main | 298e80 | 25 | 242 | 226 | 6 | 7 | 3
temp-initial | 44e893 | 25 | 242 | 226 | 6 | 7 | 3
preview | 5dac785 | 204 | 1607 | 1555 | 0 | 0 | 52

最终版另有 39 个前端契约通过，合计收集 1,646 项，主回归 1,594 通过、52 跳过。对其中 3 项单独补验通过，去重后 1,597 项通过、49 项不适用。重复运行的套件、构建、专项脚本没有累加进通过数。

- [OpenCode 2.4.2 原生队列](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52762205783) 独立执行 test_opencode_bridge.py，18 项均通过，仅新增覆盖原先跳过的 1 项。无模型调用。
- 旧 Ledger 0.4.0 在隔离目录运行 test_ledger_route.RealLedgerRelayTests，2 项均通过，64.386 秒。临时目录只放旧版运行时和测试数据。
- 49 项平台限定用例分别在 test_folder_intake (11)、test_macos_v6 (13)、test_task_benefit (1)、test_recovery_metering (3)、test_workbench_resources (3)、test_storage_audit (8)、test_creative_marks (10)。涉及 POSIX 描述符、非 Windows 桌面票据与 Apple 系统接口。
- [额外界面回归](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52762183277) 共 40 次独立脚本调用，包括 Qt、房间、画布、休眠、退出及异步评审。verify_renderer_standby 通过 verify_idle_window --standby 调用。标准与诊断两种契约入口使用相同用例。
- 单独构建前端及检查 dist 无差异。Windows 本机核对 ZIP 内 1,060 个文件与 Git 对象一致。从已发布 preview.2 创建共享并归档，使用候选恢复，重启后读取及撤销，再回退确认授权仍失效。验证的是工作台授权状态。未执行全新电脑首次联网引导。
- [#51](https://github.com/Klika-Wong/model-desk-workbench/issues/51) 等待已有 AppContainer 试点工作树执行 verify_windows_project_scope、verify_scoped_file_approval。真实登录、网关模型调用、三端接力和第二位贡献者安装复验分别见 [#28](https://github.com/Klika-Wong/model-desk-workbench/issues/28)、[#29](https://github.com/Klika-Wong/model-desk-workbench/issues/29)、[#31](https://github.com/Klika-Wong/model-desk-workbench/issues/31) 至 [#33](https://github.com/Klika-Wong/model-desk-workbench/issues/33)。不计为通过。

## 复现与修复

1. 使用 [Windows 作业](https://github.com/Klika-Wong/model-desk-workbench/blob/b32a4c792ca8d56b5cba166444fc4627c25108dc/.github/workflows/windows-regression.yml) 所示的干净环境。Python 3.12 安装 .runtime/requirements.lock，Node 22 执行 npm ci、npm test、npm run build。使用同级目录的 [windows_suite.py](https://github.com/Klika-Wong/model-desk-workbench/blob/b32a4c792ca8d56b5cba166444fc4627c25108dc/windows_suite.py)，在候选根目录用虚拟环境运行 python ../windows_suite.py core-0 到 core-4，另跑 integration。需要将 RUNNER_TEMP 设为真实临时目录并使用离屏 Qt。失败或超时返回非零。
2. 默认 Windows 临时短路径引起路径校验差异。将 TEMP 与 TMP 指向规范化的 RUNNER_TEMP 后对两个版本相同的 25 个模块复测。4 个模块仍有相同的 6 失败、7 错误。逐个复现可以用 python -m unittest discover -v -s 应用/协作核心 -p test_network_concurrency.py，将文件名换成对应行即可。
3. test_gateway_boundaries 与 test_shell_alignment 需要真实 Qt 应用对象。test_network_concurrency 中无项目请求不应等待其他项目打开，旧修订写入应收到 409 后重试。test_pipeline_lifecycle 的直接 HTTP 请求不再为未用的 HTTPS 初始化消耗时限。另修正了部分回执影响最新交接排序、子进程就绪、GUI 异步控件及模拟数据。
4. [独立 UI 脚本](https://github.com/Klika-Wong/model-desk-workbench/blob/7bf01dac610c33c3efe09c30cab4e4cbbbabd15c/windows_ui.py) 在前端目录以 nodes 或 0 至 4 分组运行。Node 24 另装与 React 同版的 react-test-renderer，不改锁文件。会话保存使用 Windows Qt 插件。升级脚本在仓库根目录运行 python upgrade-preview.py 旧版.zip 新版.zip 5dac785c4f85aecd1deba94bb1a0c1e5794f7501，需要已安装依赖和可用 Git 对象。

## 独立步骤

下列 RESULT 行依次为入口、用例数、状态、秒数、退出码。VERIFY 脚本列出参数、退出码及秒数。

```text
RESULT 应用/协作核心/model_guide.py - - 0.0 0
RESULT 工具/接续验收/verify_stdio.py - - 7.8 0
RESULT 应用/协作核心/verify_resource_lifecycle.py - - 3.5 0
RESULT 应用/协作核心/verify_v6_workflow.py - - 14.7 0
# pass 39
# fail 0
VERIFY ['--expose-gc', 'tests/verify_canvas_history.mjs'] 0 0.2
VERIFY ['--test', 'tests/verify_d02_review_panel.mjs'] 0 1.4
VERIFY ['tests/creative-document.test.mjs'] 0 0.1
VERIFY ['tests/room-attention.test.mjs'] 0 0.1
VERIFY ['tests/room-bitmap.test.mjs'] 0 0.1
VERIFY ['tests/room-camera.test.mjs'] 0 0.1
VERIFY ['tests/room-cast.test.mjs'] 0 0.1
VERIFY ['tests/room-contact.test.mjs'] 0 0.1
VERIFY ['tests/room-exchange.test.mjs'] 0 0.1
VERIFY ['tests/room-layout.test.mjs'] 0 0.1
VERIFY ['tests/room-order.test.mjs'] 0 0.1
VERIFY ['tests/room-persona.test.mjs'] 0 0.1
VERIFY ['tests/room-sheets.test.mjs'] 0 0.1
VERIFY ['tests/shadow-evaluation.test.mjs'] 0 1.7
VERIFY ['tests/verify_background_activity.py', 'dist'] 0 10.5
VERIFY ['tests/verify_canvas_abrupt_exit.py', 'dist'] 0 15.0
VERIFY ['tests/verify_canvas_navigation.py', 'dist', 'leave'] 0 7.3
VERIFY ['tests/verify_canvas_navigation.py', 'dist', 'navigation'] 0 2.4
VERIFY ['tests/verify_canvas_navigation.py', 'dist', 'overlay'] 0 2.1
VERIFY ['tests/verify_canvas_navigation.py', 'dist', 'revision'] 0 8.2
VERIFY ['tests/verify_canvas_navigation.py', 'dist'] 0 9.5
VERIFY ['tests/verify_canvas_resources.py', 'dist'] 0 13.1
VERIFY ['tests/verify_desktop_memory.py', 'dist'] 0 103.9
VERIFY ['tests/verify_desktop_settings.py', 'dist'] 0 23.8
VERIFY ['tests/verify_dialogue_pages.py', 'dist'] 0 5.9
VERIFY ['tests/verify_harness_keys.py', 'dist'] 0 2.6
VERIFY ['tests/verify_idle_window.py', 'dist', '--smoke'] 0 4.6
VERIFY ['tests/verify_idle_window.py', 'dist', '--standby'] 0 39.8
VERIFY ['tests/verify_mission_reading.py', 'dist'] 0 12.4
VERIFY ['tests/verify_project_cycles.py', 'dist', '4'] 0 24.4
VERIFY ['tests/verify_project_navigation.py', 'dist'] 0 15.9
VERIFY ['tests/verify_renderer_heap.py', 'dist'] 0 25.9
VERIFY ['tests/verify_resource_panel.py', 'dist'] 0 14.2
VERIFY ['tests/verify_review_states.py', 'dist'] 0 6.0
VERIFY ['tests/verify_room_cache.py', 'dist'] 0 1.3
VERIFY ['tests/verify_room_meter.py', 'dist'] 0 0.5
VERIFY ['tests/verify_rooms_data.py', 'dist'] 0 0.3
VERIFY ['tests/verify_session_save.py', 'dist'] 0 21.0
VERIFY ['tests/verify_tray_permissions.py', 'dist'] 0 13.6
VERIFY ['tests/verify_usage_today.py', 'dist'] 0 7.1
```
