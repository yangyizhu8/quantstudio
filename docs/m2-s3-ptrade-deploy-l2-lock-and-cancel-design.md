# `RFP-M2-004`（`M2-S3` / `OI-03` / `T5`）：`ptrade_deploy_svc` 跨进程 L2 锁补齐与 `cancel()` 落盘时序修复技术方案

| 属性 | 值 |
|---|---|
| 文档版本 | `v1.3`（响应 `2026-12-16 15:50` 两问裁定：增补 `test_d2_04b` 单点豁免、阶段 ②~③ ~8ms 过渡窗说明及 Layer 1 复用口径） |
| 提案编号 | `RFP-M2-004`（对应结构性任务 `M2-S3` / 台账 `OI-03` / 移交任务 `T5`） |
| 流程阶段 | **Step ③ 闭合（Commit A）+ Step ④ 单点豁免修订（Commit A2）/ 隔离 LF 验收（待 Step ⑤ 用户裁定后入库 `main`）** |
| 上位基线 | `D:\miniQMT策略实盘\docs\qs-convert-chain-three-end-unified-20261212\spec.md` `v1.0 ACTIVE`（`§4.2`、`§6.1`、`§8 M2`）、`T5-PTRADE-DEPLOY-LOCK-EVAL-20261209.md` 与用户批复 `D4 = 选型 A` |
| 主仓基点 | `430bdea10c8c33dba899eab355d4682e4a5c7fa2`（`RFP-M2-003` Step ⑤ 本地合入后 `main`） |
| 前置解锁 | `N3` 硬前置已闭环（T1 合并进主仓已完成，`runner.py` M3 第三刀断奶 `7b74cfe4` 已落盘） |
| 归属与编写日期 | 节点 24（Web 页面和三端一致专属会话） / `2026-12-16`（北京时间） |

> **铁律 20 保温态强制声明（必须保留）**：本方案及后续 `M2-S3` 实施范围**仅限 Python 侧 Web 部署服务层（`quantstudio/web/services/ptrade_deploy_svc.py`）与对应测试**，不含任何 `.rs` 文件或 Python↔Rust 语义对齐工作。项目铁律 20 当前处于保温状态（仅部分落地），**`M2-S3` 不承担铁律 20 落地义务，任何后续报告亦严禁宣称已满足铁律 20**。

---

## 修订记录（`v1.0 → v1.1`）

| 审核项 / 裁定 | 问题或要求摘要 | `v1.1` 闭合落点 |
|---|---|---|
| `C1`（锚点与表述） | `ptrade_convert_svc.py:525-527` 在主仓不存在（实为 443 行、`L429-431`）；「主仓唯一已落盘 L2 锁」表述不实 | 见 `§2.1` 全量盘点（7 处 `ManifestStore` + `LockScope` 实名；区分 `writers._LockScope`；指出父进程 `web/services` 13 模块未接）；`§4.3` 细则 2 改引 `ptrade_convert_svc.py:429-431` |
| `C2`（取锁前存在性） | `LockScope.hold` 会 `mkdir parents`（`lock_scope.py:169`），先取锁会给不存在 `job_id` 建 `.manifest_locks`；消除孤儿记录状态码「或」歧义 | 见 `§3.1` 与 `§3.4.1`：取锁前校验格式/`job_dir.is_dir()`/至少一核心文件存在（全无则 `404` 零建目录）；仅 `manifest.json` 无 `job.json` 固定抛 `409 NOT_FOUND("任务进程不可达")` |
| `C3`（legacy 无 `attempt`） | `_arbitrate` 第 2 步对无 `attempt` 磁盘记录会拒写，需兼容既有夹具 `test_web_deploy_ptrade_fix.py:603/692/907/1446` | 见 `§3.3` 第 2 步分支 B：`attempt in (None, 0)` 兼容放行第 2 步并仍受第 3/4 步守卫；`attempt >= 1` 拒写；新建保持 `attempt: 0` |
| `C4`（只读/恢复） | 保留 `_recover()` `production_readonly` 早退（`svc:396-397`）；只读模式任何路径均禁建 `.manifest_locks` | 见 `§3.1`、`§3.2`、`§3.4.3`、`§3.4.4` 与 `T5-12`：`_recover()` 保留早退；`create()`/`cancel()`/`resolve()`/`_lock_scope_for()`/`_job_lock()` 全防线拒建 `.manifest_locks` |
| `C5`（范围与异常/淘汰） | 补 QMT 同族登记；明示 `create` 跨进程建单不在本批 L2 覆盖；补 `LockTimeoutError` 映射与 `_lock_scopes` 无运行期淘汰说明 | 见 `§3.1`、`§3.2`、`§3.4.3`、`§4.2`、`§4.3` 细则 3：补齐 `qmt_svc.py` 同族；明示 `create` 跨进程并发边界；`LockScopeError` 经 `http_status` 映 `409`、后台线程不覆写；`_lock_scopes` 仅 `shutdown()` 清理 |
| `C6`（测试与新增行为） | 补 5 类测试并显式标注「未确认保留 `_procs`」为新增行为 | 见 `§3.4.1`、`§4.3` 细则 2 与 `§5.1`（扩至 `T5-01`–`T5-15` 共 15 类用例，含 `T5-06` 标注与 `T5-11`–`T5-15`） |
| 细则 ① / ② / ③ 裁定 | ① 同意单生产文件；② 同意未确认保留 `_procs`；③ 有条件同意另立项（含 QMT 同族） | 已全额固化于 `§3.4.1`、`§4.1`、`§4.2`、`§4.3` |
| `v1.2`（Step ③ `C1`） | `§5.1`/`§5.2` 将 `T5-09`–`T5-11` 标为 `须全绿`，与基点实际 `14F/2P`（`11` 预期缺陷红 + `3` 新行为红）冲突；同步标注 `test_web_deploy_ptrade.py` 在 `430bdea1` 未入库 | 已更新 `§5.1`、`§5.2`：标明 `T5-09`–`T5-11` 为 `修前必红（新行为）`，载明修前 `14F/2P`（`11` 预期 + `3` 新行为）与在库 `5` 套回归边界 |
| `v1.2`（Step ③ `C2` + 2 条建议） | `_recover()` 持 `_job_lock(jid)` 未捕获 `LockTimeoutError`，外部长持锁将致 `PTradeDeployManager.__init__` 崩溃；`create()` spawn 失败清理缺日志；`proc.terminate()` 未包 `OSError` | 已更新 `§3.4.3`/`§3.4.4`/`T5-13`：`_recover()` 逐作业捕获 `LockTimeoutError` 记警告跳过且不改磁盘；`create()` spawn 失败清理记 `logger.warning`；`cancel()`/`_monitor()` 阶段 ② `proc.terminate()` 包 `OSError` 防跳过阶段 ③ |
| `v1.3`（`2026-12-16 15:50` 两问裁定） | `test_d2_04b_kill_effective_records_exit` 因 L988 仅等 `proc.kill_calls >= 1` 未等 `_monitor` 阶段 ③ L2 落盘（实测 `8.23ms`）导致 8/10 竞态失败；另确定 L1 复用口径 | 已按裁定 1 修订 `§4.1`/`§4.2`/`§5.1`/`§5.2`：准予 `tests/test_web_deploy_ptrade_fix.py` L988 后 +1 行有界等待（原三断言零改），记录阶段 ②~③ 约 `8ms` 过渡窗语义，并按裁定 2 载明复用 L1 工件 |

