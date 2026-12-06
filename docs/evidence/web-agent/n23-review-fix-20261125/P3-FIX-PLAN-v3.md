# P3 Web 壳层六项缺陷 · 修复方案与鉴别用例

**Date**: 2026-11-26（v3）；v1（2026-11-25）、v2（2026-11-26）见文末修订记录
**状态**: `FIX_PLAN · DESIGN_ONLY · READ-ONLY · PENDING_CODEX_REVIEW`
**版本**: **v3（2026-11-26：按只读实测读数更正 4 处——D2-02、D2-03 的修前栏，D3-02 的修前栏措辞，D3-04 的夹具约束；D2-09 把受控交错写成三种实测先后；并写明 42 例修前栏各自的实测状态。v2＝分三类并统一判据；v1＝初稿）**
**修订依据**: `docs/handoff/dispatch-batch-20261125-04b14239-instruction-addendum.md` 第 1 项；被复核的 v1 原件（`n23-review-fix-20261125/P3-FIX-PLAN.md`，sha `a25e4f47…ac0fe`）保持不动，本件另存为新路径
**v3 修订依据**: 总调度 2026-11-26 工作指示块（block_id `5d4c1dcd609c58e7`；`supplement:23:7f78ffde73fb491e`）与只读实测读数（`n23-review-fix-20261125/probe-r4/probe-readings.json`）；被复核的 v2 原件（`n23-review-fix-20261125/P3-FIX-PLAN-v2.md`，sha `6b423602…35a1d`）同样不动，v3 另存为新路径
**复核依据**: `docs/handoff/dispatch-work-package-review-20261125-8509527b/N23-P3-review.json`（sha `476e0cb1…019c3c`）findings P3-1～P3-6
**任务**: `BIZ02.P3_WEB_SHELL`（T-A，节点23｜Web页面功能开发会话）
**判型**: **缺陷修复**——P3-1/P3-3/P3-5 属「新增检测型」（原放行 ⇒ 现拦截，报告真相）；P3-2/P3-4/P3-6 属「纯恢复型」（回到契约规定的状态与展示）。两类分列验收，不混办（铁律 18）。

**本件只出方案与用例，不改任何代码。** 被修改面全部落在 P3 冻结锚内（见 §1.2），实施须待：本方案过 Codex 复核 ＋ 用户批准 ＋ P3 冻结锚由归属方以后继锚解冻重建。本轮冻结原件一字未动。

---

## 0A 复核关闭表

| 发现 | 复核所指 | 根因定位（本轮实读） | 修复落点 | 鉴别用例 |
|---|---|---|---|---|
| P3-1 | 必需产物缺失仍可 done | 子进程只登记磁盘上存在的产物、不核必需集；`finalize_job` 只复核已登记项 | §2.1 | D1-01～D1-07 |
| P3-2 | 取消和恢复时丢失人工检查态 | 取消改的是状态副本；监控线程无终态守卫随后覆盖；存活判定不核进程身份；超时后进程脱管 | §2.2 | D2-01～D2-09 |
| P3-3 | 备份目录和写互斥键不一致 | 子进程用原始名拼目标目录，内核用 `safe_dir_name`；互斥按来源 SHA 而非目标目录 | §2.3 | D3-01～D3-06 |
| P3-4 | 已建单丢失 | 创建与首次查询在同一 `try`，查询失败即丢 `job_id`；切换页签清空引用 | §2.4 | D4-01～D4-06 |
| P3-5 | 请求参数与产物新鲜度 | `int()` 强转、多余字段静默忽略；新鲜度只在内核 P0 才判，届时作业已建 | §2.5 | D5-01～D5-09 |
| P3-6 | 结果展示契约不一致 | 阶段值实为对象而类型声明为字符串；GET 缺顶层 `source/report/target`；页面不渲染阶段 | §2.6 | D6-01～D6-05 |

42 个用例分三类（§3）：缺陷复现 37、正向对照 2（D1-07、D3-04）、回归 3（D4-03、D4-04、D5-03）。

---

## 0B 逐项修改对照（v1 → v2）

| # | 指示项 | v1 | v2 | 落点 |
|---|---|---|---|---|
| 1 | 42 例分三类 | 只有一种口径：每个用例修前必须失败 | 分缺陷复现 37、正向对照 2、回归 3，各给修前与修后判据 | §3 口径表 |
| 2 | D1-07、D3-04 明列修前修后均通过 | D1-07 只写「对照组」，D3-04 修前栏只写「允许」，与总则冲突 | 两例标「正向对照」，修前修后都必须绿 | §3.1、§3.3 |
| 3 | 总则与分例一致 | §5 第 2 条、§6 停批条件仍按「全绿」「任一仍红」表述 | 同步改写为按类别判定 | §3 口径表、§5 第 2 条、§6 |
| 4 | 修前预期更正 | 14 例的修前栏不准、缺失，或用例定义不足以判别 | 逐例更正并写明依据（见下「修前预期更正清单」） | §3 各表 |
| 5 | 用例数 | 42 | 42，未增减 | — |

**修前预期更正清单**（复核 v1 时逐例对码发现。v2 定稿时这些修前预期都是读码推断、未经执行；v3 起的逐例实测状态见 §3 与 `n23-review-fix-20261125/probe-r4/P3-PRE-FIX-BASELINE.json`）：

