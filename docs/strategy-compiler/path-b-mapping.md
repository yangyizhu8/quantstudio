# 路线 B 离线渲染与拒转（W2）：封闭映射、b.day.v1 与失败即关闭

> 适用范围：`SPEC-B-MAP-001` / `SPEC-B-REJECT-001`（冻结 SDD v1.0.0，2026-12-27）Phase 1 W2。
> 代码入口：`quantstudio/strategy_compiler/render_rust.py`；
> 模板：`quantstudio/strategy_compiler/templates/path_b_lib.rs.j2`、
> `quantstudio/strategy_compiler/templates/path_b_cargo.toml.j2`；
> 专测：`tests/test_path_b_render_rust.py`。
> 本文件只描述仓外离线工具，不授予运行、服务、交易、部署、Cargo 构建、正例编译、G1、Git 提交或推送权限。

知识反哺：[无命中] 检索面 `knowledge/**`（关键词 `SPEC-B-MAP`、`SPEC-B-REJECT`、`path_b`、`路线 B`、`离线契约`）及经批准的只读项目记忆副本，2026-12-27。
本轮沉淀：N/A（理由：W2 仅新增离线渲染与拒转模块、模板、专测和本映射文档，未形成可机检知识库条目）。

## 0. 依据、边界与已知缺口

- 冻结依据：`C:\Users\Administrator\.orca\bots\antigravity-2\memory\path-b-phase0-20261227\02-跨仓策略转Rust离线契约独立SDD-v1.0.0.md`
  （27349 B，SHA-256 `324abe1b...112158d`）按 §2、§3、§5 W2 实施；
  下游基准为同目录 `01-下游Rust引擎消费契约基准-草案.md`（14773 B，SHA-256
  `b09f9481...f399`），只读参考，不接入交易仓。
- **W3 边界（本任务不执行）**：W2 不运行 Cargo、不编译正例、不构建 runner、不做 G1、
  不打包、不导出镜像、不接触 QuantStudio-trading、生产、服务、外网、账户。W3 需另获批准后，
  在树外 `<证据根>/<run_id>/` 独占 scratch/CARGO_HOME/CARGO_TARGET_DIR、只读拷贝经审依赖副本、
  生成并锁定 Cargo.lock、`cargo build --offline --locked --lib`、`cargo test --offline --locked`
  及离线驱动。**W2 合成的 `pathb_w2_ok` 是结构测试夹具，不是已验通过正例，不能替代 W3 的
  已审 E1 合规 Python 正例、双源脱敏镜像、账户夹具或 G1。**
- 原树基线 `D:\orca\QuantStudio\pathb-p1-w2`，分支 `yangyizhu8/pathb-p1-w2`，
  HEAD 与本地 `refs/remotes/origin/main` 均为 `a7cace073da7a81621fa4fb7da008ba839750311`。
  由于隔离树不含未跟踪/本地排除的 `MEMORY.md` 与 `.dispatcher-federation/memory/MEMORY.md`，
  按总控批准仅读取并核验树外只读副本：
  `QuantStudio-MEMORY.md`（6004 B，SHA-256 `dcca44ec...361e5`）与
  `dispatcher-federation-MEMORY.md`（36330 B，SHA-256 `009e17f8...edf66`）；未复制入树、未修改。
- 未验证/限制：真实下游 trait crate 的编译对接、Cargo.lock/vendor、真实已审 Python 正例、
  双源镜像、逐日 G1、模拟/实盘、部署与晋级均未做；W2 只做封闭静态映射、离线输入守卫、
  Rust 源码渲染与本机算法探针实测（见 §5）。

## 1. 源校验、摘要双锁与封闭白名单

### 1.1 原始 JSON 与双锁

`parse_json_bytes` 先拒空输入、UTF-8 BOM、非法 UTF-8、重复键、`NaN`/`Infinity` 与语法错误；
Spec 与 IR 均从原始字节解析，错误最先落在 E01 SOURCE。随后计算并锁定：

- 原文件字节 SHA-256：`raw_spec_sha256`、`raw_ir_sha256`（另可锁 `python_sha256`、
  `protected_config_sha256`）；
