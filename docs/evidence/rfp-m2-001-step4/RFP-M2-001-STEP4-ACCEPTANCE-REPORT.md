# `RFP-M2-001` Step ④ 验收报告（`run_robustness_suite.py:535` 配置漂移修复）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-001`（对应 `spec.md v1.0 §4.4 / §8 M2` 与 `未完成与独立登记清单.md GAP-M1-04`） |
| 流程阶段 | **Step ④ 验收报告（待审核会话复核放行 Step ⑤；尚未合并 `main`、尚未 `push`）** |
| 隔离分支 | `rfp-m2-001-suite-parity`（基于 `b098ae1ead5ea851851aba1f8b55d3a8cfb97dba`） |
| 代码提交（Commit A） | `dedd5a221c00992314b8cacf83d9a9593c5d79fc`（前置 Step ③ 提交：`716e1930e377b134a6b79ab3802d0e0fc2b1327a`） |
| 本轮知识反哺（R4） | 本轮沉淀：`N/A`（理由：本轮系 `R5.5` 既有参数透传缺陷修复与契约补正，未抽象为新跨策略通用规则族） |
| 日期 | `2026-12-15`（北京时间） |

---

## 一、Step ③ 审核条件 `F1`–`F3` 逐项闭合核对

| 编号 | 审核要求 | 落实与实测锚点 | 状态 |
|---|---|---|---|
| `F1.1` | `wf` 补充 `resolved_engine_params` 与 `config_parity_ok` 并通过 `_validate_against_schema` | `skills/quantstudio-strategy-compiler/schemas/robustness_report.schema.json` 在 `wf.properties` 新增可选 `resolved_engine_params`（object 或 null）与 `config_parity_ok`（boolean 或 null），维持 `additionalProperties: false`；`run_robustness_suite.py` 在 `run_suite()` 落盘两字段，真实 `jsonschema` 下 `_validate_against_schema == True` | `CLOSED` |
| `F1.2` | 明确注明缺省费率/滑点列使用 `DEFAULT_TRADE_COST` | `_resolve_fold_engine_params()` 输出 `cost_source`（`"config_csv"` / `"config_csv_plus_DEFAULT_TRADE_COST"` / `"DEFAULT_TRADE_COST"`）与 `cost_defaulted_fields` 列表；`_build_trade_cost()` 对缺省字段以 `DEFAULT_TRADE_COST` 基准补齐（全缺失时返回 `None` 由 `run_ptrade_strategy.py:413` 使用 `DEFAULT_TRADE_COST`） | `CLOSED` |
| `F1.3` | 校正 `etf_t0` 仅判 `"true"` 漏洞 | 定义 `_TRUTHY_BOOLS = {"true", "1", "yes", "on"}` 与 `_FALSY_BOOLS = {"false", "0", "no", "off"}`；非空 `etf_t0` 命中 truthy 或不在 falsy 集均 fail-closed 抛 `ValueError`（`run_suite` 退出码 `4`） | `CLOSED` |
| `F2` | 实跑证据落 `docs/evidence/` 并带全 64 位 SHA-256 | 全部 `13` 件实跑证据与本报告、`MANIFEST` 扁平落盘于 `docs/evidence/rfp-m2-001-step4/`（0 子目录），见第二节与第三节 | `CLOSED` |
| `F3` | 全量回归严禁写成「全绿」，须写「无新增失败」（如实呈报差集） | 本报告第四节明确声明**不宣称全量零失败（绝不写成「全绿」）**；按严禁重跑刷绿纪律原样留存 `5,165` 项 `E_iso` 读数，如实说明**与本修代码相关的新增失败为 `0`**，并单独归因 1 例无关壁钟抖动（`0.606ms`，单模块 `15 passed`） | `CLOSED` |

---

## 二、Commit A 变更范围与代码新旧 SHA-256（相对 `b098ae1e`）

> 严格遵守范围红线：**未修改 `backtest_engine.py`、`run_ptrade_strategy.py`、任何策略源码、`G1–G6` 阈值、Rust 代码及 `GAP-M1-05`；主仓 `main` 保持 `b098ae1ead5ea851851aba1f8b55d3a8cfb97dba` 未动，未执行 `push`**。

