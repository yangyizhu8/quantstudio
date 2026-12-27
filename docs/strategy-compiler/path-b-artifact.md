# 路线 B 离线产物 v2（W1）：打包、J 兼容层与独立状态校验

> 适用范围：`SPEC-B-PACK-001`（冻结 SDD v1.0.0，2026-12-27）Phase 1 W1。
> 代码入口：`quantstudio/strategy_compiler/artifact_v2.py`；专测：`tests/test_path_b_artifact_v2.py`。
> 本文件只描述仓外离线工具，不授予运行、服务、交易、部署、Git 提交或推送权限。

知识反哺：[无命中] 检索面 `knowledge/**`（关键词 artifact/offline/契约/离线）与 `.specify/memory/constitution.md`，2026-12-27。
本轮沉淀：N/A（理由：W1 仅新增离线校验模块与专测，未形成可机检知识库条目）。

## 0. 依据、边界与已知缺口

- 冻结依据：`C:\Users\Administrator\.orca\bots\antigravity-2\memory\path-b-phase0-20261227\02-跨仓策略转Rust离线契约独立SDD-v1.0.0.md`
  （27349 B，SHA-256 `324abe1b...112158d`），按 §4、§5 实施 W1；J 原件冻结 SHA-256 为
  `1c9b9202260b1b0ba8fa3858d2be53ef2780ad9d696e683b7c77b186ff232ad2`（SDD §1）。
- 本模块只在仓外离线目录处理包与证据：不读取/写入 QuantStudio-trading，不访问生产、实盘、服务、
  外部平台、Web/GUI、Rust 构建或 W2/W3 文件；Phase 1 任何状态都禁止部署。
- **无条件原 J 要求（r2 修正）**：正式打包（`seal`）、验包（`validate_package`）、晋级
  （`validate_promotion`/`validate_deployment`）和签出/回执（`build_outer_review_receipt`/
  `validate_outer_review_receipt`）**无条件要求**真实冻结指纹的原 J 并通过完整 Draft 2020-12
  校验；缺失、摘要不匹配、`jsonschema` 不可用或 schema 校验失败一律拒绝。不存在 gap 记录、
  `False` 开关、跳过路径或覆盖期望哈希参数；无 J 不会发布/生成最终 `<run_id>` 包（staging 清理，
  已发布副本二次校验失败也会移除新建目录）。原 J 只能由调用方通过显式外部输入提供：
  `PATH_B_ARTIFACT_V2_SCHEMA` 或参数 `schema_path`，其文件 SHA-256 必须等于 SDD 冻结摘要
  `1c9b9202...232ad2`。
- **测试替身隔离**：专测中的合成 Draft 2020-12 schema 只在测试进程内通过 pytest `monkeypatch`
  替换模块的 `FROZEN_J_SCHEMA_SHA256` 并设置临时环境变量，用于验证分层/字节/状态/政策；
  生产模块不内置任何 J 仿制品，也不接受覆盖指纹的参数或环境后门。测试还包含真实指纹强制下
  拒绝合成替身的负例。
- **仍存外部验证缺口（不伪造）**：允许访问的仓内与 Phase 0 memory 中没有原 J 或既有 golden
  的合法本地副本，本环境因此未实际验证真实原 J Draft 2020-12 与既有 golden；对应外部集成测试
  在未提供合法外部输入时 skip，这属于“未验缺口”而非通过路径。待提供合法外部副本后补跑。

## 1. 离线包布局、封闭文件目录与分阶段状态

### 1.1 目录与不可覆盖

仓外每次新建不可覆盖的 `<root>/<artifact_id>/<run_id>/`：

