# 任务费用、分步执行与历史校准

## 费用

在任务收益估算中展开「任务费用」。实付、估算、积分和本机资源分别按单位汇总。没有回执时显示未知。失败尝试保留，估算不抵扣实付。覆盖范围仅包括工作台登记的调用。

按 [派发配置](dispatch.md) 在操作者的项目外策略文件中加入 pricing。示例是虚构的每千 Token 单价。请使用已核验的实际费率，替换全部占位值。保留已有 limits 与 shadow，配置操作会整体替换。

```json
{"pricing":{"prices":[{"host":"demo","native_model_id":"sample","billing_plan":"example","effective_from":"2026-01-01T00:00:00Z","currency":"USD","unit":1000,"source":"example","verified_at":"2026-01-01T00:00:00Z","input_tokens":"1","output_tokens":"2","cache_read_tokens":"0.1","cache_in_input":true}]}}
```

每个宿主和型号只能匹配一个计费方案，同一方案可提供多个生效日期。可另列 cache_write_tokens 与 reasoning_tokens，推理已计入输出时设 reasoning_in_output 为 true。价表会随调用固定，后续配置不会重定价。缺量、缺价、互相冲突的计价方案不推算。供应商实付只取明确的 charges 回执。

## 受信宿主调用单次任务

在已有协作任务、明确指定的模型和批准的本地程序上使用 single_run.run_single 的 local_plan 参数。仅供受信 Python 调用方传递，模型和项目文件不能注册程序。示例见 [入口测试](../应用/协作核心/test_cost_runtime.py)。

```python
from local_plan import LocalPlan
from single_run import run_single
# search 和 edit 是 executor_bridge.Step，edit 的 depends_on 包含 search.step_id。
approved = {(project.resolve(), task_id, search): approved_search}
plan = LocalPlan((search, edit), single_measurement, split_measurement, approved)
result = run_single(project, task_id=task_id, host=host, model=model,
                    prompt=instruction, local_plan=plan, allow_failover=False)
```

本地程序须预先绑定精确项目、任务和步骤，自行在授权文件内完成检查。每个程序返回 ok 与 evidence，只有验证通过才返回成功。证据正文不会转发。模型只收到原始指令、已通过的步骤类型及摘要值。不会从文本拼接命令。任务先保留执行记录，未知结果禁止重放，最终仍需人工验收。

两种方案须提供同一任务范围和计费单位的独立数据，字段见 test_local_steps.py 的 BASE、HYBRID。仅在扣除交接后净节省为正且总延迟不增加时拆分。简单任务应传 simple=True。报告中的 handoff_estimate 是计划给出的 Token 估算，handoff_bytes 是实际附加字节数，不能作为实测 Token 计费。

## 只用指定历史记录校准推荐

在已有 shadow 配置旁加入 calibration。示例仅表示结构，须按本项目填写真实已授权的运行 ID、任务类型、工具、型号版本、币种和留出时间。不要填任务原文。仅选同类任务并核对初始阶段型号和工具条件。

```json
{"calibration":{"basis":"actual","holdout":"2026-01-01T00:00:00Z","min_final_rate":0.7,"runs":[{"run_id":"replace-with-approved-run-id","kind":"routine_edit","tools":["diff"],"version":"1","currency":"USD"}]}}
```

通过 dispatch_control.py --report 查看 shadow.calibration。按本地最终验收回执判断成功，分开计算重试、返工、失败原因、首轮通过率、最终通过率与置信区间。默认使用实付，basis 也可明确设为 estimate。只用留出时间前 90 天的记录训练统计量。留出段单独报告偏差与平均绝对误差，不参与排序。缺价、版本冲突、样本不足或质量不确定时保留能力规则，不切换实际模型。
