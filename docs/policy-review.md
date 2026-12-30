# 续聊费用与策略对照

先阅读 [任务核账与校准](task-costs.md)。所有计算仅使用指定项目的账本和操作者提供的证据，不自动发起模型请求。CLI 仅适用于有权管理本项目的操作者。请在隔离项目先验证，配置和回执留在本机。

## 继续还是切换

在任务收益页展开首次加载与追问缓存。只有工作台能识别新建或复用的 Codex 会话才分类。缓存未计量时显示未知，不算作未命中。不同币种不混算。

从发布目录打开 PowerShell。用真实项目路径和运行 ID 替换示例。以下命令返回任务更新时间、阶段 ID 和已具备的汇总。不会自动读取其他项目。

```powershell
$py = ".\.runtime\venv\Scripts\python.exe"
$project = "C:\Sandbox\demo"
$tool = ".\应用\协作核心\policy_review.py"
& $py $tool --project $project quote RUN_ID
```

准备当前项目的 pricing 和 shadow 配置，使用相同的已核实价格与调用范围。在 [派发配置](dispatch.md) 中增补 continuation。结构化示例见 [测试中的 example](../应用/协作核心/test_policy_runtime.py)。不要复制示例中的授权或校验值。

- run_id、updated_at、stage_id 锁定当前任务快照。任务变化后必须重新核对。
- current 和 alternative 均提供 generation_ms、cache_writes、reasoning，以及 handoff、tools、review 三项额外开销，每项形如 `{"cost":"0.03","ms":120}`。alternative 另含 host、model、effort，必须通过当前资源和能力筛选。不同方案的计费单位必须一致。
- 两个方案各自的 continuity 包含 task、rubric、evidence、blockers、approvals 五个 SHA256 摘要。请分别核实任务、验收、证据、阻塞及未确认操作再计算。缺少依据时不要声称已核验。
- prefix、reusable、new_input、output 为预计前缀、可复用前缀、新输入和输出 Token 数。切换方案的复用量固定为零。min_saving 为同币种十进制字符串，max_extra_ms 为允许增加的等待时间。
- 仅当用户已授权比较该切换、质量有依据、上下文可合法传递时，才将 switch_authorized、quality_ok、context_allowed 分别设为 true。锁定型号或不允许转移时保持原会话。

用 dispatch_control.py --configure 保存完整本机配置，回到该任务点击「重读估算」或重复 quote 命令。建议不会修改型号、切换会话或搬运原文。

## 实际账本对照

创建本机批次文件。仅选择已授权、同一任务类别、工具范围和币种的独立运行。不得用同一运行填充多组。批次结构如下。

- policy 取 recommendation、calibration、continuation、split 或 recovery。
- before 与 after 各含至少三个独立运行才能通过启用门槛。evaluation 是可选的独立试验组。budget 用十进制字符串指定试验费用上限。工具只读已有回执，预算不会创建新试验。
- 每条引用含 [历史校准](task-costs.md) 中的 run_id、kind、tools、version、currency。另填 simple 和 expensive 两个布尔值。controls 数组依次为任务、提示、验收标准和环境的四个 SHA256 摘要。两组须逐项匹配。工作台还会对照原始阶段指令与预期产物。
- 如有可核实的独立开销，overheads 可将本任务实际调用 ID 映射到 tool、split、handoff 或 reload。不得把其他任务、重试、返工或验收调用改记为开销。成本分项已包含在总成本内。没有单独标注时，对应分项只统计已有标记。
- targets 指定 max_mean_ms、min_quality、min_first_pass、min_hit_rate，可选 min_tasks，最少 3。示例仅用于观察，不代表推荐阈值。

```json
{"max_mean_ms":120000,"min_quality":0.95,"min_first_pass":0.8,"min_hit_rate":0.5,"min_tasks":5}
```

```powershell
$batch = "C:\Sandbox\comparison.json"
& $py $tool --project $project evaluate $batch | Set-Content -Encoding utf8 .\comparison-result.json
& $py $tool --project $project status
```

在任务收益页的离线预览中打开 comparison-result.json。未达标也可预览。每个已验收任务的成本包含失败尝试，分母仅含最终通过的任务。未通过任何任务时该值未知。实际账单或命中率不全时无法启用。

## 可撤回的操作者决定

只有操作者明确决定时才运行下面的命令。enable 将重新从本机账本计算。只有总费用与单位成功成本都下降，且样本、完整性、时延、质量、缓存和试验预算全部达标时才保存。任务收益页会在对应参与任务下显示通过的汇总。

```powershell
& $py $tool --project $project enable $batch
& $py $tool --project $project disable continuation
& $py $tool --project $project rollback continuation
```

每个策略保留上一份决定，rollback 恢复一次。对照批次可用 proposal 指定要采用的本地建议设置，分别对应 shadow、calibration 或 continuation。未提供时沿用已配置的规则。修改基础配置会使此前依赖该配置的覆盖失效。停用 split 会阻止可选分步，停用 recovery 会禁止额度自动转移。启用这两项仅恢复原有授权范围，不能绕过单次审批、预算或结果未知保护。仅关闭网页上的离线预览不会改变正式设置。