- 默认分隔符规范摘要：`canonical_spec_sha256 = sha256(json.dumps(spec, sort_keys=True,
  ensure_ascii=False).encode("utf-8"))`，**不得**替换为 `separators=(',', ':')`；
- IR 顶层的 `source_spec_sha256` 必须等于该规范摘要，同时调用方可用
  `expected_locks` 指定原件/规范锁；任一不匹配即 E01。IR 规范摘要也另存锁，但等价语义的
  不同格式化不改变规范摘要，原件锁仍逐字节不同。

### 1.2 Spec 交集白名单

调用既有 `contracts.validate_strategy_spec(spec)` 后再执行严格的 W2 白名单（只收窄，不放宽）：

- `spec_version="1.0"`；`strategy_type="timing"`；`asset_class="stock"`；
  `target_platforms` 恰为 `quantstudio` 与 `ptrade-default`；`benchmark`/`initial_capital` 可选外
  不接受额外顶层字段。
- `time_model` 恰为 8 个字段：四类频率全 `1d`，`decision_clock=before_trading_start`，
  `execution_clock=market_open`，`holding_period_unit=trading_day`，
  `signal_data_cutoff=T-1-close`；定时 entry/exit 等额外字段按 E05 拒绝。
- `engine_profile`：`daily-bar-v1` / `bar` / `1d` / `L1` / 深度 `0` /
  `schema_supported=true` / `execution_status=READY`。
- `universe.kind=single_stock`，`parameters` 仅 `code`；代码必须是 `NNNNNN.SH` 或 `NNNNNN.SZ`
  的普通沪深 A 股，按权威 `security_code_rules` 判定为 `main_board` 或 `chinext`，并拒绝
  科创板、北交所、ETF/指数/可转债等（无外部证券主数据快照时，W3 必须用冻结脱敏主数据复核）。
- `hard_filters` 恰为 13 项：11 个布尔全真、`min_listing_trade_days >= 252`、`round_lot = 100`。
- `signals.steps` 恰为 3 步：`ma(close,f)`、`ma(close,s)`、`cross(sources=[f_id,s_id], direction=golden)`；
  整数 `1 <= f < s`，字段仅 `close`；其余操作（pct_change/ema/rolling_amplitude/compare/and/
  rank/top_n/自定义指标/多 cross/反向）均 E03。
- `portfolio`：仅 `single_position`、`max_positions=1`、`rebalance=signal_triggered`、
  `target_weight=1.0`；`risk`：仅 `position_limits`、`max_single_weight=1.0`、
  `cash_buffer=0.0`（额外止损/动态仓位 E07）。
- `execution`：`native` / `open` / `market` / `allow_partial_fill=false`（旧 include=True、
  close/next_open/current_bar/分钟或 tick 均 E05；限价/条件/部分成交 E08）。
- `data_requirements` 仅 1 个 `stock_daily`/`1d`/`["close"]`/`required=true`/`pit_required=true`
  （`lookback = 2*s` 由 IR 重建承载）；`approximations=[]`；`capability_requirements` 仅允许
  `stock_daily_backtest`、`stock_status_filter`、`ptrade_default_public_api`；`costs` 只校验非负
  有限数，原样保留在源 Spec 中（信号层不重算费用/滑点）。
- 保护名单：先以硬编码兜底 `etf_momentum/smallcap_guard/dual_ma_sample` 与
  `config/strategy_fidelity_gates.json` 的 `gates` 键并集核验；配置缺失、不可读、非普通文件、
  坏 JSON 或受保护 `strategy_id` 均 E01，不再像旧 `render.py` 那样静默忽略坏配置。裸 Python
  （无 Spec/IR）E01。

### 1.3 IR 重建逐字段类型核等与 11 节点

调用既有 `contracts.validate_strategy_ir(ir)`，再以 `build_strategy_ir(spec).to_dict()` 重建
并与 IR 逐字段**类型严格**比较（`bool` 不是 `int`，`1` 不是 `1.0`，对象键集/数组长度严格）：

