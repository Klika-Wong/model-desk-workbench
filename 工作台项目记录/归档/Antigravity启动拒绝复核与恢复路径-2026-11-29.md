# Antigravity 启动拒绝：复核与恢复路径

日期：2026-11-29（Asia/Singapore）。回应用户对blocked by policy的恢复要求；未重复执行被拒绝的应用启动命令。

## 结论

可以确认之前的启动命令在工具执行前被策略拒绝。返回只含blocked by policy，没有具体规则ID或完整审核原因；不能据此断言是Windows管理员权限、HTTP_PROXY赋值、Start-Process、地区限制或某个特定审核器导致。之前泛称“自动审批拒绝”应按此证据范围理解。

当前会话明确不提供交互升级审批，不能由模型更改该会话的有效权限，也不能把被拒动作改写成另一种命令、委托其他模型或换UI工具继续执行。没有关闭防护、写allow规则、改全局权限、改代理节点、重装软件或重新登录。

## 本轮实测

| 检查 | 结果 | 证明范围 |
| --- | --- | --- |
| 原生应用运行状态 | Antigravity isRunning=false，无窗口 | 当前仍未启动；不证明配置加载失败 |
| 用户级MCP配置 | 380字节，personal-workbench存在，与项目配置完全一致；空文件备份存在 | 已保存配置正确；不证明App已发现 |
| 配置SHA-256 | c04abaf894269f46350dd0796ce2d6ecb6dea41e98054e8b954723c697ef70e4 | 与上次修复一致 |
| 本地default.rules | 3项allow，0项forbidden，无Antigravity/Start-Process/HTTP_PROXY相关规则 | 该文件未找到直接禁止项；不排除宿主/受管/其他策略层 |
| 原桌面快捷方式 | 存在，仍指向现有临时代理启动脚本 | 未更改入口或重新创建启动脚本 |
| 原本地代理 | 127.0.0.1:7897收到Google OAuth主机HTTP响应 | 代理链路可达；不证明登录、账户地区、额度或模型可用 |
| 官方MCP客户端 | 全部7工具可发现；workbench_status项目匹配本C盘目录 | 本项目stdio连接器可用；不证明桌面App接通 |

MCP检查仅启动本项目stdio服务，并只调用状态读取。未启动Antigravity，没有模型调用、任务派发、任务状态变化或新增调用台账。证据文件：执行批次-2026-11-28/native-recovery-preflight-2026-11-29.json。

## 正常恢复路径

最小人工步骤是用户本人使用原有桌面Antigravity快捷方式，按原启动器提示选择现有Clash端口（默认7897）；无需另建脚本或以管理员身份运行。此项必须由用户本人操作，代理不能代点快捷方式或把原被拒启动动作换一种写法重试。若原代理、出口地区或账户条件改变，应先按原要求重新核对，不能沿用旧检查冒充当前结果。

启动后，代理可继续原生界面检查：Customizations → Installed → MCP Servers，查看personal-workbench是否出现，必要时使用其正常Restart入口，再确认7个工具。原生会话首次调用workbench_status必须返回C盘个人中台，再做限定任务的claim/context_plan/context_read/submit，最终由主脑独立验收。若出现登录、验证码或安全拦截，遵守对应人工步骤，不代替用户绕过。

如果要恢复代理自动启动，需要宿主提供正式审批入口或由权限管理员处理具体拒绝；当前可用工具没有此能力。公开审批文档只能解释正常机制，不能替代本次动作的实际授权或证明当前宿主支持某个设置入口。不能为了本项目直接关闭所有审批或安全保护。

## 对项目进度的影响

此阻塞只限制原生App启动与新增工具原生验收，不阻塞本地工作台、stdio连接器、WorkBuddy及其他已验证入口的独立工作。正式工作台仍以18771为已记录入口，当前在线状态需读实际接口。约60%仍仅协作核心阶段估算，不因预检通过上调。

依据：[Codex审批与安全](https://learn.chatgpt.com/docs/agent-approvals-security)、[命令规则](https://learn.chatgpt.com/docs/agent-configuration/rules)。本地配置的默认值与当前会话的有效权限分开判断；未修改任何审批配置。
