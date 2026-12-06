# M2 P4 delivery 前置审计（只读 · 方案稿）

**Date**: 2026-11-26（v5）；v2–v4 修订要点见下方摘要，版本沿革见 §11
**状态**: `PREFLIGHT_AUDIT · READ-ONLY · PENDING_CODEX_REVIEW`
**版本**: **v5（2026-11-26 修订：按总调度 R2 局部收指示——早退只列实际执行的检查、未执行读数置 null；写明 cancelled 先于通用失败的评估顺序并补断言；v4＝Codex 复核六项退修落实；v3＝K7、白名单补全、P3 锚排程约束；v2＝verify-only 收窄）**
**判型**: 文档类（只读审计与方案，**零代码改动**）

> **v4 修订摘要（2026-11-25，复核件 `docs/handoff/dispatch-work-package-review-20261125-8509527b/N23-P4-review.json`，sha `bbf3514f…5f0b56`）**：
> ①T3/T12 按 `verify_bundle` 的真实早退值重写——manifest 版本过新为 exit 6、`4_manifest_version`、`files_checked=0`（§0 C5、§3.3、§5.1）；
> ②POST 接收响应与终态报告分列，K7 前端判定按端点与分支逐行定义，T15 载体钉到具体路径（§3.1、§3.5、§4.1、§5.1）；
> ③新增 §4.5：可信根、实际选中的子包与成员边界、生产根零写入、审计目录；④新增 §4.6：作业布局避开共享 `JobManager` 的恢复扫描，报告绑定 `job_id`，取消态不被迟到报告覆盖；
> ⑤§4.4 补「审计工具改写历史报告」「构建改写线上 dist」两条约束；⑥路径越界沿用共享映射 403（§3.2、§3.5、§7）。
> **待审状态不变**（仍为 PENDING_CODEX_REVIEW）。被复核的 v3 原件（`m2-p4-delivery-20261124/preflight.md`，sha `98444ec8…3b51`）保持不动，本件另存为新路径。

> **v5 修订摘要（2026-11-26，总调度 R2 局部收指示第 3 项）**：①§3.3 改为「只列实际执行的检查」——早退示例更正（`manifest_schema_version` 实为 null，未执行的读数一律 null），新增内核六检查点的到达判据与子进程取数规则（P4-1）；②§3.5 写明七行评估顺序，cancelled 先于通用失败，并补 T11、T15 的断言（P4-2）；③新增 T25。被复核的 v4 原件（`n23-review-fix-20261125/P4-PREFLIGHT-v4.md`，sha `36a1e70a…0addb`）保持不动，本件另存为新路径。

> **v3 修订摘要**：①P4-R6 已裁定（甲）——包不合格返回 200＋`ok=false`，并落实前端义务 K7（§3.5、§5.1 T15）；
> ②§4.1 白名单补入新增页面必需的两个文件（路由表、导航布局）；③新增 §4.4：本方案要改的两个文件在 P3 锚清单内，
> P4 实施须排在 P3 验收定稿之后；④§5.2 回归基线更正命令口径与根因，写入 K5 回归纪律。
> **待审状态不变**（仍为 PENDING_CODEX_REVIEW）。
> **范围界定（2026-11-24 总调度审核意见）**：本方案属 Web 范围任务，路径限定在 Web 后端、`webapp/` 与对应测试，
> 由「Web页面功能开发会话」负责；该会话已于 2026-11-25 登记为节点 23，任务 `GOV.P4_WEB_DELIVERY_VERIFY` 已入 registry v2.30；开工仍须复核通过、用户批准与 P3 终验。

> **v2 修订摘要**：按用户工作令「J1：P4 verify-only 方案修订」，Web 侧范围从
> 「export + verify」收窄为 **verify-only**。原 export API / export 测试 / export 页面
> **移入「延后项」**，不再作为本轮验收契约。原 §3.2 export 请求契约、§5 中 export 相关用例
> 已随之调整并在正文标注「延后」。
**依据**: 用户工作令「P4 delivery 前置审计」＋ `AGENTS.md` 铁律 01（六步流水线①方案）／21（知识反哺留痕）／22（R1）
**本轮不做**: delivery import/recover 实施、生产库、daemon、Git、真实交付包操作

---

## 0A 复核关闭表（N23-P4-review.json）

| 发现 | 复核所指 | 本轮实读确认 | v4 落点 | 用例 |
|---|---|---|---|---|
| P4-1 | T3/T12 报告值 | `FailureKind.MANIFEST_VERSION = "4_manifest_version"`（`constants.py:148`）映射到 `Exit.VERSION = 6`（`:158、170`）；`verify.py:217–226` 在逐文件校验之前早退，`files_checked` 保持 0 | §0 C5、§3.3、§5.1 T3/T12 | T3、T12、T21 |
| P4-2 | K7 作用面与 T15 载体 | 启动 200 只含 `job_id`，没有 `ok`；v3 把所有 4xx（含运行中的 409）归为一类 | §3.1、§3.5、§4.1、§4.6、§5.1 T15/T24 | T15、T24 |
| P4-3 | 验证只读和根目录 | `locate_package`（`probe.py:160–189`）可把输入解析到子包；相对路径与符号链接的拒绝点在 `path_policy.py:78–83`；`read_holder()` → `lock_path()` 会建目录（`snapshot_lock.py:127–131`、`probe.py:89–94`） | §4.5 | T20、T21、T22 |
| P4-4 | 重启恢复与取消 | 共享 `JobManager` 遍历根目录的直接子目录读旧格式 `manifest.json`（`web/core/jobs.py:383–398`），身份核对通过即终止进程（`:415–419`）；v3 的平铺布局会撞上 | §4.3、§4.6 | T17、T18、T19、T23 |
| P4-5 | 冻结文件和回退 | `app.py` 与 `client.ts` 在 P3 的 106 件冻结清单内（本轮只读核对 106/106 一致） | §4.4、§6 | — |
| P4-6 | HTTP 契约 | `PATH_OUTSIDE_ALLOWED`、`PATH_SYMLINK_ESCAPE` 在共享映射中均为 403（`job_contract.py:58–59`） | §3.2、§3.5、§5.1 T4/T5、§7 | T4、T5、T21 |

---

## 0B 逐项修改对照（v4 → v5；总调度 R2 局部收指示第 3 项）

| # | 指示项 | v4 | v5 | 落点 |
|---|---|---|---|---|
| 1 | 明列版本拒绝早退时实际执行的检查及输出 | 只在 T3 写了早退值，没有检查点清单 | 新增六检查点表（代码位置、已执行判据、停留时的失败）与子进程取数规则 | §3.3 |
| 2 | 示例中未执行项不能显示通过 | 例一在早退情形下列出了 `self_check.zero_leak=true` 与逐库 `select1=ok`，还把 `manifest_schema_version` 写成 2——内核此时回传 null（`manifest.py:309–317` 不解析其余字段） | 例一改为：已执行的两项有值，其余读数全部 `null`，并给 `checks_executed` 与 `checks_not_run`；`manifest_schema_version` 更正为 null；新增例二（通过路径）与 T25 | §3.3、§5.1 T3/T25 |
| 3 | 明确 cancelled 对通用失败的展示优先级 | 分支表里「`ok=false` ⇒ 不合格」与「`state=cancelled` ⇒ 已取消」两行条件重叠，没有写谁先 | 七行评估顺序：cancelled（第 4 行）先于通用失败（第 7 行）；写明为何必须如此、格式异常为何在其前 | §3.5 |
| 4 | 补相应断言 | T15 只列分支名 | T11、T15 写明 9 组输入与期望结论，加源码级次序断言 | §5.1 T11/T15 |
| 5 | 行号勘误 | `verify.py:232–238`（取消分支）、`:163–179`（`VerifyReport`） | 更正为 `:234–238`、`:165–179`，六检查点行号逐一对源码重取 | §3.3、§4.6 |

