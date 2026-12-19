# `RFP-M2-003`（`M2-S2` / `OI-07` / `T2`）：CLI / PyQt / Web 三端一致性对照清单、静态抽取机检与行为级 Parity 测试技术方案

| 属性 | 值 |
|---|---|
| 文档版本 | `v1.2`（响应 Step ③ 审核 `C1`、`C2` 与观察项，与隔离树实现逐项对齐） |
| 提案编号 | `RFP-M2-003`（对应结构性任务 `M2-S2` / 台账 `OI-07` / 移交任务 `T2`） |
| 流程阶段 | **Step ③ 实现已过审，进入 Step ④ 验收（`v1.2` 同步实物，待 Step ④ 送审与 Step ⑤ 合并）** |
| 上位基线 | `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\spec.md` `v1.0 ACTIVE`（`§2.2`、`§5.2`、`§6.1`、`§6.2`、`§8 M2`）与 `T2-THREE-END-PARITY-FRAMEWORK-AND-RESERVATIONS-20261209.md` |
| 主仓基点 | `6aef5713687e376413455138204cf37ead7cb3a3`（`RFP-M2-002` Step ⑤ 本地合入后 `main`） |
| 归属与修订日期 | 节点 24（Web 页面和三端一致专属会话） / `2026-12-15`（北京时间） |

> **铁律 20 保温态强制声明（必须保留）**：本方案及后续 `M2-S2` 交付所称「三端（C/P/W）」，**仅指 Python 侧的 CLI / PyQt GUI / Web 后端与前端页面**，不含 Python↔Rust 语义对齐或任何 `.rs` 文件改动。项目铁律 20 当前处于保温状态（仅部分落地），**`M2-S2` 不承担铁律 20 落地义务，任何后续报告亦严禁宣称已满足铁律 20**。

---

## 修订记录（`v1.0 → v1.1 → v1.2`）

| 审核项 | 问题摘要 | 闭合落点 |
|---|---|---|
| `G1`（`v1.1`） | `§6.1` 映射漏 `web/services/*.py`（14）、`web/jobs/*_child.py`、`gui/db_helper.py`、`W3` 行（`quantstudio-daemon` / `task_tab` / `db_helper`）、豁免 `skills/quantstudio-strategy-compiler` | 见 `§2.1` 全量入口清点表、`§2.2` 对齐 `spec §6.1` 域映射表与豁免项、`§3.1` 清单 Schema 与机检 `检查 1` |
| `G2`（`v1.1`） | `§6.2` 要求每个共享能力域 `>= 3` 条行为测试，原稿仅写「`>= 4` 组场景」；`W1`/`W5` 转换端只走机检却未在 `known_gaps` 登记豁免与补测触发条件 | 见 `§3.2` 逐域 `>= 3` 行为测试数量表（4 域合计 `14` 条，每域 `>= 3`）及 `known_gaps` `W1_CONVERT_BEHAVIOR_EXEMPT` / `W5_CONVERT_BEHAVIOR_EXEMPT` 登记与触发条件 |
| `G3` + 细则 ①–③（`v1.1`） | 细则未定 CI 默认与 `config/` 跨仓同步口径；不做清单漏「不代写 `W3`」「不改交易仓」 | 见 `§4.1` 明确不做清单补齐两条红线，以及 `§4.3` 已固化细则裁定 ①–③（`config/` 进 Step ⑤ 铁律 14 同步门；CI 与验收默认 `--source worktree`） |
| Step ③ 遗留勘误 + `C1`/`C2`/观察项（`v1.2`） | ① `default_policy()` 归属勘误至 `ptrade_deploy.runner:107`；② `C1`：实物清单拆分 `delivery_verify_and_bundle` 与 `kline_export_and_ops`、具体键名（`cli_scripts`/`cli_subcommands`/`cli_modules`/`pyqt_tabs`/`gui_helpers`/`web_api_modules`/`web_routes`/`web_service_modules`/`web_job_modules`/`webapp_pages` 等）及 4 条 `scope_exemptions`；③ `C2`：`behavior_parity_targets.domains` 须非空且强制校验必需 4 域 `>= 3`；④ `--source head` 入库后 `HEAD` 优先读清单 | 已逐项同步至 `§2.2`（7 域 + 4 豁免）、`§3.1`（清单精确字段、`C2` 断言与 `inventory_source` 优先规则）与 `scripts/check_three_end_parity_inventory.py` |

---

## 一、铁律 18 纯增益判型与铁律 21/22 知识反哺检索留痕（`R1`）

### 1.1 铁律 18 判型声明

- 本提案属于**纯新增三端盘点清单元数据、只读静态抽取机检脚本与防同源行为级 Parity 测试**：
  - 零修改生产业务内核与三端壳层源码（不改 `quantstudio/strategy_compiler/`、`quantstudio/ptrade_deploy/`、`quantstudio/delivery/`、`quantstudio/pipeline/`、`quantstudio/gui/`、`quantstudio/web/` 或 `webapp/`）；
  - 不涉及性能优化，不修改或放宽任何安全门（`PathPolicy`、`ConfirmLevel`、`job_contract.ERROR_MAP`、`lock_scope`、`handoff_manifest`）；
  - 不修改任何具体策略源码，不修改 `pyproject.toml`（`OI-08` 与 `D-04` 仅做只读建账登记，不越权改动），不修改 `v1.0` 冻结目录与 Rust 代码，不改动 `QuantStudio-trading`（Step ①–④）。

