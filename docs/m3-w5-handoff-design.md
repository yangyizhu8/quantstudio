# M3 批二｜W5 受管交接设计定稿（步骤 A）

Item 9 e912 A · 2026-12-23 · SPEC-W5-HANDOFF-001 · L2 MINOR v1.5 PENDING。仅交付 W5 受管收尾内核与离线受控真文件验真设计，无可信双报告联合生产者，不宣称真实生产接通。v1.4 已签。v1.5 纯 Diff 独审 PASS 且持有人明确批准实施后方可编码。依据 spec §4.5、§5.1 v1.4 L198–214、247–281，REQ-W5-01。批一签认只覆盖原批，e808 不续期。以下均为后续提案。

## 入口与证据

以主仓 76e9b6d7447f42fe8cfbdbad537e44c8442eeb34 的对象行号为准。下文 O、H、T 分别指白名单内的编排器、交接模块和测试。

- O L148、262–266 的 orchestrate 和 L413、489、551–555 的 orchestrate_source 均可生成 PTrade 源码。后者另写生成标识、source_import_report.json（L559–567）、能力与可选冒烟结果（L603–617）及运行卡（L648–649、842–844）。这些文件不能证明同批双端对齐或细粒度等价。QMT 分支排除。仅受管 dual 源码导入链拟接入，另一条生成链无源证据时不得冒充受管完成。
- quantstudio/strategy_compiler/cli.py L88、145、190 分别为编排、导入、部署。quantstudio/gui/tabs/ptrade_export_tab.py L71、deploy_tab.py L52，quantstudio/web/jobs/ptrade_convert_child.py L69、ptrade_deploy_child.py L29–32、83–84 各调转换或部署。三端无显式交接生产请求。批二不动壳层，无三端端到端通过声明。
- HEAD 全部 *.py 检索 build_handoff_manifest、write_handoff_manifest，定义 H L209、256，测试 T L150 和 tests/test_m2_s2_three_end_behavior_parity.py L165 只构造，直接生产调用 0。quantstudio、scripts 模块名与别名追踪到 quantstudio/ptrade_deploy/runner.py L32 handoff_mod、L304–331 解析及消费。动态拼名、外置插件未穷尽。H L185–205 显式参数相对 cwd，配置先配置目录再 cwd，其后源码旁 .handoff.json。H L121–131 内部引用先清单目录再仓根。多候选同名不得靠顺序证明身份。
- H L209–253 仅构造并重算部分摘要，L256–259 直接 write_text，L262–357 读取及结构校验，L360–657 校验内容。T L225–284、330–361、422–617、652–709 已覆盖 LF、17 键、错件、G1–G8、枚举、兼容和时间，尚不能证明真实生产顺序、原子发布或取消安全。
- 封存 m3b1 的 scripts/align_diff_report.py L67 w5_report、quantstudio/strategy_compiler/validators/compare_roundtrip.py L107、118、237 仅提供批一诊断线索，diagnostic_only、T1 与 UNKNOWN 不生成交接合格结论。纯 HEAD 对应 L30/57/66 和 L69，无上述新增生产依赖。当前未定位完整、可信的两报告联合生产者。不得用 smoke、导入报告、运行卡、W2 的 P4_equiv 或 T1 单独顶替。缺任一真实输入须返回待证，禁止生成虚拟 PASS。

## 拟接线与发布

O 在 L649 后、L652 前新增独立受管收尾函数 finalize_w5_handoff，供经授权的 W5 离线调用方在转换和两份报告完成后显式调用。接收可核验的本次导入运行卡、源码实物、两报告及独立运行凭据、路径策略、批准版和取消信号。拟由 O 内独立受管编排函数 run_managed_w5 接收已完成的导入及报告凭据并显式调用收尾函数。无可信外部调用方时只交付可测函数，不能称已接通生产。旧 orchestrate_source 返回值和三端默认流程不变。H 增加受管专用检查与发布辅助函数，复用原三函数，不改公共默认。