---

## 0 执行摘要（先说结论）

| # | 结论 | 依据 |
|---|---|---|
| C1 | **Web 层目前完全没有 delivery 面**：`quantstudio/web/` 下零 `delivery` 引用；`/api/exports` 是 **K 线导出**（M1），与交付包导出是**两个不同域**，不可复用 | `grep -rn delivery quantstudio/web/` → 0 命中 |
| C2 | delivery 内核**已完整**（export/verify/import/recover 均落地，4176 行），**CLI 与 GUI 是薄壳**且未接 L2/L3 确认 | `delivery/cli.py` 无 `require_cli`；`delivery_tab.py` 无 `require_gui` |
| C3 | `confirm.py` 已定义「**L3 = delivery import**」，但**没有任何调用方**使用 L3 | `grep -rn "ConfirmLevel.L3" quantstudio/` → 仅定义处 |
| C4 | 因此 P4 的实质是**新建 Web 交付面 + 补齐三端 L2/L3**，而非「给现有 Web 页面加字段」 | 见 §2 |
| C5 | manifest 仅支持 **schema v1**（`MANIFEST_SCHEMA_VERSION_SUPPORTED = (1,)`）；v2+ 早退为 **exit 6**、failure_kind `4_manifest_version`、`files_checked=0` | `delivery/constants.py:43-44、148、158、170`、`manifest.py:309-318`、`verify.py:217-226`、`tests/test_delivery_verify.py:320-328` |

| C6 | **v2 决策：Web 只做 verify（只读），不开放 export** — 避免 Web 侧出现「可读取生产数据根并整库打包」的路径 | 本文件 §2.1 / §7 R1 已裁定采纳（乙） |
| C7 | **v3 新增：P4 与 P3 锚清单有交集**——要改的 `quantstudio/web/app.py`、`webapp/src/api/client.ts` 被 P3 逐 SHA 冻结 | 见 §4.4；P4 实施硬前置＝P3 验收定稿 |

**风险提示（已由 v2 消解）**：旧稿曾计划 Web 开放 export，其危害面显著高于 P3（P3 只写
`Demo_account_Real_account`）。v2 采纳「verify-only」后，Web 侧**不产生任何写盘动作**
（job 审计文件除外，见 §4.3），风险回到与既有只读页面同级。

---

## 1 现状审计（只读取证）

### 1.1 内核 API 契约（P4 只消费，不改动）

```python
# quantstudio/delivery/export_kernel.py:370
export_bundle(*, export_dir: Path, data_root: Optional[Path] = None,
              config_dir: Optional[Path] = None,
              progress: Optional[ProgressCB] = None, cancel: Any = None,
              accept_sync_dir: bool = False, verify_hashes: bool = False,
              now: Optional[datetime] = None) -> ExportResult

# quantstudio/delivery/verify.py:193
verify_bundle(*, import_dir: Path, config_dir=None, data_root=None,
              progress=None, cancel=None, now=None) -> VerifyReport

# quantstudio/delivery/import_kernel.py:363  ← P5 范围，本方案仅登记边界
import_bundle(*, import_dir: Path, config_dir=None, data_root=None,
              dry_run: bool = False, progress=None, cancel=None,
              allow_repair: bool = True, now=None) -> ImportResult
```

**异常契约**：`ExportRefused(code, message, readings)` / `ExportAborted` / `ExportFailed(phase, cause)`；
`VerifyReport` 用 `ok/failure_kind/reasons/exit_code` 结构化返回，**内核不抛异常**。

### 1.2 现有前置闸门（export 侧，已实现）

> **[延后·非契约]** 本节为**背景审计**：export 已移出 P4 契约。保留它是为了让 Codex 看到
> 「内核已有这些闸门」，从而确认 v2 的 verify-only 收窄**不是**因为能力缺失，而是风险权衡。

`export_kernel.export_bundle` 的 P0 级拒绝（按执行顺序）：

| # | 检查 | 拒绝码 | 与本方案的衔接 |
|---|---|---|---|
| 1 | 白名单文件存在 | `WHITELIST_FILE_MISSING` | Web 不得绕过 |
| 2 | 陈锁自愈（可回收则回收一次） | — | 需在 Web 侧展示 `warnings` |
| 3 | 写锁被他人持有 | `WRITE_LOCK_HELD` | Web 返回 409 |
| 4 | schema 状态不合格 | `SCHEMA_STATUS_INVALID` | Web 返回 409 |
| 5 | sqlite 只读可打开 | `WHITELIST_FILE_UNREADABLE` | 同上 |
| 6 | **daemon 在跑** | `DAEMON_RUNNING` | Web 返回 409，**不得代为停 daemon** |
| 7 | 路径不重叠（DATA_ROOT / export_dir / import_dir） | `PATH_*` | PathPolicy 对齐点 |

> **关键**：`DAEMON_RUNNING` 与 `WRITE_LOCK_HELD` 是「零写入窗口」的硬门。Web 侧**绝不能**提供「代停 daemon」按钮——那会与铁律 19（daemon 占用纪律）冲突。

### 1.3 白名单与产物面

```python
WHITELIST = ("quantstudio.db", "qfq_aux.db", "qfq_aux_mcp_gen1.db")   # constants.py:13
BUNDLE_ALLOWED_NAMES = WHITELIST + (MANIFEST_NAME,)                    # 产出目录允许全集
MANIFEST_SCHEMA_VERSION = 1
MANIFEST_SCHEMA_VERSION_SUPPORTED = (1,)
```

### 1.4 失败码与退出码（import/verify 共用）

`Exit`：`INTERNAL=8` / `ROLLED_BACK=9` / `ROLLBACK_FAILED=10` / `RECOVERY_NEEDED=7` / `INTERRUPTED=130`。

### 1.5 三端现状对照

| 端 | export | verify | import | L2 | L3 | 生产只读 403 |
|---|---|---|---|---|---|---|
| CLI (`delivery/cli.py`) | ✅ | ✅ | ✅ | ❌ 未接 | ❌ 未接 | ❌ 未接 |
| GUI (`delivery_tab.py`) | ✅ | ✅ | ✅ | ❌ 未接 | ❌ 未接 | ❌ 未接 |
| Web | ❌ **不存在** | ❌ | ❌ | — | — | — |

**C2/C3 的直接后果**：`confirm.py` 把 delivery import 定为 L3，但三端**都不执行 L3**。
即当前 `qs-deliver import` 可在无任何确认的情况下替换 `DATA_ROOT` 下的主库。
这是**既有缺陷**，P4/P5 必须修（见 §7 裁定项 R2）。

---

## 2 P4 范围界定（v2 · verify-only）

### 2.1 纳入（本轮实施范围）

| # | 项 | 说明 |
|---|---|---|
| 1 | **Web 交付只读面（新建）** | `GET /api/deliveries/info`、`POST /api/deliveries/verify`、结果查询/下载；**无 export、无 import** |
| 2 | **生产只读放行** | info/status/verify 在 `production_readonly=True` 下**允许**（只读）；写类端点不存在 |
| 3 | **PathPolicy containment** | verify 的包路径输入必须经 `PathPolicy.resolve` + 根白名单，禁止符号链接逃逸 |
| 4 | **结构化报告** | 报告含 DB 读数、schema 状态、manifest 结果、integrity 结果，不得只回错误码 |
| 5 | **敏感字段检查** | 报告落盘前扫描敏感字段（绝对路径中的用户名、token、连接串等） |
| 6 | **job 目录复用 `web_agent_audit`** | 用 `kind="delivery_verify"` 命名空间隔离，不新建顶层目录 |
| 7 | **审计最小化** | 只记录路径、SHA、读数；**不写交付包内容、不写库内数据** |
| 8 | **manifest v1 兼容** | 只接受 v1；v2+ fail-closed 到 `MANIFEST_VERSION` |
| 9 | **CLI/GUI/Web verify parity** | 同一包、同一输入下三端报告读数一致 |

