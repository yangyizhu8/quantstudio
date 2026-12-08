# U-1 / U-2 补证报告（老师第 37 轮裁定）

- 基线：`0fa45110` → 候选 `c4223a7b`
- 脚本：`scripts/r23_u1u2_proxy_evidence.py`（**20/20 PASS**）
- 环境：真实后端 8300（fixture，隔离根 `%TEMP%\qs-u2`）+ 真实 Vite dev 5173
- 取证：2026-12-09 00:30 ~ 00:50

---

## 0 前置：本轮发现并修复的真实回归

**现象**：U-1 经真实服务建单恒为 `err / DEPLOY_FAILED / exit_code=1`，
作业目录只有 `job.json`（子进程首次写 manifest 即被拒）；
而用**完全相同的 cmd + env** 手动跑 `ptrade_deploy_child` → `rc=0 / state=done`。

**根因**：`create()` 持久化的 `job.json` **缺 `attempt` 字段**。
我在 Q6/Q7 补证三中要求「权威记录缺 `attempt` 即拒写」
（`STATE_AUTHORITY_NO_IDENTITY`），而 `create()` 原先依赖内核
`job.get("attempt", 0)` 的默认值兜底——两者正好冲突。
198 例全绿是因为**夹具自己补了 attempt**，只有真实链路才暴露。

**同处修复**：`create()` 原本是 `spawn → 登记 pid → 持久化`，
正是 Q7 要消除的「记录缺失」窗口，已改为**先预留 → spawn → 补登 pid**。

| 项 | 修前 | 修后 |
|---|---|---|
| `job.json` 含 `attempt` | ✘ | ✔（显式 `0`） |
| 持久化时机 | spawn 之后 | **spawn 之前** |
| 经服务建单终态 | `err` | **`done`** |
| spawn 失败 | 未定义 | `err / SPAWN_FAILED`，不伪装 running |

---

## 1 R3：经代理真实建单 → 查询 → 取消

| 步骤 | 结果 |
|---|---|
| `POST /api/deploys/ptrade`（经 5173 代理） | **200**，`job_id=164e5e94e4034eff` |
| `GET /api/deploys/ptrade/{id}` | **200**，`state='done'` |
| `snapshot_sha256` | `23eea860a1ebc14d7c93151a5fc1b17e62c2adc1ff23c237b00ed39dfa1e0efc` |
| 取消（作业已 done） | **409 / CONFLICT**（**正确**：终态不可取消） |
| 取消后复查 | **200**，`state='done'`，`snapshot_sha256` 不变 |

---

## 2 R1：manifest / stages 与落盘清单对应

| 判据 | 读数 |
|---|---|
| 查询返回 `snapshot_sha256` | `23eea860…`（24 位前缀） |
| 落盘 `job.json` 的 SHA256 | `23eea860…` —— **完全相同** |
| 查询返回 artifacts 件数 | **5** |
| 落盘 manifest artifacts 件数 | **5** |
| 逐项对应 | **api=5 / disk=5 且名称集合相同** |

产物名：`deploy-report.json`、`report.md`、`runbook.md`、
`<name>_trade.py`、`<name>_trade.py.gen.json`。

⇒ 满足老师判据「经代理 GET 返回的子进程 manifest 或 stages，
且与落盘清单对应」；`snapshot_sha256` 确为服务端对 `job.json` 计算的哈希。

---

## 3 R2：直连与代理错误响应比较（含 trace_id 逐请求核对）

两个用例：`GET` 不存在作业、`POST` 不存在的来源文件。

| 比较项 | GET 用例 | POST 用例 |
|---|---|---|
| HTTP 状态码 | 直连 404 / 代理 **404** ✔ | 直连 404 / 代理 **404** ✔ |
| `error.code` | `NOT_FOUND` == `NOT_FOUND` ✔ | `PATH_NOT_FOUND` == `PATH_NOT_FOUND` ✔ |
| `error.message` | `任务不存在` 一致 ✔ | `来源文件不存在` 一致 ✔ |
| `error.detail` | 结构相同 ✔ | 结构相同 ✔ |
| `trace_id` 存在且格式合法 | 两侧均 16 位 hex ✔ | 两侧均 16 位 hex ✔ |
| `trace_id` 逐请求相异 | 直连 ≠ 代理 ✔ | 直连 ≠ 代理 ✔ |

**关于 trace_id 的判据说明**：`trace_id` 由 `quantstudio/web/core/errors.py:71`
以 `uuid.uuid4().hex[:16]` **每次请求新生成**，故直连与代理**必然不同**。
按老师「trace_id 逐请求核对」的口径，本报告断言三件事：
①两侧均存在；②格式合法（16 位小写 hex）；③同一轮两次请求互不相同
（证明确为每请求生成，而非跨请求复用）。若老师原意是要求「两侧相等」，
则该要求与实现冲突，请明示——我会改为在同一进程内连续两次请求核对。

---

## 4 收尾

- 8300（PID 61920）、5173（PID 58192）**已停**，端口均已释放
- 临时 bat / log 共 12 件已删
- 探针目录 `output/ptrade_export/_u1probe`、`Demo_account_Real_account/_u1probe` 已清

