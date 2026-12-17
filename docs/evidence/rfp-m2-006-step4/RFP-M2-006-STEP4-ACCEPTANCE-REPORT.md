# `RFP-M2-006`（`M2-S5` / `OI-04` / `T6`）Step ④ 验收报告（`import_kernel.py` 安装模式预存文件备份修复）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-006`（对应 `spec.md v1.0 ACTIVE §6.1 / §7 / §8 M2`、`M2-S5`、台账 `OI-04`、移交任务 `T6`） |
| 流程阶段 | **Step ④ 验收报告（按 `2026-12-17 21:00` 用户裁定选项 A 归因豁免补齐；待审核席复核与 Step ⑤ 用户确认；未合并 `main`、未 `push`、未写交易仓）** |
| 隔离分支与基点 | `rfp-m2-006-m2-s5-install-backup`（基于 `ade7024b9be16a969d4b73211187fe3a4cbb61d7`） |
| 代码提交（Commit A） | `e2c0fa8cea27fef73f10183106e047d86ec9e152`（`3 files changed, 392 insertions(+), 5 deletions(-)`, 唯一生产文件仅 `import_kernel.py`） |
| 本轮知识反哺（`R4`） | 本轮沉淀：`N/A`（理由：本轮系对既有 `import_kernel.py` 安装模式空间统计与 `⑥ BACKUP` 条件分支做最小修复并复用既有 `_backup()` / `_make_backup_dir` 机制，待随 J3 交付验收统筹沉淀） |
| 铁律 20 口径声明 | 本次交付仅限 Python 侧 `quantstudio/delivery/import_kernel.py` 与隔离测试，不含任何 `.rs` 文件或 Python↔Rust 语义对齐工作；**严格不宣称已满足项目铁律 20** |
| 日期 | `2026-12-17`（北京时间） |

---

## 一、`E_iso` 结论与用户裁定选项 A（归因豁免）口径声明

