# `RFP-M2-003`（`M2-S2` / `OI-07` / `T2`）Step ④ 验收报告（三端一致性清单、静态机检与 14 例行为 Parity）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-003`（对应 `spec.md v1.0 ACTIVE §6.1 / §6.2`、`M2-S2`、台账 `OI-07`、移交任务 `T2`） |
| 流程阶段 | **Step ④ 验收报告（待审核会话复核放行 Step ⑤；尚未合并 `main`、尚未 `push`、未写交易仓）** |
| 隔离分支与基点 | `rfp-m2-003-m2-s2-three-end-parity`（基于 `6aef5713687e376413455138204cf37ead7cb3a3`） |
| 代码提交（Commit A） | `abb622b64460ff2f576af7c1040b6980dcdb451e` |
| 本轮知识反哺（`R4`） | 本轮沉淀：`N/A`（理由：本轮系 `spec §6.1/§6.2` 已批准三端盘点清单与既定防同源测试范式落地，未新增独立跨策略通用缺陷族条目） |
| 铁律 20 口径声明 | 本次交付仅覆盖 Python 侧 CLI / PyQt / Web 三端，不含 Rust；**严格不宣称已满足项目铁律 20** |
| 日期 | `2026-12-15`（北京时间） |

---

## 一、Step ③ 审核条件 `C1`、`C2` 与观察项闭合核对

| 审核条件 | 代码与文档闭合落实 | 验证结果 |
|---|---|---|
| **`C1`（文档同步至 `v1.2`）** | `docs/m2-s2-three-end-parity-inventory-and-tests-design.md` 升至 `v1.2`：`§2.2` 同步为 7 个业务域（将原交付域拆分为 `delivery_verify_and_bundle` 与 `kline_export_and_ops`）+ 4 条显式 `scope_exemptions`；`§3.1` 键名逐项对齐实物（`cli_scripts`/`cli_subcommands`/`cli_modules`/`pyqt_tabs`/`gui_helpers`/`web_api_modules`/`web_routes`/`web_service_modules`/`web_job_modules`/`webapp_pages`/`behavior_parity_targets` 等），并同步覆写主仓未跟踪同名文件 | `CLOSED`（两处逐字节一致纯 LF） |
| **`C2`（机检 4 域 `>= 3` 强断言）** | `scripts/check_three_end_parity_inventory.py` 定义 `REQUIRED_BEHAVIOR_DOMAINS = ("deploy_and_handoff", "manual_resolve", "delivery_verify", "shared_gates_and_inventory_guard")`，对 `behavior_parity_targets.domains` 校验**非空字典 + 必需 4 域全在列 + 每域 `>= 3`**；并在 `tests/test_m2_s2_three_end_behavior_parity.py` 增补「空字典 `{}`」与「删去 `delivery_verify`」2 组反证必红（共 5 组反证） | `CLOSED`（反证必红 `exit != 0` 已实测） |
| **观察项（`--source head` 读清单优先序）** | `scripts/check_three_end_parity_inventory.py` 重构 `run_check(..., explicit_inventory)`：未显式传 `--inventory` 且 `--source head` 时，若 `HEAD` 已有 `config/three_end_parity_inventory.json` 则优先读 `HEAD`（否则回落工作树），并在 JSON 输出 `"inventory_source"`；Commit A 后实跑 `--source head --strict --json` 实测 `inventory_source = "head"` | `CLOSED`（`all_passed = true`） |
| **Step ③ 既有边界提醒（主仓未跟踪文档）** | 主仓 `QuantStudio` 工作树当前存在未跟踪 `docs/m2-s2-three-end-parity-inventory-and-tests-design.md`（`28,135 B` / `3BF2A176...5947189`，与 Commit A Blob 逐字节一致）；Step ⑤ 合并 `main` 时须核验后一并纳管，不留双份 | 已登记提醒 |

---

## 二、Commit A（`abb622b6`）变更范围与 Git Blob 精确指纹

> 严格遵守范围红线：**零修改任何生产源码、表 6.1 ` M` 保护文件、`pyproject.toml`、`v1.0` 冻结目录、策略源码与 Rust 代码；主仓 `main` 保持 `6aef5713` 未动，交易仓零写入，未执行 `git push`**。