1. 按同一产物、运行号、源码与输入指纹、时间窗、股票池、费用撮合、数据版本和基准配对。独立运行凭据提供实际打开的库、转换版本及时间。对齐报告必须可解析、明示 basis、verdict、残差和来源，等价报告须有同批逻辑、逐日选股、净值、指标明细及证据，缺失、矛盾、仅汇总或无法复算即停。按下列 C1 验输入，不自行定容差。
2. 受管根内独占新运行目录，输入冻结，路径先逐层拒链接、重解析点、越界和歧义，再取规范绝对路径。用同文件身份与大小写规范名两两排除硬链接、自指和串件（H L110–140）。原策略、回测码、报告、清单及外置索引均独立。禁止复用历史目录或自动发现旧 sidecar。使用 H L209 build → 同卷私有暂存文件 L256 write → L262 validate，严格指定 expected_source_path、policy、strict_gate=True、allow_no_git_repo=False、可信 repo_root、expected_spec_version=获批版本。校验前后重读身份及哈希，变动即停。
3. 外置索引记运行号、版本、各路径、字节数及原始 SHA-256（原策略、回测码、两报告、运行凭据、最终交接 JSON），另标契约表 LF 摘要。索引不列自身，索引摘要由上一级独立回执保存。交接 JSON 不引用自身或索引摘要。清单与索引在同一私有子目录完成，引用不随改名变化。关闭句柄并刷盘，锁内检查取消和目标不存在，同卷无覆盖目录改名，按最终路径严格复读和复算，最后用独占完成回执提交。回执前对消费者不可见，不写源码旁自动发现名。失败、取消、断电、竞争、目标已存在均无成功回执，残件隔离保留，不自动重试或覆盖。完成后取消单列，不倒改历史。
4. H L33–34、415–422、657，只有 VALID_PASS 且证据齐全记受管成功。VALID_DEGRADED 保留原告警与降级事实，独立待裁，不计 PASS、不自动移交。FAIL、UNKNOWN、未知枚举或校验错误阻断。分列转换、交接、部署，部署恒未执行。runner L221、310–325 保留历史非受管 False / ABSENT_COMPAT。H L30–31、75、508–515 默认 v1.0，runner L325–331 未传版本，故候选活版件可能被当前 W2 拒绝。禁止降写 v1.0，批三另审版本、可信来源与强制消费。

## C1｜冻结的双报告最小输入 Schema

只验受控离线真文件。每次各一件 UTF-8 JSON 对象，分别匹配以下 oneOf 的第一个和第二个分支。拒绝重复键、未知键、空白标识、非有限数和类型转换。启用 format 严格断言，日期真实有效，时间含时区。金额、净值、差额均以十进制字符串解析为 Decimal。此契约只约束新受管函数输入，不修改历史 Schema 或放行标准。

