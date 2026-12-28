# 路线 B 离线桥接与逐日黄金对账（W3）：真实 trait 编译、双轨 G1 与出口门

> 适用范围：`SPEC-B-G1-001` / `SPEC-B-MAP-001` / `SPEC-B-REJECT-001`（冻结 SDD v1.0.0，2026-12-27）Phase 1 W3。
> 代码入口：`quantstudio/strategy_compiler/path_b_g1.py`；专测：`tests/test_path_b_g1.py`。
> 仓内写集仅此三文件；W1/W2 文件及其两处既有瑕疵零改动。本工具只描述并执行仓外离线证据操作，不授予运行、部署、交易、Git 提交/推送、删树、派单或挂卡权限。

知识反哺：[无命中] 检索面 `knowledge/**`（关键词 `path_b_g1`、`SPEC-B-G1`、`路径 B`、`Path B`、`离线契约`、`双轨`、`vendor`）与 `.specify/memory/constitution.md`，2026-12-28。
本轮沉淀：N/A（理由：W3 仅新增离线构建/对账模块、专测与本文档，未形成可机检的知识库条目）。

## 0. 依据、边界与冻结输入

- 冻结依据：`C:\Users\Administrator\.orca\bots\antigravity-2\memory\path-b-phase0-20261227\02-跨仓策略转Rust离线契约独立SDD-v1.0.0.md`（27,349 B，SHA-256 `324abe1b…112158d`）；下游消费基准同目录 `01-下游Rust引擎消费契约基准-草案.md`（14,773 B，`b09f9481…f399`）。
- 工作树基线：`D:\orca\QuantStudio\pathb-p1-w3`，分支 `yangyizhu8/pathb-p1-w3`，开工前 HEAD=origin/main=`7326d9bf95bbcceb991719bebb745e3c43b1cae9`，初态干净；三文件开工前不存在。
- 只读输入（开工前及收工后均逐条实核，含清单自身哈希与原件哈希）：`w3-prep-20261228/` 下 `e1-positive-600570` 65/65（清单 `a2f50ab1…080a8`；渲染锁 `rust/Cargo.toml` 395 B `067aa158…`、`rust/src/lib.rs` 85,177 B `86ed0fff…`）、`w3-ready-fixtures/r2` 503/503（`b26a7796…`）、`r2-errata` 1/1（`2f5aa98a…`）、`r2/fixtures/source-config.json`（`ed14fddb…`）、`mirror` 4/4（`1e572d08…`）、`contract-and-bridge` 5/5（`48be94c5…`，含已核 M-1/M-2 实际行 135/86 留痕）、`offline-vendor-pack` 588/588（`26e33c58…`，`build/**` 为既定排除区）。镜像行情只在本地脚本内消费，未读出到对话、未外发。
- W1/W2 只读锁定（固定提交 LF 字节）：`artifact_v2.py` 104,299 B `6bfb4e0b…`、`render_rust.py` 140,231 B `84ea3a4c…`、`path_b_lib.rs.j2` 84,822 B `c9de97db…`、`path_b_cargo.toml.j2` 389 B `152ad2f5…`、`path-b-mapping.md` 24,086 B `2143fa8d…`；工作树 CRLF 字节与 LF 的差异只按换行差异核验，不视为内容漂移。`config/strategy_fidelity_gates.json` 用 `HEAD` 的 LF 原字节（UTF-8 BOM + LF，4,172 B，`f3fe6864…`）。
- 边界：仅仓外 `/run_id/` 下的新目录、独立 scratch、CARGO_HOME、CARGO_TARGET_DIR、TMP/TEMP/TMPDIR 与包目录；零外网、零写交易仓/主工作树/生产库/水位/账户/服务、零构建 bin 或 runner、零碰 `paper-runner.exe`/`quantstudio-execution.exe`、零 stage/commit/merge/push/删树/派单/挂卡。Phase 1 任何状态均禁止部署与晋级。

## 1. 模块入口与通用流程（不写死个案或预期结果）

`path_b_g1.py` 为通用离线门禁库与 CLI，策略身份、参数、快照/源数据与预期均从输入的冻结源/夹具推导，不内置 `600570.SH`、特定日期结果或黄金答案。公开入口：