---

## 一、铁律 18 纯增益判型与铁律 21/22 知识反哺检索留痕（`R1`）

### 1.1 铁律 18 判型声明

- 本提案属于**纯并发安全性恢复与落盘时序修复**：
  - 不涉及性能优化，不改变既有吞吐假设；
  - 不改变对外 REST API 路由与响应字段契约（`api/ptrade_deploy.py`、`client.ts`、`DeployPage.vue`、CLI `qs-compile deploy`、PyQt `deploy_tab.py` 零改动）；
  - 不修改、不放宽 P3-2 阶段分档安全闸（`EARLY_PHASES` vs `KERNEL_PHASES` / `unknown`、`manual_check="required"`、`manual_resolve` 前像/幂等/退出确认）与 `ManifestStore` 守卫（`enforce=True`、`job_id` + `attempt` 身份校验、`TERMINAL_STATES` 不可逆）；
  - 不触碰表 6.1 ` M` 保护文件，不修改具体策略源码、不修改 `v1.0` 冻结目录、不修改 Rust 代码、Step ①–④ 不触碰 `QuantStudio-trading`。

### 1.2 知识反哺检索留痕（`R1`）

- 检索范围：结构化条目库 `QuantStudio/knowledge/{contracts,db,iron-rules,ops,platform,playbooks,probes,ptrade-deploy,qmt}`、交接基线 `T5-PTRADE-DEPLOY-LOCK-EVAL-20261209.md` 与 `R2-EXPORT-CANCEL-SHORT-PLAN.md`，以及通用库 `knowleage_base/11-方法论与工程体系/MOC-方法论与工程体系.md`（检索日期：`2026-12-16`）。

```text
知识反哺：[命中] R2-EXPORT-CANCEL-SHORT-PLAN §9–§10（docs/evidence/web-agent/n23-review-fix-20261125/R2-EXPORT-CANCEL-SHORT-PLAN.md，2026-12-16）
知识反哺：[命中] T5-PTRADE-DEPLOY-LOCK-EVAL M1②（qs-r23-20261208-002201/.../handover/T5-PTRADE-DEPLOY-LOCK-EVAL-20261209.md，2026-12-16）
知识反哺：[命中] PD-2026-0007（ptrade-deploy/D2/PD-2026-0007.md，2026-12-16）
知识反哺：[命中] OPS-2026-0003（ops/D5/OPS-2026-0003.md，2026-12-16）
知识反哺：[命中] 时点防错与安全闸 fail-closed 边界（knowleage_base/11-方法论与工程体系/MOC-方法论与工程体系.md，2026-12-16）
```

- **被采纳要点（依据 / 参考）**：
  1. **三段式取消与统一锁内仲裁**（`R2-EXPORT-CANCEL-SHORT-PLAN §9.3–§9.4, §10.3`）：所有写入必须走锁内「以磁盘为唯一权威」的四步仲裁（`job_id` → `attempt` → 终态 → 取消/超时意图）；`cancel()` 必须按「① 锁内判态并落意图 → ② 锁外 `terminate/kill/wait` → ③ 回锁重读磁盘提交」执行；严禁持 L2 锁等待子进程退出，且全局锁序严格单向无环（绝不在持 L2 锁内部回取 `self._lock`）。
  2. **每作业 `LockScope` 实例缓存与 OS 文件锁同一性区分**（`T5-PTRADE-DEPLOY-LOCK-EVAL §3`）：跨进程互斥靠 `FileLock` 物理路径（`job_dir/.manifest_locks/l2-*.lock`）担保；但 `LockScope._local = threading.local()` 保存在实例上（`lock_scope.py:114-121`），因此同进程必须通过 `self._lock_scopes[job_id]` 缓存唯一 `LockScope` 实例，防止同线程嵌套取锁破坏 `depth` 计数并自死锁。
  3. **覆盖全写点与反盲区校验**（`OPS-2026-0003`）：不能只修 `cancel()` 单点；必须枚举 `ptrade_deploy_svc.py` 全部 `7` 处写点与 `1` 处只读点逐条封口，并对 P3-2 独有的 `phase.json` / `manual_check` / `resolve()` / `_monitor()` 超时语义做专项保真，不机械照搬 `export_svc`（`R2 §2` 已证不同构）。
  4. **单生产文件最小完备收敛**（`PD-2026-0007` 回归经验）：`ptrade_deploy_child.py`（L64/L158/L169）与 `ManifestStore`（`artifact_manifest.py:345-420`）已持 L2 锁并在锁内校验 `job_id` + `attempt`；仅父进程 `ptrade_deploy_svc.py` 缺失 L2 锁与取消先落盘仲裁，本批将生产改动收敛到单个文件，同时做并发真窗口竞态验证。

---

## 二、主仓现状核实、候选树差异披露与全量写点清单

### 2.1 主仓现场事实核实（基于 `430bdea1` 实测）

1. **目标文件干净无碰撞**：`quantstudio/web/services/ptrade_deploy_svc.py`（670 行）在主仓 `git status` 为完全干净状态，不在 `未完成与独立登记清单.md` 表 6.1 ` M` 保护集合中。
2. **主仓 L2 锁现状盘点与候选树差异披露（`C1` 纠偏）**：
   - **主仓既有 `ManifestStore` / `LockScope` 使用实况**：经 2026-12-16 全量检索主仓 `quantstudio/` 源码，已有 `7` 处模块使用 `ManifestStore`（其内部 `artifact_manifest.py:345, 372` 持有作业/清单级 L2 `LockScope`）：`quantstudio/core/adapters.py`、`quantstudio/strategy_compiler/qmt_deploy.py`、`quantstudio/web/jobs/export_child.py`、`quantstudio/web/jobs/ptrade_convert_child.py`、`quantstudio/web/jobs/ptrade_deploy_child.py`、`quantstudio/web/jobs/qmt_convert_child.py`、`quantstudio/web/jobs/qmt_deploy_child.py`；另有 `4` 处直接引用 `LockScope`：`quantstudio/core/artifact_manifest.py`、`quantstudio/strategy_compiler/qmt_deploy.py`、`quantstudio/web/jobs/ptrade_convert_child.py`、`quantstudio/web/jobs/ptrade_deploy_child.py`（注：`quantstudio/pipeline/writers.py:816, 849` 为不同类的进程内表级 `RLock` 包装 `_LockScope`，不提供跨进程文件锁）。
   - **主仓父进程 Web 服务层缺失实况**：与子进程侧形成对照，主仓 `quantstudio/web/services/` 全部 `13` 个服务模块（含 `ptrade_deploy_svc.py`、`export_svc.py`、`ptrade_convert_svc.py`、`qmt_svc.py` 等）目前均未接入 `LockScope`；`T5-PTRADE-DEPLOY-LOCK-EVAL §2.2`（2026-12-09 对照候选树 `qs-r23-20261208-002201` 提交 `7450094f`）曾标注 `export_svc.py` 与 `ptrade_convert_svc.py`「已修」，而主仓截至 `430bdea1` 实测尚未合入该 R-2 v3 改造。
   - **处置边界（`C5` / 细则 ③）**：本提案严格遵守 `D4 = 选型 A` 与 `M2-S3`/`OI-03` 既定范围，**仅改造 `ptrade_deploy_svc.py`**，不越权修改 `export_svc.py`、`ptrade_convert_svc.py` 或 QMT 同族 `qmt_svc.py`（三者均作为后续独立提案在第四节显式登记）。

