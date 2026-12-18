# `M2-S6`（`RFP-M2-007`）遵循 `/decisions/239` 口径对齐增补件

> **定位声明**：本文件为独立口径对齐增补件，遵循冻结保护原则：**绝不修改已冻结 `v1.0 ACTIVE` 目录（`D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\`）、`26-SDD`、`dispatch-decision-ledger-20261216-v128.json` 与 `.scratch/mcp-duckdb-watermark-sync/issues/08-live-status.md` 的任何字节或哈希**。本文件与主方案 [`docs/m2-s6-g2-pass-through-design.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-g2-pass-through-design.md) 配套提交审核并作为当前 `M2-S6` 唯一口径对齐依据。

---

## 一、受保护原件与生效裁定链指纹（原封不动）

| 原件角色 | 文件路径 | 原件指纹（只读核验，零修改） |
|---|---|---|
| **权威后裁（`2026-12-15`）** | [`dispatch-decision-ledger-20261216-v128.json`](file:///D:/miniQMT策略实盘/QuantStudio/docs/handoff/dispatch-decision-ledger-20261216-v128.json) 下标 `239`（`L9538–9576`） | `681,280 B` / `11,710` 行 / `SHA-256 03F750CA2DD8AD10BF1416749D7357F58099C69D0539A851A63D4255FEF103B8` |
| **权属后裁（`2026-12-13`）** | 同上账本下标 `230`（`L8676`）与下标 `231`（`L8785`） | 同上账本原件 |
| **冻结规范 `v1.0`（`2026-12-14`）** | [`spec.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/spec.md) `§5.2 L266` | `88,350 B` / `458` 行 / `SHA-256 51E5CA73777DC74F4155FE544A521FCDC62F0CC08424841EC0AEAD310CE339B7` |
| **旧立项表（`2026-12-14`）** | [`M2立项范围与首个待批框架修复提案-20261214.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/M2立项范围与首个待批框架修复提案-20261214.md) `L39` | `12,470 B` / `100` 行 / `SHA-256 1237479ECBA5DC02F4711890EC0051A95AB2933DBA768047D734304B97CB0C50` |
| **旧登记清单（`2026-12-14`）** | [`未完成与独立登记清单.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/未完成与独立登记清单.md) `L41`（`GAP-M1-03`）、`L93`（`M1-D3`） | `36,546 B` / `179` 行 / `SHA-256 9BEF841C5C6C022388D7732BA3A92EBD2C3C85E8AFB21F5024D573439ADCEA60` |
| **卡 01 核心代码（`12-15` 入库）** | [`quantstudio/delivery/stats.py`](file:///D:/miniQMT策略实盘/QuantStudio/quantstudio/delivery/stats.py) | `41,059 B` / `992` 行 / `SHA-256 9B6F3BB229FCF04435A401AF603E416CE29AED00C4ACF21CBFF7A1546A5CC8B0` |
| **卡 08 任务卡（`W3` 九卡）** | [`issues/08-live-status.md`](file:///D:/miniQMT策略实盘/QuantStudio/.scratch/mcp-duckdb-watermark-sync/issues/08-live-status.md) `L11` | `2,766 B` / `36` 行 / `SHA-256 07141C5156330B5937582E6987CBD568CB756CD972CAE9104CD776F7ED6C4948` |

**生效裁定链**：
1. `2026-12-15T15:03:45+08:00` 用户裁定 `/decisions/239`（`U-20261215-CARD01-G2-KEEP-CODE-ENUM-UNCHANGED`）：保留卡 01 已审代码，不改核心枚举；适用性与原始比较值由卡 08 方案统一传递；日后如改核心枚举须另行复核与验证。
2. `2026-12-18 11:39` 用户明确裁定**选 A**（严格遵从 `/decisions/239`），将 `M2-S6`（`RFP-M2-007`）范围收敛为：**不改 `stats.py` 核心枚举**，先交付消费层只读适配 / 双字段透传契约模块与单元测试（不阻塞 `M2` 收口），三端实页接线与 `26-SDD` 变更留待卡 08 独立审批门。

---

## 二、三处 `2026-12-14` 旧文逐条取代对照

| 编号 | 原文件与行号 | `2026-12-14` 旧文要点（冻结保留历史原文，不改写） | 本增补件生效口径（以 `/239` + `12-18` 裁定 A 为准） |
|---|---|---|---|
| **A1** | `M2立项范围与首个待批框架修复提案-20261214.md` `L39`（`M2-S6`） | 「按 `spec §5.2` 推进卡 01 `G2`（`cloud_applicable=False` → `NOT_APPLICABLE` + 卡 08 过渡双字段）小版修复规划；施工前先核对 `quantstudio/delivery/` X3 协调窗口与卡 08 排期」 | ① X3 协调窗口已核实于 `2026-12-15 14:59` 释放（`WM01-ruling.txt`），且本项对 `stats.py` 零改动；② **废止**「修改 `stats.py` 返回 `NOT_APPLICABLE` 的内核小版修复」要求；③ `M2-S6` 核心交付转为纯只读消费层双字段透传契约模块（`g2_pass_through.py`）与 17 例验收单测（`test_delivery_g2_pass_through.py`），不阻塞 `M2` 收口，卡 08 排期仅承接后续三端实页联调 |
| **A2** | `spec.md v1.0` `§5.2 L266` | 「`G2`（`cloud_applicable=False` 时 `cloud_comparison="UNKNOWN"`）已按 `2026-12-14 15:59` 批准的 `M1-D3 = A` 定型：后续小版内核修正（于 `quantstudio/delivery/stats.py` 按 `rule.cloud_applicable=False` 正确返回 `NOT_APPLICABLE`），同时在过渡期消费层（卡 08 / GUI / CLI / Web）必须保留双字段展示：`raw_cloud_comparison="UNKNOWN"` 原值 + 语义说明脚注」 | ① `stats.py`（`41,059 B`）核心枚举**保持冻结不变**；② 原「后续小版内核修正」表述由 `/decisions/239` 取代，不再作为 `M2-S6` 或常规交付义务（未来若重启内核枚举变更，须另立提案并重新走完复核与验证）；③ `M2-S6` 先落地统一消费层透传契约与脚注规范（原样保留 `raw_cloud_comparison`、显式接收权威 `cloud_applicable` 规则、严禁反推、缺失/冲突 fail-closed 为 `UNKNOWN`），卡 08 开卡后直接复用该契约完成三端展示 |
| **A3** | `未完成与独立登记清单.md` `L41`（`GAP-M1-03`）与 `L93`（`M1-D3`） | 登记「`stats.py` 在 `cloud_applicable=False` 返回 `UNKNOWN` → `NOT_APPLICABLE` + 卡 08 过渡双字段」及验收标准「`stats.py` 小版修复与消费层双字段单测通过」 | 原表历史记录保持不动；自 `2026-12-18` 起，`GAP-M1-03` / `M1-D3` 在 `M2-S6` 的有效验收标准对齐为：**`stats.py` 与 `test_delivery_stats.py` 哈希零变化 + 消费层双字段透传契约模块与 17 例单测全绿 + 双层 `E_iso`（`net_added=0`）通过** |

---

## 三、`issues/08-live-status.md` `L11` 权属文案交接登记（采纳方案 `b`）

| 项 | 登记内容 |
|---|---|
| 目标文件与行号 | `D:\miniQMT策略实盘\QuantStudio\.scratch\mcp-duckdb-watermark-sync\issues\08-live-status.md` `L11` |
| 现行过时文案 | `分工　节点23负责三端展示、CLI 命令及服务适配。Codex 提供状态事实与独立复验。` |
| 权威生效权属 | 依据 `v128` 裁定账本 `/decisions/230`（`L8676`）与 `/decisions/231`（`L8785`）：三端展示、CLI 命令及服务适配由 **Antigravity 节点 24（Web 页面和三端一致专属会话）执行，DSH 节点 23 仅负责审核**；Codex 维持提供状态事实与独立复验 |
| `M2-S6` 处置选择 | **选 `b`（留待卡 08 开卡时由所属线修正）**——`M2-S6` 零改动 `.scratch/mcp-duckdb-watermark-sync/issues/08-live-status.md`，保持其 `2,766 B` / `07141C51…` 不变 |
| 交接责任与前置门 | 由**卡 08 开卡所属维护方（水位线九卡治理协调方与节点 24）**在卡 08 正式开卡审批前修正 `L11` 文案，并在卡 08 方案中显式引用 [`docs/m2-s6-g2-pass-through-design.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-g2-pass-through-design.md) 所交付的消费层契约模块 |

---

## 四、后续正式升版吸收时机

待后续启动 `spec.md` 正式升版（`v1.0 → v1.1`）或卡 08（`08-live-status.md`）正式开卡立项时，统一将本增补件第二节三项口径调整与第三节权属更正吸收入新版正式文本；在此之前，**禁止直接修改 `v1.0` 冻结原件，统一以本增补件为有效对接口径**。