### 2.2 明确延后（v2 收窄，不得作为本轮验收契约）

| # | 项 | 去向 |
|---|---|---|
| D1 | **Web delivery export** | 延后；待用户就「Web 是否应具备整库打包能力」单独裁定后另立方案 |
| D2 | **Web delivery import** | 延后至 **P5**（L3） |
| D3 | P5 import/recover | 单独立项 |
| D4 | 真实 export / import 操作 | 不在任何前置方案内 |
| D5 | 生产库、生产 daemon | 全程不触碰 |
| D6 | 原稿 §3.2 export 请求契约 / §5 中 T1/T4/T9/T10 export 用例 / export 页面 | **移入延后**，正文保留但标注 `[延后·非契约]` 供追溯 |

> **口径**：延后项在正文中保留原文并显式标注，便于 Codex 核对「确已移出契约」而非「悄悄删除」。

### 2.3 与 J3 的关系

`delivery-import-l3-20261124/DESIGN.md`（CLI/GUI 的 L3 确认）与本方案**互不依赖**：
J3 只改 CLI/GUI 壳层，本方案只新建 Web 只读面。两者可并行复核、分别实施。
（v4 更正：J3 归属已由用户裁定扩大到节点 23，任务 `GOV.J3_DELIVERY_IMPORT_L3` 与本任务分别登记、分别实施，见 J3 方案 v4 §1。）

---

## 3 API Contract（v2 · verify-only，草案待实施轮批准）

> 命名沿用既有约定：`/api/deliveries/…`（对齐 `/api/deploys/…`、`/api/exports/…`）。
> **所有端点均需 `X-Web-Token`**（与既有 Web 面一致）。

### 3.1 端点（本轮契约）

| 方法 | 路径 | 语义 | 响应形态 | 确认级 | production_readonly |
|---|---|---|---|---|---|
| `GET` | `/api/deliveries/info` | 只读读数：`DATA_ROOT`、可信根、`import_dir` 配置、白名单文件存在性、schema 状态、写锁持有人、daemon 运行态；**不得触发任何建目录动作**（§4.5） | 200 读数对象 | **L1** | **放行** |
| `POST` | `/api/deliveries/verify` | **接收**校验任务（不是判定） | 200 `{job_id, kind, state:"running"}`；拒绝时 4xx | **L1**（只读） | **放行** |
| `GET` | `/api/deliveries/{job_id}` | 作业状态（不是判定） | 200 作业对象；未知 ID 404 | L1 | 放行 |
| `GET` | `/api/deliveries/{job_id}/report` | **终态**报告 | 终态 200 报告体（含布尔 `ok`）；未终态 409 `CONFLICT`（`detail.reason="NOT_FINISHED"`）；未知 404 | L1 | 放行 |
| `GET` | `/api/deliveries/{job_id}/report/download` | 报告文件下载 | 就绪条件同上；带 `X-Artifact-Sha256` | L1 | 放行 |
| `POST` | `/api/deliveries/{job_id}/cancel` | 请求取消（协作式，§4.6） | 200 作业对象；已终态 409 `CONFLICT` | L1 | 放行（仅改 job 状态） |

**无 export / import 端点**（v2 明确延后，见 §2.2 D1/D2）。

### 3.2 请求/响应（verify）

```jsonc
// POST /api/deliveries/verify —— 这是「接收」，响应里没有 ok
{ "package_dir": "<交付包目录绝对路径>" }

// 200 已接收
{ "job_id": "<16 位十六进制>", "kind": "delivery_verify", "state": "running" }

// 403（路径越界 / 含符号链接）—— 沿用共享映射 job_contract.ERROR_MAP，不设 422 例外（P4-6）
{ "error": { "code": "PATH_OUTSIDE_ALLOWED", "message": "包路径不在允许根内",
             "detail": { "path": "...", "roots": ["..."] }, "trace_id": "…" } }

// 其余请求层错误：路径不存在 404 PATH_NOT_FOUND；字段或类型不合 422 VALIDATION；未配置可信根 403 PATH_ARBITRARY_TARGET
```
**verify 不需要 ack**：只读操作不写交付面，不满足 L2 定义（`confirm.py`：L2 = 写/高影响）。
依 `assert_read_allowed` 既有语义（「verify/status 只读操作允许」）放行。

### 3.3 报告结构（结构化，禁止只回错误码）

**取数原则（v5）**：报告只列内核**实际执行**的检查及其输出。未执行的检查，对应读数一律为 `null` 并列入 `checks_not_run`；不得用空数组、`true` 或任何「通过」样式冒充已执行。v4 的例一在版本早退的情形下列出了 `self_check.zero_leak=true` 与逐库 `select1=ok`，这两项在早退时并未执行，v5 更正。

**例一：manifest 版本过新，内核在第 ② 步早退**

```jsonc
// GET /api/deliveries/{job_id}/report —— ok 是布尔，只在本响应里出现
{
  "job_id": "…", "kind": "delivery_verify", "state": "err",
  "ok": false,
  "exit_code": 6,                                     // Exit.VERSION
  "failure_kind": "4_manifest_version",               // 内核原值，不改写
  "message": "包由更新版本的程序生成，请先更新程序",
  "reasons": ["包由更新版本的程序生成（manifest_schema_version=2 > 本程序支持 1），请先更新程序"],
  "warnings": [],
  "package_dir": "<实际定位的包目录>",                // ① 已执行
  "requested_dir": "<用户输入的目录>",
  "manifest_schema_version": null,                    // 版本过高时内核不解析其余字段，回传 null；声明值见 reasons
  "files_checked": 0,
  "route": null, "tables": null, "table_set": null,
  "state_counts": null, "attention": null,
  "manifest": null, "db_readings": null, "self_check": null,
  "checks_executed": ["locate_package", "manifest_version"],
  "checks_not_run": ["files", "schema_status", "generation_route", "table_stats"],
  "elapsed_sec": 0.01,
  "report_sha256": "<本报告体的 SHA-256>",
  "report_source": "kernel"
}
```

**内核检查点与到达判据**（`verify_bundle`，`verify.py:193–337`；到达情况只读报告字段来标，不重跑任何检查）：

| 检查 | 代码位置 | 已执行的判据 | 停在这里时的失败 |
|---|---|---|---|
| ① `locate_package` | `:209–215` | `package_dir` 非 null | 找不到包或并列多个包：`1_package`，exit 4 |
| ② `manifest_version` | `:217–227` | `package_dir` 非 null | manifest 非法或缺版本字段：`1_package`，exit 4；版本过高：`4_manifest_version`，过旧：`2_program_version`，均 exit 6 |
| ③ `files` | `:229–270` | 第 ② 步通过 | 缺文件、字节数或 SHA 不符、被取消：`1_package`，exit 4 |
| ④ `schema_status` | `:272–288` | `files_checked` 等于 manifest 文件数 | schema 不在放行集：`2_program_version`；与 manifest 记录不一致：`1_package` |
| ⑤ `generation_route` | `:290–303` | 第 ④ 步通过 | `3_config`，exit 5 |
| ⑥ `table_stats` | `:305–334` | 第 ⑤ 步通过 | 无软失败分支；配置文件缺失时抛异常，子进程无报告 |

**子进程取数规则**：

1. 先调 `M.read_manifest(package_dir / "manifest.json")`（与内核第 ② 步同一函数，只读），只用来判断第 ② 步是否通过并取 manifest 文件数；裁决仍以内核报告为准。
2. 调用 `verify_bundle`，报告原样保留。
3. 按上表写出 `checks_executed` 与 `checks_not_run`（两者互斥、并集为六项），后者各项的读数置 `null`。
4. **只有 `report.ok === true` 时**才追加只读富化读数：`self_check_bundle`（`verify.py:101–160`）、主库 schema 实测（`_measure_schema_status`，`:72`）、`manifest.json` 的 `files` 与 `main_db` 转述。`report.ok === false` 时不做任何追加探测。

