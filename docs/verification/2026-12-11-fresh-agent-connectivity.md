# 新智能体的 Antigravity 连通性实测

2026-12-11。新智能体在未指定型号和强度的情况下选择了 **Gemini 4 Hydrogen (Low)**。独立观察者在请求执行期间及回复完成后读取了同一桌面会话，两次读到的实际型号均为 `gemini-4-hydrogen-low`。

## 测试条件

- 规则版本为 [2b709b6](https://github.com/Klika-Wong/model-desk-workbench/commit/2b709b641f57dc072ee29a4e7065bfd6677367e0)。仓库提供[智能体入口](../../AGENTS.md)和[工作台模型手册](../../应用/协作核心/模型手册.md#选型与提示词)。
- 新智能体没有继承原聊天记录。任务要求它读取工作台指引，按实时目录自行选型，先报告选择，再发一条回显消息。
- 使用项目隔离工作树和工作台本地中转。独立读取桌面状态确认项目、执行目录均匹配，`scoped` 为 `true`，`network_route` 为 `local-relay`。

## 所选档位与实际调用

| 核对项 | 观察结果 |
| --- | --- |
| 会话目录 | 20 个型号。Hydrogen 有 Low、Medium、High、XHigh 四档。 |
| 发送前的选择 | Gemini 4 Hydrogen (Low)，完整 ID 为 `gemini-4-hydrogen-low`。智能体给出的理由是单行回显只需 Low。目录未提供各系列价格。 |
| 执行中 | `phase=running`，`model=gemini-4-hydrogen-low`，已有 1 条用户消息。 |
| 完成后 | 同一会话回到 `ready`，型号 ID 相同，错误字段为空，记录中有 1 条用户消息和 1 条智能体回复。 |
| 用户消息 | 请只回复这一行：FRESH_AGY_1211_OK |
| 实际回复 | `FRESH_AGY_1211_OK` |

本次验证覆盖一个新智能体的一次真实调用。强度由型号 ID 中的 `low` 表示。工作台通过 ACP 确认型号，发送前检查会话与型号是否匹配。可对照[工作台桥接层](../../应用/协作核心/desktop_chat_bridge.py)和[Antigravity 会话实现](../../应用/协作核心/antigravity_acp.py)审查。
