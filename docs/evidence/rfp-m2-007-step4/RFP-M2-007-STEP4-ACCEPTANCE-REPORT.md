# `RFP-M2-007`（`M2-S6` / `GAP-M1-03` / `M1-D3`）Step ④ 验收报告（选项 A 归因豁免，保留原件）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-007`（对应 `spec.md v1.0 ACTIVE §5.2 / §8 M2`、`M2-S6`、`GAP-M1-03`、`M1-D3`，遵循 `/decisions/239`） |
| 流程阶段 | **Step ④ 验收报告（选项 A 归因豁免，待审核席复核放行 Step ⑤；尚未合并 `main`、尚未 `push`、未写交易仓）** |
| 隔离分支与基点 | `rfp-m2-007-m2-s6-g2-pass-through`（基于 `3bd77f610047dd88236406e228ca02c7e160f996`） |
| 代码提交（Commit A） | `1a6bed919222155eb584f90e384108e5049e185a`（`4 files changed, 1469 insertions(+)`, 纯新增，零修改既有代码与基线） |
| 选项 A 裁定依据 | `2026-12-18 19:43` 用户裁定 **A（归因豁免）**：原始 `eiso-layer2-1a6bed91.json` 与 `eiso-env-eval.json` 逐字节不动 |
| 本轮知识反哺（`R4`） | 本轮沉淀：`N/A`（理由：本轮系严格遵循 `/decisions/239` 与 Step ② `G1`–`G4` 落地消费层只读双字段透传契约模块与 39 项测试，未新增跨策略通用回测或数据写入缺陷族条目） |
| 铁律 20 口径声明 | 本次交付仅限 Python 侧交付消费层只读适配契约模块（`quantstudio/delivery/g2_pass_through.py`）、对应单测与方案/增补文档，不含任何 `.rs` 文件或 Python↔Rust 语义对齐；**严格不宣称已满足项目铁律 20** |
| 日期 | `2026-12-18`（北京时间） |

---

## 一、Step ② 审核补正项（`G1`–`G4`）闭环核验

| 编号 | 审核指摘摘要 | 闭环落点与验证结论 | 状态 |
|---|---|---|---|
| **`G1`** | 修正设计 `§2.3-3` 限定表述，与 `§4.4` `CONFLICT` 行完全对齐 | `design v1.1 §2.3-3` 拆分为「典型不适用情形（`cloud_comparison == "UNKNOWN"`）」与「异常冲突情形（上游仍触发 `L800–804` 使 `r["cloud_comparison"] ∈ {"EQUAL","NEWER","OLDER"}`）」两类精准说明，与 `§4.4` `CONFLICT` 行及 `T7-04`（3 例参数化 `PASSED`）严丝合缝 | `CLOSED` |
| **`G2`** | 定义 `policy` 与 `applicability_rules` 同时传入时「单源缺失/缺键」组合语义 + 3 类单测 | `design v1.1 §4.2` 确立双源组合矩阵，`_resolve_applicability` 实现一票 `INVALID` 否决、单源有效赢出并强制留痕 `APPLICABILITY_RULES_MISSING` / `POLICY_RULE_MISSING` / `APPLICABILITY_RULES_KEY_MISSING` / `POLICY_APPLICABILITY_KEY_MISSING`；`T7-15` 全部通过 | `CLOSED` |
| **`G3`** | 补跨源版本冲突（未显式传参时）与 `cloud_g2_summary` 混合版本语义 + 单测 | 显式参数未传（`None`）时同样收集 `policy` 与 `applicability_rules` 版本集合并拦截多版本冲突（`RULE_VERSION_CONFLICT`）；`cloud_g2_summary` 输出 `rule_snapshot_versions`、`version_consistency`（`UNIFORM`/`PARTIAL`/`MIXED`/`UNSPECIFIED`）与条件 `rule_snapshot_version`；`T7-16` 全部通过 | `CLOSED` |
| **`G4`** | 定义 `diagnosis` 顶层畸形行为 + 单测；`T7-14` 收严仅测新模块静态边界 | `project_diagnose_sync_result` 对非 Mapping、缺 `items`、`items` 非序列（含 `str`/`bytes`/`dict`）、元素非 Mapping 与非法 `rule_snapshot_version` 均 Fail-Fast 抛 `TypeError`/`ValueError`（`T7-17` 10 项参数化+函数全过）；`T7-14` 仅以 AST 校验 `g2_pass_through.py` 静态边界，`stats.py` 零改动由下表哈希对照独立证明 | `CLOSED` |