---

## 5 复现命令

```bash
# 1) 后端（隔离根）
set QS_WEB_EXPECT_ROOT=%TEMP%\qs-u2
set QUANTSTUDIO_DATA_ROOT=%TEMP%\qs-u2
python -m quantstudio.web --mode fixture --port 8300

# 2) 前端
cd webapp && node node_modules\vite\bin\vite.js --port 5173

# 3) 补证
python scripts/r23_u1u2_proxy_evidence.py     # 期望 20/20 PASS
```

⚠ **复跑前必须清空**：`%TEMP%\qs-u2\web_agent_ptrade_deploy\deploys\*`、
目标目录、源目录，并**重启后端**（内存 `_jobs` 保留 ACTIVE 记录会导致 409）。


---

# 附录 A · 第 39 轮补证：重启后同一作业的三条行为级判据

老师第 39 轮指定：Q7 的行为级判据须串在**同一重启后**的 PTrade 作业上——
①恢复后 `job.json` 保留 `intent=cancel` 且 `state=unconfirmed`、
`exit_confirmed=False`、`manual_check=required`；②对同一目标再建单 409；
③用该 `job_id` 解除 409，且基线原因记为 `PROCESS_ALIVE`。

脚本：`scripts/r23_u1_live_cancel_resolve.py`（**29/29 PASS**）

## A1 真实重启的实现（三处踩坑后改对）

| 问题 | 错误做法 | 正确做法 |
|---|---|---|
| 「重启」不彻底 | 复用同一 `app`/manager，内存态未丢 | `boot()` 每次**新建 app + 新 manager**，只靠磁盘恢复扫描 |
| 端口未真释放 | 等「请求失败」即认为已停 | 等**连接被拒**（`socket.connect` 抛 OSError）才算释放 |
| 就绪误判 | `urlopen` 对 401/403 抛 `HTTPError`，被 `except` 当未就绪 | `HTTPError` 401/403 也算**已就绪** |

## A2 实测读数（同一 `job_id = resolveblk01`）

| # | 判据 | 读数 |
|---|---|---|
| 0 | 重启前端口已真正释放 | `released=True` |
| 0 | 重启后服务可用 | `ready=True` |
| 1 | 重启后仍 `intent=cancel` + `unconfirmed` | `intent='cancel'`, `state='unconfirmed'` |
| 1 | `exit_confirmed=False` | `exit_confirmed=False` |
| 1 | `manual_check=required` | `manual_check='required'` |
| 2 | 同目标再建单 | **409 CONFLICT**「目标目录存在未终态部署任务」 |
| 3 | 该 `job_id` 解除 | **409 CONFLICT**「进程尚未确认退出，不得解除」 |
| 3 | 解除拒绝 `detail.reason` | **`PROCESS_ALIVE`**（`manual_resolve.py:356-357` 基线口径） |
| 4 | 两次被拒后 `intent` 仍 cancel | `intent='cancel'` |
| 4 | 两次被拒后仍受保护 | `unconfirmed` / `manual_check='required'` |

## A3 QMT 侧对应（`scripts/r23_q7_cross_process_lock.py` 23/23）

QMT 无「人工解除」入口（解除属 PTrade），故 QMT 侧补的是**相同产物建单被拒**：

- 独立种一条 `kind=qmt_convert` 作业：`state=unconfirmed`、`intent=cancel`、
  `manual_check=required`、`params.source_sha256`=策略文件 SHA
- 调用 `create_convert(绝对路径)` → **实测抛 CONFLICT**
  「相同策略存在未终态转换任务」
- 被拒后复核：`intent` 仍 `cancel`、`state` 仍 `unconfirmed`、`manual_check` 仍 `required`

踩坑记录：`ensure_source` 要求**绝对路径**（传策略名得 `PATH_OUTSIDE_ALLOWED`
「必须使用绝对路径」）；`create_convert` 的同产物冲突**只认 `kind=qmt_convert`**。

## A4 段位总览

| 段 | 内容 | 项数 |
|---|---|---|
| A | 运行中取消（真实进程 + `phase=started`） | 10 |
| B | 退出未确认 ⇒ 解除被拒 | 2 |
| C | 可信退出 ⇒ 解除成功 + 留痕 | 7 |
| 重启 | 端口真释放 + 服务可用 + 作业状态保持 | 3 |
| E | 未确认 + `cancel` ⇒ 建单/解除**实测**被拒（含 `PROCESS_ALIVE`） | 6 |
| D | 终态再取消 ⇒ 409 负向 | 1 |
| **合计** | | **29** |

## A5 归档缺陷（本轮另行发现，待裁定是否扩入写域）

`scripts/r23_archive_seq_reuse_repro.py` → **REPRODUCED —— 归档完全冻结**。
详见 `ARCHIVE-SEQ-REUSE-SHORT-PLAN.md`。本报告**不签认** U-3 中
「保留最近 5 版」子项。

## 6 知识反哺检索留痕（铁律 21/22 · R1）

知识反哺：[无命中] `knowledge/**` 未检索到「建单 identity 缺字段导致子进程守卫拒写」
／「trace_id 逐请求核对口径」相关条目，2026-12-09