### 2.2 `ptrade_deploy_svc.py` 全量写点（W1–W7）与只读点（R1）实测清单

| 编号 | 位置（行号） | 写入目标 / 动作 | 当前持锁 | 跨进程 L2 锁 | 实测并发缺陷与竞态后果 |
|---|---|---|---|---|---|
| `W1` | `_persist()`（L80-86） | `atomic_json(job.json)` | 仅 `self._persist_lock` | **无** | 与 `ptrade_deploy_child`（持 `ManifestStore` L2 锁读 `job.json`）及 `manual_resolve` 无共同互斥锁 |
| `W2` | `create()`（L168-232） | `ACTIVE` 冲突检查（L168-176）→ 建目录并预留写 `job.json`（L207-208）→ `spawn`（L211）→ 补登 `pid`/`create_time` 并覆写 `job.json`（L225-228） | `L168` `with self._lock:` **提前结束于 L176**；`L208`/`L215`/`L228` 仅 `_persist_lock` | **无** | ① 冲突检查到预留落盘之间未持有同一 `self._lock`，并发 `create()` 可绕过同 `target_key`/`source_sha256` 互斥；② L224 注释写「回锁补登 pid，若期间已取消保留终态」，但实际既未持锁也未重读磁盘——直接把内存中 `state="running", intent="none"` 整份覆写，**可抹除窗口期内并发写入的 `intent="cancel"` 或终态** |
| `W3` | `_monitor()` 超时分支（L241-265） | `proc.terminate/kill/wait`（L244-257）→ 设 `job["intent"] = "timeout"`（L258）→ `_phase_guard()` → `_persist(job)`（L263） | **无 `self._lock`**，仅 `_persist_lock` | **无** | 超时先 `terminate/wait` 才设内存 `intent="timeout"`，期间 `_finish()` 或并发 `cancel()` 可能先完成或改写状态；末尾直接落盘内存 `job` 存在相互覆盖风险 |
| `W4` | `_finish()`（L309-347） | 持 `self._lock` → 若 `job.intent in ("cancel","timeout")` 写 `exit_code` 并 `_persist(job)`（L312-316）；否则验产物后读盘 `prev_state`、`check_transition`、写 `done`/`err` 或 `_record_late_completion` | `self._lock` + `_persist_lock` | **无** | ① 判据 `L312` 读的是内存 `job` 参数而非锁内磁盘权威；② L314 在已取消情况下仍调用 `_persist(job)` **回写 `job.json`**，既违背「迟到结果不得改写 `job.json`」纪律，也会改变 `job.json` 原始字节从而破坏 `manual_resolve` 的 `before_snapshot_sha256`；③ L317 读 `manifest.json` 与子进程 `finalize_job`（L157）之间无跨进程 L2 锁 |
| `W5` | `_recover()` / `_reconcile()`（L394-483） | 构造阶段扫描磁盘，对 `cancelled`/`timeout`（L406-418）及非终态（L421-483）执行复核并 `_persist(job)` | **无**（在 `__init__` 内），仅 `_persist_lock` | **无** | 启动恢复期若残余子进程仍在最后一次 `ManifestStore.finalize_job` 写入窗口，父子无跨进程 L2 锁协调 |
| `W6` | `resolve()`（L572-617） | `self._lock` 内读 `job`、判 `_exit_confirmed`、调用 `manual_resolve.resolve()`（`manual_resolve.py:376, 408` 写 `pre_resolve_snapshot.json` 与 `job.json`）、回填 `self._jobs[job_id]` | `self._lock`（未持 `_persist_lock`） | **无** | `manual_resolve.py` 直接 `_atomic_write(job.json)`，不持 `_persist_lock` 也不持 L2 锁；若残余监控线程或子进程并行触发写/读，缺少跨进程 L2 串行保护 |
| `W7` | `cancel()`（L619-660） | 调 `status()`（L620）→ 改 `stored["intent"] = "cancel"`（L634，**仅写内存不落盘**）→ `proc.terminate/kill/wait`（L638-652）→ `_phase_guard` → `_persist(job)`（L658） | **全程无 `self._lock`**，仅末尾 `_persist_lock` | **无** | **最高风险（同 R-2 核心竞态）**：① 在 `proc.wait()` 完成之前磁盘 `job.json` 仍为 `intent="none"`，子进程与 `_finish()` 看到无取消意图可照常提交 `state="done"`；② 全程不持 `self._lock`，并发 `cancel()` 与 `_finish()`/`_monitor()` 同时修改同一 `job` 字典并覆写磁盘 |
| `R1` | `status()`（L484-525） | 读 `self._jobs` / `job.json` 与 `manifest.json`，不调用 `_persist()` | 无 | 无 | 不写盘（符合只读契约）；但 L496-504 直接原地修改内存 `self._jobs[job_id]` 引用字典的 `state`/`error`，并发 `status()` 与 `_finish()` 存在内存字典竞态 |

---

## 三、核心设计方案（同构对接 `ManifestStore` + 无环锁序 + 统一仲裁 + P3-2 分档保真）

### 3.1 父子同源跨进程 L2 锁与每作业单实例缓存

与子进程 `ptrade_deploy_child.py`（L63-65, L157-169）及 `artifact_manifest.py`（L345-350, L372）**100% 同锁根、同锁键、同锁级**：

```python
# 1. 每作业唯一 LockScope 实例缓存（由叶锁 self._scopes_lock 保护）
#    lock_root = job_dir / ".manifest_locks"
#    lock_name = f"manifest:{self._manifest_path(job_id).resolve()}"
#    锁级别   = LockLevel.L2（default_timeout = 10.0）
```

- **同进程可重入保障与无运行期淘汰策略（`C5`）**：`LockScope` 的 `_local = threading.local()` 记录 `stack` 与 `held[key].depth`（`lock_scope.py:114-121, 150-152`）。通过 `self._lock_scopes[job_id]` 缓存同一作业的唯一 `LockScope` 实例，保证同一线程内嵌套调用 `_job_lock(job_id)` 时由 `depth` 正确重入，不触发 `FileLock` 自死锁。**运行期不对 `self._lock_scopes` 执行自动淘汰**，避免在驱逐窗口期并发线程新建 `LockScope` 破坏同一线程 `depth` 重入同一性；单条目仅保存轻量锁路径与线程局部栈，在部署作业低频规模下内存可控；仅在 `shutdown()` 中等待全部监控线程 `join` 完成后执行 `self._lock_scopes.clear()`。
- **跨进程互斥保障**：父进程 `PTradeDeployManager` 与子进程 `ptrade_deploy_child`（通过 `ManifestStore`）生成的路径均为 `<job_dir>/.manifest_locks/l2-manifest_<slug>-<sha1>.lock`，指向同一个操作系统文件锁。
- **取锁前存在性硬门（`C2`）**：鉴于 `LockScope.acquire()` 会调用 `path.parent.mkdir(parents=True, exist_ok=True)`（`lock_scope.py:169`）且 `_lock_scope_for()` 会准备锁目录，任何外部可见入口（`cancel` / `resolve`）在调用 `_job_lock(job_id)` **之前**必须先校验 `job_id` 格式、路径 containment、`job_dir.is_dir()` 及至少存在 `job.json` 或 `manifest.json`，严禁先取锁从而为不存在的 `job_id` 凭空创建 `<job_id>` 或 `.manifest_locks` 目录。
- **`production_readonly=True` 严格只读边界（`C4`）**：
  - 保留 `_recover()` 在 `self.production_readonly` 为 `True` 时的早退（`ptrade_deploy_svc.py:396-397`）；
  - `__init__`（L61-62 不建 `deploy_dir`）、`_persist()`（L81-82 早退）、`resolve()`（L581-582 抛 `403`）、`create()` 入口与 `cancel()` 入口均严格禁止写盘；在 `_lock_scope_for()` 与 `_job_lock()` 内部同样加只读防线（`self.production_readonly` 为 `True` 时绝不 `mkdir`，直接抛 `PTradeDeployError("FORBIDDEN", "生产只读模式禁止创建作业锁", status=403)`），确保只读模式下**任何路径（含 `create`/`cancel`/`resolve`/`_recover`）均不得创建 `deploy_dir`、`job_dir` 或 `.manifest_locks`**。
