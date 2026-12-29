# #9 · 续聊和冷切换

在 `应用/协作核心` 执行 `python3 -B -m unittest test_shadow_continuation`。模块 `benefits.continuation` 只计算旁路建议，没有接管 codex_warm、company_usage、模型池或 MCP。不会生成、填充或发送上下文。

- 先用 #8 投影授权回执，按单个会话传入 `cache_by_turn([(零基原生轮次, Attempt), ...])`。轮次须由宿主提供，不能当成重试次数或页面顺序。读取已校正的单轮、含缓存输入。首轮和后续轮次分开给出输入、输出、命中、未命中及实账和估价。命中率取命中总数除以输入总数，计数不全或分母为零时未知。后续轮缺首轮不会被当成冷启动。
- `compare` 只算余下的开销。prefix 是仍必需的原前缀，reusable 是原会话有依据可命中的部分，new_input 与 output 是相同任务的新增输入和计划输出。任何切换的命中量都按零。两侧 Forecast 分别传 #12 Price、币种、强度、交接、工具初始化、复验、生成耗时、缓存写入和推理量。附加费必须与报价同币种，附加时间假设串行，已在基础报价里的部分不可重复计入。没有附加费时显式给零。
- candidate 取 #14 已筛选的候选行。报价前先核对当前与候选两边的宿主、原生型号和强度。任一标识缺失、空白或有首尾空白都保留原选择。调用方仍须核实固定选择、质量、上下文权限及两份 Continuity。后者只接收任务、验收要求、证据、阻塞点、待批准操作的可核对摘要，空集合也须明确签名。模块只能比较摘要，不负责生成、核实内容或授予权限。仅当节省为正且达到 min_saving，额外耗时不超过 max_extra_ms 时才可建议切换。
- `compare_actual` 比较已完成且独立的同任务回放，返回成本、质量、总耗时和缓存指标。两个回放须有独立的任务 ID 与实体调用 ID。未从线上采样，不能据此宣称节省或自动启用。

## 与 #12 联合验证

在本目录运行以下脚本。已合并时无需 PYTHONPATH，平行工作树时可设 `PYTHONPATH=../../../workbench-cost/应用/协作核心`。只使用内存内的合成报价。

```python
from dataclasses import replace
from pricing_catalog import Price
from benefits.continuation import compare
from test_shadow_continuation import plan

at = "2026-01-01T00:00:00Z"
rate = Price("codex", "large", "api", at, "USD", 1000, "synthetic", at, "10", "5", "1")
other = replace(rate, native_model_id="small", input_tokens="3")
args = dict(current=replace(plan("large", 0), price=rate),
            alternative=replace(plan("small", 0), price=other),
            candidate=dict(eligible=True, host="codex", model="small", effort="low",
                           price_version=other.effective_from),
            prefix=1000, new_input=5, output=10, pinned=False, quality_ok=True,
            context_allowed=True, min_saving="0.01", max_extra_ms=10)
assert compare(reusable=990, **args)["action"] == "continue"
assert compare(reusable=0, **args)["action"] == "suggest_switch"
```