### 1.2 知识反哺检索留痕（`R1`）

- 检索范围：结构化条目库 `QuantStudio/knowledge/{contracts,db,iron-rules,ops,platform,playbooks,probes,ptrade-deploy,qmt}`、交接基线 `T2-THREE-END-PARITY-FRAMEWORK-AND-RESERVATIONS-20261209.md`、`spec.md v1.0 ACTIVE` 与通用库 `knowleage_base/11-方法论与工程体系/MOC-方法论与工程体系.md`（检索日期：`2026-12-15`）。

```text
知识反哺：[命中] OPS-2026-0003（ops/D5/OPS-2026-0003.md，2026-12-15）
知识反哺：[命中] PD-2026-0007（ptrade-deploy/D2/PD-2026-0007.md，2026-12-15）
知识反哺：[命中] HANDOVER R1-2 与 R1-3 口径边界（T2-THREE-END-PARITY-FRAMEWORK-AND-RESERVATIONS-20261209.md，2026-12-15）
知识反哺：[命中] 比较器优先与门禁前移规范（knowleage_base/11-方法论与工程体系/MOC-方法论与工程体系.md，2026-12-15）
```

- **被采纳要点（依据 / 参考）**：
  1. **覆盖范围核对与反占位机制**（`OPS-2026-0003`）：机检报 `PASS` 绝不能仅查“已登记项字段非空”，必须同时输出「源码全量入口数、已建账数、豁免数、**剩余未覆盖数 == 0**」以及反占位扫描（严禁 `待补充`/`TBD`/`TODO` 占位骗过机检）。
  2. **三路行为级与确定性对等范式**（`PD-2026-0007`、`spec §6.2`、`test_three_end_policy_contract.py`）：预期规格（参数、枚举值、错误码、产物哈希）必须在测试内独立构造，严禁从被测三端壳层导入同一对象作自我比较（「防同源硬约束」）。
  3. **同名异义与非数量映射防线**（`T2` 框架稿 `§1.2 R1-2 / R1-3`）：严禁将 Web `/export`（`ExportPage.vue` + `api/exports.py`，K 线数据导出）误映射为 `qs-deliver export`（交付包导出）；严禁将 Web `/delivery`（`DeliveryPage.vue` + `api/delivery.py` 只读 `verify-only` 操作面，见 `delivery.py:1-9`）误映射为 `qs-deliver export` 或 `import`；严禁按页签/路由文件数量机械要求 1:1 相等。

---

## 二、主仓三端实测盘点、域映射对齐与碰撞保护边界（基于 `6aef5713`）

### 2.1 实测三端入口全量清点（AST / 目录枚举 / `HEAD` 对照实测）

