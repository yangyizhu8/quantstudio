# `RFP-M2-002`（`M2-S1` / `M1-D2`）Step ④ 验收报告（`W5 → W2` 17 字段交接契约）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-002`（对应 `spec.md v1.0 ACTIVE §5.1`、`M2-S1` 与 `未完成与独立登记清单.md M1-D2`） |
| 流程阶段 | **Step ④ 验收报告（待审核会话复核放行 Step ⑤；尚未合并 `main`、尚未 `push`）** |
| 隔离分支 | `rfp-m2-002-m2-s1-handoff-manifest`（基于 `ee99f1d69dd29ae5d000e28d92b73ac47cfd8160`） |
| 代码提交（Commit A） | `472d6266902a5288f6548f7d5c5dc280ecd8ec57` |
| 本轮知识反哺（`R4`） | 本轮沉淀：`N/A`（理由：本轮系 `M1-D2` 已批准接口契约的代码化落地与既定 `PD-2026-0019/0009` 规则复用，未新增独立跨策略通用缺陷族条目） |
| 日期 | `2026-12-15`（北京时间） |

---

## 一、`G1`–`G8`、细则 1/2/3 闭合与 Step ③ 审核要求须写明的三项说明

### 1.1 `G1`–`G8` 与细则 1/2/3 代码闭合核对

| 审核条件 | 代码与方案闭合落实 | 状态 |
|---|---|---|
| **细则 1**（`UNKNOWN` 默认阻断） | `handoff_manifest.py` 定义 `BLOCKED_VERDICTS = frozenset({"FAIL", "UNKNOWN"})`，`FAIL`/`UNKNOWN` 均在 `P0_preflight` 阻断并记 `HANDOFF_VERDICT_BLOCKED`；`DEGRADED` 放行并写入 `notes` | `CLOSED` |
| **细则 2**（`contract_table` LF 单源算法） | `compute_contract_table_sha256()` 归一化 `\r\n`/`\r`→`\n` 后算 SHA-256，生产与校验双端同调；产物/报告/本地源码走原字节 `compute_raw_file_sha256()` | `CLOSED` |
| **细则 3**（`require_handoff_manifest` 过渡与切换） | `run_deploy` 默认 `require_handoff_manifest=False`（显式/旁挂存在即全套严审，缺席记 `ABSENT_COMPAT` 进 `params`/`notes`/`P0.details`）；方案 `v1.1 §5.3` 已登记 `OI-M2-S1-STRICT` 三项切换触发条件 | `CLOSED` |
| **`G1`–`G8` 全部八项** | `G1` 导出目录一致、`G2` `ACTIVE_SPEC v1.0 + {§4.5, §5.1}`、`G3` JSON/MD 对齐报告一致、`G4` `strict_gate` 下 `ensure_source` containment、`G5` 40 位 hex + `git cat-file -t` 且 `strict_gate` 无 `.git` 报 `NO_GIT_REPO`、`G6` 从 `_PROFILE_TEMPLATE_MAP` + `VALID_PROFILES` 派生 4 项注册表、`G7` `db_fallback_reason` 4 项白名单、`G8` 本地源码实算原字节 SHA-256 或 `strict_gate` fail-closed | `CLOSED` |

### 1.2 Step ③ 审核回执要求明确写明的三项边界与操作说明

1. **修前必红性质说明**：`pre-fix-red-ee99f1d6.txt` 的修前必红为在基点 `ee99f1d6` 缺失 `quantstudio/ptrade_deploy/handoff_manifest.py` 引发的**收集级 `ImportError`（`1 error during collection`, `EXIT_CODE=2`）**，不是断言级红。
2. **非 `strict_gate` 边界与生产路径红线**：在非严格模式（`strict_gate=False`）且显式传 `allow_no_git_repo=True` 时，`handoff_manifest.py` 仍允许无 `.git` 仓走 `SKIPPED_NO_REPO`（无本地源码回溯时记 `FORMAT_ONLY_NON_STRICT`）；**所有生产入口（CLI / PyQt / Web 传 `default_policy()`）必须始终保持 `strict_gate=True`**，确保 `G4`/`G5`/`G8` 强制 fail-closed。
3. **主仓未跟踪方案 `v1.1` 与 Step ⑤ 路线 A 合并提示**：设计文档 `v1.1`（`docs/m2-s1-w5-w2-handoff-manifest-design.md`，`22,276 B` / SHA-256 `4ECD003B889FC7EFA403964AAB169559EDFD07AA4984AD0806A71A92203F6F7F`）当前在主仓 `QuantStudio` 工作树中处于未跟踪状态 `??`；**在 Step ⑤ 路线 A 合并 `472d6266`（及本 Step ④ 提交）至主仓 `main` 时，须核验磁盘与分支 Blob 逐字节一致后一并带走转为 Git 受跟踪文件，严禁遗留未跟踪同名文件阻断合并**。