| 文件路径（纯 LF，0 `\r\n`） | `b098ae1e` 旧规格 / 全 64 位 `SHA-256` | Commit A（`dedd5a22`）新规格 / 全 64 位 `SHA-256` | 改动说明 |
|---|---|---|---|
| `skills/quantstudio-strategy-compiler/scripts/run_robustness_suite.py` | `27,663 B` / `635` 行 / `6A338CE35F9AE1F4313A55B6FF23B9DE246BB7C234A2B5FE458226913283DC7D` | `34,751 B` / `797` 行 / `B5F6E5E9C2ADE04554065B8E33559FD71C52E808EBFC37F276BEC45AEEE9F374` | 语义反解对齐 `backtest_engine.py:485–493`、`etf_t0` 严格布尔、BOM/CRLF 容忍、`cost_source` 标注、`CONFIG_DRIFT` 阻断 `G5`、`wf` 记录解析参数与 parity 状态 |
| `skills/quantstudio-strategy-compiler/schemas/robustness_report.schema.json` | `7,073 B` / `185` 行 / `9505744499D7753030035B2722454BC79F1A30C379BE6640399A11B56EF00103` | `8,296 B` / `222` 行 / `D6690447D826067352FC922BCBA83477E4685C53B58191318120A7061778C580` | `wf.properties` 新增可选字段 `resolved_engine_params` 与 `config_parity_ok`，保持 `additionalProperties: false` |
| `tests/test_r55_fold_config_parity.py` | 不存在（`ABSENT`） | `19,961 B` / `591` 行 / `89009CA9EB9536280C6EC1AA3EA84B9E2F01C733B28D0CB7B3BA41FA683DA4BB` | 新增 `28` 条单测（含 BOM/CRLF、5 种语义映射、未知/`minute-bar`/`etf_t0` fail-closed、`cost_source`、`CONFIG_DRIFT` 阻断与 Schema 验证） |

- `git diff --stat b098ae1e..dedd5a22`：`3 files changed, 802 insertions(+), 12 deletions(-)`（完整 diff 见 `rfp-m2-001-b098ae1e-to-code-commit.diff`）。

---

## 三、实跑证据汇总与全 64 位 SHA-256 索引（`F2`）

### 3.1 定向单测、`selftest` 与切片库诊断重跑

1. **修前必红（`b098ae1e` 代码 + 扩展后 `test_r55_fold_config_parity.py`）**：`exit = 1`，**`28 failed in 2.28s`**。
2. **修后全绿（Commit A `dedd5a22`）**：`exit = 0`，**`28 passed in 1.39s`**。
3. **`robustness_selftest.py --all`**：`exit = 0`，**`[selftest] ALL GREEN: {'mc_direction': True, 'hash_tamper': True, 'iteration_cap': True}`**（`pos_mean p=0.0010`, `zero_mean p=0.5824`, `neg_mean p=1.0000`, `hash_tamper exit=2`, `iteration_cap exit=3`）。
4. **独立 `inode` 物理切片 DB 实跑 `etf_theme_rotation`（`DIAGNOSTIC_RUN_ONLY`，禁 `os.link`）**：
   - 切片库：`%TEMP%\qs_rfp_m2_001_step4_db\quantstudio.db`（`76,558,336 B`，`st_ino = 2251799816738350 != 主库 253890428993241062`，无 `qfq_aux.db`，跑后已清理）；
   - 输入：带 BOM/CRLF 的归档原件 `m1d4-r2-{config,daily_stats,trades,round_trips}.csv`；
   - 运行输出：`exit = 3`，`overall = "FAILED"`，`schema_ok = True`；`wf.resolved_engine_params` 为 `0.4.0-next_open_basket` / `next_open` / `daily-bar-v1` / `callback_basket` / `cost_source = "config_csv"`；`wf.config_parity_ok = true`（5 折输出 `config.csv` 逐折一致）；
   - **原始门控读数（不以收益/G5 转绿为验收，因样本 `R4 BLOCKED` 仍标 `DIAGNOSTIC_RUN_ONLY`）**：`G1 = -0.1240 FAIL`、`G2 = -0.3692 FAIL`、`G3 = -0.2795 FAIL`、`G4 = 0.4484 (863 trips) PASS`、**`G5 = 0.0000 (0/5 valid folds positive) FAIL`**、`G6 = 0.9401 FAIL`。