- **L2 锁异常映射契约（`C5`）**：
  - 同步入口（`create` / `cancel` / `resolve`）捕获 `LockScopeError`（含 `LockTimeoutError` / `LockOrderError`），一律经 `quantstudio.core.job_contract.http_status(exc.code)`（`job_contract.py:47-51`）映射并抛出 `PTradeDeployError(exc.code, str(exc), status=http_status(exc.code), detail=exc.detail)`（其中 `LOCK_TIMEOUT` / `LOCK_HELD` / `LOCK_ORDER_VIOLATION` 均映射 HTTP **`409`**）；
  - 后台线程（`_finish()` / `_monitor()`）捕获 `LockTimeoutError` 时，严禁覆写 `job.json` 或将状态误判为 `done`/`cancelled`，记录结构化 `warning` 日志并保留进程句柄交由后续探测/恢复流程接管。

### 3.2 全局严格偏序防死锁契约（静态无环证明）

全体方法严格遵守单一偏序，**绝不允许逆序获取或持锁等待外部进程退出**：

```text
层级 1：self._lock              （管理器级结构互斥：防并发 create 冲突 / resolve 与创建协调）
   ↓
层级 2：_job_lock(job_id)       （作业级 OS 文件锁 LockLevel.L2：父子跨进程互斥）
   ↓
层级 3：叶锁（互不嵌套，叶锁内永不调用 _job_lock 或 self._lock）
   ├── self._scopes_lock        （仅保护 self._lock_scopes 字典 lookup/insert）
   ├── self._persist_lock       （仅保护 atomic_json(job.json) 写盘）
   └── self._audit_lock         （仅保护 late_completion.jsonl 追加）
```

**锁外操作红线**：以下动作**严禁**在任何锁（`self._lock` / `_job_lock` / 叶锁）内执行：
1. `self.spawn(cmd, env)`（子进程创建及 `psutil.Process` 探活）；
2. `proc.terminate()`、`proc.kill()`、`proc.wait(timeout=...)`（阻塞等待子进程写 `manifest.json` 并退出；若持 `_job_lock` 等待，将把正欲持 L2 锁执行 `finalize_job` 的子进程活活堵死至超时）。

**逐方法持锁轨迹核验表**：

| 方法 / 分支 | 持锁轨迹（按时间顺序） | 是否曾逆序 / 持锁等待 |
|---|---|---|
| `_lock_scope_for(job_id)` | `[self._scopes_lock]`（纯字典操作，O(1) 释放） | 否（叶锁，内部无其他锁） |
| `_persist(job, _locked=False)` | `_locked=True`：`[self._persist_lock]`；`_locked=False`：`[_job_lock → self._persist_lock]` | 否（不可由叶锁调入） |
| `_record_late_completion(...)` | `[self._audit_lock]`（纯 jsonl 读/追加，不写 `job.json`） | 否（叶锁） |
| `create()` | `self.production_readonly` 先拦 `403`（不建锁）；否则阶段 ① `[self._lock → _job_lock → self._persist_lock]`（冲突检查 + `mkdir` + 预留 `job.json` 同锁原子完成）→ 阶段 ② 锁外 `spawn` → 阶段 ③ `[_job_lock → self._persist_lock]`（只合并 `pid`/`create_time`，失败回滚亦走 `_job_lock`） | 否（`LockScopeError` 转 `PTradeDeployError` `409`） |
| `cancel()` | `production_readonly` 拦 `403` → 取锁前校验 `_job_dir` 存在且含 `job.json` 或 `manifest.json`（均无抛 `404` 不建目录）→ 阶段 ① `[_job_lock → self._persist_lock]` → 阶段 ② 锁外 `terminate`/`kill`/`wait` → 阶段 ③ `[_job_lock → self._persist_lock]` | 否（`LockTimeoutError` 转 `409`） |
| `_monitor()` 超时 | 阶段 ① `[_job_lock → self._persist_lock]`（查磁盘是否已终态或已 `intent="cancel"`；否则落 `intent="timeout"`）→ 阶段 ② 锁外 `terminate`/`kill`/`wait` → 阶段 ③ `[_job_lock → self._persist_lock]`（重读磁盘、若已终态让位、否则 `_phase_guard(TIMEOUT)` 并落盘） | 否（捕获 `LockTimeoutError` 不覆写 `job.json`） |
| `_finish()` | **不取 `self._lock`**；仅 `[_job_lock → (_persist_lock 或 _audit_lock)]` | 否（捕获 `LockTimeoutError` 不覆写 `job.json`） |
| `_recover()` / `_reconcile()` | 若 `self.production_readonly` 为 `True` 立即早退（保留 `svc:396-397`，零建目录/锁）；否则对每个需要改写的作业持 `[_job_lock → self._persist_lock]` | 否 |
| `resolve()` | `production_readonly` 拦 `403` → 取锁前校验格式/containment/`job_dir.is_dir()` → `[self._lock → _job_lock]` 内校验 `_exit_confirmed` 并调用 `manual_resolve.resolve(...)` | 否（`LockTimeoutError` 转 `409`） |
| `status()` | 无锁只读（操作 `dict(job)` 浅拷贝，不修改 `self._jobs` 原对象，不落盘、不建锁） | 否 |

### 3.3 统一锁内磁盘权威仲裁 `_arbitrate(job_id, *, attempt)`

`_arbitrate()` **必须在已持有 `_job_lock(job_id)` 时调用**，以磁盘 `job.json` 为唯一权威，按固定四步顺序判别（顺序即正确性）：

1. **身份匹配**：`disk = read_json(self._job_path(job_id))` 必须为非空 `dict` 且 `str(disk.get("job_id")) == str(job_id)`；否则返回 `("reject_identity", disk or {})`。
2. **执行尝试匹配（含 `C3` legacy 无 `attempt` 兼容规则）**：
   - 分支 A（常规记录）：当 `disk` 中存在非 `None` 的 `attempt` 时，必须严格满足 `str(disk.get("attempt")) == str(attempt)`；不匹配则返回 `("reject_attempt", disk)`；
   - 分支 B（legacy 无 `attempt` 磁盘记录，兼容既有测试夹具 `tests/test_web_deploy_ptrade_fix.py:603, 692, 907, 1446`）：当 `disk` 缺失 `"attempt"` 键或值为 `None` 时——仅当本次传入的 `attempt in (None, 0)` 时兼容性放行第 2 步，**且必须继续执行第 3 步（终态守卫）与第 4 步（`intent`/`manual_check` 守卫），绝不跳过任何下游守卫**；若本次传入 `attempt` 为非零代次（如 `>= 1`）而磁盘无 `attempt`，仍 fail-closed 返回 `("reject_attempt", disk)`。
   - 契约守恒：`create()` 建单继续显式落盘 `"attempt": 0`，维持与 `ManifestStore.write(enforce=True)` 补证三完全兼容。