| 用例 | v1 写法 | 更正与依据 |
|---|---|---|
| D1-04 | 修前 `done` | 现行服务层会复核**已登记**产物的 SHA（`ptrade_deploy_svc.py:188–194`），篡改后已判 `err`；缺陷在于错误码是 `DEPLOY_FAILED`、清单仍写 `done` |
| D1-05 | 场景「产物落在期望目标目录之外」 | 现行围栏是 `roots=(DEMO_ROOT, job_dir)`，越出该根本就报错；须把夹具限定为「落在 `DEMO_ROOT` 下的另一目录」才有判别力 |
| D1-07 | 只核子进程 | 增加重启后 GET 一步，覆盖「完整清单重启后被采纳」的对照 |
| D2-04 | 「进程脱管，后续状态不再更新」 | 写明可断言的差异：只调一次 `terminate`、不升级 `kill`、作业被移出跟踪（`ptrade_deploy_svc.py:165–177`） |
| D2-06 | 「与重启前不一致」 | 现行代码重启前后其实一致，只是两边都是错的；断言须同时核取值 |
| D2-08 | 「manifest 为 done」 | 夹具须是「清单写 done 但缺一个必需产物」；完整清单重启后被采纳属正确行为，归入 D1-07 |
| D2-09 | 「取决于线程先后」 | 改为受控交错并重复多次，避免偶发通过 |
| D3-05 | 「重启后不再互斥」 | 对同一来源，现行代码重启后仍互斥（`_iter_persisted`，`:122–126`）；用例改为 D3-03 的跨重启变体：SHA 不同、目标相同 |
| D4-03 | 修前栏空缺 | 现行流程全程也只有一次 POST，修前修后都是 1 次，改列回归 |
| D4-04 | 修前栏空缺 | 现行已正确，改列回归 |
| D4-05 | 「可能发出两个 POST」 | 改为同一事件循环内连点，修前确定发两个 |
| D5-03 | 断言原因字段 | 现行已拒绝（422）；用例收窄为只断言状态码与错误码，改列回归；原因字段断言并入 D5-01、D5-02 |
| D6-02、D6-04 | 两例都泛指「类型不符」 | 拆开：D6-02 源码级类型断言，D6-04 编译期接纳真实响应 |

---

## 0C 逐项修改对照（v2 → v3；总调度 2026-11-26 工作指示块 block_id `5d4c1dcd609c58e7`）

v2 的三类划分、用例数、两个对照例「修前修后均绿」经实测复核成立，v3 只改下表几处。逐字差异见 `n23-review-fix-20261125/P3-FIX-PLAN-v2-to-v3.diff`；读数见 `n23-review-fix-20261125/probe-r4/probe-readings.json`。

| # | 项 | v2 | v3 | 依据（读数键） |
|---|---|---|---|---|
| 1 | D2-02、D2-03 修前栏 | 写「`unconfirmed`」——那是取消接口的返回值，不是稳定状态 | 取消接口返回 `unconfirmed`，监控线程收尾后落成 `err/DEPLOY_FAILED`、人工检查路径消失 | `P3.manager.D2-01_D2-09_cancel_distribution`（15/15） |
| 2 | D3-02 修前栏 | 写「备份目录与内核目录不一致」——此时根本没有备份目录 | 原始名目录不存在，清单没有备份记录；内核写入替换非法字符后的目录 | `P3.child.D3-02_unsafe_chars` |
| 3 | D3-04 夹具约束 | 只要求名称与目标目录不同 | 增补：两个产物内容必须不同（SHA 不同），否则现行查重直接 409 | `P3.manager.D3-03_D3-04_D3-05_target_key` 的 `diff_targets_but_identical_content` |
| 4 | D2-09 场景与判据 | 「同时发生（受控交错，重复多次）」；修后判据只写「只有一个终态」 | 修前结论经实测成立，写成三种可构造的先后并附读数；修后判据补「同一管理器内、磁盘、重启后三处一致」（§2.2 第 1、8 点已有此要求） | `P3.manager.D2-01_D2-09_cancel_distribution`、`P3.manager.D2-09_finish_then_cancel`、`P3.manager.D2-09_controlled_interleave` |
| 5 | 修前栏的实测状态 | 「来自读码推断，未经执行」 | 完整实测 28、部分实测 3、等同计入 2、未实测 9，逐例映射入证据 | `n23-review-fix-20261125/probe-r4/P3-PRE-FIX-BASELINE.json` |
| 6 | 分类与用例数 | 缺陷复现 37、正向对照 2、回归 3，共 42 | 不变（`selfcheck_r4.py` 机检） | — |

---

## 1 范围、约束与写域

### 1.1 纳入

复核件 P3-1～P3-6 六项，全部在 T-A 白名单内解决，不触内核（`quantstudio/ptrade_deploy/**` 零改动）。

### 1.2 写域与冻结约束

| 文件 | 操作 | 在 P3 冻结锚内 | 对应发现 |
|---|---|---|---|
| `quantstudio/web/jobs/ptrade_deploy_child.py` | 修改 | 是 | P3-1、P3-3 |
| `quantstudio/web/services/ptrade_deploy_svc.py` | 修改 | 是 | P3-1、P3-2、P3-3、P3-5、P3-6 |
| `quantstudio/web/api/ptrade_deploy.py` | 修改 | 是 | P3-5 |
| `webapp/src/api/client.ts` | 修改 | 是（同时在 P4 写域） | P3-6 |
| `webapp/src/pages/DeployPage.vue` | 修改 | 是 | P3-4、P3-6 |
| `tests/test_web_deploy_ptrade.py` | 修改 2 行（:74、:98 的字符串形阶段值改为对象形） | 是 | P3-6 |
| `tests/test_web_deploy_ptrade_fix.py` | 新增（承载 §3 全部用例） | 否 | — |
| `webapp/src/pages/deployFollow.ts` | 新增（纯函数，无 Vue 依赖） | 否 | P3-4 |
| `webapp/tests/deploy-follow.test.ts` | 新增（`node --test`） | 否 | P3-4 |
| `webapp/tools/verify_deploy_follow.py` | 新增（沿 `webapp/tools/verify_*.py` 的 Playwright 族） | 否 | P3-4、P3-6 |
| `docs/evidence/web-agent/m2-p3-ptrade-20261122/p3-fix/` | 新增（实施报告、后继锚、日志） | 否 | — |

**冻结约束**：上表「是」的 6 个文件全部在 `p3-strictify/anchor/manifest-after.json` 的 106 件内（本轮只读核对 106/106 一致）。实施顺序固定为——方案复核 → 用户批准 → 建后继锚（写前态）→ 改码 → 由锚归属方重建 P3 锚（manifest-after、ANCHOR-INDEX、verify-report）→ 回归 → 验收。锚未重建前 `verify_consistency.py` 第 3 项必然失败，属预期，不得以复跑该脚本的方式「确认」。

