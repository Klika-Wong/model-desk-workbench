## Windows 预览版 6.1.0-preview.7

### 续聊成本与任务策略对照

- 任务收益页分别展示可核验的 Codex 首次加载与追问缓存。在指定项目提供候选和交接证据后，可在切换前比较继续与切换的费用、等待及复核开销。证据不足时保持原选择。
- 通过本机 CLI 对比两组已授权的实际任务回执。失败尝试计入成本，试验预算单列。达标后由操作者选择是否采用，可按策略关闭和回退。默认不自动切换、不创建额外模型会话。
- 改进桌面关窗回归测试，等待后台扫描释放临时数据库。
- 已包含 [preview.6 的任务核账、受信分步执行与历史校准](https://github.com/Klika-Wong/model-desk-workbench/releases/tag/v6.1.0-preview.6)。

[使用与回退](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.7/docs/policy-review.md) · [续聊对照 #9](https://github.com/Klika-Wong/model-desk-workbench/issues/9) · [实际策略 #11](https://github.com/Klika-Wong/model-desk-workbench/issues/11)。本轮使用隔离项目与合成回执，尚未实测供应商节省比例。

### 安装与回退

适用于 Windows 10 / 11 x64。下载 `model-desk-workbench-v6.1.0-preview.7-windows.zip` 和 `SHA256SUMS.txt`，用 PowerShell 的 `Get-FileHash` 核对 SHA256。解压到新的可写目录，双击 `启动工作台.cmd`。首次启动需联网准备 Python 3.12 和依赖，前端已构建。请先用临时项目，保留旧目录和项目备份。配置与撤销见[接续指南](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.7/docs/continuation.md)。回退前先撤销共享、移除新接续服务并关闭本版。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.7/应用/前端v6/public/cabin/NOTICE.md)。
