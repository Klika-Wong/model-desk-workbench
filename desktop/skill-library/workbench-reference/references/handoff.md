# 接续协作任务

没有可靠项目上下文时，可用 workbench_connection 核对项目，按需用 workbench_project_brief 读摘要。项目不符时不要把别处的记录带进来。无任务 ID 时从 workbench_status 找到用户指的那一项。多个任务无法区分时只问任务名或 ID。

缺少任务说明时用 workbench_get 对齐目标、允许的文件和验收条件，用 workbench_task_handoff 只传 task_id 读取最近的 revision 和原交接。V6 的 run ID 与协作任务 ID 分开处理，不要猜测两者的对应关系。

已有交接覆盖的内容只保留仍有效的决定。缺证据时先用 workbench_context_plan 定位来源，确有必要再将返回的 source、source_sha256、brief_sha256 和 task_id 传给 workbench_context_read。遇到哈希变化重新规划。

交接写清当前目标、已确认决定、改动位置和可复查证据、仍在运行或结果未知的操作、接手第一步。区分已提交和已验收。列出未核对的原调用，避免重复派发。省略私有笔记、认证信息和对话全文。

用户只要摘要或草稿时直接返回文本。明确要求写回该任务时才将完整合并稿与刚读取的 revision、task_id 传给 workbench_task_handoff。并发冲突时重读，保留他人新增内容，成功后核对返回的新版本。交接不改变任务状态，不代替验收。