- `verify_manifest_dir(...)`：严格 `<sha256>  <相对路径>` 清单核验（拒绝 symlink、CRLF、坏行/重复项、缺失、多余与字节不符；支持排除前缀与显式允许 extras；清单自身不列入）。
- `load_source_and_render(...)`：先调用 W2 `validate_source_bundle`（Spec/IR/类型重建/白名单/11 节点/Python 静态门/保护名单）再 `render_rust_crate`；可锁定六项源摘要、`expected_python_sha256` 与渲染产物字节/SHA 锁（不匹配即 E01 `RENDERED_LOCK_MISMATCH`）。
- `load_fixtures(...)`：校验 `b.day.v1`/calendar/events/tick_table/source-config/fixture_meta；逐日调用 W2 `validate_day_input_bytes` 与 `validate_events`，并显式复核严格 `len(history) == slow_window*2`（不满足即 `E06 HISTORY_LENGTH_NOT_2S`）；核 source-config 参数与 `params_sha256`、`capital` 与配置一致；文件集必须与评估日一一对应。
- `run_python_track(...)`：执行经 W2 静态放行的 Python 策略（受控命名空间注入 `g`/`get_history`/`get_position`/`order_value`/`order_target`，只记录原始 `order_value(code,cash)`/`order_target(code,0)` 意图参数及策略自身 `_get_ma` 的两次返回值）；按 §2.2 同一开盘原价、无费、整手换算并独立执行 DISABLED/NOT_SELECTED/HALTED/涨跌停/零现金/不足一手/零可卖/T+1/整手门。禁止混入扣费前成交回报、滑点或成交后余额。
- `build_and_run_rust(...)`：在树外独立可写 scratch 生成并编译真实 trait 桥接工程（见 §2），运行 `cargo build --offline --locked --lib`、`cargo test --offline --locked --lib`，驱动输出 `rust.jsonl`/`sell_intents.jsonl`。
- `reconcile_tracks(...)`：7 键全外连接逐键严格对账，输出 `diff.jsonl` 与完整 `parity` 摘要（见 §3）。
- `build_g1_package(...)`：用 W1 `ArtifactPackageBuilder` 封存 `strategy_artifact_v2.json`、独立 `manifest.json`、源/策略/Rust/构建/证据文件，并用 W1 `validate_package` 读回重验（见 §4）。
- `run_full_g1(...)` 与 `python -m quantstudio.strategy_compiler.path_b_g1 ...`：串起源校验→夹具校验→Python 轨→树外 Rust 构建/驱动→7 键对账→W1 封包/读回；首错即抛八字段 `PathBRenderError` JSON（stdout 为空、stderr 八字段、非零退出）。目录超长路径时可用 `--package-staging-root` 指向短树外暂存根，封存后再移入目标证据目录并再做一次 W1 读回。

`fixture_hash` 口径：覆盖 `inputs/*.json`、`events.jsonl`、`tick_table.json`、`trading_calendar.json`、`source-config.json`、`accounts/**`、`fixture_meta.json` 与调用方传入的额外只读材料（本次为 `mirror/qs.csv`、`mirror/tdx.csv`、`mirror/quest.csv`）；按相对 POSIX 路径排序后构造 `[路径, 原字节数, 小写 SHA-256]` 数组，以与事件 ID 相同的紧凑 JSON（无空格、非 ASCII 不转义）UTF-8 取 SHA-256。

## 2. 离线 vendor 消费与真实 trait 桥接（全部树外）

