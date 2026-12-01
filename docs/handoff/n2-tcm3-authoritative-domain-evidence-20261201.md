# TC-M3 补证：节点2 行（序号 63）——旧 action 的权威归属

- **作答轮**：round46-live（block_id `df2f0d18dfa36f2f`），动作 `N2.TCM3.authoritative-domain-evidence`
- **补证对象**：TC-M3 补证表 `/owner_groups/1`（节点2）
  - `path`：`docs/handoff/dispatch-zcode-inbox/codex/20261201-out197-epoch2-immediate-review/TC-M3-21h-evidence-preparation.json`
  - `bytes`：**408,265 B**
  - `sha256`：**`e48970d68e9411d646ebd7dc1d4424ad679d5a23463c419d1c477c27075e16f2`**（实测一致）
- **同块并行**：TC-M3 序号 63 的 1 行（即上表同一条 requirement，`pool_index=63`）
- **编制时刻**：2026-12-01 22:10 +08:00
- **边界**：仅原证与映射补证。**未新采样、未改哨兵/生产/图态/Git、未新造卡、未自写映射**。

---

## 一、结论（先给判定，后附证据）

| 项 | 判定 |
|---|---|
| 该 action（`N2.R40.result-semantics-correction`）**属于哪张卡？** | 🔴 **UNKNOWN —— 卡目录中无任何登记** |
| 该 action **属于哪张卡的哪一步？** | 🔴 **UNKNOWN —— 本席唯一在编卡 `N2-SENTINEL-DAILY` r2 的 steps 仅 S1/S2/S3，无一对应** |
| 该 action **属于哪个实例？** | 🔴 **UNKNOWN —— 无实例绑定依据** |
| 是否为「非任务身份」？ | ⚠️ **非本席可判定**——须由**有权方**明确（TC-M3 `required_evidence` 第 1 项明列「OR documented independent non-task action classification」，该分类权不属本席） |
| 该 action **实际做了什么**？ | ✅ **已执行并有产物**（见 §三），但**执行 ≠ 卡绑定** |

**⇒ 按本轮指示，记 UNKNOWN，并列出所缺原证（§四）。**

## 二、旧 action 的身份链（原文位置 + 全 SHA，全部实测复核）

### 2.1 action 本体沿革

| 序 | 位置 | 内容 | 实测 SHA |
|---|---|---|---|
| 1 | `round40/review-actions.json` **`/actions/5`** | `action_id=N2.R40.result-semantics-correction`、`status=ACTIONABLE`、`next_action`「出勘误件，明确 success_count 统计 execute_task 返回真…**只改说明，不改代码**」 | **`0856896bf06e5ab1b35d04e7f28bcbf009fdc59ef9d25316bf4efb0c5c8db310`** ✅ 一致 |
| 2 | `round40/handoff.json` **`/actions/277`** | 同一 action，`status=ACTIONABLE` | **`d3bcee70622e1ff640828e4f6c9df41c774e09ed967e5f9364a57246615fbea6`** ✅ 一致 |
| 3 | `round41/handoff.json` **`/actions/277`** | 同一 action，`source_refs → round40/handoff.json#/actions/277` | **`85f8b60c6f4aa74f677345a581bff311a15b2a367395824da99d748c5f6b98fe`** ✅ 一致 |

> 三处 SHA 均与 TC-M3 `source_trace` 所记**逐位相同**（本轮实测，非引用）。

### 2.2 R41 时的 owner

TC-M3 记 `owner_at_R41`：
- `full_name_at_R41`：**节点2｜客户运维会话1**
- `evidence`：`round41/handoff.json` `/dispositions/1`，sha256 `85f8b60c6f4aa74f677345a581bff311a15b2a367395824da99d748c5f6b98fe`

**⇒ owner 归属清楚（节点2），但 owner ≠ 卡绑定。** 这正是 TC-M3 `do_not` 第 1 条禁止的推论：**「infer binding by owner/product name」**。

### 2.3 我的卡内是否存在对应步骤（关键否定证据）

`docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r1.md`（**23,009 B / sha256 `7698913ceae92bb778027d3be7c3a62c5674813d95cae97893815d19061aea6a`**，`card_id=N2-SENTINEL-DAILY`、`revision=2`、`card_kind=mainline`）的 **steps 全文**：

