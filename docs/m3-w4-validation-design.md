# W4 框架基座修补（v2.1 SPEC-W4-BASE-001）验证设计

[SDD-SYNC: v2.1 SPEC-W4-BASE-001]

- **任务与基线**：`SPEC-W4-BASE-001 / REQ-W4-01` 阶段 1B「W4 框架基座修补」；唯一基线 `C3 = ab64fd462ef480f930baa6acadb68c35f466e355`；隔离树 `D:\orca\QuantStudio\m3-w4-base-v21`（`git -c core.autocrlf=false -c core.eol=lf worktree add --detach` 从 `C3` 建立）。
- **性质**：框架层最小保守修复的设计与验收方案（六步流水线①书面方案）；不改具体策略、Rust、未批路径、报告 schema、阈值或统计规则；不宣称阶段 1B 验收闭环或自审批准。
- **依据**：现行 `spec.md v2.1 §4.4`（`D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\spec.md`，SHA-256 `C3DA02104AF73569C0DFC26EDA0D44411FFB8553866AFB04D46DA920B35AB832`）、`D:\m3b3ev\stage1b-c3-reconcile-pack\REPORT.md §4`（SHA-256 `470CDD3139D69ADA58AE86D770DC3E9D6AF146418551BCCE6AFB36367B260DA8`）、`20261226-独立快核-Item9阶段1Bv2.1规范落盘纯Diff.md`（SHA-256 `47ABC681F74FBE5F5D944ED058E7B101F1C63AC5B4067C32847693C1905CD151`）。

## 一、问题与根因（M1–M7）

| 项 | 业务根因 | 最小修复落点 |
|---|---|---|
| M1 | R5.4 预建假 `run_dir`/`oos_dir` 与假 `config.csv`，丢弃 `run_backtest` 返回的真实 `output_dir`；缺件可能抛 `FileNotFoundError` | `run_optimization_study.py` 改为消费真实 `output_dir`；缺 `config/daily_stats/trades` 任一记 trial/fold `FAILED`（NaN/None），不伪造、不崩溃 |
| M2 | R5.4 硬编码 `daily-bar-v1`/`legacy`/`cost=None`/`etf_t0=False`，与 R5.5 `_resolve_fold_engine_params`/`_build_trade_cost` 双解析漂移 | R5.4 复用 R5.5 同一解析/成本构建；非法语义或非有限成本输出 `[R5.4] CONFIG_ERROR`、exit 4，不新增引擎默认 |
| M3 | R5.5/R5.4 忽略 evidence 的 `backtest_db_path`，固定回退默认库 | evidence 非空路径逐字透传，仅非 `None` 加 `run_backtest(db_path=...)` kwarg；缺失/空按旧行为回退默认库并输出含 `WARN`/`backtest_db_path`/`db_path_source=DEFAULT` 告警；存在但非法/不存在严格透传由引擎 fail-closed，不回退默认；`db_path_source`/`db_path_used` 只写 stdout/stderr，不写报告 JSON 新键 |
| M4 | `qs-compile import --target qmt` 不跑 smoke 恒 `PARTIAL` 却退 1；异常未映射 | 仅 `qmt` 且 `status in ("PASS","PARTIAL")` 退 0；`dual` 保持仅 `PASS` 退 0；`FAILED`/`BLOCKED` 非 0；`StrategyPipelineError`→5、`ContractValidationError`/`ValueError`→2（与 `cmd_package` 一致） |
| M5 | `validate_local_strategy._load_semantics` 从 cwd 相对读配置，缺失/坏 JSON 静默 `{}`（fail-open） | 默认配置锚定仓库根 `config/strategy_fidelity_gates.json`；缺失/非法/non-object/缺 `semantics` 对象追加 `LOCAL-SEMANTICS-CONFIG` `BLOCK` 并 `ok=False` |
| M6 | `orchestrate_source` capability 固定 `"ptrade-default"`、smoke 固定 `"daily-bar-v1"`，且 capability/smoke 不透传 `db_path`；`run_smoke_backtest` 无 `db_path` | `profile_for_gate = engine_profile or "daily-bar-v1"` 统一用于 capability 与 smoke；`_inspect_capabilities(strategy_id, profile_id, db_path=None)` 显式 db 优先否则 `_paths.db_path()`；`run_smoke_backtest` 增 keyword-only `db_path=None`，非 `None` 时命令追加 `--db-path <path>` |
| M7 | `run_ptrade_strategy.py` `_VALUE_FLAGS` 缺 `--db-path` 致位置参数误判，`main()` 不解析该选项；`--compare` 传未定义 `config` 必 `NameError` | `_VALUE_FLAGS` 增 `--db-path`；`main()` 解析并按 `Path(...).expanduser().resolve()` 取库；`--compare` 改传 `engine.config` |

