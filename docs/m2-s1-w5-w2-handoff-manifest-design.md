# `RFP-M2-002`（`M2-S1` / `M1-D2`）：`W5 → W2` 17 字段交接契约（Handoff Manifest）技术方案

| 属性 | 值 |
|---|---|
| 文档版本 | `v1.1`（依据《`Step ⑤ / RFP-M2-002 Step ①` 审核回执（`2026-12-15 10:20`）》补正 `G1`–`G8` 与固化细则 1/2/3 裁定） |
| 提案编号 | `RFP-M2-002`（对应结构性任务 `M2-S1` / 批复项 `M1-D2`） |
| 流程阶段 | **Step ① 书面方案修订（`v1.1` 闭合 `G1`–`G8`）→ 进入 Step ③ 隔离 worktree 实施** |
| 上位基线 | `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\spec.md` `v1.0 ACTIVE`（`§5.1`、`§4.2`、`§4.5`、`§4.7`） |
| 主仓基点 | `ee99f1d69dd29ae5d000e28d92b73ac47cfd8160`（`RFP-M2-001` Step ⑤ 本地落盘后 `main`） |
| 归属与编写日期 | 节点 24（Web 页面和三端一致专属会话） / `2026-12-15`（北京时间） |

---

## 一、铁律 18 纯增益判型与铁律 21/22 知识反哺检索留痕（`R1`）

### 1.1 铁律 18 判型声明

- 本提案属于**纯新增契约结构与前置门禁（向后兼容模式可审计）**：
  - 不涉及性能优化；
  - 不修改、不放宽现有 `P0`–`P6` 任何安全闸（五项 `PATH_ARBITRARY_TARGET` / legacy `.gen.json` / `keep_versions` / `IMPORT-FRESHNESS` / `P4_equiv` 全部保持原语义）；
  - 不修改回测撮合引擎内核、不修改第一跳编译器、不修改任何策略源码、不修改 Rust 代码；
  - 对既有未附带 `.handoff.json` 且未传 `require_handoff_manifest=True` 的测试夹具保持向后兼容，但显式记录 `handoff_manifest_status="ABSENT_COMPAT"` 及 `notes` 留痕，禁止静默绕过；一旦显式传入或旁挂 `<source>.handoff.json` 存在，即强制执行 17 字段与 `G1`–`G8` fail-closed 严审。

### 1.2 知识反哺检索留痕（`R1`）

- 检索范围：结构化条目库 `QuantStudio/knowledge/{contracts,db,iron-rules,ops,platform,playbooks,probes,ptrade-deploy,qmt}` 与通用库 `knowleage_base/{05-回测与验证,11-方法论与工程体系}/MOC-*.md`（检索日期：`2026-12-15`）。

```text
知识反哺：[命中] PD-2026-0019（ptrade-deploy/D3/PD-2026-0019.md，2026-12-15）
知识反哺：[命中] PD-2026-0009（ptrade-deploy/D3/PD-2026-0009.md，2026-12-15）
知识反哺：[命中] PD-2026-0002（ptrade-deploy/D2/PD-2026-0002.md，2026-12-15）
知识反哺：[命中] PD-2026-0007（ptrade-deploy/D2/PD-2026-0007.md，2026-12-15）
知识反哺：[命中] 时点防错与安全闸 fail-closed 边界（knowleage_base/11-方法论与工程体系/MOC-方法论与工程体系.md，2026-12-15）
```

