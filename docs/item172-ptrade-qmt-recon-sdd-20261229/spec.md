# 规范文档（spec.md）—— Item172 PTrade/QMT 转换链与三端对账夹具独立子规范（v1.0.5 L2-Heavy 统一修复，基线 3fb948d7，e7813 批准；历史 v1.0.4 L2-Heavy，e7158 批准，独审 c37b3941 PASS_WITH_ERRATA，股数尾差隔离修复；历史 v1.0.2/v1.0.3 口径见 §0.2/§5.12–§5.15）

| 项 | 内容 |
|---|---|
| 文档定位 | 既有 `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\spec.md` `v2.2`（ACTIVE）的下属独立子规范（C1 已转正；`v1.0.2`（L2 PATCH）经独立质检审计员（GLM-5.4）审核裁定 `CONDITIONAL PASS`（报告 SHA-256 `ffea6cb26515a37bce86846d40e7d36b83dbdfe5e81b556236414a1f39e0b9c3`，条件 K-1/K-2/K-3 与勘误 E1–E5 落入 C4a 实施核验），主人 Item 172 事件 `e5974` 批准二合一推进，本提交在隔离分支 `yangyizhu8/item172-c4-test-align` 落位（未合主树/未推送）；C4a 隔离实施中）；仅细化对账/夹具/缺口与证据，不另立并行权威；冲突时一律以父 `spec v2.2` 与 `26-SDD` 为准 |
| 子规范版本 | `v1.0.5`（L2-Heavy 统一修复登记；基线 `3fb948d7dcd4878d0d30a4460ad517b522945b3b`；父 v2.2/26-SDD 不变；前史 `v1.0.4` 尾差隔离修复保留；主人 Item 172 事件 `e7158` 批准单生产文件 `quantstudio/strategy_compiler/source_import.py` ≤20 行修复；跨厂商高危独审 `c37b3941` `PASS_WITH_ERRATA`（0 阻断，2 勘误 + 3 实施硬约束）；基线 `6194d2309dd4142a8573cd726a1a5db0aacaca51`；v1.0.2 历史基线/证据保留于 §0.2/§5.11–§5.14，本轮最小 Delta 见 §5.15；`ptrade_api.py:3182-3251` 对称守卫仅列低优防御性候选项，本批不修改） |
| 上级规范 | 父 `spec.md` `v2.2`（SHA-256 `1AB3E464C36EF9FBA8BC8642E67CBB87767A94EE9EF331FCD8F668C21BF038D7`，`788` 行）；父 `总方案.md` `v2.1`（SHA-256 `47304B44A5329B53D75D08FDDBC046AA61969F7005075B7521563F0A0EA44580`，`141` 行）；父 `未完成与独立登记清单.md`（SHA-256 `6D959C2329DE17E7871CD8B0AE9BEA4D5C804CD66C15BCDCB8C169DC94081985`，`239` 行）；v2 蓝图 `02_sdd_blueprint_and_roles.md`（SHA-256 `7D3D2DA85CAAB7ADC9440D7FF204A4DDB02CDD8257D570781A72686D6B1C235E`，`268` 行） |
| 本轮基线（实测） | 本轮固定基线 `3fb948d7dcd4878d0d30a4460ad517b522945b3b`（隔离树 `D:\orca\QuantStudio\item172-e7813-t2-unified-fix-lf`，分支 `yangyizhu8/item172-e7813-t2-unified-fix-lf`；前史基线 `6194d2309dd4142a8573cd726a1a5db0aacaca51`（分支 `yangyizhu8/item172-t1b-fidelity-fix`，唯一父 `5c6498bea8d949f4a3c7b07c16aad617e4e0a863`）；唯一隔离树 `D:\orca\QuantStudio\item172-t1b-tail-fix`（分支 `yangyizhu8/item172-t1b-tail-fix`）；主树 `main` 保持 HOLD `76e9b6d7447f42fe8cfbdbad537e44c8442eeb34`；树外证据 `D:\orca-evidence\quantstudio\item172-e7158-tail-fix-20261231\`；v1.0.2 历史基线/证据索引见 §0.2 与 §5.11–§5.14） |
| 归属与执行 | 总控 Item172（本轮 `e7813` 批准 L2-Heavy 统一修复，实施 worker `task_beeba33250d6`；`e7158` 批准 L2-Heavy 单生产文件极简修复；`e5974`/`e6294` 等历史批复保留）；执行：Web 三端执行岗 / 1214 执行 worker（`orca_session_id:b8bb6790-aef1-4b06-b5b0-1f6cb9ea4676`，`task_0e64793da9d4`）；本轮树外证据目录 `D:\orca-evidence\quantstudio\item172-e7813-t2-unified-fix-impl-20270101\` |
| 创建日期 | `2026-12-29`（北京时间） |

## §0 变更控制（SDD 变更台账）

### 0.1 强制记录字段

每次变更必须在 §0.2 追加一行；以下 7 个字段全部必填，缺一视为未记录（与父 `spec v2.2` §0.1 同口径）：

1. **版本号**：自 `v1.0.2` 起统一三段式 `vMAJOR.MINOR.PATCH`（勘误 E-6）：`MAJOR` 为范围/工作流边界/门禁规则/验收判据语义变化（L3，如 `v2.0.0`）；`MINOR` 为向后兼容新增能力/流程/工具或写集扩展且不改既有语义（L2，如 `v1.1.0`）；`PATCH` 为措辞修订/证据补充/登记行增删/非语义勘误（L2，如 `v1.0.2`）。历史台账行 `v1.0.0`/`v1.0.1` 保留原标签不回改；本节原两段式 `vMAJOR.MINOR` 定义自 `v1.0.2` 起废止。
2. **变更原因**：必须指向明确触发源（批准原文/审核退修编号/实测证据路径与行号），禁止空泛原因。
3. **影响范围**：列出受影响章节、里程碑与工作流。
4. **审核结论**：仅限 `PASS` / `PASS-WITH-CONDITIONS（列条件）` / `REJECTED（列理由）` / `PENDING`；`PENDING` 或 `REJECTED` 不得进入实施。
5. **实施结果与验证证据**：给出可核实的路径、字节数/行数/SHA-256；涉及提交须附 commit SHA。
6. **变更日期**：`YYYY-MM-DD`（北京时间）。
7. **变更人**：执行变更并送审的会话标识。

### 0.2 变更台账

| 版本号 | 变更原因 | 影响范围 | 审核结论 | 实施结果与验证证据 | 变更日期 | 变更人 |
|---|---|---|---|---|---|---|
| `v1.0.0` | 总控 Item172 `e5055` 批准 C1-SDD 仅 L3 草案；承接 v2 蓝图 `02_sdd_blueprint_and_roles.md`（SHA-256 `7D3D2DA85CAAB7ADC9440D7FF204A4DDB02CDD8257D570781A72686D6B1C235E`）与父 `spec v2.2` §0/§1/§4/§5/§6/§7；在隔离树 `c04344fb` 重跑 v2 选择器并全量实测路径行号底账 | 子规范 §0–§10；四个 `SPEC-CONV-*` 草案提案；工作流 `W1`/`W2`/`W4`/`W5`/`W-Web`（`W3` 仅只读边界）；阶段 `C1-SDD` 与后续 `C2-P0` 等；不改父规范、17 字段、四态与既有阈值 | `PENDING（L3 草案；待独立审核与持有人/总控 L3 终批；C1 与四个 SPEC-CONV 均为 L3；本轮不实施、不宣称生效）` | 三文档落盘隔离树 `docs/item172-ptrade-qmt-recon-sdd-20261229/`（仅草案）；树外证据 `D:\orca-evidence\quantstudio\item172-c1-sdd-v100-draft-r2-20261230\`；父 `spec v2.2` §0.2 挂接行仅拟议 diff 并经树外原件字节副本验证，未写正本；未改代码/测试/记忆/主仓，未 git add/commit/push/merge | `2026-12-29` | 总控 Item172 / Web 三端执行岗（草案 task_fc5a5dd052b6） |
| `v1.0.1` | L2 PATCH，按 Item 172 `e5456` 批准的 e5456-D1/e5456-D2/e5456-D3/e5456-D4 细化既有契约，确定 D-30、W5 行为分母与双轨解释器边界 | §5.4、§5.5、§5.10、§6、§8，`SPEC-CONV-RECON-001` / `SPEC-CONV-EDGE-001` / `SPEC-CONV-FIXTURE-001` / `SPEC-CONV-DRIFT-001`。父 v2.2 仍为唯一权威，17 字段、四态、`SPEC-W5-TOL-001` 阈值及默认参数不变。工作流 W1/W4/W5/W-Web；阶段 C3-CONV-FIX（M3 下属） | `PASS（规划 r2 独审 PASS 75C86D0A；本增量独审 PASS_WITH_ERRATA E15E75CD + 30 秒复检 356FFB8D；持有人 e5480 批准落位）` | 落位、串行写锁核定后另单实施，实施提交 SHA、实测与验收证据待回填 | 2026-12-30 | Web 三端执行岗 |
| `v1.0.1（实施回填）` | C3-CONV-FIX 首期十七文件实施回填（不升版，仅补证；触发源：持有人 Item 172 `e5841` 卡片 A 与独立质检审计员 r2 纯 Diff 复审 PASS `51D9BA21`） | §0.2、§8（C3 状态回填）、§10（C3 证据索引）；工作流 `W1`/`W4`/`W5`/`W-Web`；阶段 `C3-CONV-FIX` | `PASS（独立质检审计员 r2 纯 Diff 复审 PASS 51D9BA2161FE469C179270268B89E5FEB3ACDABBA8AD958BD454B4D5C1BAF651；r2 过审清单 64E4A995B7E098B74675215AC96A4315F6CA33F99CC2203963372994C53A7C5F；持有人 e5841 卡片 A 批准本地原子提交）` | 本地分支 `yangyizhu8/item172-c3-conv-fix` 单父提交 `a2d2d7376a1a36a7e4a12f78c77629024899cc3b`（唯一父 `81bc58bc77682e1efed359efccb2cae47656a37a`，树 `f24e760587a90c6ccd68df065805f30092157bc5`，17 文件 `M`，+1930/−255，零 A/D/R/C）；C2-P0 71 passed、受影响回归 352 passed、三端清单 147/147 `uncovered_count=0`（以 r2 过审包为准）；证据 `D:\orca-evidence\quantstudio\item172-e5480-c3-conv-fix-impl-r2-20261230\`、`D:\orca-evidence\quantstudio\item172-e5841-c3-cardA-20261230\`；未改父规范/策略/Rust/交易仓；未合主树/未推送 | `2026-12-30` | Web 三端执行岗（C3 r2 / 卡片 A） |
| `v1.0.2` | L2 PATCH（已落位隔离分支 `yangyizhu8/item172-c4-test-align`，未合主树/未推送；C4a 隔离实施中）：持有人 Item 172 `e5906` 双批 C4/W5 分层测试路线（D2/D3 均选推荐项 1）+ 独立审核《C4 三标杆分层测试规划》`CONDITIONAL PASS`（报告 SHA-256 `49C5F523E8BD6CE3FBFD0F9893579A7A455D2D8C593A0D17CC7D877A9049BC88`）条件 C-1/C-2/C-3 与勘误 E-4/E-5/E-6/E-7 全量吸收；统一 §0.1 版本号为三段式；登记 `C4-TEST-ALIGN`（C4-0/C4a/C4b）范围、精确写集与报告契约；登记 `T2=C5-REAL-PROBE` 落地关系；C3 实施实证见上一行；主人 Item 172 事件 `e5974` 批准二合一推进（C4-0 落位 + C4a 隔离实施）。定级说明：本版仅登记范围、写集、报告契约与证据回填，不新增或改变任何验收语义/阈值，工具实施另批另行审批，故按 §0.1 归为 PATCH（`v1.0.2`）而非 MINOR。 | §0.1、§0.2、§5.11（新增）、§8、§9、§10；子规范 `v1.0.2`；工作流 `W1`/`W4`/`W5`/`W-Web`（`W3` 仅只读边界）；里程碑 `M3` 下属 C4；不改 `SPEC-W5-TOL-001`/`SPEC-W5-RES-001` 阈值与 `e2267` 三标杆集、§5.1 17 字段、四态枚举、`require_handoff_manifest` 默认 | `CONDITIONAL PASS（独立质检审计员 GLM-5.4 审核裁定 CONDITIONAL PASS，报告 SHA-256 ffea6cb26515a37bce86846d40e7d36b83dbdfe5e81b556236414a1f39e0b9c3；条件 K-1 冻结字段补齐、K-2 tech_etf 真实双端前缀抽取与 top_n 绑定、K-3 metric_rules 与 ptrade_metrics 口径对齐均落入 C4a 实施核验；勘误 E1 PATCH 理由本行闭合、E2 聚合优先级、E3 G8-02/G8-04 固定日期 n=4、E4 清单 U-CONV-23 事实更新、E5 本地 CSV utf-8-sig BOM 容忍均落入 C4a 实施；主人 Item 172 事件 e5974 批准二合一推进）` | 隔离树单父提交落位于分支 `yangyizhu8/item172-c4-test-align`（基线/唯一父 `a2d2d7376a1a36a7e4a12f78c77629024899cc3b`，精确 2 文件：本 `spec.md` 与 `未完成与独立登记清单.md`）；C4a 隔离实施中（5 新文件，停在提交前）；树外证据目录 `D:\orca-evidence\quantstudio\item172-e5974-c4a-impl-20261230\`；未合主树/未推送、未改父规范/策略/Rust/交易仓/MEMORY.md/AGENTS；备料证据 `D:\orca-evidence\quantstudio\item172-e5906-c4-0-and-c4a-design-20261230\`（只读） | `2026-12-30` | Web 三端执行岗（树外备料） |
| `v1.0.2（勘误回填）` | C4b 勘误最小触碰回填（方案甲）：主人 Item 172 事件 `e6128` 知情批准（含勘误 #3 库层 `rules_ok` 收紧与勘误 #4 可选 `--generated-at`）；独立质检审计员独审报告 SHA-256 `ec81755a44eebc7733e03298171195ba3571155b5973b22e8e6c5044a18bdabb`；本行仅回填 C4b 勘误最小触碰（方案甲），不升版、不改既有 W5 阈值/四态枚举/§5.1 17 字段/三标杆集及其它章节；精确 9 文件写集：新增 3＝`scripts/item172_conversion_acceptance.py`、`scripts/item172_acceptance_report.py`、`tests/item172_c2_p0/test_item172_t1_acceptance.py`；最小触碰 6＝`tests/test_qmt_instrument_snapshot.py`（仅函数改名）、`tests/item172_c2_p0/test_three_end_parity_and_drift_meta.py`（仅函数改名与行号锚点）、`docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`（§0.1 两空行 + 本台账行 + §5.11 C4b 写集登记）、`docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md`（U-CONV-19 回填 + U-CONV-26 追加）、`quantstudio/strategy_compiler/validators/w5_acceptance.py`（勘误 #3 冻结 `rules_ok`，依据 `w5_acceptance.py:294-295`）、`scripts/w5_platform_reconcile.py`（勘误 #4 可选 `--generated-at`） | §0.1、§0.2、§5.11；C4b 实施与勘误最小触碰（方案甲）；不改任何 W5 阈值、四态枚举、§5.1 17 字段与顺序、三标杆集、`require_handoff_manifest` 默认与其它章节 | `CONDITIONAL PASS（独立质检审计员独审报告 SHA-256 ec81755a44eebc7733e03298171195ba3571155b5973b22e8e6c5044a18bdabb；条件 C1–C4 与勘误 E1–E5 已逐项落入实施；主人 Item 172 事件 e6128 知情批准方案甲）` | 隔离树 `D:\orca\QuantStudio\item172-c4b-report`（分支 `yangyizhu8/item172-c4b-report`，基线 `91d2ce4942d29bf1de5877da23bb3399c38aef8c`，停在提交前；精确 9 文件写集见左列；证据与测试日志落树外，未提交/未推送） | `2026-12-30` | Web 三端执行岗（C4b 隔离实施 worker） |
| `v1.0.2（C3-FOLLOWUP 语法降级）` | L2 PATCH 登记（不升版，仅补证/登记；不改阈值与验收语义）：Item 172 事件 `e6294` C3-FOLLOWUP 专项根治；触发源为 T1-A 首份实战成绩单 `D:\orca-evidence\quantstudio\item172-t1a-run-20261230\00_summary\acceptance_report.json` 与 `tables\blockers.csv` 实测 `canslim × PTrade` 15 处 `PORTABILITY-SYNTAX/BLOCK`（1 处数字下划线 `30_000_000.0` + 14 处 f-string `ast.JoinedStr/FormattedValue` 触发 3.5 轨道）；本批仅补齐 PTrade 转换器 3.5 语法降级能力，`validate_ptrade_portability.py` 3.5/3.11 双轨 `ast.parse(feature_version=...)` 与 AST 检测规则/阈值零改动 | §0.2 登记；工作流 `W1`/`W5` 转换链（PTrade 转换产物 3.5 语法轨）；新增 `quantstudio/strategy_compiler/py35_syntax.py`（tokenize+AST 确定性降级：数字下划线、f-string → 等价 `.format` 表达式，无目标语法逐字节不变、异常 fail-closed 记 error）、`quantstudio/strategy_compiler/source_import.py`（`SourceConverter.convert` 头部/注入后、`ast.parse` 自检前调用 `_py35_downgrade`；方法置文件尾保持既有行号锚点）、新增 `tests/item172_c2_p0/test_item172_c3_followup_py35_downgrade.py`（76 项回归：数字下划线/f-string 形态、语义与求值顺序等价、反例零误改、fail-closed、端到端与 canslim 17 处真实形态、weekly_smallcap/tech_etf 零触发；r2 独审 BLK-1 对抗 30 项：22 项 tuple/转换符/多行非单调缩进/嵌套组合参数化 + 8 项无括号 tuple 非 set 专项）；；r2 独审返修（REJECT reject=1/2 根因键 fstring-source-segment-tuple-to-set，唯一阻断 BLK-1）：`py35_syntax.py` `_expression_source` 取消 `ast.get_source_segment(token_src, node)`，统一经 `ast.unparse`（含嵌套 `JoinedStr` 先 `_NestedJoinedStrRewriter(token_src).visit(copy.deepcopy(node))` 得 target 再反解析），保留 `_strip_numeric_underscores_in_source` 防御兜底与异常/空串 fail-closed；根治无括号 tuple f-string 静默变 set、`=`/`!r`/`!s`/`:` 截断误阻断、多行非单调缩进表达式 tokenize 失败；最小适配既有 `tests/item172_c2_p0/test_item172_t1_acceptance.py`（`test_t1_c4b_10` 适配 C3-FOLLOWUP 降级新行为并保留 3.5 解析/无未降级 f-string/无 PORTABILITY-SYNTAX/归因断言；`test_t1_c4b_24` 以 HEAD 当前函数名做等价比较；`test_t1_c4b_25` 改为本批合法写集并强化禁碰路径/输入哈希/R1–R15 扫描红线）；对未被本批修改且 HEAD 为 LF 的已跟踪文本文件做工作区 CRLF→LF 归一（HEAD 为 CRLF 的 59 个文件保留原样不改内容）；不改策略源码、QMT 转换、验收脚本/suite 配置、引擎/撮合、Rust、生产库、`spec.md` 既有无关章节 | `PENDING（任务授权范围内实施完成并停提交前；Pre-Audit 机检见证据目录；独立质检审核/提交/推送另批，未宣称独审 PASS）` | 隔离工作树 `D:\orca\QuantStudio\item172-c3-followup-py35`（分支 `yangyizhu8/item172-c3-followup-py35`，基线 `65e2e21edbf9700fe3c9c276e26bd33c2470628b`，停在未暂存/未跟踪、未提交/未推送）；树外证据目录 `D:\orca-evidence\quantstudio\item172-e6294-c3-followup-py35-20261230\`（`Pre-Audit.md`、`REPORT.md`、`complete.diff`、`MANIFEST-SHA256.txt`）；T1-A 复跑 `t1a_rerun\00_summary\acceptance_report.json`：6 格 `0 BLOCK / 0 FAIL / 0 ENV_ERROR`（QMT 3/3 PASS，PTrade 3/3 转换 PASS、仅零库待切片记 UNKNOWN），`overall=T1_PARTIAL`；新增单测 76 passed、全量 `tests/item172_c2_p0/` 356 passed（0 failed/skip/xfail/xpass）；三端清单 147/147 `uncovered_count=0` rc=0；R1–R15+Webhook/Cookie/环境变量读取新增 0 命中；HOLD 主树 `76e9b6d7` 只读零漂移 | `2026-12-31` | Item172 C3-FOLLOWUP 执行 worker（`orca_session_id:37c80f28-d895-461c-a888-873e749ac4d3`，`task_98cdc3fbf765`） |
| `v1.0.4` | L2-Heavy 股数尾差隔离修复（主人 Item 172 事件 `e7158` 批准，`msg_e997c66168c9`；跨厂商高危独审 `c37b3941` `PASS_WITH_ERRATA`；只读根因与方案 `D:\orca-evidence\quantstudio\item172-e7094-tail-rca-20261231\RCA_AND_TAIL_FIX_PLAN.md`） | §0.2、§4.5、§5.15、§10；新增永久 ID `SPEC-CONV-TAIL-001`；唯一生产文件 `quantstudio/strategy_compiler/source_import.py`（有效净改 ≤20 行：`_qs_px_exec` `fq=None` 保留兜底、`order_target_value` 先读 `_px`、`_qs_history_record_core` 仅跳过显式 truthy include）；新增 `tests/item172_c2_p0/test_t1b_tail_fix.py`；最小适配 `tests/item172_c2_p0/test_item172_t1_acceptance.py`（严格互斥分批登记、禁止并集、保留混改必拦负例）；不改阈值/17 字段/四态/默认；不含 `ptrade_api.py` 改动（仅列低优候选） | `PASS_WITH_ERRATA`（独审 `c37b3941`：0 阻断，2 非阻断勘误与 3 实施硬约束；主人 `e7158` 批准单生产文件方案） | 隔离树 `D:\orca\QuantStudio\item172-t1b-tail-fix`（分支 `yangyizhu8/item172-t1b-tail-fix`，基线 `6194d2309dd4142a8573cd726a1a5db0aacaca51`）；停提交前（未暂存/未提交/未推送/未跑真实 T1-B）；树外证据 `D:\orca-evidence\quantstudio\item172-e7158-tail-fix-20261231\`（测试计数、QMT 3/3 产物 SHA 逐位一致、PTrade 仅预期注入段、R1–R15 零命中与 Pre-Audit 见 RECEIPT/日志） | `2026-12-31` | 1214 执行 worker（`orca_session_id:b8bb6790-aef1-4b06-b5b0-1f6cb9ea4676`，`task_0e64793da9d4`） |
| `v1.0.5` | L2-Heavy 统一修复登记（触发：主人 2027-01-01 推动 + Item 253 盲审报告 SHA-256 `591893a5…1477` 结论 A + Item 269 真机 N+1 + 真 QMT `tech_etf` 2933 行 `portfolio_value` 崩溃；基线 `3fb948d7…`；v3 方案修正 B1–B3/E1–E2，13 文件精简写集、两矩阵同提交追认与锚点闭环） | §0.2、§4.5（新增永久 ID）、§5.16（新增）、§10；工作流 W1/W5/W-Web；M3 下属 T2 统一修复批；不改 §5.1 阈值、四态、17 字段、默认参数与三标杆集 | `PENDING（实施完成停提交前；待独立审核与提交/推送另批）` | 隔离树 `D:\orca\QuantStudio\item172-e7813-t2-unified-fix-lf`（分支 `yangyizhu8/item172-e7813-t2-unified-fix-lf`，基线 `3fb948d7…`，停在提交前）；树外证据 `D:\orca-evidence\quantstudio\item172-e7813-t2-unified-fix-impl-20270101\` | `2027-01-01` | Web 三端执行岗（task_f510654a0e5c / 实施 worker task_beeba33250d6） |
### 0.3 父规范 §0.2 单行挂接登记（仅拟议，不落盘）

批准后由既有父规范同一写者按顺序写入一行，登记本独立子规范（`v1.0.0`）挂接；拟议行如下（仅拟议，不构成本轮写入，`审核结论` 保持 `PENDING`，终批时由父规范写者按其流程回填）：
```text
| `v2.2`（子规范挂接） | Item172 `e5055` 批准 C1-SDD 仅 L3 草案；承接独立子规范 `item172-ptrade-qmt-recon-sdd-20261229/spec.md` `v1.0.0`（L3 草案；四 `SPEC-CONV-*` 提案）并挂接为父 `v2.2` 下属执行细化/证据补充；不改父正文、17 字段、四态与既有阈值 | §0、§10 仅挂接登记；子规范 §0–§10；工作流 `W1`/`W2`/`W4`/`W5`/`W-Web`（`W3` 仅只读边界）；里程碑 `M3` 下属 P0–P2 另批 | `PENDING（L3 草案；待独立审核与持有人/总控终批；本行仅拟议，不宣称已批标准或已实施）` | 三文档草案位于隔离树 `docs/item172-ptrade-qmt-recon-sdd-20261229/`；证据 `D:\orca-evidence\quantstudio\item172-c1-sdd-v100-draft-r2-20261230\`；基线 `c04344fb37e58f095fa18439a0afb94ade955ac1`；未写父正本、未改代码、未提交 | `2026-12-29` | 总控 Item172 / Web 三端执行岗（草案 task_fc5a5dd052b6） |
```
树外独立补丁 `parent_spec_v2.2_hookup_one_line_proposed.diff` 仅对原件字节副本（`parent_spec_v2.2_original_bytes.md`）做 `git -c core.autocrlf=false apply` 验证；原件与父三件零写入。