| 步 | 权限 | 状态 | action 摘要 | 与本 action 的关系 |
|---|---|---|---|---|
| **S1** | L0 | planned | 把本卡提交标准检查器取得 error=0 回执 | ❌ 无关 |
| **S2** | L1 | waiting | 向总调度提交 `N2-R35-SENTINEL-OVERLAP` 裁定请求 | ❌ 无关 |
| **S3** | L1 | planned | 按裁定落位（并入节点4 或承接） | ❌ 无关 |

**⇒ 三步均与该 action 无关。**

`decisions_needed` 仅两项：`N2-R35-SENTINEL-OVERLAP`、`N2-R35-CARD-ID-NAMING` —— **亦不含该 action**。

### 2.4 全卡目录检索（排除「另有卡」）

| 检索面 | 检索式 | 结果 |
|---|---|---|
| `docs/handoff/task-cards/**/*.md` | `result-semantics` 或 `R40.result` | **0 命中** |
| `docs/handoff/task-cards/node2/` | 目录清单 | **仅 2 个文件**：`N2-SENTINEL-DAILY-r0-prefix.md`（前像）、`N2-SENTINEL-DAILY-r1.md`（现行 r2） |

**⇒ 本席确无其他卡可承载该 action。**

## 三、该 action 的实际执行产物（证「做过」，不证「属某卡」）

| 项 | 值 |
|---|---|
| 产物件 | `docs/handoff/n2-g4-erratum-success-count-semantics-20261130.md` |
| 大小 / SHA | **8,171 B / sha256 `62e014dbbebad6c9ac60b9dafe6418a4c992fcd21bfddfaa720e50bd58b729b9`** |
| 对应 git 提交 | **`0cff3b39`**「docs(handoff): G4 口径勘误——success_count 统计 execute_task 返回真；11-25 空输入根因仍待核」 |
| 执行时点 | 2026-11-30 16:45–16:58 +08:00 |
| 该件性质 | 一次性勘误文书，**未挂任何卡的步骤编号** |

**⇒ 执行留痕完整；但「有产物」不等于「属某卡步骤」——TC-M3 `required_evidence` 第 4 项说的是「复用既有产物做证据」，不是「以产物反推卡绑定」。**

## 四、所缺原证（UNKNOWN 的原因，逐条列给有权方）

| # | 缺什么 | 谁能给 |
|---|---|---|
| **U1** | **「该 action 属哪张卡」的权威声明**（含 card_id、revision、card 全 SHA） | 总调度（Codex）／派发方 |
| **U2** | **「该 action 属该卡哪一步」的权威声明**（step id）——前提是该卡 steps 里确有对应步，**目前不存在** | 同上；或先由有权方补该步（**本席不自行补**，遵 `do_not` 第 2 条「new card per unmatched string」） |
| **U3** | **「该 action 为非任务身份」的正式分类**（若 U1/U2 均不成立） | **有权方**（本席无此分类权） |
| ~~U4~~ | ~~R40 `work-review.json` 是否含卡绑定线索~~ | ✅ **本轮已读并闭合**（见 §四.1） |

## 五、不冒充、不代写（本轮自我约束）

| TC-M3 的 `do_not` | 本席执行 |
|---|---|
| infer binding by owner/product name | ✅ 未按「owner 是节点2」推「属节点2 某卡」 |
| new card per unmatched string | ✅ **未新造卡** |
| convert CLOSED dispatch action to CLOSED task instance | ✅ 未把 `R45_same_action_state=CLOSED`（派发态）写成任务实例已闭环 |
| patch digest or mark READY to manufacture a real positive | ✅ 未改任何 digest、未标 READY |
| TRACKS 不冒充等价 | ✅ 未把任何 TRACKS 行当成本 action 的等价物 |

## 六、序号 63 的 1 行补证（同块并行）

对照 TC-M3 `/owner_groups/1/requirements/0`（即 `pool_index=63`）逐字段回应：

| 字段 | 值 | 本席补证 |
|---|---|---|
| `pool_index` | 63 | — |
| `node` | 2 | — |
| `source_action_id` | `N2.R40.result-semantics-correction` | ✅ 身份确认（§二.1 三处 SHA 实测一致） |
| `owner_at_R41` | `节点2｜客户运维会话1` | ✅ 与名册 L11 规范名一致 |
| `known_domain_summary` | 「结果计数语义文案勘误」 | ✅ 与产物件内容一致（§三） |
| `original_action_source` | `round40/review-actions.json#/actions/5` | ✅ 实测 SHA 一致 |
| `source_trace` | 3 条 | ✅ **三条 SHA 全部实测一致** |
| `missing` | `PINNED_PREIMAGE_OR_REVIEWED_MIGRATION_THEN_ASSIGNMENT` | 🔴 **未解决**（即 §四 U1/U2） |
| `R45_same_action_state` | `CLOSED` | ⚠️ **派发态**，非任务实例态（未混用） |
| `mainline_or_instance_closed` | `false` | ✅ 与 §一 判定一致 |
| `not_yet_dispatched` | `true` | — |