3. **终态不可逆守卫**：`disk.get("state") in TERMINAL`（即 `done` / `err` / `cancelled` / `timeout`）→ 返回 `("reject_terminal", disk)`。
4. **取消/超时意图否决守卫**：`disk.get("intent") in ("cancel", "timeout")` 或 `disk.get("manual_check") == "required"`（保留既有 `D2-11` 安全闸：已被判为须人工检查的作业不得被迟到成功自动翻绿）→ 返回 `("reject_intent", disk)`。
5. 四步全过 → 返回 `("commit", disk)`。

**迟到结果零改写纪律**：当 `_finish()` 收到非 `"commit"` 决定时：
- **严禁写入 `job.json`**（一字不改，完整保留 `intent`、`manual_check` 与 `before_snapshot_sha256` 原始字节）；
- 仅经 `_record_late_completion(disk or job, rc, err, rejected_by=decision)` 在 `late_completion.jsonl` 按 `job_id:attempt` 去重追加审计记录；
- 同步将 `self._jobs[job_id] = dict(disk)`（若 `disk` 非空）并弹出 `self._procs[job_id]`。

### 3.4 七写点详细改造与 P3-2 阶段分档保真规则

#### 3.4.1 `cancel(job_id)` 三段式（核心修复点，闭合 `C2`/`C4`/`C5`/`C6`）

- **前置检验（全部在获取 `_job_lock(job_id)` 之前完成，`C2`/`C4`）**：
  1. 若 `self.production_readonly` 为 `True` → 直接抛出 `PTradeDeployError("FORBIDDEN", "生产只读模式禁止取消 PTrade 部署", status=403)`；
  2. 调用 `job_dir = self._job_dir(job_id)`（非法 `job_id` 格式立即抛 `404 NOT_FOUND`）并确认 `job_dir.resolve().is_relative_to(self.deploy_dir.resolve())`；
  3. 核查 `job_dir.is_dir()` 且至少存在 `job.json` 或 `manifest.json` 之一；若两者皆不存在 → **在取锁前直接抛 `PTradeDeployError("NOT_FOUND", "任务不存在", status=404)`**，确保绝不为不存在的 `job_id` 创建 `<job_id>` 或 `.manifest_locks` 目录。
- **阶段 ①（锁内判态并立即落意图）**：
  ```text
  with self._job_lock(job_id):   # 捕获 LockScopeError -> 按 http_status(exc.code) 映 409 PTradeDeployError
      disk = read_json(job_path)
      if disk 非空 and disk.get("state") in TERMINAL:
          raise PTradeDeployError("CONFLICT", "任务已终态", status=409)
      if not disk:
          # 仅 manifest.json 存在而无权威 job.json（孤儿记录，C2 唯一确定结果）-> fail-closed
          raise PTradeDeployError("NOT_FOUND", "任务进程不可达", status=409)
      proc = self._procs.get(job_id)
      if proc is None:
          raise PTradeDeployError("NOT_FOUND", "任务进程不可达", status=409)
      merged = dict(disk)
      merged["intent"] = "cancel"
      merged.setdefault("cancel_requested_at", now_iso)
      self._persist(merged, _locked=True)
      self._jobs[job_id] = merged
  ```
- **阶段 ②（锁外信号升级链）**：完全保留既有 `terminate()` → `wait(confirm_window)` → 若 `TimeoutExpired` 升级 `kill()` → `wait(confirm_window)` 逻辑，取得 `exit_code`（未退出则 `None`）。
- **阶段 ③（回锁重读磁盘 + P3-2 阶段分档裁决）**：
  ```text
  with self._job_lock(job_id):   # 捕获 LockScopeError -> 按 http_status(exc.code) 映 409 PTradeDeployError
      disk = read_json(job_path) or dict(merged)
      if exit_code is not None:
          self._procs.pop(job_id, None)   # [C6 新增行为标注] 现 svc:659 一律 pop；按细则 ② 批复改为未确认退出时保留句柄，供后续 probe_liveness/二次取消探测
      if disk.get("state") in TERMINAL:
          # 并发在落意图极早窗口已合法落入 done/err，终态不可改写：保留既定终态
          return dict(disk)
      out = dict(disk)
      out["intent"] = "cancel"
      out.setdefault("cancel_requested_at", merged["cancel_requested_at"])
      self._phase_guard(out, default_reason="CANCELLED_UNCONFIRMED",
                        exit_code=exit_code, exit_confirmed=(exit_code is not None))
      out["manual_check_path"] = self._manual_path(out)
      self._persist(out, _locked=True)
      self._jobs[job_id] = out
      return dict(out)
  ```
  - **关键保真**：当 `phase in EARLY_PHASES`（`started`/`backup_started`/`backup_done`）且 `exit_code is not None` 时，`_phase_guard` 仍落 `state="cancelled", manual_check="none"`；当 `phase in KERNEL_PHASES` 或 `phase == "unknown"` 或 `exit_code is None` 时，强制 `state="unconfirmed", manual_check="required"`，100% 兼容 `test_d2_02`、`test_d2_02b`、`test_d2_03`、`test_d2_09`、`test_d2_10`、`test_d2_11`。

#### 3.4.2 `_monitor(job, proc)` 超时三段式

- 当 `time.monotonic() >= deadline`：
  - **阶段 ①**：持 `_job_lock(job_id)` 重读 `disk`。若 `disk.get("state") in TERMINAL` 或 `disk.get("intent") == "cancel"`（说明 `cancel()` 或 `_finish()` 已抢先掌管），则由监控线程直接退出（不重复发送 `terminate`、不把 `cancel` 改写为 `timeout`）；否则落盘 `intent="timeout"` 与 `timeout_requested_at`；
  - **阶段 ②**：锁外执行 `terminate` / `kill` / `wait`；
  - **阶段 ③**：持 `_job_lock(job_id)` 重读 `disk`，若期间已入终态则让位并仅视 `exit_code is not None` 清 `_procs`；否则执行 `_phase_guard(out, default_reason="TIMEOUT", exit_code=exit_code, exit_confirmed=(exit_code is not None))` 落盘，100% 兼容 `test_d2_04a`、`test_d2_04b`。

#### 3.4.3 `create()` 原子预留与回锁补登 `pid`（含 `C4`/`C5` 边界说明）

