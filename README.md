**简体中文** · [English](README.en.md)

[Windows 预览版跨客户端接续指南](docs/continuation.md) · 在工作台任务对话中选择接收端，可预览最新公开问答、暂停共享或撤销授权。

<p align="center"><img src="docs/readme/logo.png" width="76" height="76" alt="个人中台图标"></p>

# Model Desk Workbench · 个人中台 [![Tweet this](https://img.shields.io/badge/Tweet_this-111111?logo=x&logoColor=white)](https://twitter.com/intent/tweet?text=%E5%90%8C%E6%97%B6%E7%94%A8%20Codex%20%E5%92%8C%20OpenCode%20%E5%86%99%E4%BB%A3%E7%A0%81%E6%97%B6%EF%BC%8C%E6%88%91%E6%83%B3%E5%9C%A8%E4%B8%80%E4%B8%AA%E5%9C%B0%E6%96%B9%E7%9C%8B%E5%88%B0%E5%AE%83%E4%BB%AC%E6%94%B9%E4%BA%86%E4%BB%80%E4%B9%88%E3%80%82Model%20Desk%20Workbench%20%E6%8A%8A%E4%BB%BB%E5%8A%A1%E3%80%81Diff%E3%80%81%E9%A1%B9%E7%9B%AE%E8%AE%B0%E5%BF%86%E5%92%8C%20Token%20%E7%94%A8%E9%87%8F%E6%94%BE%E5%9C%A8%E5%90%8C%E4%B8%80%E4%B8%AA%20Windows%20%E5%B7%A5%E4%BD%9C%E5%8F%B0%E9%87%8C%E3%80%82&url=https%3A%2F%2Fgithub.com%2FKlika-Wong%2Fmodel-desk-workbench)

**在 Windows 上把一个项目交给多个 AI 协作。逐阶段验收代码，给接手的客户端共享项目决定，再从原生调用记录核对每项任务的用量。**

