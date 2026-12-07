# PTrade 人工检查解除入口 · 设计 v2（丙项）

> 立项：`P3-FIX-PLAN-v7.md` §14.5「丙：人工检查解除入口（独立立项）」
> 授权：主人 2026-12-07 D1=三端／D2=甲（限本机可信环境）／D3=甲（不追认成功）／**D5=甲**（首版仅「保留并修复当前交付」）／**D6=甲**（CLI/PyQt 一律走 Web API，不自己写 job.json）／D4=11 件写域已批
> 审查：审查席第 16 轮（Q1–Q7）、**第 17 轮（R1–R5）**；第 17 轮结论「暂不建议直接进入实现」——本轮已按 R1–R5 修订，R4/R5 的阻断项由主人 D5/D6 关闭

## 0 修订记录（v1 → v2，依第 17 轮）

| 项 | v1（错/不足） | v2（改后） | 依据 |
|---|---|---|---|
| M1 | cancelled/timeout 写作「待定」 | **明确「第一版不支持」**，并区分三情形（见 §5.3） | R1 |
| M2 | 承诺「存前像」但只存哈希 | **真存前像文件**；前像保存失败即拒绝；哈希对象＝修改前 job.json **原始字节** | R2 |
| M3 | 幂等先校验快照后判重（顺序错） | **先判幂等、再校验快照**；用**稳定请求指纹**（排除服务端时间） | R3 |
| M4 | 「四件齐全」当通用硬闸 | **按处置方式定义硬闸**；首版仅一种处置方式，四件齐全是**必要非充分** | R4 + D5=甲 |
| M5 | 对外入口接受任意 `job_dir` | **只收 `job_id`**，服务端解析权威根；**CLI/PyQt 不写本地文件，一律调 Web API** | R5 + D6=甲 |
| M6 | — | 新增「离线不可解除」约束与并发/崩溃口径 | R5 推论 |

> 第 17 轮另纠正表述：CLI／Web API／PyQt／Web 页面是**四种适配面**（Web 页面经 Web API 调用服务）；「共用同一内核」改称「**共用解除领域服务**」。

## 1 问题

系统能产生 `manual_check=required`，但无解除入口。人工手改 `job.json` 无结构校验，`exists_valid_resolution()` 判为未处置 —— 等于绕过人工检查制度。

## 2 范围

### 2.1 做

| 项 | 内容 |
|---|---|
| 解除领域服务 | `quantstudio/ptrade_deploy/manual_resolve.py`：唯一判据实现（校验→迁移→前像→原子提交） |
| 四种适配面 | CLI（HTTP 客户端）／Web API（服务端）／PyQt（HTTP 客户端）／Web 页面（经 API） |
| 解除语义 | 人工申请 → 服务端独立验证 → 生成 `resolution.verdict="released"` → 清 `required` |
| 测试 | 契约测试（15 失败 + 1 正向）＋ 适配面一致性测试 |

### 2.2 不做

`rebuilt` 判决／自动或批量解除／自动修复回滚覆盖归档／新增共享错误码／新增认证依赖／`cancelled·timeout` 的解除迁移／**离线解除**。

## 3 权威存储与写入协调（D6=甲，关闭 R5）

| 项 | 决定 |
|---|---|
| 外部接口入参 | **只接受 `job_id`**，**禁止**接受路径／`job_dir` |
| 权威根 | 由服务端配置解析：`<data_root>/web_agent_ptrade_deploy/deploys/<job_id>/job.json`；`job_id` 须匹配 `_JOB_ID_RE` 且目录必须已存在 |
| 路径围栏 | 解析后 `Path.resolve()` 必须落在权威根之下，否则 404（不泄露存在性） |
| 写入者 | **唯一写入者是 Web 服务进程**；CLI／PyQt **不得**直接改 `job.json`，一律 `POST /api/deploys/ptrade/{id}/resolve` |
| 并发协调 | 在线入口共享 Web 服务的**同一把进程内锁** ⇒ 不存在跨进程锁问题 |
| 离线约束 | **Web 服务未运行时不可解除**（CLI/PyQt 会得到连接失败）。这是**有意接受**的限制，写进 SOP；不得以离线脚本绕过 |

> 由此，PyQt 无需与 Web 共用作业根才能「对等」——它是 HTTP 客户端，作业来源即 Web 服务。`deploy_tab.py` 若原本指向另一套存储，**本批不合并该存储**，只在解除按钮上接 Web API，并在按钮旁标注数据源。

## 4 请求 / 响应契约

### 4.1 请求（`POST /api/deploys/ptrade/{job_id}/resolve`）

