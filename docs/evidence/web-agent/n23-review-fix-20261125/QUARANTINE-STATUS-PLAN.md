# 隔离区 status 写入接口补齐 · 短方案（待独立审核）

- 轮次：R-2/R-3 并行缺陷修复 · 第四个已修未提交文件
- 日期：2026-12-08
- 依据：老师第 31 轮裁定（Q1-Q4）
- 状态：**待独立审核**（拒绝实施前先过②）
- 知识反哺：[无命中] `knowledge/**` 未检索到 quarantine status 写入相关条目；项目未建对应族，2026-12-08

## 1 问题（实测证据）

**Web 服务无法启动** —— 这是生产阻断，不是测试问题。

```
$ python -m quantstudio.web --mode fixture --port 8307
  File "quantstudio/web/app.py", line 27, in <module>
    from .api import quarantine as quarantine_api
  File "quantstudio/web/api/quarantine.py", line 15, in <module>
    from ..services.quarantine_write_svc import QuarantineWriteError
  File "quantstudio/web/services/quarantine_write_svc.py", line 11, in <module>
    from quantstudio.pipeline.quarantine import Quarantine, QuarantineStatusError
ImportError: cannot import name 'QuarantineStatusError'
```

`web/app.py` 在**模块加载时**就导入隔离区 API，故该缺陷挡住整个 HTTP 入口。

连带影响：

| 受影响项 | 现象 |
|---|---|
| Web 服务启动 | **完全无法启动** |
| `tests/test_web_deploy_ptrade_fix.py` 4 条 D5 | setup ERROR |
| P3 原 4 例（`test_web_deploy_ptrade.py`） | 收集期 ImportError |
| GUI 解除按钮实证 | 依赖 Web 服务，被阻塞 |

## 2 丢失机理（根因）

调用方**已提交**，被依赖的内核接口**未提交**：

| 项 | 状态 |
|---|---|
| 提交 `f15879d3` / 远端 `1fd9e1f`「P3 PTrade 部署六项缺陷修复与契约测试」 | 含 4 文件：`web/api/quarantine.py`、`web/services/quarantine_svc.py`、`web/services/quarantine_write_svc.py`、`webapp/src/pages/QuarantinePage.vue` |
| `quantstudio/pipeline/quarantine.py` 的 94 行 | **未被该提交带入** |
| 两侧 HEAD blob | 均为 `1fcf44b30ce4e4186ecf42ad304c7bb3eac269c1`（旧） |
| 主工作树 | 该文件 `M`，+94 行，mtime **2026-11-20 09:24** |

⇒ **提交时漏带被依赖文件**，已提交代码 import 不存在的符号。

## 3 补丁来源

| 项 | 值 |
|---|---|
| 导出命令 | `git -c core.quotepath=false diff -- quantstudio/pipeline/quarantine.py`（主工作树） |
| 大小 | 5,477 B |
| SHA-256 | `7ca7f277a52839dd707abfd692ae480ceffa631d9116861c47c75933e16062cc` |
| 基线 blob | `1fcf44b30ce4e4186ecf42ad304c7bb3eac269c1`（与老师核到的远端旧 blob 一致） |
| 主工作树原状 | **保留不动**（老师要求） |

## 4 新增内容（按老师第 32 轮审核收窄）

### 4.1 迁移表（收窄为最小集）

老师裁定：**现有材料不足以确认 `pending_repair → replayed` 或 `fixed → archived` 已获产品批准**。
故采用最小迁移表：

| 当前状态 | 允许的正常迁移 |
|---|---|
| `pending_repair` | `fixed`、`archived` |
| `fixed` | `replayed` |
| `replayed`、`archived` | 无（终态） |

```python
STATUS_TRANSITIONS = {
    "pending_repair": frozenset({"fixed", "archived"}),
    "fixed": frozenset({"replayed"}),
    "replayed": frozenset(),
    "archived": frozenset(),
}
ALLOWED_TARGET_STATUS = frozenset({"fixed", "replayed", "archived"})
```