- `artifact_id` 必须是规范小写 UUID（8-4-4-4-12 小写十六进制）；`run_id` 必须匹配
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`。包目录名必须等于 `run_id`，父目录名必须等于
  `artifact_id`（`LAYOUT_MISMATCH`）。
- 包目录与包根必须位于 Git 仓库之外（向上不存在 `.git`，否则 `PACKAGE_INSIDE_GIT_REPO`）。
- `ArtifactPackageBuilder` 先在 `.run_id.staging-<uuid>` 独占创建 staging 目录，所有写入使用
  `xb` 独占创建；失败清理 staging，**不发布**最终 `<run_id>` 目录；目标已存在直接
  `OVERWRITE_REFUSED`，绝不覆盖既有包或既有证据。

### 1.2 封闭文件目录（白名单）

除 `manifest.json` 自身（由 builder 在 seal 时写入，禁止列入 `files`，否则
`MANIFEST_SELF_LISTED`）外，包内只允许下列路径；`inputs/` 是唯一动态前缀：

| 路径 | 归属阶段 |
|---|---|
| `strategy_artifact_v2.json` | source |
| `source/spec.json`, `source/ir.json`, `source/config.json` | source |
| `python/strategy.py` | source |
| `rust/Cargo.toml`, `rust/Cargo.lock`, `rust/src/lib.rs` | rust |
| `build/engine.rlib`, `evidence/build.json` | built |
| `tick_table.json`, `events.jsonl`, `sell_intents.jsonl` | evidence |
| `evidence/python.jsonl`, `evidence/rust.jsonl`, `evidence/diff.jsonl`, `evidence/parity.json` | evidence |
| `inputs/**`（至少 1 个文件） | evidence |

其他任何路径（含未列文件 `UNLISTED_FILE`、越白名单路径 `PATH_NOT_ALLOWED`）一律拒绝。
实际文件必须与 manifest `files` 一一对应；列出文件缺失（`MISSING_FILE`）、空文件
（`EMPTY_FILE`）、大小或 SHA-256 不符（`SIZE_MISMATCH`/`HASH_MISMATCH`）全部拒绝。

### 1.3 阶段与状态机

阶段顺序：`source → rust → built → evidence → sealed`，manifest 的 `stage` 必须与实际登记的
文件集合一致（不得登记晚于声明阶段的文件，`STAGE_CONTRADICTION`；缺少该阶段必需文件
`STAGE_REQUIRED_FILE_MISSING`）：

| stage | 必需文件（累计） | Rust / 对等状态约束 |
|---|---|---|
| source | J、source 三件、`python/strategy.py` | J 必须省略整个 `rust_artifact` |
| rust | + rust 三件 | J 仍省略 `rust_artifact`（无真实编译库，禁造假） |
| built | + `build/engine.rlib`、`evidence/build.json` | J `rust_artifact.status=built`；`evidence/build.json` 必须 `status=built` 且锁定当前库 SHA 与 manifest `trading_core_commit`；无 parity 证据 |
| evidence | + tick 表、inputs、events/sell、四条证据、`evidence/parity.json` | parity `PASS` ⇒ J status `parity-passed`；parity `FAIL` ⇒ J status 保持 `built`（保留原构建证据并标本轮失败） |
| sealed | 同 evidence 全部文件 | 只允许 parity `PASS` + J status `parity-passed`；`FAIL` 包禁止封存（`SEALED_PARITY_REQUIRED`） |

- `gate_status`（`PENDING`/`PASS`/`BYPASS`）与构建状态相互独立；G1 通过不会自动产生 gate PASS。
- `evidence/parity.json` 必需字段：`verdict`（大写 `PASS`/`FAIL`）、`days`（≥252）、`years`（≥2）、
  `fixture_hash`、`rust_artifact_sha256`、`strategy_artifact_sha256`、
  `python_output_sha256`、`rust_output_sha256`、`key_count`（≥1）。后两者为 64 位小写 sha256；
  其绑定的构建、产物与 fixture 必须与当前字节一致（`PARITY_BINDING_MISMATCH`）。
- 任意状态矛盾（`STATE_CONTRADICTION`/`BUILD_STATE_CONTRADICTION`/`SEALED_PARITY_REQUIRED`）阻断。
- `evidence/python.jsonl`、`evidence/rust.jsonl`、`evidence/diff.jsonl` 必须是非空、UTF-8、LF、
  无 BOM、每行合法 JSON 对象、无重复键的 JSONL；全部 JSON 解析拒绝重复键、BOM 与非有限数。

## 2. 原 J 兼容层与新包严格层的严格分层

### 2.1 新包严格层（`validate_new_artifact_document`，W1 离线新包专用）

顶层字段**精确白名单**：必填 `artifact_id`、`name`、`contracts_version`、`gate_status`、
`python_artifact`、`config_version`、`created_at`；可选 `rust_artifact`；任何额外键
`EXTRA_FIELD` 拒绝。

- `artifact_id`：规范小写 UUID（旧 J 的 `^[0-9a-f-]{36}$` 在此收紧；大写、无连字符、36 位
  任意字符均 `NON_CANONICAL_UUID`）。
- `name`：非空字符串；`contracts_version` 必须 `"1.0.0"`；`gate_status ∈ {PASS, BYPASS, PENDING}`；
  `config_version` 非空；`created_at` 必须 RFC3339 带时区（`INVALID_RFC3339`）。
- 顶层不新增任何键（包括不得添加 `gate_bypassed`——它只存在于独立 `manifest.json`）。
- `python_artifact` 子对象白名单：仅 `path`、`sha256`，均必填；`path` 固定 `python/strategy.py`，
  `sha256` 为 64 位小写十六进制。
- `rust_artifact` 若提供，白名单：`path`、`sha256`、`status`；`path` 固定 `build/engine.rlib`，
  `status ∈ {built, parity-passed}`；`status=pending` 的引用必须整体省略，出现即
  `RUST_PENDING_REF_MUST_BE_OMITTED`（不造假哈希）。

### 2.2 原 J Draft 2020-12 兼容层（只读、外部显式输入、无覆盖参数）

- `load_external_j_schema(schema_path=None)`：仅接受显式外部文件（普通文件、非链接、非空）；
  文件 SHA-256 **始终**必须匹配冻结常量 `FROZEN_J_SCHEMA_SHA256`，函数没有 expected 参数；
  不提供时抛出 `ExternalInputRequired("J_SCHEMA_EXTERNAL_INPUT_REQUIRED")`，文件不存在
  `J_SCHEMA_EXTERNAL_INPUT_MISSING`，摘要不符 `J_SCHEMA_DIGEST_MISMATCH`。
- `validate_j_original(payload, schema_path=None)`：原层同样只使用冻结指纹；用
  `jsonschema.Draft202012Validator` 全校验；**不做**新包 UUID/子对象白名单收紧。`jsonschema`
  缺失即 fail-closed（`J_SCHEMA_VALIDATOR_UNAVAILABLE`），schema 非法
  `J_SCHEMA_INVALID`，载荷不符 `J_SCHEMA_VALIDATION_FAILED`。
- `validate_j_golden_fixtures(golden_dir=None, schema_path=None)`：接受单个 `.json` 文件或目录；
  **仅匹配** `strategy_artifact_v2*.json`。混合目录中 `order_event`/`order_intent`/
  `position_snapshot` 等其它 `.json` 被忽略，不解析也不校验；空目录、仅含不匹配文件或单个不匹配
  文件均以 `J_GOLDEN_NO_MATCH`（E01）拒绝。匹配项**只调用**原 J 兼容层
  （`validate_j_original`，冻结指纹与 Draft 2020-12 全校验不变），返回
  `layer="original-j-compatibility-only"`、`golden_source`、`golden_dir`、`golden_pattern`、
  `results`；不调用 `validate_new_artifact_document`。无外部输入同样 fail-closed。
- 分层验证：旧 J 可接受的宽松载荷（非规范 UUID、子对象额外字段、缺 `config_version`/`created_at`）
  由原层放行、由新包严格层拒绝（专测使用明确标注为 `SYNTHETIC-TEST-ONLY` 的合成 Draft 2020-12
  schema 仅验证机制，不冒充原件或证据）。
- `validate_package` 对包内 J 始终先过新包严格层，并无条件叠加原 J Draft 2020-12 层；外部
  schema 摘要必须同时匹配冻结常量与 manifest `hashes.contracts_version.j_schema_sha256`，
  否则 `J_SCHEMA_DIGEST_MISMATCH`/`CONTRACT_LOCK_MISMATCH`。没有“记录缺口后继续”的分支。

## 3. 独立 `manifest.json` 契约

manifest 顶层字段精确白名单，缺必填即 `MISSING_FIELD`，额外键 `EXTRA_FIELD`（含试图写
`manifest_sha256` 等自哈希字段）：`manifest_version`（`"b.manifest.v1"`）、`phase`（仅
`"phase1"`）、`usage`（仅 `"offline-only"`）、`stage`、`artifact_id`、`run_id`、`gate_bypassed`、
`gate_status`、`gate`、`shadow_status`、`strategy_config_mapping`、`source_versions`、`toolchain`、
`algorithm`、`fixture`、`calendar`、`tick_table`、`files`、`hashes`。

### 3.1 四哈希锁与来源

`hashes` 精确白名单（必要键 + 可选 `environments`）：

1. `trading_core_commit`：7..64 位十六进制提交标识，必填非空；缺失或格式错拒绝。
2. `strategy_artifact`：必须等于包内 `strategy_artifact_v2.json` 原字节 SHA-256（`LOCK_MISMATCH`）。
3. `contracts_version`：对象仅 `version`、`j_schema_sha256`；`version` 必须 `"1.0.0"` 且与 J
   一致，`j_schema_sha256` 必须等于冻结 J 原件 SHA-256（`CONTRACT_LOCK_MISMATCH`）。
4. `execution_binary`：64 位小写 sha256 或显式 `null`。`null` 时 `shadow_status` 必须
   `NOT_RUN`（`SHADOW_CONTRADICTION`），且任何晋级均被阻断。
5. 可选 `environments`：每个环境必须锁定同一 `{contracts_version:"1.0.0", j_schema_sha256:冻结值}`
   契约；漂移即 `CONTRACT_LOCK_MISMATCH`（将来双环境接入口径）。

### 3.2 来源、映射与配置字段

- `strategy_config_mapping` 精确白名单：`artifact_id`（与 manifest 一致）、`strategy_id`、
  `strategy_version`、`config_version`（与 J 一致）、`capital_key`（必须等于 `strategy_id`）、
  `prefix`（必须 `b_` + `sha256(strategy_id UTF-8)`）、`spec_sha256`/`ir_sha256`/`config_sha256`
  （必须等于对应 `source/*.json` 原字节哈希）。`source/config.json` 必须是 JSON 对象且
  `strategy_id`/`strategy_version`/`config_version`/`capital_key` 与映射一致。
- `source_versions` 必填至少 `quantstudio_commit`（7..64 位十六进制）、`strategy_spec_version`、
  `strategy_ir_version`，值均非空。
- `toolchain` 必填至少 `python`、`packaging`；`algorithm` 必填 `adjustment`
  （必须 `same-source-pre`）、`signal_clock`、`rounding`，均非空。
- `fixture`、`calendar`、`tick_table` 在 source/rust/built 阶段必须为 `null`；在
  evidence/sealed 阶段必须为对象：
  任一在 source/rust/built 阶段为非 `null`（无论对象形状）一律明确 `STAGE_CONTRADICTION`。
  - `fixture`：`fixture_hash` 64-hex、`days >= 252`、`years >= 2`、`path` 为 `inputs` 或
    `inputs/...`（非 `inputs` 时必须已列入 manifest）；可选 `description`。
  - `calendar`：`calendar_id`、`sha256`（64-hex）、`source` 非空；可选 `path`（须在包白名单且
    若给出须已列入）。
  - `tick_table`：`path` 固定 `tick_table.json`、`sha256` 必须等于该文件字节摘要。
    `tick_table.json` 必须为合法非空 JSON。
- `files`：非空列表，每项精确白名单 `{path,size,sha256}`；路径安全、闭集目录内；`size > 0`；
  `sha256` 64-hex；按路径规范化大小写/Unicode 检测重复与碰撞（`DUPLICATE_PATH`/
  `CASE_COLLISION`/`UNICODE_COLLISION`）。`manifest.json` 不得列入。

### 3.3 gate、批准来源与旁路

`gate` 精确白名单：`source`、`r5_status`、`r6_status`、`conversion_approved`、
`approval_evidence`、`bypass_approval`。

- `approval_evidence` 为列表；每项精确白名单 `kind`、`receipt_id`、`sha256`，可选 `path`
  （给出时必须是包内白名单已列文件且字节摘要匹配，否则 `APPROVAL_EVIDENCE_MISMATCH`；
  未列则 `APPROVAL_EVIDENCE_MISSING`）。
- `bypass_approval` 为 `null` 或精确白名单 `{approved,approved_by,reference,scope,approval_sha256}`：
  `approved` 必须 `true`，`approved_by`/`reference` 非空，`scope` 必须 `"paper"`（其它一律
  `BYPASS_SCOPE_FORBIDDEN`），`approval_sha256` 64-hex。
- 状态不变量：
  - `gate_status=PENDING`：`gate_bypassed=false`、`conversion_approved=false`、
    `bypass_approval=null`；不得声称已批准；PENDING 不构成放行。
  - `gate_status=PASS`：`gate_bypassed=false`、`conversion_approved=true`、
    `r5_status=PASS` 且 `r6_status=PASS`、`bypass_approval=null`；`approval_evidence` 必含
    `kind` 为 `r5`、`r6`、`conversion` 的证据（缺证 `GATE_APPROVAL_EVIDENCE_MISSING`/
    `GATE_APPROVAL_INCOMPLETE`）。
  - `gate_status=BYPASS`：**当且仅当** `gate_bypassed=true`；必须有合法
    `bypass_approval`（scope=paper）且 `approval_evidence` 含 `kind=bypass` 且其 `sha256`
    等于 `bypass_approval.approval_sha256`（`BYPASS_APPROVAL_REQUIRED`/
    `BYPASS_APPROVAL_EVIDENCE_MISSING`），且 `conversion_approved=true`。
  - 其它组合（旁路冒充 PASS、BYPASS 但 `gate_bypassed=false`、非 BYPASS 但
    `gate_bypassed=true`、J 与 manifest `gate_status` 不一致）一律
    `BYPASS_STATE_CONTRADICTION`/`GATE_STATE_CONTRADICTION`。
  - 旁路不能跳过拒转、打包或 G1：所有文件/字节/状态/对等证据检查对所有 gate 状态一视同仁。

### 3.4 `shadow_status` 与 `execution_binary`

`shadow_status ∈ {NOT_RUN, PASS, FAIL}`。`execution_binary=null` 时必须 `NOT_RUN`
（`SHADOW_CONTRADICTION`）；`PASS`/`FAIL` 可与已锁定的 `execution_binary` 组合（均为静态
状态；PASS 才可能满足未来晋级政策）。

### 3.5 manifest 不自哈希 / 外层审核回执

manifest 不含自哈希字段（严格白名单直接拒绝）。`compute_manifest_sha256(package_dir)`
计算原字节摘要；`build_outer_review_receipt`/`validate_outer_review_receipt` 提供树外回执结构
`{manifest_sha256, reviewer, verdict, reference}`，校验摘要等于当前 manifest 原字节 SHA-256
（被篡改即 `MANIFEST_DIGEST_MISMATCH`）。生成/验证回执（签出入口）同样先无条件调用
`validate_package` 重验包与原 J；无外部 J 即拒绝。回执 verifier 不替代独立审核。

## 4. 双引用、逐文件字节与路径安全

`validate_package(package_dir, j_schema_path=None, expected_stage=None)`
按固定顺序独立重验（可用于打包、W3 读入、签出）：

1. 包目录存在、非链接、位于仓库外；`manifest.json` 存在、非链接、非空、严格 JSON。
2. manifest 结构与全部字段/锁/gate 不变量校验；布局名绑定 `<artifact_id>/<run_id>`。
3. 扫描整棵树：拒绝 symlink/junction/Windows reparse point（`SYMLINK_REJECTED`）、非普通文件
   （`NON_REGULAR_FILE`）、非法路径段、大小写/NFC 碰撞；排除 `manifest.json` 后逐文件比对：
   - manifest 列出路径必须在闭集目录、不得晚于声明阶段、不得为 manifest 自身；
   - 列出但缺失 `MISSING_FILE`；实际存在但未列 `UNLISTED_FILE`；空文件 `EMPTY_FILE`；
     大小/摘要不符 `SIZE_MISMATCH`/`HASH_MISMATCH`；
   - 阶段必需文件与 inputs 数量检查。
4. 新包 J 严格层 + **无条件**原 J 冻结指纹与 Draft 2020-12 全校验（缺失/不匹配/验证器不可用
   即拒，无 gap 分支）；J/ manifest 交叉核 `artifact_id`、`gate_status`、`gate_bypassed`、
   `config_version`、`contracts_version`。
5. 四哈希锁与映射/源码文件摘要核验。
6. **双引用**：
   - Python：`python_artifact.path == python/strategy.py` 已在 manifest 列出，实际字节
     SHA-256 必须等于 J `python_artifact.sha256`（`DUAL_REF_HASH_MISMATCH`）。
   - Rust：`rust_artifact.path == build/engine.rlib` 已列出，实际字节摘要必须等于 J
     `rust_artifact.sha256`（`DUAL_REF_HASH_MISMATCH`）；未构建阶段必须整体省略，built 及之后
     必须存在。
7. 构建/对等状态机（见 §1.3）；`evidence/build.json` 必须绑定当前库与提交锁；
   `evidence/parity.json` 绑定当前库、J 与 fixture；`evidence/*.jsonl` 完整性。
8. tick_table、fixture/calendar 路径与审批证据路径/摘要最终核验。

包内不出现 `manifest.json` 的 `files` 自列；所有比较基于**原字节**，`contracts_check.py` 顶层检查
或 Rust 反序列化不能替代本入口。路径验证拒绝：绝对路径、盘符、UNC、`~`、反斜杠、`.`/`..`、
空段、控制字符、Windows 非法字符/保留设备名、尾随点/空格；并在文件系统上逐级检查链接组件与
解析后仍位于包根内。

## 5. 晋级 / 部署政策（Phase 1 一律禁部署）

- `validate_deployment(package_dir, target=...)`：先完整校验包（无条件要求冻结指纹原 J 与
  Draft 2020-12）；随后**无条件**抛出 `PHASE1_DEPLOYMENT_FORBIDDEN`（`target` 任意、gate/build
  任意状态均拒）。
- `validate_promotion(package_dir, target="paper"|"live")`：先校验包（同样无条件要求原 J）；
  再应用政策：
  - **live**：永远拒绝 BYPASS（`BYPASS_LIVE_FORBIDDEN`，与 phase 无关）；非旁路需 gate
    `PASS`、parity-passed、shadow `PASS`、非空 `execution_binary` 锁；即使全部满足，Phase 1
    仍以 `PHASE1_DEPLOYMENT_FORBIDDEN` 阻断。
  - **paper**：BYPASS 仅限**另批** paper 实验位：需 `gate_status=BYPASS`、`gate_bypassed=true`、
    合法 `bypass_approval.scope="paper"` 及匹配的 `bypass` 证据、R5/R6 PASS、parity-passed、
    shadow `PASS`、非空 `execution_binary` 锁；缺任一即 `PROMOTION_BLOCKED`（不满足政策）；
    即使满足，Phase 1 仍以 `PHASE1_DEPLOYMENT_FORBIDDEN` 阻断。
  - `PENDING` 永不具备晋级资格；`execution_binary=null` 或 `shadow_status != PASS` 不得晋级。
- `check_promotion_eligibility(manifest, target=...)` 是纯政策函数（返回 `(eligible, reasons)`），
  不绕过 Phase 1 部署拦截；用于负例与未来 Phase 2 预审。W1 不提供任何实际部署/启动代码。

## 6. 离线 API 速查

```python
from quantstudio.strategy_compiler import artifact_v2 as av2

# 1) 新包：独占 staging -> seal（无条件校验冻结指纹原 J；失败清理、不发布）
builder = av2.ArtifactPackageBuilder(root, artifact_id, run_id)  # root 必须在 Git 仓外
builder.add_text("source/spec.json", spec_json_text)
# ... 添加策略实际产生的文件；只有实际添加的文件会出现在 manifest.files
report = builder.seal(manifest_data)             # 缺外部 J/摘要错/验证器缺失/校验失败均拒绝
# report.manifest_sha256 供外层回执锁定

# 2) 独立重验（W3 读入/签出同样调用）
report = av2.validate_package(package_dir)       # 使用环境变量中的外部 J；无则拒绝
report = av2.validate_package(package_dir, j_schema_path=r"...\strategy_artifact_v2.schema.json")

# 3) 原 J 兼容层 / golden（仅原层）
av2.validate_j_original(payload, schema_path=external_j)
av2.validate_j_golden_fixtures(external_golden_dir, schema_path=external_j)

# 4) 外层回执 / 政策（回执也先重验包与原 J）
receipt = av2.build_outer_review_receipt(package_dir, reviewer="...", verdict="PASS", reference="...")
av2.validate_outer_review_receipt(receipt, package_dir)
av2.check_promotion_eligibility(manifest, target="paper")
av2.validate_deployment(package_dir, target="paper")   # Phase 1 恒抛 PHASE1_DEPLOYMENT_FORBIDDEN
```

`ArtifactV2Error` 携带 `code`（E09 PACKAGE / E01 SOURCE 等）、`reason`、`detail`、`stage`、`path`，
`to_dict()` 可序列化；`ExternalInputRequired` 为外部原件/验证器缺失的 fail-closed 子类。
所有正式入口签名中不存在 `require_j_schema`、`expected_j_schema_sha256`、
`expected_schema_sha256`、`expected_sha256` 等绕过参数；传入即 `TypeError`，不会成功发布/验包/
晋级/签出。

## 7. 实测与证据（树外）

- 首包证据原样保留：`D:\orca-evidence\path-b-offline\w1-pack\`；r2 修正证据原样保留：
  `D:\orca-evidence\path-b-offline\w1-pack\r2\`；r3 最小修正证据新建于
  `D:\orca-evidence\path-b-offline\w1-pack\r3\`（含 r2→r3 diff、全文 diff、命令日志、JUnit、
  三文件 SHA-256、只读输入前后摘要核验、锚点、四核预检、`MANIFEST-SHA256.txt`）。
- r3 修复：C1 在 source/rust/built × fixture/calendar/tick_table 九组合均明确
  `STAGE_CONTRADICTION`；C2 `test_golden_validation_uses_original_layer_only` 在断言缺失前
  `monkeypatch.delenv(PATH_B_ARTIFACT_V2_GOLDEN_DIR)`；C3 golden 支持单文件/混合目录仅匹配
  `strategy_artifact_v2*.json` 并拒绝空匹配；测试临时根与子目录缩短，长 `TMPDIR`（实测 108
  字符）通过。
- W1 全量真实外部输入实测：进程内设置
  `PATH_B_ARTIFACT_V2_SCHEMA=D:\orca-evidence\path-b-offline\readonly-ref\schemas\strategy_artifact_v2.schema.json`
  （SHA-256 与冻结值 `1c9b9202...232ad2` 一致）与
  `PATH_B_ARTIFACT_V2_GOLDEN_DIR=D:\orca-evidence\path-b-offline\readonly-ref\fixtures`，
  `python -m pytest tests/test_path_b_artifact_v2.py -q` → **113 passed, 0 failed, 0 skipped**；
  真实 J 与 `strategy_artifact_v2.golden.json` 均实际加载，只读输入运行前后 SHA-256 与 mtime
  不变；测试替身仅用于隔离机制单测，真实集成测试不使用替身。长 `TMPDIR` 复测同为 113 passed。
- 受影响域原 8 文件离线回归 r3 重跑：110 passed, 4 failed；4 项仍为既有基线失败（run_card 示例
  `run_card_version` 1.0 vs schema const 1.1；`design_metadata_resolution=None`），既有文件零修改、
  仅 3 个允许新增未跟踪文件；r2 静态归因结论不变，详见 r2
  `regression-baseline-attribution.txt` 与 r3 回归日志。
- 所有文件未暂存、未提交、未合入、未推送、未清树。r1/r2 历史证据（含 r2 `pre-fix-repro.log`
  的无 J 记录 gap 仍发布复现）原样保留不覆盖。
- 拟提交（待独立审核与卡片 A 批准后另行执行，本轮不执行）：
  - message：`feat(strategy-compiler): add Path B W1 offline artifact_v2 packaging and validator [SDD-SYNC: v1.0.0 SPEC-B-PACK-001]`
  - `STAGED_SCOPE_ALLOW=quantstudio/strategy_compiler/artifact_v2.py;tests/test_path_b_artifact_v2.py;docs/strategy-compiler/path-b-artifact.md`
- 独立审核：本文件与代码不回填自审结论；待独立质检审计员只读审核。