| 字段 | 类型 | 必填 | 判据 |
|---|---|---|---|
| `disposition` | string | 是 | **本版仅接受 `"keep_and_fix"`**（保留并修复当前交付）；其它值 422 |
| `by` | string | 是 | 去空白非空；**声明非认证**（D2=甲），仅留痕 |
| `basis` | string | 是 | 去空白后 **≥ 8 字符** |
| `before_snapshot_sha256` | string | 是 | 64 位小写十六进制；须等于**锁内重读的当前 `job.json` 原始字节** SHA-256（不含新 resolution、不重新序列化） |
| `confirm` | bool | 是 | 必须 `true` |

> `job_id` 走 URL 路径，**不收路径**。

### 4.2 请求指纹（R3）

`fingerprint = SHA256( 规范化JSON{ job_id, operation:"release", disposition,
before_snapshot_sha256, by, basis } )`

- **排除**服务端生成字段（`at`、实际观测时间、`target_check`）；
- `by`／`basis` 使用**人工提交的原文**，不掺服务端核验结果；
- 指纹随 `resolution` 持久化。

### 4.3 幂等检查顺序（R3，顺序不可颠倒）

1. 权限与请求结构检查（403／422）；
2. **锁内**读取当前记录；
3. 若已有**有效的本次解除结果**：
   - 指纹**相同** → **200 返回既有结果，不重写、不覆盖审计**；
   - 指纹**不同** → **409 CONFLICT**；
4. 尚无解除结果 → 才校验 `before_snapshot_sha256` 与当前一致（不一致 409）；
5. 状态／进程／证据核验 → 迁移 → 存前像 → 原子提交。

> 若不按此序，第二次相同请求会因第一次已改 `job.json` 而被误判快照冲突。

### 4.4 响应

成功 200，返回与 `GET /api/deploys/ptrade/{id}` 同构的作业视图（含 `state=err`、`manual_check=none`、`resolution`）。

失败复用既有出口，**不新增共享码**：

| 情形 | 码 | code |
|---|---|---|
| 结构/类型/取值非法、`disposition` 不支持、`confirm` 非 true | 422 | `VALIDATION` |
| 快照不一致／状态已变／进程仍活／证据不足／迁移不允许／指纹冲突 | 409 | `CONFLICT` |
| 作业不存在或路径越界 | 404 | `NOT_FOUND` |
| 生产只读 | 403 | `FORBIDDEN` |

具体原因写 `detail`（`extra={...}`）。

## 5 证据结构与迁移

### 5.1 resolution（内嵌 `job.json`，不建独立文件）

```json
"resolution": {
  "verdict": "released",
  "disposition": "keep_and_fix",
  "by": "<string>", "at": "<ISO8601>", "basis": "<string>",
  "before_snapshot_sha256": "<64 hex>",
  "request_fingerprint": "<64 hex>",
  "exit_confirmed": true,
  "target_check": { "checked": true, "artifacts": [], "problems": [] },
  "before_snapshot_path": "<job_dir>/pre_resolve_snapshot.json"
}
```

### 5.2 前像（R2，真存）

- 前像＝**修改前 `job.json` 原始字节**，原样写入 `pre_resolve_snapshot.json`；
- **顺序**：先写前像并校验（回读 SHA 一致）→ 再原子替换 `job.json`；
- **前像保存失败 ⇒ 拒绝解除**（不进入迁移、不放占用）；
- 前像已保存但 `job.json` 提交失败 ⇒ 留下未完成证据，**不得释放占用**；
- 若旧记录已含 `rebuilt` resolution：前像保留旧记录，**不得覆盖**后使重建证据丢失。

### 5.3 迁移表

**本版受理（唯一）**

| 起始 | 前置 | 结果 |
|---|---|---|
| `unconfirmed`／`recovery_pending` ＋ `manual_check=required` | 进程已退出＋证据齐＋快照一致 | **`state=err`**、`manual_check=none`、`resolution.verdict=released` |

**不追认成功**（D3=甲）：目标人工修好**不得**改 `done`；原 `error` 保留。

**明确拒绝（第一版不支持，非「待实现分支」）**

| 情形 | 结果 |
|---|---|
| `done` | 409「已成功，无需解除」 |
| `err` | 409「已终态且无人工检查要求」 |
| `running` | 409「作业仍在运行」 |
| `manual_check != required` | 409「无人工检查要求可解除」 |
| **`cancelled`＋`required`** | **409 + `detail.reason="TRANSITION_UNDEFINED"`**（无待解除→若 `none` 则 409「无待解除事项」） |
| **`timeout`＋`required`** | 同上 |

> R1：本版**明确不支持**这两种迁移，**不是**留给实现者决定的待定分支；不新增 `cancelled→cancelled` 之类迁移。

**已由本入口成功解除的记录**：走 §4.3 步骤 3（幂等），**不重新套用初次受理规则**。

### 5.4 硬闸（R4 + D5=甲）

首版仅受理 `disposition="keep_and_fix"`，其硬闸：