- 只读校验 `offline-vendor-pack` 清单（588/588，`26e33c58…`；`build/**` 不列入既定清单）后，复制其 `.cargo/config.toml` 与 `vendor/` 到本次新 scratch 根目录；核心不读用户级 Cargo 缓存、不联网、不运行 `cargo fetch/update/install`、不构建任何 bin/runner。
- 11 个锁版 registry crate（由 vendor 目录唯一提供）：`serde 1.0.229`、`serde_core 1.0.229`、`serde_derive 1.0.229`、`proc-macro2 1.0.107`、`quote 1.0.47`、`syn 3.0.4`、`unicode-ident 1.0.24`、`itoa 1.0.18`、`memchr 2.8.3`、`zmij 1.0.23`、`serde_json 1.0.151`；每个版本/来源/checksum 由 `verify_cargo_lock` 卡死，禁止 git/patch/额外 crate。`Cargo.lock` 包集固定 14 = 11 registry + 3 本地（`path_b_bridge`、`path_b_signal_engine`、`real_signal_engine`）。
- 生成 crate 用 W2 渲染结果原字节（本次 `067aa158…`/`86ed0fff…`）落到 `crates/path_b_signal_engine/`；真实 trait 最小壳沿用冻结包 `crates/real_signal_engine/`（`signal_engine.rs` 11,658 B `9582fc47…`、`contracts.rs` 4,118 B `ab8f2b47…`、`runtime/panic_guard.rs` 7,299 B `d7bb5ca1…` 逐字节只读复制，保留最小 `Cargo.toml`/`lib.rs`/`mod.rs` 壳；不复制/不编译完整 `quantstudio-execution` 或 `paper-runner`）。
- 桥接库：从已验 vendor 包 `project/src/lib.rs` 读取通用 `BridgeEngine` 适配前缀（只读、记录原 SHA）并加通用编译约束测试与夹具驱动；本地新类型 `BridgeEngine` 实现真实 `real_signal_engine::strategy::signal_engine::SignalEngine`（`assert_real_signal_engine::<BridgeEngine>()` 编译期约束），`on_snapshot(&MarketSnapshot,&mut Vec<real::BuySignal>)` 是买侧唯一入口，卖侧 `take_sell_intent` 独立落 `sell_intents.jsonl`（`reason="Rebalance"`、`target=0`，确定性 ID 由 `[strategy_id,strategy_version,params_sha256,date,symbol,"SELL","market_open",0]` 紧凑 JSON SHA-256 校验），不把卖量塞进买回调。
- 驱动由 Python 从原始 `b.day.v1`/`events.jsonl` 派生 `DayInput`/`OpenEvent` 字段并调用真实 trait；`cash_text`/`open_text`/`limit_up_text`/`limit_down_text` 为原十进制解析的定点文本并保证解析回同 f64 位型；`Quote.ts` 严格对齐 `OpenEvent.asof`，`MarketSnapshot.ts` 仅展示/事件时间；驱动仅产出 `rust.jsonl` 与卖意图文件。为解析夹具 JSON，桥接根 `Cargo.toml` 直接依赖 vendor 内 `serde_json = "=1.0.151"`（不新增 crate）；因此本次桥接锁为独立生成（2,872 B，`9c365ba8…`），与 prep 包原锁（2,857 B，`3123aaea…`）字节不同但同为 11 registry 锁版。包内 `rust/Cargo.toml` 仍是 W2 渲染的无依赖独立 crate，其 `rust/Cargo.lock` 为独立生成的单包锁（`f54e3946…`）；桥接锁与副本复跑锁均在证据中另记。
- 隔离环境：`CARGO_HOME=<scratch>/cargo-home`、`CARGO_TARGET_DIR=<scratch>/target`、`TMP/TEMP/TMPDIR=<scratch>/tmp`、`CARGO_NET_OFFLINE=true`、显式 `cargo/rustc 1.97.1`；Windows 链接器以只读 `vcvars64.bat` 导入本机 VS 2022/MSVC 环境（未修改系统环境、未拷贝 SDK）。编译库 `build/engine.rlib` 取 `libpath_b_signal_engine-*.rlib` 原字节（本次 2,887,772 B，`20071e1a…`）；不启用 `-D warnings`，W2 既有 `iso_time_seconds` dead_code 警告及 `np.mean` 重复计数静态边界不修改。

## 3. 7 键逐日对账与精确容差（不放宽、不先舍入）

