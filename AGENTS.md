# 中台 Agent 入口

从仓库根目录运行 `python 应用/协作核心/model_guide.py` 查看操作目录，追加章节名读取对应步骤。首次连接读取 workbench_connection 返回的协作说明，或调用 workbench_handbook 阅读「协作交接」。首次接入按「客户端接入」「记忆分层」「上下文装配」的顺序阅读。客户端通过本地 MCP 服务绑定项目，项目文件和数据库的路径由服务解析。

中台部署目录、解释器和前端位置见 `.agents/workbench.json`。修改接口时同步更新模型手册和 V6 契约，并运行手册的 `--check`。交付记录注明实际调用的宿主、型号、项目和独立验收结果。


<!-- personal-workbench:project-connector -->
## 个人中台协作

通过 personal-workbench 的 workbench_connection 核对项目。调用 workbench_project_brief 读取摘要，有任务时用 workbench_context_plan 取上下文。项目决定写入共享记忆，客户端工作笔记使用私有分区。派给 Antigravity 时用 workbench_antigravity，在同一任务中沿用 topic、会话和明确选择的型号。等待桌面授权，在 state 中核对实际回复。
