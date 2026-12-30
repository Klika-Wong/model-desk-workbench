## Windows 预览版 6.1.0-preview.6

### 按任务核算费用和比较执行方案

- 任务收益页新增费用明细。显示实付、价表估算、订阅额度与本机资源，保留失败尝试和未知值。
- 受信 Python 宿主可将已授权的本地检查与单次模型任务组合。仅在方案证据完整、节省明确时采用，结果未知时停止。
- 旁路推荐支持用指定历史任务的最终验收记录做校准，留出时间段独立评估。不会自动切换模型或调用付费服务。

[配置和操作](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.6/docs/task-costs.md) · [核账 #5](https://github.com/Klika-Wong/model-desk-workbench/issues/5) · [分步执行 #7](https://github.com/Klika-Wong/model-desk-workbench/issues/7) · [历史校准 #8](https://github.com/Klika-Wong/model-desk-workbench/issues/8)。验证使用隔离项目和合成账单，实际节省仍需授权样本验证。

### 安装与回退

适用于 Windows 10 / 11 x64。下载 `model-desk-workbench-v6.1.0-preview.6-windows.zip` 和 `SHA256SUMS.txt`，用 PowerShell 的 `Get-FileHash` 核对 SHA256。解压到新的可写目录，双击 `启动工作台.cmd`。首次启动需联网准备 Python 3.12 和依赖，前端已构建。请先用临时项目，保留旧目录和项目备份。配置与撤销见[接续指南](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.6/docs/continuation.md)。回退前先撤销共享、移除新接续服务并关闭本版。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.6/应用/前端v6/public/cabin/NOTICE.md)。