| 文件路径（纯 LF，0 `\r\n`，无 BOM） | `6aef5713` 旧态 | Commit A（`abb622b6`）字节 / 行数 / Git Blob 全 64 位 `SHA-256` | 改动说明 |
|---|---|---|---|
| `config/three_end_parity_inventory.json` | 不存在（`ABSENT`） | `23,665 B` / `678` 行 / `100E9821360E8F20AA16F6B8E2B953063175932DB60E5CD9FA45ACB38E16DC6A` | 三端 144 项真实入口 SSOT（7 业务域 + 4 豁免 + 9 缺口 + 12 共享契约表 + 4 行为目标） |
| `docs/m2-s2-three-end-parity-inventory-and-tests-design.md` | 未入库（`ABSENT`） | `28,135 B` / `166` 行 / `3BF2A176FC87ADA459D2F566A78A37EE4108433F7A099E84BD6C2C235F947189` | `v1.2` 技术方案（含 `default_policy()` 勘误与 `C1`/`C2`/观察项同步） |
| `scripts/check_three_end_parity_inventory.py` | 不存在（`ABSENT`） | `29,723 B` / `654` 行 / `06193D9790824CD19CA5E81ECC433AA4A2B28FFB679FA7B63E7CFAC1D12DC756` | 纯标准库 AST/TOML 静态抽取机检脚本（`--source worktree` / `head`，`C2` 与 `HEAD` 优先已加固） |
| `tests/test_m2_s2_three_end_behavior_parity.py` | 不存在（`ABSENT`） | `38,532 B` / `961` 行 / `3CC38A54BFB70CBDE361C1C6813E1C2C5941A491F00617594C969D91F72EA420` | 4 域 14 条防同源行为级 Parity 测试（`4/3/3/4`，含 5 组反证必红） |

- `git diff --stat 6aef5713..abb622b6`：`4 files changed, 2459 insertions(+)`（完整补丁见 `rfp-m2-003-6aef5713-to-abb622b6.diff`）。

---

## 三、`docs/evidence/rfp-m2-003-step4/` 实跑证据汇总（`10` 件 + 本报告 + `MANIFEST`）

| 文件名（纯 LF 无 BOM） | 字节数 | 行数 | 全 64 位 `SHA-256` | 内容摘要 |
|---|---|---|---|---|
| `pre-fix-red-6aef5713.txt` | `325` | `10` | `D9C1950ED17431D5A66781E2F1C2926FC7ABE9341F3BD2BEF29C5A03105A700C` | 基线 `6aef5713` 缺少 3 件交付物，pytest 退出码 `4`（file not found） |
| `checker-worktree-and-head.json` | `2,067` | `91` | `1AA8B0AD4D3333E2EEA7ADEEB389350A6CE27E1AF94597408B4CA81E9327FE3E` | Commit A 后 `--source worktree` 与 `--source head` 均 `all_passed=true`、`uncovered=0`（`inventory_source` 分别 `"worktree"` 与 `"head"`） |
| `post-fix-green.txt` | `4,380` | `59` | `25C4C24410616F363853B5D25F2E24CD9084705949BEBB318A82ABE18F5926FE` | `14 passed in 10.39s`（含 5 组反证必红）+ `43 passed in 11.09s`（`test_three_end_policy_contract` + `test_m2_s1_handoff_manifest`） |
| `eiso-layer1-s54.txt` | `6,414` | `130` | `6562A930F0E3FB8F2295C7FAC9C2CA3B30DD182F2B01A8C1A5F8BE715AD2A1BC` | Layer 1（`6aef5713`）`S54`（54 文件）：`754 passed, 1 failed, 12 skipped in 256.25s`（唯一失败为他线 `eb25b467` 存量） |
| `eiso-layer1-6aef5713.json` | `10,858` | `126` | `7D9C18686753FCAC7F6395807F901B1A48BA8E5B955764EC6E44100092E7A36F` | Layer 1 全量 `5,513` 项（`5329P / 95F / 16E / 73S`，`2135.88s`） |
| `eiso-layer2-s54.txt` | `6,412` | `130` | `06CFAA74D89016C59F7D1748C1CF75B72E0BEB3E81F9A4677B3F40EDE7C9F997` | Layer 2（`abb622b6`）`S54`（54 文件）：`754 passed, 1 failed, 12 skipped in 115.52s`（同 L1 唯一存量失败，净新增 `0`） |
| `eiso-layer2-abb622b6.json` | `11,208` | `138` | `DBD8B647EBA7C42B1E7F2CF511F5C1D0B56793820BF1142D4D18A44DA91FAF07` | Layer 2 全量 `5,527` 项（`5343P / 95F / 16E / 73S`，`1563.16s`；`net_added=0, fixed=0`） |
| `pip-freeze-l2.txt` | `8,416` | `432` | `0F4A9FE7B5FAD171C1902100C4B5106D34356D702652D976ACA364D94534637D` | `432` 包 `OI-19` 配方原件（二次运行自校验一致，`normalized_sha256: 62024762...F685A8F`） |
| `eiso-env-eval.json` | `1,560` | `37` | `A77A840C9205A9E0C3E3360F8FBB1A4676039921070F37CC1CA537356DF37D8D` | `pip_freeze` 匹配、`core_autocrlf=true`、`env_signature_ok=False` 与双口径 `eiso_gate` |
| `rfp-m2-003-6aef5713-to-abb622b6.diff` | `123,471` | `2,483` | `0AAE03957FD5753C90C20C22F620CF9A534F2A8B1A00EEDAE6EB0F7FB8B52938` | `git diff 6aef5713..abb622b6` 完整补丁（4 文件） |