**例二：校验通过（六项全部执行）**——只列与例一不同的字段，取值为示意：

```jsonc
"ok": true, "state": "done", "exit_code": 0, "failure_kind": null, "message": "", "reasons": [],
"manifest_schema_version": 1, "files_checked": 3,
"manifest": { "schema_version": 1, "files": [{ "path": "quantstudio.db", "bytes": 0, "sha256": "…" }], "main_db": {} },
"db_readings": { "open_check": [{ "path": "quantstudio.db", "select1": "ok" }], "schema_status_measured": "<内核实测值>" },
"self_check": { "red_line": { "zero_leak": true } },
"route": {}, "tables": [], "table_set": {}, "state_counts": {}, "attention": [],
"checks_executed": ["locate_package", "manifest_version", "files", "schema_status", "generation_route", "table_stats"],
"checks_not_run": []
```

**字段来源**：`job_id`、`kind`、`state`、`requested_dir`、`checks_executed`、`checks_not_run`、`report_sha256`、`report_source` 由 Web 层给出；其余取自内核 `VerifyReport`（`verify.py:165–179`）、包内 `manifest.json` 与 `verify.self_check_bundle`，Web 侧不另算一套。

**必须包含**（工作令逐条；每一项只在其检查已执行时有值，否则为 null，P4-1）：
- **DB 读数** → `db_readings.open_check[]`（逐库 `SELECT 1` 结果，只读）＋ `manifest.files[].bytes`
- **schema** → `db_readings.schema_status_measured` ＋ `manifest_schema_version`
- **manifest 结果** → `manifest`（包内 `manifest.json` 的 `files` 与 `main_db` 原样转述）＋ `failure_kind`、`exit_code`
- **integrity 结果** → 内核结论 `ok`、`reasons`、`files_checked`。内核逐文件 fail-fast，不产出逐文件通过标记，Web 侧**不自算哈希**；v3 草拟的 `integrity.files[].ok` 是没有数据来源的字段，v4 删除
- **世代路由** → `route`（内核 `_assert_generation_consistency` 的输出，`verify.py:340–401`）

### 3.4 敏感字段检查（落盘前）

报告写盘前执行 `_scrub_report()`：

| 检查项 | 处理 |
|---|---|
| 绝对路径含用户目录（`/Users/<name>/`、盘符后的用户名段） | 替换为 `<USER_ROOT>` |
| token / 连接串 / 密码模式（`token=`, `password=`, `pwd=`, `--db-path`） | 整段替换为 `***` |
| 非 SHA 的长十六进制串 | 保留但登记告警，交人工确认 |

实现位置：`quantstudio/web/services/delivery_svc.py::_scrub_report()`，**在写报告文件之前调用**；
scrub 后的内容才落盘与返回。

### 3.5 错误码映射

| 来源 | HTTP | 说明 |
|---|---|---|
| `PathPolicyError(PATH_OUTSIDE_ALLOWED / PATH_SYMLINK_ESCAPE)` | **403**（P4-6：沿用共享映射 `job_contract.py:58–59`） | 包路径越界 / 含符号链接 |
| `PathPolicyError(PATH_NOT_FOUND)` | **404** | 包不存在 |
| 校验不通过（含 manifest 版本过新） | **200**（仅终态报告内 `ok=false` + 内核原值 `exit_code`/`failure_kind`） | 校验失败是**结果**不是 HTTP 错误 |
| 作业未终态时请求报告或下载 | **409** `CONFLICT`（`detail.reason="NOT_FINISHED"`） | P4-2：须与其他错误分开，前端显示「进行中」 |
| 取消已终态的作业 | **409** `CONFLICT` | — |
| 未配置可信根 | **403** `PATH_ARBITRARY_TARGET`（`job_contract.py:62`） | fail-closed，端点不可用 |
| token 缺失/错 | **401** | — |
| job 不存在 | **404** | — |
| `PRODUCTION_READONLY` | **不适用**（只读端点放行） | — |

> **设计要点**：verify 的「包不合格」是**正常返回的业务结果**（`ok=false` + `exit_code`），
> 不是 HTTP 4xx/5xx。这与 `/api/exports` 的写类语义不同，须在实施轮明确。

**R6 已裁定（甲，2026-11-24）**：请求层错误（401 / 403 / 404 / 409 / 422——认证、路径越界、路径不存在、作业未终态、参数不合法）走 4xx；
判定层结果（包本身不合格）走 200＋`ok=false`＋`exit_code`＋`failure_kind`。

**前端义务（K7，入契约；v5 写明评估顺序——P4-2）**：`ok` 只出现在**终态报告**里。启动响应与作业状态响应都没有 `ok`，不得据此判定。

**评估顺序**（`verdict.ts` 按此自上而下，先命中先定）：

| 序 | 条件 | 结论 | 页面呈现 |
|---|---|---|---|
| 1 | HTTP 409 `CONFLICT` 且 `detail.reason === "NOT_FINISHED"` | `running` | 「进行中」，继续轮询 |
| 2 | 其他非 200 | `not_checked` | 「没验成」，展示错误码，不轮询 |
| 3 | 200 但响应体不是对象，或 `ok` 缺失、非布尔 | `malformed` | 按不合格处理，并提示「报告格式异常」 |
| 4 | `ok === false` 且 `state === "cancelled"` | `cancelled` | 「已取消」——**先于第 7 行的通用失败** |
| 5 | `ok === true` 且 `state === "done"` | `passed` | 通过 |
| 6 | `ok === true` 但 `state !== "done"`（含 cancelled） | `malformed` | 按不合格处理，并提示「报告格式异常」（结论与状态矛盾） |
| 7 | `ok === false` | `failed` | 不合格，展示 `failure_kind` / `exit_code` / `reasons` |

两点说明：

- **cancelled 为什么必须排在通用失败之前**：内核在取消时返回 `failure_kind="1_package"`、原因「校验被取消，未完成全量校验」（`verify.py:234–238`），形似普通的不合格。只看 `ok === false` 会把一次取消显示成「不合格」。判定只认 `state === "cancelled"`，不看 `failure_kind`——管理器合成的取消报告用的是 `failure_kind="cancelled"`（§4.6），与内核的取值并不一致。
- **格式异常排在 cancelled 之前**（第 3 行在第 4 行之上）：`ok` 缺失或非布尔的报告不可信，即使它自称已取消也按不合格处理。若复核意见要求 cancelled 先于格式异常，请明示，改一行次序即可。

按入口归并的呈现约定：

| 入口 | 响应 | 前端呈现 |
|---|---|---|
| `POST /verify` | 200（含 `job_id`） | 「已接收」，开始轮询；**不是通过** |
| `POST /verify` | 403 / 404 / 409 / 422 / 5xx | 「没验成」，展示错误码；不轮询 |
| `GET /{job_id}` | 200，`state` 为 `running` / `unconfirmed` / `recovery_pending` | 「进行中」，继续轮询 |
| `GET /report` | 按上面的评估顺序 | 同上 |
| `GET /report/download` | 就绪条件与 `GET /report` 相同：终态才可用，含已取消 | 未就绪时按钮禁用并提示「进行中」 |

把所有 200 或所有 409 归成一类都会误判：启动的 200 不是通过，`NOT_FINISHED` 的 409 不是失败。

---

## 4 文件白名单（P4 v4 · verify-only 允许写入清单）

### 4.1 允许写入

