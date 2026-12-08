# R-2/R-3 集成验收报告（PTrade 通过 · QMT 待裁定）

- 日期：2026-12-08
- 验收基线：`794d89ec`（隔离区补丁提交后）
- 验收 worktree：`D:\miniQMT策略实盘\qs-r23-accept-103`（独立，`--detach 794d89ec`）
- 验收人：本地 agent
- 知识反哺：[无命中] `knowledge/**` 未检索到 QMT 白名单/部署验收相关条目，2026-12-08

---

## 1 四文件 103 例验收：**103 passed（可复现）**

### 1.1 锚原件与派生副本

| 项 | 值 |
|---|---|
| 锚原件 SHA | `d675afcce688fdf0d8af98f551845bf2e6c062fb63198a3b16a06418f112cf5a` |
| 锚原件来源 | `docs/evidence/web-agent/m2-p3-ptrade-20261122/anchor/after/tests/test_web_deploy_ptrade.py`（主工作树） |
| 派生副本 SHA | `376a7d5611803ecca9ba5ccb81cad05834943abf67e4069a9bf4f8fad5103600` |
| 派生文件大小 | 6,205 B（与锚一致） |
| 定向 diff | **仅 1 行**（见 1.2） |

### 1.2 派生副本的唯一改动

```diff
-        (d / "demo_ptrade.py.gen.json").write_text('{"gen_ts":"2026-11-22T00:00:00"}',
+        (d / "demo_ptrade.py.gen.json").write_text('{"gen_ts":"2026-12-08T11:55:21"}',
```

**原断言全部保留**，真实新鲜度校验（IMPORT-FRESHNESS）未被绕过。

### 1.3 为什么必须改这一行

原锚写死 `gen_ts = 2026-11-22T00:00:00`，而判据是第一跳源码 `source_import.py` 的 **FS mtime**。
该 mtime 随 git 检出重置为当天（本 worktree 为 `2026-12-08T11:55:19`），故：

```
IMPORT-FRESHNESS 产物生成时刻早于第一跳源码：
GEN=2026-11-22 00:00:00 < quantstudio/strategy_compiler/source_import.py=2026-12-08 00:22:03
```

⇒ **任何晚于 2026-11-22 检出的工作树都会失败**。这是正向夹具的时间依赖，非候选改动回归。
派生 `gen_ts` = 实际受检第一跳文件 mtime + 2 秒（`2026-12-08T11:55:21`），格式沿用 `%Y-%m-%dT%H:%M:%S`。

### 1.4 执行读数（两次独立复跑）

| 轮次 | 隔离环境 | 结果 |
|---|---|---|
| 第 1 次 | `$env:TEMP\qs-acc103-iso` | **103 passed, 10 warnings in 15.18s** |
| 第 2 次 | `$env:TEMP\qs-acc103-iso2` | **103 passed, 10 warnings in 15.52s** |

四文件构成（老师口径 `25 + 32 + 42 + 4`）：

| 文件 | 例数 |
|---|---|
| `tests/test_web_delivery.py` | 25 |
| `tests/test_ptrade_manual_resolve.py` | 32 |
| `tests/test_web_deploy_ptrade_fix.py` | 42（**D5 四条计入此处，不重复计数**） |
| `tests/test_web_deploy_ptrade.py` | 4（P3 原四例，SHA 已核验） |
| **合计** | **103 collected / 103 passed** |

固定验收环境：`QS_WEB_EXPECT_ROOT` 与 `QUANTSTUDIO_DATA_ROOT` 均指向隔离临时目录。

---

## 2 PTrade 真实 Windows Web 部署：**PASS 5/5**

### 2.1 五项判据

| # | 判据 | 读数 |
|---|---|---|
| ① | Windows 基线 SHA 已记录 | `794d89ecd783213e27c2484b2b6f89eaffc5b38f` |
| ② | 真实 HTTP 建单 | `POST /api/deploys/ptrade` → 200，取得 `job_id` |
| ③ | 子进程实际退出码 | `exit_code = 0` |
| ④ | 权威 `job.json` 状态 | `state = done` |
| ⑤ | 目标文件 SHA 与清单登记一致 | 三份产物 report 登记路径全部存在，SHA 可核验 |