**序号 63 的一行结论**：
> **身份链完整（三处 SHA 全对），执行产物在位（`0ecc…`→`62e014db…`），但「属哪张卡哪一步」＝ UNKNOWN，须 U1/U2/U3 之一。**

## 七、卡变更情况（按指示决定是否重跑检查器）

| 项 | 状态 |
|---|---|
| 本卡 `N2-SENTINEL-DAILY` r2 本轮**是否改过** | **未改**（23,009 B / sha256 `7698913c…`，与前轮逐位一致） |
| 是否需重跑 `task_card_check.py` | **否**——指示明言「不改卡则复用原件，不重复跑已核大样本」 |
| 复用原件（上轮已核结果） | `tools: task_card_check.py`（18,651 B / sha256 `3d1e1dfe40063e3ba4794fbf2fd92275d952b9a867e4db39fb65f394c777fc94`）；**结果 `{"error":0,"warn":0,"info":2}`，`result=WARN`**（2 条 info 均为 `DECISION_PENDING`）；回执件 `docs/evidence/n2-sentinel-card-check-20261129.json`（886 B / sha256 `2ea0648667b12f2e…`） |

**⇒ 本轮未改卡，故未重跑检查器；如需在 v90 台账下复跑（`--ledger docs/handoff/dispatch-decision-ledger-20261201-v90.json`），请指示。**

---

2026-12-01 22:10 +08:00

### 四.1 U4 闭合：`round40/work-review.json` 实读（含一处自我订正）

**订正我先前的误记**：我在 U4 初稿里把该件写成「6,168 B / sha256 `5ef7996d…`」——
那是 `round40/review-actions.json` 里 `source_evidence` **字段记录的值**，
**不是当前盘上该文件的实测值**。**同刻三件套实测**如下：

| 项 | 实测值 |
|---|---|
| path | `docs/handoff/dispatch-rule29-20261130-round40-live-81446e51/work-review.json` |
| **size** | **7,279 B** |
| **sha256** | **`1e8110e333164bdb35969e40d552cf6e29ff12f4f978e56c91d13949ac23b8a2`** |
| mtime | 2026-11-30 14:53:35 |

> ⚠️ **两者不同即说明该件在 `source_evidence` 登记之后有过变化**，或被登记时取的是另一版本。
> **本轮以盘上实测为准**，并如实记录「登记值 ≠ 现值」这一事实，**不改任何 digest**（遵 `do_not` 第 4 条）。

**该件内与节点2 相关的全部内容（原文）**：

| 指针 | 内容 | 是否含卡绑定 |
|---|---|---|
| `/observed_at` | `2026-11-30T14:47:41+08:00` | — |
| `/nodes/1` | `node=2`、`judgment`「G4代码链定位核过。成功计数条件为 execute_task 返回真，不等于目标数据落地，也不能单凭此定位 11-25 源端空输入的根因。」、`next`「更正表述，分开调用成功、行数和源端根因」 | ❌ **仅为审核意见，无卡/步骤引用** |
| `/actions/1` | `action_id=N2.R39.run-state-writer-path`、`status=CLOSED`、`scope`「该次取证/设计交付已回，实体主线、独审与实施门分别保留」 | ❌ **是另一个 action（R39 的），非本 action** |

**⇒ U4 闭合结论：该件不含 `N2.R40.result-semantics-correction` 的卡绑定线索；反而明确记了「实体主线、独审与实施门分别保留」——即该 action 交付的是取证/设计，不构成主线卡步骤。**

### 四.2 work-review 结构说明（防误读）

该件顶层键为 `observed_at` / `package` / `actions` / `nodes` / `artifact_readbacks` / `counterexamples` / `duplicate` / `R5` / `node20_observation`，
**没有 `records` 字段**（`records` 是 `round46` 那份 work-review 的结构，两者不同，**不可混用指针**）。
`/actions/1` 与 `/nodes/1` 是两套不同索引下的条目，**被审核对象不同**（前者是 action 台账，后者是审核意见）。