1. UniverseNode ×1；2. 选择 HardFilterNode ×1；3. DataLoadNode ×1；4/5. IndicatorNode ×2
（ma f、ma s）；6. SignalNode ×1（cross golden，快慢严格）；7. PortfolioNode ×1 与
RiskNode ×1；8. ExecutionNode ×1 与执行 HardFilterNode ×1（4 个执行过滤）；
9. DiagnosticNode ×1（`post_close`，字段仅 `entry_signal`、`exit_signal`、`fill_price`），合计 11 个。

`node_id` 与 `output` 各自唯一，`input` 只引用已产生 output；节点九字段、顺序、能力、timing、
`validation_rules`、`parameters` 与 `platform_mapping`（恰 `quantstudio`/`ptrade-default`）
逐项相等。顶层 `strategy_id`、`source_spec_sha256`、`contract_versions`、`engine_profile`、
`time_model`、`metadata`、`strategy_ir_version="1.0"`（字符串）原样封存；任一漂移 E01/E02。

### 1.4 Python 源静态拒转（不执行不可信源码）

`validate_python_source` 只 `ast.parse`，不 `compile`/`exec`/`eval`。可接受形状限定为：

- 仅 `import numpy [as np]`；无其他模块、无 `from` 通配、无动态导入；
- 仅顶层 `initialize`、`before_trading_start`、`handle_data`、`_get_ma` 无装饰器函数与简单不可变常量；
  拒绝 lambda、嵌套函数/闭包、类、async/await、循环、try/with/raise、推导式、global/nonlocal、
  反射（getattr/setattr/eval/exec/open/`__import__` 等）、网络/文件/随机/定时调用。
- `initialize` 必须把 `g.security` 设为 Spec 同一代码；
- `handle_data` 中 `get_history` 恰一次且为字面 `(2*s, '1d', field=['close'],
  security_list=g.security, fq='pre', include=False, is_dict=True)`；**任何 `include=True`
  （旧模板生成件）首先以 E05 CLOCK 拒绝**；窗长 2s 前视/超窗 E05、缺窗 E06；分钟/tick 频率 E05；
  错误复权 E06；字段漂移 E03。
- 位置获取 `get_position(g.security)` 恰一次；`order_value(g.security, cash)` 与
  `order_target(g.security, 0)` 各一次且参数严格（其他 order API/拆单/条件/限价/负量 E08）；
- `_get_ma` 恰被 f/s 调用两次，帮助函数必须是 `.mean()` 后 `round(x, 2)`（未证明等价的
  取整/短十进制近似 E99）；未知可调用 E99。`x = mystery(...)` 等未证明分支不会静默退化。

## 2. `b.day.v1`、事件、账户、资金与定量守卫

### 2.1 日输入（字段封闭，新增离线协议，非现网格式）

`inputs/<prefix>_day_input_<YYYYMMDD>.json`，`prefix = "b_" + sha256(strategy_id UTF-8)`
（完整小写）。顶层恰 21 个字段：

`schema="b.day.v1"`, `strategy_id`, `strategy_version`, `prefix`, `capital_key`,
`config_version`, `spec_sha256`, `ir_sha256`, `params_sha256`, `calendar_sha256`,
`date`, `prev_date`, `asof`, `symbol`, `adjustment_id`, `factor_sha256`, `status_asof`,
`selection`, `history`, `account`, `capital`。

- `capital_key == strategy_id`；`spec_sha256`/`ir_sha256` 与源原件锁、`params_sha256`、
  `calendar_sha256` 与 `DayExpectation` 一一相等；`strategy_version`/`config_version`/`date`
  与期望一致；文件名、父批目录 `run_batch`、`date`/`prev_date`、日历哈希须一致。
- `date`/`prev_date` 按 Asia/Shanghai 交易日历由调用方传入 `calendar_days`（有序唯一 ISO 日期）；
  `prev_date` 必须是 `date` 的前一交易日（禁止自然日减一）；`history` 恰 `2*s` 条，日期严格
  等于该日历在 D 前的连续 2s 个交易日，末日必须是 `prev_date`，禁止缺行缩窗/加入 D 日。
- `asof` 带 `+08:00`，日期为 D 且早于 `09:30:00`；`status_asof` 与每根 `visible_at` 不晚于
  `asof`（bar 的 `visible_at` 日期不晚于 D-1）；`close_pre` 有限正数；`adjustment_id` 非空；
  `factor_sha256` 可对期望锁核复权漂移；任何不可见/未来/错日/乱序 E05/E06。
