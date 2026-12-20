# `RFP-M2-005`（`M2-S4` / `OI-06` / `T3`）：修复分级与响应机制（`T3 v1`）正式激活与可机检落地技术方案

| 属性 | 值 |
|---|---|
| 文档版本 | `v1.3`（响应 `2026-12-19 19:10:21` 用户批准登记 `SPEC-T3-TRACKER-EDGE-001` 及 `2026-12-19 21:26` 用户裁定：`PB-1` 退出 Phase B，改走 M2-S4 v1.3 常规流程按变更级 L2 同步补单元测试实施） |
| 提案编号 | `RFP-M2-005`（对应 `spec.md v1.0 ACTIVE §7.5 / §8 M2`、台账 `OI-06`、移交任务 `T3`） |
| 流程阶段 | **Step ③ 隔离 LF 复验修订版 `v1.2`（Step ② 已通过，复验通过后进 Commit A / Step ④）** |
| 上位基线 | [`spec.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/spec.md) `v1.0 ACTIVE`、`T3-FIX-SEVERITY-AND-RESPONSE-MECHANISM-20261209.md`、用户批复 `D2`（方案 B + `C1-2` + `C2-1` + P0 两段制 + `N13`） |
| 主仓基点 | `ade7024b9be16a969d4b73211187fe3a4cbb61d7`（`RFP-M2-004` Step ⑤ 批 A 合入后本地 `main`） |
| 归属与日期 | 节点 24（Web 页面和三端一致专属会话） / `2026-12-17`（北京时间） |

> **铁律 20 保温态强制声明（必须保留）**：本方案及后续 `M2-S4` 实施范围**仅限 Python 侧治理配置、合规检查脚本、激活台账与对应测试**，不含任何 `.rs` 文件或 Python↔Rust 语义对齐工作。项目铁律 20 当前处于保温状态（仅部分落地），**`M2-S4` 不承担铁律 20 落地义务，任何后续报告亦严禁宣称已满足铁律 20**。
>
> **禁词约束〔禁词定义〕**：除本行外，全文严禁出现「尽快」「及时」「适当」「视情况」「基本完成」「大致」「优化一下」「差不多」八个模糊词，所有响应与修复时限均采用具体分钟或小时数值。〔禁词定义〕

---

## 修订记录（`v1.0 → v1.1`）

| 审核条件 | 审核指摘摘要 | `v1.1` 闭合落点 |
|---|---|---|
| **`C1`** | `P2` `three_end_backfill` 只取 A 档 `72h`，而 `T3 §4.2` 为 A 档 `<= 72h` / B·C 档 `<= 168h` | `§3.2` 拆分为 `{"tier_a_state_machine": 72, "tier_bc_display_other": 168}` 显式分档 |
| **`C2`** | P0 段 1 止血回退 `30m` 不计入 `4h` 修复额度未写入 `tracker` 口径 | `§3.4` 补齐 `stage1_rollback` 与 `stage2_started_at` 字段定义及扣除规则（另增 `T3-08` 单测覆盖） |
| **`C3`** | `N13 ②`「等待用户授权」专列未列入新台账表头 Schema | `§3.5` 明确给出含 `等待用户授权` 专列的完整新台账表头与示例行（既有历史台账保持不改） |
| **`C4`** | `§3.5`「均经 `scripts/t3_sla_tracker.py` 实算校验通过」与脚本尚未存在矛盾 | `§3.5` 改为 Step ① 基于实录时间戳的手工预估，明确**待 Step ③ 落地 `scripts/t3_sla_tracker.py` 后实算复核方正式入账** |
| **`C5`** | `12` 例无逐例编号；`T3-20261216-001`（P2）标 `SHORT_WAIT_AUTH` 而 `T3` 原文未定 P2/P3 短期阈值 | `§3.2`/`§3.4`/`§3.5` 为 P2/P3 补充显式默认挂起阈值（P2 `240m` / P3 `1440m`）并标注属原文空白补充；新增 `§3.6` 逐例规格表 `T3-01`–`T3-12` |

### 修订记录（`v1.1 → v1.2`，响应 `2026-12-17 09:20` Step ③ 复核）

| 复核项 | 指摘摘要 | `v1.2` 闭合落点 |
|---|---|---|
| **`M1`** | `t3_sla_tracker.py` `//60` 截断导致 `120m59s` 未回拨 | `C1-2` 及全部 SLA 门槛改为按精确秒比较（`triage_delay_seconds > 120 * 60`） |
| **`M2`** | 存在 `stage1_rollback` 但缺 `stage2_started_at` 时 `fix_start` 回落 `clock_start` 把段 1 计入 240m | `§3.4` 明确：缺 `stage2_started_at` 时强制自 `stage1_rollback.completed_at` 起算；若显式给出且早于 `completed_at` 则抛 `ValueError` |
| **`M3`** | `C3-3` 数量抵消导致「删公开 `foo`、增 `bar`」漏判 | 取消数量抵消，改为非同名公开函数/公开类/子命令移除即命中 `C3-3`（需人工裁定） |
| **`M4`** | `C3-1` 对 `git restore --staged/-S` 豁免偏离 `§3.3 L90` 与 `T3 §2.2` | 删除豁免，全部 `git restore` 一律命中 `C3-1` |
| **`N1`** | `C3-4` 仅认 `pass`/注释，直删 `raise` 或改 `return` 会漏 | `§3.3` 与实现同步扩展：在受保护模块移除校验行且净校验减少（`len(added_checks) < len(removed_checks)`）必拦 |
| **`N2`** | `_generate_reminders` 未合并重叠 waits、恰满 4h 边界未定、`p0_continuous_market_window` 未进入计费判定 | 归并重叠 `auth_waits` 再生成提醒；明确恰满 4h 含端点（`cursor <= res`）；`level == "P0"` 盘中 `[09:15, 15:15]` 在工作日优先于工作窗按连续分钟计费 |
| **`R1`** | `§四` 仍写「待 Step ② 审核通过后」 | 更新为「Step ② 已通过，已完成隔离 LF 实施，复验通过后进 Commit A / Step ④」 |
| **`R2`** | `0m` / `0 分钟` 占位判据误杀真实零挂起 | `§3.2`/`§3.6` 与 `policy`/`validate_ledger_row` 收紧为：全列禁「未生效」占位，仅对执行列（`响应耗时`/`修复耗时`）拦截无实测时间戳佐证的裸 `0m`/`0 分钟`；真实无等待记录 `0m`/`0 分钟` 放行 |

### 修订记录（`v1.2 → v1.3`，响应 `2026-12-19 19:10:21` 与 `2026-12-19 21:26` 用户裁定 · M2-S4 `v1.3` / `SPEC-T3-TRACKER-EDGE-001`）

| 复核项 | 变更原因与范围 | `v1.3` 目标闭合落点与预期验证 |
|---|---|---|
| **`SPEC-T3-TRACKER-EDGE-001`** | 依据用户 `2026-12-19 19:10:21` 批准与 `2026-12-19 21:26` 裁定（退出 `triad` Phase B 试点，改走 M2-S4 `v1.3` 常规流程），闭合 M2-S4 Step ③ 复验（`2026-12-17 15:20`）两项非阻塞备注：① `_has_bare_zero` 未校验 `→` 两侧时间戳（`0m→待定` 可绕过）；② `fixed_dt < fix_start` 静默返回 `0.0`。 | 变更级 `L2`（向后兼容的防御性边界收紧，不改任何 SLA 阈值或对外契约）；由该线执行方按常规流程（不再使用 `triad` 隔离树）实施，范围仅限 `scripts/t3_sla_tracker.py`（约 45 行）并**同步补充单元测试**（在 `tests/test_m2_s4_t3_severity_activation.py` 增补 `0m→待定` 与负时长倒挂用例），不动 `config/t3_severity_policy.json`；提交标 `[SDD-SYNC: v1.3 SPEC-T3-TRACKER-EDGE-001]`，实跑 `PY311 -B -m pytest -p no:cacheprovider -v tests/test_m2_s4_t3_severity_activation.py`（记录 `post - baseline` 增量）。 |

---

## 一、铁律 18 纯增益判型与铁律 21/22 知识反哺检索留痕（`R1`）

### 1.1 铁律 18 判型与前置三审计

- **前置三审计**：
  1. 是否影响既有业务功能：否（仅新增独立配置、机检脚本、SLA 计算器、激活台账与专项单测，零修改运行期策略/引擎/Web/CLI/GUI 生产逻辑）；
  2. 是否影响回测性能：否（治理工具不进入回测主循环或数据采集路径）；
  3. 是否影响回测精度：否（零触及撮合、行情、因子或复权口径）。
- **判型结论**：**治理机制规范落地（纯审计增益）**。

### 1.2 知识反哺检索留痕（`R1`）

- `知识反哺：[命中] 01-六步流水线 / 03-写前快照 / 14-主仓同步trading（knowledge/iron-rules/，2026-12-17）—— 保持 Step ①→⑥ 独立审核门、禁止 reset --hard / stash create、合入主仓后触发交易仓同步门`
- `知识反哺：[命中] OPS-2026-0002（knowledge/ops/OPS-2026-0002.md，2026-12-17）—— 紧急修复仍须保留阶段④/⑤审批与事后审计留痕，不得借时限压力绕开审核门`
- `知识反哺：[命中] T3-FIX-SEVERITY-AND-RESPONSE-MECHANISM-20261209.md（r23-handover-three-end，2026-12-09）—— 复用已获 D2 批准的方案 B、C1-2、C2-1、P0 两段制、C3 四判据与 N13 三条款，及 Windows -c core.autocrlf=false 演练坑点`

---

## 二、现状分析与激活缺口（基于主仓 `ade7024b` 实测）

1. **前置规范已获批，但主仓可机检载体尚未落地**：
   - `T3-FIX-SEVERITY-AND-RESPONSE-MECHANISM-20261209.md` 已随用户 `D2` 裁定批准（方案 B + `C1-2` + `C2-1` + P0 两段制 + `N13` 三条款），但目前仅存于候选移交证据目录 `docs/evidence/web-agent/n23-review-fix-20261125/handover/`；
   - 现场实测主仓 `Test-Path scripts\check_rollback_action.py` 返回 **`False`**（原设计中的 C3 四判据机检脚本尚未合入主仓 `scripts/`）；
   - `config/` 中尚无机器可读的 `T3` 策略配置与 SLA 计时实现，无法对 `C1-2`（120 分钟确认上限）、`C2-1`（分段工作时段跨窗累计）、`N13`（每 4 小时 `AUTH_REMINDER #k` 与三列独立统计）做自动核算。
2. **`ROUND-AUDIT-TEMPLATE-AND-LOG.md` 仍带「机制未生效」占位**：
   - 移交审计表 `R01–R27` 中，耗时三列（`响应耗时` / `修复耗时` / `累计挂起时长`）仍标注 `N/A（机制未生效，待 D2）`；
   - 按 `未完成与独立登记清单.md` 表 1 `OI-06` 验收标准：`T3 v1` 须于 `M2` 正式激活生效，并在台账落地**首条真实分级事件的实测三列耗时留痕**（不改写历史 `R01–R27` 行，新建激活后事件台账）。

---

## 三、最小完整落地设计（`5` 个纯新增文件，零修改既有代码）

### 3.1 写域文件清单

| 序号 | 目标路径 | 变更类型 | 核心职责 |
|---|---|---|---|
| 1 | `config/t3_severity_policy.json` | 新增（SSOT 配置） | 固化方案 B 数值表、`C1-2`/`C2-1` 时钟参数、`N13` 挂起阈值与提醒间隔、C3 黑名单及受保护模块列表 |
| 2 | `scripts/check_rollback_action.py` | 新增（C3 机检脚本） | 实现 `T3 §2.2` 四条 100% 可机检「回退类动作」判据，支持命令检查与 `git diff` 范围检查 |
| 3 | `scripts/t3_sla_tracker.py` | 新增（SLA 计算与占位检测） | 实现 `C1-2` 起算、`C2-1` 分段累计（`09:00–22:00` 与 P0 盘中连续窗）、`N13` 挂起提醒生成及禁词/占位扫检 |
| 4 | `docs/t3-severity-activation-ledger.md` | 新增（激活台账） | 正式宣告 `T3 v1` 生效（`ACTIVE`），登记首条具备真实时间戳的 P2 级实测事件三列耗时 |
| 5 | `tests/test_m2_s4_t3_severity_activation.py` | 新增（专项单测） | 覆盖 C3 四判据必拦、增量放行、跨窗计算样例、120 分钟上限、盘中连续窗、挂起三列与禁词/占位检查（`12` 例） |

### 3.2 `config/t3_severity_policy.json` 规范字段

- `version`: `"T3-v1.0"`；`status`: `"ACTIVE"`；`adopted_scheme`: `"B"`；`clock_start_rule`: `"C1-2"`；`clock_window_rule`: `"C2-1"`；
- `levels`（方案 B 精确数值）：
  - `P0`: `response_minutes: 15`, `fix_hours: 4`, `stage1_rollback_target_minutes: 30`, `auth_short_wait_minutes: 30`, `three_end_backfill_hours: 12`
  - `P1`: `response_minutes: 60`, `fix_hours: 12`, `auth_short_wait_minutes: 240`, `three_end_backfill_hours: 24`
  - `P2`: `response_minutes: 240`, `fix_hours: 72`, `auth_short_wait_minutes: 240`（`C5` 补充默认口径：沿用 P2 响应窗口；`T3 §3 ④` 原文仅定 P0 `30m`/P1 `4h`）, `three_end_backfill_hours: {"tier_a_state_machine": 72, "tier_bc_display_other": 168}`（`C1` 显式分档，对齐 `T3 §4.2`：A 档状态机/副作用 `<= 72h`，B/C 档单端差异写入台账 `<= 168h`）
  - `P3`: `response_minutes: 1440`, `fix_hours: 168`, `auth_short_wait_minutes: 1440`（`C5` 补充默认口径：沿用 P3 响应窗口）, `three_end_backfill_hours: 336`
- `c1_2_confirm_limit_minutes`: `120`；
- `c2_1_workday_window`: `start: "09:00"`, `end: "22:00"`；`p0_continuous_market_window`: `start: "09:15"`, `end: "15:15"`；
- `n13_reminder_interval_minutes`: `240`（注：仅对已登记具备短期/长期挂起门槛的级别生效；P0 `30m`、P1 `240m` 依 `T3 §3 ④`，P2 `240m` / P3 `1440m` 依本配置补充默认门槛）；
- `forbidden_vague_words`: 8 个模糊词清单（机检排除含 `〔禁词定义〕` 的定义行）；`forbidden_active_placeholders`: `["N/A（机制未生效", "机制未生效"]`（全列禁用）；`forbidden_bare_zero_columns`: `["响应耗时", "修复耗时"]`（仅对执行耗时列拦截无时间戳佐证的裸 `0m`/`0 分钟`；`累计挂起时长` 在无授权等待时允许真实 `0m`/`0 分钟`，若同行 `等待用户授权` 含有效等待态却填 `0m`/`0 分钟` 则判矛盾拒绝，闭合 `R2`）；
- `c3_protected_modules`: `["quantstudio/web/services/export_svc.py", "quantstudio/web/services/ptrade_convert_svc.py", "quantstudio/web/services/ptrade_deploy_svc.py", "quantstudio/web/services/qmt_svc.py", "quantstudio/core/artifact_manifest.py", "quantstudio/core/lock_scope.py", "quantstudio/delivery/import_kernel.py"]`（与 `T3 §2.2` 对齐）。

### 3.3 `scripts/check_rollback_action.py` 机检设计（纯标准库，zero third-party）

严格落实 `T3 §2.2` 四判据，返回码约定：**`exit 0` = 非回退类动作，`exit 2` = 命中回退类动作，`exit 1` = 输入/参数错误**：

1. **判据 ①（历史重写 / 指针回拨）**：检查 `--command "<cmd>"`（支持多条）；命中 `git reset`（含 `--soft`/`--mixed`/`--hard`）、`git revert`、`git checkout --`、`git restore`、`git clean`、`git branch -f`、`git push --force` / `-f` 时立即标记 `C3-1`；
2. **判据 ②（单文件有效代码异常收缩）**：针对 `--repo <path> --base <sha> --head <sha>`（或直接传入 `--diff-text`），调用 `git -c core.autocrlf=false diff -w -M90% -U0 <base> <head>`；逐个已追踪变更文件剥离差异头与纯注释行（Python 匹配 `^\s*#`）及空行，若满足 `deleted >= 50 and deleted > added * 2` 则标记 `C3-2`；
3. **判据 ③（核心公开符号 / 接口移除）**：在同份 diff 中抽取 `-def <name>` / `-class <name>` 与 `add_parser("<subcmd>")`，排除以下划线 `_` 开头的私有符号；**取消跨符号数量抵消，只要任意非同名公开函数、公开类或子命令在同文件新增侧未以同名保留（含删 `foo` 增 `bar` 或公开改名），即标记 `C3-3`**（闭合 `M3`）；
4. **判据 ④（受保护模块校验/仲裁逻辑降级）**：对属于 `c3_protected_modules`（或 `ptrade_*`/`qmt_svc`/`export_svc`/`artifact_manifest` 前缀）的文件，检测 diff 中是否移除有效（非注释）`raise` / `assert` / `_arbitrate` / `check_transition` 校验语句，且出现以下任一形态即标记 `C3-4`（闭合 `N1`）：① 替换为新增裸 `pass` 或 `#` 注释校验行；② `len(added_checks) < len(removed_checks)`（净校验减少，覆盖直删 `raise` 与改写为 `return True`/`return None` 等绕过，同时放行等价替换为更严格校验的升级修改）；
5. 支持 `--json` 输出结构化报告（`matched_rules`、`hits`、`exit_code`）。

### 3.4 `scripts/t3_sla_tracker.py` 时限与挂起跟踪设计

1. **起算点（`C1-2`，`M1` 按精确秒判定）**：读取事件 `reported_at` 与 `triaged_at`（均要求显式 ISO 8601 带 `+08:00` 时区）；按精确秒差 `triage_delay_seconds = (triaged_at - reported_at).total_seconds()` 与 `120 * 60`（`7200` 秒）比较：若 `<= 7200` 秒则以 `triaged_at` 为 SLA 起算基准，若 `> 7200` 秒（如 `120m59s = 7259s`）则强制回拨至 `reported_at` 并标记 `c1_2_fallback_to_reported = true`（`response`/`fix`/`stage1` 预算均同步按秒比较）；
2. **分段工作时段累计（`C2-1`）与 P0 两段制扣除（`C2`/`M2`/`N2`）**：实现边界切片积分器，支持工作日判定（默认周一至周五，支持显式 `holidays`/`workdays` 覆盖列表供确定性测试）；
   - 非紧急非盘中：仅积分工作日 `c2_1_workday_window`（`09:00–22:00`）且**扣除挂起区间**；
   - `P0` 交易时段特例（`p0_continuous_market_window` = `09:15–15:15` 工作日）及 `urgent_window=true`：在 `_segment_effective_seconds` 中，`level == "P0"` 于工作日 `09:15–15:15` 优先于 `c2_1_workday_window` 直接按连续分钟计费（并输出 `in_p0_market_window` 与 `market_window_minutes`），对 `P1–P3` 仍严格受 `c2_1_workday_window` 约束；`urgent_window=true` 时夜间亦按连续自然分钟积分，非紧急夜间进兜底挂起并于次工作日恢复；
   - **P0 两段制（段 1 止血回退 vs 段 2 向前修复，`C2` + `M2`）**：事件支持可选字段 `stage1_rollback: {"started_at", "completed_at", "auth_waits": [...]}` 与 `stage2_started_at`。按 `T3 §3.1` 规则：① 单独输出 `stage1_rollback_minutes`（扣除段 1 `auth_waits`，对照 `stage1_rollback_target_minutes = 30m`）；② **段 1 回退及其授权等待耗时严禁计入 P0 `4` 小时（`240m`）向前修复额度**；③ 当存在 `stage2_started_at` 时校验不早于 `stage1_rollback.completed_at` 并自 `stage2_started_at` 起算；**当存在 `stage1_rollback` 而未传 `stage2_started_at` 时，强制自 `stage1_rollback.completed_at` 起算（`M2`），严禁回落 `clock_start` 致段 1 计入 `240m`**；
   - 精确验证 `T3 §3.2` 标准算例：P0 方案 B（`4h = 240m`）于工作日 `21:30` 起算 → `21:30–22:00` 消耗 `30m`，次工作日 `09:00 + 210m = 12:30` 为精确 `fix_deadline`；
3. **`N13` 授权挂起与 4 小时提醒计算（含 `C5` 与 `N2` 口径）**：
   - 支持 `auth_waits: [{requested_at, resolved_at, label}]` 列表；先经 `_merge_intervals` 归并重叠区间再合计 **`suspended_minutes`** 并生成提醒（防止重叠区间重复提醒）；
   - 对照短期挂起阈值 `levels[level].auth_short_wait_minutes`（P0 `30m`、P1 `240m` 源自 `T3 §3 ④`；P2 `240m`、P3 `1440m` 为本方案 `C5` 补充默认口径）判断是否升级 `LONG_SUSPEND_AWAITING_AUTH`；按 `n13_reminder_interval_minutes = 240` 生成 `AUTH_REMINDER #k @ YYYY-MM-DD HH:MM`，**恰满整倍数端点口径定为含端点 `cursor <= res`（即挂起恰满 `240m` 触发 `#1`，`239m` 为 `0` 条）**；
4. **独立输出多列与校验器**：输出 **`response_minutes`**（排除挂起）、**`fix_minutes`**（排除挂起与 P0 段 1）、**`suspended_minutes`**、**`stage1_rollback_minutes`**（仅 P0 涉段 1 时非空，否则 `None`）及 `sla_status`（`ON_TIME` / `SLA_OVERDUE` / `SUSPENDED`），并提供 `validate_ledger_row` 检查激活后台账行含必需列、零禁词、零未生效占位符。

### 3.5 `docs/t3-severity-activation-ledger.md` Schema 与首条真实事件留痕（`C3`/`C4`/`C5`）

- 在不改写既有历史台账（`ROUND-AUDIT-TEMPLATE-AND-LOG.md` `R01–R27` 保持原样追溯）的前提下，新建 `docs/t3-severity-activation-ledger.md` 作为 `T3 v1` 激活后的正式分级事件台账；
- **强制表头 Schema（对齐 `N13 ②`、`N13 ③` 与 `C3`）**：

| `事件ID` | `级别` | `关联任务与摘要` | `上报→分级确认耗时` | `响应耗时` | `段1回退耗时(P0)` | `修复耗时` | `累计挂起时长` | `等待用户授权` | `SLA 状态` |
|---|---|---|---|---|---|---|---|---|---|
| `T3-20261216-001` | `P2` | `RFP-M2-004` `test_d2_04b` L2 异步落盘采样竞态 | `11m`（`15:15:57 → 15:27:00`，`< 120m`） | `2m`（`15:50:00 → 15:52:00`，扣挂起） | `N/A（非 P0）` | `42m`（扣 `23m` 挂起） | `23m`（`15:27:00 → 15:50:00`） | `已结束｜卡点=D-test_d2_04b（裁定1+2）｜基准=15:27:00｜状态=SHORT_WAIT_AUTH（按 P2 补充阈值 240m，未触发升级）｜催办=#0` | `ON_TIME`（待 Step ③ `t3_sla_tracker.py` 实算复核） |

- **Step ① 预估口径与复核约束（`C4`）**：上述耗时与挂起读数系基于 `2026-12-16` 会话实录时间戳的手工预估口径，**当前 `scripts/t3_sla_tracker.py` 尚未实现，须待 Step ③ 脚本落地后执行实算复核通过，方可将「待实算复核」替换为实测通过状态并正式入账**。

### 3.6 专项测试逐例清单（`tests/test_m2_s4_t3_severity_activation.py`，`12` 例 `T3-01`–`T3-12`，闭合 `C5`）

| 用例编号 | 测试主题 | 修前基点预期 | 独立验证硬断言 |
|---|---|---|---|
| **`T3-01`** | `policy` 配置完整性与 `C1` 分档加载 | **修前必红**（`config/t3_severity_policy.json` 不存在） | 校验 `P0`–`P3` 全部数值、`P2 three_end_backfill_hours` 含 `tier_a_state_machine=72` 与 `tier_bc_display_other=168`、`P2/P3 auth_short_wait_minutes` 为 `240`/`1440`、`c1_2=120`、`n13=240` |
| **`T3-02`** | `C3-1` 黑名单回退命令拦截（`M4`） | **修前必红**（`check_rollback_action.py` 不存在） | 传入 `git reset --hard HEAD`、`git checkout -- a.py`、`git restore a.py`、`git restore --staged a.py`、`git push --force` 等均返回 `exit 2` 且 `matched_rules` 含 `"C3-1"` |
| **`T3-03`** | `C3-2` 单文件有效代码异常收缩拦截 | **修前必红**（同上） | 临时 git 仓构造有效代码 `deleted >= 50 and deleted > added * 2` 的 diff 返回 `exit 2`（`"C3-2"`）；纯注释/空行删除超 50 行不误报，返回 `exit 0` |
| **`T3-04`** | `C3-3` 非同名公开符号与子命令移除拦截（`M3`） | **修前必红**（同上） | 删去公开 `def public_api` / `class Foo` / `add_parser("deploy")`，以及「删公开 `foo`、增无关 `bar`」均返回 `exit 2`（`"C3-3"`）；私有 `_helper` 删除或同名扩展签名保留不误报 |
| **`T3-05`** | `C3-4` 受保护模块校验/仲裁逻辑降级拦截（`N1`） | **修前必红**（同上） | 在 `ptrade_deploy_svc.py` 等受保护路径将 `raise`/`_arbitrate` 删改为裸 `pass`、注释、直接删除或改 `return` 均返回 `exit 2`（`"C3-4"`）；等价替换为更强校验放行 |
| **`T3-06`** | 常规增量补丁与测试追加零误杀放行 | **修前必红**（同上） | 正常新增函数/断言/文档的真实 diff 返回 `exit 0`、`matched_rules == []` |
| **`T3-07`** | `C1-2` 秒级回拨（`M1`）+ `C2-1` 跨窗标准算例（`21:30 → 次日 12:30`） | **修前必红**（`t3_sla_tracker.py` 不存在） | 验证 `T3 §3.2` 工作日 `21:30` P0 段 2（`240m`）输出 `fix_deadline == 次日 12:30`；确认延迟 `120m59s`（`7259s > 7200s`）必回拨、`120m00s` 不回拨 |
| **`T3-08`** | P0 两段制段 1 扣除（`C2` + `M2`）与盘中连续计时（`N2`） | **修前必红**（同上） | 构造 `stage1_rollback`（`25m` + 段 1 挂起 `15m`），验证无论传入或省略 `stage2_started_at`，`fix_minutes == 220` 均不扣减段 2 额度；验证窄工作窗 `13:00–22:00` 下 `09:15` 起算 `P0` 与 `P1` 盘中计费判别性差异 |
| **`T3-09`** | `N13` 重叠挂起合并、恰满 `4h`（`N2`）与三列分离 | **修前必红**（同上） | 构造 P0 `45m`、P1 `300m`、重叠挂起合并及恰满 `240m` 触发 `#1` / `239m` 零触发，验证 `LONG_SUSPEND_AWAITING_AUTH` 与三列独立计数 |
| **`T3-10`** | `C5` P2/P3 补充挂起阈值验证与首条实录 `T3-20261216-001` 实算 | **修前必红**（同上） | 用 `t3_sla_tracker.py` 实算 `T3-20261216-001` 输入时间戳，断言输出 `triage_delay=11m`、`response=2m`、`fix=42m`、`suspended=23m`、`wait_state=SHORT_WAIT_AUTH`、`sla_status=ON_TIME`；验证 P2 挂起 `250m > 240m` 时升至 `LONG_SUSPEND_AWAITING_AUTH` |
| **`T3-11`** | 激活台账 Schema（含 `C3`「等待用户授权」专列）与 `R2` 占位/禁词扫检 | **修前必红**（台账与校验器均不存在） | 校验 `docs/t3-severity-activation-ledger.md` 必含 10 列表头且对齐；真实零挂起行（`累计挂起时长="0m"`、`等待用户授权="无"`）放行；执行列裸 `0m`、矛盾零挂起、`N/A（机制未生效` 与模糊禁词必拒 |
| **`T3-12`** | 激活后对既有 `check_three_end_parity_inventory.py` 零退化门 | 需维持 `144/144` 不降 | 在交付集存在下运行三端静态抽取清单校验，验证 `all_passed=true`、`uncovered_count=0` |

---

## 四、明确不做清单与回退方案

- **明确不做**：
  1. 不修改 `ROUND-AUDIT-TEMPLATE-AND-LOG.md` 与 `OPEN-ITEMS-LEDGER.md`（保留候选交接历史原件，激活台账独立落于主仓 `docs/t3-severity-activation-ledger.md`）；
  2. 不修改任何 `quantstudio/` 生产源码、`pyproject.toml`、`scripts/check-staged-scope.py` 或既有用例断言；
  3. Step ② 审核已通过（`2026-12-17 01:40` 放行），本轮 `v1.2` 已在隔离 LF worktree（`qs-rfp-m2-005-step3`）完成上述 5 项纯新增落盘与 `12` 例 / `144/144` / 台账复验，待审核席复验通过后执行 `Commit A` 并进入 Step ④ 双层 `E_iso`（`net_added == 0`）。
- **回退方案**：`5` 个目标文件均为纯新增，一旦发现异常可按精确路径定向 `git revert <commit>` 100% 无损恢复，绝不使用 `git reset --hard` / `git clean` / `git checkout --`。
