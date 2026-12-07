# P4 实施报告（Web 交付 verify-only 操作面）

> 节点：会话节点23｜Web页面功能开发会话
> 方案：`P4-IMPL-PLAN-v1.md`（v2，含 v1→v2 九条修订 M1–M9）
> 审查：审查席第 18 轮（R1–R5 ＋ 六条实施边界）
> 授权：主人 2026-12-07「批准」（D-1～D-5）

## 1 基线管理（三层，依 R1）

| 层 | 内容 | 实测 |
|---|---|---|
| **L1 原冻结锚** | `docs/evidence/web-agent/m2-p3-ptrade-20261122/p3-strictify/anchor/manifest-after.json` | 106 件；**保留原样未改**（28,641 B） |
| **L2 已验收后继基线** | `anchor/L2-BASELINE.json` | 106 = **100 一致 ＋ 6 变更 ＋ 0 缺失**；6 项**全部有归属，UNKNOWN＝0** |
| **L3 P4 实施前快照** | 本节 §2 的 13 件指纹（采样 2026-12-07 19:43:07） | 4 件修改前已记录；9 件新增前均为 ABSENT |

**6 项变更的归属**（不是未知漂移）：

| 文件 | 归属 |
|---|---|
| `quantstudio/web/jobs/ptrade_deploy_child.py` | P3-1 ＋ P3-3（`f15879d3`） |
| `quantstudio/web/services/ptrade_deploy_svc.py` | P3-1/2/3/5/6 ＋ 丙项 `resolve()`（`f15879d3`,`7773d9b8`） |
| `quantstudio/web/api/ptrade_deploy.py` | P3-5 ＋ 丙项路由（同上） |
| `webapp/src/api/client.ts` | P3-6 ＋ 丙项（同上） |
| `webapp/src/pages/DeployPage.vue` | P3-4 ＋ 丙项按钮（同上） |
| `quantstudio/gui/tabs/deploy_tab.py` | 丙项 PyQt 按钮（`7773d9b8`） |

**未重建锚**（依 R1 明令），未运行会回写历史报告的 `verify_consistency.py`／`verify_anchor_r3.py`。

## 2 L3 实施前指纹（采样 2026-12-07 19:43:07）

| 文件 | size | SHA-256 |
|---|---|---|
| `quantstudio/web/app.py` | 9,836 | `de97a54b9ce0bcc146de2a6ece95a24ac91d21af3db2a7a286f563630832d8bc` |
| `webapp/src/api/client.ts` | 16,037 | `26545797bdc5ce24d62249ca817bdff498e91508f8568a8df87bec2e0525f25b` |
| `webapp/src/router/index.ts` | 1,590 | `97fc98d0992b7a6026235696c9165c197c0233b90e257d8c077de75e8f57245f` |
| `webapp/src/layouts/AppLayout.vue` | 2,121 | `8501a4783be618266c35a40aa8a0a8609db1007c2e9bf424611b059ad660404e` |

新增 9 件实施前**全部 ABSENT**（实测 `已存在=0`）。

## 3 交付内容

### 3.1 后端

| 文件 | 作用 |
|---|---|
| `quantstudio/web/api/delivery.py` | 六条端点；结构校验先于服务调用；无 export／import |
| `quantstudio/web/services/delivery_svc.py` | 输入围栏、包定位、作业管理、`scrub_report`、取消语义 |
| `quantstudio/web/jobs/delivery_child.py` | 子进程，**只调 `verify_bundle`** |
| `quantstudio/web/app.py` | **仅注册**：`include_router` ＋ `DeliveryManager` 实例化 |

### 3.2 前端

| 文件 | 作用 |
|---|---|
| `webapp/src/pages/DeliveryPage.vue` | 状态／发起／作业／读数四区；无可信根时**禁用入口并说明**；**无导出按钮** |
| `webapp/src/pages/delivery/verdict.ts` | 判定纯函数；`cancelled` 先于通用失败 |
| `webapp/tests/delivery-verdict.test.ts` | 10 例（含失败夹具） |
| `webapp/tools/verify_delivery_page.py` | Playwright 隔离页面验收（两个场景） |
| `webapp/src/api/client.ts` | 五个只读方法 |
| `webapp/src/router/index.ts`、`AppLayout.vue` | `/delivery` 路由与导航 |

### 3.3 测试

`tests/test_web_delivery.py` —— **25 例**。

## 4 六条实施边界 → 实测证据