| 端别与层级 | 实测入口来源文件与对象 | 实测数量与精确清单 | 特殊边界与建账口径 |
|---|---|---|---|
| **CLI `[project.scripts]`** | `pyproject.toml`（`HEAD:57-61` / 工作树 `:60-64`） | `4` 个已声明脚本：`quantstudio-daemon`（`quantstudio.pipeline.daemon:main`）、`quantstudio-run`（`quantstudio.engine.cli:main`）、`qs-compile`（`quantstudio.strategy_compiler.cli:main`）、`qs-deliver`（`quantstudio.delivery.cli:main`） | `quantstudio-daemon` 归口 `W3` 只读状态契约面；`quantstudio-run` 为 `V10`/`D-04` 失效幽灵入口（`quantstudio/engine` 不存在，只建账不改 `pyproject.toml`） |
| **CLI 子命令与模块** | `quantstudio/strategy_compiler/cli.py` + `quantstudio/delivery/cli.py` + `quantstudio/ptrade_deploy/resolve_cli.py` | `qs-compile` `3` 子命令（`deploy`/`import`/`package`）；`qs-deliver` `9` 子命令（`cutover-diag`/`cutover-rehost`/`export`/`import`/`recover`/`set`/`status`/`unlock`/`verify`）；`resolve_cli.py` 模块入口 | `resolve_cli.py` 登记 `OI-08`（未注册 `[project.scripts]`，本批不改 `pyproject.toml`） |
| **CLI 专属豁免技能** | `skills/quantstudio-strategy-compiler/` | `SKILL.md` + `agents/`、`references/`、`schemas/`、`scripts/`、`templates/` | 对应 `spec §6.1` 豁免行（`W4` 仅 CLI），在 SSOT 显式登记豁免原因，不强求 PyQt/Web 对齐 |
| **PyQt GUI 页签与助手** | `quantstudio/gui/tabs/*.py` + `quantstudio/gui/db_helper.py` | `12` 个功能页签（排除 `__init__.py`）：`backtest_tab.py`、`browser_tab.py`、`config_editor_tab.py`、`delivery_tab.py`、`deploy_tab.py`、`export_tab.py`、`ptrade_export_tab.py`、`qmt_export_tab.py`、`quality_tab.py`、`quarantine_tab.py`、`source_tab.py`、`task_tab.py`；外加 `quantstudio/gui/db_helper.py`（`31,230 B`） | `ptrade_export_tab.py` 与 `qmt_export_tab.py` 在主仓工作树为 **` M` 表 6.1 保护态**（`M2-S2` 严禁修改）；`task_tab.py` + `db_helper.py` 协同承担 `W3` 只读观测 |
| **Web API 路由层** | `quantstudio/web/app.py:167-181` + `quantstudio/web/api/*.py` | `15` 个路由模块（排除 `__init__.py`）：`backtest.py`、`browser.py`、`config_edit.py`、`convert.py`、`daemon.py`、`delivery.py`、`deploy.py`、`exports.py`、`health.py`、`logs.py`、`ptrade_convert.py`、`ptrade_deploy.py`、`quality.py`、`quarantine.py`、`tasks.py` | 路由模块内 `@router.get` / `post` / `put` / `delete` 均须纳管；`/api/*` 统一经 `X-Web-Token` 或 ticket 鉴权（`app.py:150-158`） |
| **Web 服务编排层** | `quantstudio/web/services/*.py` | 共 `14` 个文件 = **`13` 个服务模块**（`backtest_svc.py`、`browser_svc.py`、`daemon_svc.py`、`delivery_svc.py`、`export_svc.py`、`ptrade_convert_svc.py`、`ptrade_deploy_svc.py`、`qmt_common.py`、`qmt_svc.py`、`quality_checks.py`、`quarantine_svc.py`、`quarantine_write_svc.py`、`tasks_svc.py`）+ `__init__.py` | 必须全部纳入清单 `web_service_modules` 与机检双向零差集抽取；`daemon_svc.py` 为 `W3` Web 只读接口桥接点 |
| **Web 子进程执行核** | `quantstudio/web/jobs/*_child.py`（目录共 `11` 文件） | **`9` 个 `*_child.py` 执行核**：`audit_child.py`、`backtest_child.py`、`checks_child.py`、`delivery_child.py`、`export_child.py`、`ptrade_convert_child.py`、`ptrade_deploy_child.py`、`qmt_convert_child.py`、`qmt_deploy_child.py`（另含 `verify.py` 通用作业校验辅助与 `__init__.py`） | 必须全部纳入清单 `web_job_modules` 与安全门接线检查（如 `ptrade_deploy_child.py` 接入 `runner.default_policy()`） |
| **Web 前端页面** | `webapp/src/pages/*.vue`（含辅助脚本） | `13` 个页面：`AgentPage.vue`、`BacktestPage.vue`、`BrowserPage.vue`、`ConfigPage.vue`、`ConvertPage.vue`、`DeliveryPage.vue`、`DeployPage.vue`、`ExportPage.vue`、`KlinePage.vue`、`QualityPage.vue`、`QuarantinePage.vue`、`ResultPage.vue`、`TasksPage.vue`（另附辅助模块 `pages/delivery/verdict.ts`、`pages/deployFollow.ts`） | `AgentPage.vue` 与 `webapp/src/components/AgentDrawer.vue` 按「智能体模块除外」逐项豁免建账；`ResultPage.vue` / `KlinePage.vue` 属 B 档纯展示 |

### 2.2 与 `spec §6.1` 全量对齐的功能域（`7` 域）与豁免（`4` 条）映射总览