- **只读优先检查（`C4`）**：`create()` 入口在创建目录或取任何锁前先判断 `if self.production_readonly: raise PTradeDeployError("FORBIDDEN", "生产只读模式禁止创建 PTrade 部署", status=403)`，确保只读模式下零创建 `job_dir` 与 `.manifest_locks`。
- **并发建单范围声明（`C5`）**：`create()` 的 `ACTIVE` 冲突检查（`target_key` / `source_sha256`）仍使用进程内 `self._lock`（保障单 Web worker 进程内原子互斥并同步在 `_job_lock(job_id)` 内写入初始 `job.json` 含 `attempt: 0`、`intent: "none"`）；**跨多进程并发建单互斥（多个 Web 进程同时针对同一 `target_key` 建单）不在本批作业级（`job_id` 粒度）L2 锁覆盖范围内**（未来若开放多 worker 需另立管理器级目标锁）。
- `self.spawn(cmd, env)` 在 `self._lock` 外执行（防止 spawn 慢阻塞全管理器）。
- `spawn` 失败或成功后的 `job.json` 更新，一律进入 `_job_lock(job_id)` 重读 `disk`：
  - **补登 `pid` / `create_time` 时**：只更新 `pid` 与 `create_time` 两键并登记 `self._procs[job_id] = proc`，**严禁覆盖**窗口内可能已由 `cancel()` 写入的 `intent`、`state`、`manual_check`、`exit_code`。
  - **已知并发边界（Step ③ 建议 1）**：若极罕见地同时触发 `spawn()` 失败与回锁 `LockScopeError`（如 `LockTimeoutError`），记录 `logger.warning` 后不再崩溃上层清理流程；磁盘若残留 `running` 预留记录，将由下次 `_recover()` 自动转为 `recovery_pending`。

#### 3.4.4 `_finish()`、`_recover()`、`resolve()`、`status()` 与 `shutdown()`

- **`_finish(job, rc)`**：不持 `self._lock`，直接持 `_job_lock(job_id)` → 调 `_arbitrate(job_id, attempt=job.get("attempt", 0))` → 非 `"commit"` 时不写 `job.json`，只记录 `late_completion.jsonl` → 若 `"commit"` 则验 `manifest.json` 与产物 SHA-256，调用 `check_transition(disk.get("state"), new_state, writer="auto")`，在同锁内完成 `_persist(merged, _locked=True)`。若获取 `_job_lock` 抛出 `LockTimeoutError`，捕获后记结构化 `warning` 日志且不修改 `job.json`。
- **`_recover()` / `_reconcile()`（`C4` / Step ③ `C2`）**：**明确保留 `if self.production_readonly: return` 早退逻辑**（`ptrade_deploy_svc.py:396-397`），保证只读模式初始化零触盘、零建 `.manifest_locks`；非只读模式下对每个需要写入的作业持 `_job_lock(jid)` 复核并落盘——**且逐作业包裹 `except LockTimeoutError` 记 `logger.warning` 后跳过该作业（零修改其 `job.json`）并继续恢复其余作业**，防止外部长期持锁导致 `PTradeDeployManager.__init__` 与 Web 服务启动失败；既有终态与阶段 `unknown`/内核规则完全保留。
- **阶段 ② `proc.terminate()` 容错（Step ③ 建议 2）**：`cancel()` 与 `_monitor()` 超时处理阶段 ② 的 `proc.terminate()` 独立捕获 `OSError`，确保进程在发信号瞬间已退出时仍继续执行 `proc.wait(...)` 与阶段 ③ 回锁收口，绝不跳过阶段 ③。
- **`resolve()`**：保持 `with self._lock:` 外层及前置格式/目录/只读检查，并在调 `self._exit_confirmed` 与 `mr.resolve(...)` 前加上 `with self._job_lock(job_id):`（`LockScopeError` 按 `http_status` 映射 `409`），与子进程/监控线程彻底串行；不修改 `quantstudio/ptrade_deploy/manual_resolve.py`。
- **`status()`**：对 `self._jobs.get(job_id)` 改为操作浅拷贝 `view_job = dict(raw_job)`（仅合并 `manifest` / `snapshot_sha256` / `_with_integrity_view` 供只读返回），绝不原地改写 `self._jobs` 引用字典，也不写磁盘、不建锁。
- **`shutdown()`**：等待监控线程 `join(timeout=3)` 完成后清空 `_threads`、`_procs` 并执行 `self._lock_scopes.clear()`。

### 3.5 `ptrade_deploy_svc` 专用状态优先级判定表（区别于 `export_svc`）

| 序号 | 磁盘现 `state` | 磁盘现 `intent` | `phase.json` 分档 | 进程退出 / 事件 | 裁定后结果 | 说明 |
|---|---|---|---|---|---|---|
| 1 | 任一终态（`done`/`err`/`cancelled`/`timeout`） | 任意 | 任意 | `_finish()` 到达 | **保持原 `state`，不写 `job.json`** | `_arbitrate` 终态不可逆，仅追加 `late_completion.jsonl` |
| 2 | `running` / `unconfirmed` / `recovery_pending` | `cancel` / `timeout` 已落盘 | 任意 | `_finish()` 到达 | **保持原 `state`，不写 `job.json`** | **取消/超时意图一经锁内落盘即否决自动完成**（核心判据） |
| 3 | `running` | `none` | — | `_finish()` 先抢得锁并验产物通过 | `done` + `manual_check="none"` | 正常完成；此后并发 `cancel()` 回锁见终态不覆盖、仅抛/返回既定终态 |
| 4 | `running` / `unconfirmed` | `cancel`（本函数刚落） | `EARLY_PHASES` | `exit_code is not None`（退出确认） | `cancelled` + `manual_check="none"` | 尚未进内核且确证已退出，安全释放 |
| 5 | `running` / `unconfirmed` | `cancel` | `KERNEL_PHASES` 或 `unknown` | 任意（含退出确认与超时） | `unconfirmed` + `manual_check="required"` | 已进内核或阶段不明，fail-closed 须人工核验后经 `resolve()` 解除 |
| 6 | `running` | `none` | `EARLY_PHASES` | `cancel` 时 `terminate`/`kill` 均超时（`exit_code is None`） | `unconfirmed` + `manual_check="required"` + 保留 `_procs` | 退出未确认，绝不声称已取消，保留进程句柄供后续探测 |
| 7 | `unconfirmed` | 任意 | `KERNEL_PHASES` | 人工调用 `resolve(confirm=True, ...)` | 持 `self._lock → L2` 走 `mr.resolve()` 落 `err` + `manual_check="none"` | 原 `job.json` 前像哈希与 `pre_resolve_snapshot.json` 受 L2 锁保护 |

---

## 四、写域清单、明确不做清单与 Step ② 已裁定细则

### 4.1 精确写域清单（Step ③ 仅允许触碰以下文件）

| 序号 | 路径 | 变更类型 | 说明 |
|---|---|---|---|
| 1 | `quantstudio/web/services/ptrade_deploy_svc.py` | 修改（唯一生产文件） | 补齐 `_lock_scopes` / `_job_lock` / `_arbitrate`、三段式 `cancel()`/`_monitor()`、原子 `create()`、锁内 `_finish()`/`_recover()`/`resolve()` 与无副作用 `status()` 浅拷贝 |
| 2 | `tests/test_m2_s3_ptrade_deploy_l2_lock.py` | 新增测试文件 | `15` 类并发竞态、真跨进程 OS 文件锁、重入同一性、P3-2 保真与防死锁验证测试 |
| 3 | `docs/m2-s3-ptrade-deploy-l2-lock-and-cancel-design.md` | 本方案文档（Step ① 已落盘未跟踪） | 随 Step ⑤ 一并入库（已按 Step ②/③/④ 裁定同步升版至 `v1.3`） |
| 4 | `tests/test_web_deploy_ptrade_fix.py` | **单点豁免**修改（仅 +1 行，裁定 1 批准） | 仅在 `test_d2_04b_kill_effective_records_exit` L988 后新增 1 行有界 `_wait(lambda: mgr.status(jid).get("exit_code") == -9 and mgr.status(jid).get("manual_check") == "required", 6.0)`。三个原断言（`kill_calls >= 1`、`exit_code == -9`、`manual_check == "required"`）零改动。根因：`ptrade_deploy_svc.py:359-388` 阶段 ③ 持 L2 `FileLock` 读盘持久化（实测约 `8.23ms`）才更新 `self._jobs[job_id]`，原 L988 仅等 `kill_calls >= 1` 在该 ~8ms 过渡窗内采样竞态（与同文件 L528 `test_d2_04a` 已用 `_wait` 等状态落定一致）。回退方式：单行移除该新增 `_wait` 即可 100% 还原。 |

