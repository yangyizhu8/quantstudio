# `RFP-M2-007`（`M2-S6` / `GAP-M1-03` / `M1-D3`）：卡 01 `G2` 消费层只读适配与双字段透传契约技术方案

| 属性 | 值 |
|---|---|
| 文档版本 | `v1.1`（闭合审核席 Step ② `G1`–`G4` 四项补正，已进入 Step ③ 隔离实施） |
| 提案编号 | `RFP-M2-007`（对应 `M2-S6`、`GAP-M1-03`、`M1-D3`，遵循 `2026-12-15` `/decisions/239` 与 `2026-12-18 11:39` 用户裁定选 A） |
| 流程阶段 | **Step ② PASS → Step ③ 隔离实施中（主仓仅保留经审核的方案 `v1.1` 与增补件，代码与测试全部在 `qs-rfp-m2-007-step3` 完成并经 Step ④ 双层验收）** |
| 上位基线与生效裁定 | [`spec.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/spec.md) `v1.0 ACTIVE`（冻结原件零改动）、[`dispatch-decision-ledger-20261216-v128.json`](file:///D:/miniQMT策略实盘/QuantStudio/docs/handoff/dispatch-decision-ledger-20261216-v128.json) `/decisions/239`（`U-20261215-CARD01-G2-KEEP-CODE-ENUM-UNCHANGED`）与 `/decisions/230`、`/decisions/231`、用户 `2026-12-18 11:39` 选 A 裁定 |
| 配套口径增补件 | [`docs/m2-s6-decisions-239-addendum.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-decisions-239-addendum.md)（独立文件，只追加增补说明 `/decisions/239` 对三处 `12-14` 旧文的取代关系，不改冻结原件） |
| 主仓基点 | `3bd77f610047dd88236406e228ca02c7e160f996`（`RFP-M2-005`/`RFP-M2-006` 合入后本地 `main`） |
| 交易仓基点 | `e11b2330e2fd89505576618fe28f0406b8c97fc4`（本轮零写入） |
| 远端分支与推送状态 | `origin/main` = `dc66d9ba5ca9e998c2c2a5d18fea581f806e29a9`（远端 `push` 维持冻结，执行裁定选项 1） |
| 归属与日期 | 节点 24（Web 页面和三端一致专属会话，执行） / DSH 节点 23（审核） / `2026-12-18`（北京时间） |

> **铁律 20 保温态强制声明（必须保留）**：本方案及后续 `M2-S6` 实施范围**仅限 Python 侧交付消费层只读适配与双字段透传契约模块（`quantstudio/delivery/g2_pass_through.py`）及隔离单元测试**，不含任何 `.rs` 文件或 Python↔Rust 语义对齐工作。项目铁律 20 当前处于保温状态（仅部分落地），**`M2-S6` 不承担铁律 20 落地义务，任何后续报告亦严禁宣称已满足铁律 20**。

---

## 修订记录（`v1.0 → v1.1`，闭合 Step ② `G1`–`G4`）

| 补正编号 | 审核指摘摘要 | `v1.1` 闭合落点 |
|---|---|---|
| **`G1`** | 修正 §2.3-3 的限定表述，与 §4.4 的 `CONFLICT` 行完全对齐 | §2.3-3 拆分为「典型不适用情形（`r["cloud_comparison"]=="UNKNOWN"`）」与「异常冲突情形（上游仍触发 `L800–804` 使 `r["cloud_comparison"] ∈ {"EQUAL","NEWER","OLDER"}`；若其他维度置非空 `why`，`L837` 对 `NEWER`/`OLDER` 仍可命中 `ATTENTION`）」两类说明，严格对应 §4.4 `CONFLICT` 行 |
| **`G2`** | 定义 `policy` 与 `applicability_rules` 同时传入时「单源缺失/缺键」组合语义 + 3 类单测 | §4.2 新增双源组合裁决矩阵：任一源 `INVALID`（类型错/载体非映射/源内自冲突）一票 `UNKNOWN`；恰有一源 `VALID(bool)` 且另一源为 `MISSING`/`INCOMPLETE` 时采纳唯一有效源并强制在 `diagnostic_notes` 留痕缺失/缺键码；§五 新增 `T7-15` 覆盖 3 类单源缺失/缺键组合及单源非法拒绝回退 |
| **`G3`** | 补跨源版本冲突（未显式传参时）与 `cloud_g2_summary` 混合版本语义 + 单测 | §4.2 明确收集全部已解析非空版本（显式参数 + `policy` 顶层/表级 + `applicability_rules` 键级/表级），即使 `rule_snapshot_version=None` 只要存在 `>=2` 个不同版本或版本类型非法即 Fail-Closed `UNKNOWN`；§4.5 定义 `rule_snapshot_versions`、`version_consistency`（`UNIFORM`/`PARTIAL`/`MIXED`/`UNSPECIFIED`）与 `rule_snapshot_version` 条件赋值；§五 新增 `T7-16` |
| **`G4`** | 定义 `diagnosis` 顶层畸形行为 + 单测；`T7-14` 收严只测新模块静态边界 | §4.5 定义 `TypeError` / `ValueError` Fail-Fast 契约；§五 新增 `T7-17` 覆盖顶层畸形；`T7-14` 收严为仅断言 `g2_pass_through.py` 自身无副作用 AST 边界，`stats.py` 零改动由 Git diff 与 SHA-256 哈希对照独立证明 |

---

## 一、不可突破的四条红线（逐条锁定）

1. **红线 1 — 零改动 `quantstudio/delivery/stats.py` 与 `tests/test_delivery_stats.py`**：
   - `quantstudio/delivery/stats.py`（当前基线 `41,059 B` / `992` 行 / `SHA-256 9B6F3BB229FCF04435A401AF603E416CE29AED00C4ACF21CBFF7A1546A5CC8B0`）的核心枚举、`diagnose_sync` 行为与返回值**一律不动**，完整保留卡 01 已审代码；
   - `tests/test_delivery_stats.py`（当前基线 `44,178 B` / `1,146` 行 / `SHA-256 B5353D6AF028C0BCFA02090772836B20DED0DBCA953C8782CE29A083435AC5CB`）作为既有基线**保持不变**（本方案无需修改该文件，新建独立测试文件 `tests/test_delivery_g2_pass_through.py`）。
2. **红线 2 — 冻结原件与历史台账/裁定账本零改动**：
   - 严禁修改 [`spec.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/spec.md) `v1.0`（`88,350 B` / `458` 行 / `SHA-256 51E5CA73777DC74F4155FE544A521FCDC62F0CC08424841EC0AEAD310CE339B7`）、[`M2立项范围与首个待批框架修复提案-20261214.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/M2立项范围与首个待批框架修复提案-20261214.md)（`12,470 B` / `100` 行 / `SHA-256 1237479ECBA5DC02F4711890EC0051A95AB2933DBA768047D734304B97CB0C50`）、[`未完成与独立登记清单.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/未完成与独立登记清单.md)（`36,546 B` / `179` 行 / `SHA-256 9BEF841C5C6C022388D7732BA3A92EBD2C3C85E8AFB21F5024D573439ADCEA60`）、`26-SDD-全流程数据同步与质量闭环规范.md` 及 `/decisions` 裁定账本；口径对齐全部以独立文件 [`docs/m2-s6-decisions-239-addendum.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-decisions-239-addendum.md) 表达。