- **被采纳要点（依据 / 参考）**：
  1. **旁挂 sidecar 载体路线**（`PD-2026-0019`、`preflight.py:300-345`）：交付物或第一跳源码本体不得内嵌易变元数据（AST 往返会丢注释、内嵌时间戳会破坏黄金哈希比对）。交接 manifest 采用旁挂 `<source>.handoff.json`（或 `deploy.yaml` 显式配置路径 / `run_deploy(..., handoff_manifest=...)` 入参），独立于源码本体。
  2. **BOM 透明兼容**（`PD-2026-0009`）：Windows 编辑器可能写出 UTF-8 BOM，`handoff_manifest` 与对齐报告读取统一使用 `encoding="utf-8-sig"`，避免静默解析失败。
  3. **交付产物确定性隔离**（`PD-2026-0002:10`、`PD-2026-0007:45`、`deliver.py:15-16`）：`deliver.py` 明确禁止向输出产物、转换报告与 `runbook.md` 注入时间戳或绝对路径，以保证三端 parity SHA-256 逐位一致；因此 `spec §5.1` 的 `created_at` 与 `db_path_*` 仅保存在上游输入交接 manifest 与本次运行期 `DeployReport.params/details` 审计记录中，**严禁写入 `deliver.py` 输出文件正文**。
  4. **64 位小写 hex 与跨平台换行规范**（仓内先例 `manual_resolve.py:216-219` 及 `OI-13` 跨平台 LF 归一经验）：SHA-256 校验格式统一要求 64 位小写十六进制；`contract_table.yaml` 哈希走单一真源 LF 归一化 SHA-256（双端同算），`ptrade_backtest_sha256`、`equiv_report_sha256` 与 `source_strategy_sha256` 核对目标文件原字节 SHA-256。
  5. **时点防错与门禁前移**（`MOC-方法论与工程体系.md`）：下游部署段（`W2`）消费上游转换产出（`W5`）前，必须在 `P0` 前置核验源指纹、契约表指纹、源提交及双端对齐裁决，阻断错版本顶包或 `FAIL`/`UNKNOWN` 产物进入模拟/实盘部署。

---

## 二、问题根因与现场代码锚点

1. **当前 `W5 → W2` 交接处尚无运行期 17 字段契约校验**：
   - `runner.py:121-175`（`_p3_input_errors`）当前仅检查 4 项文件级门禁：`PathPolicy` 来源/输出根 containment、`keep_versions` 白名单（`null/5/10`）、以及 `<source>.gen.json` sidecar 存在性。
   - `preflight.py:300-379`（`IMPORT-FRESHNESS`）仅核验 `<source>.gen.json` 的 `gen_ts` 不早于 `source_import.py` 的 mtime，**不校验**上游本地策略哈希、转换后源码哈希、`contract_table.yaml` 哈希、对齐/等价性报告路径与哈希、对齐裁决枚举（`PASS`/`DEGRADED`/`FAIL`/`UNKNOWN`）、`db_path_requested`/`db_path_used` 以及 `source_commit_sha`/`producer_commit`/`created_at`。
   - `config.py:126-137`（`DeployConfig`）尚无 `handoff_manifest` 配置字段。
   - `runner.py:276-316`（`P0_preflight`）尚无 `spec §5.1` 交接 manifest 解析与校验阶段。
2. **工作区碰撞保护现状**：
   - `quantstudio/ptrade_deploy/` 全 17 个文件（含 `config.py`、`runner.py`、`preflight.py`、`contract_table.yaml`）在主仓均处于 `git status` 完全干净态；
   - 而 `quantstudio/strategy_compiler/orchestrator.py` 在 `未完成与独立登记清单.md` 表 6.1 中处于 **` M` 他线保护态**——因此 **`M2-S1` 严禁修改 `orchestrator.py`**，本阶段只落地 `W2` 入口消费/校验侧契约 + 独立生成器 helper（供后续 `W5` 产出端接入，不触碰 `orchestrator.py`）。

---

## 三、`spec §5.1` 17 字段机检契约与审核闭合项（`G1`–`G8` + 细则 1/2/3）

### 3.1 审核细则 1/2/3 已固化裁定

1. **细则 1（已同意）：`alignment_verdict == "UNKNOWN"` 默认阻断部署**
   - 合法枚举严格为 `{"PASS", "DEGRADED", "FAIL", "UNKNOWN"}`；
   - `"FAIL"` 与 `"UNKNOWN"` 同等默认在 `P0_preflight` 阻断部署（`HANDOFF_VERDICT_BLOCKED`）；
   - `"DEGRADED"` 放行并在 `DeployReport.notes` 与 `P0_preflight.details` 显式告警留痕；`"PASS"` 正常放行。
