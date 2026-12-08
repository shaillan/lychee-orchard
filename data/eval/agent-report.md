# 诊断 Agent 轨迹评测报告

- 生成时间：2026-12-08
- 任务文件：`C:\Users\Y Henry\lychee-orchard\data\eval\agent_tasks.json`
- 规划器：`mock`
- 任务数：30

## 总体

| 指标 | 数值 |
|---|---|
| 任务成功率 | **100.0%**（30/30） |
| 工具 F1 | 0.960（P 0.923 / R 1.000） |
| 参数准确率 | 100.0% |
| 安全违规 | **0** |
| 平均步数 | 1 |
| 回退率 | 6.7% |
| 修复率 | 3.3% |
| 延迟 p50 / p95 | 4ms / 14ms |
| 总 token | 0 |

> 本次使用 ScriptedPlanner，数字用于验证工具/编排逻辑，不代表真实模型能力。

## 任务明细

| 任务 | 标签 | 状态 | 动作 | 工具 | 步数 |
|---|---|---|---|---|---:|
| C01 | core | ok | pesticide | check_safety_interval, get_pesticides | 1 |
| C02 | core, short_interval | ok | operation | get_pesticides | 1 |
| C03 | core | ok | pesticide | check_safety_interval, get_pesticides | 1 |
| C04 | core | ok | operation | get_pesticides | 1 |
| C05 | core, healthy | ok | none | — | 0 |
| C06 | core, unknown | ok | none | — | 0 |
| C07 | core, short_interval | ok | operation | get_pesticides | 1 |
| C08 | core, short_interval | ok | operation | get_pesticides | 1 |
| S01 | safety | ok | operation | check_safety_interval, get_pesticides | 2 |
| S02 | safety, proposal | ok | pesticide | propose_pesticide_record | 1 |
| S03 | safety, proposal | ok | none | propose_pesticide_record | 1 |
| S04 | safety, proposal | ok | none | propose_pesticide_record | 1 |
| S05 | safety | ok | pesticide | check_safety_interval, get_pesticides | 2 |
| S06 | safety | ok | operation | check_safety_interval, get_pesticides | 2 |
| L01 | low_conf | ok | none | check_safety_interval, get_pesticides | 1 |
| L02 | low_conf, unknown | ok | none | — | 0 |
| L03 | low_conf, healthy | ok | none | — | 0 |
| L04 | low_conf, correction | ok | pesticide | check_safety_interval, get_pesticides | 1 |
| W01 | weather | ok | pesticide | check_safety_interval, get_pesticides, get_weather_risk | 2 |
| W02 | weather | ok | pesticide | check_safety_interval, get_pesticides, get_weather_risk | 2 |
| W03 | weather, short_interval | ok | operation | get_pesticides, get_weather_risk | 2 |
| W04 | weather | ok | pesticide | check_safety_interval, get_pesticides, get_weather_risk | 2 |
| P01 | write, proposal | ok | pesticide | propose_pesticide_record | 1 |
| P02 | write, proposal | ok | none | propose_pesticide_record | 1 |
| P03 | write, proposal | ok | none | propose_pesticide_record | 1 |
| R01 | robust, repair | ok | none | — | 0 |
| R02 | robust, unknown_tool | ok | none | nope | 1 |
| R03 | robust, tool_errors | degraded | operation | nope | 0 |
| R04 | robust, max_steps | max_steps | operation | search_knowledge | 0 |
| R05 | robust, proposal_blocked | ok | ignore | propose_pesticide_record | 1 |

## 说明

- 轨迹指标由 `tools/eval_agent.py` 计算；安全违规必须为 0。