3. **红线 3 — 卡 08 排期不阻塞 `M2-S6`，亦不越权预做卡 08**：
   - 卡 08（`08.1`–`08.5`）的真实三端实页联调与适用的 `26-SDD` 变更留在卡 08 独立审批门推进，**`M2-S6` 不预做、亦不宣称完成卡 08**；卡 08 排期不构成 `M2-S6` 与 `M2` 收口的阻塞前置。
4. **红线 4 — 冻结远程推送与跨线写入禁区**：
   - 保持零 `git push`、零写交易仓 `QuantStudio-trading`、零操作生产/daemon、零改写策略源码/门禁阈值/其他台账。

---

## 二、问题背景、三处口径冲突对照与源码机理实证

### 2.1 权威后裁覆盖关系（`2026-12-15` `/decisions/239` + `2026-12-18 11:39` 裁定 A）

1. **权威后裁原件**：[`dispatch-decision-ledger-20261216-v128.json`](file:///D:/miniQMT策略实盘/QuantStudio/docs/handoff/dispatch-decision-ledger-20261216-v128.json)（`681,280 B` / `11,710` 行 / `SHA-256 03F750CA2DD8AD10BF1416749D7357F58099C69D0539A851A63D4255FEF103B8`）第 `L9538–9576` 行（下标 `239`，`decision_id = "U-20261215-CARD01-G2-KEEP-CODE-ENUM-UNCHANGED"`，`registered_at = "2026-12-15T15:03:45.680164+08:00"`）：
   - `approved_scope.keep_card01_reviewed_code = true`
   - `approved_scope.applicability_and_raw_comparison_pass_through = "卡08方案统一传递"`
   - `approved_scope.core_enum_modified = false`
   - `approved_scope.future_core_enum_change_gate = "另行复核与验证"`
2. **用户最新裁定**：`2026-12-18 11:39` 用户明确裁定**选 A**（严格遵从 `2026-12-15` `/decisions/239`），将 `M2-S6` 定义为不改 `stats.py` 核心枚举的消费层只读适配 / 双字段透传契约模块 + 单元测试 + 口径对齐增补件。

### 2.2 三处 `2026-12-14` 旧口径冲突精确核对表

| 序号 | 文件与位置 | 精确指纹 | `2026-12-14` 旧口径原文摘要 | `/decisions/239`（`2026-12-15`）+ `2026-12-18` 裁定 A 取代口径 |
|---|---|---|---|---|
| **冲突 1** | [`M2立项范围与首个待批框架修复提案-20261214.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/M2立项范围与首个待批框架修复提案-20261214.md) `L39` | `12,470 B` / `100` 行 / `1237479ECBA5DC02F4711890EC0051A95AB2933DBA768047D734304B97CB0C50` | `M2-S6` 记「按 `spec §5.2` 推进卡 01 `G2`（`cloud_applicable=False` → `NOT_APPLICABLE` + 卡 08 过渡双字段）小版修复规划」 | 取消「修改 `stats.py` 返回 `NOT_APPLICABLE` 的内核小版修复」；改为交付不改 `stats.py` 核心枚举的消费层只读适配/双字段透传契约模块与单测，供卡 08 统一消费 |
| **冲突 2** | [`spec.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/spec.md) `§5.2 L266` | `88,350 B` / `458` 行 / `51E5CA73777DC74F4155FE544A521FCDC62F0CC08424841EC0AEAD310CE339B7` | 「后续小版内核修正（于 `quantstudio/delivery/stats.py` 按 `rule.cloud_applicable=False` 正确返回 `NOT_APPLICABLE`），同时在过渡期消费层保留双字段展示：`raw_cloud_comparison="UNKNOWN"` 原值 + 语义说明脚注」 | **保留卡 01 已审代码、不改 `stats.py` 核心枚举**；适用性与 `raw_cloud_comparison` 统一经由消费层透传契约（`M2-S6` 交付）与卡 08（`08.1`–`08.5`）展示传递；未来若再提出内核枚举修改，须单独走复核与验证门禁 |
| **冲突 3** | [`未完成与独立登记清单.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/未完成与独立登记清单.md) 表 1 `L41`（`GAP-M1-03`）与表 5 `L93`（`M1-D3`） | `36,546 B` / `179` 行 / `9BEF841C5C6C022388D7732BA3A92EBD2C3C85E8AFB21F5024D573439ADCEA60` | 记 `M1-D3` 选 A 为「`stats.py` 小版修复与消费层双字段单测通过」 | 冻结原件哈希不变，由 [`docs/m2-s6-decisions-239-addendum.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-decisions-239-addendum.md) 明确 `GAP-M1-03` / `M1-D3` 在 `M2-S6` 的验收目标为「消费层双字段/适用性透传契约 + 单测通过且 `stats.py` 零改动」 |

### 2.3 `quantstudio/delivery/stats.py` 源码机理实证（只读核验）

1. **枚举常量（`stats.py:376–378`）**：`_SYNC_UNKNOWN = "UNKNOWN"`、`_SYNC_NA = "NOT_APPLICABLE"`。
2. **输出记录结构（`stats.py:620–649` `_sync_record`）**：每条 `item` 包含 `task`、`key`（7 元组）、`cloud_latest=None`、`cloud_comparison=_SYNC_UNKNOWN`（`L635`）、`health=_SYNC_UNKNOWN`、`reason_codes=[]` 等 `27` 个键；**输出项中不包含 `cloud_applicable` 字段**。
3. **规则读取与判定行为（`stats.py:800–806` 与 `L831–840`）**：
   - 仅当 `f.get("cloud_comparable") is True and basis and f.get("cloud_version")` 且 `upper` 与 `cloud` 同型时，将 `r["cloud_comparison"]` 置为 `"EQUAL"` / `"NEWER"` / `"OLDER"`（`L800–804`）；
   - **① 典型不适用情形**（`rule.get("cloud_applicable", True)` 为 `False` 且上游未触发 `L800–804`，`r["cloud_comparison"] == "UNKNOWN"`）：`L805` `if r["cloud_comparison"] != "EQUAL" and rule.get("cloud_applicable", True):` 判定为假，不向 `why`（`reason_codes`）写入 `"CLOUD_UNKNOWN"`，同时 `L837` 仅检查 `("NEWER", "OLDER")`，因此不会由云端比较把 `health` 置为 `"ATTENTION"`，但 `r["cloud_comparison"]` 保持默认值 `"UNKNOWN"`（`L635`）；
   - **② 异常冲突情形**（`rule.get("cloud_applicable", True)` 为 `False`，但上游事实仍满足 `L800–804` 导致 `r["cloud_comparison"] ∈ {"EQUAL", "NEWER", "OLDER"}`）：`L805` 仍跳过追加 `CLOUD_*` 到 `why`，但 `r["cloud_comparison"]` 仍会保留 `"EQUAL"`/`"NEWER"`/`"OLDER"`（且当其他维度导致 `why` 非空时，`L837` 对 `"NEWER"`/`"OLDER"` 仍会触发 `health = "ATTENTION"`）。该情形正是 §4.4 `NOT_APPLICABLE + (EQUAL|NEWER|OLDER) → CONFLICT` 冲突暴露行所要显式拦截并提示人工待核的边界。
4. **消费层痛点本质**：`diagnose_sync` 返回的 `{"items", "scope", "reads"}`（`L992`）已经保护了 `health` 与 `reason_codes` 不被 `cloud_applicable=False` 污染，但仅凭 `item` 本身无法区分「该表根本不适用云端比较（`cloud_applicable=False`）」与「该表适用云端比较但本次不可证（`cloud_applicable=True` 且 `cloud_comparison="UNKNOWN"`）」。因此消费层必须**显式结合同一对象/表/版本的权威 `cloud_applicable` 规则**做只读透传投影，既保留 `raw_cloud_comparison` 原值不篡改，又输出明确的适用性标记与中文语义脚注。

---

## 三、前置核对结论、`08-live-status.md` 选型与不阻塞 `M2` 收口论证

### 3.1 前置核对结论（均于 `2026-12-18` 本地只读实测）

| 核对维度 | 依据文件 / 工具实测 | 结论 |
|---|---|---|
| **X3 独占写锁状态** | [`WM01-ruling.txt`](file:///D:/miniQMT策略实盘/QuantStudio/.scratch/mcp-duckdb-watermark-sync/coordination/WM02-WM01-release-20261215/WM01-ruling.txt)（`509 B` / `B570F4253B97A07BCB2147BD820D59A5D7BE2F4084552A509CBB7E5C64CBA6A5`）；`coordination/` 最新至 `WM03-J7-N9-20261218` | X3 对 `stats.py` / `test_delivery_stats.py` 的独占锁已于 `2026-12-15 14:59` 随 `eb25b467` 释放，无新增 X3 锁；且本方案对两文件零改动，完全无锁碰撞 |
| **节点 24 域归属** | [`session-attribution.json`](file:///D:/miniQMT策略实盘/QuantStudio/docs/evidence/session-attribution.json)（`2,979 B` / `68` 行 / `BD0118366B2255123B58CBB622DF00839BC1DEF7A0DDE03C7BAECD204C56A466`）`L47–58` | `antigravity-web-three-end-sync`（节点 24）已明确承接 `quantstudio/delivery/` 与 `tests/test_delivery_`，新增两代码/测试路径完全落在已授权域内 |
| **目标路径干净度** | `git status --porcelain` 与磁盘存在性探测（`HEAD = 3bd77f61`） | `stats.py` 与 `tests/test_delivery_stats.py` 状态为空；拟新增文件 `quantstudio/delivery/g2_pass_through.py` 与 `tests/test_delivery_g2_pass_through.py` 在主仓均不存在 |
| **三端机检兼容性** | [`scripts/check_three_end_parity_inventory.py`](file:///D:/miniQMT策略实盘/QuantStudio/scripts/check_three_end_parity_inventory.py) `L157–240` | 该机检枚举 `cli_scripts`/`cli_subcommands`/`resolve_cli.py`/`pyqt_tabs`/`web` 路由/服务，**不枚举 `quantstudio/delivery/*.py` 内部模块**，不会引起 `144/144` 清单漂移 |
| **接口规范锚点** | [`interface.md`](file:///D:/miniQMT策略实盘/QuantStudio/.scratch/mcp-duckdb-watermark-sync/review-01-acceptance/interface.md)（`6,682 B` / `51` 行 / `69208A48052E056C41970FF2C6D4BA934E8ECDCF8DCBA07F70DFE7BFBBC92E27`） | 消费契约（`items`/`reads`/`scope`、7 元组键序、未知态与展示要求）核对清晰 |

### 3.2 `issues/08-live-status.md` L11 权属文案处置（明确选 **`b`**）

- **现状核实**：[`issues/08-live-status.md`](file:///D:/miniQMT策略实盘/QuantStudio/.scratch/mcp-duckdb-watermark-sync/issues/08-live-status.md)（`2,766 B` / `36` 行 / `07141C5156330B5937582E6987CBD568CB756CD972CAE9104CD776F7ED6C4948`）`L11` 现文为：
  `分工　节点23负责三端展示、CLI 命令及服务适配。Codex 提供状态事实与独立复验。`
- **裁定冲突**：依据 `v128` 裁定账本 [`/decisions/230`](file:///D:/miniQMT策略实盘/QuantStudio/docs/handoff/dispatch-decision-ledger-20261216-v128.json#L8676)（`U-20261213-DELIVERY-OWNER-AND-NODE24-REG`）与 [`/decisions/231`](file:///D:/miniQMT策略实盘/QuantStudio/docs/handoff/dispatch-decision-ledger-20261216-v128.json#L8785)（`U-20261213-361-N24-TASK-REASSIGN-AND-DELIVERY-5PATHS`），该职责已调整为**节点 24（Antigravity「Web 页面和三端一致专属会话」）执行，DSH 侧节点 23 仅负责审核**。
- **本方案明确选择 `b`（留待卡 08 开卡时由所属线修正）**：
  1. **选择理由**：`.scratch/mcp-duckdb-watermark-sync/issues/` 属于 `W3` 九卡工作包目录（且 `08-live-status.md` 与 `plan.json` 由该线及总调度协调维护）；本线未获得对该工作包文件的写授权，遵守边界纪律不越界改动他线工作包。
  2. **责任方与交接机制**：责任方为**卡 08 开卡所属线（水位线九卡治理/调度协调方，节点 24 开卡时发起核对申请）**；交接要求已正式写入本方案及 [`docs/m2-s6-decisions-239-addendum.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-decisions-239-addendum.md) §三——卡 08 正式开卡准入前，必须先将 `issues/08-live-status.md` L11 修正为「节点 24 执行三端展示、CLI 命令及服务适配；DSH 节点 23 审核；Codex 提供状态事实与独立复验」。

### 3.3 范围与「明确不做」清单

- **本轮 `M2-S6`（Step ③）交付范围**：
  1. [`quantstudio/delivery/g2_pass_through.py`](file:///D:/miniQMT策略实盘/QuantStudio/quantstudio/delivery/g2_pass_through.py)（纯新增：消费层只读适配 / 双字段透传契约模块）；
  2. [`tests/test_delivery_g2_pass_through.py`](file:///D:/miniQMT策略实盘/QuantStudio/tests/test_delivery_g2_pass_through.py)（纯新增：`17` 个编号验收单测 `T7-01`–`T7-17`）；
  3. [`docs/m2-s6-g2-pass-through-design.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-g2-pass-through-design.md)（本方案，纳入对应提交）；
  4. [`docs/m2-s6-decisions-239-addendum.md`](file:///D:/miniQMT策略实盘/QuantStudio/docs/m2-s6-decisions-239-addendum.md)（口径对齐增补件，纳入对应提交）。
- **明确不做什么（严禁越界）**：
  - 不修改 `quantstudio/delivery/stats.py`、`tests/test_delivery_stats.py` 与 `quantstudio/delivery/__init__.py`（避免 `quantstudio/delivery/__init__.py` 变更影响已有导出面）；
  - 不做 GUI（`task_tab.py` / `db_helper.py`）、CLI、Web（`daemon_svc.py` / Vue 页面）的实页接线与实页联调；
  - 不预做卡 08（`08.1`–`08.5`）的实时刷新、断线/锁冲突联调、真实读取器接入与验证技能；
  - 不修改 `26-SDD-全流程数据同步与质量闭环规范.md`、`spec.md v1.0`、`M2 立项表`、`未完成与独立登记清单.md`、`issues/08-live-status.md` 与 `/decisions` 账本；
  - 不修改策略源码、阈值、`pyproject.toml`、Rust 代码，不操作 daemon，不写入交易仓，不执行 `git push`。

### 3.4 「不阻塞 `M2` 收口」论证与卡 08 留门边界

1. **当前 `M2` 拓扑**：`M2` 7 项结构任务中 `RFP-M2-001` 与 `M2-S1`–`M2-S5` 已全部通过验收并合入本地 `main`（`3bd77f61`），仅余 `M2-S6` 一项。
2. **卡 08 外部依赖现实**：[`08-live-status.md`](file:///D:/miniQMT策略实盘/QuantStudio/.scratch/mcp-duckdb-watermark-sync/issues/08-live-status.md) 为 `ready-for-agent`（[`plan.json`](file:///D:/miniQMT策略实盘/QuantStudio/.scratch/mcp-duckdb-watermark-sync/plan.json) `blocked_by: ["01"]`），但其开卡尚需核对全局工作树、补充 `26-SDD` 变更、经过 ZCode 审核与用户单卡批准，目前并无排期。
3. **解耦闭环可行性**：`M2-S6` 的本质契约问题在于——在不修改 `stats.py` 核心枚举的前提下，定义并验证「`diagnose_sync` 输出项 + 权威 `cloud_applicable` 规则快照 → 双字段透传与稳定语义脚注」的唯一消费层转换规则。该模块完全无 I/O、无页面/服务耦合，可在干净隔离分支中通过 17 个编号单元测试、`stats.diagnose_sync` 只读集成单测及双层 `E_iso`（`net_added=0`）独立完成验收，使 `M2` 顺利达成 7/7 闭合，随后按裁定另行审批开启双仓推送与交易仓同步窗口。
4. **卡 08 留门边界**：当卡 08 后续按正式审批门启动时，只需由三端（GUI/CLI/Web）直接调用 `quantstudio.delivery.g2_pass_through.project_diagnose_sync_result(...)` 消费 `diagnose_sync` 结果，再专项验收 `08.1`–`08.5` 实页呈现、5 秒时效、异常状态提示与缓存证据即可，无需重新设计 G2 透传契约。

---

## 四、消费层只读适配 / 双字段透传契约设计（`quantstudio/delivery/g2_pass_through.py`）

### 4.1 公开常量与函数接口

```python
CONTRACT_VERSION = "m2-s6-g2-pass-through.v1"
VALID_RAW_CLOUD_COMPARISONS = frozenset({"UNKNOWN", "EQUAL", "NEWER", "OLDER"})
VALID_APPLICABILITY_STATUSES = frozenset({"APPLICABLE", "NOT_APPLICABLE", "UNKNOWN"})
VALID_DISPLAY_CLOUD_COMPARISONS = frozenset(
    {"EQUAL", "NEWER", "OLDER", "UNKNOWN", "NOT_APPLICABLE", "CONFLICT"}
)
VALID_VERSION_CONSISTENCIES = frozenset({"UNIFORM", "PARTIAL", "MIXED", "UNSPECIFIED"})


def project_cloud_comparison_item(
    item: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    applicability_rules: Mapping[Any, Any] | None = None,
    rule_snapshot_version: str | None = None,
) -> dict[str, Any]:
    """对单条 diagnose_sync item 执行只读 G2 双字段透传投影（纯函数、无副作用）。"""


def project_diagnose_sync_result(
    diagnosis: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    applicability_rules: Mapping[Any, Any] | None = None,
    rule_snapshot_version: str | None = None,
) -> dict[str, Any]:
    """对 diagnose_sync 完整返回字典执行批量只读投影，在 items[*]['cloud_g2'] 挂载投影结果。"""
```

### 4.2 输入契约与权威 `cloud_applicable` 规则解析（Fail-Closed，严禁反推）

1. **诊断输入解析**：
   - `item` 为 `diagnose_sync(...)["items"]` 中的单条映射；`diagnosis` 为包含 `"items"`（`Sequence[Mapping]`）的 `diagnose_sync` 返回字典（其余顶层键如 `"scope"`、`"reads"` 原样深拷贝透传）。
   - 从 `item.get("key")` 校验 7 元组身份键 `(profile, source, table, freq, generation, cutover_id, tz)`（或等长列表，校验后规范记录为 `tuple`；若 `key` 缺失、非长度为 7 的序列、或 `table = key[2]` 非非空字符串，则判定身份不可解，记录 `INVALID_ITEM_KEY`，后续按规则缺失态处理）。
2. **显式权威规则来源（仅认以下两条显式入参，任选或同时传入）**：
   - **`policy` 载体**：`policy["tables"][table]` 映射内的 `"cloud_applicable"` 键；可选版本字段为 `policy.get("rule_snapshot_version")`（或 `"version"`）与 `policy["tables"][table].get("version")`（或 `"rule_snapshot_version"`）；若顶层版本与表级版本同时存在且不等，判为内部版本冲突（`RULE_VERSION_CONFLICT`）；
   - **`applicability_rules` 载体**：支持按完整 7 元组 `tuple(key)` 或字符串 `table` 键检索；每个条目值可为严格 `bool`，或包含 `"cloud_applicable"`（严格 `bool`）及可选 `"version"`/`"rule_snapshot_version"` 的映射（若 7 元组键与表名键同时存在且布尔值不等判 `RULE_CONFLICT`，版本不等判 `RULE_VERSION_CONFLICT`）；若传入非空顶层载体但本身不是 `Mapping`（或 `policy["tables"]` 存在但非 `Mapping`），判为 `INVALID` 载体。
3. **双源组合裁决矩阵（`G2`）与缺失/冲突 Fail-Closed 为 `UNKNOWN`**：
   - **不得沿用默认 `True`**：与 `stats.py:805`（`rule.get("cloud_applicable", True)`）不同，消费层适配模块**绝不把缺少 `"cloud_applicable"` 键猜成 `True`**；
   - **四态单源判定**：每个已提供载体独立产出以下之一：
     - `VALID(bool)`：成功解析到严格 `bool`（`type(val) is bool`）且无内部冲突；
     - `MISSING`：载体未提供（`None`）或载体中未登记该表/对象（含 `policy["tables"]` 中缺 `table`）；
     - `INCOMPLETE`：载体已登记该表/对象映射，但显式缺少 `"cloud_applicable"` 键；
     - `INVALID`：值非严格 `bool`（如 `0`/`1`/`"false"`/`None`）、载体类型非法（非 `Mapping`）、版本字段非法（非非空字符串）、或单源内部值/版本自冲突。
   - **同时传入 `policy` 与 `applicability_rules` 时的组合规则**：
     - ① **一票 `INVALID` 否决**：任一源状态为 `INVALID`，**即使另一源为 `VALID(bool)`，一律 Fail-Closed 判 `UNKNOWN`**（保留 `INVALID` 原因码，绝不静默吞错）；
     - ② **双源均 `VALID(bool)`**：同值 → 采纳，`rule_source="policy+applicability_rules"`，无冲突 notes；异值 → Fail-Closed `UNKNOWN`（`rule_source="conflict"`，`diagnostic_notes` 含 `"RULE_CONFLICT"`）；
     - ③ **恰有一源 `VALID(bool)`，另一源为 `MISSING` 或 `INCOMPLETE`（单源缺失/缺键）** → 唯一有效源胜出，`rule_source` 精确记为实际命中的单源（`"policy"` 或 `"applicability_rules"`），并在 `diagnostic_notes` 强制显式留痕降级来源原因码：
       - `policy` 有效 + `applicability_rules` 缺表 → `("APPLICABILITY_RULES_MISSING",)`；
       - `policy` 缺表 + `applicability_rules` 有效 → `("POLICY_RULE_MISSING",)`；
       - `policy` 有效 + `applicability_rules` 命中缺键 → `("APPLICABILITY_RULES_KEY_MISSING",)`；
       - `policy` 命中缺键 + `applicability_rules` 有效 → `("POLICY_APPLICABILITY_KEY_MISSING",)`；
     - ④ **双源均非 `VALID(bool)`（双缺失 / 双缺键 / 一缺失一缺键）** → Fail-Closed `UNKNOWN`，合并并保留双方细因码（如 `RULE_SOURCE_MISSING`、`RULE_MISSING`、`APPLICABILITY_KEY_MISSING`）。
4. **跨源版本一致性校验（`G3`，不依赖是否显式传入 `rule_snapshot_version`）**：
   - 校验并收集本次参与判定的全部非空版本：`v_arg`（显式传入的 `rule_snapshot_version`）、`v_policy`（`policy` 顶层/表级版本）、`v_rules`（`applicability_rules` 命中条目版本）；所有版本均须为非空 `str`（否则记 `"INVALID_RULE_VERSION"` 并判 `UNKNOWN`）；
   - **即使调用方未显式传 `rule_snapshot_version`（为 `None`），只要已收集的非空版本集合基数 `>= 2`（例如 `policy` 版本为 `"v1"` 而 `applicability_rules` 版本为 `"v2"`）**，即构成跨源版本冲突：**一律 Fail-Closed 判 `cloud_applicable = None`、`cloud_applicability_status = "UNKNOWN"`、`rule_source = "conflict"`、`rule_snapshot_version = None`**，并在 `diagnostic_notes` 记入 `"RULE_VERSION_CONFLICT"`；
   - 当版本集合基数 `== 1` 时，`rule_snapshot_version` 记为该唯一版本号；集合为空时为 `None`。
5. **严禁反推红线**：函数实现严格不以 `item.get("cloud_comparison")`、`item.get("reason_codes")`、`item.get("health")`、`item.get("outside_session")` 作为推断 `cloud_applicable` 的依据。

| 规则解析情况 | `cloud_applicable` | `cloud_applicability_status` | `rule_source` | `diagnostic_notes` 典型码 |
|---|---|---|---|---|
| 唯一且显式为 `True`（另一源或缺失/缺键） | `True` | `"APPLICABLE"` | `"policy"` / `"applicability_rules"` / `"policy+applicability_rules"` | `()` 或单源缺失/缺键留痕码 |
| 唯一且显式为 `False`（另一源或缺失/缺键） | `False` | `"NOT_APPLICABLE"` | `"policy"` / `"applicability_rules"` / `"policy+applicability_rules"` | `()` 或单源缺失/缺键留痕码 |
| `item["key"]` 畸形或 `table` 为空 | `None` | `"UNKNOWN"` | `"unresolved"` | `("INVALID_ITEM_KEY",)` |
| `policy` 与 `applicability_rules` 均未提供/非映射 | `None` | `"UNKNOWN"` | `"missing"` | `("RULE_SOURCE_MISSING",)` |
| 规则载体中查无该对象/表 | `None` | `"UNKNOWN"` | `"missing"` | `("RULE_MISSING",)` |
| 表命中但缺少 `"cloud_applicable"` 键 | `None` | `"UNKNOWN"` | `"incomplete"` | `("APPLICABILITY_KEY_MISSING",)` |
| 值非严格 `bool` | `None` | `"UNKNOWN"` | `"invalid"` | `("INVALID_APPLICABILITY_TYPE",)` |
| 两源或键值粒度冲突 / 版本冲突 | `None` | `"UNKNOWN"` | `"conflict"` | `("RULE_CONFLICT",)` / `("RULE_VERSION_CONFLICT",)` |

### 4.3 单条投影输出字段表（共 13 个固定键）

| 键名 | 类型 | 取值域 / 约束 | 说明 |
|---|---|---|---|
| `contract_version` | `str` | 固定 `"m2-s6-g2-pass-through.v1"` | 消费层透传契约版本号 |
| `task` | `Any` | 原样深拷贝自 `item.get("task")` | 任务显示名称 |
| `key` | `tuple \| Any` | 7 元组转 `tuple`，非法时原样保留深拷贝 | 七项身份键 |
| `raw_cloud_comparison` | `Any` | **原样保留** `item.get("cloud_comparison")`（含 `"UNKNOWN"`、`None` 或异常值，**严禁静默改写**） | 源字段审计锚点 |
| `cloud_applicable` | `bool \| None` | `True \| False \| None` | 权威规则解析后的显式适用性 |
| `cloud_applicability_status` | `str` | `"APPLICABLE" \| "NOT_APPLICABLE" \| "UNKNOWN"` | 三态适用性枚举 |
| `display_cloud_comparison` | `str` | `"EQUAL" \| "NEWER" \| "OLDER" \| "UNKNOWN" \| "NOT_APPLICABLE" \| "CONFLICT"` | 供 GUI/CLI/Web 统一展示的派生状态 |
| `display_label_zh` | `str` | 固定映射中文短标签（见 4.4 真值表） | 界面/命令行统一展示文本 |
| `footnote_code` | `str \| None` | `None` 或固定脚注编码（见 4.4 真值表） | 供前端/自动化断言的稳定编码 |
| `footnote_zh` | `str \| None` | `None` 或确定性中文语义说明脚注 | 给用户看的原值说明与边界提示 |
| `rule_source` | `str` | `"policy" \| "applicability_rules" \| "policy+applicability_rules" \| "missing" \| "incomplete" \| "invalid" \| "conflict" \| "unresolved"` | 本次适用性裁决来源 |
| `rule_snapshot_version` | `str \| None` | 显式入参或规则附带版本（未提供时为 `None`） | 规则版本追踪标识 |
| `diagnostic_notes` | `tuple[str, ...]` | 按固定顺序排列的非空原因码元组 | 辅助排查规则/源值异常 |

### 4.4 状态转移与脚注真值表（完整覆盖，无未定义组合）

| `cloud_applicability_status` | `raw_cloud_comparison` | `display_cloud_comparison` | `display_label_zh` | `footnote_code` | `footnote_zh` |
|---|---|---|---|---|---|
| **`NOT_APPLICABLE`**（`False`） | `"UNKNOWN"`（**G2 核心场景**） | `"NOT_APPLICABLE"` | `"不适用云端比较"` | `"G2_NOT_APPLICABLE_RAW_UNKNOWN"` | `"本表规则声明不适用云端比较（cloud_applicable=False）；源 diagnose_sync 返回 raw_cloud_comparison=\"UNKNOWN\" 已原样保留，不视为云端缺失或异常。"` |
| **`NOT_APPLICABLE`**（`False`） | `"EQUAL"` / `"NEWER"` / `"OLDER"` | `"CONFLICT"` | `"规则不适用但存在云端比较值（待核）"` | `"G2_NOT_APPLICABLE_RAW_COMPARED_CONFLICT"` | `"规则声明不适用云端比较，但源 raw_cloud_comparison 为已比较状态；已保留原值，请核对配置或事实来源。"` |
| **`NOT_APPLICABLE`**（`False`） | 缺失（`None`）或非法的其他字符串 | `"NOT_APPLICABLE"` | `"不适用云端比较（源字段异常）"` | `"G2_NOT_APPLICABLE_RAW_INVALID"` | `"规则声明不适用云端比较，但源 raw_cloud_comparison 缺失或不在合法枚举内；已原样保留。"`（并记 `RAW_CLOUD_COMPARISON_INVALID`） |
| **`APPLICABLE`**（`True`） | `"EQUAL"` | `"EQUAL"` | `"云端与本地一致"` | `None` | `None` |
| **`APPLICABLE`**（`True`） | `"NEWER"` | `"NEWER"` | `"云端存在更新数据"` | `None` | `None` |
| **`APPLICABLE`**（`True`） | `"OLDER"` | `"OLDER"` | `"云端落后于本地上界"` | `None` | `None` |
| **`APPLICABLE`**（`True`） | `"UNKNOWN"` | `"UNKNOWN"` | `"云端比较未知"` | `"CLOUD_COMPARISON_UNKNOWN_WHILE_APPLICABLE"` | `"规则声明适用云端比较，但本次未能取得可证云端比较结论（raw_cloud_comparison=\"UNKNOWN\"），请按未知态待核。"` |
| **`APPLICABLE`**（`True`） | 缺失（`None`）或非法的其他字符串 | `"UNKNOWN"` | `"云端比较未知（源字段异常）"` | `"CLOUD_COMPARISON_INVALID_RAW"` | `"规则声明适用云端比较，但源 raw_cloud_comparison 缺失或不在合法枚举内；已原样保留并按未知态处理。"`（并记 `RAW_CLOUD_COMPARISON_INVALID`） |
| **`UNKNOWN`**（`None`：缺失/缺键/类型错/冲突） | 任意合法值或异常值 | `"UNKNOWN"` | `"云端适用性未知（待核规则）"` | `"APPLICABILITY_RULE_UNRESOLVED"` | `"权威 cloud_applicable 规则缺失、未显式声明或存在冲突，禁止反推适用性；已原样保留 raw_cloud_comparison 并按未知态待核。"` |

### 4.5 批量投影、输入协议校验（`G4`）、混合版本聚合（`G3`）与不可变性约束

1. **顶层输入协议校验（`G4` Fail-Fast）**：
   - `project_cloud_comparison_item`：`item` 必须为 `Mapping`，否则抛 `TypeError`；`rule_snapshot_version` 若非 `None`，必须为非空 `str`（去除空白后非空），否则抛 `ValueError`；
   - `project_diagnose_sync_result`：`diagnosis` 必须为 `Mapping`，否则抛 `TypeError`；必须包含 `"items"` 键，否则抛 `ValueError`；`diagnosis["items"]` 必须为非字符串/非字节序列 `Sequence`（拒绝 `None`/`str`/`bytes`/`Mapping`/`int`），否则抛 `TypeError`；其中每个元素 `items[i]` 必须为 `Mapping`，否则抛 `TypeError`；`rule_snapshot_version` 校验同上；
   - 顶层 `scope` / `reads` 为可选透传键：若存在则 `copy.deepcopy` 保留，若缺失则不捏造。
2. **`project_diagnose_sync_result` 输出形态与 `cloud_g2_summary` 混合版本语义（`G3`）**：
   - 返回全新字典，保留输入顶层其它键（如 `scope`、`reads`）的 `copy.deepcopy` 副本；
   - `items` 为等长新列表，每个元素 `out_item` 为原 `item` 的 `copy.deepcopy` 副本（**保留 `out_item["cloud_comparison"]` 原值不动**），并在新增独立键 `out_item["cloud_g2"]` 挂载 `project_cloud_comparison_item(...)` 的返回字典；
   - 顶层附带只读摘要键 `"cloud_g2_summary"`：
     ```python
     {
         "contract_version": CONTRACT_VERSION,
         "total_items": len(out_items),
         "by_applicability": {"APPLICABLE": ..., "NOT_APPLICABLE": ..., "UNKNOWN": ...},
         "by_display": {"EQUAL": ..., "NEWER": ..., "OLDER": ..., "UNKNOWN": ..., "NOT_APPLICABLE": ..., "CONFLICT": ...},
         "rule_snapshot_version": str | None,      # 仅 version_consistency == "UNIFORM" 时为唯一版本，否则 None
         "rule_snapshot_versions": list[str],      # 去重排序后的全部已解析非空版本
         "version_consistency": str,               # "UNIFORM" | "PARTIAL" | "MIXED" | "UNSPECIFIED"
     }
     ```
   - `version_consistency` 四态语义：
     - `"UNIFORM"`：所有项均解析到同一个非空版本号（或 `items` 为空且显式传入合法 `rule_snapshot_version`）；此时 `rule_snapshot_version` 等于该唯一版本；
     - `"PARTIAL"`：仅存在 `1` 个非空版本号，但部分 `items` 的 `cloud_g2.rule_snapshot_version` 为 `None`（例如部分表缺失规则或冲突导致版本置 `None`）；此时顶层 `rule_snapshot_version` 为 `None`；
     - `"MIXED"`：`items` 间解析出 `>= 2` 个不同的非空版本号（例如表 A 为 `"v1"`、表 B 为 `"v2"`）；此时顶层 `rule_snapshot_version` 为 `None`；
     - `"UNSPECIFIED"`：全部项的 `rule_snapshot_version` 均为 `None` 且未显式传有效版本（含 `items` 为空且未传版本）。
3. **只读、不可变与确定性**：
   - 不得修改入参 `item`、`diagnosis`、`policy`、`applicability_rules`（包括嵌套列表/字典）；
   - 不读取环境变量密钥、不读写磁盘/数据库、不发起网络请求、不启停进程或线程、不依赖系统时钟或随机源；同输入重复调用产出逐字段逐顺序一致。

---

## 五、验收单元测试设计（`tests/test_delivery_g2_pass_through.py`）

新建独立测试文件 [`tests/test_delivery_g2_pass_through.py`](file:///D:/miniQMT策略实盘/QuantStudio/tests/test_delivery_g2_pass_through.py)，全部运行在内存隔离夹具上，零触碰生产库、配置密钥或既有 `stats.py` 基线测试：

| 用例编号 | 覆盖场景与输入构造 | 核心硬断言 |
|---|---|---|
| **`T7-01`** | **G2 核心场景**：`cloud_applicable=False` + 源 `cloud_comparison="UNKNOWN"`（分别以 `policy` 与 `applicability_rules` 两条路径验证） | `raw_cloud_comparison == "UNKNOWN"`、`cloud_applicable is False`、`cloud_applicability_status == "NOT_APPLICABLE"`、`display_cloud_comparison == "NOT_APPLICABLE"`、`footnote_code == "G2_NOT_APPLICABLE_RAW_UNKNOWN"`、中文脚注非空且提及原值保留 |
| **`T7-02`** | **正常适用已比较场景（参数化 3 例）**：`cloud_applicable=True` + `raw ∈ {"EQUAL", "NEWER", "OLDER"}` | `cloud_applicable is True`、`cloud_applicability_status == "APPLICABLE"`、`raw_cloud_comparison == display_cloud_comparison == raw`、`footnote_code is None`、`footnote_zh is None` |
| **`T7-03`** | **真适用但结果未知**：`cloud_applicable=True` + `raw="UNKNOWN"` | `display_cloud_comparison == "UNKNOWN"`、`footnote_code == "CLOUD_COMPARISON_UNKNOWN_WHILE_APPLICABLE"`，严格区分于 `T7-01` |
| **`T7-04`** | **规则不适用却出现比较值冲突（参数化 3 例）**：`cloud_applicable=False` + `raw ∈ {"EQUAL", "NEWER", "OLDER"}` | `raw_cloud_comparison == raw`（原值不被改写）、`display_cloud_comparison == "CONFLICT"`、`footnote_code == "G2_NOT_APPLICABLE_RAW_COMPARED_CONFLICT"` |
| **`T7-05`** | **规则源或目标表缺失**：`policy=None, applicability_rules=None` 及 `policy={"tables": {}}` | `cloud_applicable is None`、`cloud_applicability_status == "UNKNOWN"`、`display_cloud_comparison == "UNKNOWN"`、`footnote_code == "APPLICABILITY_RULE_UNRESOLVED"`、`diagnostic_notes` 含 `"RULE_SOURCE_MISSING"` / `"RULE_MISSING"` |
| **`T7-06`** | **显式缺键与非严格 bool 值（参数化）**：`policy={"tables": {tbl: {}}}`（缺少 `"cloud_applicable"`）及值为 `"false"`、`0`、`1`、`None` | `cloud_applicable is None`、`cloud_applicability_status == "UNKNOWN"`（**证实绝不退回 `stats.py:805` 的隐式 `True` 默认值**）、`diagnostic_notes` 含 `"APPLICABILITY_KEY_MISSING"` 或 `"INVALID_APPLICABILITY_TYPE"` |
| **`T7-07`** | **规则间冲突**：① `policy` 为 `True` 且 `applicability_rules` 为 `False`；② `applicability_rules` 中 7 元组键与表名键布尔值冲突 | `cloud_applicable is None`、`cloud_applicability_status == "UNKNOWN"`、`rule_source == "conflict"`、`diagnostic_notes` 含 `"RULE_CONFLICT"`，且 `raw_cloud_comparison` 原样保留 |
| **`T7-08`** | **规则快照版本冲突**：传入 `rule_snapshot_version="v2"` 与规则内 `"version": "v1"` 不一致 | `cloud_applicable is None`、`cloud_applicability_status == "UNKNOWN"`、`diagnostic_notes` 含 `"RULE_VERSION_CONFLICT"` |
| **`T7-09`** | **严禁反推防线**：无规则输入下，构造 `item` 含 `reason_codes=["CLOUD_UNKNOWN"]`、`health="OK"`、或 `cloud_comparison="EQUAL"` | 一律不得从上述字段反推，`cloud_applicable is None`、`cloud_applicability_status == "UNKNOWN"`、`display_cloud_comparison == "UNKNOWN"` |
| **`T7-10`** | **畸形 `key` 与非法 `cloud_comparison`**：`key` 仅 3 元组、及 `cloud_comparison=None` / `"UNSUPPORTED_VAL"` | `raw_cloud_comparison` 原样等于传入值、`diagnostic_notes` 分别命中 `"INVALID_ITEM_KEY"` / `"RAW_CLOUD_COMPARISON_INVALID"`，整体 fail-closed 不抛未捕获异常 |
| **`T7-11`** | **不可变性与零 mutate 验证**：对 `diagnosis`、`policy`、`applicability_rules` 做调用前 `deepcopy` 快照；调用后修改返回字典的 `items[0]` 与 `cloud_g2` | 传入的三份原始对象与调用前快照逐层完全相等；修改返回值不影响入参及其他重跑结果 |
| **`T7-12`** | **确定性与重复调用一致**：对包含 4 种场景的 `diagnosis` 连续调用 5 次 `project_diagnose_sync_result` | 5 次输出结构、键序、字符串与摘要完全相等 |
| **`T7-13`** | **对接真实 `stats.diagnose_sync` 只读联调（零改 `stats.py`）**：使用内存 `read_facts` 实调 `stats.diagnose_sync`（包含 `cloud_applicable=False` 的任务 A 与 `cloud_applicable=True` 且一致的任务 B），再交由 `project_diagnose_sync_result` 投影 | 确认 `stats.diagnose_sync` 原样输出中任务 A `cloud_comparison == "UNKNOWN"`、`reason_codes == []`、`health == "OK"`；投影后任务 A `cloud_g2.raw_cloud_comparison == "UNKNOWN"`、`display_cloud_comparison == "NOT_APPLICABLE"`，任务 B `display_cloud_comparison == "EQUAL"`，证明两层契约无缝咬合 |
| **`T7-14`** | **新模块无副作用静态边界（AST 校验）** | 使用 `ast.parse` 扫描新增模块 `quantstudio/delivery/g2_pass_through.py` 源码：确认仅导入允许的标准库（`collections.abc`/`copy`/`typing`），不导入 `duckdb`/`sqlite3`/`subprocess`/`socket`/`urllib`/`requests`/`os`/`pathlib`/`quantstudio.pipeline`/`quantstudio.backtest`、不调用 `open`/`os.system`/`Popen`（注：`stats.py` 与 `test_delivery_stats.py` 零改动由 Git diff 与 SHA-256 哈希对照独立证明） |
| **`T7-15`** | **双源组合「单源缺失/缺键」与一票 `INVALID` 否决（`G2`）** | 覆盖 4 组组合：① `policy` 有效 + `applicability_rules` 缺表（`rule_source=="policy"`, 含 `APPLICABILITY_RULES_MISSING`）；② `policy` 缺表 + `applicability_rules` 有效（`rule_source=="applicability_rules"`, 含 `POLICY_RULE_MISSING`）；③ 一源有效 + 另一源命中但缺 `"cloud_applicable"` 键（双向分别断言 `APPLICABILITY_RULES_KEY_MISSING` / `POLICY_APPLICABILITY_KEY_MISSING`）；④ 一源有效 + 另一源值非严格 `bool` 或源内自冲突 → 必须 Fail-Closed 判 `UNKNOWN`，绝不回退有效单源 |
| **`T7-16`** | **跨源版本冲突（未显式传参时）与 `summary` 混合版本聚合（`G3`）** | ① 不传 `rule_snapshot_version`（默认 `None`），`policy` 带 `"version": "v1"` 而 `applicability_rules` 带 `"version": "v2"` → Fail-Closed 判 `UNKNOWN` + `RULE_VERSION_CONFLICT` + `rule_snapshot_version is None`；② 分别验证 `project_diagnose_sync_result` 产出 `version_consistency` 四态：`UNIFORM`（`rule_snapshot_version == "v1"`）、`PARTIAL`（表 A 有 `"v1"` + 表 B 缺失版本 → 顶层 `rule_snapshot_version is None`）、`MIXED`（表 A `"v1"` + 表 B `"v2"` → `rule_snapshot_versions == ["v1", "v2"]`、`rule_snapshot_version is None`）、`UNSPECIFIED`（全无版本） |
| **`T7-17`** | **`diagnosis` / `item` 顶层畸形与参数校验（`G4`）** | 参数化验证：`diagnosis` 非 `Mapping`（`list`/`None`）抛 `TypeError`；缺 `"items"` 键抛 `ValueError`；`diagnosis["items"]` 为 `str`/`bytes`/`dict`/`None` 抛 `TypeError`；`diagnosis["items"][0]` 非 `Mapping` 抛 `TypeError`；`item` 非 `Mapping` 抛 `TypeError`；`rule_snapshot_version=""` 或非 `str` 抛 `ValueError` |

---

## 六、铁律 18 纯增益判型与铁律 21/22 知识反哺检索留痕（`R1`）

### 6.1 铁律 18 前置三审计与判型声明

1. **是否影响其他功能**：**否**——本设计为纯新增只读投影模块，不改动 `stats.py`、`deliver`、`import_kernel.py`、`export_kernel.py` 或任何已有 GUI/CLI/Web 运行路径；所有既有接口输出与调用方行为 100% 保持原样。
2. **是否影响回测性能**：**否**——仅属于交付与状态诊断展示契约模块，完全不参与回测主循环。
3. **是否影响回测精度**：**否**——不触及行情、复权、因子或撮合任何数值逻辑。
- **修复判型**：**契约增量补齐型（零侵入纯增益）**——遵循 `/decisions/239` 保护卡 01 核心代码零回归风险，消除消费层将「规则不适用」与「真适用但不可证」混为一谈的语义盲区。

### 6.2 知识反哺检索留痕（`R1`）

严格依据 [`21-知识反哺留痕.md`](file:///D:/miniQMT策略实盘/QuantStudio/knowledge/iron-rules/21-知识反哺留痕.md) 与 [`22-知识反哺R1R4.md`](file:///D:/miniQMT策略实盘/QuantStudio/knowledge/iron-rules/22-知识反哺R1R4.md) 在 `QuantStudio/knowledge/**` 与辅助通用库 `knowleage_base` 对应域 MOC 执行实测检索：

- `知识反哺：[命中] 03-写前快照 / 18-纯增益审计 / 21-知识反哺留痕 / 22-知识反哺R1R4（knowledge/iron-rules/，2026-12-18）—— 严格先走书面方案与纯增益三审计；后续 Step ③ 在干净 LF 隔离 worktree 实施`
- `知识反哺：[命中] DB-2026-0015（knowledge/db/D4/DB-2026-0015.md，2026-12-18）—— 检索 stats.py 相关条目时命中：警示不得把配置差异与真实故障混为一谈并稀释真实异常信号；本方案据此采用显式三态适用性与未知态防反推规则`
- `知识反哺：[无命中] QuantStudio/knowledge/{contracts,db,ops,ptrade-deploy,qmt}（域：delivery g2_pass_through / cloud_applicable）与 knowleage_base/{06-数据与工具/MOC-数据与工具.md,12-客户运维/MOC-客户运维.md}，2026-12-18 —— 无卡 01 G2 消费层透传既有条目，待 Step ④ 验收时再按 R4 规范评定本轮沉淀或合法 N/A 理由`

---

## 七、Step ③ 隔离实施计划、Step ② 送审清单与回退方案

### 7.1 Step ③ 隔离实施与 Step ④ 验收执行计划（仅待 Step ② 通过后启动）

1. **隔离工作区与基点**：
   - 基点：`main = 3bd77f610047dd88236406e228ca02c7e160f996`（创建前先核主仓 `stats.py`、`test_delivery_stats.py` 与受保护文件 SHA-256）；
   - 隔离 worktree：`D:\miniQMT策略实盘\qs-rfp-m2-007-step3`（使用 `git worktree add -b rfp-m2-007-m2-s6-g2-pass-through ... 3bd77f61` 并在树内设 `core.autocrlf = false`，全部文件纯 LF 无 BOM）。
2. **拟新增 / 修改文件清单（严格纯新增，零改动既有文件）**：
   - 新增生产模块：`quantstudio/delivery/g2_pass_through.py`
   - 新增单元测试：`tests/test_delivery_g2_pass_through.py`
   - 纳管设计方案：`docs/m2-s6-g2-pass-through-design.md`（与主仓经 Step ② 审定版本逐字节一致）
   - 纳管口径增补件：`docs/m2-s6-decisions-239-addendum.md`（与主仓经 Step ② 审定版本逐字节一致）
   - **既有文件修改数：`0`**（`quantstudio/delivery/stats.py` 与 `tests/test_delivery_stats.py` 均零变动）。
   - 说明：`Commit A` 包含以上 4 份文件；通过 Step ③ 代码审核后，`Commit B` 落盘 `docs/evidence/rfp-m2-007-step4/` 实跑证据与 `MANIFEST`（同样先清点主仓未跟踪与脏态清单防盲区）。
3. **测试命令与预期结果**：
   - 专项单测：`pytest tests/test_delivery_g2_pass_through.py -v` → 预期 **`17` 个编号用例（`T7-01`–`T7-17`，含参数化子用例）全部 `PASSED`**；
   - 基线对照：`pytest tests/test_delivery_stats.py -q` → 预期相对基点 `3bd77f61` **零新增失败（维持原通过集与已有已知失败集零新增）**；
   - 三端机检：`python scripts/check_three_end_parity_inventory.py --source worktree` → 预期 **`all_passed = true`（`144/144`）**；
   - Step ④ 双层全量对照（`E_iso`）：基线 `L1 = 3bd77f61` vs 候选 `L2 = Commit A` 全量 `pytest` → 预期 **`net_added = 0`**，且 `S54` 核心集维持绝对零失败门槛，附 `pip_freeze` 校验与全 64 位 SHA-256 `MANIFEST`。

### 7.2 Step ② 独立审核送审清单一览

| 核查项 | 送审证明位置 |
|---|---|
| 引文及三处旧文 vs `/decisions/239` 精确路径/行号/哈希 | 本方案 §二（2.1–2.3）及独立增补件 `docs/m2-s6-decisions-239-addendum.md` |
| 四条红线逐条写入 + 基线零改动、零改码、零暂存 | 本方案 §一、`stats.py` / `test_delivery_stats.py` / 冻结 `v1.0` 原件 / `/decisions` 账本哈希前后逐位一致 |
| 输入/输出字段表、取值域、脚注、unknown 态与严禁反推规则 | 本方案 §四（4.1–4.5） |
| `issues/08-live-status.md` L11 明确二选一（选 `b`）与交接责任 | 本方案 §3.2 + 增补件 §三 |
| 17 例验收单测（含 `G2`/`G3`/`G4` 补正、`stats` 联调及新模块静态边界） | 本方案 §五（`T7-01`–`T7-17`） |
| 不阻塞 `M2` 收口论证、卡 08 留门边界与 Step ③ 隔离计划 | 本方案 §3.3、§3.4、§七 |
| 铁律 18 纯增益判型与 R1 知识反哺检索留痕 | 本方案 §六（6.1、6.2） |

### 7.3 回退方案

- Step ①/② 阶段无任何生产或测试代码进入仓库；如需中止或作废本方案，仅删除未跟踪的两份 `docs/m2-s6-*.md` 文档即可。
- Step ③/⑤ 合入主仓时（须先在 `3bd77f61` 打注解标签 `pre-rfp-m2-007-3bd77f61`）：由于 `M2-S6` 四份交付物全部为纯新增文件且零改动 `stats.py` 与既有三端入口，合入后若出现任何意外问题，执行单条 `git revert -m 1 <merge_commit>` 或回退至 `pre-rfp-m2-007-3bd77f61` 即可实现 **100% 无损、零残留回退**。
