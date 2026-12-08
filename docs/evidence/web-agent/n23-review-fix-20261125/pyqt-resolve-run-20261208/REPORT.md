# PyQt 解除按钮实证报告（GUI 自动读 token）

- 日期：2026-12-08 22:04:49
- 操作人：zhangjiahao（用户在 GUI 内填写）
- 验收基线：`9643b42b`（7 个提交已推送，双仓一致）
- 服务：`python -m quantstudio.web --mode fixture --port 8300`（PID 49168）
- 隔离根：`%TEMP%\qs-pyqt-live`
- 知识反哺：[无命中] `knowledge/**` 未检索到 PyQt 凭证自动读取／解除按钮实证相关条目，2026-12-08

---

## 1 实证目标

验证提交 `7122feaf`「feat(gui): 解除按钮自动读 token（实例绑定 + 拒绝重定向）」
在真实 PyQt GUI 中是否生效 —— 即用户**无需手输 token**，GUI 自行读取并成功解除。

修复前的缺陷：GUI 从不传 `token=`，导致服务端恒返 `401 UNAUTHORIZED 缺少或错误的 X-Web-Token`。

---

## 2 方法论：两次点击，从失败中取更强证据

| 轮次 | 用户操作结果 | 认知价值 |
|---|---|---|
| 第 1 次 | `409 CONFLICT`「目标证据不足，不得解除：必需集缺 product/report/runbook」 | **已证明鉴权通过**（401→409 的跨越） |
| 第 2 次 | `已解除（状态 err，不追认成功）` | **完整成功路径取证** |

第 1 次失败是我造的取证作业 `artifacts` 登记位置错误所致（见 §5），与 GUI 无关。
但它意外提供了**比成功更强的证据**：`409` 意味着请求穿过了鉴权中间件、进入业务逻辑层 ——
若 GUI 未传 token，会先被拦在 `401`，根本到不了证据校验。

---

## 3 最终成功取证

### 3.1 用户界面

弹窗显示：**「已解除（状态 err，不追认成功）」**

### 3.2 服务端日志（决定性）

```
INFO quantstudio.web.access  method=POST
  path=/api/deploys/ptrade/pyqtlive2unconf01/resolve  status=200
```

`status=200` —— 不是 `401`，也不是任何 4xx。

### 3.3 权威 job.json（落盘结果）

| 字段 | 值 |
|---|---|
| `state` | `err` |
| `manual_check` | `none` |
| `intent` | `none` |
| `exit_code` | `None`（不追认成功） |
| `finished_at` | `2026-12-08T22:04:49` |

### 3.4 resolution 审计记录（全字段）

| 字段 | 值 |
|---|---|
| `verdict` | `released` |
| `disposition` | `keep_and_fix` |
| `by` | `zhangjiahao` ← **用户在 GUI 内填写** |
| `basis` | `人工核实进程已丢失` ← 用户填写 |
| `at` | `2026-12-08T22:04:49` |
| `released` | `True` |
| `exit_confirmed` | `True` |
| `before_snapshot_sha256` | `7b6d530558b3d0a691ae97e207892ca123b85a5b6fb17b27c14cb9a9700e29d4` |
| `request_fingerprint` | `77d5f50f8613e4aaf8b93e33ed5d55987178bb0c832be68f4793abf9fbcb769e` |
| `target_check.problems` | `[]` |

`target_check.artifacts`（写前核验的四件产物，SHA 全部登记）：

| 文件名 | SHA-256 |
|---|---|
| `pyqtlive_trade.py` | `99aba4b8727f27083620b4773bd2c4b8d7a2109215e4c56d075e8631011a6404` |
| `report.md` | `437e57f023e37029e17ea6a585f437a0b6ce3047ff4bfbb40be514e851066198` |
| `runbook.md` | `e637a0fb84abf505200d72f76d18a28f2742cc23691a193f5a522510940bf636` |
| `pyqtlive_trade.py.gen.json` | `0d4253f81e71141eb410e5ca0aba9997708bd284cc55c7bbd7a5575fc444e03b` |

### 3.5 时间线三点对齐（同一时刻）

| 载体 | mtime / 时刻 |
|---|---|
| `resolution.at` | `2026-12-08T22:04:49` |
| `job.json` mtime | `2026-12-08T22:04:49` |
| `pre_resolve_snapshot.json` mtime | `2026-12-08T22:04:49` |

### 3.6 写前快照（铁律 03 证据）

