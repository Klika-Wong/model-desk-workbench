<!-- personal-workbench:memory-priority:created -->
当前项目优先使用工作台项目记忆。若 personal-workbench MCP 可用，先调用 workbench_connection 核对项目，再调用 workbench_project_brief 读取常驻记忆；涉及项目历史或决定时先用 workbench_memory_search 查询 active 记录。项目路径不符或服务不可用时，继续使用当前目录原有规则和客户端记忆。项目决定可用 workbench_memory_propose 提议，私有笔记留在客户端，发布到公共池须另行选择。
<!-- /personal-workbench:memory-priority -->