## §1 变更规则与准入

1. **从属与优先级**：本子规范服从父 `spec v2.2`、父 `总方案 v2.1`、`26-SDD`、全团队总规矩与 QuantStudio `AGENTS.md`。父规范/`26-SDD` 与本文件冲突时，以更上位/更具体者为准并回改本文件。
2. **变更级定性**：C1-SDD 及四个拟议 `SPEC-CONV-*` 均为 **L3**（总控定性；范围/验收判据语义/跨仓边界类）；须按父 `spec v2.2` §0/§1 与全规走「同步总方案与权威 Spec → 持有人/总控批准 → 拆卡 → 隔离实施 → 独审/验收」；本岗无权自行裁决或放行。
3. **准入条件**（未来每批须满足）：① 绑定 `SPEC-ID`/验收项与永久 AC 编号；② 固定基线 SHA/树与选择器底账；③ 精确写集白名单（禁 `*` 通配）与唯一写者；④ 核心不变量与影子快验命令；⑤ 停点与回退；⑥ 证据树外平铺并登记哈希；⑦ 独立异构审核（本岗不自审）。
4. **本轮允许动作（C1-SDD）**：只在隔离树写本目录三文档；只在树外证据目录写扫描/补丁/清单/日志；只读 Git 与代码/文档；不运行项目测试、不连客户端/数据库/网络、不改父规范/主仓/代码/策略/Rust/记忆、不 `git add/commit/push/merge`。
5. **永久 ID 规则**：ID 一经登记不改语义、不复用；新 ID 仅能在本草案标「草案提案/未批准」，不得写成已批准/已实施/已通过；跨文档引用固定 ID 与章节，禁止仅依赖易漂移行号；提交/用例/账本标注 `[SDD-SYNC: vX.Y.Z SPEC-CONV-...]`。
6. **阈值与契约冻结**：`SPEC-W5-TOL-001` 数值阈值、3 策略样本集（`e2267`）、`§5.1` 17 字段、四态枚举、`require_handoff_manifest` 默认与报告一致性规则均不变；本子规范只定义字段/缺失/UNKNOWN/FAIL 与映射，不新造/不放宽数值阈值。
7. **旧行号禁用**：本轮全部路径/行号取自新树 `c04344fb` 实测底账；主树 `76e9b6d7` 工作树未提交/未跟踪件只作历史证据单列，不并入基线、不沿用旧行号。

## §2 范围与不做
### 2.1 纳入范围

1. 主仓转换链（`quantstudio/strategy_compiler/`、`quantstudio/ptrade_deploy/`、`quantstudio/backtest/` 公共层、`quantstudio/core/`、`quantstudio/gui/`、`quantstudio/web/`、`webapp/`、`config/`、`ptrade/`、`skills/quantstudio-strategy-compiler/`、`scripts/` 与 `tests/` 选择器面）的 **SDD 子规范、对账夹具与只读验证计划**。
2. 对账字段、缺失语义、UNKNOWN/FAIL 与三端同源/parity 要求（`SPEC-CONV-RECON-001`）。
3. 转换边界七类语义与 QMT 内置/PTrade 双轨约束（`SPEC-CONV-EDGE-001`），含 D-30 绝对路径快照规范立条。
4. 可证伪夹具/反例/三端负向测试计划（`SPEC-CONV-FIXTURE-001`）。
5. 防漂移机检脚本计划、写集/基线/哈希/R1–R15/结构/哨兵检查（`SPEC-CONV-DRIFT-001`），脚本另批。
6. **PTrade 优先**：P0–P2/C2-P0 优先 PTrade（W5/W2）对账与 3.5/3.11 双轨静态夹具；QMT 首期仅内置 Python 3.6.8/GBK 等静态夹具，舱二容差/标杆后置，2.1.36.0 真机只读另批。

### 2.2 明确不做（红线）

1. 不修改具体策略源码：`quantstudio/backtest/strategies/**`、`ptrade/**` 具体策略实现零改；只可作只读样本。
2. 不修改 Rust：任何 `.rs` 源码/构建配置零改，不宣称铁律 20 对齐。
3. 不写生产 DuckDB/QuestDB/服务/daemon/QMT/PTrade 客户端/实盘/模拟盘，不联网、不外发。
4. 不改 `26-SDD`、W3 水位/QFQ 内部规则、SOP 工作流、交易仓 `QuantStudio-trading`、记忆/MEMORY、AGENTS、父规范三件正本。
5. 不新造/放宽数值阈值；不改 `SPEC-W5-TOL-001`、`SPEC-W5-RES-001`、`e2267` 3 策略样本集；不把旧 `0.5%`/`0.005 元` 当正式通过。
6. 不增删/重排 `§5.1` 17 字段、不改四态枚举、不改 `require_handoff_manifest` 默认、不改报告 schema/默认行为。
7. 不执行 `git add/commit/push/merge/reset/clean/stash pop`、不建/删树；未来提交/推送/同步均另批。
8. 不启动 QMT 2.1.36.0 真机或 PTrade 真平台；真机只读仅 C5 另批窗口；舱二容差/标杆暂不立项，待 W5 闭环后另裁。
9. 不将 P0 合成 fixture 冒烟称为正式验收、不将结构存在当测试通过、不以当前静态扫描代替真机或独立审核。

### 2.3 独立事项与写集边界（只登记不处置）

1. **Item 53/95 交易岗（QuantStudio-trading / 模拟盘实盘 / Rust）**：Phase 1 已清树、当前零在途（总控已核）；其路径 `a7cace073da7a81621fa4fb7da008ba839750311`、`7326d9bf95bbcceb991719bebb745e3c43b1cae9`、`c04344fb37e58f095fa18439a0afb94ade955ac1` 实落主仓 `quantstudio/strategy_compiler/`（含 Path B 离线 Rust/G1 链）；**Phase 2 再批前须由总控明确写集边界与串行顺序**（串行或隔离树明确边界），非零交叉、非三方会签；本岗不读不写交易仓。
2. **Item 9（Web 三端/节点 23）**：`W1`/`W5`/`W2`/`W4` 写者串行定界：`W1`（QMT 转换：`render_qmt.py`、`source_import_qmt.py`、`qmt_deploy.py`、`qmt_*.j2`、`factor_diag.py`）；`W5`（PTrade 回测对齐：`render.py`、`ptrade_*.j2`、`validate_ptrade_portability.py`、`compare_roundtrip.py`、`ptrade_api.py`、`run_ptrade_strategy.py`、`scripts/align_diff_report.py`）；`W2`（PTrade 部署：`quantstudio/ptrade_deploy/**`、部署壳层）；`W4`（策略研发 CLI：`skills/quantstudio-strategy-compiler/**`、`orchestrator.py`、`scan_lookahead.py`、`build_strategy_ir.py`）。同一时间同一文件/模块唯一写者；跨写集修改须总控明确顺序；本子规范只做独立新目录文档，不抢写权。
3. **SOP（量化 SOP 工作流）**：仅提供 QMT 2.1.36.0/Python 3.6.8/GBK/ContextInfo/无外部文件 IO 等内置约束与证据边界；不承担本子规范/主仓转换代码；本岗只读引用。
4. **水位线（节点 20/W3）**：仅提供本地 DuckDB 水位/行情/复权只读接口与口径；不复权内部规则不写入本子规范；本岗只读引用、不写 `quantstudio/pipeline/**`。

## §3 写者、写锁、证据树外与四零核验
### 3.1 写者与写集

| 角色 | 本轮/未来允许面 | 禁止面 | 依据/证据 |
|---|---|---|---|
| 本岗（Web 三端执行岗 / task_fc5a5dd052b6） | C1 仅隔离树 `docs/item172-ptrade-qmt-recon-sdd-20261229/{spec.md,总方案.md,未完成与独立登记清单.md}` 三文档；树外证据目录只读扫描/补丁/清单；未来 C2-P0 等另批 | 父三件正本、主仓工作树、`quantstudio/**`、`tests/**`、`scripts/**`、策略/Rust/交易仓/生产/记忆/服务/客户端/网络；`git add/commit/push/merge` | 新树状态仅三新文档；选择器目录不含 docs 子目录；本文件 §3.2–§3.3 |
| 总控（Antigravity总调度） | 唯一对外/裁定入口：L3 审批、写集、锁、排序、窗口、卡片 A/B、呈报 | 本岗不自裁/不自行联系主人 | 蓝图 §7.1；全团队总规矩第 1/19/20 条 |
| 独立审核岗（异构） | 只读复核三文档/证据/未来测试；审核结论绑定树/哈希 | 本岗不自审、不代审 | 蓝图 §7.1；全团队总规矩第 19/25/26 条 |
| Item 9 四工作流 | 各自写集内由唯一写者按总控顺序修改 | 本岗不重定义 W1/W5/W2/W4；不并发改同路径 | §2.3；父 spec §3.3 |
| 交易岗/Item 53/95 | 交易仓/Rust/模拟实盘自身域 | 本岗零读零写；Phase 2 前总控定串行 | §2.3；蓝图 §7.2 |
| SOP / W3 水位线 | SOP 仅 QMT 内置约束；水位仅本地 DuckDB 复权 | 不写转换链/对账夹具；本岗不改两者 | §2.3；父 spec §4.1/§4.3 |

### 3.2 四零与占用（本轮实测）

| 四零项 | 本轮读数/证据 | 判定 |
|---|---|---|
| 写集文件路径 0 交集 | 本岗仅新目录三文档；选择器实测隔离树 551 路径全部 clean，`docs/item172-ptrade-qmt-recon-sdd-20261229/` 不在选择器面；主树 HOLD 79,102 行状态快照无本目录既有项；父三件正本零写；证据全在树外 | 通过（本轮 C1 文档范围） |
| 端口/库/文件锁 0 交集 | 未启动服务/daemon/DB/客户端；未连接 QMT/PTrade/QuestDB/DuckDB；未占用端口/文件锁；只运行只读 Git、Python 读文件与树外证据写盘 | 通过（无运行态连接） |
| 物理隔离在顶层独立 Worktree | 隔离树 `D:\orca\QuantStudio\item172-c1-sdd-v100` 为顶层独立 worktree；主树 `D:\miniQMT策略实盘\QuantStudio` 保持 HOLD 未改；未在统一工作树区外散建树 | 通过 |
| 共享底座与重活 0 交集/0 抢占 | 未用共享浏览器/全局目录/Skills Hub；未运行全量测试/构建/编译/转码/压缩；仅轻量静态读取 | 通过 |
| 占用（进程/终端/worker） | `orca worktree ps` 该树 `liveTerminalCount=0`、`hasAttachedPty=false`、`terminalVerdict=none`；仅本任务结构化会话自身在工作，无其他终端/worker/daemon 占用；无活跃 QMT/PTrade/DB | 通过（仅自身会话，非他线占用） |

### 3.3 写锁、证据树外与父规范正本保护

