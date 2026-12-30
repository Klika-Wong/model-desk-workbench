## Windows 预览版 · 看清一次任务的花费，核对每一步的交接

适用于 Windows 10 / 11 x64。建议先用临时项目体验，稳定使用请继续选择 [v6.0.0](https://github.com/Klika-Wong/model-desk-workbench/releases/tag/v6.0.0)。

### 这次可以试什么

- **成本账本**　记录价格版本，历史费用按当时的价格复算。同一调用从多个来源导入时去重。缺失的用量保留为未知，避免误报为零。支持离线导入 Handoff Ledger 的团队与用量回执。
- **选模建议**　增加旁路推荐能力，可比较实际选择和建议选择，记录价格、额度、工具与能力方面的筛选理由。保留用户明确指定的选择。当前只验证了推荐逻辑，尚未覆盖所有派发入口。
- **本地步骤**　可为授权的检索、差异、统计和测试步骤比较单步与拆分方案，计入交接开销。证据不足或拆分更慢时保留单步，有副作用且结果未知的步骤不自动重试。真实节费比例尚未验证。
- **接续与归档**　新增[中文只读接续演练](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.1/工具/接续验收/client_demo.md)，可用虚构任务查看唯一匹配、同名、无匹配和需核对的结果。原生客户端的分组、归档和恢复仍需实机核验。

### 下载与启动

1. 下载附件 [model-desk-workbench-v6.1.0-preview.1-windows.zip](https://github.com/Klika-Wong/model-desk-workbench/releases/download/v6.1.0-preview.1/model-desk-workbench-v6.1.0-preview.1-windows.zip)，完整解压到一个新的可写目录，保留旧版目录和项目备份。
2. 双击 `启动工作台.cmd`。首次启动需要联网准备 Python 3.12 和依赖。压缩包已带构建好的前端，无需自行运行 npm。
3. 先用临时项目检查任务、项目记忆和用量。原生执行端需要各自的安装、登录与权限。回退时关闭预览版，使用原目录与备份。

### 已验证和待验证

[Windows 干净环境](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52713785159) 通过后端 57 项、离屏桌面 38 项、托盘 3 项和前端契约 39 项。重新构建的前端与仓库文件一致。真实空白会话跨 Codex、WorkBuddy、Antigravity 的连续接力仍由 [#28](https://github.com/Klika-Wong/model-desk-workbench/issues/28) 跟踪。

本次附件面向 Windows。macOS 入口仍为实验功能，[启动与资源回收检查](https://github.com/Klika-Wong/model-desk-workbench/actions/runs/52714739081) 已通过，Finder、菜单栏与窗口行为[待真机验证](https://github.com/Klika-Wong/model-desk-workbench/issues/48)。全仓范围见 [#30](https://github.com/Klika-Wong/model-desk-workbench/issues/30)。

代码采用 MIT 许可。角色与截图限非商业使用，详见[美术署名和许可](https://github.com/Klika-Wong/model-desk-workbench/blob/v6.1.0-preview.1/应用/前端v6/public/cabin/NOTICE.md)。