---

## 二、Commit A（`472d6266`）变更范围与 Git Blob 精确指纹

> 严格遵守范围红线：**未修改 `quantstudio/ptrade_deploy/deliver.py`、`quantstudio/strategy_compiler/orchestrator.py`（` M` 保护态）、`backtest_engine.py`、`run_ptrade_strategy.py`、任何策略源码、`v1.0` 冻结目录与任何 `.rs` 文件；主仓 `main` 保持 `ee99f1d6` 未动，未执行 `git push`**。

| 文件路径（纯 LF，0 `\r\n`） | `ee99f1d6` 旧态 | Commit A（`472d6266`）规格 / Git Blob 全 64 位 `SHA-256` | 改动说明 |
|---|---|---|---|
| `docs/m2-s1-w5-w2-handoff-manifest-design.md` | 未入库（`ABSENT`） | `22,276 B` / `170` 行 / `4ECD003B889FC7EFA403964AAB169559EDFD07AA4984AD0806A71A92203F6F7F` | `v1.1` 书面方案（闭合 `G1`–`G8`、细则 1/2/3 与 `OI-M2-S1-STRICT`） |
| `quantstudio/ptrade_deploy/schemas/w5_w2_handoff_manifest.schema.json` | 不存在（`ABSENT`） | `2,551 B` / `113` 行 / `E855AD7BAE808054317A0431BD8858FD3E4E1098A47DE72378991550DCF12750` | Draft-07 Schema（17 必填 + 2 受控可选，`additionalProperties: false`） |
| `quantstudio/ptrade_deploy/handoff_manifest.py` | 不存在（`ABSENT`） | `29,392 B` / `677` 行 / `E18FE560D2AD96D3FE8FF5E0552D568791D515A4B4FE4BED6D879BF1EC84F98E` | 17 字段与 `G1`–`G8` 校验器、单源 LF `contract_table` 哈希及构造器 |
| `quantstudio/ptrade_deploy/config.py` | 已存在（`+11` 行） | `20,009 B` / `409` 行 / `3A69223F67F1F61163D53D6AA2C80E5E281E4FE1363321A6F73F7A30756ED737` | `DeployConfig` 新增可选字符串字段 `handoff_manifest` |
| `quantstudio/ptrade_deploy/runner.py` | 已存在（`+63/−2` 行） | `22,325 B` / `485` 行 / `5B68728500592B756FCFF81A9A90FA6773E8B95D95454BFC7AC77A8DFEF11C76` | `run_deploy` 在 `P0_preflight` 接入交接校验，保持 `deliver.py` 确定性 |
| `tests/test_m2_s1_handoff_manifest.py` | 不存在（`ABSENT`） | `27,258 B` / `713` 行 / `C0EBE9EF106D61847617E8852C50F5390F571D97B9DD54C2BEEAFA2B570F7D7E` | `39` 条单测（全覆盖 17 字段、`G1`–`G8`、细则 1/2/3 与跨次 SHA 不变性） |

- `git diff --stat ee99f1d6..472d6266`：`6 files changed, 1747 insertions(+), 2 deletions(-)`（完整补丁见 `rfp-m2-002-ee99f1d6-to-472d6266.diff`）。

---

## 三、`docs/evidence/rfp-m2-002-step4/` 实跑证据汇总（`10` 件 + 本报告 + `MANIFEST`）