| 类别 | 路径 | 操作 | 说明 |
|---|---|---|---|
| 新增 | `quantstudio/web/api/delivery.py` | 路由（info / verify / job / report） | 无 export/import 路由 |
| 新增 | `quantstudio/web/services/delivery_svc.py` | 服务层 + job 管理 + `_scrub_report()` | 只调 `verify_bundle` |
| 新增 | `quantstudio/web/jobs/delivery_child.py` | 子进程入口 | **只调 `verify_bundle`**；`kind="delivery_verify"` |
| 修改 | `quantstudio/web/app.py` | 注册 router + manager | 仅注册，不改既有路由；**在 P3 锚清单内，见 §4.4** |
| 新增 | `webapp/src/pages/DeliveryPage.vue` | 页面（info + verify + 报告展示） | **无导出按钮** |
| 修改 | `webapp/src/api/client.ts` | API 客户端 | 仅加 delivery 只读方法；**在 P3 锚清单内，见 §4.4** |
| 修改 | `webapp/src/router/index.ts` | 注册 `/delivery` 路由（import + route） | **v3 新增**：不注册则页面不可达；现有页面在第 2–13 行 import、第 18–30 行注册 |
| 修改 | `webapp/src/layouts/AppLayout.vue` | 加导航项 | **v3 新增**：现有第 15、20 行为导出与部署入口 |
| 新增 | `tests/test_web_delivery.py` | Web 契约测试 | 见 §5 |
| 新增 | `webapp/src/pages/delivery/verdict.ts` | **v4 新增**：K7 判定纯函数（无 Vue 依赖），T15 的被测载体；分支次序按 §3.5 评估顺序，cancelled 先于通用失败 | 见 §5.1 T15 |
| 新增 | `webapp/tests/delivery-verdict.test.ts` | **v4 新增**：`node --test` 用例（Node 内置测试器，零新依赖） | 见 §5.1 T15 |
| 新增 | `webapp/tools/verify_delivery_page.py` | **v4 新增**：Playwright 页面级验证（沿 `webapp/tools/verify_*.py` 族） | 见 §5.1 T15、T24 |
| 新增（证据） | `docs/evidence/web-agent/m2-p4-delivery-20261124/{IMPLEMENTATION.md,anchor/}`、`docs/evidence/web-agent/m2-run-v10-<日期>/` | 实施报告、回退锚、前端构建钉值运行包 | **v3 新增**：证据类，沿 P2/P3 先例；运行包版本号实施时定 |

**v3 新增行的生效口径**：路由、导航与证据类三行属白名单修订，须经 Codex 复核确认，并随用户批准 P4 实施一并生效；
不适用「事后追认」。v4 新增的三行同此口径。

### 4.2 明确不动

- `quantstudio/delivery/**` **全部**（内核已定型；含 `verify.py` / `manifest.py` / `probe.py`）
- `quantstudio/delivery/cli.py`、`quantstudio/gui/tabs/delivery_tab.py` —— **归 J3 方案**
  （`delivery-import-l3-20261124/DESIGN.md`），本方案不重复改动
- 任何 export 相关文件（`export_kernel.py`、`ExportPage.vue` 等）

### 4.3 job 目录与审计

| 项 | 设计（v4，P4-4） |
|---|---|
| 根目录 | `Settings.jobs_dir` 下的**独立命名空间目录** `delivery_verify/`。生产只读模式下 `jobs_dir` 由启动参数显式给出，且必须位于生产数据根之外（`web/core/config.py:279–286、319–323`） |
| job 目录 | `delivery_verify/<job_id>/`，内含 `job.json`（状态正本）、`manifest.json`、`report.json`、`child.log`、`locks/` |
| 为何不平铺在根目录下 | 共享 `JobManager` 启动时扫描根目录：先认领 `*.manifest.json`（`web/core/jobs.py:370–382`），再遍历**直接子目录**读旧格式 `manifest.json`（`:383–398`）。v3 拟定的 `delivery_verify_<UTC>_<rand>/manifest.json` 会被当成旧格式作业进入恢复，身份核对通过的子进程会被当作孤儿终止（`:415–419`） |
| 命名空间目录的副作用 | 共享管理器把 `delivery_verify/` 记为一条 `orphans`（`reason=no_manifest`，`:387–389`），不下钻、不终止进程；T19 断言这一点 |
| 写入内容 | `job.json`、`manifest.json`（元数据）、`report.json`（**scrub 后**）、`child.log`、`locks/`（锁目录重定向目标） |
| **禁止写入** | 交付包目录、`DATA_ROOT`、仓库 `data/snapshots`、`output/.locks`、任何 `.db` 文件 |

### 4.4 与 P3 锚清单的交集（排程硬约束，v3 新增）

| 项 | 事实 | 约束 |
|---|---|---|
| 交集文件 | `quantstudio/web/app.py`、`webapp/src/api/client.ts` 均在 P3 `p3-strictify/anchor/manifest-after.json`（106 件）内 | P3 定稿前修改任一文件，`verify_consistency.py` 第 3 项「manifest-after 与当前树一致」即失败 |
| 结论 | — | **P4 实施硬前置＝P3 验收定稿**（或 P3 锚由其归属方重建 / 退役并登记）；开工 Plan 第一步以只读清单比对核对 P3 冻结清单与当前树一致（不运行会改写报告的脚本，见下方补充约束） |
| 其余文件 | 4 个新增源文件、`router/index.ts`、`AppLayout.vue`、`tests/test_web_delivery.py` 均不在该清单内 | 不受影响 |
| 与 T-D 的关系 | registry v2.30 与条件边均无 T-D → T-B 的直接条件边（复核件 `stage_order`） | T-D 不是本任务的前置；F6 门序如要升格为条件边，须先定位其批准原文 |

**v4 补充约束（P4-5）**：

- P3 的审计工具会改写历史报告：`verify_consistency.py` 每次运行重写 `FINAL-CONSISTENCY-REPORT.json`，`verify_anchor_r3.py` 默认回写 `verify-report-r3.json`。P4 实施期间不得在本工作树运行这两个脚本；P3 状态核对改用只读的清单比对。
- 正常构建会改写线上 `webapp/dist`。P3 用户终验之前，构建输出到隔离目标（`vite build --outDir <证据目录>/dist-p4`），不替换线上 `dist`；T16 的构建判据在隔离目标上核。

### 4.5 只读路径与可信根（P4-3）

**问题（实读）**

- 用户输入的目录与内核实际使用的包目录可以不同：`locate_package`（`delivery/probe.py:160–189`）在输入目录不含 `manifest.json` 时，取其下**恰一个**含 `manifest.json` 的子目录。
- 相对路径直接判 `PATH_OUTSIDE_ALLOWED`（`core/path_policy.py:78–79`）；含符号链接分量判 `PATH_SYMLINK_ESCAPE`（`:80–83`）。
- 某些「读」入口会建目录：`snapshot_lock.read_holder()` 经 `lock_path()` 执行 `mkdir(parents=True, exist_ok=True)`（`pipeline/snapshot_lock.py:127–131`），默认位置是**仓库** `data/snapshots`（`:111–124`，刻意不随 `QUANTSTUDIO_DATA_ROOT` 变化）；`delivery/probe.write_lock_holder()`（`:89–94`）即走此路。

**设计**