- `selection` 恰 9 键：`is_st`, `is_suspended`, `is_delisted`, `is_delisting_sorting`,
  `is_star_market`, `is_bse`（布尔）、`listing_trade_days`（非负整数）、`prev_raw_close`
  （有限正数）、`prev_raw_volume`（有限非负数）；它是 D-1 可见原始状态与原始价量，不是预计算信号。
- `account` 恰 `{asof,cash,amount,enable_amount,bought_today}`：`asof` 等于日输入 `asof`；
  `cash` 有限非负且 `cash <= capital.max_position`；股数为整数且 0..4294967295；
  `0 <= enable_amount <= amount`、`bought_today <= amount`；空仓必须全零；非空仓
  `enable_amount <= amount - bought_today`（T+1），`0 < enable_amount < amount` 为部分可卖 E07，
  `enable_amount == amount` 且 `bought_today > 0` 为 T+1 冲突 E07，`amount > 0` 非 100 整数倍
  （尾股）E08；`enable_amount=0` 合法（零可卖不触发卖单）。`bought_today` 用于数据守卫，
  不是动态状态机。
- `capital` 必填 `is_use`, `base_max_position`, `max_position`, `realized_pnl`,
  `auto_adjust`, `min_interval_sec`，可选 `catchup_threshold`：`base_max_position`/`max_position`
  有限正数，`realized_pnl` 有限，`auto_adjust` 必须 `false`，`min_interval_sec` 非负整数，
  `catchup_threshold` 缺省/null 或 `(0,1]`；`is_use=false` 是合法 `DISABLED` 状态、零信号输出，
  不计入有效 G1；禁止按 `base + realized_pnl` 重算 `max_position`。W2 不读取生产配置值。

### 2.2 事件（`events.jsonl`，LF、无 BOM、严格 JSONL）

外层每行恰 11 键：`day`, `asof`, `seq`, `event`, `symbol`, `tick_size`, `halt`,
`limit_up`, `limit_down`, `open_source`, `snapshot`。`event ∈ {OPEN, TICK}`；
`snapshot` 恰 `{open, ts, quotes}`，`quotes` 恰目标单标的 `{last_price, ts}`。

- 唯一 `OPEN` 事件：`day==D`、`asof==D 09:30:00+08:00`、`open_source="official_open"`、
  `halt=false`、`tick_size=0.01`（冻结 tick 表）；`snapshot.open` 与 `Quote.last_price`
  精确相等；`Quote.ts` 与 `asof` 同日同一时刻（新鲜/对齐），**完全不使用 `snapshot.ts` 推时间**
  （可故意填 stale 显示值）。`open`、`limit_up`、`limit_down` 有限正数、在 0.01 网格且
  `limit_down < limit_up`，open 在限制带内；停牌/跌停/涨停执行守卫见 §3。
- 重复 `OPEN`、`OPEN` 在已有时刻/事件之后、`seq` 不严格增、`asof` 倒序、错日、错标的、
  缺 `Quote`、`Quote.ts` 过期/错日、`open_source` 非官方、竞价回退
  （`auction_last_price_fallback` 等）分别 E06/E05；`seq` 重复/倒序、迟到、错序一律失败。
- 非 `OPEN` 拍外层 `open_source="none"`，只记 NONE、绝不重发；可位于开盘前或开盘后，但须
  时间/序不倒退。无唯一 OPEN 时：若 `selection.is_suspended` 或某拍 `halt=true` 有确证停牌
  → 合法 `BLOCK(HALTED)`；否则缺行情无停牌证据 E06；`selection.is_suspended=true` 又出现
  OPEN 为矛盾 E06。
- 事件层不重算 Python 费用/滑点/成交后余额；D 日行情只用于执行检查与定量。

### 2.3 定量、价格与股数