| # | 边界 | 证据 |
|---|---|---|
| B1 | 输入不变性 | `test_no_write_outside_job_namespace`：作业前后交付包递归 SHA 快照**逐项一致** |
| B2 | DB 只读 | 子进程只调 `verify_bundle`（内核库连接一律 `read_only=True`／`mode=ro&immutable=1`）；作业不写 `.db` |
| B3 | 运行时写入白名单 | `test_jobs_never_written_into_package_dir`：包内不出现 `job.json`／`report.json`／`child.log`／`locks`；写入面限于 `jobs_dir/delivery_verify/<id>/` |
| B4 | 取消语义 | `test_cancel_records_exit_confirmation`（无进程⇒`exit_confirmed=true`）＋ `test_cancel_does_not_lie_when_kill_ineffective`（kill 无效⇒**`false`，不谎报停止**） |
| B5 | 生产只读兼容 | 六条端点无写交付物能力；`production_readonly` 下仅获作业目录写入 |
| B6 | 证据写域 | 本报告与 `anchor/` 为新建；未覆盖任何历史审计与验收报告 |

## 5 验收读数

| 载体 | 结果 |
|---|---|
| `tests/test_web_delivery.py` | **25 passed** |
| 全量 Python 回归（4 文件） | **103 passed**（25 新 ＋ 78 既有，**零衰减**） |
| `node --test`（verdict 10 ＋ deploy-follow 6） | **pass 16 / fail 0** |
| `tsc --noEmit`（verdict.ts） | **exit 0** |
| 隔离构建 `vite build --outDir …/dist-p4` | **exit 0**，164.07 kB |
| 页面级验收（Playwright，9528） | **PASS / exit 0** |
| 线上 `webapp/dist` | **未被替换**（mtime 仍 2026-12-07 17:12:26） |

## 6 页面级验收覆盖（隔离，假 API）

| 场景 | 断言 |
|---|---|
| S1 正常可用 | `verify-available` 显示「是」；不显示未配置提示；填入路径＋点「开始校验」后出现作业；`job-id` 与夹具一致；**接收后 `tone=idle`（不得提前显示成功）**；刷新后出现读数表且 `db.tables=3`；**刷新得终态后 `tone=ok`**；无字面 `undefined`；敏感字段 `SHOULD-NOT-APPEAR` 未渲染 |
| S2 可信根未配置 | 显示 `roots-hint` 提示；**校验按钮 disabled**；**输入框 disabled** |
| 全局 | 无未配置的 `/api/*` 请求（未配置即 abort 并报告，**未回落真实后端**）；无控制台错误；无未捕获页面异常 |

**证据强度**：只证明前端在约定响应下的渲染与请求编排；**不证明**真实后端连通、真实交付包校验结果。

## 7 未覆盖（如实）

| # | 缺口 | 原因 |
|---|---|---|
| 1 | ~~真实后端下的 `verify_bundle` 端到端~~ | **已补**：2026-12-07 用真实 `export` 包（80.37 GB）实测，Web 端 `done/exit 0` |
| 2 | `node:test` 文件的完整静态类型检查 | 缺 `@types/node`，**按 D-4 不新增依赖**；已由 Node 实际执行提供运行证据，**不声称 tsc 已检查该文件** |
| 3 | `delivery_verify_roots` 的正式配置入口 | 当前仅环境变量 `QS_DELIVERY_VERIFY_ROOTS`；若需配置项须改 `config.py`（**条件性写域，未报批未动**） |
| 4 | ~~三端 parity 通过路径未测~~ | **已补**：失败路径＋通过路径均 PASS；深层读数（71 表/状态计数/attention/table_set/warnings 逐字）亦一致，详见 `PARITY-REPORT.md` §4.5 |

## 7.1 三端 parity 实测（2026-12-07 20:27–20:35）

详见 `PARITY-REPORT.md`。摘要：

| 项 | 结果 |
|---|---|
| 端 | CLI／GUI-worker／Web（真实 HTTP ＋ 真实内核） |
| 语义字段 5 项 | **全部一致** |
| 集合字段 2 项 | **全部一致** |
| 交付对象身份路径 | **一致**（Web 仅脱敏用户名前缀，身份保留） |
| 总判定 | **`PARITY_RESULT: PASS` / exit 0** |
| 覆盖深度 | 两个不同失败深度的包各跑一轮，**均 PASS** |

**本轮实测发现并修复的真实缺陷**：`app.py` 的 `app.include_router(delivery_api.router)` **漏写**
（首次 edit 缺 4 空格函数内缩进被覆盖）⇒ 真实 HTTP 打端点返回 404/405，而**服务层 25 例测试全绿**。
已修复并实测 `/api/deliveries/info` 返回 200、`verify_available=true`。

> 教训与 P3 同族：**服务层测试通过 ≠ 端到端可打**。

**仍缺**：通过路径（`ok=true`）的三端一致——无真实完整交付包。

## 8 回退

删除 4 个新增源文件 ＋ 回退 4 个修改文件片段；`app.py` 注册可单行回退；前端三处独立回退；作业只需删 `jobs_dir/delivery_verify/`，**不触碰交付包与库**。

## 9 知识反哺（铁律 21/22 R4）

本轮沉淀：N/A（理由：本轮为 Web 只读面新增，未产生可复用缺陷条目；内核契约未变）
