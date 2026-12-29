# #8 · 用最终验收校准成本

从仓库根进入 `应用/协作核心`，运行 `python3 -B -m unittest test_shadow_calibration`。全部输入为合成回执。下列函数只在内存中运行，既不读项目库，也不替换在线派发。

1. 调用方先核实本地汇总授权，按项目提供同一时间点的 V6 run 与 `CallLedger.get` 或 `calls_between` 已解码的全部相关行（含失败、交接、复核）。用 `benefits.outcomes.join_run(run, rows, cohort, authorized=True)`。仅匹配 run 和明确列出的阶段。物理 ID 相同的投影只计一次，冲突拒绝。不同导入来源的实体去重由 #12 完成。共享 logical_call_id 的不同重试仍分别计费。按任务、阶段用途和逻辑调用核对账本与阶段声明的转移序列，排除门禁拦截项。实际尝试编号须从 1 连续，且各自有匹配宿主和型号的独立回执。出现空缺、重复占位或来源不明时保留已知分项，整单费用为未知。
2. `Cohort(kind, host, model, effort, tools, version, currency)` 使用任务起始策略的公开标签。调用方须核对真实版本、工具组合与数据完整性。宿主若没有这些信息，不得猜测。V6 的 accepted 需所有阶段的最终验收回执与各自 call_id 对上。created_at 到 updated_at 近似整单耗时，后续修改会影响这个值。执行状态和模型复审意见都不能替代人工验收。
3. 自动读取 #12 的 `result.accounting.billed` 与 `price_estimate`，分币种、分来源。也可按实体 ID 提供 `charges`（Charge）、`phases`（如 handoff、review）、`causes`（核实后的工具或能力错误等）和 `usage`（含缓存输入、命中、输出三元组）。这些映射必须是可信的最小投影。原版账本没有完整定价、故障分类、交接和工具明细。缺账、缺价和币种不匹配保持未知。未派发的零请求记录不计费。仅汇总输出可用于展示，标识和输入结构留在本地。
4. `benefits.calibration.calibrate(tasks, cohort, cutoff)` 默认向前看 90 天，按终止时间分组。首次通过、最终通过和返工率的分母是有验收结论的任务，首次通过还要求记录完整且无失败、重试、返工。单列各类故障、未决和取消。通过率给出 Wilson 95% 区间。已通过整单费用的均值和标准误用于预测，all_cost 另含未通过的开销。默认用实账，显式传 basis="estimate" 才用估价。
5. `replay(tasks, cohort, split, end)` 用 split 前结束的记录训练，只评估 split 起、end 前完成的独立任务。返回样本量、预测减实测的偏差和平均绝对误差。跨界任务不入两侧。`shadow_rank(recommendation, tasks, cohorts, cutoff, min_final_rate=...)` 只处理 #14 已准入的候选，cohorts 以 (host, model, effort) 为键。任一组不足 3 个通过样本、版本未知或费用不全，回退能力规则。合格组需通过率区间下界达标。仅返回建议，不修改路由。

测试给出的 3 条样本只验证算法，不构成上线依据。没有连接 #14 回调或读取真实历史。