- **7 键**：`case, strategy, day, asof, seq, symbol, ordinal`；`ordinal` 每日内从 0 起按事件行顺序编号，单股每事件唯一；方向不进键。两份 JSONL 共用列：`impl, case, strategy, day, asof, seq, symbol, ordinal, fast, slow, intent, side, qty, price, tick, reason`（UTF-8、LF、无 BOM、无重复键；金额为十进制字符串）。按 7 键全外连接，`NONE`/`BLOCK` 也各占一行（`qty=0, price=null`）；指标双空只允许有前置阻断证据的原因（`DISABLED/NOT_SELECTED/HALTED/QUARANTINED`）。`intent`/`side` 仅接受大写 `BUY/SELL/NONE/BLOCK`，小写拒绝。
- **精确字段**：整数（`seq/ordinal/qty`）、日期、枚举（`intent/side/reason` 与方向）、`tick` 精确相等；任一重复、漏发、多发、缺行、错序/键漂移、方向不一致、意图/方向/原因/股数不等即败。方向一致率按全部预期键（并集）计算，须 100%。
- **非价格数值（含 `fast`/`slow`）**：以 `Decimal` 计算 `abs(R-P)/abs(P) <= 1e-9`（`P=python`，`R=rust`）；`P=0` 只接受 `R=0`；不先对差值舍入。实现不强制两位小数格式（允许任意合法十进制字符串按上述相对容差比较），但正常双轨都输出规范两位小数。
- **执行报价 `price`**：以当日冻结 `tick_table.json` 中标的权威最小价位（本次 0.01 元）验 `abs(R-P) <= 1 tick`；双方 `tick` 必须等于权威表值（否则 E11 失败）；不得用价格容差掩盖方向或股数变化，不得先将差值舍入；`NONE/BLOCK` 价格必须为 null。
- **分母与有效性**：要求唯一评估日 `>=252`、跨 `>=2` 个自然年、全序列键非空；`trigger_signals` 为 `BUY/SELL` 键数，记录 `min(触发,100)` 与全量分母并取严（`required_denominator=max(全量键, min(触发,100))`）；全空信号序列（触发为 0）判 FAIL。
- **`diff.jsonl`**：每键保留双方原行引用（行号与原行对象）、`missing`/`duplicate` 标志、`direction_equal`、逐字段相等位、快慢均线绝对/相对差、价格绝对差与 tick 误差、`mismatches`、`first_error` 位与 `ok`。**`parity.json`** 含判决、天数/年度计数、触发与全量分母、分项失败数、最大误差及对应键、`first_error`、双方版本、输出序列/`diff` 哈希、`fixture_hash`、命令与退出码。
- **W1 包内 `evidence/parity.json`** 严格取 W1 要求的 9 键锁子集（`verdict, days, years, fixture_hash, rust_artifact_sha256, strategy_artifact_sha256, python_output_sha256, rust_output_sha256, key_count`）；完整对账摘要另存树外 `run/parity.json`。

## 4. W1 产物封包、读回与门禁状态

- 通过 G1 后生成 `strategy_artifact_v2.json`（`gate_status=PENDING`、`contracts_version="1.0.0"`、`python_artifact`/`rust_artifact.status=parity-passed`、RFC3339 `created_at`）与独立 `manifest.json`（`b.manifest.v1`/`phase1`/`offline-only`/`stage=sealed`、`gate_bypassed=false`、`bypass_approval=null`、`shadow_status=NOT_RUN`、`execution_binary=null`、四哈希锁 `trading_core_commit`/`strategy_artifact`/`contracts_version`/`execution_binary`、`strategy_config_mapping`、`source_versions`、`toolchain`、`algorithm`、`fixture`/`calendar`/`tick_table` 与逐文件清单）。`gate_status` 不由 G1 自动置 PASS；不提供任何 Phase 1 部署/晋级。
- 包内容按 W3 写集与 W1 闭集：`strategy_artifact_v2.json`、`source/{spec,ir,config}.json`、`python/strategy.py`、`rust/{Cargo.toml,Cargo.lock,src/lib.rs}`、`build/engine.rlib`、`tick_table.json`、`inputs/`（485 个 `b.day.v1`）、`events.jsonl`、`sell_intents.jsonl`、`evidence/{build.json,python.jsonl,rust.jsonl,diff.jsonl,parity.json}`；`evidence/build.json` 绑定 `engine.rlib` 摘要与 `trading_core_commit`。
- 封存使用 W1 `ArtifactPackageBuilder.seal`（无条件真实 J Draft 2020-12 校验）并在发布后再次 `validate_package(..., expected_stage="sealed")`；本次证据中包目录、文件数、清单摘要与读回结果均记入树外 `run-summary.json`。

## 5. 镜像与夹具的硬边界/静态推断限制（HC-1..4 与未证项）