- `archived → replayed/fixed` 在正常状态接口返回 **409**
- 历史 `dropped` 继续可查询（不纳入本迁移表）
- **既有 `mark_fixed()` / `mark_replayed()` 保留原行为**（不改、不走新表）

> 若本机 M1 验收锚确有 `pending_repair → replayed` 或 `fixed → archived` 的明文批准，按锚补审后再放开。

### 4.2 符号表

| 符号 | 契约 |
|---|---|
| `class QuarantineStatusError(RuntimeError)` | `(code, http_status, message)`；供 Web 层直接映射 HTTP 状态 |
| `rows_for_status(ids)` | 只读快照 `quarantine_id/status/fixed_at/replayed_at`（供写前备份） |
| `set_status(ids, status, *, expect_preimage=None)` | 受控转换；**前像比对**（见 4.3）；`BEGIN IMMEDIATE` 单事务 |
| `restore_status(records)` | 按已验证备份原样恢复；**整批校验后单事务更新**（见 4.4） |

### 4.3 前像比对（老师 Q2.2 追加，关键）

> 「`BEGIN IMMEDIATE` **只覆盖数据库事务**。为保证备份确实对应被更新的版本，
> 写服务应把已保存的前像传给内核，**内核在事务内重读比对**。若期间有其他写入，
> 返回 409，保留备份和失败审计。」

实现要点：

1. Web 写服务先 `rows_for_status(ids)` 取前像并**保存到备份文件**
2. 调 `set_status(ids, status, expect_preimage=备份记录)`
3. 内核在 `BEGIN IMMEDIATE` 内**重读**当前行，与 `expect_preimage` 逐条比对
   （`status`/`fixed_at`/`replayed_at` 三字段）
4. 不一致 ⇒ `QuarantineStatusError("PREIMAGE_MISMATCH", 409, ...)`
5. 备份文件与失败审计**保留**供排查

### 4.4 `restore_status` 整批校验（老师 Q2.3）

> 「整批先校验记录结构、ID 唯一性及对应行存在，再在单事务内更新，
> 原样保留 NULL；坏记录或缺失行应**整批拒绝**。」

不做调用栈断言、不改名。校验项：
1. 每条记录结构完整（含 `quarantine_id`）
2. `quarantine_id` **唯一**
3. 对应行**存在**
4. 原样保留 `NULL`（不擅自填充）

坏记录或缺失行 ⇒ 整批拒绝（`QuarantineStatusError`），库中数据无变化。

### 4.5 纯新增边界

**纯新增**：不改既有 `Quarantine` 任何方法、不改 DDL、不改 `archive_expired`、
不改 `mark_fixed`/`mark_replayed`。

## 5 纯增益审计（铁律 18 三型判定）

| 审计项 | 结论 |
|---|---|
| 是否影响其他功能 | **否**。纯新增符号；既有方法零改动；新增类不参与任何既有调用路径 |
| 是否影响回测性能 | **否**。不涉及回测引擎、数据管线、撮合 |
| 是否影响回测精度 | **否**。不触及任何计算口径 |

**分型：新增能力型**（报告真相不算漂移，无回退风险）。

## 6 写域（按老师第 32 轮批准的增量）

| 文件 | 改动 |
|---|---|
| `quantstudio/pipeline/quarantine.py` | +94 行（4 个符号），既有内容零改动 |
| **`quantstudio/web/services/quarantine_write_svc.py`** | **最小增量**：传递并核对前像；把回滚校验错误映射成既有结构化响应 |
| `tests/test_quarantine_status.py` | 新增验收用例 |

> 老师裁定：「批准将 `quarantine_write_svc.py` 列为**最小写域增量**，
> 限于传递并核对前像，以及把回滚校验错误映射成既有结构化响应。」

**不触碰**：`web/api/quarantine.py`、`web/services/quarantine_svc.py`、
任何 QMT/PTrade 部署代码、矩阵哈希文件。

## 7 共享核心文件纪律（铁律 10）

老师 Q2 明确：**是新增独立写域，适用铁律 03/10，无需矩阵哈希追认**。