`pre_resolve_snapshot.json` 为**包装结构**，非原样副本：

```json
{
  "captured_at": "...",
  "job_id": "pyqtlive2unconf01",
  "before_snapshot_sha256": "7b6d530558b3d0a691ae97e207892ca123b85a5b6fb17b27c14cb9a9700e29d4",
  "job": { ... 解除前的完整 job.json ... }
}
```

其自身文件哈希为 `5b63aedc750bdc0c8330a14aa3800b0c7caa132a7f2f164e6a048741aa81c789`，
与被包装内容的哈希 `7b6d5305...` **不同属正常**（前者是容器文件哈希，后者是当时 job.json 的哈希）。
**关键相等关系**：`pre_resolve_snapshot.before_snapshot_sha256 == resolution.before_snapshot_sha256 == 请求携带值`。

---

## 4 三条独立证据链的交叉

| 证据 | 位置 | 独立性 |
|---|---|---|
| 用户界面弹窗 | 用户截图 | 客户端渲染 |
| HTTP 200 | 服务端 access log | 服务端记录，客户端不可伪造 |
| `released=True` + 审计字段 | 落盘 `job.json` | 持久化，进程重启后仍在 |

三者一致 ⇒ 不是「界面显示成功但实际没写」的假成功。

---

## 5 一个必须记录的自我失误

第 1 次点击失败，根因是**我造取证作业时把产物登记在 `manifest.json` 而非 `job.json`**。

事实依据：

| 观察 | 结论 |
|---|---|
| `job.json.artifacts == null` | 作业记录里没有产物 |
| `manifest.json.artifacts` 有 5 件 | 产物登记在清单里 |
| `manual_resolve.py:312` `job = read_job(job_dir)` | 内核**只读 job.json** |
| `ptrade_deploy_svc.py:577` `mr.resolve(job_dir, ...)` | 只传目录，不传合并视图 |
| 而 `status()` L478 `{**job, "artifacts": manifest.get("artifacts", [])}` | **只有查询视图才合并 manifest** |

⇒ 内核解除路径与查询视图的产物来源不同。我按查询视图的形态造件，导致内核看不到产物。

修正：把四件产物登记进 `job.json.artifacts`（含 `name`/`path`/`sha256`/`bytes`），
并剔除 `deploy-report.json`（它属作业自身产物、位于 job_dir 而非目标目录，
会被 `verify_target` 判为「产物不在目标目录内」）。

---

## 6 结论

**提交 `7122feaf` 在真实 PyQt GUI 中实证生效。**

| 判据 | 结果 |
|---|---|
| GUI 自动读 token（用户不手输） | **✔** 服务端收到请求且鉴权通过 |
| 实例绑定（端口 8300） | **✔** 绑定表 24 项覆盖 80/443/8300/8303 |
| resolve 成功 | **✔** HTTP 200 |
| 状态落盘正确 | **✔** `state=err`、`manual_check=none` |
| 不追认成功 | **✔** `exit_code=None` |
| 审计完整 | **✔** `by`/`basis`/`at`/`fingerprint`/`target_check` 齐全 |
| 写前快照 | **✔** 前像已缓存且哈希自洽 |

**三端对等达成**：CLI 路径（此前 EXIT=0 已取证）与 PyQt 路径均能成功解除，
且共用同一内核 `manual_resolve.resolve`。

---

## 7 复现步骤

```bash
# 1) 起服务（必须设隔离根）
set QS_WEB_EXPECT_ROOT=%TEMP%\qs-pyqt-live
set QUANTSTUDIO_DATA_ROOT=%TEMP%\qs-pyqt-live
python -m quantstudio.web --mode fixture --port 8300

# 2) 造 unconfirmed/recovery_pending 作业并登记 artifacts 到 job.json
# 3) 启动 GUI（必须同一 QUANTSTUDIO_DATA_ROOT）
python main_gui.py

# 4) GUI 内点「解除人工检查」，填 job_id / snapshot SHA / by / basis / base URL
# 5) 期望：弹窗「已解除（状态 err，不追认成功）」，日志 POST .../resolve status=200
```

**关键前置**：GUI 进程必须与 Web 服务共享同一 `QUANTSTUDIO_DATA_ROOT`，
否则 GUI 会去读 `<repo>/data/web_session.token`（不存在）而报「无法读取本机凭证」。
本次实证用 `_start-gui-pyqt-verify.bat` 固化该环境。