**与 P4 的排程**：`client.ts` 同时是 P4 的写域，P4 实施硬前置仍是 P3 用户终验（含本修复验收）。

### 1.3 明确不做

- 不改内核 `deliver.py` / `runner.py` / `artifact_manifest.py`（后者是共享层，改它影响另三个 Web 子进程）；
- 不改 QMT 部署页与 QMT 服务（同页另一页签，非本次复核范围）；
- 不新增 npm 依赖；不做 Git 操作。

---

## 2 逐项修复设计

### 2.1 P3-1 必需产物缺失仍可 done

**根因（实读）**

- `ptrade_deploy_child.py:79–87`：遍历内核返回的 `artifacts` 时 `if fp.is_file()` 才登记——不存在的文件被静默跳过，缺键不报；GEN 旁挂件同样「有才登记」。
- `ptrade_deploy_child.py:107–108`：只凭 `report["status"] == "PASS"` 置 `done`。
- `artifact_manifest.py:109–139` `verify_artifacts` 与 `:228–244` `finalize_job`：只复核**已登记**的产物，所以缺件不会被发现。
- `ptrade_deploy_svc.py:186–194` `_finish`：同样只复核已登记项。

**修复设计**

1. **必需集**（来源＝内核交付契约 `deliver.py:340–344` 与 `:333–336`）：
   - `product`、`report`、`runbook` 三个键必须存在于内核返回的 `artifacts`，且对应文件必须存在；
   - 交付包必须含 GEN 旁挂件 `<product>.gen.json`（Web 创建端强制要求源产物带 GEN，见 `ptrade_deploy_svc.py:117`，故 PASS 时包内必有）；
   - 三件必须同处期望目标目录 `<DEMO_ROOT>/<safe_dir_name(name)>`（§2.3），并与 `stages.P6_deliver.details.out_dir`（`runner.py:372`）一致。
2. 子进程在内核返回后做**必需集完整性检查**：任一不满足 ⇒ `state=err`、`error.code=ARTIFACT_INTEGRITY_FAILED`、`message` 逐条列缺项，退出码非 0，不进入 `done`。
3. `PASS` 的判定同时要求七段齐全且均为 `PASS`（防状态与阶段自相矛盾）。
4. 服务层 `_finish` 复核时按 manifest 里登记的 `required_artifacts` 重核一遍必需集（不只核已登记项的 SHA）；失败时**把 manifest 一并改为** `err/ARTIFACT_INTEGRITY_FAILED`，保证清单与 GET 同报。

`ARTIFACT_INTEGRITY_FAILED` 是既有码（`job_contract.py:65`，CLI 退出 9、HTTP 409），不新增。

### 2.2 P3-2 取消和恢复时丢失人工检查态

**根因（实读）**

- `ptrade_deploy_svc.py:246`：`cancel()` 开头 `job = self.status(job_id)` 拿到的是**合并副本**（`:240–243` 用 `{**job, …}` 新建字典），其后的状态修改与落盘都作用在副本上，管理器内存里的原记录未变。
- `ptrade_deploy_svc.py:183–200` `_finish`：无终态守卫。`cancel()` 调 `terminate()` 后，监控线程在 `:161–163` 收到退出码即调用 `_finish`，把状态改写成 `err`、错误改写成 `DEPLOY_FAILED`，且原记录里没有 `manual_check_path`，落盘后人工检查路径消失。
- `ptrade_deploy_svc.py:202–213` `_alive`：只比 pid 与命令行子串，不比创建时刻。`:140` 已采集 `create_time` 却从未使用，PID 复用会误判存活。
- `ptrade_deploy_svc.py:165–177`：超时后 `terminate()` 在确认窗内未退出时直接 `pass` 并 `_procs.pop`，进程脱管，可能继续写目标目录。
- `ptrade_deploy_svc.py:226–239` `status()`：重启恢复时对「进程已丢」的作业只给 `PROCESS_LOST`，人工检查路径取自 manifest 或 job，二者都没有就是空，尽管磁盘上可能已有备份目录。

**修复设计：单一记录 ＋ 单写入点 ＋ 意图先行**

1. **单一记录**：`job.json` 是作业状态的唯一正本；内存字典只做索引。所有状态变更经同一个 `_transition(job_id, **fields)`，在 `self._lock` 内完成「读现值 → 守卫 → 写 → 落盘」。`status()` 不再返回被修改的副本。
2. **意图先行**：取消与超时在终止进程**之前**先把持久意图写入 `job.json`（`intent: "cancel" | "timeout"`）。监控线程看到意图后只补记 `exit_code` 与子进程终态，不得再写竞争性终态。这与共享 `JobManager._finish` 的终态守卫（`web/core/jobs.py:267–282`）同构。
3. **写入阶段标记**：子进程在阶段边界原子写 `job_dir/phase.json`：`started → backup_started → backup_done → kernel_started → kernel_finished → finalized`。`kernel_started` 之后视为「可能已写目标」（P6 在内核内部，壳层不可见）。
4. **按实际写入阶段定性**（取消与超时共用）：

| 取消/超时时的阶段 | 目标目录是否可能被写 | 结果状态 | 人工检查路径 |
|---|---|---|---|
| `started` | 否 | `cancelled`（超时为 `timeout`） | 无 |
| `backup_started` / `backup_done` | 否（仅备份副本可能不完整） | `cancelled` / `timeout` | 备份目录（注明「仅备份，目标未动」） |
| `kernel_started` | 是 | `unconfirmed` | 备份目录 ＋ 目标目录 |
| `kernel_finished` 及之后 | 是，但报告已出 | 按报告与必需集判定；判定不了则 `unconfirmed` | 同上 |