| 域 ID / 分类 | 级别 | CLI 入口 | PyQt GUI 入口 | Web 后端（`api` / `services` / `jobs`）与前端页 | 状态与本批建账边界 |
|---|---|---|---|---|---|
| `w1_qmt_convert_deploy`（`W1`） | `A` | `qs-compile`（`package`/`import`/`deploy`） | `qmt_export_tab.py` | `api/{convert,deploy}.py`（9 路由）+ `services/{qmt_svc,qmt_common}.py` + `jobs/{qmt_convert_child,qmt_deploy_child}.py` + `{ConvertPage,DeployPage}.vue` | 静态全覆盖；行为测试依 `W1_CONVERT_BEHAVIOR_EXEMPT` 豁免登记（保护态） |
| `w5_ptrade_convert`（`W5`） | `A` | `qs-compile`（`package`/`import`） | `ptrade_export_tab.py` | `api/ptrade_convert.py`（4 路由）+ `services/ptrade_convert_svc.py` + `jobs/ptrade_convert_child.py` + `ConvertPage.vue` | 静态全覆盖；行为测试依 `W5_CONVERT_BEHAVIOR_EXEMPT` 豁免登记（保护态） |
| `w2_ptrade_deploy`（`W2`） | `A` | `qs-compile`（`deploy`）、`quantstudio/ptrade_deploy/resolve_cli.py` | `deploy_tab.py` | `api/ptrade_deploy.py`（5 路由）+ `services/ptrade_deploy_svc.py` + `jobs/ptrade_deploy_child.py` + `DeployPage.vue` | 本批核心行为 Parity 域（`deploy_and_handoff` 4 条 + `manual_resolve` 3 条）；登记 `OI-03`/`OI-08` |
| `delivery_verify_and_bundle`（交付与只读校验） | `A` | `qs-deliver`（9 子命令：`cutover-diag`/`cutover-rehost`/`export`/`import`/`recover`/`set`/`status`/`unlock`/`verify`） | `delivery_tab.py` | `api/delivery.py`（6 路由）+ `services/delivery_svc.py` + `jobs/delivery_child.py` + `DeliveryPage.vue` | `delivery_verify` 本批实跑 3 条行为测试（严守 `verify-only` 与 `R1-2`）；登记 `OI-04`/`OI-11`/`OI-24` |
| `kline_export_and_ops`（本地回测/K线导出/运维） | `B` | — | `backtest_tab.py`、`browser_tab.py`、`config_editor_tab.py`、`export_tab.py`、`quality_tab.py`、`quarantine_tab.py`、`source_tab.py` | `api/{backtest,browser,config_edit,exports,health,logs,quality,quarantine}.py`（29 路由）+ 对应 `services/*.py`（6）+ `jobs/{audit,backtest,checks,export}_child.py`（4）+ `{Backtest,Browser,Config,Export,Kline,Quality,Quarantine,Result}Page.vue`（8） | 建账不补端；显式标注 Web `/export` 为 K 线数据导出，严防误映射 `qs-deliver export`（`R1-2`） |
| `w3_watermark_and_tasks`（`W3` 水位/任务观测） | `B`（只读契约面） | `quantstudio-daemon`（只读状态） | `task_tab.py`、`db_helper.py` | `api/{daemon,tasks}.py`（9 路由）+ `services/{daemon_svc,tasks_svc}.py` + `TasksPage.vue` | 仅按 `spec §5.2` 只读对齐入账；**严禁代写 `W3` 逻辑**；联验归口卡 08 |
| `ghost_v10_entry`（失效/幽灵入口） | `C`（缺陷建账） | `quantstudio-run`（`pyproject.toml:62` → `quantstudio.engine.cli:main`） | — | — | `quantstudio/engine` 不存在，按 `V10` / `D-04` 建账标注，本批不改 `pyproject.toml` |
| `scope_exemptions`（`4` 条显式豁免） | `豁免` | `W4_CLI_ONLY_SKILL`：`skills/quantstudio-strategy-compiler` | 各端智能体面板（无独立 PyQt 页签） | `AGENT_WEB_PAGE`：`AgentPage.vue`；`AGENT_WEB_DRAWER`：`AgentDrawer.vue`；`AGENT_QUANT_TRADING`：`agent-quant/**`（`repo: "QuantStudio-trading"`） | 按项目范围（`W4` 与智能体模块除外）逐项带非空理由豁免并入机检白名单 |

### 2.3 表 6.1 保护文件零触碰约束

- `quantstudio/gui/tabs/ptrade_export_tab.py`（` M`）、`quantstudio/gui/tabs/qmt_export_tab.py`（` M`）、`pyproject.toml`（` M`）、`quantstudio/strategy_compiler/orchestrator.py`（` M`）、`quantstudio/backtest/backtest_engine.py`（` M`）、`quantstudio/backtest/run_ptrade_strategy.py`（` M`）在本提案 Step ①–④ **全程零写入、零格式化、零暂存**。
- 新建的清单、机检脚本与测试文件均独立落位，**在主仓 `git status` 中 0 碰撞**。

---

## 三、核心交付设计

### 3.1 交付 1：结构化三端对照清单 SSOT + 静态抽取机检脚本

