# 中台 Agent 入口

从仓库根目录运行 `python 应用/协作核心/model_guide.py` 查看操作目录，追加章节名读取对应步骤。首次连接读取 workbench_connection 返回的协作说明，或调用 workbench_handbook 阅读「协作交接」。首次接入按「客户端接入」「记忆分层」「上下文装配」的顺序阅读。客户端通过本地 MCP 服务绑定项目，项目文件和数据库的路径由服务解析。

先查当前宿主可用的型号和强度。用户指定哪项就用哪项；指定项不可用时说明并请用户选择。其余按任务难度选够用的最低成本档，简单测试优先轻量型号和低强度。 独立强度只在宿主支持时设置，详见模型手册「选型与提示词」。

中台部署目录、解释器和前端位置见 `.agents/workbench.json`。修改接口时同步更新模型手册和 V6 契约，并运行手册的 `--check`。交付记录注明实际调用的宿主、型号、项目和独立验收结果。


<!-- personal-workbench:project-connector -->
## 个人中台协作

通过 personal-workbench 的 workbench_connection 核对项目。调用 workbench_project_brief 读取摘要，有任务时用 workbench_context_plan 取上下文。项目决定写入共享记忆，客户端工作笔记使用私有分区。派给 Antigravity 时用 workbench_antigravity，在同一任务中沿用 topic、会话和明确选择的型号。等待桌面授权，在 state 中核对实际回复。

按需读资料前，先核对当前项目和本会话可调用的工具。能稳定选源、核对版本时可自主取段；容易漏条件时用指定引用逐段摘录。仅能接收文本的客户端用授权摘录。操作示例见 `.workbench/项目导航.md` 的「按能力取证」。


<!-- personal-workbench:memory-priority:appended -->
当前项目优先使用工作台项目记忆。若 personal-workbench MCP 可用，先调用 workbench_connection 核对项目，再调用 workbench_project_brief 读取常驻记忆；涉及项目历史或决定时先用 workbench_memory_search 查询 active 记录。项目路径不符或服务不可用时，继续使用当前目录原有规则和客户端记忆。项目决定可用 workbench_memory_propose 提议，私有笔记留在客户端，发布到公共池须另行选择。
<!-- /personal-workbench:memory-priority -->
