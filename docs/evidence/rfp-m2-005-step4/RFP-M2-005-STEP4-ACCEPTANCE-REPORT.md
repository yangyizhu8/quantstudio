# `RFP-M2-005`（`M2-S4` / `OI-06` / `T3`）Step ④ 验收报告（修复分级与响应机制 `T3 v1` 激活落地）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-005`（对应 `spec.md v1.0 ACTIVE §7.5 / §8 M2`、`M2-S4`、台账 `OI-06`、移交任务 `T3`） |
| 流程阶段 | **Step ④ 验收报告（待审核会话复核放行 Step ⑤；尚未合并 `main`、尚未 `push`、未写交易仓）** |
| 隔离分支与基点 | `rfp-m2-005-m2-s4-t3-activation`（基于 `ade7024b9be16a969d4b73211187fe3a4cbb61d7`） |
| 代码提交（Commit A） | `494568261e722bbf62652bde821f30535e4029c5`（`6 files changed, 1911 insertions(+)`, 纯新增，零修改生产逻辑） |
| 本轮知识反哺（`R4`） | 本轮沉淀：`N/A`（理由：本轮系按已批 `D2` 裁定落地治理机制 `T3 v1` 配置文件、机检脚本、SLA 计算器与激活台账，未新增跨策略通用回测缺陷族条目） |
| 铁律 20 口径声明 | 本次交付仅限 Python 侧治理配置、合规脚本、激活台账与对应单测，不含任何 `.rs` 文件或 Python↔Rust 语义对齐；**严格不宣称已满足项目铁律 20** |
| 日期 | `2026-12-17`（北京时间） |

---

## 一、Step ③ 复核整改项（`M1–M4` / `N1–N2` / `R1–R2`）闭环与非阻塞备注

| 编号 | 审核指摘摘要 | 闭环落点与验证结论 | 状态 |
|---|---|---|---|
| **`M1`** | `t3_sla_tracker.py` `//60` 截断导致 `120m59s` 未回拨 | 改为按秒判定 `triage_delay_seconds > 120 * 60`（`7200` 秒），各 SLA 阈值均按秒比较；`T3-07` 验证 `120m59s`（`7259s`）回拨、`120m00s` 不回拨 | `CLOSED` |
| **`M2`** | 存在 `stage1_rollback` 但缺 `stage2_started_at` 时 `fix_start` 回落 `clock_start` 致段 1 计入 `240m` | 缺 `stage2_started_at` 时强制 `fix_start = stage1.completed_at`（早于 `completed_at` 显式报错）；`T3-08` 实测省略该字段仍输出 `fix_minutes = 220`、`ON_TIME` | `CLOSED` |
| **`M3`** | `C3-3` 数量抵消致「删公开 `foo`、增 `bar`」漏判 | 取消跨符号数量抵消，任意非同名公开 `def`/`class`/`add_parser` 移除即命中 `C3-3`；`T3-04` 验证删 `foo` 增 `bar` 返回 `exit 2` | `CLOSED` |
| **`M4`** | `C3-1` 豁免 `git restore --staged/-S` 偏离设计 `§3.3` 与 `T3 §2.2` | 删除豁免分支，全量 `git restore` 一律命中 `C3-1`；`T3-02` 已纳入 `git restore --staged/-S` 必拦断言 | `CLOSED` |
| **`N1`** | `C3-4` 仅认 `pass`/注释，直删 `raise` 或改 `return` 会漏 | 同步更新设计 `v1.2` 与 `check_rollback_action.py`，在受保护文件删除有效校验行且 `len(added_checks) < len(removed_checks)` 必拦；`T3-05` 验证改 `return True` 返回 `exit 2` | `CLOSED` |
| **`N2`** | 重叠 waits 提醒重复、恰满 4h 边界未定、`p0_continuous_market_window` 未进计费判定 | 归并重叠 `auth_waits` 再生成提醒；恰满 4h 定为含端点 `cursor <= res`；`level == "P0"` 于工作日 `09:15–15:15` 优先于 `c2_1_workday_window` 连续计费（`T3-08` 窄工作窗判别通过，`T3-09` 合并/边界通过） | `CLOSED` |
| **`R1`** | 设计文档原 L145 仍写「待 Step ② 审核通过后」 | `v1.2` 已更新为「Step ② 已通过，已完成隔离 LF 实施，复验通过后进 Commit A / Step ④」 | `CLOSED` |
| **`R2`** | `"0m"` / `"0 分钟"` 判定误杀真实零挂起 | 拆出 `forbidden_bare_zero_columns = ["响应耗时", "修复耗时"]`，真实无授权等待 `0m`/`0 分钟` 放行；矛盾零挂起、执行列裸 `0m`、`N/A（机制未生效` 与模糊禁词均拒（`T3-11` 通过） | `CLOSED` |

### 审核席非阻塞备注跟踪（留 `v1.3` 后续优化，不改 Commit A）

