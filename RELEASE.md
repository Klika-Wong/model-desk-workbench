## Windows 预览版 6.1.0-preview.5

### 单次任务和 V6 工作流

- 可按项目启用候选比较。报告显示实际选择、推荐及排除依据。推荐不额外调用模型，不改变路由。缺少价格、当前额度或能力证据时不作推荐。
- 可在每次派发前检查费用、时间和重试次数。账单不明时保留预留。取消、结果不明或存在副作用时停止自动转移。使用报告核对已完成调用、部分用量和下一步。
- 两项均默认关闭。[配置和验收](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.5/docs/dispatch.md)中说明了预留上界与适用范围。工作台限制新增派发，实际费用还需供应商限额。请在 [#6](https://github.com/Klika-Wong/model-desk-workbench/issues/6) 与 [#10](https://github.com/Klika-Wong/model-desk-workbench/issues/10) 协助核对真实账户与账单。
- 包含 [preview.4 的原生会话与归档修复](https://github.com/Klika-Wong/model-desk-workbench/releases/tag/v6.1.0-preview.4)。本版还修正了窗口关闭测试未等待后台扫描结束的问题。

### 安装与回退

适用于 Windows 10 / 11 x64。下载 `model-desk-workbench-v6.1.0-preview.5-windows.zip` 和 `SHA256SUMS.txt`，用 PowerShell 的 `Get-FileHash` 核对 SHA256。解压到新的可写目录，双击 `启动工作台.cmd`。首次启动需联网准备 Python 3.12 和依赖，前端已构建。请先用临时项目，保留旧目录和项目备份。配置与撤销见[接续指南](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.5/docs/continuation.md)。回退前先撤销共享、移除新接续服务并关闭本版。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.5/应用/前端v6/public/cabin/NOTICE.md)。
