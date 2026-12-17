# `T3 v1` 修复分级激活台账（`docs/t3-severity-activation-ledger.md`）

| 属性 | 值 |
|---|---|
| 机制版本与状态 | `T3-v1.0` / **`ACTIVE`**（依据 `D2` 裁定：方案 `B` + `C1-2` + `C2-1` + `P0` 两段制 + `N13` 三条款） |
| 策略 SSOT | [`config/t3_severity_policy.json`](file:///D:/miniQMT策略实盘/QuantStudio/config/t3_severity_policy.json) |
| 机检与计算器 | [`scripts/check_rollback_action.py`](file:///D:/miniQMT策略实盘/QuantStudio/scripts/check_rollback_action.py) 、[`scripts/t3_sla_tracker.py`](file:///D:/miniQMT策略实盘/QuantStudio/scripts/t3_sla_tracker.py) |
| 历史台账关系 | 不改写候选移交仓 [`ROUND-AUDIT-TEMPLATE-AND-LOG.md`](file:///D:/miniQMT策略实盘/qs-r23-20261208-002201/docs/evidence/web-agent/n23-review-fix-20261125/handover/ROUND-AUDIT-TEMPLATE-AND-LOG.md) `R01–R27` 历史行，保留原样追溯；激活后所有分级事件自本台账独立起账 |
| 禁词约束〔禁词定义〕 | 除本行外，全文严禁出现「尽快」「及时」「适当」「视情况」「基本完成」「大致」「优化一下」「差不多」八个模糊词，及 `N/A（机制未生效` 占位符或执行列无时间戳佐证的裸 `0m` / `0 分钟`。〔禁词定义〕 |

---

## 激活事件明细表（`C3` 含「等待用户授权」专列、`C4` 实算复核闭环）

| 事件ID | 级别 | 关联任务与摘要 | 上报→分级确认耗时 | 响应耗时 | 段1回退耗时(P0) | 修复耗时 | 累计挂起时长 | 等待用户授权 | SLA 状态 |
|---|---|---|---|---|---|---|---|---|---|
| `T3-20261216-001` | `P2` | `RFP-M2-004` `test_d2_04b` L2 异步落盘采样竞态 | `11m`（`15:15:57 → 15:27:00`，`<= 120m`） | `2m`（`15:50:00 → 15:52:00`，扣挂起） | `N/A（非 P0）` | `42m`（`15:50:00 → 16:32:16`，扣 `23m` 挂起） | `23m`（`15:27:00 → 15:50:00`） | `已结束｜卡点=D-test_d2_04b（裁定1+2）｜基准=15:27:00｜状态=SHORT_WAIT_AUTH（按 P2 补充阈值 240m，未触发升级）｜催办=#0` | `ON_TIME（已由 scripts/t3_sla_tracker.py 实算复核通过）` |