1. **结构化清单 SSOT**：`config/three_end_parity_inventory.json`（含结构自检规则，随代码与测试一起进库）：
   - **`meta`**：`spec_ref`（`spec §6.1 / §6.2 v1.0`）、`design_doc`、`base_commit`、`proposal_id`、`task_id`、`iron_rule_20_disclaimer`、`tier_definitions`（A 档强一致 / B 档建账不补 / C 档建账豁免）；
   - **`domains`**（7 域）：每条记录 `domain_id`、`title`、`tier`（`A`/`B`/`C`）、`kernel_anchors`、`cli_scripts`、`cli_subcommands`、`cli_modules`、`pyqt_tabs`、`gui_helpers`、`web_api_modules`、`web_routes`、`web_service_modules`、`web_job_modules`、`webapp_pages`、`shared_enums_and_params`、`security_gates`、`behavior_test_refs`、`known_gaps`；
   - **`scope_exemptions`**（4 条，均含 `id`、`category`、`path`、`repo` 与非空 `reason`）：
     - `AGENT_WEB_PAGE`：`webapp/src/pages/AgentPage.vue`（`agent_module`、`QuantStudio`）；
     - `AGENT_WEB_DRAWER`：`webapp/src/components/AgentDrawer.vue`（`agent_module`、`QuantStudio`）；
     - `AGENT_QUANT_TRADING`：`agent-quant/**`（`agent_module`、`QuantStudio-trading`）；
     - `W4_CLI_ONLY_SKILL`：`skills/quantstudio-strategy-compiler`（`cli_only_skill`、`QuantStudio`，依 `spec §6.1` L289 豁免）；
   - **`known_gaps`**：包含 `W1_CONVERT_BEHAVIOR_EXEMPT`、`W5_CONVERT_BEHAVIOR_EXEMPT`、`OI-08`、`D-04`、`R1-2`、`OI-03`、`OI-04`、`OI-11`、`OI-24`；
   - **`behavior_parity_targets`**：显式登记 `test_file`、`min_per_domain`（`>= 3`）及 `domains`（必需 4 域 `deploy_and_handoff` / `manual_resolve` / `delivery_verify` / `shared_gates_and_inventory_guard`）；
   - **`shared_contract_registries`**：记录三端共享的关键枚举与安全门单一事实源，包括：
     - `ptrade_deploy.config.PROFILES`（`("daily_eod_1450", "daily_open_0931", "minute_keep")`）
     - `ptrade_deploy.handoff_manifest.ALLOWED_VERDICTS` / `BLOCKED_VERDICTS` / `ALLOWED_DB_FALLBACK_REASONS`
     - `core.path_policy.PathMode` / `web_policy()` / `operator_policy()`；`ptrade_deploy.runner.default_policy()`（`runner.py:107`，三端生产壳统一从 `runner` 导入）
     - `core.confirm.ConfirmLevel`（`L1`/`L2`/`L3`）
     - `core.job_contract.JobState` / `ReportStatus` / `ERROR_MAP_KEYS`（HTTP / CLI exit / GUI label）
     - `strategy_compiler.design_metadata.VALID_PROFILES` / `render._PROFILE_TEMPLATE_MAP_KEYS`

2. **静态抽取机检脚本**：`scripts/check_three_end_parity_inventory.py`（纯 Python 标准库 `ast` + `tomllib` 只读静态解析，支持 `--source {worktree,head}`、`--inventory`、`--json`、`--strict`，**本地验收与 CI 默认 `--source worktree`**，退出码 `0` 仅当全部检查 `PASS`；未显式传 `--inventory` 且 `--source head` 时，若清单已入库则优先从 `HEAD` 读取，尚未入库时回落工作树并在输出 JSON 标注 `inventory_source`）：
   - **检查 1（全量入口双向零差集）**：
     - CLI：解析 `pyproject.toml` `[project.scripts]` 全部 4 个入口（校验 `quantstudio-daemon` 归属 `w3_watermark_and_tasks`、`quantstudio-run` 记入 `known_gaps` `D-04`），抽取 `strategy_compiler/cli.py`（`3` 子命令）与 `delivery/cli.py`（`9` 子命令）全部 `add_parser` 名 + `resolve_cli.py` + `skills/quantstudio-strategy-compiler`（归 `scope_exemptions`）；
     - PyQt：枚举 `quantstudio/gui/tabs/*.py`（12 页签，不含 `__init__.py`）+ `quantstudio/gui/db_helper.py`；
     - Web：枚举 `quantstudio/web/app.py` 注册的 `api/*.py`（15 模块及全部 62 条 `@router.get/post/put/delete` 路由）、`quantstudio/web/services/*.py`（14 文件中 13 个服务模块，不含 `__init__.py`）、`quantstudio/web/jobs/*_child.py`（9 个子进程核）与 `webapp/src/pages/*.vue`（13 页面）+ `AgentDrawer.vue`；
     - 计算对称差集：**`源码抽取 − 清单覆盖 == ∅` 且 `清单声明 − 源码实际存在 == ∅`**（允许为交易线 `agent-quant/**` 标记 `repo: "QuantStudio-trading"` 作跨境豁免登记而不判主仓缺失）；
   - **检查 2（参数/枚举一致性）**：只读抽取 `shared_contract_registries` 枚举常量与错误码键集合，校验清单声明与 Web/CLI/PyQt 消费入口字面量集合无漂移、无遗漏；
   - **检查 3（安全门接线检查）**：核验三端 A 档受管入口均接入对应安全门——CLI `deploy` / PyQt `deploy_tab` / Web `ptrade_deploy_child` 均接入 `runner.default_policy()`；Web `api/ptrade_deploy.py` 写入端点调用 `_guard(..., confirm=True)` + `ack` 三键；`api/delivery.py` 严守 `verify-only`；`web/app.py` 挂载全部 15 个 `api/*.py` 并校验 `X-Web-Token`；
   - **检查 4（`OPS-2026-0003` 反占位与覆盖度强断言）**：输出 `total_discovered`、`covered_count`、`exempt_count`、`uncovered_count`（必须 `== 0`）；严禁清单中出现 `"待补充"`、`"TBD"`、`"TODO"`、`"FIXME"`、空豁免理由或空 `security_gates`（A 档禁止）；强制校验 `behavior_parity_targets.domains` 为非空字典且必需 4 域（`deploy_and_handoff`、`manual_resolve`、`delivery_verify`、`shared_gates_and_inventory_guard`）全部存在且每域 `>= 3`。