### 3.2 `docs/evidence/rfp-m2-001-step4/` 全部 `13` 件实跑证据清单（0 子目录）

| 文件名 | 字节数 | 行数 | 全 64 位 `SHA-256` | 内容摘要 |
|---|---|---|---|---|
| `pre-fix-red-b098ae1e.txt` | `18,560` | `229` | `32424504A6060C036E87679978CBE11F5D86DFF01F8D95EA95C091A21AC5890D` | `b098ae1e` 原码修前必红：`28 failed in 2.28s`（`exit=1`） |
| `post-fix-green.txt` | `3,756` | `40` | `7B3B81654FD66E692A779483C9468FD265937A657E5C6E8BD6859CF0DE67412D` | `dedd5a22` 修后单测：`28 passed in 1.39s`（`exit=0`） |
| `robustness-selftest-all.txt` | `341` | `6` | `1FB5A53DC928280A705252296AC64CE6EAAEF9092105EF69A6F00D8B771C17D1` | `robustness_selftest.py --all`：`ALL GREEN`（`exit=0`） |
| `diag-slice-rerun-robustness-report-iter0.json` | `7,829` | `215` | `026095921EF552256546ABB8E1F82FD87C131209FE30F08D9D37C86389135F6F` | 本次 `dedd5a22` 切片库运行报告（含 `resolved_engine_params` / `config_parity_ok=true` / `G5 0/5 FAIL`） |
| `diag-slice-rerun-summary.json` | `5,402` | `112` | `1F09E6E6594D145627C1FC08DAD2C054ED320E49D50E614B86A3D9A3DD98FA36` | 5 折 `config.csv` 实际参数对比、切片 `st_ino` 与 stdout 摘要 |
| `eiso-layer1-s54.txt` | `2,385` | `38` | `B887255670A0372CC44B933853266507C9AF7DF60D2165678612740FF52121A2` | Layer 1 `S54` 硬门（`686 passed, 12 skipped, 0 failed, 0 errors`） |
| `eiso-layer1-b098ae1e.json` | `13,547` | `157` | `14665D080E75D34082BDF21005244F619389A366A74B282BA151F05062D6B895` | Layer 1 全量 `5,137` 项（`4947P / 116F / 16E / 58S`）与精确 `Fail(L1)` 集合 |
| `eiso-layer2-s54.txt` | `2,447` | `40` | `6597FFF1524E23CA3FA9C52AB5BA5747DA07617F696A1CFD732113F8771748AF` | Layer 2（`dedd5a22`）`S54` 硬门（`686 passed, 12 skipped, 0 failed, 0 errors`） |
| `eiso-layer2-dedd5a22.json` | `14,220` | `166` | `293097C3E6FECE6AA61E077F3C7C84F7B98977F71B32F68A73DABF8086F0020A` | Layer 2 全量 `5,165` 项（`4975P / 116F / 16E / 58S`）与原始差集集合 |
| `flake-minutes-write-scope-attribution.txt` | `2,435` | `32` | `F348D56922F4CEF11B62DBB5E957537720B617FB31E95A3D6DAEE4BB3D564EEF` | 无关 `0.606ms` 壁钟抖动归因（`writers.py:451-457`）与单模块 `15 passed` 原文 |
| `pip-freeze-l2.txt` | `8,416` | `432` | `0399795BA555DD2CF10D94830F7A51F2EB3ADA3F658225B35280857ABAF12805` | `432` 包 `OI-19` 配方原件（两次采集一致，`normalized_sha256: 62024762...F685A8F`） |
| `eiso-env-eval.json` | `1,754` | `37` | `A6BE8099AE5672B4E09DEF87E547A0DBFBB5F0C4EB1D9D61854846D3AADD386B` | `pip_freeze` 匹配、`core_autocrlf=true`、`env_signature_ok=False` 与双口径 `eiso_gate` |
| `rfp-m2-001-b098ae1e-to-code-commit.diff` | `35,955` | `918` | `B50BB4BBEBF3E2EC7EDFB5599FF2FA3BB268A50D37A7A3722450D7C28295BAA5` | `git diff b098ae1e..dedd5a22` 完整补丁 |