### 4.2 明确不做清单（硬红线）

- 不修改 `quantstudio/web/services/export_svc.py`、`quantstudio/web/services/ptrade_convert_svc.py` 以及 QMT 同族 `quantstudio/web/services/qmt_svc.py`（主仓 `QmtManager` 统一承载 QMT 转换与部署，无独立 `qmt_convert_svc.py`；三者留作后续独立提案）；
- 不改变 `create()` 跨多进程并发建单的互斥范围（跨进程建单目标锁留作多 worker 专项）；
- 不修改 `quantstudio/core/artifact_manifest.py`、`quantstudio/core/lock_scope.py`、`quantstudio/web/jobs/ptrade_deploy_child.py`、`quantstudio/ptrade_deploy/manual_resolve.py` 或 `quantstudio/web/api/ptrade_deploy.py`；
- 除 `2026-12-16 15:50` 裁定 1 **单点豁免** `tests/test_web_deploy_ptrade_fix.py` `test_d2_04b_kill_effective_records_exit` L988 后新增 1 行有界等待（原三断言零改）外，不修改或放宽任何其他 `tests/test_web_deploy_ptrade.py`、`tests/test_web_deploy_ptrade_fix.py` 与 `tests/test_ptrade_manual_resolve.py` 断言；
- 不触碰表 6.1 ` M` 保护文件、策略源码、`v1.0` 冻结目录与任何 `.rs` 文件；
- Step ①–④ 阶段严禁写入 `QuantStudio-trading`，全程严禁执行 `git push`。

### 4.3 三项 Step ② 已裁定细则（已固化至 `v1.1`）

| 细则号 | 议题 | 已裁定结论（`2026-12-16 02:10`） | 依据与约束 |
|---|---|---|---|
| **细则 1** | **是否保持单生产文件改动，不扩域修改 `ptrade_deploy_child.py` / `artifact_manifest.py`** | **同意单生产文件 `ptrade_deploy_svc.py`** | `ptrade_deploy_child.py` 已在 L64/L158/L169 通过 `ManifestStore(enforce=True, job_path=...)` 持相同 L2 锁写入 `manifest.json` 并在锁内读 `job.json` 校验 `job_id + attempt + check_transition`；父进程补齐同键 L2 锁与取消先落盘后，双方构成完整跨进程闭环 |
| **细则 2** | **`cancel()` / `_monitor()` 阶段 ③ 超时未确认退出（`exit_code is None`）时是否保留 `self._procs[job_id]`** | **同意未确认保留 `_procs`（新增行为变更）** | 现主仓 `ptrade_deploy_svc.py:659` 一律 `pop`，本轮显式改按主仓同族 **`quantstudio/web/services/ptrade_convert_svc.py:429-431`** 口径：`exit_code is None` 时保留 `self._procs[job_id]` 供后续 `probe_liveness`/二次取消探测，仅确认退出时弹出（已入 `T5-06` 验证） |
| **细则 3** | **主仓未合入 L2 锁的同族 Web 服务（`export_svc.py` / `ptrade_convert_svc.py` / `qmt_svc.py`）处置** | **有条件同意另立项（不并入 `M2-S3`）** | 将 `export_svc.py`、`ptrade_convert_svc.py` 与 QMT 同族 **`qmt_svc.py`（`QmtManager` 统一承载 QMT 转换与部署）**一并登记为后续独立提案，严守 `D4 = 选型 A` 与 `OI-03` 单生产文件边界 |

---

## 五、Step ③/④ 硬验收门（15 类验证与修前必红反证）及回退方案

### 5.1 新增专项测试集规格（`tests/test_m2_s3_ptrade_deploy_l2_lock.py`，`15` 类用例 `T5-01`–`T5-15`）