[![前端构建](https://github.com/Klika-Wong/model-desk-workbench/actions/workflows/frontend-build.yml/badge.svg?branch=main)](https://github.com/Klika-Wong/model-desk-workbench/actions/workflows/frontend-build.yml)
[![界面版本](https://img.shields.io/github/package-json/v/Klika-Wong/model-desk-workbench?filename=%E5%BA%94%E7%94%A8%2F%E5%89%8D%E7%AB%AFv6%2Fpackage.json&label=UI)](应用/前端v6/package.json)
[![Windows 10/11 x64 ZIP](https://img.shields.io/badge/Windows_10%2F11_x64-下载_ZIP-176B55)](https://github.com/Klika-Wong/model-desk-workbench/archive/refs/heads/main.zip)
[![MIT code license](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

[下载 Windows ZIP](https://github.com/Klika-Wong/model-desk-workbench/archive/refs/heads/main.zip) · [快速开始](#快速开始) · [AI 接入手册](应用/协作核心/模型手册.md)

![工作台演示：先读项目目标，再打开模型提交的任务，最后在变更审查中逐行核对 README](docs/readme/walkthrough.gif)

*约 10 秒，正式前端界面，使用示例任务和用量数据。*

## 项目房间

按 **Alt + 6** 或点击侧栏的「项目房间」。每个房间对应一个已挂载的工作目录。滚轮缩放，按 **0** 回到全景。点房间右侧的群聊可以核对进展、退回原因和成员。切换到「项目对话」会先核对并切换目标目录。

浏览、动作和群聊整理在本机运行，不调用模型。主动发送、派发、复核或授权后继续执行的任务可能消耗 Token。扩展实况默认关闭。下图是临时项目的桌面实测，人物状态是测试数据。

![四个临时项目中的读图、编写与复核，以及右侧群聊](docs/readme/project-rooms.png)

角色作者 ZipZipPipe，DeepSeek 原设上善。角色及相关截图仅限非商业使用，DeepSeek 素材按 CC BY-NC-SA 4.0 共享。请阅读[美术署名和许可](应用/前端v6/public/cabin/NOTICE.md)，代码许可不覆盖这些素材。

## 从提交到验收

模型完成一个阶段后，任务进入 `submitted`（交付待审）。在 **任务执行 → 变更审查** 打开 Diff，核对产物或复测后点击 **验收通过**，阶段才进入 `accepted`。如果复审后文件有改动，工作台会要求刷新并重新核对。所有前置阶段都通过后，下游阶段才解锁。启用 `auto_start` 时，工作台会启动就绪阶段。

从项目连接器派发文件任务时，可以明确列出允许交付的文件。工作台记录每个文件的相对路径、大小和 SHA-256，在验收时重新计算。哪怕文件名相同，内容发生变化也会被发现。[阶段验收实现](应用/协作核心/v6_runner.py) · [文件证据校验](应用/协作核心/evidence.py)

## 换一个 AI 接手同一项目

**项目记忆（ContextStudio）** 让多个客户端共用已确认的项目决定，同时按客户端分别保存工作笔记。导入 Markdown 或 MDC 先进入 **待确认**。需要跨项目复用时，可分享已生效的条目，再从目标项目选择导入。

新接手的客户端先调用 `workbench_project_brief` 读项目摘要，再用 `workbench_context_plan` 获取当前任务所需的资料，按版本读取。项目记忆保存在本机 `.workbench-memory/`。[记忆与上下文操作手册](应用/协作核心/模型手册.md)

## 看清用量，再估算协作收益

**模型用量与网关 → 用量与明细 → 用量地图**（Usage Atlas）把本机 CLI 和桌面端的原生记录按项目、日期和模型展开。可以追到单次调用，查看宿主提供的输入、输出、缓存和耗时。采集器会识别重复事件。WorkBuddy ACP 的调用记入任务台账，Antigravity 的原生事件可关联到对应任务。[原生历史采集](应用/协作核心/v6_collector.py) · [用量地图](应用/协作核心/usage_atlas.py)

**任务执行 → 任务收益估算** 使用任务调用台账和同模型、目标相近的历史会话计算基线。至少有三条可比的 Token 用量样本，并且任务已经结束且用量齐全时，才显示相对历史中位数的节省估算。样本不足仍可查看已有调用和用量。[收益估算方法](应用/协作核心/benefits/estimate.py)

## 快速开始

**Windows 10 或 11（64 位）**。下载上面的 ZIP，完整解压到可写目录，双击 **启动工作台.cmd**。首次启动需联网，启动器会准备 Python 3.12 和依赖。ZIP 已包含桌面界面。

习惯用 Git 的读者可以在 PowerShell 运行这三行。

```powershell
git clone https://github.com/Klika-Wong/model-desk-workbench.git
cd model-desk-workbench
.\启动工作台.cmd
```

1. 在左栏 **工作目录** 旁点文件夹加号，选择至少已有一次提交的 Git 仓库根目录。如果需要直接在普通文件夹工作，派发前关闭 **Worktree 分支隔离**，执行端会写入该目录。
2. 打开左栏底部的 **工作台设置 → 首次使用**，点击 **复制给我的 AI**，把接入指令交给已登录的本机客户端。重载客户端后，回到设置点击 **重新发现并检查接入回执**。
3. 进入 **任务执行**，选择已配置的宿主和型号。第一条任务可以写「为这个项目补充一条启动说明，只改 README」。提交后点开任务，在 **变更审查** 查看 Diff，选择 **验收通过** 或填写原因并 **退回重做**。要把最终改动合回原分支，在最后一个阶段验收前勾选 **合并并清理隔离 Worktree**。

复审后文件有改动时，先刷新变更再确认。若合并成功但清理受阻，解除锁定或关闭占用程序，再点 **重试清理**。

**管理本机凭据与历史。** 在 **模型用量与网关 → 网关与代理 → 客户端 API Key** 选择 Gemini CLI 或 Claude Code，再选择已有来源或手动绑定。手动密钥由 Windows 随当前用户加密。打开 **工作台设置 → 历史与缓存** 可以查看各任务的缓存读写，预览过期记录，并为当前项目设置仅手动清理、每三个月清理、自定义天数或永不清理。

## macOS 实验性启动

在 macOS 14 或更新版本上使用带 SQLite FTS5 的 Python 3.12 或 3.13。将项目放进可写目录，保留自带的前端。先用轻量安装在临时项目中检查回环服务、前端资源、认证和退出。此检查不启动 Qt 或模型。也会用真实 stdio 客户端检查工作台自带的 `personal-workbench` 连接器和项目绑定。

```sh
python3 -m venv .runtime/venv
.runtime/venv/bin/python -m pip install -c .runtime/requirements.lock mcp httpx starlette sse-starlette uvicorn psutil
./start-workbench.command --check
```

需要桌面窗口时再安装 Qt 和其他完整依赖。安装后可继续运行启动脚本。

```sh
.runtime/venv/bin/python -m pip install -r .runtime/requirements.lock
./start-workbench.command
```

**验证范围** 已在 Apple Silicon 上验证 V6 后端和内置前端文件加载。Qt 窗口、托盘与 Intel Mac 仍待实测。工作台会在项目目录创建本地数据。首次派发前请在网络设置中核对代理，默认本机端口为 7897。普通终端需单独安装 `pwsh`。Windows 桌面对话票据、自动登记 Claude Code、WorkBuddy 网关、Magpie、DPAPI 手动密钥、隔离 CMD 和 Windows Job 资源限额在 Mac 上不可用。请勿依赖这些功能执行需要隔离或强制限额的任务。

## 使用与开发文档

- [工作台功能与目录](应用/文档/工作台功能与目录.md)涵盖界面入口、项目 SQLite 数据位置和性能基准。
- [AI Agent 操作手册](应用/协作核心/模型手册.md)说明各客户端如何接入 MCP、共享记忆和交接任务。
- [V6 接口契约](应用/协作核心/v6_contract.md)供开发本地服务和桌面界面时查阅。

<details>
<summary>本机模型、记忆导入和网关设置</summary>

各执行端沿用本机的安装、登录和额度设置。可在「记忆来源」选择已有 Markdown 或 MDC，导入后到「项目记忆 → 待确认」复核。用「登记其他 AI」可添加程序或记忆目录。跨项目复用时，先分享有效条目，再从目标项目导入。

「全局 → 模型用量与网关 → 网关与网络代理」可为新派发的 CLI 任务选择系统代理、直连或本机 HTTP 代理。跟随系统时会合并环境变量和 Windows 手动代理的主机例外。需要直连的通配主机可在 `NO_PROXY` 逐项列出。

只有「指定本机 HTTP 代理」需要填写有效端口（1–65535）。切回系统代理或直连后可直接保存，原有本机代理端口会保留。

如需单独运行兼容 Anthropic Messages 的本机网关，先关闭桌面中已启用的网关并等端口释放，再双击 **启动模型网关.cmd**。它通过本机已配置的 WorkBuddy / Magpie 上游提供服务，按 Ctrl+C 关闭。接入后可分别核对端口连通、模型目录和实际推理结果。

</details>

<details>
<summary>从源码构建与验证</summary>

启动器优先使用本机 64 位 Python 3.12，也可下载便携运行时并校验 SHA-256。使用 Git 工作树功能需安装 Git。手动重建前端时需 Node.js 22 或更高版本。在仓库根目录运行以下命令。

```powershell
py -3.12 -m venv .runtime/venv
.runtime/venv/Scripts/python.exe -m pip install -r .runtime/requirements.lock
npm.cmd --prefix 应用/前端v6 ci
npm.cmd --prefix 应用/前端v6 run build
.\启动工作台.cmd
```

运行后端与前端测试。

```powershell
.runtime/venv/Scripts/python.exe -X utf8 -m unittest discover -s 应用/协作核心 -p test_v6_backend.py
npm.cmd --prefix 应用/前端v6 test
```

</details>

## 反馈与 Star History

欢迎在反馈里写下你使用的客户端、希望完成的任务，以及具体卡在哪一步。也可以从左栏底部的 **工作台设置 → 关于与反馈** 打开表单。

[报告 Bug](https://github.com/Klika-Wong/model-desk-workbench/issues/new?template=bug_report.yml) · [提出建议](https://github.com/Klika-Wong/model-desk-workbench/issues/new?template=feature_request.yml) · [查看已有反馈](https://github.com/Klika-Wong/model-desk-workbench/issues)

[![Model Desk Workbench 的 GitHub Star History](https://api.star-history.com/svg?repos=Klika-Wong/model-desk-workbench&type=Date)](https://www.star-history.com/#Klika-Wong/model-desk-workbench&Date)