---

## 四、`E_iso` 双层回归读数、`pip_freeze` 与无关抖动如实披露（`F3`）

> **严谨口径声明（遵守 `F3`）**：全量 `pytest` 存在既有 `116` failed + `16` errors，**严禁将全量回归写成「全绿」**。本轮结果真实表述为：**与 `dedd5a22` 本修代码相关的新增失败为 `0`**；同时按「严禁重跑刷绿」纪律，原样披露全量运行中的 1 例无关壁钟抖动。

| 层级 | `S54` 硬门（54 文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1**（`b098ae1e`） | `686 passed, 12 skipped, 0 failed, 0 errors`（`99.18s`） | `5,137` | `4,947` | `116` | `16` | `58`（`50 + 8`） |
| **Layer 2**（`dedd5a22`） | `686 passed, 12 skipped, 0 failed, 0 errors`（`111.67s`） | `5,165`（`+28` 新单测） | `4,975`（`+28`） | `116`（`-1 + 1`） | `16` | `58`（`50 + 8`） |

- **`Fail(L1) \ Fail(L2)`（减少 `1` 项）**：`tests.test_quality_orchestrator::test_d4_force_state_inactive_allows_write_path`。
- **`Fail(L2) \ Fail(L1)`（原始新增 `1` 项，与本修无关）**：`tests.test_minutes_write_scope::test_b7_switch_off_no_detection_no_wait`：
  - **报错原文**：`assert (True is True and 0.0006060600280761719 == 0.0)`；
  - **代码根因**：`quantstudio/pipeline/writers.py:451-457` 的 `wait_for_scope()` 使用系统壁钟 `datetime.now().timestamp() - t0` 计算 `waited`，而 `tests/test_minutes_write_scope.py:177` 断言精确浮点 `waited == 0.0`，全量串行高负载下两行间发生 `0.606ms` 时钟跳变；
  - **无关性与复核**：`dedd5a22` 仅改 `run_robustness_suite.py`、`robustness_report.schema.json` 与 `test_r55_fold_config_parity.py`，未触碰 `writers.py` 或 `test_minutes_write_scope.py`；单独复跑 `pytest tests/test_minutes_write_scope.py -v` 为 **`15 passed in 1.40s`**（该例 `PASSED`）。按严禁重跑刷绿及 Step ④ 不扩范围纪律，原样留证不掩盖、不顺手改码。
- **`pip_freeze` 与环境签名说明**：
  - `pip_freeze` 共 `432` 包，二次采集自校验通过，`normalized_sha256 = 620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F` 与 `OI-19` 基准 `PIP-FREEZE-20261210-R15.txt` **100% 匹配**；
  - 因共享 `.git/config` 为 `core.autocrlf = "true"`（未修改仓库全局配置；本隔离树以 `-c core.autocrlf=false` 检出且改动 3 文件磁盘均为纯 LF），`eiso_gate_eval.py` 如实输出 `env_signature_ok = False`；按原始全量 `net_added = 1` 时 `unwaived_verdict = False, waived_acceptance = False`；剔除上述已证无关 `0.606ms` 壁钟抖动（`code_related_net_added = 0`）后按 LF 物理一致与 `pip_freeze` 匹配口径记 `waived_acceptance = True`。

---

## 五、Step ⑤ 准入边界（待审核确认与用户批复后方可执行）

1. 本分支 `rfp-m2-001-suite-parity` 现包含：代码修正提交 `dedd5a22`（Commit A）与本 Step ④ 证据落盘提交（Commit B），均仅驻留隔离分支，**未合并进 `main`、未推送远程**。
2. 如审核会话认为上述 1 例 `writers.py:451-457` `0.606ms` 壁钟抖动不影响 `RFP-M2-001` 验收，请审核签认 Step ④ 通过并呈请用户按六步流水线 Step ⑤ 确认是否合并进 `main`（及触发铁律 14 同步 `QuantStudio-trading`）与后续双仓推送。
