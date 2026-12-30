## Windows 预览版 6.1.0-preview.3

### 接续与恢复

- 在已授权的接收端说“继续〈晨间清单〉”或 `resume 晨间清单`，可按标题找回工作台任务对话。标题本身带有“继续”且匹配到多个任务时，会先请你选择。
- “哪些对话中断了”或 `list interrupted` 只列出授权有效、来源一致的中断记录。列表仅含工作区、标题和来源，不返回未完成的正文。已完成或仍在执行的记录不列入其中。
- 归档后停止共享，恢复时重新核对原绑定。工作台内的归档不会操作原生客户端的会话。
- 修复旧交接收到部分回执后可能排到更新交接前面的问题。缩短本机 WorkBuddy 网关在发送请求前的准备步骤。

### 安装与回退

适用于 Windows 10 / 11 x64。下载 `model-desk-workbench-v6.1.0-preview.3-windows.zip` 和 `SHA256SUMS.txt`，用 PowerShell 的 `Get-FileHash` 核对 SHA256。解压到新的可写目录，双击 `启动工作台.cmd`。首次启动需联网准备 Python 3.12 和依赖，前端已构建。请先用临时项目，保留旧目录和项目备份。配置与撤销见[接续指南](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.3/docs/continuation.md)。回退前先撤销共享、移除新接续服务并关闭本版。

### 验证范围

本版仅提供 Windows 预览包。离线测试使用临时项目、模拟执行器及真实的本机 stdio 子进程。全仓测试、跳过项与复现步骤见 [#30](https://github.com/Klika-Wong/model-desk-workbench/issues/30)。三端真实会话接续仍在 [#28](https://github.com/Klika-Wong/model-desk-workbench/issues/28) 招募验证。原生客户端归档、恢复和回溯的状态见 [#22](https://github.com/Klika-Wong/model-desk-workbench/issues/22) 至 [#26](https://github.com/Klika-Wong/model-desk-workbench/issues/26)。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.3/应用/前端v6/public/cabin/NOTICE.md)。