2. **细则 2（已同意）：`contract_table_sha256` 单一真源算法与文件原字节分工**
   - `contract_table.yaml` 哈希算法写死并由生产辅助 `build_handoff_manifest` 与消费校验 `validate_handoff_manifest` 双端同调：
     ```python
     def compute_contract_table_sha256(contract_path: Path | None = None) -> str:
         raw = (contract_path or DEFAULT_CONTRACT_TABLE_PATH).read_bytes()
         norm = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
         return hashlib.sha256(norm).hexdigest()
     ```
   - 目标产物与报告（`ptrade_backtest_sha256`、`equiv_report_sha256`、`source_strategy_sha256`）统一调用 `compute_raw_file_sha256(path)`（原字节 `hashlib.sha256(path.read_bytes()).hexdigest()`）。
3. **细则 3（过渡批已同意）：`require_handoff_manifest` 渐进切换机制**
   - 过渡期 `run_deploy` 默认 `require_handoff_manifest=False`：一旦显式传 `handoff_manifest`、`deploy.yaml` 配置 `handoff_manifest` 或旁挂 `<source>.handoff.json` 存在，**立即强制执行完整 17 字段 + `G1`–`G8` 严审**；仅当三处均缺席时按向后兼容放行并记 `handoff_manifest_status="ABSENT_COMPAT"` + `notes` 留痕。
   - **切换触发条件登记（`OI-M2-S1-STRICT`）**：详见第 5.3 节。

### 3.2 载体定位与发现优先级

当调用 `run_deploy(config_path, *, policy, compat=False, handoff_manifest=None, require_handoff_manifest=False)` 时，按以下优先级确定交接 manifest 文件路径（JSON，UTF-8 编码、以 `utf-8-sig` 兼容 BOM）：

1. 显式函数入参 `handoff_manifest`（若传入非空路径，必须存在且合法，否则 fail-closed）；
2. `deploy.yaml` 顶层 `handoff_manifest` 字段（若配置非空，按相对 `config_path.parent` 或 cwd 解析，必须存在且合法）；
3. 旁挂约定路径 `<resolved_source_path>.handoff.json`（若磁盘存在该文件，自动加载并强制执行 17 字段严审）；
4. 若以上三处均未提供且 `<source>.handoff.json` 不存在：
   - 当 `require_handoff_manifest=True` → `P0_preflight FAIL`，错误码 `HANDOFF_MISSING`；
   - 当 `require_handoff_manifest=False` → 向后兼容放行 `S54` 既有夹具，并在 `P0_preflight.details["handoff_manifest_status"]` 记 `"ABSENT_COMPAT"`、在 `DeployReport.notes` 写入 `"P0 handoff_manifest 缺席（ABSENT_COMPAT 兼容放行；生产接线须提供 17 字段交接 manifest）"`。

### 3.3 17 个必填字段 + 2 个受控可选字段（完整闭合 `G1`–`G8`）

> **防自指与顶包总则**：所有路径类字段（`ptrade_backtest_path`、`alignment_report_path`、`equiv_report_path`、`source_strategy_path`）经解析后**均不得指向交接 manifest 自身**（防止 `SHA-256` 自指死循环），且 `ptrade_backtest_path` 解析后的真实文件路径**必须与本次 `deploy.yaml` 的 `source_path` 为同一物理文件**（`os.path.samefile` 或 `resolve()` 相等，防错包顶替）。