- **HC-1（非双独立供应商）**：`qs.csv` 与 `quest.csv` 因子同链/同源谱系（末日归一化仅差 `2.22e-16`、比值恒近 `45.62`），不得称为两个独立供应商；`tdx.csv` 仅独立交叉核验原价 OHLC/成交量，TDX 独立复权因子未证；上游许可/再分发权未核，本 W3 不据此外发或入仓镜像。
- **HC-2（前复权价差与防前视）**：`quest.csv` 与 `qs.csv` 直接前复权价最大差约 `0.0986` 元，锚 `45.62` vs 拟合 `45.7336` 与舍入规则未获上游说明；禁止宣称两源前复权价完全一致；禁止把窗口末日归一化因子当历史输入；`quest.csv` 前复权列不得充当原价。本次 G1 使用 r2 已冻结的 `qs` 前复权序列（`close_pre`）与 `factor_sha256=qs.csv`，未在运行期重算镜像因子。
- **HC-3（假名化与草案边界）**：镜像为假名化非匿名化（行情+日期可反推标的），不得外发/公开/入仓；§7/§8 原草案 `v0.1-DRAFT` 未批准，本模块按 W2 冻结的 09:30/OPEN/TICK 与 `b.day.v1` 机器口径实现，未私加 volume/quality_flag/event_id 等草案字段，也不把它们当生产契约。
- **HC-4（证据边界与绑定范围）**：技术核验不等于批准；本 W3 只读消费该清单绑定版本，任何镜像变动须重审；W3/G1/独审/卡 A/B 另按总控流程。
- **静态推断/夹具限制**：r2 的 ±10%/ROUND_HALF_UP 涨跌停带为合成静态规则（镜像无官方 limit 字段，仅实测开盘价落入带内）；ST/退市/整理/科创/北交与 `listing_trade_days=252` 为静态占位而非镜像实测，G1 前仍需授权证券主数据复核；账户为合成逐日截面（零持仓 223 / 全可卖 262），非真实账户连续性；`source-config.json` 为夹具侧合成配置快照（非生产配置）；T+1/整手/零可卖等执行语义只覆盖信号层，不含真实费用/滑点/撮合/成交后余额。镜像 505 日含 20 预热（不计有效日）+485 评估日（2024:242、2025:243），满足 `>=252` 日且跨 2 自然年，但本 W3 未取得独立第二复权因子或上游许可裁定。
- **W2 既有边界不修**：`np.mean` 别名静态计数触发 `E99` 的边界（本正例使用 ndarray `.mean()` 单次调用通过）；`iso_time_seconds` dead_code 警告保留；短窗策略内部保护仍需依赖 `b.day.v1` 严格 `2s=18` 门（本模块在加载与双轨前均强制该门，不以策略内部判空代替）。`render_rust`/模板/`config/strategy_fidelity_gates.json` 对 W3 均为只读，未做任何“顺手修复”。
- **未验证/未执行**：真实交易所主数据核对、真实账户/连续资金曲线、真实成交与费用滑点、影子/模拟/实盘、部署/晋级/Phase2、CI workflow 写入、独立审核与卡片授权、镜像许可与独立第二因子、跨机器 MSVC/toolchain 可移植性。本 W3 只证明仓外离线构建、真实 trait 编译对接、Python/Rust 双轨 485 日 7 键对等（全量零漂移）、原件未漂移与 W1 包字节/布局/状态重验；不替代独审、不构成部署或实盘放行。

## 6. 实测、证据与拟提交范围（树外）