### 3.2 交付 2：防同源行为级 Parity 测试（对齐 `spec §6.2` 逐域 `>= 3` 条）与转换端豁免机制

> **防同源硬约束（`spec §6.2`）**：测试中全部预期值（`PROFILES`、错误码、L2/L3 确认项、`keep_versions` 白名单、预期 `_trade.py` SHA 口径）均在测试文件内按《`spec` / 契约规格》独立构造字面量，**严禁从被测模块导入同源常量用于断言自身**。同时仅通过 `tmp_path`、隔离环境变量与 `monkeypatch` 运行，不触发真实 DuckDB / daemon / Web 进程驻留。

#### 3.2.1 逐共享能力域行为级 Parity 测试数量表（`tests/test_m2_s2_three_end_behavior_parity.py`，4 域合计 `14` 条，每域均 `>= 3` 条）

| 能力域（`domain_id`） | 级别 | 拟实现用例数 | 与 `§6.2` 门槛比较 | 覆盖端点（C/P/W）与独立断言内容 |
|---|---|---|---|---|
| `deploy_and_handoff`（`W2` PTrade 部署与交接安全门） | `A` | **`4`** 条 | `4 >= 3`（达标） | ① 合法第一跳产物 + `.gen.json` + `.handoff.json` 经 CLI `deploy`、PyQt `deploy_tab` 内核、Web `ptrade_deploy_child` 执行，产出 `_trade.py`/`report.md`/`runbook.md` **SHA-256 逐位一致**且传入规格 `PathPolicy`；② 越界 `source` 路径三端一致阻断；③ 非法 `keep_versions`（`0` / `bool` / `float`）三端一致阻断；④ 交接 manifest `alignment_verdict="UNKNOWN"`/`"FAIL"` 三端一致阻断 |
| `manual_resolve`（`W2` 人工检查解除） | `A` | **`3`** 条 | `3 >= 3`（达标） | ① 独立构造合法 `job.json` + `before_snapshot_sha256` + `confirm=True` + 非空 `basis`，对比 CLI `resolve_cli`、PyQt `deploy_tab` 解除核与 Web `POST /api/deploys/ptrade/{job_id}/resolve` 结果态一致；② `before_snapshot_sha256` 错配三端一致返 `CONFLICT`（HTTP 409/非 0/冲突态）；③ `confirm=False` 或 `basis=""` 三端一致拒绝（`X_CONFIRM_REQUIRED` 403 / `VALIDATION` 422） |
| `delivery_verify`（交付包只读校验，防 `R1-2`） | `A` | **`3`** 条 | `3 >= 3`（达标） | ① `tmp_path` 沙盒最小合法交付包经 CLI `qs-deliver verify`、PyQt `delivery_tab` 校验核与 Web `delivery.py`/`DeliveryService` 均返 `PASS`；② 篡改交付包文件哈希后三端均识别完整性失败；③ 显式断言 Web `/delivery` 严守 `verify-only`（无写入/导出目录创建，且不与 `/export` K 线导出混淆） |
| `shared_gates_and_inventory_guard`（共享安全门与机检自证） | `A` 公共契约 | **`4`** 条 | `4 >= 3`（达标） | ① 独立规格矩阵验证 `core.job_contract.ERROR_MAP`（HTTP / CLI exit / GUI label）映射无越界；② `core.confirm.require_web` vs `require_cli` 在缺 `X-Confirm` 与 `L1`/`L2`/`L3` 缺失时一致阻断；③ 机检脚本 `--source worktree --strict` 对真实仓库返回 `exit == 0`、`uncovered_count == 0`；④ 故意删去清单入口或写入 `"TBD"` 的副本清单运行机检 **反证必红（`exit != 0`）** |

> 注：`W3` 水位观测域（`w3_watermark_and_tasks`）跨端只读消费接口联验归口卡 08，本批仅在清单与机检中建账对齐 `spec §5.2`，**不代写 `W3` 代码或越权测试**。

#### 3.2.2 `W1` / `W5` 转换端行为级 Parity 豁免与补测触发条件（必须写入清单 `known_gaps`）