---

## 二、`Commit A`（`3bd77f61..1a6bed91`）变更范围与受保护基线零改动证据

> 严格遵守范围红线：**仅以下 `4` 个纯新增文件；`quantstudio/delivery/stats.py`、`tests/test_delivery_stats.py`、`quantstudio/delivery/__init__.py`、GUI/CLI/Web、`26-SDD`、`spec.md v1.0` 与 `issues/08-live-status.md` 均逐字节零变动；主仓 `main` 保持 `3bd77f61` 未合并，交易仓 `e11b2330` 零写入，未执行 `git push`**。

| 文件路径（纯 LF 无 BOM） | `3bd77f61` 旧态 | 终态（Commit A `1a6bed91`）字节 / 行数 / Git Blob 全 64 位 `SHA-256` | 职责说明 |
|---|---|---|---|
| `docs/m2-s6-g2-pass-through-design.md` | 不存在（`ABSENT`） | `48,796 B` / `338` 行 / `24B4EA609A56B16D50059EF201FB19ED5AFA6F2DFA5625FA43D8E2F9DC9F0825` | `v1.1` 技术方案（闭合 `G1`–`G4`，与主仓未跟踪件逐字节一致） |
| `docs/m2-s6-decisions-239-addendum.md` | 不存在（`ABSENT`） | `7,662 B` / `49` 行 / `E27D336767445DA84F4256CCCB091D159EE66F5210B8823A9FDFA029782B746B` | `/decisions/239` 口径对齐增补件（`08-live-status.md L11` 选 `b`） |
| `quantstudio/delivery/g2_pass_through.py` | 不存在（`ABSENT`） | `18,121 B` / `454` 行 / `CE3D93B1D6499ACF5A9639F433C1BD4C847224E1C86C8E3F523B5E88C2DAF09C` | 纯标准库消费层只读双字段透传契约模块 |
| `tests/test_delivery_g2_pass_through.py` | 不存在（`ABSENT`） | `26,802 B` / `628` 行 / `A722A32565FAC009FCF2F8983801E8ED4780C785A1436B59073D5ACDCC0DB2DC` | `T7-01`–`T7-17` 共 `39` 项验收测试 |

- **受保护基线零改动逐位核对（详见 `baseline-immutability-check.json` `F3A5B127…1DEFB59`）**：
  - `quantstudio/delivery/stats.py`：`41,059 B` / `SHA-256 9B6F3BB229FCF04435A401AF603E416CE29AED00C4ACF21CBFF7A1546A5CC8B0`（主仓与隔离树一致，`matched=true`）
  - `tests/test_delivery_stats.py`：`44,178 B` / `SHA-256 B5353D6AF028C0BCFA02090772836B20DED0DBCA953C8782CE29A083435AC5CB`（主仓与隔离树一致，`matched=true`）
  - `quantstudio/delivery/__init__.py`：`1,731 B` / `SHA-256 F1F8E3636721BE5B6D0701FF3F24C1002118DF03951066701AF87452BA650E65`（与 `3bd77f61` 一致）
  - `spec.md v1.0` / `M2 立项表` / `未完成与独立登记清单.md` / `v128` 裁定账本 / `08-live-status.md` / `interface.md` / `WM01-ruling.txt` / `session-attribution.json`：`all_external_and_main_baselines_matched = true`。

---