## 二、范围与白名单（仅本批 9 件）

- 新增：`docs/m3-w4-validation-design.md`、`tests/test_m3_w4_framework_base.py`。
- 修改：`quantstudio/backtest/run_ptrade_strategy.py`、`quantstudio/strategy_compiler/cli.py`、`quantstudio/strategy_compiler/orchestrator.py`、`quantstudio/strategy_compiler/validators/run_smoke_backtest.py`、`quantstudio/strategy_compiler/validators/validate_local_strategy.py`、`skills/quantstudio-strategy-compiler/scripts/run_optimization_study.py`、`skills/quantstudio-strategy-compiler/scripts/run_robustness_suite.py`。
- 明确不改：`_write_run_card` 保持 `write_text`；`run_card.profile_id` 固定 `daily-bar-v1` 残余（W4-BASE-R1）；`run_smoke_backtest` 独立 CLI 未解析 `--db-path`（W4-BASE-R2）；导出根、三端回测参数、报告 schema 1.0/1.1、legacy/inventory、具体策略、`ptrade/**`、Rust、`26-SDD`、交易仓/生产/服务/主仓/权威三件/MEMORY。

## 三、改前五行影响面（总规第 24 条，实施前复核）

1. **CLI 入口**：`qs-compile import --target qmt/dual` → `cmd_import`/`orchestrate_source`；R5.4/R5.5/`validate_local_strategy`；极端边界含 QMT `PARTIAL`→0 与 `dual` 不变、`FAILED`/`BLOCKED` 非 0、异常 2/5、缺文件/非法 spec、`--no-smoke`、R5.4 无启用合约、WF 跳过/样本不足、配置语义非法/非有限费用、缺/空/非法/不存在 `backtest_db_path`。
2. **PyQt/Web 壳与三端一致性**：本批不改壳；共享内核 `orchestrate_source`/`run_smoke_backtest`/`run_ptrade_strategy` 被 CLI、PyQt 导出/`BacktestWorker`、Web 转换/子进程调用；以同一合成 fixture 经 CLI 子进程、`orchestrate_source`（PyQt 共用内核）、Web 转换 child 验证关键产物 SHA-256 三端 3/3 一致；极端边界含 cwd 不同、空格/中文/长路径、W4 仅 CLI 豁免、不以静态矩阵冒实机。
3. **共用内核与数据契约**：`run_backtest(db_path=...)`、`EngineConfig`/`BacktestEngine.config`、`inspect_capabilities.inspect(db_path, profile, id)`；公共签名/默认兼容；报告 schema 1.0/1.1 不动；策略/Rust/数据内容零改；极端边界含无交易/空 nav、零成交、非有限值、缺日/重复键、DB 被锁/不存在、路径越界/默认库回落、配置缺失 fail-open。
4. **证据、报告与台账**：读/写 `run_card.json`、`capability_report.json`、`smoke_result.command`、`robustness_report_iter*.json`（1.0）、`optimization_study_report.json`（1.1）、`workspace_state.json`（R5.5 既有台账）；`db_path_source`/`db_path_used` 只写 stdout/stderr，不写报告 schema 新键；极端边界含 `additionalProperties:false` 被误加键、告警缺失/重复、失败原件保留不覆盖刷绿。
5. **证据封包/跨仓与同步门**：仅写隔离树 9 件与 `D:\m3b3ev\stage1b-v21-impl-pack\`；不写主仓/交易仓/生产/权威三件/MEMORY；真实 W4 样本、独立 inode 切片 DB、S54、交易仓同步与推送均另批/未启动；极端边界含双远端不同 SHA、脏树交集、未授权项标未启动。

## 四、总规第 23 条三件套映射

1. **真实脱敏异常样本固化**：本轮用 `tmp_path` 合成 workspace/fixture（hash 绑定 `config.csv`/`daily_stats.csv`/`trades.csv`、`backtest_db_path` 缺省/非空/非法、非默认费用、`0.4.0-next_open_basket`、`next_open`），不打开真实 DuckDB、不触网络/服务/QMT/实盘；真实 W4 样本/切片 DB 另批窗口，不得以 fixture 冒称真实样本。
2. **跨模块/跨阶段不变量断言（I1–I6）**：全部固化在 `tests/test_m3_w4_framework_base.py`：
   - I1 `evidence.backtest_db_path`（含/缺/非法）→ R5.4 inner/outer 与 R5.5 fold 的 `run_backtest` kwargs/默认/告警；
   - I2 `_VALUE_FLAGS`/`--db-path` → `run_ptrade_strategy.main` 位置参数/`db`/`run_backtest`；
   - I3 `orchestrate_source` → capability `requested_profile`/db → smoke `profile_id`/`--db-path`；
   - I4 `run_smoke_backtest` 子进程命令 → 条件追加 `--db-path`；
   - I5 QMT `PARTIAL`/PASS/`dual`/`FAILED`/`BLOCKED`/异常退出码矩阵；
   - I6 策略目录/`ptrade/**`/Rust/未批路径零改哨兵与两份报告 schema 版本/哈希不变。
3. **核心脚本受管清单**：涉及的 `quantstudio/`、`skills/`、`tests/` 均为既有跨仓共享层，受 `config/three_end_parity_inventory.json`、`check-drift` 共享路径与 `.githooks/pre-commit`/`.githooks/pre-push` 管理；不新增写库/同步/排程/撮合脚本或受管清单豁免。

## 五、验收与红绿顺序

- 冻结 `C3`（业务代码未改）先跑新增 `tests/test_m3_w4_framework_base.py`，期望 **7/7 失败**，逐项确认是 M1–M7 业务根因（非导入/环境失败），保留全部失败日志；随后仅改白名单 7 个业务文件，期望 **7/7 通过**；≥7 项单点变异（每项 1 个）检出率 100%；`tests/test_r55_fold_config_parity.py`、`robustness_selftest.py --all`、`optimization_selftest.py --all` 全绿；报告 schema 文件 SHA-256 零变化、版本 `1.0`/`1.1` 保持。
- 三条验收按 §4.4 编号 1/2/3：① 缺陷覆盖与保护零退化；② 共享入口一致性与 DB 边界（含三端合成关键产物 3/3 一致、单端注入 ≥3 检出 3/3）；③ 隔离回归与交付门禁（真实 W4/独立 inode 切片 DB/S54/交易仓同步另批，未获批标未启动）。
- 测试全程 `PYTHONDONTWRITEBYTECODE=1`、`python -B`、`pytest -p no:cacheprovider`、隔离 `QUANTSTUDIO_DATA_ROOT`/导出开关置 0；不生成 `__pycache__`/`.pyc`/`.pytest_cache`；新树 `staged=0`。

## 六、回退与停点

- 规范未获批不实施；实时双端漂移即停；隔离树出现他线交集即停；失败原件保留、不重跑刷绿、不调阈值；同一判据连续 2 轮不达标按 `spec §3.4`/`§9` 升级。
- 回退：仅冻结候选/证据，不删原件；按 `C3` 基线逐文件回退；本批不提交、不推送、不合并、不同步交易仓。

## 七、知识反哺与局限

- 知识反哺：[无命中] `knowledge/**`（检索 `W4`/`run_optimization_study`/`run_robustness_suite`/`backtest_db_path`/`validate_local_strategy`/`orchestrate_source` 仅命中 QMT 平台文档 base64 噪声，无相关条目），2026-12-27。本轮不改长期记忆。
- 局限：仅合成 fixture 红绿与核心单测；未运行真实 W4 样本、独立 inode 切片 DB、S54 双层回归、服务/生产/交易仓/推送同步；未执行真实 PyQt 窗口/Web 实机交互（只以共享内核与合成 child/子进程对照）；不自审、不宣称验收放行。
