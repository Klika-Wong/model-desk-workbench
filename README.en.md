[简体中文](README.md) · **English**

<p align="center"><img src="docs/readme/logo.png" width="76" height="76" alt="Model Desk Workbench icon"></p>

# Model Desk Workbench [![Tweet this](https://img.shields.io/badge/Tweet_this-111111?logo=x&logoColor=white)](https://twitter.com/intent/tweet?text=Pick%20a%20coding%20agent%2C%20review%20its%20diff%2C%20and%20track%20its%20usage%20in%20one%20Windows%20workspace%20with%20Model%20Desk%20Workbench.&url=https%3A%2F%2Fgithub.com%2FKlika-Wong%2Fmodel-desk-workbench)

**Use Codex, OpenCode, and other coding agents in one Windows workspace. Pick a model for a task, inspect the files it changed, then accept the result or send it back.**

[![Frontend build](https://github.com/Klika-Wong/model-desk-workbench/actions/workflows/frontend-build.yml/badge.svg?branch=main)](https://github.com/Klika-Wong/model-desk-workbench/actions/workflows/frontend-build.yml)
[![UI version](https://img.shields.io/github/package-json/v/Klika-Wong/model-desk-workbench?filename=%E5%BA%94%E7%94%A8%2F%E5%89%8D%E7%AB%AFv6%2Fpackage.json&label=UI)](应用/前端v6/package.json)
[![Windows 10/11 x64 ZIP](https://img.shields.io/badge/Windows_10%2F11_x64-Download_ZIP-176B55)](https://github.com/Klika-Wong/model-desk-workbench/archive/refs/heads/main.zip)
[![MIT License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

[Download for Windows](https://github.com/Klika-Wong/model-desk-workbench/archive/refs/heads/main.zip) · [Quick start](#quick-start) · [Agent handbook (Chinese)](应用/协作核心/模型手册.md)

![Open a project brief, inspect the submitted task, and review its README diff in the desktop UI.](docs/readme/walkthrough.gif)

*Ten seconds in the desktop UI, with sample project data. The Chinese labels below match the controls in the app.*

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

## What you can do

| When you want to… | Open |
| --- | --- |
| See which model ran a task and what it changed | **任务执行** (Tasks) shows the context, output, and file diff for each stage. You can send the result to another agent for independent review. |
| Hand a project to another agent without re-explaining its conventions | **项目记忆** (Project memory) shares confirmed decisions with MCP clients. Each client also has a private notes area. |
| Find a spike in token usage and see the calls behind it | **全局 → 模型用量与网关 → 全局用量地图** (Global usage map) drills down from date to hour and individual calls, including input, output, reasoning, cache reads, and duration. |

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