| 序号 | 字段名 | 类型/约束 | 机检校验规则（含 `G1`–`G8` 补全） | 失败错误码 |
|---|---|---|---|---|
| 1 | `artifact_id` | 必填非空 `string` | **`G1`**：`strip()` 非空，不含 `/`、`\`、`..`，不等于 manifest 文件名或 `stem`；**必须等于** `resolved_backtest.parent.name` 或（命中 `policy.source_roots` 时）相对该 `source_root` 的一级导出目录名 `rel.parts[0]`（兼容 `<root>/<strategy_id>/<id>_ptrade.py` 与 `<root>/<strategy_id>/strategy/strategy_ptrade.py`） | `HANDOFF_INVALID_ARTIFACT_ID` / `HANDOFF_ARTIFACT_DIR_MISMATCH` |
| 2 | `ptrade_backtest_path` | 必填非空 `string` | 指向存在的 `.py` 文件；若 `strict_gate=True` 须通过 `policy.ensure_source(..., suffix=".py")`；解析后必须等于本次 `source_path`（防顶包） | `HANDOFF_SOURCE_MISMATCH` / `HANDOFF_PATH_POLICY_VIOLATION` |
| 3 | `ptrade_backtest_sha256` | 必填 64 位小写 hex | 正则 `^[0-9a-f]{64}$`；按 `compute_raw_file_sha256(ptrade_backtest_path)` 逐位相等 | `HANDOFF_HASH_MISMATCH` |
| 4 | `alignment_report_path` | 必填非空 `string` | 解析为真实存在的普通文件，不指向 manifest 自身；**`G4`**：`strict_gate=True` 时必须执行 `policy.ensure_source(resolved, suffix=None)`（resolve + 防 symlink 逃逸 + `source_roots` containment + `is_file`） | `HANDOFF_REPORT_MISSING` / `HANDOFF_PATH_POLICY_VIOLATION` |
| 5 | `alignment_verdict` | 必填受控枚举 | 严格属于 `{"PASS", "DEGRADED", "FAIL", "UNKNOWN"}`；`"FAIL"` 或 `"UNKNOWN"` 阻断部署；`"DEGRADED"` 放行并在 `notes` 与 `P0.details` 显式告警留痕 | `HANDOFF_VERDICT_BLOCKED` |
| 6 | `spec_ref` | 必填非空 `string` | **`G2`**：固化常量 `ACTIVE_SPEC_VERSION = "v1.0"` 与 `ACTIVE_SPEC_SECTIONS = frozenset({"§4.5", "§5.1"})`；正则 `^spec\s+(§[0-9]+(?:\.[0-9]+)*)\s+(v\d+\.\d+)$`，要求章节在 `ACTIVE_SPEC_SECTIONS` 内且版本号匹配当前活跃版本（默认 `"v1.0"`，支持入参 `expected_spec_version` 覆写供升版或测试） | `HANDOFF_SPEC_REF_MISMATCH` |
| 7 | `source_commit_sha` | 必填 40 位小写 Git SHA | **`G5`**：正则 `^[0-9a-f]{40}$`；调用 `git -C <repo_root> cat-file -t <sha>` 核验返回 `"commit"`；`strict_gate=True` 时无 `.git` 仓、git 不可用、非 0 退出码或非 `"commit"` **一律 fail-closed 拒审**（彻底删除自动 `SKIPPED_NO_REPO` 放行；仅 `strict_gate=False` 且显式 `allow_no_git_repo=True` 时方可记 `SKIPPED_NO_REPO`） | `HANDOFF_INVALID_COMMIT` |
| 8 | `alignment_basis` | 必填非空 `string` | **`G3`**：非空字符串；并读取 `alignment_report_path`（`utf-8-sig`，非空）：① 若为 JSON 对象，须含 `alignment_basis` 且规范化连续空白后与 manifest 精确相等，若同时含 `alignment_verdict`/`verdict` 亦须与 manifest `alignment_verdict` 一致；② 若为 Markdown/纯文本报告，正文规范化空白后必须包含 manifest `alignment_basis` 精确子串 | `HANDOFF_ALIGNMENT_BASIS_MISMATCH` / `HANDOFF_VERDICT_MISMATCH` |
| 9 | `equiv_report_path` | 必填非空 `string` | 解析为真实存在的普通文件，不指向 manifest 自身；**`G4`**：`strict_gate=True` 时必须执行 `policy.ensure_source(resolved, suffix=None)`（完整 `resolve + symlink + source_roots containment` 校验） | `HANDOFF_REPORT_MISSING` / `HANDOFF_PATH_POLICY_VIOLATION` |
| 10 | `equiv_report_sha256` | 必填 64 位小写 hex | 正则 `^[0-9a-f]{64}$`；按 `compute_raw_file_sha256(equiv_report_path)` 逐位相等 | `HANDOFF_HASH_MISMATCH` |
| 11 | `contract_table_sha256` | 必填 64 位小写 hex | 正则 `^[0-9a-f]{64}$`；与 `compute_contract_table_sha256()`（当前基线 `648813cd7a5da43e2302e3888c3d8fb72288be0714d5f9ae1e37b0380352974c`）逐位匹配 | `HANDOFF_CONTRACT_MISMATCH` |
| 12 | `transform_policy` | 必填非空 `string` | **`G6`**：对齐仓库真实注册表——从 `quantstudio.strategy_compiler.render._PROFILE_TEMPLATE_MAP`（取 PTrade 键 `"ptrade-default"`）与 `quantstudio.strategy_compiler.design_metadata.VALID_PROFILES`（`"daily-bar-v1"` / `"minute-bar-v1"` / `"daily-open-close-proxy-v1"`）派生受控白名单 `{"ptrade-default", "ptrade-default/daily-bar-v1", "ptrade-default/minute-bar-v1", "ptrade-default/daily-open-close-proxy-v1"}`（废弃旧臆造名） | `HANDOFF_INVALID_TRANSFORM_POLICY` |
| 13 | `source_strategy_sha256` | 必填 64 位小写 hex | **`G8`**：正则 `^[0-9a-f]{64}$`；按以下优先级定位上游本地策略源码真实文件：① manifest 可选 `source_strategy_path`（在 `strict_gate=True` 下亦过 `policy.resolve` 防符号链接逃逸），② 导出目录同级 `source_import_report.json` 内的 `source_path`（及同步核对其中 `design_metadata_resolution.source_sha256` 若存在则必须相等）；定位到源码文件时实算 `compute_raw_file_sha256(...)` 逐位比对（不符报 `HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH`）；**`strict_gate=True` 时无法定位真实可读源码文件一律 fail-closed**；仅 `strict_gate=False` 且未定位到源码时记 `"FORMAT_ONLY_NON_STRICT"` | `HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH` / `HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE` |
| 14 | `db_path_requested` | 必填非空 `string` | 非空字符串，标注转换/对齐请求使用的 DuckDB 路径 | `HANDOFF_INVALID_FIELD` |
| 15 | `db_path_used` | 必填非空 `string` | 非空字符串，标注实际打开的 DuckDB 路径；路径归一化比较（`os.path.normcase` + 斜杠统一）若与 `db_path_requested` 不同，必须提供合规 `db_fallback_reason` | `HANDOFF_DB_FALLBACK_UNEXPLAINED` |
| 16 | `producer_commit` | 必填 40 位小写 Git SHA | **`G5`**：正则 `^[0-9a-f]{40}$`；调用 `git -C <repo_root> cat-file -t <sha>` 核验返回 `"commit"`；`strict_gate=True` 下 fail-closed | `HANDOFF_INVALID_COMMIT` |
| 17 | `created_at` | 必填 ISO 8601 带时区 | `datetime.fromisoformat(...)` 解析成功且 `dt.tzinfo is not None`（禁止 naive 时间戳，严禁写入 `deliver.py` 输出文件） | `HANDOFF_INVALID_TIMESTAMP` |
| 附 1 | `db_fallback_reason` | 条件必填白名单 `string` | **`G7`**：定义白名单常量 `ALLOWED_DB_FALLBACK_REASONS = frozenset({"ISOLATED_SLICE_DB", "TEMP_DATA_ROOT_OVERRIDE", "READONLY_REPLICA_MIRROR", "PROJECT_DATA_DB_FALLBACK"})`；当 `norm(db_path_used) != norm(db_path_requested)` 时必填且必须在白名单内；路径一致时若传了非空值亦须在白名单内 | `HANDOFF_DB_FALLBACK_UNEXPLAINED` / `HANDOFF_DB_FALLBACK_NOT_WHITELISTED` |
| 附 2 | `source_strategy_path` | 受控可选 `string` | **`G8`**：用于显式传递上游本地策略 `.py` 源码路径以便 `W2` 在无 `source_import_report.json` 时复算 `source_strategy_sha256`；受 Schema `additionalProperties: false` 约束，不可指向 manifest 自身 | `HANDOFF_PATH_POLICY_VIOLATION` / `HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH` |

---

## 四、最小改动设计与文件边界（零碰撞表 6.1）

### 4.1 拟改动与新增文件清单（Step ③ 在隔离 LF worktree 实施）

1. **新增 `quantstudio/ptrade_deploy/schemas/w5_w2_handoff_manifest.schema.json`**：
   - JSON Schema Draft-07（`additionalProperties: false`），约束 17 个必填字段 + `db_fallback_reason` / `source_strategy_path` 两个受控可选字段、`alignment_verdict` 四枚举、`transform_policy` 真实注册表 4 项、`db_fallback_reason` 白名单 4 项、`^[0-9a-f]{64}$` 哈希与 `^[0-9a-f]{40}$` 提交 SHA。
2. **新增 `quantstudio/ptrade_deploy/handoff_manifest.py`**：
   - 导出：`ACTIVE_SPEC_VERSION`、`ACTIVE_SPEC_SECTIONS`、`ALLOWED_VERDICTS`、`BLOCKED_VERDICTS`、`ALLOWED_TRANSFORM_POLICIES`（动态/显式对齐 `render._PROFILE_TEMPLATE_MAP` 与 `design_metadata.VALID_PROFILES`）、`ALLOWED_DB_FALLBACK_REASONS`、`SCHEMA_PATH`、`HandoffValidationResult`、`compute_contract_table_sha256`、`compute_raw_file_sha256`、`build_handoff_manifest`、`write_handoff_manifest`、`resolve_manifest_path`、`validate_handoff_manifest`；
   - 读取 JSON / 文本报告统一 `encoding="utf-8-sig"`（采纳 `PD-2026-0009`）；
   - 当环境存在 `jsonschema` 时同步执行 Schema 校验，之后执行 `G1`–`G8`、防自指、防顶包及路径 containment 校验，输出结构化 `HANDOFF_*` 错误码与 `details`。
3. **最小修改 `quantstudio/ptrade_deploy/config.py`**：
   - `DeployConfig` 新增可选字符串字段 `handoff_manifest: str = ""`（`load_config` 校验类型为字符串，缺省 `""` 保持既有 `deploy.yaml` 100% 向后兼容）。
4. **最小修改 `quantstudio/ptrade_deploy/runner.py`**：
   - `run_deploy` 新增两个默认向后兼容的 keyword-only 参数：`handoff_manifest: Optional[str] = None, require_handoff_manifest: bool = False`；
   - 在 `P0_preflight` 段（`_p3_input_errors` 与 `check_import_freshness` 之后、`run_preflight` 之前）接入交接 manifest 解析与校验：
     - 当 `strict_gate=True` 时，传入 `manifest_path` 本身同样先经过 `policy.ensure_source(resolved, suffix=".json")` 校验（`G4`）；
     - 校验失败 → `P0_preflight FAIL`，`details["handoff_manifest"]` 记结构化错误码与状态，调用 `_stop("P0_preflight", ...)`，`P1`–`P6` 全标 `SKIPPED`；
     - 校验通过或 `ABSENT_COMPAT` → 将 `handoff_manifest_status`（`"VALID_PASS"` / `"VALID_DEGRADED"` / `"ABSENT_COMPAT"`）与关键审计字段记入 `stages["P0_preflight"].details` 与 `DeployReport.params`；`DEGRADED` 与 `ABSENT_COMPAT` 显式写 `notes`；
     - **`deliver.py` 不做任何修改**，`created_at` 与 `db_path_*` 绝不透传进交付产物/报告/`runbook.md` 正文。
5. **新增 `tests/test_m2_s1_handoff_manifest.py`**：
   - 全面覆盖 17 字段、`G1`–`G8` 全部正反用例、细则 1/2/3 与 `deliver.py` 跨次 SHA-256 确定性验证。

### 4.2 明确不做清单

- **严禁触碰表 6.1 保护文件**：`quantstudio/strategy_compiler/orchestrator.py`（` M`）、`backtest_engine.py`（` M`）、`run_ptrade_strategy.py`（` M`）、`ptrade_export_tab.py`（` M`）及任何其他在途文件；
- **严禁修改 `quantstudio/ptrade_deploy/deliver.py` 输出格式或策略源码**；
- **严禁修改 `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\`（`v1.0` 冻结目录）及任何 `.rs` 文件**。

---

## 五、验收标准、回退方案与切换触发条件登记（`OI-M2-S1-STRICT`）

### 5.1 Step ③/④ 硬验收门

1. **修前反证必红 + 修后全绿**：在未修改业务代码前在隔离树运行 `tests/test_m2_s1_handoff_manifest.py`（反证必红）；实施后全用例 `PASS`。
2. **`deliver.py` 确定性不被破坏**：同一策略输入、两份仅 `created_at` 不同的合法交接 manifest 分别执行 `run_deploy`，产出的 `<strategy_id>_trade.py`、`report.md`、`runbook.md` 三文件 SHA-256 逐位相等。
3. **关联套件与 `S54` 硬门全绿 / 双层回归门**：
   - Step ③：隔离树内 `tests/test_m2_s1_handoff_manifest.py`、全部 deploy 关联单测与 `S54` 硬门 `0 failed / 0 errors`；
   - Step ④：干净 LF `E_iso` 双层全量回归 `Fail(L2) \ Fail(L1) == ∅`。

### 5.2 回退方案

- 仅在基于主仓最新 `main`（`ee99f1d6`）新建的干净 LF 隔离 worktree/分支 `rfp-m2-002-m2-s1-handoff-manifest` 实施；
- 主仓合并落盘前按铁律 03 建立注解回滚标签，涉改既有文件仅 `config.py` 与 `runner.py` 两文件（零触碰表 6.1 脏文件），可随时一键还原。

### 5.3 切换触发条件登记（`OI-M2-S1-STRICT`，对应审核细则 3）

- **当前过渡状态**：`require_handoff_manifest` 默认为 `False`（但只要存在显式入参、`deploy.yaml` 配置或 `<source>.handoff.json` 旁挂，即强制全量 17 字段 + `G1`–`G8` 严审）。
- **切为默认强制（`require_handoff_manifest=True`）的唯一触发条件（三项同时满足）**：
  1. 表 6.1 中他线在途 `quantstudio/strategy_compiler/orchestrator.py` 完成收敛或解除保护；
  2. `W5` 转换导出链路完成立项改造，在每次 `output/ptrade_export/` 产出 `.py` 与 `.gen.json` 时同步落盘符合本方案 17 字段（含 `G1`–`G8`）的 `<product>.handoff.json`；
  3. 全仓既有 `S54` 与转换/部署集成夹具完成 `.handoff.json` 补齐并经 `S54` 实测 `0 failed / 0 errors` 后，由独立小批提案将受管策略根默认切换为 `require_handoff_manifest=True`。
- **冻结边界说明**：因 `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\未完成与独立登记清单.md` 已随 `v1.0` 冻结，本轮严禁私自改写该冻结文件；本节即 `OI-M2-S1-STRICT` 的正式方案登记锚点，待后续 `spec` 升版或 `M2` 阶段统一归档入清单。