## 三、`docs/evidence/rfp-m2-007-step4/` 证据汇总（`11` 原件 + `2` 归因件 + 本报告）

| 文件名（纯 LF 无 BOM） | 字节数 | 行数 | 全 64 位 `SHA-256` | 来源与内容摘要 |
|---|---:|---:|---|---|
| `pre-fix-red-3bd77f61.txt` | `1,742` | `27` | `85F412772D06992101E0567E3180288C1DC978BA7F12D2C5EC292B9BF7AFBB35` | 未改动 `3bd77f61` 上跑 `test_delivery_g2_pass_through.py`：`exit=2`（`ModuleNotFoundError` 修前必红） |
| `checker-worktree-and-head.json` | `2,067` | `91` | `5D4783AEFE51BF5579FEC4FB66A6A1AC045A43F14B9437B88D04B4809ED28E8D` | Commit A 下三端清单机检（`--source worktree` 与 `--source head`）：均 `all_passed=true`（`144/144`） |
| `post-fix-green.txt` | `9,221` | `145` | `6DCE2344C3F612B614C3A5C3063DAA3EAB80112FE4191213FD53B426C9B2D991` | Commit A `1a6bed91` 专项 `39 passed in 0.40s` + 对照 `test_delivery_stats.py` `85P + 1F (eb25b467 存量)` |
| `eiso-layer1-s54.txt` | `6,444` | `131` | `73615F5B85C5D13A09D539765A5BB2EB25D3949AD469622EF0338DADE9C009B4` | Layer 1（`3bd77f61`）`S54`：`754 passed, 1 failed (eb25b467 存量), 12 skipped in 99.32s` |
| `eiso-layer1-3bd77f61.json` | `10,899` | `127` | `96B7381775958FE98A5088D9A30C171397FBC7709EF67AFE6531838CA00CA3F4` | Layer 1（`3bd77f61`）全量 `5,561` 项（`5377P / 95F / 16E / 73S`，`1773.80s`） |
| `eiso-layer2-s54.txt` | `6,449` | `131` | `EFF5F9F4D38054D4847097C3AAE62D035A5B49FC29E4E2CA56AE944FB34E1DB4` | Layer 2（`1a6bed91`）`S54`：`754 passed, 1 failed (eb25b467 存量), 12 skipped in 102.90s` |
| `eiso-layer2-1a6bed91.json` | `11,417` | `142` | `19FACDDE16F95B5296878D171E40FBD0F2D547853AD2C15FBEC278F87F78E66D` | **原件未改**：Layer 2（`1a6bed91`）全量 `5,600` 项（`5415P / 96F / 16E / 73S`，`1780.89s`；原始 `net_added=1`） |
| `pip-freeze-l2.txt` | `8,416` | `432` | `32208E8052688AE2C9BEAB3758A3C162FF1E94B459BBB3B609D2B02B3F3DE204` | `432` 包 `OI-19` 配方原件（二次运行一致，`normalized_sha256=620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F`） |
| `eiso-env-eval.json` | `1,311` | `38` | `6E220971F6AD85C0BB2E3ED9F7211B2E4BE05CE15B56591EE48616AB84C6CDCF` | **原件未改**：`Python 3.11.9`、`pip_freeze` 匹配、`core_autocrlf=true`，如实保留 `net_added=1, waived_acceptance=false` |
| `rfp-m2-007-3bd77f61-to-1a6bed91.diff` | `103,704` | `1,493` | `B80C7565E71D109AA2CE0201C26E112069D358C3977DA8631BADE7679E8810F0` | `git diff 3bd77f61..1a6bed91` 完整补丁（`4` 个纯新增文件） |
| `baseline-immutability-check.json` | `4,461` | `92` | `F3A5B127648239B4EB955C794AD7E6410073E2310E5F42DC26B8537731DEFB59` | 10 份既有/外部基线 + 隔离树 `stats.py`/`test_delivery_stats.py`/`__init__.py` 逐位哈希零变动核验 |
| `full-scope-r01-isolated-diagnostic.txt` | `1,917` | `28` | `1A511F727FF316B1DF02B1B2F9F0D9702A9136EDCCC6DC940CC4EB8E13A1B20B` | 新增诊断：静态 0 耦合 + 联合运行 `42 passed (1.10s)` + 5 次隔离跑 `5/5 PASS (0.28s–0.35s)` |
| `eiso-attribution-exemption-full-scope-r01.json` | `3,716` | `53` | `9E6EA11E512B0B2E328EB9383C184AFECA2B7C33A239151A26E5073018E8531A` | 新增归因排除：`raw_net_added=1`、`code_related_net_added=0`、`eiso_gate_if_unrelated_flake_excluded.waived_acceptance=true` |