5. **进程身份三验**：存活判定改为 pid ＋ `create_time` ＋ 命令行整表比对，直接复用 `web/core/jobs.py:124–140` 的 `verify_three`（判定 `ok/dead/unknown/mismatch`）。作业记录须同时保存 `cmdline`——现行只存 `pid` 与 `create_time`（`ptrade_deploy_svc.py:143–149`）。PID 复用判为 `mismatch`，按「进程已丢」处理，绝不当作存活。
6. **终止升级**：超时与取消统一走「terminate → 确认窗 → kill → 确认窗」（同 `jobs.py:303–313`）；两次都没确认退出则保持跟踪直到进程消失，状态 `unconfirmed`，不脱管。
7. **重启恢复**：管理器启动时扫描 `job.json`，对非终态作业按三验结果分流——身份 `ok` 则重新跟踪；`dead` 且 manifest 已终态则采纳 manifest（并过 §2.1 必需集复核）；`dead` 且 manifest 非终态则 `recovery_pending` ＋ `PROCESS_LOST`；`unknown/mismatch` 则 `recovery_pending` ＋ `IDENTITY_MISMATCH`。已是 `cancelled/timeout/unconfirmed` 的作业原样保留。人工检查路径一律由磁盘事实推导（备份目录是否存在、阶段标记），不依赖内存。
8. GET 与重启后读取走同一函数，保证互相一致。

### 2.3 P3-3 备份目录和写互斥键不一致

**根因（实读）**

- `ptrade_deploy_child.py:46`：`out_dir = DEMO_ROOT / args.name`，用**原始名**拼目标目录；`:58–64` 按它备份。
- `deliver.py:306–310`：内核目标目录是 `resolve_out_root(cfg) / safe_dir_name(dir_name or strategy_id)`，而 `safe_dir_name`（`:42–47`）会替换非法字符并截断到 40 字符（`:39`）。名称 41 字符时，内核写前 40 字符目录，子进程却去备份那个不存在的 41 字符目录，备份为空。
- `ptrade_deploy_svc.py:121–126`：互斥键是**来源 SHA**。两个不同产物（SHA 不同）若派生出同名目标目录，可同时写同一目录。

**修复设计**

1. **一个函数算目标**：服务层与子进程统一用内核的 `deliver.safe_dir_name(name, fallback=derive_strategy_id(name) or "strategy")` 计算目标目录（直接 import 内核纯函数，不另写一套）。
2. 子进程按该目录备份；内核返回后比对 `stages.P6_deliver.details.out_dir`，不一致即 `err`（`TARGET_MISMATCH`）。manifest 新增 `target: {dir, name_raw, name_safe}`，`backup` 新增 `source_dir`，人工恢复说明引用同一目标。
3. **互斥键改为目标目录**：`target_key = str(target_dir.resolve()).lower()`（Windows 不分大小写）。创建时在锁内检查内存与已落盘的全部非终态作业，目标相同即 `409 CONFLICT`。来源 SHA 相同的检查保留为子集。
4. 互斥登记持久化在 `job.json`，重启后仍生效。

**残余风险（不在本批，登记）**：Web 管理器内的互斥管不到 CLI / GUI / 另一个 Web 进程同时向同一目标目录部署；内核 P6 没有目标目录级互斥。跨入口并写须内核侧另立（见 §7 R-1）。

### 2.4 P3-4 已建单丢失

**根因（实读）**

- `DeployPage.vue:94–98`：`createPtradeDeploy` 与紧随的 `ptradeDeployStatus` 在同一个 `try` 里。首次查询抛错（如 503）就进 `:101–104` 的 `catch`，提示「创建失败」，而 `ptradeJob.value` 仍是 `null`，POST 返回的 `job_id` 没有被任何变量持有。
- `DeployPage.vue:107–115`：`refresh()` 只在 `ptradeJob.value` 为真时才查询，于是后续轮询不再查该 ID，也无法取消。
- `DeployPage.vue:130`：切换页签把两个作业引用都置空，正在跟踪的作业同样丢失。

**修复设计**

1. 把「跟踪作业」的逻辑抽成纯函数模块 `webapp/src/pages/deployFollow.ts`（状态 ＋ 归约函数，不依赖 Vue），页面只负责调用与渲染。规则：
   - POST 成功的瞬间即持有 `job_id`，进入跟踪态；
   - 查询失败只记录「上次查询失败」，保持跟踪态，下一轮重查同一 ID；
   - 取消在持有 `job_id` 且未终态时可用；
   - POST 失败才回到空闲态；
   - 请求进行中禁止再次 POST（防连点产生第二个作业）。
2. 每个页签各保留一份跟踪状态，切换页签不清空；活动作业 ID 写入 `sessionStorage`，页面刷新后恢复轮询。
3. 页面文案区分「创建失败」与「已创建，查询失败」。

### 2.5 P3-5 请求参数与产物新鲜度

**根因（实读）**

- `ptrade_deploy.py:54–62`：`kv = int(kv)` 会把 `5.7` 转成 `5`、把 `"10"` 转成 `10` 并放行。
- `ptrade_deploy.py:63–67`：只取认识的三个字段，请求体里的其他字段（如 `output_root`、`source`）被静默忽略，与页面「不接受 YAML/source/输出根」的声明不符。
- 新鲜度：产物列表只给 `gen_sidecar` 有无（`ptrade_deploy_svc.py:89–101`）；「GEN 陈旧」要到子进程跑进内核 P0 才判（`runner.py:244–251`），那时作业已创建、进程已启动。

**修复设计**

1. **严格入参**：用 pydantic 模型校验请求体——`extra="forbid"`、严格类型。`keep_versions` 只接受整数 `5`/`10` 或 `null`（字符串、小数、布尔一律拒）；`profile` 限 `PROFILES` 现有键；只接受契约里的 `ack` 对象（`API-CONTRACT.md:21–28`），顶层 `ack_*` 写法按未知字段拒。不合规一律 `422 VALIDATION`，`detail.errors` 逐字段给出原因。
2. **可用性判定单一来源**：服务层新增 `evaluate_product(product_path)`，一次算完路径围栏、后缀、GEN 有无、GEN 新鲜度（调用内核 `preflight.check_import_freshness`，`preflight.py:335–379`），返回 `{ok, code, detail}`。
3. `create()` 在**建作业目录与启动进程之前**调用它；不可用即返回确定错误码，不建作业。陈旧 GEN 返回 `409 IMPORT_STALE`（契约 `API-CONTRACT.md:61` 已登记此码，现实现缺）。
4. 产物列表每个选项带 `eligible` 与 `reason_code`，由同一个 `evaluate_product` 产出；页面禁用不可选项并显示原因。
5. 被拒请求的保证：不建作业目录、不启动子进程、不留 `job.json`。