- `tick_size=0.01`（冻结 tick 表）；价格有限正数且十进制在分网格（如 10.005 拒绝 E06）。
- 买单预算 `cash`；`raw = floor(cash / open)`，必须与**精确十进制**同一输入值的 floor 相等；
  跨手边界不一致 E08（例：十进制 `9.9999999999999999 / 0.1`，二进制 float floor=100 而
  精确十进制 floor=99）。通过后向下整手 100；`cash=0` → `BLOCK(ZERO_CASH)`，不足 100 股
  → `BLOCK(BELOW_LOT)`；价格/股数先验后转，超 `4294967295` E08。
- 卖单只支持目标 0 的清仓：仅当 `enable_amount == amount >0`、`bought_today=0`（T+1）、
  `amount % 100 == 0`、未跌停时输出 `amount`；零可卖不触发（空仓 NONE，持仓但 enable=0 NONE）；
  部分可卖 E07、尾股 E08、跌停 `BLOCK(LIMIT_DOWN)`；不得把卖量塞进买回调。
- `DISABLED`（`is_use=false`）零输出、`disabled=true`；隔离命中也零输出 NONE。
- `b.day.v1` 数值字段是 JSON number；`DayExpectation`/`calendar_days` 由 W3 从受控冻结源构造。
  Rust 核心为消除 JSON 十进制与 binary64 的歧义，除数值外还要求相应**规范十进制文本**：
  `Account.cash_text`、`EventSnapshot.open_text`、`OpenEvent.limit_up_text/limit_down_text`；
  W3 驱动必须从原始十进制解析结果（如 `Decimal` 的定点文本）生成这些派生文本，且解析成
  f64 后位模式必须与对应数值一致；这是 §2.2/§2.3 精确十进制跨手/网格校验的输入契约，不是新增
  JSON 字段。

## 3. 渲染契约、独立 Rust 计算与拒转

### 3.1 模板与 crate 结构

`render_rust_crate(source)` 用 Jinja2 渲染：

- `rust/Cargo.toml`（`path_b_cargo.toml.j2`）：package `path_b_signal_engine`、edition 2021、
  `rlib`、`[dependencies]` 为空（无外部 crate，W3 仍需生成/锁定 Cargo.lock 与只读 vendor 副本）。
- `rust/src/lib.rs`（`path_b_lib.rs.j2`）：自包含 `pub mod pathb_core { ... }`（`[PATHB-CORE-BEGIN]`
  / `[PATHB-CORE-END]` 标记内）及外层 `PathBStrategy`/常量/重导出。生成源码**不含**任何
  `unwrap(` / `expect(` / `panic!` 令牌（也禁止 `std::fs/net/process/thread/time`、serde/tokio）。

Rust 核心公开面（W3 驱动从此只读消费）：

- `StrategyParams`（strategy_id、security_code、原件/规范 SHA-256、f/s、round_lot、
  min_listing_days）；`DayInput`（§2.1 闭集 + `Account`/`Capital`/`SelectionState`/`HistoryBar`）；
  `OpenEvent`/`EventSnapshot`/`Quote`/`MarketSnapshot`；`Decision`/`IntentSide`/`SellIntent`/`BuySignal`。
- `SignalEngine` trait 与基线一致：`on_snapshot(&mut self, &MarketSnapshot, &mut Vec<BuySignal>)`；
  其余默认/实现为 `candidate_symbols`、`reset_daily_guard()=false`、
  `request_recompute()=0`、`quarantined_strategy_ids`、`take_panic_events`（空）、
  `inject_quarantined_strategy_ids`。
- `CoreEngine::{new,compute_open_intent,apply_snapshot,take_sell_intent,last_decision,last_error,
  guard_consumed,candidate_symbols,inject_quarantined,preopen_block_decision}`；
  `PathBStrategy` 同形委托。W3 驱动必须先 `CoreEngine::new(params,day,open_event)` 校验并装载日输入；
  唯一开盘事件由 `apply_snapshot`（或 `PathBStrategy::on_snapshot`）消费一次；重复事件设错
  `E06 DUPLICATE_OPEN_EVENT`、不追加；买信号只推入 `out`，卖意图存于 `pending_sell` 由
  `take_sell_intent` 独立写 `sell_intents.jsonl`；NONE/BLOCK 不产出订单。