| 判据 | 必要性 |
|---|---|
| 必需集齐全（product／report／runbook／GEN） | **必要** |
| 目录身份正确（产物在权威目标目录内） | **必要** |
| 已登记产物 SHA 与实际一致 | **必要** |
| 进程已退出（`exit_confirmed` 或身份不可存活） | **必要** |
| **以上全部满足仍不放行**——须人工 `basis` 说明 | **非充分** |

> 「四件齐全是**必要非充分**」：入口不替人修复文件，但必须独立检查所选处置方式的证据。客户端不得任填处置名称即放行。

## 6 并发与崩溃

| 情形 | 行为 |
|---|---|
| 并发两请求 | 同一把锁串行；后到者按 §4.3 判幂等或快照冲突 |
| 前像写失败 | 拒绝，状态不变 |
| 前像成功、提交失败 | 记录未完成证据，**不放占用** |
| 崩溃恢复 | 启动恢复索引遇 `resolution.verdict=released` 且 `manual_check=required` ⇒ 判为**矛盾**，按未处置处理（`exists_valid_resolution()` 第 6 条） |

**红线**：不得在控制记录未持久化时先放锁；**不得假定两次原子写等于一个事务**（故 resolution 内嵌 `job.json`，只有前像单独落盘且先于提交）。

## 7 `exists_valid_resolution()` 判据（7 条，任一不满足即未处置）

1. `verdict` ∈ `{"rebuilt","released"}`；
2. `by`／`basis`／`at`／`before_snapshot_sha256`／`request_fingerprint` 均非空，`at` 可解析；
3. `before_snapshot_sha256`、`request_fingerprint` 为 64 位小写十六进制；
4. `exit_confirmed is True`；
5. `target_check` 为对象且 `checked is True`；
6. 状态一致：`released` ⇒ `manual_check=="none"`；`rebuilt` ⇒ 仍 `required`；
7. 交接完成：`rebuilt` 须带 `handoff`；`released` 须已撤销占用。

`{}`／缺失／类型错／矛盾 ⇒ `unresolved`。

## 8 适配面一致性

| 面 | 实现 | 是否写文件 |
|---|---|---|
| Web API | `api/ptrade_deploy.py` 路由 → `svc.resolve()` → 领域服务 | **是（唯一写者）** |
| CLI | `resolve_cli.py`：HTTP 客户端 | 否 |
| PyQt | `deploy_tab.py`：HTTP 客户端 | 否 |
| Web 页面 | `DeployPage.vue` → `client.ts` → API | 否 |

**一致性判据**：同一初始记录＋同一请求，四面的**可观察结果**（HTTP 响应体与最终 `job.json`）逐字段一致；`at` 由服务端生成，测试注入固定时钟。

## 9 失败用例

F-01 `by` 空 → 422｜F-02 `basis` <8 → 422｜F-03 `confirm` 非 true → 422｜F-04 快照格式非法 → 422｜F-05 `disposition` 非 `keep_and_fix` → 422｜F-06 快照不一致 → 409｜F-07 进程仍活 → 409｜F-08 `done` → 409｜F-09 `running` → 409｜F-10 `manual_check != required` → 409｜F-11 `cancelled+required` → 409 `TRANSITION_UNDEFINED`｜F-12 已有不同指纹 → 409｜F-13 作业不存在／路径越界 → 404｜F-14 生产只读 → 403｜F-15 必需集缺失 → 409｜F-16 同指纹重复 → 200 幂等且 `job.json` 不变｜F-17 前像写入失败 → 拒绝且状态不变

**正向对照**：`unconfirmed+required`＋进程已退＋四件齐全＋快照一致 ⇒ 200、`state=err`、`manual_check=none`、`verdict=released`。

## 10 验收判据

1. F-01～F-17 ＋ 正向对照全绿；
2. 适配面一致性用例绿；
3. 基线 `tests/test_web_deploy_ptrade.py` **零衰减**；P3 批次 42 + 6 例不受影响；
4. 解除后 `GET` 显示 `manual_check=none`、`state=err`，`resolution` 过 7 条判据；
5. 非法 `/resolution`（`{}`／缺字段／矛盾）判 `unresolved`。

## 11 回退

删除 `manual_resolve.py`、`resolve_cli.py`，回退 4 个修改文件的相应片段；回退点＝实施前 `backup-<ts>` 分支 ＋ 11 件 size/SHA 记录；数据侧不删任何证据（前像文件保留）。

## 12 知识反哺留痕（铁律 21/22 R1）

知识反哺：[无命中] `knowledge/**`（族＋domain：部署/解锁/人工检查/状态迁移）＋ `knowleage_base` 对应域 MOC，2026-12-07。

新增能力型；报告真相不算漂移，但不得引起既有行为回退。
