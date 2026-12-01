# Antigravity 专用连接器实施记录

用户确认继续实现专用连接器，以减少桌面交互和复制整段上下文。本批保留旧版入口，新代码位于当前 C盘个人中台项目，未同步覆盖 E盘旧版。

## 已完成

1. 核对本机 Antigravity 2.36.0；当前 PATH 未发现 agy/antigravity 命令。未读取登录凭据。
2. 核对官方 MCP、SDK、Remote Control 文档。SDK 的程序化 Agent 不能当成已验证的桌面对话读写接口；Remote Control 是官方远程交互能力，未发现所读文档提供可直接复用的桌面聊天 REST API。
3. 新增 `协作核心/project_connector.py`：复用已安装官方 MCP Python SDK 1.30.0，stdio四工具 status/get/claim/submit。项目/任务/状态/证据逻辑由本项目实现。没有启用网络服务或额外模型计费。
4. 控制器 enqueue/review 与 MCP 工具分开；领取和提交用 SQLite 条件更新，文件基线陈旧拒绝领取，提交后文件变化拒绝验收。提交停在 review。
5. 新增 `.agents/mcp_config.json`，命令和项目均使用绝对路径。工作区配置文件已准备，尚未验证现有原生 App 对该配置的加载。
6. 新增 `.gitignore` 仅排除本次连接器运行数据库。未改全局 MCP、原有账户/批准策略或 `.model-desk`。

## 协作与独立复审

WorkBuddy / deepseek-v4.1-flash 任务 `20261128-185706-1c9365` 负责生成独立定向测试。Codex 负责接口边界、实现、复审和真实协议检查。调度结果把主脑并发编辑的实现文件也列入 changed_files，这个清单不能单独证明修改者身份。

初次测试15项：13通过、1报错、1默认未启用的MCP测试跳过。报错源于不存在目录抛出系统异常，与统一的ConnectorError接口不一致。主脑修复并关闭每次SQLite连接，显式启用MCP测试后15项全部通过。主脑额外编写并运行3项独立验收，全部通过：官方客户端真实领取/提交/独立验收闭环、跨项目数据库拒绝、硬链接数据库拒绝。总计18项无跳过通过；没有借此声称真实 Antigravity App 已调用成功。

## 真实限制和下一阶段

- MCP是 Antigravity 调用本项目工具，不是本项目向空闲桌面对话强行写入提示。配置准备、协议通过、App加载、真实模型调用、自动唤醒需分别验收。
- 未验证 App 注册/重载、空闲对话唤醒、自动新建对话、模型选择器操作。保留原先手动切换入口。未额外启动远程控制隧道。
- 领取标识和worker声明不是安全身份认证；文件范围不是OS沙箱。本批不宣称多模型可隔离运行。
- 当前仅支持已存在的显式证据文件；中断任务保持running，不自动重派。未实现恢复、取消和完整任务列表UI接入。
- 当前新界面在 `工作台新界面/`，此批尚未把任务连接器接入页面。

官方来源：
- https://antigravity.google/docs/mcp/
- https://antigravity.google/docs/sdk/overview
- https://antigravity.google/docs/remote-control
- https://github.com/modelcontextprotocol/python-sdk
- https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