1. **可信根**：新增设置项 `delivery_verify_roots`（目录列表）。为空 ⇒ verify 端点 fail-closed，返回 `403 PATH_ARBITRARY_TARGET`（`job_contract.py:62`），不建作业。
2. **输入围栏**（服务层，启动子进程之前依次执行）：绝对路径（否则 403 `PATH_OUTSIDE_ALLOWED`）→ 无符号链接分量（否则 403 `PATH_SYMLINK_ESCAPE`）→ 落在某个可信根内（`web_policy(source_roots=可信根)`）→ 存在且为目录（否则 404 `PATH_NOT_FOUND`）。
3. **实际选中的子包**：服务层调用 `locate_package`（只读）得到 `package_dir`，断言它仍在同一可信根内（否则 403）。`requested_dir` 与 `package_dir` 都写进作业参数与报告。找不到包或并列多个包 ⇒ 404 `PATH_NOT_FOUND`（沿用 `locate_package` 既有文案）。
4. **成员边界**：包目录顶层只允许 `manifest.json` 与白名单三库（`constants.py:13–15`）。顶层出现符号链接条目 ⇒ 403 `PATH_SYMLINK_ESCAPE`；出现其他条目 ⇒ Web 层不拦截，由内核 `self_check_bundle` 的 `red_line` 报告（`verify.py:101–113`）。
5. **传给内核的就是选中的包目录**：子进程调用 `verify_bundle(import_dir=package_dir, …)`，内核不再二次定位。
6. **生产根零写入**：
   - 校验内核本身无写调用（`verify.py` 实读：库一律 `duckdb.connect(read_only=True)`，SQLite 走 `mode=ro&immutable=1`，见 `:51–55、77、124、131、355、430`）；
   - 子进程环境设 `QS_WRITE_LOCK_DIR=<job_dir>/locks` 与 `PYTHONDONTWRITEBYTECODE=1`，任何到达锁目录的调用都落在作业目录；
   - 服务层读「写锁持有人」时**不得**调用 `write_lock_holder()` / `read_holder()`：先以只读方式判断锁目录是否存在（复刻 `snapshot_lock._lock_dir()` 的两条解析规则，不调用会建目录的 `lock_path()`），存在才读。
7. **审计目录**：作业只写 `jobs_dir/delivery_verify/`。创建作业前断言该目录不在 `data_root` 之内（生产只读模式本就如此，`config.py:279–286`）。

### 4.6 作业生命周期、重启恢复与取消（P4-2、P4-4）

1. **状态**：沿用 `job_contract` 的七态；`done` / `err` / `cancelled` / `timeout` 为终态（`core/job_contract.py:33`）。校验通过 ⇒ `done`；不通过 ⇒ `err`（报告仍在）；取消 ⇒ `cancelled`。
2. **单一状态正本**：`job.json`。状态变更只经一个加锁的写入点；已有终态或已写入取消意图时拒绝再写（与 `web/core/jobs.py:267–282` 的终态守卫同构）。
3. **报告绑定**：`report.json` 必须带 `job_id` 且等于所在目录的 ID，否则按 `REPORT_DROPPED` 处理（同 `jobs.py:328–332`）；`job.json` 记录 `report_sha256`，读取时复核。
4. **重启恢复**：启动时扫描 `delivery_verify/<job_id>/job.json`，对非终态作业做身份三验（pid ＋ `create_time` ＋ 命令行，复用 `jobs.py:124–140` 的 `verify_three`）：`ok` ⇒ 重新跟踪到进程退出再收尾；`dead` ⇒ 有合格报告则收尾，否则 `err/PROCESS_LOST`；`unknown` / `mismatch` ⇒ `recovery_pending`。终态作业的报告重启后原样可读（同一 `job_id`、同一 `report_sha256`）。
5. **取消是协作式的**：子进程把取消信号经 `cancel` 回调传给 `verify_bundle`，内核在下一个文件边界停止并返回结构化失败（`verify.py:234–238`：「校验被取消，未完成全量校验」）。子进程在确认窗内未退出才升级终止；此时没有内核报告，由管理器合成一份 `report_source="manager"`、`ok=false`、`failure_kind="cancelled"` 的报告，并标 `report_missing=true`。
6. **迟到报告不覆盖取消态**：取消落定之后才到达的报告只存为 `report.late.json` 并登记在 `job.json`，不改状态，也不作为对外报告（T18）。

---

## 5 测试矩阵（v5 · verify-only）

### 5.1 本轮契约用例

| # | 用例 | 判据 |
|---|---|---|
| T1 | `GET /info` 返回 DATA_ROOT / 白名单存在性 / schema / lock / daemon 读数 | 字段完整 |
| T2 | `POST /verify` 对**合格包** → job 完成，`ok=true`，`db_readings`/`manifest`/`state_counts` 齐备 | 正向 |
| T3 | `POST /verify` 对**坏包**（manifest 版本 v2）→ POST 200（接收）；终态 `GET /report` 200 ＋ `ok=false` ＋ **`exit_code=6`、`failure_kind="4_manifest_version"`、`files_checked=0`、`message` 含「更新程序」**（P4-1；与 `tests/test_delivery_verify.py:320–328` 同值）；`manifest_schema_version === null`；`checks_executed` 恰为 `["locate_package","manifest_version"]`，`checks_not_run` 恰为 `["files","schema_status","generation_route","table_stats"]` | 负向（结果非错误；R6＝甲） |
| T4 | `POST /verify` 包路径越界（不在可信根）→ **403** `PATH_OUTSIDE_ALLOWED`；不建作业 | PathPolicy；共享映射（P4-6） |
| T5 | `POST /verify` 包路径含 symlink → **403** `PATH_SYMLINK_ESCAPE`；不建作业 | PathPolicy；共享映射（P4-6） |
| T6 | 生产只读 `production_readonly=True` → info/verify/report/download **全部放行** | 权限 |
| T7 | 缺/错 token → **401** | 认证 |
| T8 | job 不存在 → **404** | — |
| T9 | 报告落盘前 scrubbed：绝对路径用户名 → `<USER_ROOT>`；`token=` → `***` | 敏感字段 |
| T10 | 审计目录只含 manifest/report/日志，**无 `.db`、无包内容** | 边界 |
| T11 | 取消 verify job → 状态 `cancelled`；报告 `ok=false` 且 `state="cancelled"`，注明「未完成全量校验」；页面显示「已取消」而不是「不合格」；`checks_not_run` 含 `schema_status`、`generation_route`、`table_stats` | 清理 |
| T12 | 三端 verify parity：同一包 → CLI `--json` / GUI worker / Web report 的 `ok`、`exit_code`、`failure_kind`、`files_checked`、`state_counts` 逐项一致 | parity |
| T13 | 既有 24 个 delivery 测试**零回归**（基线 239 passed + 2 既有失败，见 §5.2） | 回归 |
| T14 | 元测试：本方案新增代码**零** `export_bundle` / `import_bundle` 引用 | 边界 |
| T15 | **K7 前端判定**，先断言次序再逐分支——①`ok=false`＋`state=cancelled`＋`failure_kind="1_package"`（内核取消文案）⇒ `cancelled`，页面有「已取消」、无「不合格」；②`ok=false`＋`state=cancelled`＋`failure_kind="cancelled"`（管理器合成）⇒ `cancelled`；③`ok=false`＋`state=cancelled` 且带 `reasons` ⇒ 仍 `cancelled`；④`ok=false`＋`state=err`＋`failure_kind="4_manifest_version"` ⇒ `failed`；⑤`ok=true`＋`state=cancelled` ⇒ `malformed`；⑥缺 `ok`＋`state=cancelled` ⇒ `malformed`；⑦`ok="false"`（字符串）⇒ `malformed`；⑧409 `NOT_FINISHED` ⇒ `running`；⑨启动 200 ⇒ `accepted`，不是通过。另加源码级断言：`verdict.ts` 里 cancelled 分支位于通用失败分支之前。pytest 契约测试断言报告端点响应体恒含布尔 `ok` | P4-2 | P4-2 |
| T16 | 路由与导航注册：`webapp/src/router/index.ts` 含 `/delivery` 路由；`webapp/src/layouts/AppLayout.vue` 含对应导航项 | 源码级断言；前端构建通过（构建到隔离目标，P4-5） |
| T17 | 重启恢复：校验完成后重启服务，`GET /{job_id}/report` 返回同一 `job_id`、同一 `report_sha256` 的报告 | P4-4 |
| T18 | 取消不被迟到报告覆盖：取消落定后写入一份「合格」迟到报告，状态仍为 `cancelled`，对外报告仍是取消态 | P4-4 |
| T19 | 与共享 `JobManager` 不冲突：在同一 `jobs_dir` 上实例化 `JobManager(recover=True)`，断言运行中的校验子进程未被终止、未被认领为作业，仅多一条 `orphans` 记录 | P4-4 |
| T20 | 生产根零写入：对 `DATA_ROOT`、锁目录（经 `QS_WRITE_LOCK_DIR` 指向不存在的临时路径）、包目录做前后清单与 SHA 快照，全部一致；`GET /info` 之后锁目录仍不存在 | P4-3 |
| T21 | 可信根围栏：相对路径 403、越界 403、符号链接 403、不存在 404、未配置可信根 403 `PATH_ARBITRARY_TARGET`；均不建作业 | P4-3 |
| T22 | 上一层目录选择：输入恰含一个子包的目录 ⇒ 作业参数与报告同时记录 `requested_dir` 与 `package_dir`，内核收到的是 `package_dir`；并列两个子包 ⇒ 404 | P4-3 |
| T23 | 取消协作：子进程在确认窗内退出 ⇒ 报告 `report_source="kernel"`；未退出 ⇒ `report_source="manager"` 且 `report_missing=true` | P4-4 |
| T24 | 页面级：用路由拦截模拟 §3.5 评估顺序的每一行，逐行核页面呈现与报告下载按钮的可用性 | P4-2 |
| T25 | **未执行项不得显示通过**：对 §3.3 到达判据表的每个停留点（① 找不到包、② 版本过高、③ 首个文件缺失、③ 取消、④ schema 不符、⑤ 路由不符）与通过路径各跑一例，断言 `checks_executed` 与 `checks_not_run` 恰如表中所列、两者互斥且并集为六项、`checks_not_run` 中每项的读数都是 `null`，报告里不存在任何取值为 `true` 的未执行项结论 | P4-1 |