| `known_gaps` 条目 ID | 覆盖模块范围 | 当前覆盖口径 | 豁免理由 | `owner` | 补测触发条件（任一命中即强制补 `>= 3` 条行为 Parity 测试） |
|---|---|---|---|---|---|
| `W1_CONVERT_BEHAVIOR_EXEMPT` | `qmt_export_tab.py`、`services/qmt_svc.py`、`jobs/qmt_convert_child.py`、`jobs/qmt_deploy_child.py`、`qs-compile ... --target qmt` | 静态机检全量双向覆盖 + 公共契约只读断言；**本批豁免行为级三端实跑** | `qmt_export_tab.py` 在主仓工作树处于表 6.1 ` M` 保护态（本批禁改/禁拆），且 `W1` 转换业务逻辑收敛归属 `M3` | 节点 24 | ① 表 6.1 对 `qmt_export_tab.py` 的 ` M` 保护解除并合入 `main` 清脏，**或** ② 启动 `M3` 阶段 `W1` 收敛提案（须先补齐 `>= 3` 条 C/P/W 行为 Parity 测试后方可通过验收） |
| `W5_CONVERT_BEHAVIOR_EXEMPT` | `ptrade_export_tab.py`、`services/ptrade_convert_svc.py`、`jobs/ptrade_convert_child.py`、`qs-compile ... --target dual` | 静态机检全量双向覆盖 + 公共契约只读断言；**本批豁免行为级三端实跑** | `ptrade_export_tab.py` 在主仓工作树处于表 6.1 ` M` 保护态（本批禁改/禁拆），且 `W5` 转换业务逻辑收敛归属 `M3` | 节点 24 | ① 表 6.1 对 `ptrade_export_tab.py` 的 ` M` 保护解除并合入 `main` 清脏，**或** ② 启动 `M3` 阶段 `W5` 收敛提案（须先补齐 `>= 3` 条 C/P/W 行为 Parity 测试后方可通过验收） |

---

## 四、明确不做清单、验收门与已固化的三项细则裁定

### 4.1 明确不做清单（硬红线）

- **不代写 `W3`**：不代写或修改任何 `W3` 水位线采集、QFQ 重锚、DuckDB 写入锁、`quantstudio/pipeline/**` 或 `quantstudio/delivery/stats.py` 业务逻辑；
- **不改交易仓（Step ①–④）**：在 Step ①–④ 阶段严禁修改、合并或提交 `QuantStudio-trading` 内任何文件（跨仓同步仅在 Step ⑤ 用户批准合入 `main` 后按铁律 14 执行）；
- **不修复或补齐 B/C 档缺失端**（不为 Web 补开发 `qs-deliver export` / `import`，仅在 `known_gaps` 如实建账）；
- **不改 `pyproject.toml`（不提前注册 `OI-08` `qs-resolve` 或处置 `D-04` `quantstudio-run`）**；
- **不碰表 6.1 ` M` 保护文件**（`ptrade_export_tab.py`、`qmt_export_tab.py`、`orchestrator.py`、`backtest_engine.py`、`run_ptrade_strategy.py`）、`deliver.py`、策略源码、`v1.0` 冻结目录与任何 `.rs` 文件；
- **不将本方案或后续 `M2-S2` 报告写成已满足铁律 20**。

### 4.2 Step ③/④ 硬验收门与回退方案

1. **反证必红 + 修后全绿**：机检脚本在故意篡改清单/删入口/加占位时退出非 `0`；真实清单下双向差集 `== 0`、`uncovered_count == 0`；`tests/test_m2_s2_three_end_behavior_parity.py` 4 域 `14` 条用例全部 `PASSED`。
2. **既有套件与双层 `E_iso` 回归**：隔离 LF 树（基点 `6aef5713`）跑通全部 parity 测试 + `S54` 核心子集 + 全量双层回归 `Fail(L2) \ Fail(L1) == ∅`（若 `46722b6b` 基线既有 `test_delivery_stats.py` 单条依赖脏配置项仍在，按双层差集如实归因单列，绝不刷绿）。
3. **回退方案**：在基于最新 `main`（`6aef5713`）的干净 LF 隔离分支实施，全部为新增文件（清单 + 机检脚本 + 行为测试 + 方案与证据文档），零改动既有生产源码，可随时整批回退。

### 4.3 Step ② 审核已裁定细则（已固化，供 Step ③/⑤ 直接执行）

1. **细则 ①（SSOT 路径与 `config/` 跨仓同步口径）**：三端对照清单 SSOT 固定存放于 **`config/three_end_parity_inventory.json`**。鉴于 `QuantStudio-trading/trading-runtime/scripts/check-drift.ps1:103` 的 `$twoPaths` 已追踪 `config/` 目录，本提案在 Step ⑤ 经用户确认合并主仓 `main` 后**必须触发铁律 14 同步门**：随主仓同步合入 `QuantStudio-trading`、核验 `check-drift`（`pull=0`、`push` 两点 8 路径 `PASS`）并登记交易线 `docs/sync-ledger.md`；Step ①–④ 阶段严禁写入交易仓。
2. **细则 ②（`--source worktree|head` 与 CI 默认口径）**：`scripts/check_three_end_parity_inventory.py` 支持 `--source {worktree,head}` 双只读模式——**本地验收与 CI 默认值为 `--source worktree`**（实时捕获工作树入口变化），**`--source head` 仅作基线对照/回溯模式**；两模式均执行只读静态解析，绝不写入源文件。
3. **细则 ③（4 域行为实跑 + `W1`/`W5` 豁免与逐域 `>= 3` 数量表）**：按 `§3.2.1` 逐域数量表（4 域合计 `14` 条，每域 `4/3/3/4 >= 3`）执行行为级 Parity 测试，并按 `§3.2.2` 在清单 `known_gaps` 显式登记 `W1_CONVERT_BEHAVIOR_EXEMPT` 与 `W5_CONVERT_BEHAVIOR_EXEMPT` 的豁免理由、`owner` 及补测触发条件。