| 动作 | 要求 |
|---|---|
| 定向回退锚 | 改前 `git status --porcelain` 核净；净树四步（定向 add → `stash create` → `stash store` → `reset`） |
| 暂存 | 精确文件 add，禁 `git add -A`/`.`；`STAGED_SCOPE_ALLOW` 声明 |
| 逐文件 diff 核对 | 提交前核对 `git diff --cached --name-only` 仅含写域内文件 |
| 补丁来源记录 | 方案 §3 已记 SHA 与导出命令 |
| 矩阵追认 | **不需要**（仅在改 PTrade/QMT wrapper 渲染内容时触发） |

## 8 回退

`git revert` 单提交。纯新增无数据副作用；若已在生产写过 status，`restore_status` 提供行级恢复。

## 9 验收（老师 Q3 口径）

### 9.1 修复前（两条独立读数，均已实测）

| 读数 | 值 |
|---|---|
| 三文件 | `99 collected = 95 passed + 4 setup errors` |
| P3 原四例文件 | 模块收集错误（ImportError） |
| 本批其他测试 | `145 passed + 4 setup errors` |

### 9.2 修复后目标

把 **SHA 已核验**的原件（`d675afcc...`）放入隔离验收区，四文件一起收集与执行：

| 期望 | 值 |
|---|---|
| 收集 | `25 + 32 + 42 + 4 = 103 collected` |
| 执行 | 全绿后写 **103 passed** |
| 口径 | **D5 四条始终计在 42 条中**（不得重复计数） |

### 9.3 新增用例（按老师第 32 轮修订）

| # | 判据 |
|---|---|
| Q1 | `set_status` 合法转换成功，`fixed_at`/`replayed_at` 正确落库 |
| Q2 | 非法状态 → `QuarantineStatusError(422)` |
| Q3 | 记录缺失 → `QuarantineStatusError(404)` |
| Q4 | 非法转换（`archived → fixed`）→ `QuarantineStatusError(409)` |
| Q5 | 空 ids → 422 |
| Q6a | **业务拒绝原子性**：「2 条合法 + 1 条非法转换」⇒ 全批无变化 |
| **Q6b** | **写入中途故障回滚**（老师追加）：确认第一条 UPDATE 已执行后注入后续 SQL 失败；用**另一连接**读回，逐条比对 `status`/`fixed_at`/`replayed_at` |
| **Q6c** | **前像不一致 → 409**（老师追加）：保存前像后由另一连接改动该行，再调 `set_status(expect_preimage=...)` ⇒ `PREIMAGE_MISMATCH`，备份与失败审计保留 |
| Q7 | `restore_status` 按备份原样恢复（含时间戳、含 NULL） |
| **Q7b** | **损坏备份整批拒绝**（老师追加）：含缺失行/重复 ID/结构不全 ⇒ 整批拒绝，库中数据无变化 |
| Q8 | `rows_for_status` 只读不改库 |
| Q9 | **Web 应用可正常启动**（`create_app` 成功） |
| **Q10** | **真实 HTTP 状态写入 + 回滚**（老师 Q2.3）：临时库上跑真实 HTTP，核对备份、审计、恢复结果 |

> Q4 补充：`archived → replayed`、`archived → fixed` 均须 409。

## 10 执行顺序（老师 Q4）

1. **独立审核本方案**
2. 实施 + 补齐接口
3. 临时库验证状态修改 / 错误映射 / 备份回滚
4. 确认**正常 Web 应用可启动**
5. 在干净集成基线复跑 D5、原四例、完整 103
6. 跑 PTrade、QMT 两条真实 Windows Web 部署，取证 done + 目标 SHA
7. 向主人报实际验收基线 + 精确提交清单（含第 6 个提交 SHA）
8. 主人确认后双仓推送，核对 HEAD 一致

## 11 待审

请②审核下列三点：

1. §4 的 `STATUS_TRANSITIONS` 是否与产品约定一致（尤其 `archived` 是否真的终态、是否允许 `archived → replayed`）
2. §9.3 Q6 事务原子性用例是否足以证明「一批失败全批不落库」
3. `restore_status` 不做转换校验是否可接受（老师已说明「仅 rollback 使用」，我按此实现，但请确认不需要加 usage guard）