1. `_has_bare_zero` 当前以 `"→"` 作时间戳范围简化判断，未逐段校验箭号两侧格式（如 `"0m→待定"` 可绕过）；
2. `C3-1` 未覆盖 `git --no-pager` 等带其他全局参数的写法；`fixed_dt < fix_start` 时静默返回 `0.0`；`C3-3` 跨类同名方法、`C3-4` 同文件跨函数增删校验数量抵消；
3. `C3-3` 对公开符号改名亦命中属于相对 `T3 §2.2` 的保守收严（已在 `v1.2 §3.3` 明确登记）；以上细项统一登记于后续文档 `v1.3` 迭代跟踪。

---

## 二、Commit A（`ade7024b..49456826`）变更范围与 Git Blob 指纹

> 严格遵守范围红线：**零修改除以下 `6` 个纯新增文件外的任何代码、保护文件、`v1.0` 冻结目录、策略源码与 `.rs` 文件；主仓 `main` 保持 `ade7024b` 未合并，交易仓 `56d4f4fc` 零写入，未执行 `git push`**。

| 文件路径（纯 LF，0 `\r\n`，无 BOM） | `ade7024b` 旧态 | 终态（Commit A `49456826`）字节 / 行数 / Git Blob 全 64 位 `SHA-256` | 职责说明 |
|---|---|---|---|
| `config/t3_severity_policy.json` | 不存在（`ABSENT`） | `1,914 B` / `74` 行 / `A0DA5BD4075916C54CE82CE0A2B35FA1C63CFC0D2A88DB6408C33E69F3AE2F38` | `T3-v1.0` `ACTIVE` SSOT（方案 `B`、`C1-2`/`C2-1`、`N13`、`R2`、7 个 C3 受保护模块） |
| `scripts/check_rollback_action.py` | 不存在（`ABSENT`） | `11,386 B` / `282` 行 / `AF7A1FC74F9FF7787BCE145B065AF37E86896ECD506E7BC7661B0BA2FB263E25` | `C3-1`..`C3-4` 纯标准库机检脚本（含 `M3`/`M4`/`N1` 收严判定） |
| `scripts/t3_sla_tracker.py` | 不存在（`ABSENT`） | `22,945 B` / `642` 行 / `30EC99AC96A398709AC21FA4038FCC9EFF2BDBCAE7EA56D685DC7AE97F706B18` | `C1-2` 秒级回拨、`C2-1` 分段与 P0 盘中优先、P0 两段制、`N13` 提醒及台账校验器 |
| `docs/t3-severity-activation-ledger.md` | 不存在（`ABSENT`） | `2,111 B` / `17` 行 / `25B337D212AC6CA65170487A0FED4D3F70E4F68E03E5E0056C5024011E954A58` | 10 列激活事件台账（含 `等待用户授权` 专列与 `T3-20261216-001` 实算复核闭环） |
| `tests/test_m2_s4_t3_severity_activation.py` | 不存在（`ABSENT`） | `29,531 B` / `738` 行 / `4C5B44438586FD4C0097F455355FD1F088ED36677770FEB08875195E9FA71357` | `12` 例专项单测 `T3-01`–`T3-12`（含 `M1–M4`/`N1–N2`/`R2` 全场景断言） |
| `docs/m2-s4-t3-severity-activation-design.md` | 未入库（`ABSENT`） | `23,267 B` / `158` 行 / `96AF89FA410659B49C95E8927BDB15BF6A3D357829B59C9EEB8491EACBC1AB26` | `v1.2` 技术方案（已逐字节同步主仓未跟踪同名件，Step ⑤ 合并时一并纳管） |

---

## 三、`docs/evidence/rfp-m2-005-step4/` 实跑证据汇总（`10` 件 + 本报告 + `MANIFEST`）