> **严谨口径声明**：**原始 net_added=1（唯一 OI-29）；归因排除后与本次修改相关的新增失败=0**。全量 `E_iso` Layer 2（`e2c0fa8c`）存在 **`96 failed` / `16 errors`**（其中 `95` failed + `16` errors 继承自基线 Layer 1 `ade7024b`，另 `1` 项为在册 `OI-29` 瞬态失败），`S54` 存在 `1` 例基线 `eb25b467` 遗留失败。本报告严守刷绿纪律，保留原始 `eiso-layer2-e2c0fa8c.json` 与 `eiso-env-eval.json` 逐字节原态未覆盖，另立 [eiso-attribution-exemption-oi29.json](file:///D:/miniQMT策略实盘/qs-rfp-m2-006-step3/docs/evidence/rfp-m2-006-step4/eiso-attribution-exemption-oi29.json) 记录归因排除，且 **`OI-29` 仍保持 `OPEN`（不因本次豁免关单）**。

1. **归因排除依据（5 项实测锚定）**：
   - `OI-29`（`tests.test_qfq_schema_migration.TestHardCrashRecovery::test_os_exit_after_commit_leaves_pending_and_recovers`）为 `OPEN-ITEMS-LEDGER.md` 已在册 `P2` 独立追踪项，根因系 Windows 下 `os._exit(92)` 触发 `_duckdb` `DLL_PROCESS_DETACH` 静态析构竞态；
   - Commit A（`e2c0fa8c`）变更严格限于 `3` 个文件（`quantstudio/delivery/import_kernel.py`、`tests/test_m2_s5_import_kernel_install_backup.py`、`docs/m2-s5-import-kernel-install-backup-design.md`）；
   - 静态耦合扫描 `tests/test_qfq_schema_migration.py` 对 `quantstudio.delivery` / `import_kernel` 匹配数为 **`0`**；
   - 同分支隔离单跑 `OI-29` 用例连续 `5` 次结果 **`5/5 PASS`**（`2.62s–2.98s`，见 `oi29-isolated-diagnostic.txt`）；
   - 依据 `2026-12-17 21:00` 用户裁定（选项 A 归因豁免），设 `eiso-attribution-exemption-oi29.json` 内 `eiso_gate_if_unrelated_flake_excluded.code_related_net_added` 值为 `0`、`waived_acceptance = true`。
2. **与 J3 边界说明**：本批仅补齐 `import_kernel.py` 安装模式预存备份这一技术前置；J3 本身仍受 K8 独立复核与用户批准前置约束，未触动 J3 相关测试或他线未跟踪文件（`tests/test_delivery_install_preserve.py`、`tests/test_delivery_backup_dir_collision.py`）。

---

## 二、Commit A（`ade7024b..e2c0fa8c`）变更范围与 Git Blob 指纹

> 严格遵守范围红线：**零修改除以下清单外的任何生产源码、保护文件、`v1.0` 冻结目录、策略源码与 `.rs` 文件；主仓 `main` 保持 `ade7024b` 未合并，交易仓 `56d4f4fc` 零写入，未执行 `git push`**。

| 文件路径（纯 LF，0 `\r\n`，无 BOM） | `ade7024b` 旧态 | 终态（Commit A `e2c0fa8c`）字节 / 行数 / Git Blob 全 64 位 `SHA-256` | 提交与改动说明 |
|---|---|---|---|
| `quantstudio/delivery/import_kernel.py` | 已跟踪（`672` 行） | `27,230 B` / `682` 行 / `08100C142A0414579A090BF4FA9DB46F3374827C3EA6736A9D791871BED4AB5B` | 唯一生产文件（`+15/-5`）：L481–486 统计 `preexisting_bytes` 并透传 `same_vol`；L526–556 当 `has_preexisting` 时执行 `_backup()` |
| `tests/test_m2_s5_import_kernel_install_backup.py` | 不存在（`ABSENT`） | `9,905 B` / `218` 行 / `BD194508FCC2FB4FC075C00B3CF763E85B7B56E9A05F6E01D71660555FE01FD5` | 新增 `6` 例隔离测试 `T6-V1`–`T6-V6`（覆盖空安装、预存备份/回滚恢复、update/repair、dry_run、inode+防撞+`C6` 跨卷桩） |
| `docs/m2-s5-import-kernel-install-backup-design.md` | 未入库（`ABSENT`） | `14,448 B` / `159` 行 / `A1263C68C1BD3206E17541F0CDB8557480CA26C98CC80BD91D94AD04AA71B2DE` | `v1.1` 技术方案（已闭合 `C6` 并通过 Step ③ 复核） |

---

## 三、`docs/evidence/rfp-m2-006-step4/` 证据汇总（`12` 件实跑/归因件 + 本报告 + `MANIFEST`）

| 文件名（纯 LF 无 BOM） | 字节数 | 行数 | 全 64 位 `SHA-256` | 来源与内容摘要 |
|---|---|---|---|---|
| `pre-fix-red-ade7024b.txt` | `6,147` | `101` | `1A42828515D2421AD775E7F719353C30590F5718300F3E3FFE7B8DB1F1B4883C` | 在未改动 `ade7024b` 上跑 `T6-V1`–`T6-V6`：`3 failed (T6-V2/V3/V6), 3 passed in 7.28s` |
| `checker-worktree-and-head.json` | `2,067` | `91` | `5EDA1F7F2F27F3600C5B74ED78A25F08DEE993B03CBAC3E6EB9B8165BF285052` | Commit A 下三端清单机检（`--source worktree` 与 `--source head`）：均 `all_passed=true`、`144/144 covered`、`uncovered=0` |
| `post-fix-green.txt` | `3,917` | `52` | `9703BFE78D2D410CFF4B703DD8992802C9F61252B1E1768365CF5059659F8D44` | `e2c0fa8c` 专项 `6 passed in 15.31s` + 3 套既有交付回归（`test_delivery_import/journal/rollback`）`21 passed in 37.01s` |
| `eiso-layer1-s54.txt` | `6,452` | `131` | `2ABFD8F4487449C359D940F2C2F60BBB493460AF7A47AAA8B2DEDDF5013F67FC` | Layer 1（`ade7024b`, `2026-12-17T15:29:56+08:00`）`S54`：`754 passed, 1 failed (eb25b467 存量), 12 skipped in 95.83s` |
| `eiso-layer1-ade7024b.json` | `10,904` | `127` | `688201C7111572AF2510DA627EF0C270BED42164199C72470D57C8243C100F06` | Layer 1（`ade7024b`, `2026-12-17T16:10:46+08:00`）全量 `5,543` 项（`5359P / 95F / 16E / 73S`，`2449.98s`） |
| `eiso-layer2-s54.txt` | `6,449` | `131` | `948D31972B2F36225286F608B02C34A5263BCF7280654878B16086987803E7C8` | Layer 2（`e2c0fa8c`, `2026-12-17T17:03:17+08:00`）`S54`：`754 passed, 1 failed (eb25b467 存量), 12 skipped in 159.94s` |
| `eiso-layer2-e2c0fa8c.json` | `11,491` | `142` | `FCB06FF4D3C55D0F8B22C8C30F457028A0FDDA32D846D07BD68833D74B6A90FE` | **原件未改**：Layer 2（`e2c0fa8c`, `2026-12-17T17:40:53+08:00`）全量 `5,549` 项（`5364P / 96F / 16E / 73S`，`2256.03s`；原始 `net_added=1` 为 `OI-29`） |
| `pip-freeze-l2.txt` | `8,416` | `432` | `7A0D14F49DFED1391B714B8D3196771B6675F8DE5B382FF614588F9B5E45EAFE` | `432` 包 `OI-19` 配方原件（二次运行自校验一致，`normalized_sha256=620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F`） |
| `eiso-env-eval.json` | `1,311` | `38` | `4D8AA8F7E0F86689F4B7476D44F0CDA9775DA35CA64F92AA033B18E4DDFCD5AB` | **原件未改**：记录原始 `net_added=1`、`eiso_gate_raw.waived_acceptance=false`、`eiso_gate_waived.waived_acceptance=false` |
| `rfp-m2-006-ade7024b-to-e2c0fa8c.diff` | `27,408` | `435` | `B6600CFCFCB255876CAB9C9960832CED510F5FB2C541B2DA24B62F572B8C606B` | `git diff ade7024b..e2c0fa8c` 完整补丁（`3` 文件） |
| `oi29-isolated-diagnostic.txt` | `1,004` | `13` | `EE60C6DFE9A7305AA86F058616C9C3CCB023C9F227E22E77D24F9E052A4EF036` | 辅助诊断：`test_qfq_schema_migration.py` 静态耦合匹配 `0`、隔离连续单跑 `5/5 PASS` |
| `eiso-attribution-exemption-oi29.json` | `3,237` | `54` | `FFD7E54B78F2BDA992414FF321CD1787F0DF4E02218707DA1CA56284E187A2DE` | 另立归因排除件（`code_related_net_added` 为 `0`、`excluded_oi_id="OI-29"`、`waived_acceptance=true`、`OI-29` 保持 `OPEN`） |

> 注：`eiso-attribution-exemption-oi29.json` 与本报告的最终字节、行数与全 64 位 SHA-256 精确锚定于同次 Commit B 落盘的 `MANIFEST-RFP-M2-006-STEP4.json`。

---

## 四、`E_iso` 双层回归、`S54` 与双轨环境口径对照

| 层级 | `S54` 硬门（54 实存文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1**（`ade7024b`） | `754 passed, 1 failed, 12 skipped`（`95.83s`） | `5,543` | `5,359` | `95` | `16` | `73` |
| **Layer 2**（`e2c0fa8c`） | `754 passed, 1 failed, 12 skipped`（`159.94s`） | `5,549`（`+6` 新单测） | `5,364`（`+5`） | `96`（`+1` `OI-29`） | `16`（`+0`） | `73`（`+0`） |

- `S54` 在 L1 与 L2 均仅失败同一条 `tests/test_delivery_stats.py::test_sync_config_and_preloaded_cost[SPEC-T3-OBS-001-scope-and-overhead]`（他线 `eb25b467` 存量）；全量命令行维持统一忽略口径 `--ignore=tests/test_consume_whitelist_guard.py --ignore=tests/test_qmt_align_check.py`。
- 隔离运行全程使用 `QS_FM_EXPORT=0`、`QS_ONDEMAND_EXPORT=0`、`QUANTSTUDIO_DATA_ROOT=<tmp>`，工作树未生成 `data/fm_export` 或 `data/qs_export`。
- **`pip_freeze` 与环境/豁免多轨口径**：
  1. 原生及常规豁免原件（`eiso-env-eval.json` 未改）：因共享 `.git/config` 为 `core.autocrlf = "true"` 且原始 `net_added=1`，`env_signature_ok = false`、`eiso_gate_raw.waived_acceptance = false`、`eiso_gate_waived.waived_acceptance = false`；
  2. 用户裁定归因排除轨（`eiso-attribution-exemption-oi29.json`）：按选项 A 归因排除非本次变更引入的 `OI-29` 后，`code_related_net_added` 值为 `0`、`waived_acceptance = true`、`OI-29` 维持 `OPEN`。
