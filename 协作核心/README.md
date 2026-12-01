# 协作核心（隔离实现）

可信项目：`C:\Users\LENOVO\Documents\ChatGPT\个人中台`。
本目录只依赖 Python 标准库，与旧版 Electron 页面、运行服务及账户配置隔离。
旧版入口仍是 `E:\多Agent工作台升级规划\旧版工作台-暂用\打开旧版工作台.lnk`。

## 文件证据

```powershell
python 协作核心/evidence.py manifest --project C:\Users\LENOVO\Documents\ChatGPT\个人中台 协作核心/resource_state.py
python 协作核心/evidence.py verify --project C:\Users\LENOVO\Documents\ChatGPT\个人中台 manifest.json
python -m unittest discover -s 协作核心 -v
```

显式文件白名单生成项目身份、路径、字节数与 SHA256；不输出正文。
复核时重新读取文件并计算哈希，拒绝变化、跨项目、路径穿越和敏感文件名。
清单用于降低重复读取；没有实测 Token 节省率，也不代替审查具体差异。
哈希不证明文件来源或审查人身份。文件名过滤不是秘密检测器；仅允许已由主脑选择的普通源码/文档。
该组件针对可信本地工作区，不声称能够抵抗恶意并发替换文件或提供操作系统沙箱。

## 资源判断

`resource_state.ResourceSample` 绑定账号范围标签与实际型号。调用方传入上下文上限、输入估计、输出预留、已验证额度和规范化错误信号。
`decide()` 返回 available/warning/handoff/exhausted/unavailable、原因、是否允许下一次请求及是否需交接。
未知额度保留 unknown；网络错误、授权错误、限流不等于额度耗尽。
`choose_thinking()` 只接受模型已验证的明确档次，不静默替换或降档。
当前是纯判断接口：尚未接入各宿主的自动请求拦截、周期恢复、用量采集或旧版 UI。

## 协作验收规则

执行器完成仅表示交付，主脑检查实际文件并运行针对性测试后才验收。
本轮 WorkBuddy 两次交付均未独立通过；证据模块由 Codex 接手修复，记录保留这一事实。
真实模型目录与额度快照在 `../工作台项目记录/执行批次-2026-11-28/model-inventory.json`。
Claude 阶段交接模块实施中，未验收前不得依赖它触发自动派发。

后续接入顺序：阶段状态与交接独立验收 → 证据/资源/阶段 CLI 集成 → 宿主适配与真实请求拦截 → 必要 UI 状态展示。
没有连接完成的适配器不得显示全局完成。完整 UI 重做保持后置。

## 用量导入一条命令

`run_heatmap.ps1` 将明确提供的 OpenCode CLI JSONL 计量导出转换后生成 HTML。输入不扫描会话目录，模型由调用方明确提供，不能把缺失模型猜成当前选择。

```powershell
pwsh -File 协作核心/run_heatmap.ps1 -InputEvents <已导出的事件.jsonl> -Project <项目绝对目录> -Model opencode-go/deepseek-v4.1-flash -OutputDirectory <报告目录> -Python <Python路径>
```

持续协作规则见 `../工作台项目记录/持续协作与自动复审需求-2026-11-28.md`。当前宿主未提供自动完成通知入口，主脑在同一回合通过本地等待器跟进；不承诺回合结束后自动唤回。

## 真实调用采集

`capture_opencode.py` 在明确项目和型号下执行一次 OpenCode 任务，从进程事件中只保留 step_finish 计量字段，不落盘回答、工具输出或思考正文。它不自动重试或追加授权参数；任务文件内容会发给所选模型，需由调用者明确选择普通任务文件。

```powershell
python 协作核心/capture_opencode.py --executable <原生OpenCodeCLI路径> --project <项目绝对目录> --model opencode-go/deepseek-v4.1-flash --task-file <明确任务文件> --output <计量JSONL>
python 协作核心/heatmap.py --input <计量JSONL> --project <项目绝对目录> --output <报告JSON> --html <报告HTML>
```

已完成一次真实最小任务采集与报告生成；执行成功不代表平台上所有重试成本均已报告。持续定时采集和多宿主自动采集尚未接入。

## 额度时间线

`quota_timeline.py --input <快照JSON数组> --output <时间线JSON>` 单独处理额度百分比。同账号别名、桶、窗口、重置周期才比较增长；未知、周期变化、计数下降不当作用量。额度百分比不换算 Token。示例快照的采样时间为本聊天观测近似时间，非提供方精确事件时间；未保留私有账号 ID。