## 五、Step ⑤（批 A）合入与跨仓同步收口锚点

来源为交易仓固定提交 `1a7549f969a4221d14b20a4ecec11a97ed112911:docs/sync-ledger.md` 第 508–518 行。提交时间、双亲与变更量以 Git 提交记录为准。

**本地合入与回退锚点**

- 主仓于 `2026-12-16 01:27:00 +0800` 从 `6aef5713687e376413455138204cf37ead7cb3a3` 经 `merge --no-ff` 合入 `cf1ba2ea15cb7d893bf5152ee7554e2ca7facbad`，生成 `430bdea10c8c33dba899eab355d4682e4a5c7fa2`。变更量为 `16 files changed, 6275 insertions(+)`，包含 `4` 份核心文件和 `12` 份 Step ④ 证据文件。
- 主仓注解回退标签 `pre-rfp-m2-003-6aef5713` 的标签对象 `ad66ba881b69d80c5ad2e9203643162b23662ffd` 指向 `6aef5713687e376413455138204cf37ead7cb3a3`。
- 交易仓注解回退标签 `pre-rfp-m2-003-eb4fabf1` 的标签对象 `5747816eee3042faa18bbace3cee5b3df9cbbe1b` 指向 `eb4fabf16c9c3f2ed79fd156ddca81dd7c28089b`。
- 交易仓于 `2026-12-16 01:33:53 +0800` 同步合并为 `d015f90c7f8459e6ef1586f76ad80db6ef5af1cb`，双亲为 `eb4fabf16c9c3f2ed79fd156ddca81dd7c28089b` 和 `430bdea10c8c33dba899eab355d4682e4a5c7fa2`。合并零冲突，变更量为 `16 files changed, 6275 insertions(+)`。
- 交易仓于 `2026-12-16 01:35:11 +0800` 以单文件提交 `1a7549f969a4221d14b20a4ecec11a97ed112911` 登记 `docs/sync-ledger.md` 第 508–518 行。

**四份核心文件的纯 LF Git Blob SHA-256**

- `config/three_end_parity_inventory.json` 为 `100e9821360e8f20aa16f6b8e2b953063175932db60e5cd9fa45acb38e16dc6a`。
- `scripts/check_three_end_parity_inventory.py` 为 `06193d9790824cd19ca5e81ecc433aa4a2b28ffb679fa7b63e7cfac1d12dc756`。
- `tests/test_m2_s2_three_end_behavior_parity.py` 为 `3cc38a54bfb70cbde361c1c6813e1c2c5941a491f00617594c969d91f72ea420`。
- `docs/m2-s2-three-end-parity-inventory-and-tests-design.md` 在 Step ⑤ 合入时的 Git Blob 与 PB-2 追加前 `HEAD` 快照一致，SHA-256 为 `3bf2a176fc87ada459d2f566a78a37ee4108433f7a099e84bd6c2c235f947189`。

**门禁与验收读数**

- 机检 `--source worktree` 与 `--source head` 均为 `exit 0`，`144/144` 全覆盖，`3` 豁免，`0` 未覆盖。
- 行为单测 `tests/test_m2_s2_three_end_behavior_parity.py` 在主仓为 `14 passed in 11.87s`，在交易仓为 `14 passed in 10.83s`。
- 关联回归 `test_three_end_policy_contract.py` 与 `test_m2_s1_handoff_manifest.py` 合计 `43 passed in 10.68s`。
- `S54` 干净 LF 融合树 `430bdea1` 为 `754 passed, 1 failed, 12 skipped in 111.91s`。唯一失败为他线 `eb25b467` 存量用例 `test_sync_config_and_preloaded_cost[SPEC-T3-OBS-001-scope-and-overhead]`。
- `S54` 主仓工作树为 `758 passed, 8 failed, 1 skipped in 168.67s`。
- `check-drift` 的 `Drift_pull` 为 `TR_DRIFT_PULL_EXIT=0`（PASS）。
- `check-drift` 的 `Drift_push` 为 `TR_DRIFT_PUSH_EXIT=1`。两点共享层 `8` 路径直核 `PASS`，三点差异 `13` 项仅包含既有 `3` 项他线 `docs/` 与既有 `dc66d9ba` 规则 B 同步 `10` 项，本批 `16` 路径新增漂移为 `0`。
- `ci-smoke.ps1 -SkipCargo -SkipAgentQuant` 为 `TR_CISMOKE_EXIT=0`（`[ci-smoke] ALL PASS`），共享层 10 个文件的回归读数为 `64 passed, 1 skipped in 6.14s`。
- 远端推送为零次 `git push`，遵循 `T1-D4` 和用户裁定 1 = A。

本节仅补录 `M2-S2` Step ⑤ 批 A 的既有合入与验收证据。相对 `HEAD`（`3bd77f61`），本文档仅追加本节，`§一–§四` 保留原记录，`W1`/`W5` 沿用既有豁免状态。铁律 20 的满足状态以其对应验收结论为准。