- `rendered_params()` 提供与渲染源一致的参数；W3 必须用同一冻结源生成 `DayInput` 并绑定
  W1 包 `source/config.json`、`rust/Cargo.toml`、`rust/src/lib.rs` 与锁文件。

### 3.2 独立算法锁定

- **NumPy float64 求和顺序**：`numpy_pairwise_sum` 复现 NumPy 的 pairwise 归约
  （n<8 顺序；n<=128 八路累加 + `((r0+r1)+(r2+r3))+((r4+r5)+(r6+r7))` + 尾部；n>128 递归
  按 `n/2` 向下取 8 的倍数分裂），`numpy_mean_tail` 仅取末 window 并除以 `window as f64`。
  测试含 `[1e16]+[1.0]*129` 等使左到右与 NumPy 平均值位模式不同的向量，并与实际
  `numpy.mean` 逐位比较。
- **binary64→两位十进制 half-to-even**：`round_binary64_2_half_even` 取 IEEE-754 位模式，
  用精确无符号大整数展开 `mantissa*100`/`2^d`，对余数做精确 half-to-even，再格式化两位；
  **不使用** `(x*100.0).round()/100.0`、短十进制近似或未舍入判向。等值严格按舍入后的
  `fast`/`slow` 字符串（同两位小数）比较；`.xx5`、相邻 binary64（`nextafter` 两侧）、
  实际 Python `round(x,2)` 输出均实测，差异即阻断。
- **确定性 ID**：SHA-256（Rust 自实现，无外部依赖）输入为紧凑无空格、非 ASCII 不转义的
  JSON 数组 `[strategy_id,strategy_version,params_sha256,date,symbol,side,"market_open",0]`；
  `side` 仅大写 `BUY`/`SELL`；买与卖各自独立调用同一决策核取 `id`，不依赖进程/随机/tick 序号。
- **状态机**：方向只使用大写 `BUY`/`SELL`/`NONE`/`BLOCK`；`fast>slow && amount==0` 才
  BUY，`fast<slow && enable_amount>0` 才 SELL，其余 NONE；相等 NONE；涨停/跌停、零现金、
  不足一手按 BLOCK 并保原因；`is_use=false` 为 DISABLED 零输出；隔离命中候选空/NONE；
  `panic` 由下游隔离，W2 生成码不含 panic 令牌。单次开盘 guard 防重复事件；不做盘中 reset/重算。
- **E09 边界**：W2 提供渲染输出相邻守卫 `verify_digest_ref`、`verify_unique_refs`、
  `validate_relative_output_path`、`validate_output_location`（Git 仓外）、`validate_render_state`
  （BYPASS 冒充 PASS、live 旁路、parity PASS 而 rust pending 等状态矛盾）；完整包/manifest/J
  仍是 W1 权威入口。

### 3.3 错误模型（首错关闭）

`PathBRenderError` 的 `to_dict()` 恰且仅含八字段：
`code`, `stage`, `strategy_id`, `node_id`（节点 id 或字段路径）, `day`, `expected`,
`actual`（脱敏/截断）, `source_hash`。`stage ∈ entry/source/data/generate/build/parity`；
错误按入口→源→数据→生成→构建→比对顺序首个失败即抛，不产出可用包、不复用绿标、不自动切路径；
合法 NONE/BLOCK 保留原因参与对齐。代码类：