---

## 四、`E_iso` 双层回归、`S54` 与选项 A 归因豁免口径

> **严谨口径声明**：Layer 2 全量 `pytest` 实测 **96 failed + 16 errors**，原始 `net_added=1`（唯一 `tests.test_full_scope::test_latest_check[SPEC-T3-FULL-001-R01-conflict]`）；`S54` 存在 `1` 例基线 `eb25b467` 遗留失败。经用户 `2026-12-18 19:43` 裁定采用 **选项 A（归因豁免）**：保留原件不动，**原始 net_added=1（唯一 tests.test_full_scope::test_latest_check[SPEC-T3-FULL-001-R01-conflict]）；归因排除后与本次修改相关的新增失败=0**（`5,377 → 5,415`，新增 `39` 项 `test_delivery_g2_pass_through.py` 全部 `PASSED`）。

| 层级 | `S54` 硬门（54 实存文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1**（`3bd77f61`） | `754 passed, 1 failed, 12 skipped`（`99.32s`） | `5,561` | `5,377` | `95` | `16` | `73` |
| **Layer 2**（`1a6bed91`） | `754 passed, 1 failed, 12 skipped`（`102.90s`） | `5,600`（`+39` 新单测） | `5,415`（`+38` 净计、`+39` 新单测全 `PASSED`） | `96`（`+1` 仅 `full_scope R01-conflict`） | `16`（`+0`） | `73`（`+0`） |

1. **选项 A 归因排除依据**（详见 `eiso-attribution-exemption-full-scope-r01.json` 与 `full-scope-r01-isolated-diagnostic.txt`）：
   - `Commit A` 仅含 `4` 个纯新增文件；静态检查 `tests/test_full_scope.py` 与 `quantstudio/pipeline/full_scope.py` 对 `g2_pass_through` 匹配数均为 `0`；
   - 同进程联合跑 `test_delivery_g2_pass_through.py` + `test_full_scope.py -k "t7_ or test_latest_check"` 结果 **`42 passed in 1.10s`**；隔离连续复跑 `R01-conflict` **`5/5 PASS`**（`0.28s–0.35s`）；
   - 机理锚点位于 `quantstudio/pipeline/full_scope.py:32-33, 297-307`（SQLite `PRAGMA synchronous=FULL` 下 `timeout_ms=0` 与硬 `_BUSY_MS=100` 预算在 30 分钟长跑 Windows I/O 抖动下偶发 `ScopeError("BUDGET")`）；不越界修改该卡 02 测试文件。
2. **环境签名与豁免双口径**：`Python 3.11.9`，`pip_freeze` `432` 包匹配 `OI-19`；原件 `eiso-env-eval.json` 保持 `net_added=1, waived_acceptance=false` 不动；在 `eiso-attribution-exemption-full-scope-r01.json` 另立 `eiso_gate_if_unrelated_flake_excluded`：因系统 `core.autocrlf=true`，如实记 `env_signature_ok=False`、`unwaived_verdict=False`，在归因排除 `code_related_net_added=0` 且隔离树全件纯 LF 无 BOM 条件下记 **`waived_acceptance=True`**。