```json
{"$schema":"https://json-schema.org/draft/2020-12/schema","oneOf":[{"type":"object","required":["schema_id","artifact_id","run_id","source_strategy_sha256","ptrade_backtest_sha256","alignment_basis","completed_at","evidence_sha256","diagnostic_only","alignment_verdict","residuals"],"additionalProperties":false,"properties":{"schema_id":{"const":"w5.alignment/1"},"artifact_id":{"type":"string","pattern":"\\S"},"run_id":{"type":"string","pattern":"\\S"},"source_strategy_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"ptrade_backtest_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"alignment_basis":{"type":"string","pattern":"\\S"},"completed_at":{"type":"string","format":"date-time"},"evidence_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"diagnostic_only":{"const":false},"alignment_verdict":{"enum":["PASS","DEGRADED","FAIL","UNKNOWN"]},"residuals":{"type":"array","minItems":1,"items":{"type":"object","required":["date","metric","unit","delta"],"additionalProperties":false,"properties":{"date":{"type":"string","format":"date"},"metric":{"type":"string","pattern":"\\S"},"unit":{"type":"string","pattern":"\\S"},"delta":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}}}}},{"type":"object","required":["schema_id","artifact_id","run_id","source_strategy_sha256","ptrade_backtest_sha256","alignment_basis","completed_at","evidence_sha256","diagnostic_only","verdict","daily","metrics"],"additionalProperties":false,"properties":{"schema_id":{"const":"w5.equivalence/1"},"artifact_id":{"type":"string","pattern":"\\S"},"run_id":{"type":"string","pattern":"\\S"},"source_strategy_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"ptrade_backtest_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"alignment_basis":{"type":"string","pattern":"\\S"},"completed_at":{"type":"string","format":"date-time"},"evidence_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"diagnostic_only":{"const":false},"verdict":{"enum":["PASS","DEGRADED","FAIL","UNKNOWN"]},"daily":{"type":"array","minItems":1,"items":{"type":"object","required":["date","local","ptrade"],"additionalProperties":false,"properties":{"date":{"type":"string","format":"date"},"local":{"type":"object","required":["logic_sha256","selection","nav"],"additionalProperties":false,"properties":{"logic_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"selection":{"type":"array","uniqueItems":true,"items":{"type":"string","pattern":"\\S"}},"nav":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}},"ptrade":{"type":"object","required":["logic_sha256","selection","nav"],"additionalProperties":false,"properties":{"logic_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"selection":{"type":"array","uniqueItems":true,"items":{"type":"string","pattern":"\\S"}},"nav":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}}}}},"metrics":{"type":"array","minItems":1,"items":{"type":"object","required":["name","unit","local","ptrade"],"additionalProperties":false,"properties":{"name":{"type":"string","pattern":"\\S"},"unit":{"type":"string","pattern":"\\S"},"local":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"},"ptrade":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}}}}}]}
```

共同键除 completed_at 外须相同，evidence_sha256 指同一份独立冻结的输入证据，不是两报告或输出清单。运行凭据须可回读并单独绑定两报告原字节哈希、批准判定依据与各自结论，禁止循环引用。alignment_basis 必须与冻结输入的区间、股票池、基准、费用、撮合、数据版本逐项复核。核对源、产物、运行号与完成时序。daily 按冻结交易日严格递增且无重漏，逐日核两侧逻辑摘要、代码顺序及净值，空仓允许空列表。metrics 按名称唯一，覆盖冻结输入所列全部指标。residuals 以日期和指标唯一，核单位、样本日、明细和平台减本地的原精度差，零差也要显式记录。核验报告明细与独立证据一致，不以两端数值相等替代批准判定。两报告 verdict 有冲突、缺批准依据、无法复算或仅诊断，均不得成功。通过样本只证明离线契约，不认可新增数值容差，不从 T1 推导结论。

## C2｜目录、验真与提交边界

固定最终拓扑 `<managed_root>/<artifact_id>/<run_id>/`，暂存为同父 `<managed_root>/<artifact_id>/.stage-<run_id>-<nonce>/`。managed_root 是唯一匹配的 policy.source_roots 根，不能嵌套更宽根先命中。两阶段相对根的首段均为 artifact_id，满足 G1。标识仅允许单段安全名，拒绝点段、设备名、ADS、尾空格或点、大小写冲突。目录内平铺 original.py、backtest.py、source_import_report.json、alignment.json、equiv.json、handoff.json 和外置 index.json。只接收已经符合受管输入约束的独立文件，不改原始报告或策略。

H L233、240 构造时按进程路径直接读文件，故先传已验暂存绝对路径计算，再仅将三个产物路径字段写成 backtest.py、alignment.json、equiv.json，复核字节摘要不变。source_import_report.json 的 source_path 必须为 original.py，design_metadata_resolution.source_sha256 绑定原件。清单和索引内包内引用均相对所在目录，拒绝绝对、上跳、异根或缺失，禁止 cwd 与 repo_root 兜底。每次校验前核 H L121–131 首选命中，改名后重建 expected_source_path 和清单绝对定位，再核全部身份。外部库凭据使用稳定规范位置，不随包改名。