### 2.6 P3-6 结果展示契约不一致

**根因（实读）**

- `runner.py:63–72`：`to_dict()` 的 `stages` 是 `{段名: {status, reason, details}}`；`client.ts:118` 却声明 `Record<string, string>`。
- `client.ts:116` 声明 `error: string | null`，而实际既可能是字符串（`"TIMEOUT"`）也可能是对象（manifest 的 `{code, message}`）；`:119` 把产物声明为 `ExportArtifact[]`（无 `path`），实际每项带绝对 `path`。
- `ptrade_deploy_svc.py:240–243`：`source`、`report` 只藏在嵌套的 `manifest` 里，顶层没有；契约 `API-CONTRACT.md:39–53` 规定的顶层 `source`/`report` 未兑现。
- `DeployPage.vue:219–224`：只显示状态、错误、人工检查路径、备份目录、归档目录，不显示 P0–P6、原因、源/报告 SHA、产物清单。
- 既有测试 `tests/test_web_deploy_ptrade.py:74、:98` 用字符串形的阶段值，固化了错误形态。

**修复设计**

1. **GET 响应定型**（顶层字段）：`job_id`、`kind`、`state`、`terminal`、`exit_code`、`created_at`、`finished_at`、`params`、`source{path, sha256}`、`target{dir, name_raw, name_safe}`、`stages`（对象形）、`report{path, sha256}`、`artifacts[{name, path, sha256, bytes}]`、`backup{dir, source_dir, files[]}`、`archive{dir, versions[]}`、`manual_check_path`、`manual_check_paths[]`、`write_phase`、`error`。
2. `error` 统一为对象 `{code, message, detail?} | null`；历史上的字符串码（`TIMEOUT`、`CANCELLED_UNCONFIRMED`、`PROCESS_LOST` 等）在服务层映射成对象。
3. `client.ts` 类型按真实形态重写；页面增加阶段表（P0–P6 的状态与原因）、源/报告 SHA、产物清单、备份明细，成功与失败两路都渲染。
4. 既有测试两行改为对象形。

---

## 3 用例分类与逐例判据（42 例）

**三类口径（v2，取代 v1 的「每例修前必红」）**

| 类别 | 含义 | 修前 | 修后 | 数量 |
|---|---|---|---|---|
| 缺陷复现 | 复现复核件所指的缺陷行为 | 必须红 | 必须绿 | 37 |
| 正向对照 | 合法情形，证明修复没有误拦 | 必须绿 | 必须绿 | 2（D1-07、D3-04） |
| 回归 | 与本缺陷相邻的既有正确行为，修复不得改坏 | 必须绿 | 必须绿 | 3（D4-03、D4-04、D5-03） |

- **修前一栏的实测状态（v3）**：2026-11-26 已在系统临时目录对现行代码做只读实测（脚本 `probe-r4/probe_r4.py`、读数 `probe-r4/probe-readings.json`、逐例映射 `probe-r4/P3-PRE-FIX-BASELINE.json`，均在 `n23-review-fix-20261125/` 下；仓库零写入、生产 `data/` 零接触）。42 例中：
  - **完整实测 28 例**，读数与下表修前栏一致：D1-01～D1-07、D2-01、D2-04～D2-09、D3-01～D3-06、D5-01～D5-04、D5-06～D5-08、D6-01；
  - **部分实测 3 例**：D5-05、D5-09——建作业成功（200）已实测，其后的内核 P0 失败未等待（内核新鲜度函数对夹具实测判为陈旧，P0 调用点为读码）；D6-03——API 侧已实测，页面侧未测；
  - **等同计入 2 例**：D2-02、D2-03——现行没有阶段标记，取消不分写入阶段，三例修前是同一流程，该流程已实测 15 次；
  - **未实测 9 例**：D4-01～D4-06（前端）、D6-02（源码级）、D6-04（编译期）、D6-05（页面），仍为读码推断；其中回归例 D4-03、D4-04 的「修前绿」尚未实测。
- 实测不替代实施验收：实施时仍先按原码跑一遍全部 42 例并留日志。缺陷复现例若实跑为绿，或对照与回归例若实跑为红，都说明用例判别力或修前预期有误，停批回呈，不得静默改判。
- 修后：缺陷复现任一例仍红，或对照与回归任一例转红，即停批回呈。
- 修前与修后两份运行日志都入证据。

**载体**：标「子进程级」的用例在进程内调用 `ptrade_deploy_child.main()` 并替换内核入口 `_run_deploy`；替身按内核口径写产物——三件落在 `<DEMO_ROOT>/<safe_dir_name(name)>`，带 GEN 旁挂件。其余为管理器级、API 级或前端级（§3.4）。

### 3.1 P3-1 缺件仍 done（7 例；D1-01～D1-05 为子进程级）