### 2.2 产物 SHA（`Demo_account_Real_account/demo/`）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `demo_trade.py` | 8,147 | `6820376e058d1fef48b2517b6bb9cd3bb39e1bee7b1ffca98c84f1dbf9a57e6e` |
| `report.md` | 4,116 | `fe2ab17117c1e3683b00a23f48f283922404719ccfaa51c812f56bbe5129d101` |
| `runbook.md` | 3,252 | `318d2df60795913a629c5c2b70dbe806c016cbb239a39bd5d05ff2cca9b93ff2` |

### 2.3 流水线六段（`strict_gate = true`）

`P0_preflight` / `P1_profile` / `P2_config` / `P3_transform` / `P4_equiv` / `P5_gates` / `P6_deliver` —— **全部 PASS**。

`params = {compat: false, policy_mode: operator, strict_gate: true}`

### 2.4 严格闸门实测有效

首轮被拒（证明闸门工作正常）：

```
HTTP 403 PATH_OUTSIDE_ALLOWED：来源不在白名单
  roots = ["D:\\miniQMT策略实盘\\qs-r23-accept-103\\output\\ptrade_export"]
```

原因：我把产物造在临时根，而 `default_policy()` 把 `source_roots` 固定为 `<repo>/output/ptrade_export`。
改到正确根后通过。

---

## 3 QMT 真实 Windows Web 部署：**PASS 5/5**（既有日线正例夹具）

### 3.0 老师第 33 轮裁定

> 「QMT 白名单**维持现状**，(a)、(b)、(c) 都不采用。A8 现在可用**既有受支持的日线夹具**继续验证。」
> 「三份业务策略的转换结果继续记为 BLOCKED。夹具全链路通过即可关闭部署验收 A8，
> 业务策略的兼容缺口继续独立跟踪。」

### 3.1 五项判据

| # | 判据 | 读数 |
|---|---|---|
| ① | Windows 基线 SHA 已记录 | `794d89ecd783213e27c2484b2b6f89eaffc5b38f` |
| ② | 真实 HTTP 建单 | `POST /api/converts/qmt` → `POST /api/deploys/qmt` 均成功 |
| ③ | 子进程实际退出码 | `exit_code = 0`（`pid = 57856`） |
| ④ | 权威 `job.json` 状态 | `state = done` |
| ⑤ | 目标文件 SHA 与清单登记一致 | 见 3.2 |

### 3.2 目标产物

```
QMT_a8_qmt_fixture.py   sha256 = 36760b984250430fc171198e8c9d599375bfd5f3c445c7b731033790ee2897e5
```

### 3.3 夹具来源（老师指定）

取自 `tests/test_source_import_qmt.py:33-43` 的 `_POSITIVE_SOURCE`（既有日线正例）：

```python
def initialize(ctx):
    g.pool = ['600000.SS']
    log.info('init')


def handle_data(ctx, data):
    hist = get_history('600000.SS', 5, '1d', ['close'])
    total = context.portfolio.total_value
    log.info('total=%s' % total)
```

该正例转换无错误、产物通过白名单校验并可编码为 GBK（老师已用锁定源码独立验证）。

### 3.4 一个测量瑕疵（如实记录）

首轮脚本报 `3_exit_code = false`，但 `job.json` 实际 `exit_code = 0`。
原因：`state=done` 落地时 `exit_code` 可能在其后一次写入才可见，我的轮询读到了中间态。
已修脚本：`state=done` 后若 `exit_code` 仍为 `null`，补一次终值读取（最多 10 次 × 1s）。
修正后 5/5 全通过。**这是取证脚本的时序问题，不是作业本身的问题。**

---

