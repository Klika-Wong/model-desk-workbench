# 按项目启用候选比较和预算

两项均默认关闭。先在临时项目测试。单次执行和 V6 工作流读取当前系统用户在项目外保存的配置，工作流、项目文件和模型回复均不能授权修改配置。配置只影响后续派发，不能取消已经发出的请求。

## 启用与核对

在工作台发布目录使用 PowerShell，替换项目与配置路径。每次配置整体替换。传入只含 `{}` 的文件可关闭后续记录和限制，已记录的账目仍保留。

```powershell
$python = ".\.runtime\venv\Scripts\python.exe"
$project = "C:\Sandbox\demo"
& $python .\应用\协作核心\dispatch_control.py --project $project --configure C:\Sandbox\policy.json
& $python .\应用\协作核心\dispatch_control.py --project $project --report
```

预算示例，单位为美元与毫秒。费用使用十进制字符串。

```json
{"limits":{"currency":"USD","cost":"2.00","max_attempt_cost":"1.00","retries":1,"elapsed_ms":300000,"max_attempt_ms":60000}}
```

- 单次执行按协作任务 ID，V6 按运行 ID 汇总费用和从首次派发算起的耗时。按阶段分别计算执行与复审的额外尝试次数，额度转移也计数。上限为 0 时仅允许首次尝试。等待人工验收也消耗时间。
- 每次通过原门禁后，用 SQLite 事务检查剩余次数、时间及金额，先预留单次上界。连同已知费用及未结算预留超过总额时停止。仅凭同币种明确的 billed 账单释放差额。未知、币种不符或进程中断均保留预留。令牌用量只作观测。
- 这是新增派发的限制。请按供应方真实上限设定单次预留，并在服务端独立限制单次花费及超时。工作台不会中断正在进行的请求，也无法限制服务商内部重试、超额计费或其他客户端消费。
- 结果未知、取消、可能产生副作用时先核对原生回执与已有产物，禁止自动重发。可在 V6 恢复中核对并提交现有产物。认证失败检查权限，工具失败先修复工具，明确额度耗尽且开启转移才走已授权候选。确认能力不足后由用户决定是否重新选择，不自动升档。
- 报告显示最近 100 条，按 task 与 step 对照。before 显示调用前已知费用 spent、未结算预留 held、已完成调用数和耗时。next_check 给出停止原因或需核对事项。不会记录提示词、原文、账户或原始错误。配置与账目位于用户目录的 .model-desk-workbench/dispatch 下，勿提交或共享配置。请仅使用账户别名。

## 只比较，不切换

在配置顶层提供 shadow 对象，可单独使用或和 limits 同时使用。当前模型池提供启用条目、原生型号、能力、支持强度、额度状态与账户别名。按本次任务准备已授权的快照，使用结束后关闭或更新。单个项目同一时间使用同一份任务分类。混合任务请分开操作。

| 字段 | 内容 |
| --- | --- |
| as_of、expires | 带时区的 ISO 时间，过期或未来快照不推荐 |
| task、review | kind、tools、permissions、input_tokens、output_tokens、currency。复审单独配置 critical_review |
| checks | 每个候选 ID 和强度一项，含 id、effort、identity、allow、permissions、latency_ms 与 sample。sample 对应 ResourceSample，额度与身份均须核实 |
| prices | Price 的版本化价格列表，未知价格不推荐 |
| observations | 含账户别名、型号、执行端、强度与版本的独立验收数据 |

完整合成输入见 [fixture](../应用/协作核心/test_dispatch_control.py) 和 [snapshot](../应用/协作核心/test_shadow_router.py)。仅在临时项目运行以下命令核验，不需要模型账户。

```powershell
& $python -m unittest discover -s .\应用\协作核心 -p test_dispatch_control.py -v
```

对照实际 actual、建议 shadow.recommended 及每个候选的 reason。未启用转移时固定宿主、型号与强度。允许转移时仍保留指定强度，推荐不触发执行。证据不足时记录原因，不能据此认为真实额度充足。独立验收请核对真实调用数、账单及原生回执，仅提交脱敏汇总。