**T15 用例载体（v4 钉定，P4-2）**：①`webapp/src/pages/delivery/verdict.ts`（纯函数）＋ `webapp/tests/delivery-verdict.test.ts`，用 `node --test` 运行（本机 Node v24.22.1，类型剥离默认开启，零新依赖）；②页面级用 `webapp/tools/verify_delivery_page.py`（Playwright，沿既有 `verify_*.py` 族，路由拦截模拟各分支）。pytest 以子进程方式调用 `node --test`；Node 缺失时判失败并写明原因，不 skip。**不得新增 npm 依赖。**
现状说明：现有 pytest 套件中没有任何用例读取 `.vue`，前端历来以构建＋运行包钉值验证，T15 属新增测试面。

### 5.2 既有回归基线（K5 回归基线纪律）

```text
PYTHONUTF8=1 python -m pytest tests/test_delivery_*.py -q  →  239 passed, 2 failed
```

2026-11-24 本节点复跑与上一执行会话读数一致（85.32 s）。注意口径：只跑
`tests/test_delivery_export.py tests/test_delivery_verify.py` 两个文件实测为 **53 passed / 0 failed**，不能替代全量基线。

| 既有失败 | 根因 | 与本方案关系 |
|---|---|---|
| `test_delivery_asset_completeness_scan.py::test_delivery_scope_has_no_gap_now` | 资产完整性扫描把未入库文件计入，实报 **13 个缺口**：10 个来自 `.specify/bugs/firefly-engine-defects-20261025/.venv_145/` 与 `.venv_156/`（mtime 均为 2026-11-16），3 个来自 P3 锚目录内未入库的 `quantstudio/ptrade_deploy/runner.py` 副本 | **无关**（不在 P4 写入面） |
| `::test_scanner_cli_exit_code` | 同一根因 | **无关** |

**根因更正**：v2 稿只记 `.venv_145`，归因不完整；上表为 2026-11-24 实测全量。

**回归纪律（K5）**：
1. 实施轮**先**复跑全量，确认失败集恰为上述同一两项，**再**改码；
2. **禁止**以「临时移除 venv」或「加扫描器排除规则」的方式取干净基线；
3. 实施后失败集有任何变化即**停批**。

**回归判据**：实施后仍为 `239 passed + 同一 2 项失败`，不得新增。

**登记状态**：上述两项红测尚未登记 `docs/ISSUES.md`；该文件现处 P3 锚清单冻结集，登记载体待总调度指定。

### 5.3 已移出契约的用例（延后，保留追溯）

| 原编号 | 内容 | 去向 |
|---|---|---|
| ~~T1~~ | 三端 export → bundle SHA parity | **延后**（随 Web export） |
| ~~T2/T3~~ | export 遇 daemon/写锁 409 | **延后** |
| ~~T4~~ | export_dir 在 DATA_ROOT 内 422 | **延后** |
| ~~T5~~ | 生产只读 export 403 | **延后** |
| ~~T6~~ | 缺 ack → 403 | **延后** |
| ~~T9/T10~~ | 取消/失败清理 export_dir | **延后** |

> 保留编号是为了让 Codex 能核对「确已移出」而非「悄悄删除」。

---

## 6 回退条件与手段

| 触发 | 手段 |
|---|---|
| 任一 T 用例红 | 停批，回退 §4.1 全部文件 |
| 三端 verify parity 不一致 | 同上 |
| 审计目录出现 `.db` 或包内容 | **立即停批回呈**（安全事件） |
| 仓库 `data/snapshots`、`output/.locks` 或 `DATA_ROOT` 在校验作业前后出现新增或变更 | **立即停批回呈**（越界写） |
| 线上 `webapp/dist` 在 P3 终验前被改写 | **立即停批回呈**（P4-5） |
| 报告未 scrub 就落盘 | 同上 |
| P3 冻结清单与当前树不一致（只读清单比对，与历史 22/22 结论同源） | **立即停批回呈**：本批不得触碰 P3 锚清单内除 §4.4 两个交集文件以外的任何文件 |
| 回退点 | `docs/evidence/web-agent/m2-p4-delivery-20261124/anchor/`（`before/` + 双向 patch） |

**锚的做法（v3 明确）**：本方案要改的 4 个既有文件（`quantstudio/web/app.py`、`webapp/src/api/client.ts`、
`webapp/src/router/index.ts`、`webapp/src/layouts/AppLayout.vue`）当前均为**未入库文件**
（`git ls-files -- quantstudio/web webapp/src` 0 命中，2026-11-24 实测），`git diff` 不覆盖未跟踪文件 ⇒
回退锚用**整文件字节轨**：写前整份复制到 `anchor/before/<仓库相对路径>` 并登记 sha256；
双向 patch 以 `git diff --no-index` 生成；新增文件回退＝删除。**v4 补充（P4-5）**：后继锚独立于 P3 冻结锚——按批准写域另建 `docs/evidence/web-agent/m2-p4-delivery-20261124/anchor/`，不改动 `p3-strictify/anchor/` 内任何文件；`app.py` 与 `client.ts` 的写前态取自 P3 定稿时的终态。锚建后立验（铁律 03），锚未验不申报。

**开工硬前置**：P3 验收定稿（§4.4）。

---

## 7 裁定事项（v4）