---

## 四、`E_iso` 双层回归读数、`S54` 存量说明与环境豁免披露

> **严谨口径声明**：全量 `pytest` 存在既有 `95` failed + `16` errors，`S54` 存在 `1` 例基线 `eb25b467` 遗留失败——**本报告严禁写成全量无失败**。真实结论为：**与 `abb622b6` 本批新增文件相关的新增失败为 `0`（`Fail(L2) \ Fail(L1) == ∅` 且 `Error(L2) \ Error(L1) == ∅`）**；全量新增的 `14` 条 `test_m2_s2_three_end_behavior_parity.py` 用例全部 `PASSED`（`5,329 → 5,343`）。

| 层级 | `S54` 硬门（54 实存文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1**（`6aef5713`） | `754 passed, 1 failed, 12 skipped`（`256.25s`） | `5,513` | `5,329` | `95` | `16` | `73` |
| **Layer 2**（`abb622b6`） | `754 passed, 1 failed, 12 skipped`（`115.52s`） | `5,527`（`+14` 新单测） | `5,343`（`+14`） | `95`（`+0`） | `16`（`+0`） | `73`（`+0`） |

- **`S54` 唯一失败归因**：Layer 1 与 Layer 2 `S54` 均仅在 `tests/test_delivery_stats.py::test_sync_config_and_preloaded_cost[SPEC-T3-OBS-001-scope-and-overhead]` 失败 1 例（`eb25b467` 他线提交依赖主仓未提交 `collector_tasks.json` 改动所致，与 `RFP-M2-003` 零关联；Layer 2 相对 Layer 1 新增失败为 `0`）。
- **逐节点全量差集**：`added_failed_count = 0`、`added_error_count = 0`、`fixed_failed_count = 0`、`fixed_error_count = 0`、`net_added = 0`（`--ignore=tests/test_consume_whitelist_guard.py --ignore=tests/test_qmt_align_check.py`）。
- **`pip_freeze` 与环境签名双口径**：
  - `pip_freeze` 共 `432` 包，两次采集自校验通过，`normalized_sha256 = 620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F` 与 `OI-19` 固定基准 `PIP-FREEZE-20261210-R15.txt` **100% 匹配**；
  - 因共享系统 `.git/config` 为 `core.autocrlf = "true"`（L1/L2 隔离树均以 `-c core.autocrlf=false -c core.eol=lf` 检出，Commit A 4 文件与 Commit B 全部证据文件的 Git Blob 与磁盘实测均纯 LF 无 BOM），`eiso_gate_eval.py` 如实输出 **`env_signature_ok = False`**、**`eiso_gate_raw.unwaived_verdict = False`**、**`eiso_gate_waived.waived_acceptance = True`**（已严格分开陈述原始与豁免口径）。
