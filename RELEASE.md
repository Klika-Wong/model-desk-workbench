## Windows 预览版 6.1.0-preview.4

### 原生会话与归档核验

- 在桌面设置的历史与缓存中，按会话 ID 核验分组或回读公开问答。每次单独确认。同步分组需明确选择，默认不移动会话。
- 修正 Codex 索引缺少会话来源时无法回读的问题。用同一 ID 的元数据复核项目与会话归属。分组成员和桌面侧栏独立显示。回读归档会话必须显式勾选。
- WorkBuddy 分组任务与 Antigravity 两种来源支持分别核对已授权的 JSON 回执。未接入原生宿主时只展示导出快照。工作台不直接操作原生客户端归档。
- [使用步骤和回执格式](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.4/docs/continuation.md)。Codex 使用隔离 App Server 与本地模拟模型验证。原生侧栏、真实模型与另外两个客户端实际导出仍需 [#22](https://github.com/Klika-Wong/model-desk-workbench/issues/22) 至 [#26](https://github.com/Klika-Wong/model-desk-workbench/issues/26) 的环境验证。

### 安装与回退

适用于 Windows 10 / 11 x64。下载 `model-desk-workbench-v6.1.0-preview.4-windows.zip` 和 `SHA256SUMS.txt`，用 PowerShell 的 `Get-FileHash` 核对 SHA256。解压到新的可写目录，双击 `启动工作台.cmd`。首次启动需联网准备 Python 3.12 和依赖，前端已构建。请先用临时项目，保留旧目录和项目备份。配置与撤销见[接续指南](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.4/docs/continuation.md)。回退前先撤销共享、移除新接续服务并关闭本版。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.4/应用/前端v6/public/cabin/NOTICE.md)。