| 文件名（纯 LF 无 BOM） | 字节数 | 行数 | 全 64 位 `SHA-256` | 来源与内容摘要 |
|---|---|---|---|---|
| `pre-fix-red-ade7024b.txt` | `20,464` | `352` | `222D8033C9E16A5DA5A44B41B9F35A9F58EEFC0ED5178A5477684C0FBD3CAB4F` | 在未改动 `ade7024b` 上跑 `T3-01`–`T3-12`：`11 failed, 1 passed in 3.75s`（`T3-01`–`T3-11` 全红，`T3-12` 通过） |
| `checker-worktree-and-head.json` | `2,067` | `91` | `7987657F0FD3A60D71DD6CE693706848D3AA5E85A562ECEDB580083060F98065` | Commit A 下三端清单机检（`--source worktree` 与 `--source head`）：均 `all_passed=true`、`144/144 covered`、`uncovered=0` |
| `post-fix-green.txt` | `3,189` | `60` | `8EBA06A9527B23F66CBDB7383416DFD461A0886B389A56DC1D4DE8051110F1E8` | `49456826` 专项 `12 passed in 23.52s` + `t3_sla_tracker.py --validate-ledger` `ok=true`（`errors=[]`） |
| `eiso-layer1-s54.txt` | `6,452` | `131` | `2ABFD8F4487449C359D940F2C2F60BBB493460AF7A47AAA8B2DEDDF5013F67FC` | Layer 1（`ade7024b`, `2026-12-17T15:29:56+08:00`）`S54`：`754 passed, 1 failed (eb25b467 存量), 12 skipped in 95.83s` |
| `eiso-layer1-ade7024b.json` | `10,904` | `127` | `688201C7111572AF2510DA627EF0C270BED42164199C72470D57C8243C100F06` | Layer 1（`ade7024b`, `2026-12-17T16:10:46+08:00`）全量 `5,543` 项（`5359P / 95F / 16E / 73S`，`2449.98s`） |
| `eiso-layer2-s54.txt` | `6,449` | `131` | `4A060F64C95F9650C9FEF36970E29EEB55010C6B828D390F761426A11C834D8A` | Layer 2（`49456826`, `2026-12-17T16:14:58+08:00`）`S54`：`754 passed, 1 failed (eb25b467 存量), 12 skipped in 189.07s` |
| `eiso-layer2-49456826.json` | `11,253` | `139` | `B588964CE1CBB137F894FA269954F19D17D0B489A8ED14AE2E56B3EE7DAAB29E` | Layer 2（`49456826`, `2026-12-17T16:58:34+08:00`）全量 `5,555` 项（`5371P / 95F / 16E / 73S`，`2615.61s`；`net_added=0, fixed=0`） |
| `pip-freeze-l2.txt` | `8,416` | `432` | `7A0D14F49DFED1391B714B8D3196771B6675F8DE5B382FF614588F9B5E45EAFE` | `432` 包 `OI-19` 配方原件（二次运行自校验一致，`normalized_sha256=620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F`） |
| `eiso-env-eval.json` | `1,597` | `38` | `B363E132155FBA010BC781EB02E24C1570C86D156A1E5B4DF91E0DA4791B94F1` | `Python 3.11.9`、`pip_freeze` 匹配、`core_autocrlf=true`、`env_signature_ok=False` 与双口径评估 |
| `rfp-m2-005-ade7024b-to-49456826.diff` | `94,302` | `1,947` | `137F8C94540A88BF3CB0B0F767E2DE694CBCA307EF525A87D4A32E3B2E0C7D90` | `git diff ade7024b..49456826` 完整补丁（`6` 个纯新增文件） |

---

## 四、`E_iso` 双层回归、`S54` 与环境豁免口径

> **严谨口径声明**：全量 `pytest` 存在既有 `95` failed + `16` errors，`S54` 存在 `1` 例基线 `eb25b467` 遗留失败——**本报告严禁宣称「全量全绿」**。真实结论为：**与 Commit A（`ade7024b..49456826`）相关的新增失败为 `0`（`Fail(L2) \ Fail(L1) == ∅` 且 `Error(L2) \ Error(L1) == ∅`）**；新增 `12` 项 `test_m2_s4_t3_severity_activation.py` 用例全部 `PASSED`（`5,359 → 5,371`）。

| 层级 | `S54` 硬门（54 实存文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1**（`ade7024b`） | `754 passed, 1 failed, 12 skipped`（`95.83s`） | `5,543` | `5,359` | `95` | `16` | `73` |
| **Layer 2**（`49456826`） | `754 passed, 1 failed, 12 skipped`（`189.07s`） | `5,555`（`+12` 新单测） | `5,371`（`+12`） | `95`（`+0`） | `16`（`+0`） | `73`（`+0`） |

- `S54` 在 L1 与 L2 均仅失败同一条 `tests/test_delivery_stats.py::test_sync_config_and_preloaded_cost[SPEC-T3-OBS-001-scope-and-overhead]`（他线 `eb25b467` 存量）；全量命令行维持统一忽略口径 `--ignore=tests/test_consume_whitelist_guard.py --ignore=tests/test_qmt_align_check.py`。
- 隔离运行全程使用 `QS_FM_EXPORT=0`、`QS_ONDEMAND_EXPORT=0`、`QUANTSTUDIO_DATA_ROOT=<tmp>`，工作树未生成 `data/fm_export` 或 `data/qs_export`。
- **`pip_freeze` 与环境签名双口径**：解释器 `Python 3.11.9`，`pip_freeze` `432` 包 `normalized_sha256` 与 `OI-19` 固定基准逐位匹配；因共享系统 `.git/config` 为 `core.autocrlf = "true"`，原生门禁如实记 **`env_signature_ok = False`** 与 **`eiso_gate_raw.unwaived_verdict = False`**；因隔离树以 `-c core.autocrlf=false -c core.eol=lf` 检出且全交付文件与证据磁盘/Blob 实测均纯 LF 无 BOM、`net_added = 0`，豁免验收门禁为 **`eiso_gate_waived.waived_acceptance = True`**。