| 文件名（纯 LF 无 BOM） | 字节数 | 行数 | 全 64 位 `SHA-256` | 内容摘要 |
|---|---|---|---|---|
| `pre-fix-red-ee99f1d6.txt` | `1,337` | `20` | `3D11B92EC2A4DBC128438E925C4C1D9171441A90C5BA3EB01B3F4251ECAB67E2` | `ee99f1d6` 修前必红：收集级 `ImportError`（`1 error in 0.61s`，`EXIT_CODE=2`） |
| `post-fix-green.txt` | `5,135` | `52` | `7849F087780FEB6DA9ADC79580701743689173368276A08D055D11544619DB80` | `472d6266` 专项单测：`39 passed in 11.56s`（`EXIT_CODE=0`） |
| `deploy-suite-23files.txt` | `2,045` | `35` | `6B91345A167509FBD69F79DFD17EA4A0A75E4DB6BCE776368C02BD5FA98538EE` | `23` 文件 deploy 关联套件：`262 passed, 12 skipped, 8 warnings in 21.20s` |
| `eiso-layer1-s54.txt` | `2,536` | `41` | `F9BC79CAB33BEF272C95A03AF276A26AB928650101206D68BD896061C6AC2454` | Layer 1（`ee99f1d6`）`S54` 硬门（54 文件）：`686 passed, 12 skipped, 8 warnings in 118.39s` |
| `eiso-layer1-ee99f1d6.json` | `12,434` | `142` | `19CB009EF88C0589A71FA98BD2BF15E59203F98481AD05E636129311F8D9136C` | Layer 1 全量 `5,165` 项（`4965P / 111F / 16E / 73S`，`1804.63s`） |
| `eiso-layer2-s54.txt` | `2,536` | `41` | `2D0C7BFDB3FBEBC2DA45BF8B978006C634C9FAD01A2AFD8041F2C29A952E3E7D` | Layer 2（`472d6266`）`S54` 硬门（54 文件）：`686 passed, 12 skipped, 8 warnings in 121.94s` |
| `eiso-layer2-472d6266.json` | `12,627` | `149` | `B55D9F47A7F03D038755A2939AC6AEB1CEBA443B444263F5B8D530949879BAF5` | Layer 2 全量 `5,204` 项（`5004P / 111F / 16E / 73S`，`1782.31s`；`added=0, fixed=0`） |
| `pip-freeze-l2.txt` | `8,416` | `432` | `8614143D8BA02AD8E95E6EC991AF8A4CB2E2ABBD429F057817FE19D36B0F33DA` | `432` 包 `OI-19` 配方原件（二次运行自校验一致，`normalized_sha256: 62024762...F685A8F`） |
| `eiso-env-eval.json` | `1,566` | `37` | `3941B14E5261F9805A423E992CAB9FE293F87D1120BD5B1BBD1353FA0F94D7BC` | `pip_freeze` 匹配、`core_autocrlf=true`、`env_signature_ok=False` 与双口径 `eiso_gate` |
| `rfp-m2-002-ee99f1d6-to-472d6266.diff` | `90,541` | `1,830` | `A9AFB95F8AE4C5A04E3A4FB872FBC803F6F5F4D76368B2986B31DB5256090A7F` | `git diff ee99f1d6..472d6266` 完整补丁（6 文件） |

---

## 四、`E_iso` 双层回归读数、`pip_freeze` 与环境豁免披露

> **严谨口径声明**：全量 `pytest` 存在既有 `111` failed + `16` errors，**本报告严禁写成全量无失败**。真实结论为：**与 `472d6266` 本修代码相关的新增失败为 `0`（`Fail(L2) \ Fail(L1) == ∅` 且 `Fail(L1) \ Fail(L2) == ∅`）**；全量新增的 `39` 条 `test_m2_s1_handoff_manifest.py` 用例全部 `PASSED`（`4,965 → 5,004`）。

| 层级 | `S54` 硬门（54 实存文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1**（`ee99f1d6`） | `686 passed, 12 skipped, 0 failed, 0 errors`（`118.39s`） | `5,165` | `4,965` | `111` | `16` | `73` |
| **Layer 2**（`472d6266`） | `686 passed, 12 skipped, 0 failed, 0 errors`（`121.94s`） | `5,204`（`+39` 新单测） | `5,004`（`+39`） | `111`（`+0`） | `16`（`+0`） | `73`（`+0`） |

- **逐节点差集**：`added_count = 0`（`Fail(L2) \ Fail(L1) == ∅`）、`fixed_count = 0`（`Fail(L1) \ Fail(L2) == ∅`），零波动、零重跑刷绿。
- **`pip_freeze` 与环境签名说明**：
  - `pip_freeze` 共 `432` 包，两次采集自校验通过，`normalized_sha256 = 620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F` 与 `OI-19` 固定基准 `PIP-FREEZE-20261210-R15.txt` **100% 匹配**；
  - 因共享系统 `.git/config` 为 `core.autocrlf = "true"`（未修改仓库全局配置；L1/L2 隔离树均以 `-c core.autocrlf=false -c core.eol=lf` 检出，Commit A 6 文件与 Commit B 全部证据文件的 Git Blob 与磁盘实测均纯 LF 无 BOM），`eiso_gate_eval.py` 如实输出 **`env_signature_ok = False`**、**`eiso_gate_raw.unwaived_verdict = False`**、**`eiso_gate_waived.waived_acceptance = True`**（已严格分开陈述原始与豁免口径，供用户与审核方知情裁定）。
