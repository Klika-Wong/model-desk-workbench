# #11 · 按验收任务对照派发策略

## 本地回放

以下命令从仓库根执行。只需 Python 3.11+ 和支持直接运行 TS 的 Node 24。用例中的模型、金额、时长和任务全部合成。

```sh
mkdir -p .tmp/home .tmp/tmp
export HOME="$PWD/.tmp/home" TMPDIR="$PWD/.tmp/tmp" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
(cd 应用/协作核心 && python3 -B -m unittest test_shadow_calibration test_shadow_continuation test_shadow_recovery test_shadow_evaluation)
(cd 应用/前端v6 && node --max-old-space-size=80 --test --test-isolation=none tests/shadow-evaluation.test.mjs)
(cd 应用/协作核心 && python3 -B -c 'from test_shadow_evaluation import example; print(example())') > .tmp/shadow-example.json
```

前端源码中，打开「任务收益估算」下的「派发策略对照」，选取该汇总文件。显示的是独立批次，与当前任务无自动关联。浏览器只在本页读取不超过 64 KiB 的汇总文件，按策略保留当前和上一份预览。可分别关闭或回退。没有新增请求或改写现有收益接口，预构建 dist 也没有更新。需要重新构建前端才能在部署版看到入口。

## 数据约定

- `benefits.evaluation.Case` 接收 #8 的 Outcome、`call_ledger.comparison_key(record)` 的四项对照摘要、是否简单任务、是否由高价型号承担和账目分区。由调用方先核实授权和数据完整性，选取同一项目和观察窗口。无法还原整单摘要或没有价格分级时不要猜测。相同实体 ID 不能属于多个任务或两个对照组。
- `aggregate(cases)` 按业务或测试、任务类型、币种分组。实账和估价都来自已核算的调用，不能相加。主指标是观察期所有相关尝试的实账除以最终通过的任务数。零通过或覆盖不全时不计算。已知小计和缺账数单列。失败支出含未通过的终结任务及通过任务中的失败调用。拆分、交接、切换重载、重试等是同一总额的子集，和失败支出可重合。单独的 reload 必须由上游准确标注。等量输入下新增未命中 Token 只表示差值，不能推定全由切换引起。
- 质量是通过数除以全部样本，首次通过率按已有验收结论计，返工率按整组任务计。总耗时为各任务墙钟时长之和，缓存命中率按输入量加权。高价型号占比分母是简单任务数。所有分母为零的比率为 null。
- `compare_batch(policy, before, after, targets, evaluation=..., budget=...)` 比较单类别、单币种、匹配任务/提示/验收/环境摘要和简单等级的业务样本。独立测试放 evaluation 分区，按同币种实账核对上限。批次评估与试验预占共用结算判据。任一试验仍为 pending 或缺少完整实账时，最终测试支出为 null，单列未结算数量和已知小计，预算检查不通过。建议先对历史策略和候选策略的匹配回执做回放，无候选实测时不要把预测伪装成实测。调用 `export_report` 导出返回的汇总结构。金额为十进制字符串，不包含原文、调用 ID 或账户。
- 只有样本达标、记录完整、总实账和每个通过任务成本都下降、平均延迟/质量/首过率/缓存达到显式 Targets 且测试预算未超时，才允许 `ShadowPolicies.preview` 在进程内登记模拟版本。按策略调用 disable 或 rollback。报告文件是展示数据，不是授权令牌。没有线上启用开关。
- `benefits.trials.TrialBudget` 仅模拟测试前的预占。需要明确批准、已验证临时线程隔离、试验臂、对照摘要、币种、费用与耗时上界。相同摘要和试验臂只允许预占一次。回执不明保留预占，超支冻结新试验。该对象不验证真实宿主能力，也不跨进程持久化。真实对照还需要宿主隔离、持久防重和实际预算执行，本实现不创建线程或派发任务。

## 与 #12 和 #14 联测

在 `应用/协作核心` 运行下列 Python 片段，使用 #12 解码器、#14 的合成快照和推荐器。平行工作树下先导入本分支的 benefits 包，再把计费核心目录加入查找路径。合并后不需要插入路径。所有快照在内存中构造。

```python
import benefits, json, sys
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

sys.path.insert(0, "../../../workbench-cost/应用/协作核心")
from call_ledger import CallLedger
from shadow_router import recommend
from test_shadow_router import snapshot
from test_shadow_calibration import DAY, record, run, sample
from benefits.calibration import shadow_rank
from benefits.outcomes import Cohort, join_run

with patch("socket.socket.connect", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
    source = snapshot()
    suggestion = recommend(**source)
    meta = record()["metadata"]
    meta.update(agent="host", model="budget", usage_profile="inclusive-native-v1",
                price_version=source["catalog"].snapshot("host", "budget", "api", source["at"]))
    raw = dict(outcome="completed", charges=dict(billed=dict(unit="USD", amount="0.15")),
               observations=[dict(metric=k, quality="actual", value=n, source="synthetic")
                             for k, n in [("input_tokens", 200), ("output_tokens", 20)]])
    row = CallLedger._decode_row(dict(id="c", metadata=json.dumps(meta), result=json.dumps(raw), review=None))
    groups = {("host", name, "low"): Cohort("echo", "host", name, "low", "diff", "1", "USD")
              for name in ("expensive", "budget", "slow")}
    task = join_run(run(), [row], groups["host", "budget", "low"], authorized=True)
    assert task.total() == Decimal("0.15") and task.total("estimate") == Decimal("0.22")
    rows = [sample(c.model+str(i), i, c, (1, 4) if c.model == "budget" else (3,))
            for c in groups.values() for i in range(3)]
    ranking = shadow_rank(suggestion, rows, groups, DAY+timedelta(days=4), min_final_rate=0.4)
    assert suggestion["recommended"]["model"] == "budget"
    assert ranking["mode"] == "shadow" and ranking["selection"][1] != "budget"
```