| # | 事项 | 状态 | 说明 |
|---|---|---|---|
| **R1** | Web 是否开放 delivery export | **已按工作令裁定：不开放**（verify-only） | 原题保留以追溯；如需重开须另立方案 |
| **R2** | delivery import L3 缺陷 | **已拆为独立方案 J3** | 见 `n23-review-fix-20261125/J3-DESIGN-v4.md`；J3 归属已由用户裁定扩大到节点 23（任务 `GOV.J3_DELIVERY_IMPORT_L3`），与本任务分别登记、分别实施 |
| **R3** | verify 在生产只读下是否允许 | **已采纳（甲）允许** | 依据 `assert_read_allowed` 既有语义 |
| **R4** | P4 是否含 CLI/GUI 的 L2 接入 | **移出本方案** | 归 J3（L3）与后续 P5；本方案只做 Web verify |
| **R5** | Web delivery job 存储位置 | **(甲) `data/web_agent_audit/` + `kind` 命名空间** | 工作令已指定，采纳 |
| **R6** | verify 的「包不合格」返回 200 还是 4xx | **已裁定（甲）**：200 + `ok=false` | 2026-11-24 批量裁定；附加条件 K7（前端以 `ok` 为准，缺 `ok` 按不合格）已落入 §3.5、T15；v4 更正：200 指终态报告端点，启动响应的 200 不含 `ok`（P4-2） |
| — | 路径越界用 403 还是 422（P4-6） | **沿用共享 403** | `core/job_contract.py:58–59`；不设 422 例外 |
| — | 白名单补全（§4.1 v3 新增的路由、导航、证据类三行） | **待 Codex 复核确认** | 本节点接手时发现，非裁定项；随 P4 实施批准一并生效 |

---

## 8 知识反哺检索留痕（铁律 21/22 · R1）

检索面：`knowledge/**`（按族 + `domain` 过滤，主力 `db/`(D4)、`ops/`(D5)、`iron-rules/`）。

```text
知识反哺：[命中] DB-2026-0005（db/D4，2026-10-31）——mode=ro 打开 WAL 库会生成 -shm/-wal 边车文件，污染待校验包；
          本方案 verify 走内核既有实现，Web 侧不得自行 open sqlite
知识反哺：[命中] DB-2026-0009（db/D4，2026-10-31）——tmp_path 隔离仍污染生产目录（写锁落真实 data/snapshots）；
          Web child 必须继承临时根，禁止默认 DATA_ROOT
知识反哺：[命中] DB-2026-0011（db/D4，2026-10-31）——--import-dir 指向包目录本身时 locate_package 只认上一层；
          Web verify 的包路径输入需明确「父目录」语义并在 UI 提示
知识反哺：[命中] DB-2026-0013（db/D4，2026-11-01）——导出后写锁残留 1.7 小时（heartbeat 与 acquired_at 同值）；
          Web job 必须展示锁状态，超时给 `qs-deliver unlock --force` 指引而非擅自清锁
知识反哺：[命中] DB-2026-0014/0015/0018（db/D4）——导入空间不足/复验 UNKNOWN-BASIS 的用户可读性问题；
          P4 的 verify 报告须把这些读数结构化返回，不得只回错误码
知识反哺：[命中] OPS-2026-0001（ops/D5）——单项指标一票断言「卡死」的错误方法论；
          Web job 超时判定不得只看时长
知识反哺：[命中] 铁律 03（iron-rules/03-写前快照.md，2026-11-24）——回退点建后立验、逐文件定向回退优先；
          未入库文件的回退锚只能走字节轨——采纳为 §6（v3）
知识反哺：[无命中] Web 层 delivery 面设计（检索面：knowledge/web/**、knowledge/ptrade-deploy/**）——首次落地，无可复用条目
```

**本轮沉淀**：`N/A（理由：P4 为只读方案轮，无技术决策落地；待实施轮出现可复用缺陷模式再补）`

---

## 9 与 P5（import/recover）及延后项的边界

### 9.1 P4 vs P5

| 维度 | P4（本方案 · verify-only） | P5（单独立项） |
|---|---|---|
| 内核调用 | **仅 `verify_bundle`** | `import_bundle` / `recover_journal` |
| 确认级 | **L1**（纯只读） | **L3**（写 `DATA_ROOT` 主库） |
| 生产只读 | **一律放行**（只读） | **一律 403** |
| 崩溃恢复 | 不涉及 | `detect_pending_journal` + `RECOVERY_NEEDED` |
| 回滚 | 不涉及（无写） | journal 驱动的原子替换 + `ROLLED_BACK` |
| 危害面 | **低**（不写交付面，只写 job 审计） | **高**（替换生产主库） |

### 9.2 延后项清单（v2 明确移出契约）

| # | 延后项 | 触发条件 |
|---|---|---|
| D1 | Web delivery **export** | 用户就「Web 是否应具备整库打包能力」单独裁定 |
| D2 | Web delivery **import** | 随 P5 |
| D3 | P5 import/recover | 独立方案 + 用户 L3 授权 + 生产库只读窗口声明（参照 `delivery-l3-window-declaration-v3-20261031.md`） |
| D4 | 真实 export / import 操作 | 不在任何前置方案内 |
| D5 | 生产库、生产 daemon | 全程不触碰 |

### 9.3 与 J3 的边界

`delivery-import-l3-20261124/DESIGN.md` 处理 **CLI/GUI 的 L3 确认缺口**，本方案处理 **Web 只读面**。
两者文件不重叠、无依赖，可并行复核、分别实施、分别回退。

---

## 10 边界声明

- 本文件为**只读审计与方案（v4）**，零代码改动、零 Git 写；
- 未执行 delivery verify/export/import 任何真实操作；
- 未访问生产库、daemon、真实账户；
- **Web delivery export 已移出本轮契约**（延后），不得作为本轮验收依据；
- 未进入 P4 实施、未进入 P5；
- P4 实施须经 Codex 复核（针对 v3）+ 用户批准（K8），并排在 P3 验收定稿之后（§4.4）；
  本节点为候选执行会话，任务登记与白名单经总调度确认后方可开工。

---

## 11 修订记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v1 | 2026-11-24 | 初稿（export + verify） |
| v2 | 2026-11-24 | Web 范围收窄为 verify-only（工作令 J1）；export 相关契约与用例移入延后项 |
| v3 | 2026-11-24 | 落实批量裁定 P4-R6＝A 的附加条件 K7（§3.5 前端 fail-closed、T15、T16）；§4.1 白名单补入 `webapp/src/router/index.ts`、`webapp/src/layouts/AppLayout.vue` 与证据类；新增 §4.4 P3 锚清单交集与排程硬前置；§5.2 回归基线更正命令口径与根因并写入 K5 纪律；§6 明确未入库文件的字节轨锚法；范围界定为 Web 范围任务。零代码改动、零 Git 写 |

---

## 11 修订记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v2 | 2026-11-24 | Web 侧范围由「export ＋ verify」收窄为 **verify-only**；export 相关移入延后项并保留追溯 |
| v3 | 2026-11-24 | 落实裁定 P4-R6＝A 的附加条件 K7；白名单补入路由表与导航布局；新增 §4.4（P3 锚冻结排程约束）；回归基线更正 |
| v4 | 2026-11-25 | 按 `N23-P4-review.json` 六项退修：P4-1 真实内核早退值（exit 6、`4_manifest_version`、`files_checked=0`）；P4-2 启动与终态分列、K7 按端点与分支逐行定义、T15 载体钉定；P4-3 新增 §4.5（可信根、实际选中子包与成员边界、生产根零写入、审计目录）；P4-4 §4.3 布局改入独立命名空间、新增 §4.6（恢复与取消）；P4-5 §4.4 补审计工具与构建两条约束、§6 后继锚独立；P4-6 路径越界沿用共享 403。新增用例 T17–T24。另存新路径，v3 原件不动；零代码改动、零 Git 写 |
| v5 | 2026-11-26 | 按总调度 R2 局部收指示第 3 项：§3.3 改为只列实际执行的检查（早退示例更正、未执行读数置 null、新增六检查点到达判据与子进程取数规则、新增例二）；§3.5 写明七行评估顺序，cancelled 先于通用失败；T3、T11、T15 补断言，新增 T25；两处行号勘误。另存新路径，v4 原件不动；零代码改动、零 Git 写 |