| 编号 | 用例主题 | 修前基点预期 | 独立验证内容与硬断言 |
|---|---|---|---|
| `T5-01` | `LockScope` 每作业单实例同一性与同线程重入 | **修前必红**（无 `_lock_scopes` / `_lock_scope_for`） | 断言 `mgr._lock_scope_for(jid) is mgr._lock_scope_for(jid)`；同线程嵌套 `with mgr._job_lock(jid):` 两次不报 `LockOrderError`、不超时 `LockTimeoutError`，且外层退出后 `.lock` 可被另一对象立即获得 |
| `T5-02` | 父子同根同键真 OS 跨进程 `FileLock` 互斥 | **修前必红**（`_persist` 不持 L2 锁） | 用 `subprocess` 或独立 `ManifestStore(job_dir / "manifest.json").lock_scope` 在子进程持 L2 锁期间，断言父进程 `_persist()` / `_finish()` / `cancel()` 真实阻塞等待；锁释放后顺序完成且键名与锁根逐位匹配 |
| `T5-03` | **`cancel()` `proc.wait()` 真窗口 × `_finish()` 竞态（核心复现）** | **修前必红**（修前 `intent` 未在 `wait()` 前落盘且无仲裁） | 构造可控进程在 `terminate()` 调用时先读取磁盘 `job.json`：断言此刻磁盘已为 `intent == "cancel"`；并在 `wait()` 返回前并发触发子进程 `manifest.state="done"` + `_finish(job, 0)`，断言 `job.json` 终态不被 `done` 覆盖且 `late_completion.jsonl` 记下迟到事件、`job.json` 原字段不被 `_finish` 覆写 |
| `T5-04` | 完成先提交（磁盘已 `done`）后调用 `cancel()` | 基线应过（须防退化） | 并发线程先在 L2 锁内落盘 `done`，断言 `cancel()` 抛出 `PTradeDeployError("CONFLICT", status=409)`，且**绝不调用** `proc.terminate()` / `proc.kill()` |
| `T5-05` | `attempt` 错配拒绝写回（`STATE_ATTEMPT_MISMATCH`） | **修前必红**（`_finish` 不查 `attempt`） | 将磁盘 `job.json` 的 `attempt` 置为 `1`，传 `attempt=0` 的旧监控线程调用 `_finish()`，断言不改写 `job.json` 状态且写入 `late_completion.jsonl`（带 `rejected_by="reject_attempt"`） |
| `T5-06` | P3-2 阶段分档保真与**新增行为：未确认退出保留 `_procs`** | 部分与既有行为一致；**保留 `_procs` 为修前必红新增行为**（现 `svc:659` 一律 `pop`） | 验证 `EARLY_PHASES`（`started`/`backup_done`）+ 确认退出 → `cancelled` + `manual_check="none"` 且 `_procs.pop`；`KERNEL_PHASES`/`unknown` → `unconfirmed` + `manual_check="required"`；当 `terminate`/`kill` 均超时（`exit_code is None`）时，断言 `job_id in mgr._procs` 保留句柄 |
| `T5-07` | `_monitor()` 超时三段式先落意图 + 让位并发 `cancel()` | **修前必红**（修前超时无锁直接改内存并覆写） | 超时触发时若并发已落 `intent="cancel"` 或终态，`_monitor` 不覆写 `cancel` 为 `timeout`；正常超时先落 `intent="timeout"` 再锁外 `terminate/kill/wait` |
| `T5-08` | `create()` 原子互斥检查 + 回锁补登 `pid` 保留并发状态 | **修前必红**（修前 L224 无锁直接覆写 `job`） | 并发两线程创建同 `target_key` 仅一笔成功另一笔 `409 CONFLICT`；`spawn()` 返回前磁盘被置 `intent="cancel"` 时，补登 `pid` 仅更新 `pid`/`create_time` 不抹除 `intent` |
| `T5-09` | `resolve()` 持 `self._lock → L2` 保护前像快照与 `manual_resolve` 原子提交 | **修前必红**（新行为：基线 `resolve()` 无 `_job_lock` / L2 串行保护，仅持 `_lock` 不受跨进程锁阻塞） | 在外部持同一作业 L2 锁时调用 `resolve()` 验证受跨进程锁串行保护；释放后正常生成 `pre_resolve_snapshot.json` 且终态为 `err`、`manual_check="none"` |
| `T5-10` | 高并发多线程交叉压测零死锁 | **修前必红**（新行为：压测含新锁顺序及无锁 `status()` / `_arbitrate` 收敛断言） | 多线程交错运行 `create()`、`status()`、`cancel()`、`_finish()`、`_monitor()` 超时与 `resolve()`（含真实临时目录文件锁），全量在时限内无 `LockOrderError`、无 `LockTimeoutError` 完成 |
| `T5-11` | legacy 无 `attempt` 磁盘记录兼容规则（`C3`） | **修前必红**（新行为：基线无 `_arbitrate`、`intent="cancel"` 仍被 `_finish` 覆写且无 `late_completion.jsonl`） | 构造无 `attempt` 键的 `job.json`：传 `attempt=0` 调用 `_finish()` 兼容放行第 2 步并受第 3/4 步终态/意图守卫拦截（如 `intent="cancel"` 仍拒写）；传 `attempt=1` 则在第 2 步以 `reject_attempt` 拒绝并记审计 |
| `T5-12` | `production_readonly=True` 全路径零写盘/零建 `.manifest_locks`（`C4`） | **修前必红**（现 `create`/`cancel` 未全部前置只读拦截） | 在 `production_readonly=True` 下构造管理器并依次调用 `_recover()`、`create()`、`cancel()`、`resolve()`、`status()`、`_persist()`：写入口全部抛 `403 FORBIDDEN`，磁盘零创建 `deploys`、`<id>` 或 `.manifest_locks` 目录 |
| `T5-13` | `_recover()` / `_reconcile()` 持作业级 L2 锁串行、只读早退与超时跳过（`C4`/`C6`/Step ③ `C2`） | **修前必红**（现 `_recover` 不持 L2 锁） | ① `production_readonly=True` 时 `_recover()` 早退不建 `.manifest_locks`；② 外部短持 L2 锁时等待锁释放后再落 `recovery_pending`；③ 外部长持锁触发 `LockTimeoutError` 时记录警告、保留被锁作业 `job.json` 零修改且不崩 `__init__`，并继续恢复其余未锁作业 |
| `T5-14` | 不存在 `job_id` 与孤儿记录调 `cancel()` 边界（`C2`） | **修前必红**（直接取锁会建目录） | ① 不存在或格式非法 `job_id` 调 `cancel()` 抛出 `404 NOT_FOUND`，断言 `deploys/<job_id>` 与 `.manifest_locks` **完全未创建**；② 仅存 `manifest.json` 无 `job.json` 的孤儿记录调 `cancel()` 确定抛 `409 NOT_FOUND` |
| `T5-15` | 外部持 L2 锁超时触发 `LockTimeoutError` 映射与现场保护（`C5`） | **修前必红**（现无 L2 锁超时期望映射） | 外部线程长持某作业 L2 锁至超过锁超时：同步调 `cancel()` / `resolve()` 抛出 `PTradeDeployError("LOCK_TIMEOUT", status=409)` 且 `job.json` 原字节 SHA-256 不变；后台 `_finish()` 超时不崩溃且不覆写 `job.json` |

### 5.2 回归门禁与回退方案

1. **隔离 LF 验收**：基于合并后主仓 `main`（`430bdea1`）按 `-c core.autocrlf=false -c core.eol=lf` 建独立 LF 隔离 worktree 施工（确保不污染主仓工作树），Step ③/④ 必过门禁：
   - 修前反证：`tests/test_m2_s3_ptrade_deploy_l2_lock.py` 在 `430bdea1` 基点执行实测 **`14 failed, 2 passed`**（`11` 项预期缺陷红 `T5-01`/`02`/`03`/`05`/`06b`/`07`/`08`/`12`/`13`/`14`/`15` + `3` 项新行为/锁验证红 `T5-09`/`10`/`11`；仅既有行为兼容项 `T5-04`/`T5-06a` 通过）；
   - 修后全绿：`tests/test_m2_s3_ptrade_deploy_l2_lock.py`（`15` 类 `16` 项）全过；`tests/test_web_deploy_ptrade_fix.py::test_d2_04b_kill_effective_records_exit` 按裁定 1 补 1 行等待后要求连续 `10/10` 全绿（并记录 `_monitor` 阶段 ②~③ 约 `8ms` 过渡窗内无锁 `status()` 可能短暂返回 `manual_check="none"` 属监控线程异步提交固有过渡态）；在库既有部署与三端回归 `tests/test_web_deploy_ptrade_fix.py` + `tests/test_ptrade_manual_resolve.py` + `tests/test_m2_s1_handoff_manifest.py` + `tests/test_m2_s2_three_end_behavior_parity.py` + `tests/test_three_end_policy_contract.py` **零失败**（注：`tests/test_web_deploy_ptrade.py` 在 `430bdea1` 未入库，故在库关联回归为上述 `5` 套）；
   - `S54` 与 `E_iso` 双层（Layer 1 vs Layer 2）：`net_added == 0`（对已有他线 `eb25b467` 单条 `test_sync_config_and_preloaded_cost` 与全量既有存量失败如实分栏归因，绝不刷绿）；经 `2026-12-16 15:50` 裁定 2 批准，Layer 1（`430bdea1` 全量 `5527` 项及 `S54`）在同解释器/同环境与基点未变前提下原样复用已核工件，不重跑；
   - 运行后核验 `data/fm_export` 与 `data/qs_export` 未新增（使用 `QS_FM_EXPORT=0`、`QS_ONDEMAND_EXPORT=0`、`QUANTSTUDIO_DATA_ROOT=<tmp>`）。
2. **回退方案**：本提案生产代码改造仅限 `quantstudio/web/services/ptrade_deploy_svc.py` 单文件，且零修改数据结构格式与 REST 契约；一旦发现任何回归，按单路径回退该文件即可 100% 无损恢复，不涉及任何持久化迁移或版本不兼容。