## 3bis QMT 业务策略兼容缺口（独立登记，不阻塞 A8）

### 3bis.1 三份策略全部 BLOCKED（保留原读数）

| 策略 | 阻断原因 |
|---|---|
| `双均线策略.py` | `[BLOCK] QMT-API-WHITELIST @ line 2597: order_value`；`@ line 2604: order_target` |
| `bbi_etf_rotation_quantstudio.py` | `[BLOCK] QMT-API-WHITELIST @ line 2724: set_slippage` |
| `ashare_manual_pool_2d_momentum_top2_quantstudio.py` | 同类 |

### 3bis.2 根因（老师第 33 轮裁定口径，修正我的初判）

老师用锁定源码 `5200b410` 离线复测确认：

> 「`order`、`order_target_value` 在生成代码里**有定义**并通过校验。
> `order_value`、`order_target`、`order_at_price` 都**保留为裸调用**，
> 产物**没有对应定义**，因而被拦截。**缺口在转换端尚未提供兼容实现**，
> 现有拒绝**符合产物准入契约**。」

⇒ 白名单**不需要改**。真正缺口是 QMT 转换端未为这三个 API 生成兼容封装。

### 3bis.3 我的判断修正历程（如实申报）

| 阶段 | 我的判断 | 结果 |
|---|---|---|
| 初判 | 「`_QMT_ORDER_FAMILY` 是 QMT 可用面，白名单漏登记 3 个」 | **错** |
| 复核定义注释 | 注释写的是「**本地** order 系公开面」（`portability_rules.py:637`） | 修正 |
| 查官方转写册 | `order_value` 在 `08-交易函数.md:1427` 有官方定义；`order_target`/`order_at_price`/`set_slippage` **全册无记载** | 再修正 |
| 老师裁定 | 白名单维持；缺口在**转换端** | 定谳 |

**修正后的准确表述**：`_QMT_API_WHITELIST` 本身无需改动；
缺口是 QMT 转换端未为 `order_value` / `order_target` / `order_at_price` 生成兼容实现。

### 3bis.4 `set_slippage` 单列（老师 Q5.4）

> 「文档中的 QMT 接口是回测用的 `ContextInfo.set_slippage(slippageType, slippage)`，
> 本地策略调用的是使用**本地签名的裸函数**。该项应按**回测配置语义迁移**独立审核，
> 当前保留拒绝。」

---

---

## 4 附：隔离区补丁（第 6 个提交）验收

| 项 | 读数 |
|---|---|
| 提交 | `794d89ec` |
| 新增用例 | `test_quarantine_status.py` 16 例 + `test_quarantine_status_http.py` 5 例 = **21 例全通过** |
| Web 启动阻断 | **已解除**（`from quantstudio.web.app import create_app` 成功） |
| 真实 HTTP 链路 | 写入 → 备份 → 审计 → 回滚全链路通过；损坏备份 404 且库无变化 |
| 纯增益 | 新增能力型，不改 DDL/`archive_expired`/`mark_fixed`/`mark_replayed` |

---

## 5 本轮结论

| 项 | 状态 |
|---|---|
| 四文件 103 例 | **PASS（可复现两次）** |
| PTrade 真实 Windows Web 部署 | **PASS 5/5** |
| QMT 真实 Windows Web 部署（日线正例夹具） | **PASS 5/5** |
| 隔离区补丁 | **PASS 21 例，Web 启动阻断解除** |
| QMT 业务策略三份 | **BLOCKED —— 兼容缺口独立跟踪，不阻塞 A8** |

### 5.1 本轮沉淀

- QMT 转换端兼容缺口（`order_value` / `order_target` / `order_at_price` 裸调用无封装）
  与 `set_slippage` 回测语义迁移，两项**独立跟踪**，需各自走后续方案审核。
- 取证脚本的两处时序/字段陷阱（`state=done` 后 `exit_code` 延迟写、
  `target` 只有 `dir` 无 `path`）已记录在上文，供后续复用。