证据根：`D:\orca-evidence\path-b-offline\w3-pack\`（本文件、代码与专测不在树外复制；树外含原始核验快照、r1 失败现场与 r2 成功运行、日志/退出码、逐日摘要、三文件 SHA-256、包与清单）。主要实测：

- 开工前/收工后清单与原件：11 份 prep 清单逐条复算（`contract-and-bridge` 5/5、`e1-positive-600570` 65/65、`e1-positive-draft` 30/30、`formal` 56/56、`prechange-snapshot` 31/31 且内层 30/30、`mirror` 4/4、`vendor` 588/588、`w3-ready-fixtures` 父 503/503、`r2` 503/503、`r2-errata` 1/1）；冻结 SDD/基准与关键文件哈希一致；前后只读快照（2566 个 prep 文件 + 5 个 Phase0 文件 + 关键交易仓/主仓文件）无漂移。
- 离线 vendor 包在树外独立可写副本（`scratch/vendor-pack-copy`）按原 `run_offline_cargo.py` 复跑：退出码 0，锁 `3123aaea…`（11 registry +3 local），`cargo build --offline --locked --lib` 0、`cargo test --offline --locked --lib` 0、6 passed/0 failed/0 ignored；原包未运行该脚本、原包字节未改。
- W3 真实运行（`runs/w3g1-20261228-r2`）：源/渲染锁吻合；485 评估日（20 预热）全部通过 W2 `b.day.v1`/events/账户/资金门与严格 `2s=18` 门；真实 trait 桥接锁 `9c365ba8…`（11 registry+3 local）；`cargo generate-lockfile --offline`/`cargo build --offline --locked --lib`/`cargo test --offline --locked --lib` 均退出 0（2 tests passed，含真实 trait 编译约束与驱动）；Python 485 行、Rust 485 行、7 键 485/485 全匹配、零缺/零重/零错序、方向一致率 `100.000000%`、`fast`/`slow` 相对误差 0、价格绝对误差 0.00（0 tick）；意图分布 BUY 215 / SELL 262 / NONE 5 / BLOCK 3（触发 477，触发分母上限 100，required=485）；`fixture_hash=ba643c03bd1dab1f4179e382209610149838f09b65647e053f63321b332d49f0`。封包 502 文件、`manifest_sha256=d65d76a2205cc86d5900fe56e4d1461e108110e0231867b8b035c23a72ac0f20`、`strategy_artifact_v2.json` `ff5f6bd1…`、`engine.rlib` 2,887,772 B `20071e1a…`；W1 `validate_package` 封存与读回均通过（stage=sealed，rust_status=parity-passed，gate_status=PENDING）。
- 保留失败现场：r1 因 Windows 暂存路径（`…/<artifact_id>/<run_id>/.<run_id>.staging-<uuid>/inputs/<长文件名>`）超过 260 字符在 W1 封包阶段失败（退出 2，错误 E01/INPUT_READ_FAILED），未发布最终包；r1 的日志、scratch 与部分 run 目录保留不覆盖；r2 改用树外短暂存根封存后移入最终证据路径并再次 W1 读回，非跳过或降级。
- 专测：`tests/test_path_b_g1.py` 常规 TEMP/TMP 与真实长 TMPDIR（路径长 109）均 `88 passed, 0 failed, 0 errors, 0 skipped`（exit 0）；覆盖清单/源/渲染锁、夹具与 meta、E01/E05/E06/E07 与严格 `2s` 0/17/19/21 长度门、账户部分可卖/T+1/auto_adjust/缺键/超限/配置漂移、事件重复 OPEN/缺 OPEN/停牌矛盾/非法 tick/时钟/涨跌停带/竞价回退/错日/CRLF、Python 轨买卖等值涨跌停/零现金/不足一手/停牌/禁用/未选、7 键逐键负控与逐字段负控、价格 1 tick 边界、均线 1e-9 边界与 P=0、重复/缺失/空序列/252 日 2 年分母、畸形行、确定性 ID/卖意图校验、真实 600570.SH r2 数据只读复核（485 日、18 历史、E01/E06/E07 与 2s 门）。
- 基准回归：W1 `tests/test_path_b_artifact_v2.py`（显式只读外部 J/golden）常规与长 TMPDIR 均 **113 passed**（exit 0）；W2 `tests/test_path_b_render_rust.py` 常规与长 TMPDIR 均 **107 passed**（exit 0）；W1/W2 源文件未改。
- 三文件 SHA-256、全部命令/退出码、逐日摘要（485 行）、前后原件快照、含忽略项污染检查与清理前四核实况、包/清单回读见 `D:\orca-evidence\path-b-offline\w3-pack\logs\`、`\preflight\` 与 `\runs\w3g1-20261228-r2\`；清单 `w3-pack\MANIFEST-SHA256.txt` 不自含并逐条回读。
- 拟提交（待独立审核与卡片 A 后另行执行，本轮未执行）：message `feat(strategy-compiler): add Path B W3 offline real-trait bridge and G1 parity gate [SDD-SYNC: v1.0.0 SPEC-B-G1-001]`；`STAGED_SCOPE_ALLOW=quantstudio/strategy_compiler/path_b_g1.py;tests/test_path_b_g1.py;docs/path-b-g1.md`。当前三文件均未跟踪、未暂存、未提交，工作树留在原树待 Web 岗送独立审核。