1. 本轮未见显式写锁令牌/owner；本岗不假定独占，直接避免写主树与共享正本；未来须由总控登记唯一写者/写集/窗口/锁与隔离树。
2. 证据仅落树外 `D:\orca-evidence\quantstudio\item172-c1-sdd-v100-draft-r2-20261230\`：选择器底账/锚点/补丁/清单/检查日志/前后快照；禁止孤本证据留工作树。
3. 父规范三件正本位于仓外 `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\`；本岗只读；拟议 §0.2 单行挂接 diff 仅对树外原件字节副本验证；正本 SHA-256 前后对照须不变；终批后由既有规范同一写者顺序写入。

## §4 工作流对照与缺口矩阵
### 4.1 与父规范的 W1/W2/W4/W5/三端映射（不另造已批标准）

| 工作流 | 父规范锚点（只引用） | 既有已批状态（只引用） | 本子规范复用/细化 | 不做的扩界 |
|---|---|---|---|---|
| W1 QMT 转换 | 父 `spec` §4.1 `REQ-W1-01`；§3.3；§2.2；`BLK-W1-CH` | 舱一复权信号输入价历史达成；分钟频显式 deny；舱二无新基线/容差/复现命令；`B-ext` 无权威证据 | 复用转换/模板/`render_qmt.py`/`source_import_qmt.py` 框架定位；QMT 首期仅内置静态夹具；登记真机缺口与 D-30 规范立条；**不新造舱二容差** | 不宣称舱二对齐；不放宽分钟 deny；不改策略源码；不接 QMT 客户端 |
| W2 PTrade 部署 | 父 `spec` §4.2 `REQ-W2-01`；§5.1 17 字段；`SPEC-W2-CONSUME-001`；W2 已知缺陷件 | 17 字段已定稿；`v1.0` 公共与 `C3` 受管 `v1.5` 双锚；新树 `c04344fb` 已含 `quantstudio/ptrade_deploy/managed_consumer.py` | 复用 17 字段/`contract_table.yaml`/P0–P6/路径策略/锁；本岗只做对账夹具/缺口验证；PTrade 优先 | 不增删第 18 字段；不改必填边界/四态/`require_handoff_manifest` 默认；不在新树冒充新建 v1.6 |
| W4 策略研发 CLI | 父 `spec` §4.4 `REQ-W4-01`；`SPEC-W4-BASE-001`；`SPEC-W4-EMPTY-CSV-001`；`GAP-M1-02/05` | 阶段 1A 规范 v2.0 已批/实施另批；阶段 1B v2.2 已实施推双远端；`c04344fb` 含阶段 1B 代码与 Path B 新链；W4 仅 CLI、三端豁免 | 复用 skill 入口/validator 边界/空 CSV 语义/测试三件套；登记 `W4-BASE-R1/R2` 残余；只在转换链对账夹具覆盖消费端边界 | 不新立「接近实盘」阈值；不改 `GAP-M1-02`；不把 `etf_theme_rotation`/`fall_reversal` 作合法通过样本；不碰策略源码 |
| W5 双端对齐 | 父 `spec` §4.5 `REQ-W5-01`；`SPEC-W5-TOL-001`；`SPEC-W5-RES-001`；`SPEC-W5-GAP-M1-01`；`SPEC-W5-HANDOFF-001`；§5.1 17 字段 | v2.0 已按 `e2267` 批准落盘：T1 转正为强制三维阈值，3 策略唯一集已定；阶段 1A 实施/验收另批未启动；`c04344fb` 仅离线 `diagnose_w5` 诊断 | **唯一数值验收标准仍是父 `SPEC-W5-TOL-001`（原样）**；细化逐笔字段与缺证不通过；PTrade 优先；P0 合成冒烟强制标注 | 不改 T1 数字/3 策略样本集；旧 `0.5%`/`0.005 元` 仅诊断；不以规范批准冒充实施验收 |
| W3 水位线/复权 | 父 `spec` §5.2/§5.2.1 `SPEC-W3-DISPLAY-001`；`26-SDD` 为数据管线唯一 SSOT | 仅只读接口/展示挂接；W3 内部实现独立，Watermark 归节点 20 | 只消费其只读接口/行情复权事实作边界输入；水位仅本地 DuckDB 复权口径 | 不写 `quantstudio/pipeline/**`、不改水位/QFQ；不触 daemon/QuestDB/DuckDB/生产库 |
| W-Web 三端 | 父 `spec` §6.1/§6.2；`OI-07`；`config/three_end_parity_inventory.json`；`W1/W5_CONVERT_BEHAVIOR_EXEMPT` | 静态基线、行为 parity 14 例与豁免登记；W5 行为 parity 按 v2.0 为硬验收（实施另批）；W1/W5 转换端豁免登记 | 复用同一 `business_parity` 原则与清单域；W5 行为 parity `>=3` 硬验收；新分母 `uncovered=0`；不硬改总数 | 不以静态覆盖替代 W5 行为 parity；不改清单口径自造通过；不绕生产只读禁止 |

### 4.2 新树 `c04344fb` 实测缺口矩阵（全部行号/路径为新树实测，禁旧行号）

| 缺口 ID | 主题 | 新树实测证据（路径与行号/读数） | 缺口/影响 | 永久 ID/验收 | 阶段/停点与状态 |
|---|---|---|---|---|---|
| GAP-CONV-01 | PTrade 3.5/3.11 双轨静态缺口 | `knowledge/platform/ptrade/01-API文档主页/001-page.md:88`（券商 3.11 vs 多数 3.5；返回格式有别）；`:1760`（Panel 仅 python3.5）；`:1804`（python3.11 DataFrame vs python3.5 Panel）；`quantstudio/strategy_compiler/validators/validate_ptrade_portability.py:435` 仅 `ast.parse(code)`，全树无 `feature_version` 命中；`config/three_end_parity_inventory.json:691-699` 现行为目标基线 | 无法静态区分 3.5/3.11 语法与返回形态；f-string 在 3.5 不可用，双轨下可能渲染出不可运行代码或误放行 | `AC-CONV-EDGE-04`；`AC-CONV-FIXTURE-01/02` | C1 立规范；C2-P0 补静态夹具/`feature_version` 测试计划；C3 才改码；停点：不改默认前先过 L2/L3 审批 |
| GAP-CONV-02 | `set_slippage` 默认 0.1 vs 本地 0 | `knowledge/platform/ptrade/01-API文档主页/001-page.md:1324`（默认滑点比例 0.1，成交价=委托价±委托价*slippage/2）；`docs/strategy_toolbox.md:89`（PTrade 签名示例 `set_slippage(slippage=0.1)`）；`quantstudio/backtest/ptrade_api.py:805`（`def set_slippage(self, slippage=0.0)`）、`:813`（写 `slippage_rate`）；`quantstudio/backtest/backtest_engine.py:227/233/242`（`TradeCost` 默认 0.0） | 本地默认无滑点与 PTrade 文档默认 0.1 不一致；若平台确按 0.1，收益/成交价系统性偏离；当前仅文档对照，未真机核验 | `AC-CONV-EDGE-04`；`AC-CONV-FIXTURE-01` | C1 登记差异；C2-P0 静态/文档对照与离线参数夹具；C5 真机只读复核；不擅自改本地默认 |
| GAP-CONV-03 | QMT `get_market_data_ex` 文档锚点与窗口语义 | `docs/qmt/inner-api/07-行情函数.md:81`（函数标题）、`:96-102`（原型含 `end_time=''`、`count=-1`）、`:120-121`（参数表）、`:1581`（count 与 start/end 语义）；`:3181/3190/3225`（`get_divid_factors`）；`docs/qmt/inner-api/08-交易函数.md:88`（`quickTrade` 1/2 语义）；`quantstudio/strategy_compiler/source_import_qmt.py:1086/1109/1158`（`_qs_fetch_bars`/`get_market_data_ex`/`_qs_get_history`）；`quantstudio/strategy_compiler/templates/qmt_daily.py.j2:1`（`#coding:gbk`）、`:109`（`get_market_data_ex`）、`:145/161/166`（`passorder`）；`quantstudio/strategy_compiler/source_import_qmt.py:617`（M5 末根语义待实测） | 文档锚点已取但当日端点/末根/停牌长假/新股窗口真机未知；模板 count+1 剔末与 source 显式窗口双路径可能语义分叉；`get_divid_factors` 未消费 | `AC-CONV-EDGE-02`；`AC-CONV-FIXTURE-03` | C1 立文档锚点；C2-P0 静态夹具/文档核对；C5 真机只读另批；不宣称窗口语义已通过 |
| GAP-CONV-04 | QMT 内置 Python 3.6.8/GBK/ContextInfo/无文件 IO | `docs/qmt/inner-api/13-相关说明.md:8`（Python 3.6.8 64 位）；`quantstudio/strategy_compiler/templates/qmt_daily.py.j2:1`、`quantstudio/strategy_compiler/source_import_qmt.py:3455-3458`（首行 `#coding:gbk` 契约）；`docs/qmt/inner-api/02-使用须知.md:24`、`docs/qmt/inner-api/06-系统函数.md:8`（ContextInfo 随 bar 回滚/重置）；`tests/qmt_stub.py:605-608`（桩跨 bar 持久化，差异自陈）、`tests/qmt_stub.py:402`（无费用/滑点/撮合延迟）；主树未跟踪历史件 `docs/evidence/qmt-g0-precards-20261127/readonly-facts-2.1.36.0-v1.md:19/26/28/63-64/112`（外部路径加载不可/文件存取禁止/2.1.36.0，主树实测、非新树基线） | 静态桩无法证明真机 ContextInfo 回滚/GBK/费用；新树无该只读事实件；QMT 2.1.36.0 运行期 Python 版本/原生选项/输出通道未知；QMT 舱二容差无标准 | `AC-CONV-EDGE-02`；`AC-CONV-FIXTURE-03` | QMT 首期仅 Python3.6.8/GBK/ContextInfo 等静态夹具；舱二容差标杆后置；2.1.36.0 真机只读 C5；停点：未批不接客户端 |
| GAP-CONV-05 | D-30 硬编码绝对路径快照与无文件 IO 冲突 | `quantstudio/strategy_compiler/source_import_qmt.py:2749-2826`（D-30 快照层；`:2761` `_QS_QMT_INSTR_SNAP_PATH = r'D:\miniQMT策略实盘\QuantStudio\output\qmt_snapshot\instrument_snapshot.json'`；`:2770-2826` 惰性加载读文件；`:2758-2759` 实盘风险）；模板/源注入同层消费点 `:533/1423/1526/1565` | QMT 内置禁止外部路径加载/文件存取引入数据，硬编码绝对路径快照在真机不成立且冲突；必须改嵌入式常量或显式禁用（仅立规范） | `AC-CONV-EDGE-03`；`AC-CONV-FIXTURE-03` | C1 立规范；C3 才可改码（嵌入式常量或显式禁用二选一，须另批/独审）；C2-P0 先 mock/静态反例；停点：未批不得改 `quantstudio/strategy_compiler/source_import_qmt.py` |
| GAP-CONV-06 | QMCH-03 T+1 与八条静态 WARN 行为覆盖 | 历史定谳 `docs/evidence/qmch-fee-probe-conclusion-20261022.md:54-68`（QMCH-03 T+1 生效、引擎拒单原文、v3/v4 T0_ALLOWED 已撤回）；`knowledge/registry.md:148`（2026-10-22 端测 T+1 生效）；`docs/ISSUES.md:271`（历史探针背景）；八条 WARN：`quantstudio/strategy_compiler/source_import_qmt.py:81-98`、`quantstudio/strategy_compiler/portability_rules.py:646-671`；静态测试 `tests/test_qmt_behavior_warns.py:25-27`（表 8 条）及 `:55-193`（命中/不命中静态断言）；`portability_rules.py`/全树 tests 无 `QMCH-03`/`T1_ENFORCED` 规则或测试命中 | **历史 QMCH-03 v5 回测 T+1 与本地一致无漂移，移除待裁占位**；八条静态 WARN 仅声明/静态命中测试，未覆盖行为等价/跨端后果；无 T+1 行为测试 | `AC-CONV-EDGE-06`；`AC-CONV-FIXTURE-03` | C1 登记定谳与覆盖缺口；C2-P0 将八条 WARN 与 T+1 纳入夹具/测试矩阵；不宣称真机已复测 |
| GAP-CONV-07 | W5 正式三标杆、逐笔缺证不通过、P0 合成冒烟标注 | 父 `spec v2.2` §4.5 `SPEC-W5-TOL-001`/`SPEC-W5-RES-001`；`docs/evidence/dual-end-alignment-final-report-20260827.md:40-42`（CANSLIM -3.12pp/周频小市值 -4.16pp/tech_etf -1.37pp）；旧诊断 `scripts/align_diff_report.py:26-27`（`TOL_NAV=0.005` 元、`TOL_QTY=0`）、`:204-206`（`residual_pct<0.005`）、`:86-88`（`--w5` 离线诊断）；`quantstudio/strategy_compiler/validators/compare_roundtrip.py:107/118`（`diagnose_w5`、`diagnostic_only=True`、rule `SPEC-W5-GAP-M1-01/v1.4/T1`） | **e2267 三标杆为唯一正式 W5 基准**；正式 W5 逐笔证据（信号/委托时间、价、量）缺失即不通过（FAIL/UNKNOWN 阻断，不得 PASS）；P0 合成冒烟必须标「P0 合成冒烟、不替代正式验收」；旧阈值仅诊断 | `AC-CONV-RECON-02`；`AC-CONV-RECON-03` | C1 规范冻结；C2-P0 仅可合成冒烟并强制标注；正式 3 标杆实施/验收另批（PTrade 优先）；停点：缺证/UNKNOWN/FAIL 不得宣称通过 |
| GAP-CONV-08 | 对账字段/缺失/UNKNOWN/FAIL 与三端同源 | 父 `spec v2.2` §4.5 T1 三维（选股集合/曲线/指标）与 `SPEC-W5-GAP-M1-01` 诊断定义；`scripts/align_diff_report.py:57-63` 日聚合/只覆盖数量；`quantstudio/strategy_compiler/validators/compare_roundtrip.py:237` `compare_roundtrip` 逐位；`config/three_end_parity_inventory.json:80-129`（`w5_ptrade_convert` 的 `behavior_test_refs=[]`、`W5_CONVERT_BEHAVIOR_EXEMPT`）、`:515-521`（豁免触发条件）、`:691-699`（行为 parity 基线四域/最少 3） | 现无统一「逐笔时间价量+选股集合+曲线+指标」字段/缺失语义；日聚合掩盖同日多笔顺序/价差；PTrade 平台缺逐笔成交价（父 §4.2 AC3）时不能直接对齐，必须 UNKNOWN/FAIL 阻断；W5 行为 parity 为硬验收缺口 | `AC-CONV-RECON-01/02/04`；`AC-CONV-FIXTURE-04` | C1 立字段/缺失与映射规范；C2-P0 补对账字段/反例夹具；W5 行为 parity `>=3` 测试另批实施；停点：不以静态/旧阈值替代 |
| GAP-CONV-09 | source 路径无前视机检与 `get_index_day_bar` include=True 边界 | `quantstudio/strategy_compiler/orchestrator.py:276`（`scan_lookahead` 仅在 spec 路径 `orchestrate`）；`:413`（`orchestrate_source` 入口）至约 `:654` 无 `scan_lookahead` 调用；`quantstudio/strategy_compiler/source_import.py:5637`（`get_index_day_bar` shim `include=True`）；`:295`（分钟合成 bar）；`quantstudio/backtest/ptrade_api.py:1491`（`get_history` 默认/签名） | source 转换主路径（PTrade/QMT）未过前视扫描；`get_index_day_bar` 含 T 为明示例外；source 注入面字面 `include=True` 若接入扫描需白名单；`before_trading_start` 读 `data` 风险未机检 | `AC-CONV-EDGE-05`；`AC-CONV-FIXTURE-01` | C1 立边界；C2-P0 补 source 前视反例/白名单测试；C3 才改码；停点：不把 include=True 泛化放行 |
| GAP-CONV-10 | 阶段 1B/W4 代码与残余（c04344fb 已含） | `quantstudio/backtest/ptrade_metrics.py:231-238`（空 `round_trips` 固定 5 列头）；`skills/quantstudio-strategy-compiler/scripts/run_robustness_suite.py:392-420`（`_read_csv_or_empty`/`round_trips_from_csv`/`g4_winrate_from_trades`）、`:712-714`（`_winrate_from_round_trips`）；`quantstudio/strategy_compiler/orchestrator.py:593`、`:618-620`（profile/db）、`:644`（`run_card` 固定 `profile_id="daily-bar-v1"`，残余 R1）；`quantstudio/strategy_compiler/validators/run_smoke_backtest.py:61/126-127`（函数链 db_path）、`:176-216`（独立 CLI 未解析 `--db-path`，残余 R2）；`quantstudio/strategy_compiler/validators/validate_local_strategy.py:78/235-243`（config anchor fail-closed）；`quantstudio/strategy_compiler/cli.py:183-184`（qmt PARTIAL 0、dual 仅 PASS） | 新树已含阶段 1B v2.2 修复，不能当成本子规范新增实现或已验收；`W4-BASE-R1/R2` 两条残余仍登记；未运行测试，存在不等于通过 | `AC-CONV-RECON-04`；`AC-CONV-FIXTURE-01` | C1 只登记基线现状；C2-P0 测试可覆盖但不得改生产；残余另批裁定 |
| GAP-CONV-11 | 受管消费/v1.6 17 字段与四态（c04344fb 已含） | `quantstudio/ptrade_deploy/handoff_manifest.py:30`（公共默认 `ACTIVE_SPEC_VERSION="v1.0"`）、`:33-34`（四态 `PASS/DEGRADED/FAIL/UNKNOWN`；阻断 `FAIL/UNKNOWN`）、`:53-71`（17 必填字段顺序）、`:1013`（严格集合）、`:1076`（`_managed_w5`）、`:1187`（`publish_managed_w5`）；`quantstudio/ptrade_deploy/managed_consumer.py:27`（`HANDOFF_DEGRADED_BLOCKED`）、`:147/368/396`；`quantstudio/ptrade_deploy/runner.py:215/221`（`require_handoff_manifest=False` 默认）、`:268`（受管强制 True）、`:349-361`（ABSENT_COMPAT） | 双锚/受管消费已在新树对象，但尚未经本任务实施/验收；四态与 17 字段/默认不得改动；DEGRADED 不得当 PASS | `AC-CONV-RECON-04`；`AC-CONV-DRIFT-01`（B4/B10） | C1 仅引用冻结；未来改受管/17 字段按 L3；停点：不翻默认、不暗增第 18 字段 |
| GAP-CONV-12 | 基线漂移与历史未跟踪件 | v2 选择器旧 `76e9b6d7` 跟踪命中 `542` → 新 `c04344fb` 命中 `551`（新有旧无 9 条：`quantstudio/strategy_compiler/artifact_v2.py`/`quantstudio/strategy_compiler/render_rust.py`/`quantstudio/strategy_compiler/path_b_g1.py`/`quantstudio/strategy_compiler/templates/path_b_*.j2`/`quantstudio/ptrade_deploy/managed_consumer.py`/`tests/test_m3_w2_consumer.py`/`tests/test_m3_w2_real_e2e.py`/`tests/test_m3_w4_framework_base.py`；交集行数变化 25 条；旧有新无 0）；主树工作树未跟踪且命中 v2 选择器 40 条，全部不在新树（含 `scripts/qmt_align_check.py`、`scripts/qmt_deploy.py`、`tests/test_p1_qmt_parity.py` 等历史件）；`tests/test_qmt_align_check.py:19` 引用缺失 `scripts/qmt_align_check.py`；`tests/test_consume_whitelist_guard.py:16-19` 引用缺失 `quantstudio/pipeline/sources/consume_whitelist_guard.py` | 旧基线/旧行号/旧报告不可沿用；主树 40 条历史未跟踪件不能并入新树基线；两缺源测试在 P0 收集时可能失败，须按父规范既有排除/审批口径处理，不得隐瞒 | `AC-CONV-DRIFT-02` | C1 只登记；P0 前重核基线；收集异常即停报不刷绿 |
| GAP-CONV-13 | 交易仓/Item 9/95/SOP/水位写集边界 | 蓝图 §7.2（Item 9/95 串行边界；`a7cace07`/`7326d9bf`/`c04344fb` 三棒落主仓 `quantstudio/strategy_compiler/`；Phase 1 清树零在途）；新树实测新文件 `artifact_v2.py` 2742 行、`render_rust.py` 3434 行、`path_b_g1.py` 3519 行、`templates/path_b_cargo.toml.j2` 16 行、`templates/path_b_lib.rs.j2` 2172 行（均只读，不执行/不编译 Rust） | 若未来与 Item 9/95 并发改同路径会写集冲突；本岗不读交易仓；Phase 2 前须总控明确写集/顺序；SOP/水位职责边界不可越界 | `AC-CONV-DRIFT-04` | C1 声明边界；未来任何跨写集前先总控登记；停点：写集交集不明即停 |
| GAP-CONV-14 | 舱二容差/标杆与 2.1.36.0 真机只读 | 父 `spec v2.2` §4.1 明确舱二无新基线/容差/复现命令、分钟 deny、`B-ext` 无权威证据；蓝图 §6.2 选项甲推荐（QMT 舱二暂不新设；P0 只静态约束）；新树无 QMT 客户端/真机运行 | QMT 舱二容差标杆后置；2.1.36.0 真机只读另批（C5）；当前不能宣称 QMT 数值/撮合/费用对齐 | `AC-CONV-EDGE-02`；`AC-CONV-FIXTURE-03` | C1 登记；C5 另批窗；停点：未批不连客户端、不新立阈值 |

### 4.3 What → How → 分期（C2-P0 等）→ 永久验收 ID 映射

| What（要解决什么） | How（技术路线，只在获批范围实施） | 分期/卡片 | 永久验收 ID | 停点/证据 |
|---|---|---|---|---|
| W-CONV-01 统一对账字段、缺失/UNKNOWN/FAIL 与 T1 映射（不造阈值） | H-CONV-01 单一事实源：父 `SPEC-W5-TOL-001` 数值原样；本子规范只定义字段/缺失/阻断与映射 | C1 立规范；C2-P0 夹具/反例；正式验收另批 | `AC-CONV-RECON-01/02/04` | 证据树外选择器/锚点/T1 引用；停点：缺证不判通过 |
| W-CONV-02 PTrade 优先与 3.5/3.11 双轨、`feature_version`、滑点默认差异 | H-CONV-02 静态语法门（`ast.parse(feature_version=...)` 计划）与文档参数对照；不直接改码 | C1 登记；C2-P0 静态夹具/测试计划；C3 获批后改 `validate_ptrade_portability.py`；C5 真机只读 | `AC-CONV-EDGE-04`；`AC-CONV-FIXTURE-01/02` | 停点：未批不改 `validate_ptrade_portability.py`/本地默认 |
| W-CONV-03 QMT 首期静态夹具（Python3.6.8/GBK/ContextInfo/无文件 IO）、D-30 规范、`get_market_data_ex` 锚点与七类边界 | H-CONV-03 以文档锚点+桩/静态夹具覆盖；D-30 立「嵌入式或显式禁用」规范；七类边界语义见 §5.8、source 前视见 §5.9；不接真机 | C1 登记；C2-P0 静态夹具/mock 反例；C3 获批后处理 D-30；C5 真机只读 | `AC-CONV-EDGE-01/02/03`；`AC-CONV-FIXTURE-03` | 停点：真机另批；不改 `source_import_qmt.py`（C1/C2） |
| W-CONV-04 QMCH-03 v5 T+1 定谳无漂移；八条静态 WARN 未覆盖纳入测试；移除待裁占位 | H-CONV-04 引用 v5 历史证据；将八条 WARN 与 T+1 行为后果纳入 C2-P0 测试矩阵 | C1 登记定谳；C2-P0 测试矩阵 | `AC-CONV-EDGE-06`；`AC-CONV-FIXTURE-03` | 停点：历史证据不当真机复测；未批不宣称覆盖完成 |
| W-CONV-05 正式 W5 三标杆（e2267）+逐笔缺证不通过+P0 合成冒烟强制标注 | H-CONV-05 正式门=父 T1 三维+3 标杆；P0 合成冒烟标签 `P0_SYNTHETIC_SMOKE` 且不替代正式；缺逐笔证据判 UNKNOWN/FAIL | C1 规范；C2-P0 合成冒烟（强制标注）；正式 3 标杆实施/验收另批 | `AC-CONV-RECON-02/03` | 停点：P0 不得写正式 PASS；正式缺证不通过 |
| W-CONV-06 三端同源与 parity（W5 >=3 硬验收、W1/W5 豁免不替代覆盖） | H-CONV-06 清单新分母/防同源独立预期测试；CLI/PyQt/Web 同一内核薄壳；静态≠行为 | C1 规范；C2-P0/C3 补测试；验收另批 | `AC-CONV-FIXTURE-04` | 停点：硬改总数过门/旧豁免当覆盖即阻断 |
| W-CONV-07 证据/防漂移/敏感词/完整 diff/清单全量复算/Pre-Audit/四核 | H-CONV-07 树外平铺证据、选择器全量底账、B1–B11 机检计划、R1–R15 零命中、diff 可重放、MANIFEST 全复算 | C1 本轮执行文档/证据检查；未来脚本另批 | `AC-CONV-DRIFT-01/02/03` | 停点：漂移/越界/敏感命中即停 |
| W-CONV-08 写集/串行边界（Item9 W1/W5/W2/W4；Item53/95 Phase2；SOP/水位） | H-CONV-08 唯一写者+精确写集+总控登记；交易岗 Phase2 前定串行；SOP/水位仅提供约束/只读口径 | C1 声明；所有未来批次前置 | `AC-CONV-DRIFT-04` | 停点：写集交集不明/越界即停 |

### 4.4 本轮实测的基线漂移摘要（供复核，不作新证据替代）

- 隔离树基线：`c04344fb37e58f095fa18439a0afb94ade955ac1`，分支/引用 `origin/main`/`eco/main` 同 SHA；隔离树干净（0 行）。
- v2 选择器新树实测：`551` 路径、`228,061` 行、状态全部 clean；分类计数见树外 `selector_summary.json`/`selector_ledger_c04344fb.md`。
- 旧基线 `76e9b6d7447f42fe8cfbdbad537e44c8442eeb34` → 新基线：`git diff --shortstat` 为 `43 files changed, 23826 insertions(+), 143 deletions(-)`；7 提交；选择器内 `542→551`（新有旧无 9、旧有新无 0、交集行数变化 25）；主树未跟踪且命中选择器 40 条全部不在新树；逐路径见 `baseline_delta_selector.md` 与 `baseline_git_history.md`。
- 主树 HOLD：`main=76e9b6d7`；任务前后 `git status --porcelain=v1 -uall` 原始字节与哈希双采（`REPORT.md`）；未 fetch/pull/merge/同步/联网。

### 4.5 永久 SPEC-ID 登记（既有只引用 + 四 `SPEC-CONV-*` 草案提案均为 L3）

| 分组/ID | 状态 | 变更级/用途与约束 | 归属/审批 |
|---|---|---|---|
| `SPEC-W5-TOL-001` | 既有 ACTIVE（父 `v2.0`，`e2267`） | 既有；T1 三维数值容差（选股集合/曲线/指标）；本子规范原样复用，不新造/不放宽阈值 | 父 `spec v2.2` §4.5；变更按 L2/L3 |
| `SPEC-W5-RES-001` | 既有 ACTIVE（父 `v2.0`） | 既有；3 策略残差收敛方法论/唯一集 CANSLIM、周频小市值、tech_etf | 父 `spec v2.2` §4.5 |
| `SPEC-W5-GAP-M1-01` | 既有 `v1.4` 诊断基线 | 既有；双端对齐诊断定义，诊断不等于放行 | 父 `spec v2.2` §4.5 |
| `SPEC-W5-HANDOFF-001` | 既有 `v1.5` 签认（隔离交付） | 既有；W5→W2 受管交接实现边界，本子规范只读引用 | 父 `spec v2.2` §4.5/§5.1 |
| `SPEC-W2-CONSUME-001` | 既有 `v1.6`（批三）；新树 `c04344fb` 已含对象 | 既有；W2 受管消费/三端拒绝；本子规范不重定义、不改默认；回归/验收另批 | 父 `spec v2.2` §4.2/§5.1/§6.2 |
| `SPEC-W4-BASE-001` | 既有 `v2.1` | 既有；W4 框架基座最小范围/排除/验收；新树已含实施对象，本轮不验收 | 父 `spec v2.2` §4.4 |
| `SPEC-W4-EMPTY-CSV-001` | 既有 `v2.2`（C4） | 既有；空 `round_trips.csv` 导出/消费契约；新树已含修复对象，用于只读对账消费端边界 | 父 `spec v2.2` §4.4 |
| `SPEC-W3-DISPLAY-001` | 既有 `v1.3` ACTIVE | 既有；三端只读展示；本子规范仅只读边界引用 | 节点 20/父 `spec v2.2` §5.2.1 |
| `SPEC-CONV-RECON-001` | **草案提案（未批准）** | **L3**；对账字段/缺失/UNKNOWN/FAIL 与映射到 `SPEC-W5-TOL-001`（不写新数值阈值） | 本岗/节点 23 经父 `spec v2.2` §0/§1 与总控/持有人 L3 审批；批准后父 §0.2 挂接行由同一写者顺序写，本轮不落盘 |
| `SPEC-CONV-EDGE-001` | **草案提案（未批准）** | **L3**；复权/竞价/涨跌停/停牌/一字/新股/费用/无前视七类边界语义 + QMT 内置/PTrade 双轨约束 + D-30 规范；引用既有规则，不新造阈值 | 同上（L3；本轮不落盘） |
| `SPEC-CONV-FIXTURE-001` | **草案提案（未批准）** | **L3**；夹具/反例/矩阵与三端负向测试要求；引用既有 tests 范式，实现另批 | 同上（L3；本轮不落盘） |
| `SPEC-CONV-DRIFT-001` | **草案提案（未批准）** | **L3**；防漂移机检脚本计划/白名单/哈希/R1–R15/哨兵检查；脚本另批 | 同上（L3；本轮不落盘） |
| `SPEC-CONV-TAIL-001` | **已登记（v1.0.4 L2-Heavy；e7158 批准；独审 c37b3941 PASS_WITH_ERRATA）** | **L2-Heavy**（资金逻辑口径变更）：订单换算价=原始不复权撮合基准（`_qs_px_exec` 改 `fq=None`，保留 L1117 `_qs_last_close_lookup` 兜底回退）；`order_target_value` 先读取 `_px = _qs_last_close_lookup(security)` 再调用 `_px_exec = _qs_px_exec(security)`；`_qs_history_record_core` 仅隔离显式 truthy `include`（`kwargs.get('include')` 与 count-first 位置 `args[5]`，严禁 `is not False`），省略 `include` 的 `get_history(fq='pre')` 仍写 T-1 缓存；`quantstudio/backtest/ptrade_api.py:3182-3251` 对称守卫仅列低优防御性候选项，本批不修改 | `e7158` 批准（`msg_e997c66168c9`）；独审 `c37b3941` `PASS_WITH_ERRATA`；单生产文件 `source_import.py` 有效净改 ≤20 行；新增 `tests/item172_c2_p0/test_t1b_tail_fix.py`；规范 §5.15 |
| `SPEC-CONV-QMT-VIEW-001` | **已登记（v1.0.5 L2-Heavy；e7813 批准）** | **L2-Heavy**：QMT `_QmtPortfolioView` 六别名（`portfolio_value=total_value`、`available_cash=cash`，其余四别名保持）与 `_QmtContextView.portfolio_value` 回归；未知属性仍 `None`/透传；QMT 产物策略体零改 | e7813 批准；方案 v3 §1/§4.3.2(7)；写集 13 文件 |
| `SPEC-CONV-FILTER-BATCH-001` | **已登记（v1.0.5 L2-Heavy；e7813 批准）** | **L2-Heavy**：`filter_stock_by_status('ST')` 预取按 500 分批、兼容 dict/宽表/长表/structured array/合法单码/空缺与多码不可区分；三类失败分别 fail-open 保留；仅调用内局部 miss 阻断 `count=5` 单股回退、禁止跨调用/跨日负缓存；正价缓存按实际裸码键与日界复用；内置自包含 `_qs_status_extract_day` 为最高优先且唯一赋日来源；`_qs_status_probe_day()` 仅经 `globals().get` 安全探测作独立提示、不得写 `state.day` 或覆盖响应日期；每个非空 `resp_day` 先按需失效旧缓存、再无条件赋 `state.day=resp_day`、后写本批正价；无独立探针时首片≤500 `count=1` 日界探针覆盖跨日全命中/部分命中并严格 ≤`ceil(N/500)`；预取后不变量保证不在 cache 的请求码必入局部 miss；探针失败不得用旧价；无日期且无探测真实产物每次清旧缓存全量刷新、不永久复用旧价；有限值用 `math.isfinite`，pandas 缺失经局部 `import pandas` 自保护回退；结构化告警 `QS_FILTER_PREFETCH_FAIL` 含批号/缺口数/脱敏异常摘要；每次过滤调用单股回退严格 0、批次 ≤`ceil(N/500)`（5205→≤11）；阈值仍 `<1.0`（`0<close<1` 剔除、`>=1` 保留），不新增/不放宽 | e7813 批准；方案 v3 §2/§4.3.2(7)；写集 13 文件 |
| `SPEC-CONV-FILTER-ONLY-001` | **已登记（v1.0.5 L2-Heavy；e7813 批准）** | **L2-Heavy**：过滤模板统一依赖公共 `_bare_code`，filter-only 真实编译产物 5 处零 `_qs_bare` 悬空，且不裸引用 `_QSLastCloseState`/`_qs_record_trade_day`/`_QSContextHolder`/`_qs_pd`/`_qs_np` 等条件段/别名；0.80/0.99 剔除、1.00+ 保留、缓存同日复用与跨日失效（含无独立探针时首片≤500 日界探针换日、首日空缓存单批赋戳次日 1.00 保留、多批首片不丢、部分命中换日被清码入 miss 不单股、探针失败绝不用旧价、无日期真实产物不永久复用旧价且旧夹具兼容仅限无 wrapper 命名空间）、三类 fail-open/告警/下次重拉恢复、局部 miss 无持久负缓存；不引入订单段/日期段依赖 | e7813 批准；方案 v3 §3/§4.3.2(7)；写集 13 文件 |

> 总控最终定性：C1-SDD 及上述四个 `SPEC-CONV-*` 均为 **L3**；本文件仅草案提案，不宣称已批准/已实施/已通过；所有既有已批 ID 的阈值、四态、17 字段与默认语义零变更。

## §5 对账、夹具、容差契约
### 5.1 唯一数值验收标准（只引用，原样不变）

1. 本子规范唯一数值验收标准为父 `spec v2.2` §4.5 `SPEC-W5-TOL-001`：选股集合对称差 `0`、次序错误 `0`、权重按冻结精度逐位一致；曲线 `max abs(d) <= 0.01pp` 且 `RMS <= 0.005pp`；指标百分比绝对差 `<= 0.01pp`、`Sharpe <= 0.01`、成交笔数差 `0`；未舍入 `Decimal`、等号含边界、不跨样本正负抵消。
2. `UNKNOWN`/`FAIL` 均阻断；缺日、重复键、非有限值、缺精度、初值非正、版本或库不明=UNKNOWN；确定违规=FAIL；仅双端证实空集才判相同；缺项不可补零/插值/按交集删日。
3. 旧 `0.5%`/`0.005 元`（`scripts/align_diff_report.py:26-27`、`:204-206`）仅历史诊断，不得作为正式通过依据；`compare_roundtrip` 本地原件与转换产物容差 `0` 保留；W2 平台缺逐笔成交价不得把 T1 外推为成交价/实盘通过标准。
4. 3 策略唯一集为 `e2267` 固定的 `08-27` 三策略（CANSLIM、周频小市值、tech_etf；历史证据 `docs/evidence/dual-end-alignment-final-report-20260827.md:40-42`）；`08-18` 组仅历史背景；不换样本、不双轨、不调阈值刷绿。

### 5.2 对账字段与缺失语义（`SPEC-CONV-RECON-001` 草案提案，L3）

| 字段族 | 具体字段（缺失/异常处理） | 对应 T1 维度/判法 | 永久 AC |
|---|---|---|---|
| 选股/信号 | 交易日、再平衡序号、代码（含交易所后缀与原值）、顺序、权重、入池/过滤标记；缺失=UNKNOWN，违规=FAIL | 逻辑与每日选股；同日同序号集合对称差/次序/权重逐位 | `AC-CONV-RECON-01` |
| 逐笔信号/委托/成交 | 时间（带时区/精度）、代码、方向、价格、数量、费用、状态；PTrade 无逐笔成交价时价字段记 UNKNOWN，不得补零/外推 | 逐笔信号/委托/成交核对；缺证阻断正式通过 | `AC-CONV-RECON-02` |
| 曲线 | `N(t)=含现金与权益事件收盘总权益/初始权益`，外部出入金同口径剔除；逐日 `N平台/N本地`；报 max abs、RMS、末日、超限日期 | 曲线 `max abs<=0.01pp`、`RMS<=0.005pp`；不跨样本抵消 | `AC-CONV-RECON-01` |
| 指标 | 总收益、同基准超额、最大回撤正幅度、年化收益、年化波动（pp）、Sharpe、胜率、成交笔数、年化天数/无风险利率/分母/样本标准差冻结 | 指标差值阈值不变；口径先冻结；零方差/无样本不通过 | `AC-CONV-RECON-01` |
| 交接/部署一致性 | 17 字段（`artifact_id` 等，见 §5.6）、四态 verdict、报告一致性；`PASS` 仅 T1 全维通过且无 UNKNOWN/FAIL | 17 字段/四态/默认不变；`DEGRADED` 不视为通过 | `AC-CONV-RECON-04` |

### 5.3 正式 W5 与 P0 合成冒烟（强制标注）

1. **正式 W5**：只认 `SPEC-W5-TOL-001` 三维 + `e2267` 三标杆；三策略均全维通过且无 UNKNOWN/FAIL 才算正式通过；**逐笔证据缺失（含平台无逐笔成交价）即不通过**（FAIL/UNKNOWN 阻断，不得改判 PASS）；阶段 1A 实施/验收另批窗口，不得由 P0 冒烟替代。
2. **P0 合成冒烟**：仅为工程自测/夹具验证，所有输出/报告/台账/口径必须显式标注 `P0_SYNTHETIC_SMOKE`（不替代正式样本/正式验收）；P0 可报告「工程冒烟通过」但不得写「正式 W5 通过」「阶段 1A 收敛」；正式验收仍回 e2267 三标杆。
3. **旧诊断**：离线 `diagnose_w5`/`--w5`（`quantstudio/strategy_compiler/validators/compare_roundtrip.py:107/118`，`scripts/align_diff_report.py:86-88`）仅诊断，不得作正式切换/通过。

### 5.4 PTrade 优先：3.5/3.11 双轨、`feature_version`、滑点默认与文档锚点

| 项 | 实测/文档依据（新树） | 本子规范要求（仅立规范，不直接改码） |
|---|---|---|
| PTrade 3.5/3.11 双轨 | `knowledge/platform/ptrade/01-API文档主页/001-page.md:88`（券商 3.11 vs 多数 3.5；函数与返回格式有别）、`:1760`（Panel 仅 python3.5）、`:1804`（python3.11 DataFrame vs python3.5 Panel）、`:1834` | 对账/转换产物必须声明目标 Python 版本；静态检查同时覆盖 3.5/3.11；返回形态按平台实测，不静默假定其一 |
| `feature_version` 缺口 | `quantstudio/strategy_compiler/validators/validate_ptrade_portability.py:435` 仅 `ast.parse(code)`；全树无 `feature_version` 命中 | 未来 C3 获批后在 `validate_ptrade_portability` 增 3.5/3.11 双轨 `ast.parse(feature_version=...)` 与 f-string 等差异静态规则；C1/C2 先补测试计划/反例，不改码 |
| `set_slippage` 默认 0.1 vs 本地 0 | 文档 `knowledge/platform/ptrade/01-API文档主页/001-page.md:1324`（默认 0.1，成交价=委托价±委托价*slippage/2）；`docs/strategy_toolbox.md:89`；本地 `quantstudio/backtest/ptrade_api.py:805`（默认 0.0）、`:813`；`quantstudio/backtest/backtest_engine.py:227/233/242`（`TradeCost` 0.0） | 登记为显式差异项；C2-P0 用文档对照/参数夹具断言「显式设置才生效、默认差异已披露」；C5 真机只读复核平台实际；不擅自改本地默认、不以默认差异判全盘通过/失败 |
| PTrade 平台缺逐笔成交价 | 父 `spec v2.2` §4.2 AC3；`scripts/align_diff_report.py:57-63` 日聚合 | 逐笔价缺失记 UNKNOWN 并阻断正式 W5；不把现金/净值反推当逐笔证据 |

**e5456-D4 · C3 首批 `validate_ptrade_portability`（AC-CONV-EDGE-04）**。保留 `ast.parse(feature_version=...)` 的 3.5 与 3.11 双轨主门。宿主版本与目标语法版本分开判定。

- **F-1**　不依赖宿主对 f-string 的拒绝行为。对成功解析的 3.11 轨用 `ast.walk` 遍历，遇任一 `ast.JoinedStr` 或 `ast.FormattedValue`（含无插值和嵌套格式串）即判 3.5 不兼容，记 `PORTABILITY-SYNTAX/BLOCK`、行列与失败轨，保持原三元组。两轨均接受也必须拦截，禁止用文本搜索替代。
- **F-2**　校验输入前先验 QuantStudio 校验器宿主（生产同限）`>=3.11`，低于 3.11 全量 BLOCK。能力探针要求 3.5 轨对合法赋值表达式 `(x := 1)` 和含 case 的完整 match 语句分别抛出 `SyntaxError`，3.11 轨接受同一 match。参数不支持、结果不符或意外异常均报告能力失败并全量阻断（fail-closed），不得退回宿主解析放行，不以 f-string 探测能力。
- **F-3**　隔离验证固定 `E_iso = CPython 3.11.9`。据本次派单所附本机实测，`.venv-qs-test`、`Python311` 均为 3.11.9，`venv_miniQMT` 为 3.12.10，生产版本未核。仅原始 3.5 轨 f-string 解析断言按版本分支，≤3.11 断言拒绝，`>=3.12` 记录实际解析结果并核 3.11 轨节点，由 F-1 拦截。所有版本保留夹具的 3.5 不兼容、3.11 接受及校验器 BLOCK 预期，另测双轨均接受及逐项反转探针预期时仍阻断。

### 5.5 QMT 首期静态范围（Python 3.6.8/GBK 等）、D-30 立条与后置项

| 项 | 实测/文档依据（新树，主树件另标） | 本子规范要求 |
|---|---|---|
| Python 3.6.8 内置 | `docs/qmt/inner-api/13-相关说明.md:8`（3.6.8 - 64 位）；`docs/ISSUES.md:676-680` 历史环境风险（新树行号以底账/锚点实测为准，引用仅登记） | 首期静态夹具检查 3.6 语法/运行限制；不宣称 2.1.36.0 运行期已核 |
| GBK/首行 | `quantstudio/strategy_compiler/templates/qmt_daily.py.j2:1`；`quantstudio/strategy_compiler/source_import_qmt.py:3455-3458`；`quantstudio/strategy_compiler/orchestrator.py:120-145`（写盘 fail-closed，新树实测） | 静态夹具验证首行 `#coding:gbk` 与 GBK 可编码；写盘失败 fail-closed；不产生 CRLF/BOM |
| ContextInfo 回滚/重置 | `docs/qmt/inner-api/02-使用须知.md:24`；`docs/qmt/inner-api/06-系统函数.md:8`；`tests/qmt_stub.py:605-608`（桩跨 bar 持久化差异自陈） | 静态夹具标记 source `g=C` 风险；JSON/行为断言按「真机未知」记录；不宣称桩绿=真机 |
| 无外部文件 IO / D-30 | `quantstudio/strategy_compiler/source_import_qmt.py:2761` 硬编码绝对路径快照；`:2749-2826` 加载读文件；主树未跟踪历史件 `docs/evidence/qmt-g0-precards-20261127/readonly-facts-2.1.36.0-v1.md:19/26/28/112`（外部路径加载不可/文件存取禁止） | **D-1 · D-30 选用内嵌字节常量**。仅在 `MODULE_HEADER` 定义，默认 `None`（无载荷，沿用 absent 零输出），空路径哨兵不得作文件名，终止发现和自动读取旧本机绝对路径快照。保留原校验、摘要、缓存、首次披露及四处回退，非法类型判 broken，不增注入参数。同步删除 `source_import_qmt.py:2636` 死导入 `import os`，反转旧断言，验证生成头无 `import os`、无 `open(` 且运行期文件调用为零；QMT 内置禁外部路径/文件存取引入数据 |
| `get_market_data_ex` 文档锚点 | `docs/qmt/inner-api/07-行情函数.md:81/96-102/120-121/1581`；`docs/qmt/inner-api/07-行情函数.md:3181/3190/3225`（`get_divid_factors`）；`docs/qmt/inner-api/08-交易函数.md:88`（`quickTrade`）；`quantstudio/strategy_compiler/templates/qmt_daily.py.j2:102/109`；`quantstudio/strategy_compiler/source_import_qmt.py:1086/1109/1158`、`:617`（M5 待实测） | 静态夹具按文档锚点核对参数/端点/count/quickTrade 语义；端点含否/末根/窗口保持真机未知；C5 真机只读打印核对 |
| 历史 QMCH-03 v5 T+1 | `docs/evidence/qmch-fee-probe-conclusion-20261022.md:54-68`；`knowledge/registry.md:148`；`docs/ISSUES.md:271`（历史背景） | **T+1 与本地一致、无漂移；待裁占位移除**；C2-P0 纳入 T+1 行为测试矩阵（静态/夹具，不冒真机） |
| 八条静态 WARN | `quantstudio/strategy_compiler/source_import_qmt.py:81-98`；`quantstudio/strategy_compiler/portability_rules.py:646-671`；`tests/test_qmt_behavior_warns.py:25-27/55-193` | 八条 WARN 未覆盖行为层，全部纳入 C2-P0 测试矩阵；测试只证静态触发/声明，不证行为等价 |
| 舱二容差/标杆 | 父 `spec v2.2` §4.1 AC3 无新基线/容差；蓝图 §6.2 推荐甲（后置）；2.1.36.0 历史件主树未跟踪 | 后置；不新立阈值；2.1.36.0 真机只读另批 C5；未批不连客户端 |

### 5.6 17 字段、四态与默认（冻结不变，`SPEC-CONV-RECON-001` 约束）

| 序号 | 字段（`quantstudio/ptrade_deploy/handoff_manifest.py:53-71` 实测顺序；父 `spec v2.2` §5.1） | 本子规范处理 |
|---|---|---|
| 1 | `artifact_id` | 复用；禁止自指 |
| 2 | `ptrade_backtest_path` | 复用；受 PathPolicy 源根限制 |
| 3 | `ptrade_backtest_sha256` | 复用；64 位小写 hex |
| 4 | `alignment_report_path` | 复用；真实报告 |
| 5 | `alignment_verdict` | 复用；仅 `PASS`/`DEGRADED`/`FAIL`/`UNKNOWN`；`FAIL`/`UNKNOWN` 阻断，`DEGRADED` 不视为通过 |
| 6 | `spec_ref` | 复用；与活跃版本匹配；v1.0/v2.0 双锚切换另批 |
| 7 | `source_commit_sha` | 复用；真实 40 位 commit |
| 8 | `alignment_basis` | 复用；含时间窗/基准/口径 |
| 9 | `equiv_report_path` | 复用；非自指受管外部件 |
| 10 | `equiv_report_sha256` | 复用；64 位小写 hex |
| 11 | `contract_table_sha256` | 复用；契约表 LF 归一哈希 |
| 12 | `transform_policy` | 复用；受控枚举成员 |
| 13 | `source_strategy_sha256` | 复用；原始策略 hash |
| 14 | `db_path_requested` | 复用；请求库路径 |
| 15 | `db_path_used` | 复用；实际库路径（无未批回落） |
| 16 | `producer_commit` | 复用；真实 commit |
| 17 | `created_at` | 复用；ISO 8601 带时区 |

边界声明：公共 `v1.0` 允许的两个可选兼容键（`source_strategy_path`、`db_fallback_reason`）不算第 18 必填；不增删/重排 17 必填；四态与报告一致性不变；`require_handoff_manifest` 默认仍为 `False`（`quantstudio/ptrade_deploy/runner.py:221`），受管模式由可信入口强制 `True`（`quantstudio/ptrade_deploy/runner.py:268`）；新树已含 `quantstudio/ptrade_deploy/managed_consumer.py:27/147/368/396` 与 `quantstudio/ptrade_deploy/handoff_manifest.py:1013/1076/1187`，本子规范只读引用、不改默认/不宣称已验收。

### 5.7 夹具、反例与三端负向测试（`SPEC-CONV-FIXTURE-001`；L3 草案提案）

1. **独立预期**：每个 fixture/断言预期由测试内按规格独立构造，禁止导出被测壳层/实现同一对象自证；不把桩/静态当真实平台通过。
2. **C2-P0 范围**：PTrade 优先（3.5/3.11/f-string/`feature_version` 静态反例、滑点默认差异、W5 对账字段与 UNKNOWN/FAIL、PTrade 缺逐笔价）；QMT 首期静态夹具（3.6.8/GBK/ContextInfo/无文件 IO/八条 WARN/T+1/D-30 mock/`get_market_data_ex` 文档锚点）；source 路径前视反例；W4 空 CSV/残余 R1/R2 测试计划。
3. **反例清单**（不改阈值）：补 0、刚好阈值、超最小精度单位、单日尖峰、持续偏移、缺日、错码同数量、不同基准、空集/双端空、重复键、非有限值、初值非正、两位百分比显示区间、缺逐笔证据、PTrade 平台返回形态差异；每例须修前/应红可证伪，不因不通过调阈值。
4. **三端**：W5 行为 parity `>=3` 硬验收（独立预期、防同源）；W1/W5 既有豁免不替代覆盖；静态清单新分母 `uncovered=0`、`exit 0`；不硬改总数。
5. **本轮不执行**：C1 不创建/运行项目测试；以上均为未来获批后的夹具计划，证据落树外。

### 5.8 七类边界语义（覆盖复权/竞价/涨跌停/停牌/一字/新股/费用/无前视；引用既有规则，不新造阈值）

> 本节落实 `SPEC-CONV-EDGE-001`：七类边界语义逐项覆盖蓝图与父 `spec v2.2` 列举的复权、竞价、涨跌停、停牌、一字、新股、费用、无前视全部语义项；只引用既有规则/实测锚点，不新造或放宽数值阈值；C2-P0 按 §5.7 逐项建可证伪夹具/反例，真机未知保持 UNKNOWN。

| 类 | 边界语义（覆盖列举语义项） | 既有规则/实测锚点（新树；不新造阈值） | C2-P0 验收要求（`AC-CONV-EDGE-01`） |
|---|---|---|---|
| 1 复权/除权 | 前复权/后复权/不复权、除权日事件、股票/ETF 现金分红与送股/合并；不得把复权价差误归因于选股或成交 | 父 `spec v2.2` §4.1/§4.2/§4.5；`docs/qmt/inner-api/07-行情函数.md:122`（`dividend_type` 枚举）、`:3181/3190/3225`（`get_divid_factors`）；既有转换/回测锚点见 §4.2 GAP-CONV-01/02/03/04 | 复权窗口/除权日/ETF 与股票分红夹具；固定输入与哈希；缺证或不一致=UNKNOWN/FAIL；不改本地复权默认 |
| 2 集合竞价与 bar 内撮合 | 开盘/收盘集合竞价（09:25/09:30）与 bar 内撮合顺序；本地/桩无竞价队列时须披露近似，不得把 09:31 首根当 09:30 竞价；PTrade 缺逐笔成交价时按 §5.3 判 UNKNOWN/FAIL | 父 `spec v2.2` §4.2 AC3；`docs/qmt/inner-api/08-交易函数.md:88`（`quickTrade` 触发语义）；`tests/qmt_stub.py:402`（桩无费用/滑点/撮合延迟建模） | 09:25/09:30/09:31 边界样本与 bar 内顺序反例；明示近似/真机未知；不改撮合默认、不新造容差 |
| 3 涨跌停 | 主板/创科/北交/ST 档位与涨跌停拒单；QMT 回测不拦封板属已声明行为差（WARN）；不得把封板可成交差异静默当对齐 | `quantstudio/strategy_compiler/source_import_qmt.py:81-98`（八条 WARN 声明含 `QMT-LIMIT-BOARD-FIDELITY`）；`quantstudio/strategy_compiler/portability_rules.py:646-671`（八条行为差异规则表） | 各板块/ST 档位与封板两侧夹具；WARN 声明≠行为等价；真机未知标 UNKNOWN |
| 4 停牌/一字 | 停牌（`InstrumentStatus>=1` 等）与一字板零成交：不得默认可成交或可卖出；缺量价证据按 UNKNOWN/FAIL；QMT 当前快照无历史 PIT 的漂移须明示 | `quantstudio/strategy_compiler/source_import_qmt.py:1556`（HALT 判据）、`:1581`（`InstrumentStatus` 读取）；`tests/qmt_stub.py:292`（桩停牌/退市可控面仅近似）、`:605-608`（桩跨 bar 持久化差异） | 停牌/一字板零成交/买不进卖不出夹具；历史 PIT 漂移反例；不新造阈值 |
| 5 新股 | 新股前 N 日不设/不同涨跌幅与上市日约束；不得按普通老股默认档位推断；上市日缺失或不确定按 UNKNOWN/FAIL | 父 `spec v2.2` §4.2（新股/次新/上市日边界）；现有 `shared_ashare_rules`/引擎无新股上市日分支的事实见 §4.2 GAP-CONV-01/02/03/04 与 GAP-CONV-14 | 新股上市首日/前 N 日/无涨跌幅夹具；上市日缺失=UNKNOWN；不改既有规则、不新造数值 |
| 6 费用/成本 | 佣金（含最低佣金）、印花（卖出且跨 2023-08-28 分段）、过户费、滑点（PTrade 文档默认 0.1 vs 本地 0.0）、最小手数/整手/零股/ETF；差异为 WARN/文档对照，不得静默归因 | `knowledge/platform/ptrade/01-API文档主页/001-page.md:1324`（默认滑点 0.1）；`docs/strategy_toolbox.md:89`；`quantstudio/backtest/ptrade_api.py:805/813`；`quantstudio/backtest/backtest_engine.py:227/233/242`；`quantstudio/strategy_compiler/source_import_qmt.py:81-98` | 费用/印花跨段/滑点默认/整手零股/ETF 参数夹具；显式设置与默认差异披露；不改默认、不新造阈值 |
| 7 无前视窗口 | 日线/分钟 `include` 语义、`data[code]` 分钟合成、`get_index_day_bar` 白名单与 source 路径前视扫描；详见 §5.9 | `quantstudio/strategy_compiler/orchestrator.py:276`（spec 路径接 `scan_lookahead`）、`:413-654`（`orchestrate_source` 未接）；`quantstudio/strategy_compiler/source_import.py:5637`（`get_index_day_bar` shim `include=True`）、`:295`（分钟合成 bar）；`quantstudio/backtest/ptrade_api.py:1491`（`get_history` 签名）；`quantstudio/strategy_compiler/validators/scan_lookahead.py:48`（10 项高危 BLOCK 扫描） | source 前视负向/白名单反例（§5.9）；不得泛化放行 `include=True`；不把 spec 路径门禁当 source 已覆盖 |

### 5.9 source 路径前视与 `get_index_day_bar` 白名单边界（`SPEC-CONV-EDGE-001` / `SPEC-CONV-FIXTURE-001`）

1. **现状事实（新树实测）**：`quantstudio/strategy_compiler/orchestrator.py:276` 仅在 spec 路径 `orchestrate` 调用 `scan_lookahead`；`:413-654` 的 `orchestrate_source` 未调用；`quantstudio/strategy_compiler/validators/scan_lookahead.py:48` 的 `scan_lookahead` 覆盖 10 项高危且全判 `BLOCK`。`quantstudio/strategy_compiler/source_import.py:5637` 的 `get_index_day_bar` shim 显式 `include=True`（日线收盘路径/profile 判定输入，父 `spec v2.2` §4.2）；`:295` 为分钟合成 `_qs_synth_minute_bar_from_data(code, df)`；`quantstudio/backtest/ptrade_api.py:1491` 为 `get_history` 签名（默认 `include=False`）。
2. **白名单边界（只立规范，不新造阈值）**：
   - 允许：仅 `get_index_day_bar` 在其既有的日线收盘路径/profile 与已登记生命周期入口内使用 `include=True`；该 shim 继续受既有生命周期/profile 门禁约束；不得把 `include=True` 泛化到普通 `get_history`、其他 API 或未知上下文。
   - 禁止/必须阻断：source 产物中白名单外的 `include=True`、`before_trading_start` 或回调读取未来 `data`、`get_price`/`get_history` 未按窗口守卫读取当前 bar、以及把 spec 路径已接 `scan_lookahead` 当 source 已覆盖；缺失或不确证情形记 UNKNOWN/FAIL，不补零、不放行。
   - 分阶段：C2-P0 建 source 路径前视反例与白名单测试（独立预期、修前/应红可证伪）；C3 获批后把 `scan_lookahead` 覆盖到 source 转换产物并维护显式白名单（只对既有 `get_index_day_bar` 例外放行，不新增例外）；均不新增数值阈值。

### 5.10 永久验收标准定义表（`AC-CONV-*` 18 项；`SPEC-CONV-*` 四组，L3 草案提案）

| AC 编号 | 验收标准（逐条） | 判据/证据要求 | 对应任务/阶段 |
|---|---|---|---|
| `AC-CONV-RECON-01` | 对账字段全集与缺失/异常语义逐项落地：选股/信号、逐笔信号/委托/成交、曲线、指标、交接/部署一致性；缺失、重复键、非有限值、缺精度、初值非正、版本或库不明=UNKNOWN，确定违规=FAIL；缺项不补零/不插值/不按交集删日 | §5.2 表格逐项可核；每项语义在 C2-P0 有独立预期夹具/反例且红/绿可证伪；证据树外保存命令、断言、哈希与结果 | W-CONV-01；C1/C2-P0 |
| `AC-CONV-RECON-02` | 正式 W5 只认 `SPEC-W5-TOL-001` 三维与 `e2267` 三标杆（CANSLIM、周频小市值、tech_etf）；三策略全维通过且无 UNKNOWN/FAIL 才正式通过；逐笔证据缺失（含 PTrade 平台缺逐笔成交价）即不通过（FAIL/UNKNOWN 阻断，不得改判 PASS）；旧 `0.5%`/`0.005 元` 仅诊断 | §5.1–§5.3 可核；历史锚点 `docs/evidence/dual-end-alignment-final-report-20260827.md:40-42`、`scripts/align_diff_report.py:26-27`、`quantstudio/strategy_compiler/validators/compare_roundtrip.py:107/118`；正式实施/验收另批窗口证据 | W-CONV-05；C1/C2-P0（仅冒烟）/正式另批 |
| `AC-CONV-RECON-03` | P0 合成冒烟必须显式标注 `P0_SYNTHETIC_SMOKE`，不替代正式样本/正式验收；P0 可报「工程冒烟通过」但不得写「正式 W5 通过」「阶段 1A 收敛」；正式验收仍回 `e2267` 三标杆 | §5.3 可核；所有输出/报告/台账/口径标注一致；证据树外留存标签与前后结果 | W-CONV-05；C1/C2-P0 |
| `AC-CONV-RECON-04` | 17 字段、四态、默认与双锚冻结不变：`quantstudio/ptrade_deploy/handoff_manifest.py:53-71` 17 必填顺序、`:33-34` 四态、`:30` 公共默认 v1.0；`quantstudio/ptrade_deploy/runner.py:221` `require_handoff_manifest=False`、`:268` 受管强制 True；`quantstudio/ptrade_deploy/managed_consumer.py:27/147/368/396` 四锚实际归属；`quantstudio/ptrade_deploy/handoff_manifest.py:1013/1076/1187`；`PASS` 仅 T1 全维通过且无 UNKNOWN/FAIL，`DEGRADED` 不视为通过，`FAIL`/`UNKNOWN` 阻断；不增删/重排 17 字段、不暗增第 18 字段、不改默认 | §5.6 与实测锚点逐项可核；四锚实际行内容与 `managed_consumer_anchors_verified.txt` 一致；不改报告 schema/默认；只读引用未验收 | W-CONV-01/W-CONV-03；C1；未来 C4 另批 |
| `AC-CONV-EDGE-01` | §5.8 七类边界语义（复权、竞价、涨跌停、停牌、一字、新股、费用、无前视）逐项覆盖全部列举语义，引用既有规则与实测锚点，不新造或放宽阈值 | §5.8 七行逐项存在且每项有语义/既有规则/C2-P0 验收要求；C2-P0 夹具逐项映射 | W-CONV-03；C1/C2-P0 |
| `AC-CONV-EDGE-02` | QMT 首期只做内置约束静态夹具（Python 3.6.8/GBK/ContextInfo/无外部文件 IO）与 `get_market_data_ex`/`get_divid_factors` 文档锚点；不接真机、不新立舱二容差/标杆、不宣称真机已核 | §5.5 与 §5.8 可核；文档锚点 `docs/qmt/inner-api/13-相关说明.md:8`、`docs/qmt/inner-api/07-行情函数.md:81/96-102/120-121/1581/3181/3190/3225`、`docs/qmt/inner-api/08-交易函数.md:88`、`docs/qmt/inner-api/02-使用须知.md:24`、`docs/qmt/inner-api/06-系统函数.md:8`；C2-P0 静态夹具与 mock 结果 | W-CONV-03；C1/C2-P0/C5 |
| `AC-CONV-EDGE-03` | D-30 `quantstudio/strategy_compiler/source_import_qmt.py:2761` 硬编码绝对路径快照按 §5.5 e5456-D1 改为内嵌常量，默认无载荷；不得在 QMT 运行期读外部绝对路径 | §5.5 D-30 条款可核；C1 不改码；C2-P0 mock/静态反例；C3 另批实施与独审证据 | W-CONV-03；C1/C3 |
| `AC-CONV-EDGE-04` | PTrade 3.5/3.11 双轨：C3 获批后 `quantstudio/strategy_compiler/validators/validate_ptrade_portability.py:435` 增 3.5/3.11 `ast.parse(feature_version=...)` 与 f-string 等静态规则；`set_slippage` 文档默认 0.1 vs 本地 0.0 显式披露、不擅改默认；文档锚点 `knowledge/platform/ptrade/01-API文档主页/001-page.md:88/1324/1760/1804/1834` | §5.4 逐项可核；C1 登记/测试计划；C2-P0 静态/文档/参数夹具；C3 才改码；C5 真机只读读数；不新造阈值/不改默认 | W-CONV-02；C1/C2-P0/C3/C5 |
| `AC-CONV-EDGE-05` | source 路径无前视与 `get_index_day_bar` `include=True` 白名单边界：`orchestrate_source` 未接 `scan_lookahead`（`quantstudio/strategy_compiler/orchestrator.py:276/413-654`）；`quantstudio/strategy_compiler/source_import.py:5637` `include=True` 仅明示例外；只有文档化生命周期/profile 放行，其他 `include=True`/`data[code]`/`before_trading_start` 绕过须阻断或 UNKNOWN；不得泛化放行 | §5.9 逐条可核；C2-P0 source 前视反例/白名单测试独立预期；C3 才改码；证据树外留红/绿与哈希 | GAP-CONV-09/W-CONV-03；C1/C2-P0/C3 |
| `AC-CONV-EDGE-06` | 历史 QMCH-03 v5 T+1 与本地一致、无漂移，待裁占位已移除；八条静态 WARN 与 T+1 行为覆盖未闭环，全部纳入 C2-P0 测试矩阵；不宣称真机复测 | §5.5 与 §4.2 GAP-CONV-06 可核；`docs/evidence/qmch-fee-probe-conclusion-20261022.md:54-68`、`knowledge/registry.md:148`、`quantstudio/strategy_compiler/source_import_qmt.py:81-98`、`quantstudio/strategy_compiler/portability_rules.py:646-671`、`tests/test_qmt_behavior_warns.py:25-27/55-193`；C2-P0 测试矩阵 | W-CONV-04；C1/C2-P0 |
| `AC-CONV-FIXTURE-01` | C2-P0 夹具/断言独立预期（不导出被测对象自证）、修前/应红可证伪、离线可复算、零生产源码改动；逐缺口有「缺口→fixture→断言/反例→红/绿」清单 | §5.7 与各 GAP 行可核；证据树外保存 fixture、独立预期、修前红/修后绿、变异/反例与命令退出码；不以桩/静态当真实平台通过 | W-CONV-01/W-CONV-03；C2-P0 |
| `AC-CONV-FIXTURE-02` | PTrade 优先：C2-P0 先落 PTrade（W5/W2）3.5/3.11/f-string/`feature_version` 静态反例、滑点差异、W5 对账字段/UNKNOWN/FAIL、PTrade 缺逐笔价；QMT 首期静态同级且不替代正式；PTrade 优先不改变写锁顺序 | §5.4/§5.7/§8 与 §4.3 W-CONV-02 可核；C2-P0 清单顺序/独立预期/红绿证据；QMT 与 PTrade 分列 | W-CONV-02；C2-P0 |
| `AC-CONV-FIXTURE-03` | QMT 首期静态夹具覆盖 Python 3.6.8/GBK/ContextInfo/无文件 IO/八条 WARN/T+1/D-30 mock/`get_market_data_ex` 文档锚点；舱二容差/标杆后置；2.1.36.0 真机只读 C5 另批 | §5.5/§5.8/§5.9 可核；C2-P0 静态夹具清单与 mock；C5 另批窗口；不宣称真机/舱二对齐 | W-CONV-03/W-CONV-04；C2-P0/C5 |
| `AC-CONV-FIXTURE-04` | 三端同源/负向：W5 行为 parity `>=3` 硬验收（独立预期防同源），W1/W5 既有豁免不替代覆盖；`config/three_end_parity_inventory.json` 新分母 `uncovered=0`、`exit 0`，静态历史数/旧豁免不替代行为测试 | §5.7/§6 可核；`config/three_end_parity_inventory.json:80-129/515-521/691-699`；C2-P0/C3 另批补测；W5 行为 parity 缺项阻断 | W-CONV-06；C1/C2-P0/C3 |
| `AC-CONV-DRIFT-01` | 防漂移机检脚本计划 B1–B11 逐项齐备（基线与端点、写集白名单、文档/哈希、SPEC/17 字段冻结、红线哨兵、R1–R15、结构、测试/等价、三端/清单、交接/受管、跨仓/同步）；本子规范只立计划/证据，脚本另批 | §7.3 B1–B11 表逐项可核；本子规范与各文档零越界；脚本未提前创建/运行；证据树外留计划与未来执行记录 | W-CONV-07；C1/未来 |
| `AC-CONV-DRIFT-02` | 基线/选择器/行号全量实测留痕：新树 `c04344fb` 重跑 v2 选择器 `551` 路径/`228,061` 行（旧 `542`→新 `551`、新有旧无 9、交集行数变化 25、旧有新无 0）；旧行号禁用；主树未跟踪 40 条单列不并入新树基线；全部行号引用 0 错、实测语义可核 | §4.4/§7.4 与树外底账可核；`selector_ledger_c04344fb.md`、`baseline_delta_selector.md`、`anchors_cited.md`、`anchors_measured.md` 逐项复算；新旧快照/哈希一致；主树 76e9b6d7 HOLD 前后哈希不变 | W-CONV-07/GAP-CONV-12；C1 |
| `AC-CONV-DRIFT-03` | R1–R15 凭据扫描全零命中（只报计数、不输出命中值）；三文档纯 LF/UTF8 无 BOM/尾空白 0/无 EOF 多空行、结构 H1/围栏/表格列数一致；所有 diff/replay 用 `git -c core.autocrlf=false`、`apply --check --whitespace=error-all` rc0 且逐字节一致；MANIFEST 全量复算 0 不符；父正本/r1 包零写零漂移 | §7.4 可核；`doc_structure_result.txt`、`credential_scan_result.txt`、`complete_diff_replay_check.txt`、`r1_complete_diff_replay_check.txt`、`MANIFEST-SHA256.txt` 逐项复算；受保护基线既有文件不动（O-1） | W-CONV-07；C1/r2 |
| `AC-CONV-DRIFT-04` | 写集/串行/四零/占用/父正本保护：仅隔离树原三文档可写（非主树）；父正本与 r1 包零写零漂移；主树 HOLD `76e9b6d7` 前后一致；Item9 `W1`/`W5`/`W2`/`W4` 唯一写者串行；Item53/95 Phase2 前总控定写集顺序；SOP 仅 QMT 内置约束、水位仅本地 DuckDB 复权只读；四零/占用声明齐备 | §2.3/§3.1/§3.2 与树外基线/after 证据可核；`r2_baseline_before.*`、`r2_*_after.*`、`four_core_status.*`、`occupancy_current.*`；父正本三件与 r1 包全文件哈希前后一致；越界即停 | W-CONV-08；C1/r2 |

### 5.11 C4-TEST-ALIGN 测试对齐批登记（`v1.0.2` L2 PATCH；不新增/不放宽阈值）

> 本小节只登记范围、写集、报告契约与既有证据边界；`SPEC-W5-TOL-001` 数值阈值、`SPEC-W5-RES-001` 三标杆集、§5.1 17 字段、四态枚举与默认均原样不变。三标杆 `e2267`（CANSLIM、周频小市值（三层止损）、tech_etf MVO）为既定前提，非待裁（勘误 E-5）。

1. **授权与阶段关系**：持有人 Item 172 `e5906`（2026-12-30）批准 D2/D3（均选推荐项 1）：先 `C4-0` 规范登记 + 建 `C4a`/`C4b` 离线工具 → 实跑 T1 暴露真实缺口后按需小修转换器复跑 → 再进 T2 真平台回测对账（仅平台回测/模拟测试环境，零实盘资金、不发实单、不改账户/开关）。
   - **C-3 · T2 与 C5-REAL-PROBE 关系**：T2 即 §8 既有 `C5-REAL-PROBE`（`e2267` 3 策略真机复算）的可执行落地，`T2 ⊂ C5-REAL-PROBE`；C5 保留为真机里程碑伞，不另立并行里程碑。T2 仍须按 §8 `C5-REAL-PROBE` 取得明确平台窗口、授权与独立审核，未批不连客户端/平台。
   - **T1/T2 关系**：T1 为离线三标杆端到端实战与主人可读验收包（不连平台/网络/生产库）；T2 为真平台回测对账（仅平台回测/模拟测试）。T1 暴露的转换器框架缺陷（如 CANSLIM 17 处 f-string 触发 F-1/F-2/F-3 双轨门）走 `C3-FOLLOWUP` 另案小修后复跑，不塞入 C4 写集。
2. **C-1 · `tech_etf` 排名/权重日志抽取（R1 更正）**：CANSLIM（`log.info(f'FUN ...')` 仅计数）与周频三层（`QS_FUNNEL_AUDIT`/`QS_REBALANCE_AUDIT` 仅计数、`QS_STOP_AUDIT` 仅退出清单）在现行基线不打印完整选股清单；`tech_etf` 源码 L347–349 打印全池完整评分排名（`code=score, ...`，前 `top_n` 即 `selected`）、L412–413 打印逐标的「目标权重 %.3f 市值 %.0f」，且本地经 `ptrade_api.py:75` `LogWrapper` → stderr、平台 `Log.txt` 亦可取得。`C4a` 的 `scripts/w5_platform_reconcile.py` 必须内置 `tech_etf` 评分排名与目标权重日志抽取器（双端同解析器），使 `tech_etf` 的 W5 逻辑/选股维度可在 T2 正式判定；日志缺失、重复/乱序或权重行不完整时按 `UNKNOWN` 阻断，不得反推/补零。该抽取器只读日志，不改引擎/转换器/策略。
3. **C-2 · CANSLIM 与周频三层止损结构性缺证**：现行基线无任何生产代码导出 `logic_trace`/`decisions.csv`（`result_exporter.py:13-16` 仅导出 `config.csv`/`trades.csv`/`daily_stats.csv`/`benchmark.csv`，另含 `ptrade_metrics*`/`round_trips.csv`；全树 grep 仅 `compare_roundtrip.py` 消费 `logic_trace`/`decisions.csv`），且两只策略日志不打印选股集合；在 C4 现行写集与策略源码冻结红线下，这两只的 T2 正式 W5「逻辑与每日选股」维度**必然**触发 `UNKNOWN` 阻断（非「可能」）；T2 对它们仍照常输出可运行性、静态、成交/曲线/指标维度与工程诊断，但不得改判 `PASS`。若需正式通过，须经主人另批补证包（本地 `decisions` 导出 + 转换器注入选股日志，涉引擎/转换器核心改动，属另案 L2、独立写锁与独审），本批不自行改规范放宽缺证规则。
4. **C4-TEST-ALIGN 精确写集（均须另批隔离树实施；本批只登记）**：
   - `C4-0`（文档批，本候选）：`docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`、`未完成与独立登记清单.md`；`总方案.md` 不动（L2 PATCH 不改范围/里程碑总表）。
   - `C4a`（对账与正式判定核心，5 文件白名单，详见树外 `C4a_DESIGN.md`）：新增 `quantstudio/strategy_compiler/validators/w5_acceptance.py`、`scripts/w5_platform_reconcile.py`、`config/item172_test_suite.json`、`tests/item172_c2_p0/test_w5_acceptance_formal.py`、`tests/item172_c2_p0/test_w5_platform_reconcile.py`；零修改转换器/引擎/既有校验器/策略/Rust。
   - `C4b`（T1 编排 + 7 段中文 HTML 报告 + E-3 命名清理 + 方案甲勘误最小触碰；主人 Item 172 事件 `e6128` 批准方案甲、独审报告 SHA-256 `ec81755a44eebc7733e03298171195ba3571155b5973b22e8e6c5044a18bdabb`；精确 9 文件写集＝新增 3：`scripts/item172_conversion_acceptance.py`、`scripts/item172_acceptance_report.py`、`tests/item172_c2_p0/test_item172_t1_acceptance.py`；最小触碰 6：`tests/test_qmt_instrument_snapshot.py`（仅函数改名 `test_broken_read_failure_directory_path` → `test_broken_read_failure_payload_not_bytes`，零行为/断言改动）、`tests/item172_c2_p0/test_three_end_parity_and_drift_meta.py`（仅函数改名 `test_three_end_w5_behavior_parity_gap_xfail` → `test_three_end_w5_behavior_parity_gap_closed` 与 `_SPEC_V100_TO_V101_LINE` 行号锚点）、`docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`（§0.1 两空行 + §0.2 勘误回填台账行 + 本行写集登记）、`docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md`（`U-CONV-19` 回填 + `U-CONV-26` 追加）、`quantstudio/strategy_compiler/validators/w5_acceptance.py`（勘误 #3 冻结 `rules_ok`，依据 `w5_acceptance.py:294-295`）、`scripts/w5_platform_reconcile.py`（勘误 #4 可选 `--generated-at`））。
   - 禁写红线：策略源码 `quantstudio/backtest/strategies/**`、`ptrade/**`；全部 `.rs`/Path B 产物；转换器核心 `source_import*.py`/`render*.py`/`validate_ptrade_portability.py`/`scan_lookahead.py`/`orchestrator.py`（T1 暴露框架缺陷走 `C3-FOLLOWUP` 另案）；`scripts/align_diff_report.py`/`compare_roundtrip.py`/`ptrade_log_parse.py` 只读复用不改；`C4-SYNC-CONSUME`/主树同步/交易仓隔离 HOLD 另批。
5. **T1/T2 报告契约**（沿用规划 `01_test_stages_and_acceptance_plan.md` 与 `02_scope_and_spec_delta_assessment.md`；勘误 E-4 已修正：`scripts/align_diff_report.py` 旧 `residual_pct<0.005` 位于 `:204-206`，`TOL_NAV=0.005` 位于 `:26-27`，与 `quantstudio/strategy_compiler/validators/compare_roundtrip.py:107/118` 均仅诊断）：
   - T1：3 标杆×双目标 6 格；PTrade 静态+3.5/3.11 双轨+source 前视+影子容差 0；QMT 仅静态（Py3.6/GBK/无文件 IO/API 白名单/8 WARN+T+1）并显式标注「QMT 真平台未运行（待 T2）」；输出 7 段中文自包含 HTML 报告 + `acceptance.json` + `tables/` + `evidence/MANIFEST-SHA256.txt`；不得写「正式 W5 通过」。
   - T2：固定窗口 `2026-07-01~2026-07-31`、初资 `100,000`、基准 `000300.SS`、前复权、佣金 `0.00035`/最低 `5` 元、卖印花 `0.0005`（2023-08-28 后本地实际）、过户 `0.00001`、滑点显式 `0.0`；输出正式 W5 四态判定 + 工程诊断单；退出码 `0=PASS`、`1=FAIL`、`2=UNKNOWN/BLOCKED`、`3=输入/环境错误`，任一非 0 保留原证据不得重跑刷绿。
   - QMT 无既有数值容差，不新设阈值；仅运行/静态/诊断，不得宣称 QMT 数值对齐通过。新增任何阈值/新 verdict 语义/放宽缺证规则须按三段制走 `v2.0.0`（MAJOR，L3）并同步父规范/总方案。

## §6 三端同源与 parity

1. **同一内核、三端薄壳**：CLI（`qs-compile` 等）、PyQt（`quantstudio/gui/`）、Web（`quantstudio/web/`、`webapp/`）调用同一内核；禁止两套实现导致行为分叉；W4 仅 CLI 豁免；智能体模块不属于三端范围。
2. **入口映射（实测清单）**：`config/three_end_parity_inventory.json:80-129`（`w5_ptrade_convert`：`kernel_anchors` `orchestrator.py`/`source_import.py`，CLI `qs-compile`，PyQt `ptrade_export_tab.py`，Web `api/ptrade_convert.py`/`ptrade_convert_svc.py`/`ptrade_convert_child.py`，`behavior_test_refs=[]`、`known_gaps=["W5_CONVERT_BEHAVIOR_EXEMPT"]`）；`:131` 起 `w2_ptrade_deploy`；`:691-699` 行为 parity 基线四域 4/3/3/4/最少 3。
3. **豁免与触发**：`config/three_end_parity_inventory.json:515-521` `W5_CONVERT_BEHAVIOR_EXEMPT` 触发条件=解除 `quantstudio/gui/tabs/ptrade_export_tab.py` 的 M 保护合入 main 或启动 M3 W5 收敛提案；阶段 1A 启动即触发补 `>=3` 条 W5 行为 parity（硬验收，缺项阻断）；`W1_CONVERT_BEHAVIOR_EXEMPT`（`config/three_end_parity_inventory.json:506-512`）同口径；豁免≠覆盖。
   **e5456-D3 · C3 首批**　移除清单 W5 的 `known_gaps` 豁免引用和 `W5_CONVERT_BEHAVIOR_EXEMPT` 登记，保留 W1。同步修订 `scripts/check_three_end_parity_inventory.py` 与反例，行为分母新增 `w5_ptrade_convert=3`（正常双轨、前视阻断、3.5 语法阻断），每例均以同输入同参数跑 CLI、PyQt、Web，按独立预期核原生回执、结果卡、产物及副作用。引用须唯一、真实可收集且计数一致，缺域、缺例、伪引用、重复或恢复豁免均阻断。严格静态检查另须 `uncovered=0`（`uncovered_count=0`）、退出码 0。
4. **机检与静态边界**：`check_three_end_parity_inventory.py` 差集/分母/行为引用核验；静态 144/147 等历史总数不替代 W5 新分母与行为测试；W5 不修改壳/参数/默认时，验收材料仍须给出三端无变化静态差集与行为测试触发闭环证据。
5. **负向测试**：每共享域至少 3 例独立预期（成功/拒绝/取消或异常），单端注入错误须被捕获；三端实机/无头差异分列，未获批窗口标未启动。

## §7 验证与质量体系

### 7.1 L0–L3 验收门禁（与全局 SDD 铁律对齐；项目门禁叠加）

| 级别 | 触发/定义 | 本轮/各岗允许动作 | 强制门禁/证据 | 防漂移与停点 |
|---|---|---|---|---|
| L0 | 纯只读定位/扫描/纯注释/格式化/无行为变化；本轮按任务要求「仅 C1-SDD L3 草案」在隔离树写三文档+树外证据 | 只读仓 + 只写隔离树三文档/树外证据；不运行项目代码/测试/服务/DB/网络 | 前后 HEAD/status 哈希、三文档哈希/选择器底账/结构/R1–R15 0、diff 可重放、MANIFEST 复算、Pre-Audit | 发现基线漂移/敏感命中/越界写即停；本岗不自我放行 L1+ |
| L1 | 仅全局铁律严格条件全满足的契约内小修或已登记应急开关；数据管线 26-SDD 域另有更严口径 | 仅获批隔离树内最小改码+回归；不得夹带新需求/改标准 | Pre-Audit、修前红/修后绿、账本行位、哈希/写集/R1–R15/哨兵零漂移；策略/Rust/未批路径零改 | 门槛缺一即降级按 L2；不得改 17 字段/阈值/默认/跨仓 |
| L2 | 阈值/配置/排程/向后兼容新增功能/向后兼容表结构增量/运维契约/测试夹具增补（C2-P0 夹具/测试按 L2-Lite 另批呈批） | 先只读评估并写 Spec Delta → 持有人批准 → 隔离 worktree 实施+测试+独审+验收回填 | L2 五步闭环；独立异构审核；`E_iso`/S54/L2-L1/SKIP 差集；三端 parity/清单；写锁/路径白名单；证据平铺+MANIFEST | 未批先改码/调阈值刷绿/越写集即停；同判据连续 2 轮不达标熔断上报 |
| L3 | 架构重构/跨仓边界/范围增删/红线/里程碑/破坏性迁移/17 字段或默认语义变化；**含本子规范 `v1.0.0` 与四个 `SPEC-CONV-*`** | 先同步父总方案+权威 Spec（MINOR/MAJOR）→持有人/总控批准→拆卡→隔离实施；本岗无权自行 | 项目/总规双层审批；跨仓接口/命名/默认/回退；独审异构；全量回归+真机（若需）；终批后父 `spec v2.2 §0.2` 挂接行由同一写者顺序写 | 未批不得拆卡动码；主仓同步/交易仓同步另批；**禁止实际落盘父正本** |

说明：L0–L3 是变更级，不等同 `26-SDD` 巡检层或图调度权限级；数据三道域若触发以 `26-SDD §8` 为准；本子规范不涉数据管线写入。

### 7.2 `E_iso` 与 S54（未来实施门；本轮未运行）

未来任何获批代码批次须在干净 LF `E_iso`（`git -c core.autocrlf=false`；独立物理切片 DB、只读/3A 锁证据）下满足：Layer 1/2 同境，`Fail(L2) - Fail(L1) == ∅`、`SKIP_L2 - SKIP_L1 == ∅`；`S54` 双层 `0 failed/0 errors`；`pytest --collect-only` 0 错误；`PYTHONHASHSEED=0`；证据树外平铺并登记哈希/命令/退出码；不以桩/静态/合成 fixture 替代真实样本或独立审核；不重跑刷绿；不隐藏失败。本轮 C1 仅做文档/证据/静态只读，未运行项目测试。

### 7.3 防漂移机检脚本计划（`SPEC-CONV-DRIFT-001`；L3 草案提案；仅计划，未创建/未运行）

| 检查 | 规则/判据（未来获批隔离树） | 失败处置 |
|---|---|---|
| B1 基线与端点 | HEAD、树 hash、工作树 `status --porcelain=v1 -uall` 原始字节 SHA-256（`GIT_OPTIONAL_LOCKS=0`、`--no-optional-locks`、`-c core.quotepath=false`、`--porcelain=v1 -uall`）与冻结值比对；三层口径分列（状态一致/声明未写/内容哈希） | 任一不一致 → 停报，不重采刷绿 |
| B2 写集白名单 | 实际改动路径精确集合（非 `*` 通配）⊆ 批准写集；`git diff --name-status base..head` 逐条打印；越界即拒 | 越界 → 停止实施、保留现场、总控裁定 |
| B3 文档/哈希 | 三文档 + MANIFEST 逐项大小/行数/SHA-256 复算；清单自身散列另存回报；无自指哈希 | 任一漂移 → 失败；重生成需全量重核 |
| B4 SPEC/17 字段冻结 | 引用版本/SPEC-ID 与父 `v2.2` 一致；17 字段名称/顺序/四态/默认未被修改；新 SPEC-ID 状态只能为草案 | 任改已批契约 → 停；走 L3 |
| B5 红线哨兵 | `git diff --name-only base..head -- quantstudio/backtest/strategies ptrade '*.rs'` 必须为空；禁写 26-SDD/记忆/生产；读写锁声明齐备 | 命中即停；不可豁免 |
| B6 敏感词/凭据 | 规则 R1–R15（见 §7.4）；输出只报规则计数，不打印命中值 | 任一 >0 → 不交付、不提交、清理/上报 |
| B7 文档结构 | Markdown 表每行管道列数一致、围栏成对、H1=1、层级不跳级、UTF-8 无 BOM/LF、无尾空白/EOF 多空行；结构解析器判定 | 结构失败 → 修文档后全量复算 |
| B8 测试/等价门 | 获批后隔离树 `PYTHONHASHSEED=0`、`E_iso`、`pytest --collect-only` 0 错、`S54` 双层 0 failed/0 errors、`Fail(L2)-Fail(L1)==∅`、`SKIP_L2-SKIP_L1==∅`、目标回归与变异 | 任一失败保留原件；同判据连续 2 轮不达标升级 |
| B9 三端/清单 | `check_three_end_parity_inventory` 差集 0/新分母 `uncovered=0`；W5 行为 parity 达标；W1/W5 豁免触发条件命中即补齐；不硬改总数过门 | 不达标阻断；不以历史 144/147 替代 |
| B10 交接/受管 | 17 字段/四态/报告一致；v1.6 受管双锚/extra reject/`DEGRADED` 三端拒绝；不改默认 | 任一违反 → 阻断部署/回退诊断态 |
| B11 跨仓/同步 | 推送后交易仓 `check-drift` 九项 PASS（`pull==0`）、`ci-smoke` 共享层 0 failed/0 errors、入站∩在途=∅、台账/日历回执；本地主仓同步另批 | 未获批/漂移 → 停报，不盲 merge |

### 7.4 结构、敏感词 R1–R15 与交付证据

1. **敏感词规则**（仅扫描规则命中，不输出命中值；对三文档、拟议父补丁、完整 diff、MANIFEST、报告均扫）：R1 AWS AKIA；R2 私钥头；R3 sk/pk 密钥；R4 GitHub token；R5 Slack token；R6 Google API key；R7 凭据赋值（api_key/token/secret/password/passwd/pwd，值长>=8）；R8 Bearer 长 token；R9 数据库 URL 凭据；R10 中文密码/口令/私钥赋值；R11 AWS secret access key 赋值；R12 账号赋值（资金账号/证券账号/account_id/accountID 后跟>=5 位数字）；R13 IPv4:port；R14 邮箱地址；R15 Cookie/Session 赋值。**R1–R15 全部零命中后方交付**。
2. **结构**：三文档 UTF-8 无 BOM、纯 LF、无行尾空白、无 EOF 多空行（单一末尾换行）；H1 恰 1；标题不跳级；围栏成对；所有 Markdown 表每行列数一致；R1–R15 零命中；文件名/路径实测存在；树外 `MANIFEST-SHA256.txt` 全量复算且无自指行。
3. **diff 与重放**：全部 diff/apply 用 `git -c core.autocrlf=false`；`complete.diff` 含新文件、`git apply --check --whitespace=error-all` rc0、对空目录重放后逐字节等于原三文档；受保护白名单仅限新建/改动文件，不改基线既有文件（O-1）；`git diff --no-index --check` 对新建文件仅作辅助（存在差异返回 1、空白错误返回 3，均须空输出），空白门以 `apply --check --whitespace=error-all` rc0 为准；父补丁对原件字节副本验证，不改正本。
4. **Pre-Audit（送独审前）**：基线 SHA/前后状态哈希、写集白名单、`apply --check --whitespace=error-all` rc0、R1–R15 零命中、离线文档/锚点检查 rc0、MANIFEST 全复算；全绿才可送审；本岗不自审、不送审。
5. **四核现状**：路径/分支/HEAD 匹配且非主树；改动仅为隔离树三新文档（未提交、不合并）；证据已全部树外归档且无未归档孤本；无其他进程/终端/worker 占用（仅本任务会话自身）；不执行清树/提交。

### 7.5 本轮 C1 实际执行与限制

- 实际执行：只读规则/父文档/证据/代码；隔离树与主树端点/状态前后快照；v2 选择器重跑全量底账；关键锚点新树实测；三文档写入指定目录；父 §0.2 单行拟议 diff 与树外字节副本重放；离线文档/行号/凭据/Pre-Audit/MANIFEST 复算；四核状态记录。
- 未执行：项目测试/构建/编译/服务/daemon/DB/客户端/真机/PTrade；未联网（无 ls-remote）；未运行任何策略代码；未改父规范/主仓/代码/测试/策略/Rust/记忆；未提交/推送/合并。
- 限制：QMT 2.1.36.0/PTrade 真机行为未知；历史 QMCH-03 证据仅引用未复跑；主树脏态/历史未跟踪件不作为基线；本子规范未获批、未独立审核，任何「建议」需总控/持有人裁定后生效。

## §8 里程碑与分期（P0–P2 / C1–C5）

| 阶段/卡 | 级别与前提 | 目标/交付 | 允许写集（未来须批） | 停点/验收 |
|---|---|---|---|---|
| C1-SDD（本轮） | L3 草案；总控 `e5055` 已批仅草案 | 本目录三文档；四 `SPEC-CONV-*` 提案；父 §0.2 挂接行仅拟议；树外证据/选择器底账/检查 | 仅隔离树三文档+树外证据 | 独立审核/持有人 L3 终批；不改父正本/代码；未批不宣称标准生效 |
| C2-P0（P0 最小闭环） | L2-Lite；依赖 C1 L3 终批；PTrade 优先 | PTrade 3.5/3.11 静态夹具、滑点差异、逐笔字段/UNKNOWN-FAIL、source 前视反例；QMT 首期仅 3.6.8/GBK/ContextInfo/无文件 IO/八 WARN/T+1/D-30 mock 静态夹具；P0 合成冒烟强制标注 | 隔离 worktree 的 `tests/**`、`scripts/` 只读对账适配/文档/`config`（精确白名单另报）；**零生产源码改动**；若需改生产→C3 | 修前红/修后绿（离线）；不触真机/生产；不把 P0 当正式验收；独立审核 |
| C3-CONV-FIX | L2/L3 框架修复；依赖 C1 终批+另批写集/锁/串行 | 已批项：`validate_ptrade_portability` 3.5/3.11 `feature_version`、source 前视门禁、D-30 内嵌常量（§5.5）、ST/新股/一字/停牌/费用/空 CSV/残余 R1/R2 等（按另批） | 隔离树精确白名单（按父 `spec` §§3.3/4.4 与另批提案）；策略/Rust/未批/26-SDD 禁写 | 独审、S54/E_iso/测试/策略零改哨兵；不调阈值；不宣称真机；Item 9 W1/W5/W2/W4 串行 |
| C4-TEST-ALIGN（C4-0/C4a/C4b） | L2 PATCH 登记（C4-0）+ C4a/C4b 工具新增；持有人 Item 172 `e5906` 已批路线（D2/D3 推荐项 1）；依赖 C3 实施 `a2d2d737`；C4-0 落位与 C4a/C4b 隔离实施分别另批；T1 运行与 T2 平台窗口再另批 | C4-0：子规范 `v1.0.2` 与清单增量；C4a：对账与正式 `SPEC-W5-TOL-001` 评估器 + `tech_etf` 日志抽取 + 平台别名 fail-closed 适配器 + 可证伪单测（5 文件白名单见 §5.11）；C4b：T1 编排、7 段中文 HTML 报告、E-3 两测试函数改名（零行为） | 新增文件按 §5.11；隔离 worktree 另批；策略/Rust/转换器核心/引擎/既有诊断脚本零改 | 独审 + 二合一批准卡放行 C4-0 落位与 C4a 实施；C4a/C4b 离线回归 `rc=0`、凭据 0 命中；不改阈值/17 字段/四态/默认；T2 正式判定缺证即 `UNKNOWN` 阻断 |
| C4-SYNC-CONSUME | L2/L3 跨仓/主树同步+受管消费（另批） | 本地主树合法同步最新 tip（当前新树已在 `c04344fb` 对象；父主树仍 HOLD `76e9b6d7`）；v1.6 受管/三端入口与测试回归；17 字段双锚 | 另批批准路径；交易仓零交叉；主仓同步按铁律 14 另批 | 持有人批准+独审+双远端/交易仓门；本岗不做 |
| C5-REAL-PROBE | 真机只读窗口；另批 | QMT 2.1.36.0/PTrade 最小只读核验（版本/ContextInfo/行情窗口/状态/费用/撮合/日志）与 e2267 3 策略 T1 真机复算；QMT 舱二容差/标杆后置另裁 | 仅批准客户端/真机/只读切片；不写生产、不发单、不改开关 | 总控/持有人明确窗口+授权+独审；未知/失败照实记；未批不连客户端 |

- **C3-CONV-FIX 状态（`v1.0.2` 回填）**：首批 17 文件已按 `a2d2d737` 实施并过审提交（见 §0.2 `v1.0.1（实施回填）` 行）；T1 首跑若暴露转换器缺陷（如 CANSLIM f-string 触发 F-1/F-2/F-3 双轨门），走 `C3-FOLLOWUP` 另案小修后复跑，不塞入 C4。
- **T2 = C5-REAL-PROBE 落地（C-3）**：`T2` 真平台回测对账是 `C5-REAL-PROBE` 中 `e2267` 3 策略真机复算的可执行落地（`T2 ⊂ C5-REAL-PROBE`）；C5 保留为里程碑伞，窗口/授权/独立审核要求不变；不另立并行里程碑。
- **排期位（`v1.0.2`）**：`C4-TEST-ALIGN` 位于 P1（`C3-CONV-FIX` 之后）；`C4-SYNC-CONSUME` 仍独立 HOLD 另批；`C5-REAL-PROBE`/T2 位于 P2。
- **P0/P1/P2 相对工期与前置**：P0=C2-P0（C1 终批后相对 2–3 个工作日草案量，不承诺日历）；P1=C3-CONV-FIX 与 C4-SYNC-CONSUME（按批 2–4 个工作日草案量，须写锁/串行/独审）；P2=C5-REAL-PROBE 与长期维护（真机窗口/授权另行排期，舱二后置）。均相对工期、具体日历由总控另定。
- 阶段 1A 正式 W5 三标杆实施/验收另批（PTrade 优先）与 C2-P0 强制标注隔离；C1/C2 不得宣称正式 W5 通过。

## §9 收敛与熔断

1. **问题键与两轮退审**：以「事项ID+验收项/SPEC-ID+根因键」累计正式独审实质 REJECT，上限 2 轮；`Pre-Audit` 机检拦回/`PASS_WITH_ERRATA` 勘误/限流/外部等待不计；同键同包 `NO-DELTA` 不免终验、不自动放行。
2. **退化熔断**：以「事项ID+验收项」按阻断项身份同基线比对；已通过项退化或旧阻断项复发（修 B 坏 A）即熔断；连续 2 轮相邻阻断数净降<=0 亦熔断；由总控呈报，主人裁定最高；不新增自动回滚/改码/生产权限。
3. **停点**：基线漂移、写集越界、R1–R15 命中、敏感值/凭据异常、父正本被写、同问题连续 3 次失败、独审阻断不降、未批先改码、策略/Rust/生产触碰任一项即停报并保留现场；不后台重跑、不重采刷绿。
4. **三行状态灯（`v1.0.2`，2026-12-30）**：① 收敛态 🟢（C4-0 经独立质检审计员（GLM-5.4）`CONDITIONAL PASS`（报告 SHA-256 `ffea6cb2…0b9c3`）并获主人 `e5974` 批准，已在隔离分支 `yangyizhu8/item172-c4-test-align` 单父提交落位；C4a 5 文件隔离实施中）；② 距 Done：C4a 离线回归与 Pre-Audit → C4a 实施独审（核验 K-1/K-2/K-3 与 E1–E5 闭合）→ C4b → T1 实跑 → T2（阻断净变化 0）；③ 当前边界：未合主树、未推送、未合入父规范；C4a 停在提交前待独立审核。

## §10 追溯索引（需求 → 规范 → 永久 ID → 阶段 → 证据）

| 需求/What | 父规范/蓝图依据 | 子规范章节/版本 | 永久 SPEC-ID/AC | 阶段/提交/证据（当前仅草案） |
|---|---|---|---|---|
| W-CONV-01 对账字段/缺失/UNKNOWN-FAIL | 父 `spec v2.2` §4.5 `SPEC-W5-TOL-001`；§5.1；蓝图 §1.2 | 本 `v1.0.0` §5.1–§5.3/§5.6/§5.10 | `SPEC-CONV-RECON-001`；`AC-CONV-RECON-01/02/03/04` | C1 草案；C2-P0 夹具另批；证据 `anchors_measured.md`/`selector_ledger_c04344fb.md` |
| W-CONV-02 PTrade 优先/3.5-3.11/feature_version/滑点 | 父 `spec v2.2` §4.2/§4.5；蓝图 §1.1 | 本 `v1.0.0` §4.2 GAP-CONV-01/02、§5.4、§5.8、§5.10 | `SPEC-CONV-EDGE-001`；`AC-CONV-EDGE-04`；`AC-CONV-FIXTURE-01/02` | C1 登记；C2-P0 静态夹具；C3 才改码；C5 真机只读；无提交 |
| W-CONV-03 QMT 首期静态/D-30/get_market_data_ex/七类边界 | 父 `spec v2.2` §4.1/§4.2/§4.4/§4.5；蓝图 §1.1/§5.2 | 本 `v1.0.0` §4.2 GAP-CONV-03/04/05/09/14、§5.5、§5.8、§5.9、§5.10 | `SPEC-CONV-EDGE-001`；`AC-CONV-EDGE-01/02/03/05`；`AC-CONV-FIXTURE-01/03` | C1 立规范；C2-P0 静态夹具/前视反例；C3 D-30/门禁另批；C5 真机；无提交 |
| W-CONV-04 QMCH-03 v5 T+1/八 WARN | 父 `spec v2.2` §4.1；`docs/evidence/qmch-fee-probe-conclusion-20261022.md:54-68` | 本 `v1.0.0` §4.2 GAP-CONV-06、§5.5 | `SPEC-CONV-EDGE-001`；`AC-CONV-EDGE-06`；`AC-CONV-FIXTURE-03` | C1 定谳登记/移除待裁占位；C2-P0 测试矩阵；无提交 |
| W-CONV-05 正式 W5 三标杆 e2267/逐笔缺证/P0 冒烟 | 父 `spec v2.2` §4.5 `SPEC-W5-TOL-001`/`SPEC-W5-RES-001`；`e2267` | 本 `v1.0.0` §5.3、§8 | `SPEC-CONV-RECON-001`；`AC-CONV-RECON-02/03` | C1 规范；C2-P0 仅合成冒烟（强制标注）；正式验收另批；无提交 |
| W-CONV-06 三端同源/parity | 父 `spec v2.2` §6.1/§6.2、`SPEC-W5-TOL-001 AC-W5-TOL-09`；清单 | 本 `v1.0.0` §4.2 GAP-CONV-08、§5.7、§6 | `SPEC-CONV-FIXTURE-001`；`AC-CONV-FIXTURE-04` | C1 规范；C2-P0/C3 补测；W5 行为 parity >=3 硬验收；无提交 |
| W-CONV-07 证据/防漂移/R1–R15/diff/MANIFEST | 全规第 19/25/26/27/29 条；父 `spec v2.2` §7.7；蓝图 §3.3 | 本 `v1.0.0` §7.3/§7.4 | `SPEC-CONV-DRIFT-001`；`AC-CONV-DRIFT-01/02/03` | C1 本轮离线检查+树外证据；未来脚本另批；报告 `REPORT.md` |
| W-CONV-08 写集/串行边界/交易岗/SOP/水位 | 蓝图 §7.2；全规第 15/16/17/18/29 条；父 `spec v2.2` §3.3 | 本 `v1.0.0` §2.3、§3、§7.1 | `SPEC-CONV-DRIFT-001`；`AC-CONV-DRIFT-04` | C1 声明；未来批前总控登记；无提交 |
| GAP-CONV-09 source 前视 | 父 `spec v2.2` §4.4/§4.5；蓝图 §4.2 | 本 `v1.0.0` §4.2 GAP-CONV-09、§5.9、§5.10 | `SPEC-CONV-EDGE-001`；`AC-CONV-EDGE-05`；`AC-CONV-FIXTURE-01` | C1 登记；C2-P0 反例；C3 才改码；无提交 |
| GAP-CONV-10/11 阶段 1B 与受管现状 | 父 `spec v2.2` §4.4/§5.1/§6.2；新树实测 | 本 `v1.0.0` §4.2 GAP-CONV-10/11、§5.6 | `SPEC-CONV-RECON-001`；`AC-CONV-RECON-04`；`AC-CONV-DRIFT-01` | 只读引用/不冒验收；未来另批；无提交 |
| GAP-CONV-12/13 基线漂移/写集 | 任务基线与本轮选择器实测 | 本 `v1.0.0` §4.4、§2.3、§5.10 | `SPEC-CONV-DRIFT-001`；`AC-CONV-DRIFT-02/04` | C1 登记；前后快照/底账树外；无提交 |
| W-CONV-03/AC 永久定义与边界前视闭环 | 蓝图 §3.1；父 `spec v2.2` §4.1/§4.2/§4.4/§4.5 | 本 `v1.0.0` §5.8/§5.9/§5.10 | `SPEC-CONV-EDGE-001`；`SPEC-CONV-FIXTURE-001`；`AC-CONV-EDGE-01/05`；`AC-CONV-FIXTURE-01` | C1 定义表+七类边界/source 前视小节；GAP-CONV-01/02/03/04/05/06/07/08/09/14 逐项映射；C2-P0 夹具另批；证据树外 r2 检查与底账 |
| 父 §0.2 单行挂接 | 蓝图 §2/§3.1；父 `spec v2.2` §0.2 | 本 `v1.0.0` §0.3 | 本 `v1.0.0` 挂接 | 仅拟议 diff+树外字节副本验证；未写正本；终批后同写者顺序写 |
| C4-TEST-ALIGN / T2=C5 / C3 实施回填 | 父 `spec v2.2` §4.5 `SPEC-W5-TOL-001`/`SPEC-W5-RES-001`；持有人 Item 172 `e5906`；独审 `49c5f523` | 本 `v1.0.2` §0.1/§0.2/§5.11/§8/§9 | `AC-CONV-RECON-02`；C4-TEST-ALIGN 登记 | C3 `a2d2d737` 实施回填；C4-0 经独审 `CONDITIONAL PASS`（`ffea6cb2…0b9c3`）与主人 `e5974` 批准在隔离分支 `yangyizhu8/item172-c4-test-align` 落位（未合主树/未推送）；C4a 隔离实施中（未提交）；C4b 待另批实施；证据 `D:\orca-evidence\quantstudio\item172-e5974-c4a-impl-20261230\`（备料 `D:\orca-evidence\quantstudio\item172-e5906-c4-0-and-c4a-design-20261230\` 只读） |
| T2 统一修复批（Item 172/253/269；v1.0.5） | 方案 v3 `D:\orca-evidence\quantstudio\item172-t2-unified-fix-plan-v3-20270101\UNIFIED_FIX_PLAN_v3.md`；主人 2027-01-01 批准 L2-Heavy v1.0.5 | 本 `v1.0.5` §0.2/§4.5/§5.16/§10 | `SPEC-CONV-QMT-VIEW-001`、`SPEC-CONV-FILTER-BATCH-001`、`SPEC-CONV-FILTER-ONLY-001` | 隔离树实施完成停提交前；证据 `D:\orca-evidence\quantstudio\item172-e7813-t2-unified-fix-impl-20270101\` |

**证据目录（树外，平铺，不设子目录）**：`D:\orca-evidence\quantstudio\item172-c1-sdd-v100-draft-r2-20261230\`；含选择器底账/摘要/差异、锚点实测、父原件字节副本与拟议单行补丁、完整可重放 diff、离线结构/行号/R1–R15/Pre-Audit 日志、四核现状、前后快照、`REPORT.md`、`MANIFEST-SHA256.txt`。

**`v1.0.2` 证据目录（树外，平铺，不设子目录）**：备料包 `D:\orca-evidence\quantstudio\item172-e5906-c4-0-and-c4a-design-20261230\`（`spec_c4_0_candidate.md`、`spec_v101_to_c4_0.diff`、`uncompleted_list_c4_0_candidate.md`、`uncompleted_list_delta.diff`、`C4a_DESIGN.md`、`REPORT.md`、`MANIFEST-SHA256.txt` 与机检回执，只读）；本轮 C4-0 落位与 C4a 隔离实施证据目录 `D:\orca-evidence\quantstudio\item172-e5974-c4a-impl-20261230\`（回执、离线测试日志、凭据扫描、HOLD 零漂移证明、Pre-Audit、`REPORT.md`、`MANIFEST-SHA256.txt`）。
### 5.12 T1-B 硬加固 L2-Lite 小修包登记（Item 172 e6391 / e6469；W-02/W-03/W-04/W-06 + W-08/W-10 口径）

> 说明：本节仅在文件末尾追加登记，不改动 §0.2 既有行、§5.11 既有行及第 281 行锚点；不新增/不放宽 W5 阈值、四态枚举、§5.1 17 字段与三标杆集；不构成正式 W5/T2 结论。

- **基线与隔离树**：基线 `0329d32450da6f981896c2f93adcdf1f581e59ae`；隔离工作树 `D:\orca\QuantStudio\item172-t1b-hardening`（分支 `yangyizhu8/item172-t1b-hardening`）；停在提交前（未暂存/未提交/未推送）。
- **精确写集（6 文件：4 M + 1 新增 + 1 适配）**：
  1. `scripts/item172_conversion_acceptance.py`（W-02 防缺数切片硬预检与假 PASS 人工复核告警；W-04 suite 参数契约强制；W-06 工作树/软链/重解析点/git 树 fail-closed）；
  2. `quantstudio/backtest/ptrade_api.py`（仅 W-03 `_filter_delisted_pit` 显式 db_path，彻底删除相对 `data/quantstudio.db` 回退）；
  3. `tests/item172_c2_p0/test_item172_t1_acceptance.py`（最小适配：合法微型 DuckDB 切片、worker doc 补 6 键与 fake engine cost、c4b_25 写集/禁碰适配）；
  4. 新增 `tests/item172_c2_p0/test_item172_t1b_hardening.py`（W-02/W-03/W-04/W-06 回归 + 合成脏切片对抗快验）；
  5. `docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`（本节追加 + W-08/W-10 口径）；
  6. `docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md`（表尾追加 `U-CONV-28`）。
- **四项核心不变量**：
  - **W-02 防缺数双端 fail-soft 假 PASS**：`validate_shadow_slice` 在 manifest/整库哈希通过后以只读方式打开切片 DuckDB，硬校验 13 核心表存在、关键列齐备、核心表零重复键、评估窗内 SSE 开市日非空且 `stock_daily`/`stock_daily_valuation`/`etf_daily` 评估窗全覆盖、预热段 `stock_daily` 覆盖 260 开市日、每个 ETF 代码预热 ≥253 根、基准 `000300` 覆盖 260 预热 + 评估窗全部开市日；任一缺失/不可用一律 `InputError("SHADOW_SLICE_INVALID:...")`（CLI exit 3，绝不 PASS）。返回 `slice_meta["data_validation"]` 摘要供证据复核。`_run_shadow_cell` 检测双端 `trades.csv` 缺失或仅表头 → `SHADOW_BOTH_SIDES_ZERO_TRADES`；双端 `daily_stats.csv` `total_asset` 首末收益与 `benchmark.csv` `close` 首末收益 Decimal 精确相等 → `SHADOW_BOTH_SIDES_RETURN_EQUALS_BENCHMARK`；命中任一告警置 `warnings` 与 `manual_review_required=True`，cell 追加告警，`T1-PT-SHADOW` check 的 `warnings`/`summary`/`messages` 显式含 `MANUAL_REVIEW_REQUIRED`（不改变 PASS/FAIL/UNKNOWN 判定语义）；`compare_result.json` 记录 `suite_params`（costs/slippage/benchmark/currency/decision_precision/metric_rules，无绝对路径）。
  - **W-03 退市路径显式化**：`_filter_delisted_pit` 仅按优先级取显式绝对路径候选（`_cfg.db_path` → `_reference.db_path` → `_reference._data._db_path` → `_engine.config.db_path` → `_pit_db_path`），相对路径一律拒绝且不解释 cwd；缺失/相对/不存在/不可用分别记录 `PIT_DB_PATH_MISSING`/`PIT_DB_PATH_RELATIVE`/`PIT_DB_PATH_NOT_FOUND`/`PIT_DB_UNAVAILABLE:<ExcType>` 并 `logger.warning("QS_PIT_DELIST_DEGRADED ...")` 后 fail-open 不过滤；成功加载清空降级原因。
  - **W-04 suite 参数契约强制**：`_load_suite` 硬断言 `costs` 键集合与字符串值精确等于固定值、`slippage == "0.0"` 且 `Decimal(slippage) == Decimal(costs["slippage_rate"])`、`benchmark == "000300.SS"`、`currency == "CNY"`、`decision_precision == 3`（非 bool）、`metric_rules == w5a.METRIC_RULES`；任一不符 `SUITE_PARAM_CONTRACT_MISMATCH:<field>`（exit 3）。`_build_shadow_engine_input` 透传 6 键；`_shadow_engine_main` 校验 6 键后显式构造 `TradeCost` 传 `cost=...` 给 `run_backtest`，并硬校验 `engine.cost` 六项（零容差 `==`）与 `ptrade_api._api._benchmark` 裸码等于 `000300`（缺失/不符返回 3）。
  - **W-06 C2 全工作树安全与防软链**：`_git_worktree_roots` 对 git 非零退出/超时/OSError/无 worktree 行一律 `GIT_WORKTREE_LIST_FAILED`；`_assert_shadow_slice_safety` 拒绝任一组件（含自身）为符号链接/重解析点（`SHADOW_SLICE_SYMLINK_OR_REPARSE`）及切片向上任一层存在 `.git`（文件或目录，`SHADOW_SLICE_IN_GIT_TREE`）；`validate_shadow_slice` 在读 manifest 前拒绝 manifest/DB 自身软链或重解析点（`SLICE_MANIFEST_SYMLINK_OR_REPARSE` / `SLICE_DB_SYMLINK_OR_REPARSE`）；既有 worktree/data root/生产 data 检查保持不变。
- **W-08 口径补正**：`stock_dividend`、`etf_dividend` 纳入核心 13 表（引擎日循环公司行为必需；C4b 原清单遗漏已补正）。
- **W-10 口径补正**：`tech_etf` 实际预热仅需 **253 根**（`g.lookback = 252`、`_get_close(code, lookback + 1)`；`mvo_lookback = 120` 复用同一 closes 序列，不是 `252 + 120 = 372`）；切片预热要求以 253 为准，CANSLIM 260 / 周频 113 为股票端口径。
- **合成脏切片对抗快验（总规第 28 条）与离线回归读数**：新增 `test_item172_t1b_hardening.py` 40 passed；全量 `tests/item172_c2_p0/` 396 passed（0 failed/skip/xfail/xpass）；`tests/test_qmt_instrument_snapshot.py` 16 passed；`tests/test_task1_ashares_bje.py` 全绿；三端清单 147/147 `uncovered_count=0` rc=0；真实冻结切片只读预检 PASS（仅 `SLICE_ANCHOR_NOT_VERIFIED_T1_ENGINEERING_ONLY` 警告，不写切片、不跑 T1-B/影子回测）。
- **证据目录（树外）**：`D:\orca-evidence\quantstudio\item172-e6391-t1b-hardening-20261231\`（含 `Pre-Audit.md`、`REPORT.md`、`complete.diff`、`complete_diff_replay_check.txt`、离线测试日志、`inventory_check*.json/txt`、`credential_scan_result.json/txt`、HOLD 前后只读快照/哈希、真实切片只读预检结果、`MANIFEST-SHA256.txt`）。
- **状态**：`PENDING（停提交前，独审/合仓另批）`；本批为 T1-B 硬加固 L2-Lite 小修包，不构成正式 W5/T2。

### 5.13 T1-B 路径解析、导出持久化与 40/64 位提交号 L2-Lite 小修包登记（Item 172 e6602 / e6607）

- **账本**：Item 172 `e6602` 已批、`e6607` 硬绑定；基线 `033c26ac37750f9c8672cb8534d89df9041cad15` 新建顶层隔离树 `D:\orca\QuantStudio\item172-t1b-pathfix`（分支 `yangyizhu8/item172-t1b-pathfix`）；精确写集仅 `scripts/item172_conversion_acceptance.py`（唯一生产净改 ≤150 行）、`tests/item172_c2_p0/test_item172_t1b_hardening.py`、`tests/item172_c2_p0/test_item172_t1_acceptance.py`（仅既有受影响断言适配）、`docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`、`docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md`；停提交前送独立异构审核，未提交/未推送、未重跑真实 T1-B；证据树外 `D:\orca-evidence\quantstudio\item172-e6602-t1b-pathfix-20261231\`。
- **契约锚点 1（路径解析与原生 rc）**：`_shadow_engine_main` 将导出目录按子进程自身 cwd 解析为绝对路径，校验真实存在目录且无软链/重解析点越界后打印 `结果导出: <abs_path>`；`_run_shadow_cell` 对 stdout 相对路径必须以 `side_cwd` 为基准解析，结果须严格位于 `side_root` 与 `out_root` 内并防软链逃逸；`side_records` 分列子进程原生 `raw_returncode` 与 `path_guard_error`，保留原生 rc 且路径守卫失败仍 fail-closed 拦回不放行。
- **契约锚点 2（导出持久化与 40/64 位提交号）**：清 `_work` 前将双侧合法非软链导出文件安全持久化至 `out/<sid>/ptrade/shadow/<original|converted>/exports/`，`compare_roundtrip`、`derive_shadow_tables` 与 `MANIFEST-SHA256.txt` 均消费持久结果；`_git_head_commit` 仅接受 40 位 SHA-1 或 64 位 SHA-256 小写十六进制（否则 `UNKNOWN`），使 `acceptance.json` 的 `run_baseline_commit` 正确记录 HEAD，`_is_hex64` 仍仅放行 64 位（文件哈希校验拒 40 位及非法短串）。

### 5.14 T1-B 三标杆保真缺陷三文件合包 L2-Lite 修复登记（Item 172 e6917 · [SDD-SYNC: v1.0.2 T1-B-FIDELITY-MERGED]）

- **账本**：Item 172 `e6917` 已批三文件合包提速；固定单父基线 `5c6498bea8d949f4a3c7b07c16aad617e4e0a863`（父 `033c26ac37750f9c8672cb8534d89df9041cad15`）；唯一隔离树 `D:\orca\QuantStudio\item172-t1b-fidelity-fix`（分支 `yangyizhu8/item172-t1b-fidelity-fix`）；精确生产写集 3 文件：`quantstudio/strategy_compiler/source_import.py`、`quantstudio/backtest/providers/duckdb_data_access.py`、`quantstudio/backtest/ptrade_api.py`；新增 `tests/item172_c2_p0/test_t1b_fidelity_merged.py` 与 `tests/item172_c2_p0/fixtures/t1b_fidelity_merged/`；文档 `spec.md`、`未完成与独立登记清单.md`；停提交前（未暂存/未提交/未推送/未跑真实 T1-B），证据树外 `D:\orca-evidence\quantstudio\item172-e6917-fidelity-merged-20261231\`。
- **契约锚点 1（A/B 上下文捕获、状态缓存键与 Order 告警）**：对 `before_trading_start`/`handle_data`/`after_trading_end` 及 `run_daily` 注册的回调（首参为 `context`）在函数体首行注入 `_qs_capture_ctx(context)`，保留 `handle_data_capture_ctx` 覆盖键兼容、幂等去重且不注入 `initialize`；`_qs_status_prefetch_closes`/`_qs_status_history_close` 缓存键统一 `_qs_bare(...)` 互通；`_qs_check_order_state` 对本地 `Order` 对象按 `status` 直接判 `filled`→`final_ok`、`rejected`/`cancelled`→`final_reject`、其余→`pending`，字符串订单号路径保持原 `get_order` 语义。
- **契约锚点 2（B 单码窗口缓存按需扩容）**：`query_bars_by_count_batch` 单码缓存短于 `need` 时（池空/池锁定/扩窗后仍不足）不得截断返回，改以 `max(need, _BARS_WINDOW_MIN)` 经 `_query_bars_by_count_batch_impl` 补取并更新 `(code, bms, qfq)` 缓存；记录已请求最大 `need` 避免短历史码反复重查；真实上市不足返回库内实际行数，严禁降低 `MIN_HISTORY_BARS=260`、窗口阈值或补零造假。
- **契约锚点 3（C 平台字段别名本地兼容）**：`ptrade_api.get_fundamentals` 在构建 `cache_key`/调用 provider/字段筛选前按表做最小本地别名兼容并去重：`eps: {'basic_eps': 'eps'}`、`growth_ability: {'operating_revenue_grow_rate': 'or_yoy'}`；本地原生列名调用语义不变、平台 wrapper 翻译表不变。
- **验证与状态**：新增 `test_t1b_fidelity_merged.py` 覆盖 A/B/C 与乱序/重复/断电缺口 3 类对抗脏切片（15 分钟影子快验 ≠ 生产终验）；全量 `tests/item172_c2_p0/` 离线全绿、三端清单 147/147 `uncovered_count=0`、3 只 QMT 静态转换产物与基线 `5c6498be` 逐字节一致、R1–R15 与裸 IPv4 全量脱敏扫描零命中、5 秒确定性 Pre-Audit 全绿；状态 `PENDING（停提交前，交独立异构审核与双卡闭环）`；不构成正式 W5/T2 通过结论。
### 5.15 T1-B 股数尾差隔离修复 L2-Heavy 登记（Item 172 e7158；[SDD-SYNC: v1.0.4 SPEC-CONV-TAIL-001]）

> 本节仅追加登记，不改 §0.2 既有行内容与既有阈值；新增 `v1.0.4` 账本行见 §0.2 表尾、永久 ID 行见 §4.5 表尾；不改 §5.1 17 字段、四态枚举、三标杆集与 `require_handoff_manifest` 默认；不构成正式 W5/T2 结论。

- **账本**：`v1.0.4`（L2-Heavy，主人 Item 172 事件 `e7158` 批准、`msg_e997c66168c9`；跨厂商高危独审 `c37b3941` 裁定 `PASS_WITH_ERRATA`：0 阻断，2 项非阻断文档勘误与 3 项实施硬约束；基线 `6194d2309dd4142a8573cd726a1a5db0aacaca51`，隔离树 `D:\orca\QuantStudio\item172-t1b-tail-fix`，分支 `yangyizhu8/item172-t1b-tail-fix`；停提交前）。
- **根因与修复目标（两处尾差，共享转换模板调用链但算术机制分立）**：
  1. **001336 复权基准（400 vs 500）**：`source_import.py` `_qs_px_exec` 以 `fq="pre"` 取到前复权收盘 `17.093485645573427`，与原始撮合基准 `22.36` 错配；目标 `9,997.455769` 经 100 股向下取整得到 `500`（原侧 `22.36 → 447.11 → 400`）。修复为 `fq=None` 取不复权原始价并保留 L1117 `_qs_last_close_lookup` 兜底回退。
  2. **515050 缓存污染（7/6 800 vs 2000）与 7/27 方向反转**：模板 `order_target_value` 原先先调用 `_qs_px_exec`（内部 `get_history(..., include=True, fq='pre')`，经 `_qs_history_record_core` 清空并覆盖 `_QSLastCloseState` T-1 缓存为 T 日 close `1.202`/`1.058`），再读 `_px = _qs_last_close_lookup(security)`，导致现值口径由 T-1 `1.242`/`1.027` 被污染为 T 日价：7/6 delta `+1,020.80` 膨胀为 `+2,444.80`（`800 → 2000`）；7/27 `+439.40` 反转为 `-794.40`（买入 400 反转为卖出 700）。修复为 `order_target_value` 先读 `_px` 再调 `_qs_px_exec`，且 `_qs_history_record_core` 仅隔离显式 truthy `include`（`kwargs.get('include')` 或 count-first 位置 `args[5]`，严禁 `is not False`），确保省略 `include` 的 `get_history(fq='pre')` 仍写缓存，显式 `include=True`（含 `get_index_day_bar` 形态与位置参数）既不清空也不覆盖 T-1 缓存。
- **精确写集（生产 1 文件 + 新增测试 1 文件 + 适配测试 1 文件 + 规范 2 文件）**：`quantstudio/strategy_compiler/source_import.py`（唯一生产文件，有效净改 ≤20 行）；新增 `tests/item172_c2_p0/test_t1b_tail_fix.py`；最小适配 `tests/item172_c2_p0/test_item172_t1_acceptance.py`（`ALLOWED_EXCLUSIVE_BATCHES` 独立登记本批写集，禁止新旧并集，保留跨批混改必拦负例）；`docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`、`docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md`。策略源码、QMT 转换器、`duckdb_data_access.py`、`backtest_engine.py`、`ptrade_api.py`、Rust、交易仓与父规范零改动。
- **新增永久 SPEC-ID**：`SPEC-CONV-TAIL-001`（L2-Heavy 尾差隔离验收口径：001336/515050 复权与缓存回归、100 股取整边界、省略/显式 `include` 与 `get_index_day_bar`/count-first 位置参数边界；验证落点为新增测试与树外证据，不新造/不放宽任何阈值）。
- **低优候选项（仅登记，不修改）**：`quantstudio/backtest/ptrade_api.py:3182-3251`（`_qs_history_record_wrapper`）的对称 `include=True` 守卫仅列为低优防御性加固候选项；本批严格限缩单生产文件，不修改 `ptrade_api.py`，以保持 T1-B 原侧对照基线字节级零变动，后续本地引擎专项窗口另评估回归。
- **验证读数（实测回填，2026-12-31）**：新增 `tests/item172_c2_p0/test_t1b_tail_fix.py` 修前红 8 failed/2 passed（rc=1：001336 500、7/6 2000、7/27 反转、显式/位置/`get_index_day_bar` include 覆盖 T-1 均红）→ 修后 10 passed rc=0；全量 `tests/item172_c2_p0/` 423 passed rc=0；`tests/test_qmt_instrument_snapshot.py` 16 passed rc=0；`tests/test_ptrade_contract_compliance.py` 9 failed/100 passed/1 skipped rc=1（与基线 `6194d230` 同项 9 failed 完全一致，属既有历史失败非本批引入，证据日志 `11_baseline_test_ptrade_contract_compliance.log`/`06_pytest_ptrade_contract_compliance.log`）；既有 `test_w5_py35_block` 单列排除并实跑 1 failed rc=1 如实留证（`08_pytest_test_w5_py35_block_single.log`，因 C3-FOLLOWUP 已降级 py35 语法，非本批改动）；三端静态清单 147/147 `uncovered_count=0` rc=0；QMT 三标杆重转逐位等于基线旧值（`canslim 0ec19513…a75712c8`、`tech_etf 16580343…9d6f57d44b`、`weekly_smallcap 8a6986de…d3d3e44b8002f`），PTrade 三份与基线 diff 仅命中注入模板段（策略源码起始行 `initialize` 之后逐字节一致，策略源 SHA 三份零改）；写集外全跟踪逐字节零差、`git diff --check` rc=0、树内 0 `__pycache__`/`.pyc`、R1–R15 与裸 IPv4 零豁免 0 命中、Pre-Audit 全绿；停在提交前（index 空、0 commit、未暂存/未提交/未推送/未跑真实 T1-B）。未验证项：真实 PTrade `get_history(fq=None)`/`include` 语义与 `reserved` 行为、QMT 真机（既有版本登记见 §5.14）与正式 W5/T2 均待另批窗口，`qmt_real_status` 保持 `NOT_RUN_PENDING_T2`。证据目录：`D:\orca-evidence\quantstudio\item172-e7158-tail-fix-20261231\`。

### 5.16 T2 统一修复批登记（v1.0.5 L2-Heavy；[SDD-SYNC: v1.0.5 SPEC-CONV-QMT-VIEW-001 SPEC-CONV-FILTER-BATCH-001 SPEC-CONV-FILTER-ONLY-001]）

- 范围：① QMT 视图两别名最小补齐；② PTrade 过滤预取 500 分批+全形态解析+call-local miss/正价日界缓存（自包含日期提取/安全探测仅作提示/响应日非空先按需清缓存再无条件赋戳后写价/math+pandas 回退/首日空戳与多批首片不丢/跨日全命中与部分命中首片日界探针换日/探针失败不用旧价/无日期真实产物不永久复用旧价/miss 覆盖不变量）+结构化告警+禁 N+1 退化；③ filter-only 过滤段 5 处 `_qs_bare`→`_bare_code`；④ 三项现金上下文测试桩（`_qs_capture_ctx` 定义 L1047-1050，注入链 L5401-5403/L5501-5502/L5537-5564/L5869/L5907）、`test_w5_py35_block` 3.6+ 注解夹具、`tests/test_ptrade_contract_compliance.py` `_filter_status_ns._fake_history` 批量 `list/tuple` 分支与单码分支保留（B3）、`ALLOWED_EXCLUSIVE_BATCHES` 独立第四 tuple（13 文件 `T2_UNIFIED_FIX_WRITESET`）与批感知红线（T2 新增 3×12=36 条混批负测，加 E01–E19 共 19 额外项，并完整保留既有 4 条旧跨批负测；L1820 `changed+changed_vs_head` 并集同受 T2 单批守卫）；旧越界树善后另批执行。
- 写集（精确 13 文件，生产仅 2）：`quantstudio/strategy_compiler/source_import.py`、`quantstudio/strategy_compiler/source_import_qmt.py`、`tests/item172_c2_p0/test_item172_t2_unified_fix.py`（新）、`tests/test_ptrade_contract_compliance.py`、`tests/test_m2_s2_three_end_behavior_parity.py`、`tests/item172_c2_p0/test_item172_t1_acceptance.py`、`tests/item172_c2_p0/fixtures/qmt_static_anchors.json`、`tests/item172_c2_p0/fixtures/edge_seven_categories.json`、`tests/item172_c2_p0/test_source_lookahead_and_whitelist.py`、`docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md`、`docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md`、`docs/evidence/fundamentals-contract-matrix.yaml`、`docs/evidence/fundamentals-contract-matrix.md`；策略源码/Rust/ptrade_api/render_*/`test_three_end_parity_and_drift_meta.py`/父规范/交易仓零改。`source_import_qmt.py` 仅 `T2_UNIFIED_FIX_WRITESET` 单批子集/交付精确等门放行，混旧批/非白名单/旧批共享非 T2 件必 `AssertionError`；两矩阵须同提交 `python scripts/check_fund_matrix.py --check --reverify` 追认并 `--check` exit 0，QMT 九锚、edge 三锚与 source 两锚按旧→新值同步（实测 `source_import.py` `+1001/-58` 净 `+943`，新锚点 `5611→6554` / `5637→6580`）；`spec.md` 以删 L56/L86/L115/L187 四处安全空行抵消前 281 行 +4 行，原 L281 零移位、meta 表结构不动。
- 离线实测验收（回填）：新增回归修前 25 红→修后新25绿/专项450绿/矩阵5绿/W5 1绿/T1-B 6/6零差；`tests/item172_c2_p0/` 全绿；`tests/test_ptrade_contract_compliance.py` 与 `test_w5_py35_block` 转绿；`tests/test_source_import_qmt.py`、`tests/test_fund_matrix_qmt_gate.py`、`python scripts/check_fund_matrix.py --check` rc=0、`test_qmt_static_d30_gbk.py`、`test_three_end_parity_and_drift_meta.py`、`test_source_lookahead_and_whitelist.py` 全绿；T1-B 离线一次 6/6 PASS 零差（PTrade 三策略原/转零 diff、QMT 三格静态 PASS）。
- 兼容与边界：不新增/不放宽阈值；局部 miss 不跨调用持久化；正价缓存仅非空 `resp_day` 可赋日且每次非空先按需失效再无条件赋戳后写价，`probe_day` 仅独立提示不得覆盖响应日；无独立探针时首片≤500 日界探针；T1-B 6/6 零行为偏差保障见统一方案；真实平台终验仍需 T2 独立窗口，不把离线回归冒充正式 W5。
- 证据目录：`D:\orca-evidence\quantstudio\item172-e7813-t2-unified-fix-impl-20270101\`（完整 `complete.diff`、Pre-Audit、测试日志、三端实操验证自测清单区分未实启、T1-B 离线一次读数、`MANIFEST-SHA256.txt`）。