Windows 在 resolve 前对根、所有祖先、子目录及叶对象逐级 lstat，逐层检查 is_symlink、可用时 os.path.isjunction、st_reparse_tag 和 st_file_attributes 的 FILE_ATTRIBUTE_REPARSE_POINT。任一命中即拒绝。低版本无 isjunction 时必须以不跟随句柄及属性/标签等效证明，无能力或访问失败即拒绝。锁内创建、改名前后再核路径、卷和文件身份，防替换。受管封装先独立核 db_path_requested 与 db_path_used 的路径和实际打开身份，检测到回落或附带回落理由即拒绝，不改公共 ALLOWED_DB_FALLBACK_REASONS。

参考 quantstudio/core/artifact_manifest.py L45–73 的文件 flush、fsync 与 _fsync_dir，不能把目录刷盘失败当成已持久化。禁止直接用会覆盖的 os.replace 提交。锁内校验目标不存在，并用同卷不可覆盖改名原语（Windows 目标存在即失败的 os.rename）发布，其他平台无等效原语即停。完成回执先独占暂存、刷盘、核摘要，再无覆盖提交。回执完整可验才认可完成，拒绝读取残件。

## 17 字段逐项验真

按 spec L253–269 顺序。右列为受管补强要求，行号指 H 现有检查或赋值，不代表已实现全部补强。

|字段|独立来源、核验与缺口|
|---|---|
|artifact_id|独立导出目录一级名与运行登记唯一匹配，拒路径穿越及卡片自身（L393–413）|
|ptrade_backtest_path|取 O L551–555 实际产物，与 expected_source_path 同文件且在 source_roots 内（L360–382）|
|ptrade_backtest_sha256|回测码原字节重算 64 位十六进制，与运行卡及复读值一致（L233、383–392）|
|alignment_report_path|受管对齐报告独立文件，核同批来源及外置原字节摘要（L424–440）|
|alignment_verdict|以报告明示枚举为准，缺值不得利用可选比对绕过（L415–422、465–470）|
|spec_ref|从批准基线生成 spec §5.1 v1.5（候选），核章节与批准版本，禁用默认冒充（L30–31、508–515）|
|source_commit_sha|转换运行凭据绑定编译器检出提交，核完整 SHA 和 commit 类型，不以当前 HEAD 猜填（L142–168、517–526）|
|alignment_basis|从冻结比较输入重建区间、股票池及口径，逐项核报告，禁仅正文子串（L441–476）|
|equiv_report_path|独立受管等价报告，核同源明细，不得复用对齐报告（L478–496）|
|equiv_report_sha256|等价报告原字节 SHA-256 与外置索引、复读比对（L240、497–505）|
|contract_table_sha256|实际生效 contract_table.yaml 统一 CRLF/CR 为 LF 后重算，另存原始摘要（L89–94、528–535）|
|transform_policy|实际转换配置与编译器受控集双核，非仅非空（L36–43、537–544）|
|source_strategy_sha256|上游原策略原字节复算，核导入记录及独立指纹（L545–620）|
|db_path_requested|冻结请求的数据库绝对路径，规范化并核来源，拒空（L625–628）|
|db_path_used|实际打开凭据绑定文件身份，与请求一致，批二禁止任何回落，保留旧白名单（L625–643）|
|producer_commit|交接进程独立检出提交及产出凭据，核 commit 类型，可同值但不得复制代证（L517–526）|
|created_at|生成时读取带时区 ISO 8601，按同一时基核两报告完成≤生成≤回执（L644–654）|

H L225–252 的 source_strategy_path、db_fallback_reason 为已有可选信息，不增必填键。严格 17 键样本通过受管源码同目录 source_import_report.json 定位原策略（L571–620），仍须与独立原件核对。不能定位即拒绝。

## C3｜规范状态与互斥