| 用例 | 类别 | 场景 | 修前 | 修后 |
|---|---|---|---|---|
| D1-01 | 缺陷复现 | 内核回 `PASS`，`artifacts` 缺 `runbook` 键 | `rc=0`，清单与 GET 均为 `done` | `rc≠0`；清单与 GET 均为 `err`，`error.code=ARTIFACT_INTEGRITY_FAILED`，消息点名 `runbook` |
| D1-02 | 缺陷复现 | 三键齐全，但 `report` 指向的文件不存在 | 缺失文件被静默跳过，`done` | 同 D1-01，消息点名缺失文件 |
| D1-03 | 缺陷复现 | 包内缺 GEN 旁挂件 | `done` | 同 D1-01，消息点名 GEN 旁挂件 |
| D1-04 | 缺陷复现 | 清单落盘后篡改 `product` 文件，再触发服务层复核 | GET 为 `err`，但错误码是 `DEPLOY_FAILED`，清单仍写 `done` | GET 与清单同为 `err/ARTIFACT_INTEGRITY_FAILED` |
| D1-05 | 缺陷复现 | 三件与 GEN 齐全、SHA 一致，但落在 `DEMO_ROOT` 下的另一目录（仍在围栏根内） | `done` | `err`，消息指明实际目录与期望目录 |
| D1-06 | 缺陷复现 | D1-01 之后调 GET | GET 报 `done` | GET 与清单同为 `err/ARTIFACT_INTEGRITY_FAILED` |
| D1-07 | 正向对照 | 三件 ＋ GEN 齐全且 SHA 一致；随后重建管理器（模拟重启）再 GET | `done`（`rc=0`）；重启后仍 `done` | 仍为 `done`；重启后经必需集复核仍 `done` |

### 3.2 P3-2 取消、超时与恢复（9 例，管理器级）

| 用例 | 类别 | 场景 | 修前 | 修后 |
|---|---|---|---|---|
| D2-01 | 缺陷复现 | 在 `kernel_started` 阶段取消，随后进程以 `-15` 退出，等监控线程收尾 | 终态被改成 `err/DEPLOY_FAILED`，人工检查路径消失 | 保持 `unconfirmed`、`CANCELLED_UNCONFIRMED`，人工检查路径含备份与目标目录 |
| D2-02 | 缺陷复现 | 在 `started` 阶段取消（尚无任何写入） | 现行不分阶段，走 D2-01 同一流程：取消接口返回 `unconfirmed`，收尾后落成 `err/DEPLOY_FAILED`，人工检查路径消失 | `cancelled`，人工检查路径为空 |
| D2-03 | 缺陷复现 | 在 `backup_started` 阶段取消 | 同 D2-02；没有「仅备份、目标未动」的说明 | `cancelled`，人工检查路径指向备份目录并注明目标未动 |
| D2-04 | 缺陷复现 | 超时，且 `terminate` 在确认窗内未退出 | 只调一次 `terminate`、不升级 `kill`；作业被移出跟踪，后续退出不再记录 | 先 `terminate` 后 `kill`；确认退出前一直在跟踪；最终 `unconfirmed`，人工检查路径存在 |
| D2-05 | 缺陷复现 | PID 被另一进程复用（创建时刻不同、命令行相同） | 判为存活，状态停在 `running` | 判 `mismatch`，状态 `recovery_pending`、`IDENTITY_MISMATCH` |
| D2-06 | 缺陷复现 | 取消落定后重建管理器（模拟重启）再 GET | 与重启前一致，但两边都是 `err/DEPLOY_FAILED`、无人工检查路径 | 重启前后逐字段一致，取值为 `unconfirmed`、`CANCELLED_UNCONFIRMED`，人工检查路径存在 |
| D2-07 | 缺陷复现 | 运行中崩溃：进程已死、清单非终态、磁盘上有备份目录 | 状态与错误码已对（`recovery_pending/PROCESS_LOST`），人工检查路径为空 | 人工检查路径由磁盘推导，指向备份目录 |
| D2-08 | 缺陷复现 | 运行中崩溃：进程已死、清单写 `done`，但缺一个必需产物 | 不复核，直接采纳 `done` | 先过 §2.1 必需集复核，判 `err/ARTIFACT_INTEGRITY_FAILED` |
| D2-09 | 缺陷复现 | 取消与进程退出交错（三种受控先后） | 随两份落盘的先后而变（实测）：取消先落盘 ⇒ 收尾后 `err/DEPLOY_FAILED`（15/15）；进程先退出并收尾 ⇒ 取消被拒「任务已终态」；取消后落盘 ⇒ 磁盘与重启后是 `unconfirmed`，同一管理器内 GET 却是 `err` | 每次相同：意图先写者为准，只有一个终态；同一管理器内、磁盘、重启后三处一致 |

### 3.3 P3-3 目标目录与互斥（6 例）

| 用例 | 类别 | 场景 | 修前 | 修后 |
|---|---|---|---|---|
| D3-01 | 缺陷复现 | 名称 41 字符；目标目录（前 40 字符）预置旧产物（子进程级） | 备份清单为空 | 备份清单含旧产物；`backup.source_dir` 等于内核实际输出目录 |
| D3-02 | 缺陷复现 | 名称含 Windows 非法字符与首尾空格（子进程级） | 原始名目录不存在，子进程无从备份，清单没有备份记录；内核写入替换非法字符后的目录 | 备份记录指向内核实际目录，二者一致 |
| D3-03 | 缺陷复现 | 两个 SHA 不同、目标目录相同的产物，第一个未终态时创建第二个 | 允许，产生两个写者 | `409 CONFLICT`，不建第二个作业 |
| D3-04 | 正向对照 | 名称、目标目录、内容都不同的两个产物并发（夹具约束见表下） | 允许（实测两个作业均创建） | 仍允许（确认互斥没有过宽） |
| D3-05 | 缺陷复现 | D3-03 的两个产物，第一个未终态时重建管理器（模拟重启）后再创建第二个 | 允许（按来源 SHA 查重，SHA 不同不冲突） | `409 CONFLICT`（互斥键随作业记录持久化） |
| D3-06 | 缺陷复现 | 核对清单的 `target.dir`、`backup.source_dir`、内核 `out_dir`、人工恢复目标 | 清单没有 `target` 与 `backup.source_dir` | 四者指向同一目录 |

**D3-04 的夹具约束（v3 增补）**：两个产物的内容必须不同，SHA 必须不同。现行互斥按来源 SHA 查重（`ptrade_deploy_svc.py:121–126`），内容相同的两个产物，第二个直接 `409 CONFLICT`（实测）。那样的对照例会因与目标目录无关的原因变红，没有判别力。既有夹具 `tests/test_web_deploy_ptrade.py:44–48` 的 `_product` 对每个产物写同一份内容（`b"# ptrade\n"`），不能直接沿用。

