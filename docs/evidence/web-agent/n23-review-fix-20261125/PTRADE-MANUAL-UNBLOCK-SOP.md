# PTrade 人工检查解除 SOP

> 依据：`P3-FIX-PLAN-v7.md` §7.4（六环节）与 §14.5（丙：解除入口独立立项）
> 适用：PTrade 部署作业进入 `unconfirmed`（人工检查要求）后的处置
> 版本：v1（2026-12-07）
> **2026-12-07 更新（v2 语义）**：解除入口**已实现**（丙项，见 `PTRADE-MANUAL-UNBLOCK-RESOLVE-DESIGN-v1.md` v2）。
> 三端入口：Web API `POST /api/deploys/ptrade/{id}/resolve`、CLI `python -m quantstudio.ptrade_deploy.resolve_cli`、PyQt「解除人工检查」按钮、Web 页面「解除人工检查」按钮。
> **四个面都经 Web API 写**（CLI/PyQt 是 HTTP 客户端），故 **Web 服务未运行时不可解除**——有意接受的限制，不得用离线脚本绕过。
> 本 SOP 的六环节判据仍是解除前的**人工核对清单**；系统只做结构校验与证据核验，不替人判断。

## 0 一句话原则

**只要 `required` 未经授权解除，即使成功证据齐全，作业也不得自动进入 `done`。**
解除是**人工动作**，不是时间到了自动发生的。

## 1 六环节（缺一不得解除）

### ① 确认身份与归属

- 用作业记录里的 `pid` ＋ `create_time`（容差 1s）＋ cmdline 特征核对该进程**是否为本作业**。
- 三者不一致 ⇒ 判 `mismatch`，**一律不得解除**（本作业可能早已退出，当前 PID 已被复用）。
- 禁止仅凭 `pid` 存在就认定「作业仍在运行」。

### ② 确认进程是否已退出

- **退出证明**只能来自持久记录：`exit_confirmed`／`exit_code`；
- 「身份相符但无法确认退出」⇒ 视为**未退出**，保持占用；
- 已知实现：取消/超时会先 `terminate`，无效则升级 `kill`；两者都无效时 `exit_code=null`，**不得声称已终止**。

### ③ 核对目标处置

- 检查目标目录的实际状态：必要产物（product／report／runbook／GEN）是否齐全、SHA 是否与清单一致、是否有旧件备份、版本归档数是否正确；
- 完整性失败码：`ARTIFACT_INTEGRITY_FAILED`（含必需产物登记不足、已登记产物内容变化/消失）。

### ④ 判定：重建（rebuilt）还是释放（released）

| 判定 | 含义 | 对 `required` 的影响 |
|---|---|---|
| `rebuilt` | 目标已被可信重建（内容与预期一致） | **不清除** `required`；仅把「目标是否已恢复」记为已处置 |
| `released` | 确认无残留写入风险，可释放占用 | **才清除** `required` |

**禁止**把 `rebuilt` 当作 `released` 使用——两者语义不同，混用等于绕过人工检查。

### ⑤ 同锁内交接（先建保护，再撤限制）

- 若处置产生「新的目标级保护」，必须**先**在同一把锁内建立目标级保护，**再**撤销全局限制；
- 顺序颠倒会留下无保护的窗口，出现两个写者；
- 启动时的恢复索引必须调用**同一个**判定谓词，**不得另写简化版**（否则两处判据漂移）。

### ⑥ 留痕与复核

解除记录至少包含：`by`（执行人）、`at`（时间）、`basis`（依据）、`before_snapshot_sha256`（前置快照）；
结构不合法（`{}`／缺字段／类型错／内容矛盾）一律视为**未处置**，`required` 保持不变。

## 2 处置流程（在解除入口实现前的可行做法）

1. **不要**手工改 `job.json` 把 `manual_check` 改成 `none` —— 缺结构校验，会被判为未处置；
2. 按 ①→②→③ 收集证据（PID 身份、退出证明、目标状态）；
3. 若确认目标已可信重建 ⇒ 记录为 `rebuilt` 意图，**继续保留** `required`；
4. 若确认无残留风险且需要恢复建单 ⇒ 记录 `released` 意图并附 ⑥ 的完整字段；
5. 解除后**重新核验**：`GET /api/deploys/ptrade/{id}` 的 `manual_check` 应为 `none`，且 `state` 不再被 `required` 压制。

## 3 维护窗与隔离演练

### 3.1 维护窗要求

- 解除操作涉及目标目录与互斥键，必须在**维护窗**内进行：先声明占用（时段＋操作类型＋预期恢复时点），再动手；
- 窗口内不得同时跑其他部署/采集任务；若采集 daemon 以 `--mode forever` 常驻持锁，必须先确认其**实际释放时刻**，不能用「避开某轮」推定安全。

### 3.2 隔离演练（**必做，不得在生产上首练**）

1. 在临时目录构造作业目录（`job.json` ＋ `manifest.json` ＋ `phase.json` ＋ 假产物），**不得指向真实 `Demo_account_Real_account`**；
2. 演练三态：`required` 未解除 → 不得 `done`；`rebuilt` → 仍 `required`；`released` → 方清 `required`；
3. 演练「阶段未知」：删掉 `phase.json`，确认判定为 `unconfirmed`＋`required`（fail-closed），而不是「安全终止」；
4. 演练「进程身份不符」：用 `create_time` 错开的活进程，确认**不自动终止**且保持 `required`；
5. 演练完成后清理临时目录，并核对真实目标目录**未被触碰**。

## 4 红线

1. 不得在未确认进程退出前解除占用；
2. 不得以 `rebuilt` 冒充 `released`；
3. 不得手工伪造 `exit_confirmed`／`resolution` 字段；
4. 不得在无维护窗声明的状态下操作目标目录；
5. 不得把隔离演练结论表述为「生产已验证」。

## 5 当前状态与待办

| 项 | 状态 |
|---|---|
| `unconfirmed` 的**产生**（取消/超时/完整性失败） | 已实现并验收（D2 组 13 例） |
| `required` **压制成功展示** | 已实现（`manual_check=required` ⇒ 不显示成功） |
| **解除入口** | **已实现**（丙项；领域服务 `quantstudio/ptrade_deploy/manual_resolve.py`；32 例契约测试全绿） |
| 本 SOP | v2（随解除入口实现同步更新） |

**解除入口的边界（不得越界使用）**

1. 本版只受理 `disposition="keep_and_fix"`（保留并修复当前交付）；
2. 只受理 `state ∈ {unconfirmed, recovery_pending}` ＋ `manual_check=required`；
3. `cancelled`／`timeout` ＋ `required` ⇒ **明确不支持**，返回 409 `TRANSITION_UNDEFINED`；
4. 解除**不追认成功**：结果 `state=err`，原 `error` 保留；
5. 前像 `pre_resolve_snapshot.json` 真实落盘，先存后提交；存失败即拒绝；
6. 同指纹重复提交幂等返回，**不重写**审计；不同指纹 409。