原 v1.4 先留原字节备份，再同窗分栏追记 e896 A 批一已签与批二 PENDING。纯 HEAD 76e9b6d7，不叠批一。主仓 O 旧 L615、844 他线未结清，隔离期只在 L649 后拟增函数。合流前须重新查全量状态、结清两处在途并释放写锁。

## 后续拟写白名单

- docs/m3-w5-handoff-design.md（未来获批后以本定稿落位，步骤 A 不写仓）
- quantstudio/strategy_compiler/orchestrator.py（O，仅受管编排和独立收尾入口）
- quantstudio/ptrade_deploy/handoff_manifest.py（H，仅受管专用封装）
- tests/test_m2_s1_handoff_manifest.py（T，仅追加回归）

权威 Spec 由另批授权持有人单写。禁止改 runner、Schema、策略、转换产物、批一三件、三端壳层、Rust、writers.py 或借未跟踪缺源。新增调用方、报告生成器或其他文档需求先停报扩围。

## 恰好三条机检验收（拟，未执行）

1. **生产链与正样本**。先在纯 HEAD 追加 T 的受管调用测试，确认缺收尾入口而红，再接线转绿。离线受控真文件、可验证提交与同批独立报告驱动 O，记录 build→write→严格复读→发布→最终复读→完成各 1 次、顺序差 0、17 键逐值差 0、外置摘要差 0、部署调用 0。断开任一环节须重新红。无可信实样仅记组件结果。
2. **反证与兼容**。先用直写中断、报告换件且重算自身摘要、版本默认错配展示缺口，再测逐键缺失 17/17、逐键错值 17/17、链接别名、库回落、时间倒置、半写、取消、并发、篡改均无成功回执。四枚举结果逐项符合上文，DEGRADED 告警保留。恢复任一绕过应使对应测试红。T 原用例与三端行为用例前后差 0，历史缺件兼容、强制缺件拒绝均保持。
3. **隔离回归与保护**。另批双层同境，先注入单端状态或白名单外变异验证能报红，撤变异后 env_signature_ok=true，S54 两层各 54 文件、失败错误 0，全量新增失败、错误、跳过、异常退出、未解释收集/xfail/黄金差异及越界路径均 0。核 OI-25，三端仅验既有静态矩阵 147/147 与 tests/test_m2_s2_three_end_behavior_parity.py 零回归。批二三端实机 N/A，留批三。未授权项目不记通过。保留红绿命令、退出码、原始日志、字节摘要与独审回执。

## 知识反哺检索留痕

知识反哺：[命中] PD-2026-0001（domain=D2，knowledge/ptrade-deploy/PD-2026-0001.md，2026-12-23）。按 ptrade-deploy 族、domain D2 核 P4 护栏剥离案例，仅采纳 W2 结构等价与 W5 报告分账。依 knowledge/iron-rules/21-知识反哺留痕.md，同时检索 HEAD knowledge/ 与根 knowleage_base 的 05、06、11 MOC，handoff_manifest、交接清单、W5→W2 专项无直接命中。

## 风险与回退

最高风险为报告无可信生产者、版本不兼容和共享文件并写。无凭据、无互斥或无法保证无覆盖发布时保持未完成。后续回退只停止新受管调用，隔离未完成目录，按获批独立差异撤本批四路径并复验历史行为。审计件只追加保留，不回退主仓他线、不改 W2、不动封存。独审及持有人明确批准前不实施。

## C4｜隔离回归限定口径

仅依据持有人 Item 9 e912 A，批二隔离双层全量回归两侧同口径使用 --ignore=tests/test_consume_whitelist_guard.py --ignore=tests/test_qmt_align_check.py。S54 两层各 54 文件，零排除。不得用于其他测试、后批或主仓，不续 e808。HEAD tests/test_consume_whitelist_guard.py L16–20 导入 quantstudio/pipeline/sources/consume_whitelist_guard.py，tests/test_qmt_align_check.py L19–22 加载 scripts/qmt_align_check.py。两源均不在 HEAD，主仓仅核未跟踪路径名，严禁读取或借用。步骤 A 不执行测试。