### 3.4 P3-4 已建单丢失（6 例，前端级）

| 用例 | 类别 | 场景 | 修前 | 修后 |
|---|---|---|---|---|
| D4-01 | 缺陷复现 | POST 成功，首次查询返回 503 | 提示「创建失败」，`job_id` 丢失 | 保持跟踪，提示「已创建，查询失败」，下一轮重查同一 ID |
| D4-02 | 缺陷复现 | D4-01 之后点击取消 | 无作业可取消 | 对该 ID 发取消请求 |
| D4-03 | 回归 | D4-01 全程统计 POST 次数 | 恰为 1 次 | 仍恰为 1 次（重试只重查状态，不再 POST） |
| D4-04 | 回归 | POST 返回 4xx | 回到空闲态，不发起任何查询 | 不变 |
| D4-05 | 缺陷复现 | 同一事件循环内连点两次确认按钮 | 两次点击都进入提交，发出两个 POST | 只发出一个 |
| D4-06 | 缺陷复现 | 跟踪中切换页签再切回；跟踪中刷新页面 | 作业引用丢失 | 仍在跟踪同一 ID |

D4-01～D4-05 在纯函数模块上用 `node --test` 跑；D4-06 与 D4-01 另在 Playwright 脚本里用路由拦截复现（首个状态请求返回 503）。

### 3.5 P3-5 入参与新鲜度（9 例，API 级）

| 用例 | 类别 | 场景 | 修前 | 修后 |
|---|---|---|---|---|
| D5-01 | 缺陷复现 | `keep_versions: 5.7` | 被转成 `5` 放行（200） | `422 VALIDATION`，`detail.errors` 指明类型不符 |
| D5-02 | 缺陷复现 | `keep_versions: "10"` | 放行（200） | `422 VALIDATION`，`detail.errors` 指明类型不符 |
| D5-03 | 回归 | `keep_versions: true` | `422 VALIDATION` | 仍为 `422 VALIDATION`（只断言状态码与错误码） |
| D5-04 | 缺陷复现 | 请求体多带 `output_root`、`source` | 静默忽略（200） | `422`，逐个点名未知字段 |
| D5-05 | 缺陷复现 | 产物 GEN 时间早于第一跳源码修改时间 | 作业创建成功（200），随后在内核 P0 失败 | `409 IMPORT_STALE`，不建作业 |
| D5-06 | 缺陷复现 | D5-05 的请求之后检查作业目录与进程启动次数 | 有作业目录，启动函数被调用 | 无作业目录，启动函数零调用 |
| D5-07 | 缺陷复现 | 产物列表对 D5-05 的产物 | 只带 `gen_sidecar`，仍可选 | `eligible=false`、`reason_code=IMPORT_STALE` |
| D5-08 | 缺陷复现 | 产物列表对无 GEN 与正常产物 | 没有 `eligible` 与 `reason_code` | 分别为 `LEGACY_ACK_REQUIRED` 与 `eligible=true` |
| D5-09 | 缺陷复现 | 遍历产物列表逐个发 POST | 陈旧产物在列表里可选，创建后才失败 | 可选项全部创建成功；不可选项返回的错误码与列表一致 |

### 3.6 P3-6 展示契约（5 例）

| 用例 | 类别 | 场景 | 修前 | 修后 |
|---|---|---|---|---|
| D6-01 | 缺陷复现 | 成功作业的 GET 响应对照 §2.6 字段清单 | 缺顶层 `source`/`report`/`target` | 字段齐全、类型正确 |
| D6-02 | 缺陷复现 | `client.ts` 的 `stages`、`error`、`artifacts` 三处类型与 D6-01 的真实响应比对（源码级） | 三处都不符 | 三处一致 |
| D6-03 | 缺陷复现 | 内核在 P5 失败（带原因），其后各段 SKIPPED | 顶层没有 `source.sha256` 与 `report.sha256`，页面不显示原因 | `state=err`；`stages.P5_gates.reason` 非空；两个 SHA 在顶层可见；后续段为 `SKIPPED` |
| D6-04 | 缺陷复现 | 把 D6-01 的真实响应赋给 `PtradeDeployJob` 类型的编译期用例，加 `tsc --noEmit` | 编译不通过 | 通过 |
| D6-05 | 缺陷复现 | 页面渲染成功与失败两路 | 只有状态与错误 | 两路都显示 P0–P6 表、SHA、产物与备份（Playwright） |

---

## 4 状态与数据契约（实施时照此落地）

### 4.1 状态迁移

| 起始 | 事件 | 结果 | 人工检查路径 |
|---|---|---|---|
| running | 子进程退出，`rc=0`，清单 `done`，必需集齐全 | done | 无 |
| running | 子进程退出，其余情形 | err | 取清单 |
| running | 取消，阶段 ≤ `backup_done` | cancelled | 见 §2.2 第 4 点 |
| running | 取消，阶段 ≥ `kernel_started` | unconfirmed | 备份 ＋ 目标 |
| running | 超时，退出已确认 | timeout | 同上按阶段 |
| running | 超时，退出未确认 | unconfirmed | 同上 |
| running | 重启后进程已丢、清单非终态 | recovery_pending | 磁盘推导 |
| running | 重启后身份存疑 | recovery_pending | 磁盘推导 |

done / err / cancelled / timeout 为终态；unconfirmed / recovery_pending 为非终态，继续占用目标目录互斥。

### 4.2 错误码

沿用 `job_contract.ERROR_MAP`，不新增：`ARTIFACT_INTEGRITY_FAILED`、`IMPORT_STALE`、`CONFLICT`、`VALIDATION`、`PROCESS_LOST`、`IDENTITY_MISMATCH`、`TIMEOUT`、`CANCELLED_UNCONFIRMED`。`TARGET_MISMATCH` 为新码候选，实施前须经总调度确认是否入表；未入表则并入 `ARTIFACT_INTEGRITY_FAILED`。

