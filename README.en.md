[简体中文](README.md) · **English**

<p align="center"><img src="docs/readme/logo.png" width="76" height="76" alt="Model Desk Workbench icon"></p>

# Model Desk Workbench [![Tweet this](https://img.shields.io/badge/Tweet_this-111111?logo=x&logoColor=white)](https://twitter.com/intent/tweet?text=Pick%20a%20coding%20agent%2C%20review%20its%20diff%2C%20and%20track%20its%20usage%20in%20one%20Windows%20workspace%20with%20Model%20Desk%20Workbench.&url=https%3A%2F%2Fgithub.com%2FKlika-Wong%2Fmodel-desk-workbench)

**Bring several coding agents into one Windows project. Review each stage before the next agent starts, share confirmed decisions across clients, and trace a task’s token usage back to native calls.**

[![Frontend build](https://github.com/Klika-Wong/model-desk-workbench/actions/workflows/frontend-build.yml/badge.svg?branch=main)](https://github.com/Klika-Wong/model-desk-workbench/actions/workflows/frontend-build.yml)
[![UI version](https://img.shields.io/github/package-json/v/Klika-Wong/model-desk-workbench?filename=%E5%BA%94%E7%94%A8%2F%E5%89%8D%E7%AB%AFv6%2Fpackage.json&label=UI)](应用/前端v6/package.json)
[![Windows 10/11 x64 ZIP](https://img.shields.io/badge/Windows_10%2F11_x64-Download_ZIP-176B55)](https://github.com/Klika-Wong/model-desk-workbench/archive/refs/heads/main.zip)
[![MIT code license](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

[Download for Windows](https://github.com/Klika-Wong/model-desk-workbench/archive/refs/heads/main.zip) · [Quick start](#quick-start) · [Agent handbook (Chinese)](应用/协作核心/模型手册.md)

![Open a project brief, inspect the submitted task, and review its README diff in the desktop UI.](docs/readme/walkthrough.gif)

*Ten seconds in the desktop UI, with sample project data. The Chinese labels below match the controls in the app.*

## Project rooms

Press **Alt + 6** to see one room per mounted project folder. Zoom with the wheel and press **0** for the overview. Choose a room to review its activity, returns and team. Opening a project conversation first switches to the selected directory. Room activity, animation and the timeline are local. Sending messages, dispatching work and resuming approved tasks can consume tokens. Reading additional local client logs is opt-in.

![Desktop test with four temporary projects and simulated agent states](docs/readme/project-rooms.png)

Artwork by ZipZipPipe, with the DeepSeek character based on 上善's design. Character art and associated screenshots are for non-commercial use only. DeepSeek assets are shared under CC BY-NC-SA 4.0. See the [art credits and terms](应用/前端v6/public/cabin/NOTICE.md) for exclusions from the MIT code license.

## Review a delivery before releasing the next stage

When an agent finishes a stage, its delivery becomes `submitted`. Open **任务执行 → 变更审查** (Tasks → Review changes), inspect the diff or reproduce the result, then accept the stage to mark it `accepted`. If files change after review, the workbench asks you to refresh the diff. A dependent stage unlocks once all prerequisites have been accepted. With `auto_start` enabled, the workbench starts ready stages.

For a file task dispatched through the project connector, you can list the files the agent may submit. The workbench records each file’s relative path, size and SHA-256 digest and checks them again at acceptance, so it can detect content changes even when the filename stays the same. [Stage review](应用/协作核心/v6_runner.py) · [File evidence checks](应用/协作核心/evidence.py)

## Hand a project to another agent

**项目记忆** (Project memory, or ContextStudio) shares confirmed project decisions across clients and gives each client its own working notes. Imported Markdown and MDC entries go to **待确认** (Pending review). To reuse a confirmed entry across projects, share it and select it for import from the destination project.

An agent taking over can read the project brief with `workbench_project_brief`, ask `workbench_context_plan` which sources its task needs, then fetch the specified versions. Project memory lives locally in `.workbench-memory/`. [Memory and context handbook (Chinese)](应用/协作核心/模型手册.md)

## Trace usage and estimate the benefit of collaboration

**模型用量与网关 → 用量与明细 → 用量地图** (Usage Atlas) groups native CLI and desktop records by project, date and model. Drill down to a call to inspect the input, output, cache and timing data its host reported. The collector recognizes repeated events. WorkBuddy ACP conversations and attributable Antigravity calls can be traced back to their workbench tasks. [Native history collector](应用/协作核心/v6_collector.py) · [Usage Atlas](应用/协作核心/usage_atlas.py)

The **任务收益估算** (Task benefit estimate) view compares a task’s call ledger with earlier sessions that used the same model on similar work. For a finished task with complete usage and at least three comparable token measurements, it estimates savings against the historical median. With fewer samples you can still inspect the calls and recorded usage. [Estimation method](应用/协作核心/benefits/estimate.py)

## Quick start

On **64-bit Windows 10 or 11**, download the ZIP, extract it to a writable folder, and double-click **启动工作台.cmd**. The first launch needs internet access to prepare Python 3.12 and its dependencies. The ZIP includes the built desktop interface.

If you use Git, run these three commands in PowerShell.

```powershell
git clone https://github.com/Klika-Wong/model-desk-workbench.git
cd model-desk-workbench
.\启动工作台.cmd
```

1. Click the folder-plus icon next to **工作目录** (working directories). Select the root of a Git repository with at least one commit. To work directly in an ordinary folder, turn off **Worktree 分支隔离** (worktree isolation) before dispatching. The agent will write to that folder.
2. Open **设置 → 首次使用** (Settings → First use). Choose **复制给我的 AI** and give the setup instructions to a local AI client you have signed in to. Reload that client, then click **重新发现并检查接入回执** to verify the connection.
3. Under **任务执行** (Tasks), choose a configured host and model. Try “Add one startup instruction to the README. Change only that file.” When the agent submits, open **变更审查** (Review changes). Click **验收通过** to accept, or enter a reason and choose **退回重做** to request changes. To bring the final edits back to the original branch, select **合并并清理隔离 Worktree** before accepting the last stage.

If the files change after review, refresh the diff and check the new version before accepting. If Git merges successfully but cannot remove the worktree, release the lock or close the program using it, then choose **重试清理** (Retry cleanup).

**Manage local credentials and history.** In **Usage & gateways → Gateways & proxies → Client API keys**, select Gemini CLI or Claude Code and bind an existing source or enter a key. Windows encrypts manually entered keys for the current user. Under **Workbench settings → History and cache**, inspect per-task cache reads and writes, preview expired records, and choose manual cleanup, quarterly cleanup, a custom interval in days, or indefinite retention for the project.

## Experimental macOS startup

Use a writable checkout on macOS 14 or later with Python 3.12 or 3.13 and SQLite FTS5. To test the local V6 service and bundled web assets without Qt or a model account, run the first three commands. The last two install the full desktop dependencies and launch the window.

```sh
python3 -m venv .runtime/venv
.runtime/venv/bin/python -m pip install -c .runtime/requirements.lock mcp httpx starlette sse-starlette uvicorn psutil
./start-workbench.command --check
.runtime/venv/bin/python -m pip install -r .runtime/requirements.lock
./start-workbench.command
```

The backend smoke test ran on Apple Silicon. It also verifies the bundled `personal-workbench` connector over stdio in a temporary directory. Qt window behavior, the tray and Intel Macs still need verification. The app creates local project data. Review the proxy settings before dispatching a task. The default local port is 7897. Ordinary terminal sessions require `pwsh`. Windows desktop chat discovery, automatic Claude Code registration, WorkBuddy gateway, Magpie, manual DPAPI secrets, isolated CMD and Windows Job limits are unavailable. Avoid workloads requiring those isolation or resource guarantees.

## Documentation

- [Feature and directory guide (Chinese)](应用/文档/工作台功能与目录.md) covers UI entry points, project SQLite storage, and performance benchmarks.
- [Agent handbook (Chinese)](应用/协作核心/模型手册.md) explains MCP setup, shared memory, and task handoffs.
- [V6 API contract (Chinese)](应用/协作核心/v6_contract.md) documents the interface between the desktop UI and local services.

<details>
<summary>Local clients, memory import, and the gateway</summary>

Each client uses its own installation, sign-in, and quota. Under **记忆来源** (Memory sources), select Markdown or MDC files to import, then review them under **项目记忆 → 待确认**. Use **登记其他 AI** to register a client or memory directory. To reuse an entry in another project, share it first, then import it from the destination project.

Under **全局 → 模型用量与网关 → 网关与网络代理**, choose the system proxy, a direct connection, or a local HTTP proxy for newly dispatched CLI tasks. System mode combines environment and Windows proxy exceptions. List individual hosts in `NO_PROXY` when a wildcard exception needs a direct route.

Only the local HTTP proxy mode requires a port between 1 and 65535. Saving system or direct mode preserves the previously saved local port.

To run the Anthropic Messages-compatible local gateway separately, stop the desktop gateway, wait for its port to be released, and double-click **启动模型网关.cmd**. It uses the configured WorkBuddy or Magpie upstream. Press Ctrl+C to stop it. Check port connectivity, model discovery, and an actual inference call separately.

</details>

<details>
<summary>Build from source and run the tests</summary>

The launcher looks for a local 64-bit Python 3.12 installation and can download a portable runtime and verify its SHA-256 checksum. Install Git for isolated worktrees. To rebuild the frontend, install Node.js 22 or later and run the following from the repository root.

```powershell
py -3.12 -m venv .runtime/venv
.runtime/venv/Scripts/python.exe -m pip install -r .runtime/requirements.lock
npm.cmd --prefix 应用/前端v6 ci
npm.cmd --prefix 应用/前端v6 run build
.\启动工作台.cmd
```

Run the backend and frontend tests from the same directory.

```powershell
.runtime/venv/Scripts/python.exe -X utf8 -m unittest discover -s 应用/协作核心 -p test_v6_backend.py
npm.cmd --prefix 应用/前端v6 test
```

</details>

## Feedback and Star History

Include the client you used, the task you tried, and the step where you got stuck. You can also open the feedback form from **设置 → 关于与反馈** (Settings → About and feedback).

[Report a bug](https://github.com/Klika-Wong/model-desk-workbench/issues/new?template=bug_report.yml) · [Suggest a change](https://github.com/Klika-Wong/model-desk-workbench/issues/new?template=feature_request.yml) · [Browse issues](https://github.com/Klika-Wong/model-desk-workbench/issues)

[![GitHub Star History for Model Desk Workbench](https://api.star-history.com/svg?repos=Klika-Wong/model-desk-workbench&type=Date)](https://www.star-history.com/#Klika-Wong/model-desk-workbench&Date)