| 码 | 类 | W2 实际触发示例 |
|---|---|---|
| E01 | SOURCE | 重复键/BOM/非有限、原件/规范锁冲突、Spec/IR 版本/顶层漂移、裸 Python、受保护 `strategy_id`/配置不可核、手改生成件摘要不符 |
| E02 | GRAPH | 11 节点重复/循环/错序/孤立/未知 input、能力/timing/validation_rules/参数/`platform_mapping` 漂移 |
| E03 | OP | 多股/ETF/指数、pct_change/ema/rolling_amplitude/compare/and/top_n/自定义指标、多 cross/反向、非白名单组合 |
| E04 | PY | 动态导入、反射、eval/exec/open、匿名/嵌套回调、循环/try/类/async、网络/文件/随机/定时 |
| E05 | CLOCK | `include=True`（旧模板）、D 日/分钟/tick/未来数据、close/next_open/current_bar、竞价回退、时钟错位/开盘 09:30 不符 |
| E06 | DATA | 错日/迟到/缺行情无停牌、缺窗/非 2s、复权漂移、非法 tick/非有限/倒序、错误日历/运行批 |
| E07 | STATE | 账户/资金缺键、资金键冲突、`enable_amount` 部分可卖/T+1 冲突、负现金、动态仓位、auto_adjust、超限额 |
| E08 | ORDER | 限价/条件/拆单/非整手/尾股、股数越界、浮点-十进制跨手不一致、跌停/涨停执行边界 |
| E09 | PACKAGE | 摘要冲突、重复引用、路径逃逸/仓内输出、旁路冒充 PASS、状态矛盾 |
| E10 | BUILD | **仅诊断契约**（W2 不构建；`to_dict` 八字段、默认 stage=build） |
| E11 | PARITY | **仅诊断契约**（W2 不做 G1；默认 stage=parity） |
| E99 | UNKNOWN | 无法证明完整映射的未知调用/分支/类型，禁止退化为恒空/近似/只转买侧 |

离线入口 `python -m quantstudio.strategy_compiler.render_rust --spec <json> --ir <json>
--python <py>` 成功时 stdout 输出 JSON 摘要并返回 0；失败时 stdout 为空、stderr 仅输出八字段诊断
JSON 且非零退出（E05 等）；不写任何文件、不产出包。

## 4. W2 实测、证据与未验证项

- 专测：`tests/test_path_b_render_rust.py`，含 Python 源/日输入/事件/账户/资金/定量守卫、
  模板封闭性、E01–E11/E99 八字段、**实际 Rust 探针**（用 `rustc` 仅编译从模板抽出的
  `pathb_core` 算法探针，不运行 Cargo、不编译生成正例 crate、不跑 G1）：NumPy 均值逐位、
  `.xx5`/相邻 binary64 实际 Python `round(x,2)`、精确十进制/浮点跨手边界、SHA-256 ID、
  BUY/SELL/NONE/BLOCK/空仓/等值/持仓/零可卖/涨跌停/隔离/禁用/单次 guard/重复事件。
- 常规专测：`107 passed, 0 failed, 0 errors, 0 skipped`（exit 0）。
- 真实长临时路径（`TEMP/TMP/TMPDIR` 同指实测 109 字符的真实长临时根，测试内临时目录/文件名
  保持短前缀）：`107 passed, 0 failed, 0 skipped`（exit 0）。
- 既有编译器核心 8 文件回归：`110 passed, 4 failed, 0 errors, 0 skipped`（exit 1），4 项与
  开工前基线逐项一致（`run_card.example.json` 的 `run_card_version` 1.0 vs schema const 1.1、
  `design_metadata_resolution=None` ×3），零新增回归；W1 专测在只读外部 J/golden 环境变量下
  `113 passed, 0 failed, 0 skipped`（exit 0），零新增回归。
- 测试命令/环境/路径/退出码、JUnit、日志、只读输入前后哈希、五文件快照与
  `MANIFEST-SHA256.txt` 详见树外证据目录 `D:\orca-evidence\path-b-offline\w2-render\`；
  本节不替代独立审核，也不回填自审结论。
- 待独立审核/初验：本文件与代码不回填自审结论；拟提交信息与精确 `STAGED_SCOPE_ALLOW` 为
  - message：`feat(strategy-compiler): add Path B W2 offline Rust render and rejection [SDD-SYNC: v1.0.0 SPEC-B-MAP-001] [SDD-SYNC: v1.0.0 SPEC-B-REJECT-001]`
  - `STAGED_SCOPE_ALLOW=quantstudio/strategy_compiler/render_rust.py;quantstudio/strategy_compiler/templates/path_b_lib.rs.j2;quantstudio/strategy_compiler/templates/path_b_cargo.toml.j2;tests/test_path_b_render_rust.py;docs/strategy-compiler/path-b-mapping.md`
- 未执行：暂存/提交/推送/删树/挂卡、W3、Cargo 构建、正例编译、G1、依赖/锁/vendor、服务/生产/
  交易仓/外网/账户/镜像导出/MEMORY 修改；独立审核与主人终验另批。