---

## 5 回归与验收

1. 既有 `tests/test_web_deploy_ptrade.py` 4 例保持通过（其中 2 行按 §2.6 改为对象形）。
2. 新增 `tests/test_web_deploy_ptrade_fix.py`：缺陷复现 37 例修前红跑、修后绿跑，两份日志入证据；正向对照 2 例与回归 3 例修前修后均绿。修前实跑与 §3 所列不符时，按「用例判别力不足」停批回呈，不得静默改判。修前栏的只读实测（§3）覆盖 33 例（完整 28、部分 3、等同 2），不能替代这里的红绿日志；未实测的 9 例以这里的日志为准。
3. 前端：`node --test webapp/tests/deploy-follow.test.ts` 全绿；`npm run build` 通过；Playwright 脚本产出截图与断言记录。环境缺 Node 或 Playwright 时用例判失败并写明原因，不 skip。
4. Web 全量回归与 P0/P1/P2 回归：失败集与 P3 验收矩阵 §6 的基线逐项相同，不得新增。
5. **三端同输入输出证据补足**（复核件 verification 指出仍缺）：同一产物分别经 CLI `qs-compile deploy`、GUI 快捷页、Web 入口部署，产物 SHA 逐位一致。本修复改动 Web 壳层后须重出这份对拍，作为用户终验前置。
6. 验收顺序：Codex 复核本方案 → 用户批准 → 实施 → 独立复核 → 用户终验。

---

## 6 回退与锚

- 后继锚 `docs/evidence/web-agent/m2-p3-ptrade-20261122/p3-fix/anchor/`：改码前对 §1.2 每个「修改」文件做整文件字节快照并登记 SHA；新增文件登记清单，回退即删除。
- Web 层全部未入库，`git diff` 不覆盖，回退锚只能走字节轨（沿 P3 现行做法）。
- 锚建后立验：从锚恢复到临时目录，逐文件 SHA 与写前态一致（铁律 03）。
- 缺陷复现任一例修后仍红，或正向对照、回归任一例修后转红，或既有回归新增失败，即停批回呈。

---

## 7 同族风险登记（不在本批）

| 编号 | 事实 | 归属 |
|---|---|---|
| R-1 | 内核 P6 没有目标目录级互斥，跨入口并写无保护 | 内核（节点7 / 总调度立项） |
| R-2 | `ptrade_convert_svc.py:214–306` 与 `ptrade_deploy_svc.py` 同构：`_finish` 无终态守卫、`_alive` 不比创建时刻、取消改副本。`export_svc.py` 的 `_finish` 有终态守卫（`:118–122`），但取消同样改的是副本（`:152–170`） | 待总调度定是否立项核查 |
| R-3 | 另三个 Web 子进程（`ptrade_convert_child.py:115`、`qmt_convert_child.py:104`、`qmt_deploy_child.py:74`）同样经 `finalize_job`，只复核已登记产物 | 待总调度定是否立项核查 |

---

## 8 纯增益审计（铁律 18）

| 审计项 | 结论 |
|---|---|
| 是否影响其他功能 | 仅 PTrade 部署页签与其 API；QMT 页签零改动。P3-1/P3-5 会把原先「放行」的请求改为拒绝——这是缺陷修复的预期效果，属新增检测型 |
| 是否影响回测性能 | 否 |
| 是否影响回测精度 | 否 |
| 内核改动 | 无 |

---

## 9 知识反哺检索留痕（铁律 21/22 · R1）

```text
知识反哺：[命中] DB-2026-0009（db/D4，2026-10-31）——tmp_path 隔离仍污染生产目录（写锁落真实 data/snapshots）；
          鉴别用例的锁目录一律经 QS_WRITE_LOCK_DIR 重定向到临时目录，并在用例内断言生产路径未被创建
知识反哺：[命中] 铁律 03（iron-rules/03-写前快照.md）——Web 层未入库，回退锚走字节轨且建后立验
知识反哺：[命中] 铁律 18（iron-rules/18-纯增益审计.md）——新增检测型与纯恢复型分列验收
知识反哺：[无命中] 「取消改状态副本被监控线程覆盖」「必需产物只核已登记项」两个缺陷模式
          （检索面：knowledge/** 全族 + domain D4/D5）——待实施验证后沉淀
```

**本轮沉淀**：`N/A（理由：方案轮无实施；两个缺陷模式待红绿用例验证后定条目）`

---

## 10 待确认事项

1. `TARGET_MISMATCH` 是否入 `ERROR_MAP`（§4.2）。
2. R-2、R-3 两处同族风险是否立项核查（§7）。
3. 既有测试 2 行的修改是否计入「最小测试适配白名单」——它们在 P3 冻结锚内，须随后继锚一并解冻。

---

## 11 修订记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v1 | 2026-11-25 | 初稿：六项缺陷的根因、修复设计与 42 个用例；单一口径「每例修前必红」 |
| v2 | 2026-11-26 | 按总调度 R2 局部收指示（2026-11-25）第 1 项：42 例分为缺陷复现 37、正向对照 2、回归 3；D1-07、D3-04 明列修前修后均须通过；§5、§6 的判据随类别改写。更正或增补 14 例的修前预期与用例定义（见 §0B）。用例数不变。另存新路径，v1 原件不动；零代码改动、零 Git |
| v3 | 2026-11-26 | 按总调度 2026-11-26 工作指示块（block_id `5d4c1dcd609c58e7`）自核，并对照只读实测读数：更正 D2-02、D2-03 的修前栏（稳定状态是 `err/DEPLOY_FAILED`，不是 `unconfirmed`）与 D3-02 的修前栏措辞；D3-04 增补夹具约束（两产物内容必须不同）；D2-09 把受控交错写成三种实测先后，修后判据补「三处一致」；§3 写明 42 例修前栏的实测状态（完整 28、部分 3、等同 2、未测 9）。分类与用例数不变。另存新路径，v2 原件不动；零代码改动、零 Git |
