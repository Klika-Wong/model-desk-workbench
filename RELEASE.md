## Windows 预览版 · 让另一端接上最新一轮

- 在 Codex、WorkBuddy、Antigravity 的工作台任务对话里展开「跨客户端接续」，选择接收端并预览最新公开问答。默认关闭，授权范围包含同一会话后续轮次。
- 只读 MCP 按任务和会话核验最新记录。出现重名时只展示候选，最新一轮未完成、受保护或来源有变时停下核对，避免接回旧答案。
- 可以归档接续、恢复共享和撤销共享。工作台保留原生客户端的会话与归档状态。原生回溯会再次核对单轮记录的归属，避免把其他任务的内容混入当前结果。

### 安装与回退

适用于 Windows 10 / 11 x64。下载 `model-desk-workbench-v6.1.0-preview.2-windows.zip`，核对 SHA256SUMS.txt，解压到新的可写目录，双击 `启动工作台.cmd`。首次启动需联网准备 Python 3.12 与依赖，前端已构建。先用临时项目，保留旧目录和项目备份。配置、测试和撤销见[接续指南](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.2/docs/continuation.md)。回退前先撤销共享、移除新接续服务并关闭预览版。

### 验证边界

本版本提供工作台任务记录的接续。安装接收端服务后才能调用只读工具。独立验证使用临时 V6 项目和 stdio 子进程，原生客户端实际接力仍在 [#28](https://github.com/Klika-Wong/model-desk-workbench/issues/28) 招募验证。工作台内归档不修改原生客户端。原生归档、恢复与公开问答回溯需要已授权的宿主适配器，见 [#23](https://github.com/Klika-Wong/model-desk-workbench/issues/23) 至 [#26](https://github.com/Klika-Wong/model-desk-workbench/issues/26)。本次只发布 Windows 包。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.2/应用/前端v6/public/cabin/NOTICE.md)。
