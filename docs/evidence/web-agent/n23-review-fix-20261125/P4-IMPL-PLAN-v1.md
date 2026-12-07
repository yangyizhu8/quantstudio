# P4 实施方案 v2（Web 交付 verify-only 操作面）

> 节点：会话节点23｜Web页面功能开发会话
> 前置方案：`P4-PREFLIGHT-v5.md`（54,441 B，SHA-256 `c151ff90…`）——本方案不改写它
> 审查：审查席第 18 轮（P4 五项 R1–R5 ＋ 六条实施边界）
> 状态：**方案稿 v2，候主人批写域**。未获批准不落码。
> 铁律：六步流水线

## 0 v1 → v2 修订记录（依第 18 轮裁定）

| # | v1（不足/错误） | v2（改后） | 依据 |
|---|---|---|---|
| M1 | 称「写类端点不存在＝只读」 | 改称 **verify-only 操作面**；POST 不决定只读，**副作用**才决定。明确列运行时写入白名单 | R1 开头纠正 |
| M2 | 把「只读锚复核」当单一前置 | 改**三层基线**：原冻结锚保留（历史）／已验收后继基线／P4 实施前快照 | R1 |
| M3 | 「重建锚」作为选项之一 | **删除该路径**：不得以重建锚洗掉未知漂移；先核对差异归属，再建 P4 起点 | R1 |
| M4 | 可信根默认值只问选项 | 定 **甲＝空表 fail-closed** ＋ `/info` 明确可用性状态 ＋ 页面禁用入口 ＋ 不泄绝对路径 | R2 |
| M5 | 未写可信根**配置落点** | 新增 §5 配置落点；若需改配置模块/样例/依赖声明必须**列入写域**，不以免配置绕过 | R2 |
| M6 | 下载头语义含糊 | 定 **发出即声明**，不新增强制回传；补竞争条件（先算后发）防护与 `Content-Disposition`／CORS 暴露 | R3 |
| M7 | R4 绕法未说明代价 | 明确：**不新增 `@types/node`**，但报告须写「Node 测试文件未纳入完整静态类型检查」，**不得谎称已检查**；禁自写 `declare module` 造假 | R4 |
| M8 | parity「读数字段逐个一致」过粗 | 改**分层 parity**：语义白名单 / 集合排序 / 执行元数据排除但验格式 / **路径区分环境路径与交付对象身份**（后者不可忽略） | R5 |
| M9 | 未列输入不变性、DB 只读、取消语义、生产只读兼容 | 新增 §4 六条实施边界，全部转为**验收条件** | 第 18 轮「②」 |

> **冲突记录**：本轮我方与审查席无实质冲突。两处为**审查席补强我方疏漏**（M1 表述、M8 路径身份），我方采纳。审查席明确「『双方意见一致』应通过差异记录和共同确认实现，不是要求无条件采纳」，本修订记录即该差异记录。

## 1 问题

Web 侧没有任何交付校验入口：CLI（`qs-deliver`）与 PyQt（`delivery_tab.py`）能验包，Web 侧一件端点都没有。运维只能切终端。

**这是证据问题不是体验问题**：交付前必须有一份可追溯的结构化读数（DB 读数／schema 状态／manifest 结果／integrity 结果），Web 侧拿不出。

## 2 范围

### 2.1 做（12 项，逐条给实施口径）

| # | 项 | 实施口径 |
|---|---|---|
| 1 | 六条端点 | `GET /info`、`POST /verify`、`GET /{id}`、`GET /{id}/report`、`GET /{id}/report/download`、`POST /{id}/cancel` |
| 2 | 生产只读放行 | 六条在 `production_readonly=True` 下放行；**仅获得 verify-only 所需的隔离运行时写入**，不得借此取得其他写能力 |
| 3 | 输入围栏 | 绝对路径 → 规范化＋无符号链接/junction 分量 → 落在可信根内 → 存在且为目录；**边界判断与实际访问时各复核一次**，禁纯字符串前缀匹配 |
| 4 | 包目录二次断言 | `locate_package` 选中后仍须在同一可信根内；`requested_dir` 与 `package_dir` 都入报告 |
| 5 | 结构化报告 | 字段见 PREFLIGHT §3.3；落盘前 `_scrub_report()` |
| 6 | job 命名空间 | `jobs_dir/delivery_verify/<job_id>/`，`kind="delivery_verify"` |
| 7 | 审计最小化 | 只写路径/SHA/读数；不写包内容、不写库内数据 |
| 8 | manifest v1 只收 | v2+ ⇒ `MANIFEST_VERSION` fail-closed |
| 9 | 三端 parity | 分层判据见 §7 |
| 10 | 前端页面 | `DeliveryPage.vue`＋路由＋导航；**无导出按钮**；可信根未配置时**禁用验证入口并说明** |
| 11 | 判定纯函数 | `delivery/verdict.ts`＋`node --test` |
| 12 | 页面级验证 | `webapp/tools/verify_delivery_page.py`（Playwright） |

### 2.2 不做

| # | 排除项 | 理由 |
|---|---|---|
| D1 | Web delivery export | 待主人单独裁定 |
| D2 | Web delivery import | 归 P5（L3） |
| D3 | 真实 export／import 操作 | 不在任何前置方案内 |
| D4 | 生产库、生产 daemon、SQL | 全程不触碰 |
| N1 | 改 `quantstudio/delivery/**` 内核 | 只消费 |
| N2 | 改 `delivery/cli.py`、`gui/tabs/delivery_tab.py` | 归 J3 |
| N3 | 新增认证机制 | 沿用 `X-Web-Token` |
| N4 | 新增第三方依赖（含 `@types/node`） | 见 §8 R-4 |

## 3 「verify-only」的准确含义（M1）

> **POST 本身不决定是否只读，实际副作用才决定。**

| 对象 | 是否可变 | 说明 |
|---|---|---|
| 被验证的交付包目录 | **不可变** | 验证前后须逐字节比对（§4-B1） |
| 数据库文件（`.db`／`.db.wal`） | **不可变** | 只读连接；不 checkpoint、不迁移、不修复 schema |
| 既有报告／历史审计 | **不可变** | 只新建本作业报告，不覆盖历史件 |
| 作业目录（`jobs_dir/delivery_verify/<id>/`） | **可变（授权）** | `job.json`／`manifest.json`／`report.json`／`child.log`／`locks/` |
| 作业控制状态 | **可变（授权）** | `POST /verify` 建作业、`POST /cancel` 改状态 |

## 4 六条实施边界（全转为验收条件）

| # | 边界 | 验收判据 |
|---|---|---|
| B1 | **输入不变性** | 验证前后对交付包目录与库相关文件做递归 size/SHA 快照，**逐项一致**；禁止修 schema／checkpoint／迁移／写旁挂件／更新原报告 |
| B2 | **数据库只读打开** | 明确 DuckDB `read_only=True`／SQLite `mode=ro&immutable=1`；对并发写入或不一致输入的**拒绝行为**有用例；报告须声明「只读不保证输入在验证期间未被其他进程改变」 |
| B3 | **运行时写入白名单** | 逐目录列明（作业目录／报告／日志／临时文件／清理范围）；**断言不留任何写在被验证交付目录内** |
| B4 | **取消语义** | 取消只改作业控制状态，**不改交付物**；未确认进程退出时**不得谎报完全停止**（沿用 P3 `manual_check` 同族语义） |
| B5 | **生产只读兼容** | verify-only 所需的隔离运行时写入须显式授权，且**不得绕开全局保护取得其他写能力** |
| B6 | **证据类写域具体化** | 指定目录、命名、允许新建或追加的规则；**不得覆盖历史审计与验收报告** |

## 5 可信根配置落点（M5）

| 项 | 设计 |
|---|---|
| 设置项 | `Settings.delivery_verify_roots: list[Path]` |
| 默认值 | **`[]`（fail-closed）** |
| 来源（优先级） | ① 显式 CLI 参数（若实施时决定新增，**须列入写域**）→ ② 环境变量 `QS_DELIVERY_VERIFY_ROOTS`（`;` 分隔）→ ③ 配置文件项 |
| 空表行为 | `GET /info` 返回 `verify_available=false` ＋ `reason_code="ROOTS_NOT_CONFIGURED"`；`POST /verify` 在**建作业、启进程之前**返回 403 `PATH_ARBITRARY_TARGET`；页面禁用验证入口并显示「需管理员配置可信根」 |
| 禁止 | **不得**自动回退到仓库根／工作目录／`output/delivery` |
| 披露 | `/info` **不返回可信根绝对路径**（只返回数量与可用状态） |

**写域影响**：若实施需改 `quantstudio/web/core/config.py`、样例配置或依赖声明，**必须列入 §9 写域并另行报批**，不得以「只是配置」绕过。

## 6 三层基线管理（M2/M3）

| 层 | 内容 | 操作 |
|---|---|---|
| L1 原冻结锚 | `p3-strictify/anchor/manifest-after.json`（106 件） | **保留原样**，仅用于追溯 P3 修改前状态 |
| L2 已验收后继基线 | P3 批次（`abbeac18`）＋丙项（`ed32f7b1`）后各文件的 size/SHA-256 | 由本会话按实测建立，注明来源提交与采样时刻 |
| L3 P4 实施前快照 | 当前获准起点版本的只读清单＋字节备份＋差异记录 | 开工第一步建立 |

**规则**：
1. `client.ts` 与原 P3 锚不同，若差异属**已验收变更**（P3-6、丙项），属**已解释的历史差异**，不是 P4 违规；
2. P4 再改它，须相对**当前已验收起点**审查，**不要求恢复原 P3 内容**；
3. **不得覆盖旧锚**，**不得以「重建锚」把未知差异洗成正常**；
4. 若无正式 L2，先核对 L1→当前差异归属，再建 L3；
5. 只读比对须覆盖**当前工作区状态**——提交号不能代替文件字节核验。

**禁用**：实施期**不得运行** `verify_consistency.py`、`verify_anchor_r3.py`（会回写历史报告）。

**构建隔离**：`vite build --outDir <证据目录>/dist-p4`，**不替换线上 `webapp/dist`**。

## 7 三端 parity 分层判据（M8）

| 类别 | 比较方式 |
|---|---|
| DB 读数、schema 状态、manifest 结果、integrity 结果、最终 verdict、错误/警告码 | **语义一致**（明确类型、空值、精度规则） |
| 集合、诊断列表 | 排序后比较（仅当顺序不具语义） |
| 运行时间、任务 ID、host 等执行元数据 | **排除**，但须验证格式与内部一致性 |
| **交付对象身份路径**（包内相对路径、manifest 指向的产物路径） | **必须比较**——直接影响完整性结论，不可因字段名含 `path` 就排除 |
| 环境路径（本机绝对前缀） | 规范化后比较或排除 |

**parity 前提固定**：同一输入快照／输入摘要 ＋ 同一验证配置 ＋ 同一内核版本。
**用例要求**：**必须含失败夹具**，不能只证明三端对正常样本都返回 PASS。

## 8 风险与未决

| # | 项 | 处理 |
|---|---|---|
| R-1 | `webapp/node_modules` 缺 `@types/node` | **不新增依赖**。`verdict.ts` 纳入严格 tsc；`node:test` 文件经 Node 实际执行；**报告必须写「Node 测试文件未纳入完整静态类型检查」**；禁自写 `declare module 'node:test'` 造按通过假象 |
| R-2 | L3 基线建立前擅动 `app.py`／`client.ts` | 开工第一步建立 L3；差异归属未清即**停手报批** |
| R-3 | 会回写历史报告的脚本 | 实施期禁用，改只读比对 |
| R-4 | 可信根默认空表被误读为「功能坏了」 | `/info` 明确状态 ＋ 页面说明 ＋ 403 文案指明「需配置」 |
| R-5 | 下载摘要与实际字节不一致（先算后改） | 使用**已完成、不可变**的报告快照；摘要针对明确文件与表示形式；下载路径只由受控 `job_id` 解析 |

## 9 写域清单（报批）

### 9.1 新增（9 件）

`quantstudio/web/api/delivery.py`｜`quantstudio/web/services/delivery_svc.py`｜`quantstudio/web/jobs/delivery_child.py`｜`webapp/src/pages/DeliveryPage.vue`｜`webapp/src/pages/delivery/verdict.ts`｜`webapp/tests/delivery-verdict.test.ts`｜`webapp/tools/verify_delivery_page.py`｜`tests/test_web_delivery.py`｜`docs/evidence/web-agent/m2-p4-delivery-20261124/IMPLEMENTATION.md`

### 9.2 修改（4 件）

`quantstudio/web/app.py`（仅注册）｜`webapp/src/api/client.ts`（加只读方法＋类型）｜`webapp/src/router/index.ts`｜`webapp/src/layouts/AppLayout.vue`

### 9.3 条件性写域（须另行批准）

`quantstudio/web/core/config.py`（若需加 `delivery_verify_roots`）、样例配置、`package.json`/锁文件（若批准新增依赖）。

### 9.4 证据类

`docs/evidence/web-agent/m2-p4-delivery-20261124/anchor/`、`docs/evidence/web-agent/m2-run-v10-<日期>/`（规则见 B6：只新建，不覆盖历史审计与验收报告）。

## 10 验收映射（PREFLIGHT 用例 → 本方案判据）

| PREFLIGHT 组 | 本方案判据 |
|---|---|
| §5.1 端点面 | §2.1-1／2 ＋ 状态码矩阵 |
| §5.1 围栏 | §2.1-3／4 ＋ R-4 |
| §5.1 报告 | §2.1-5 ＋ B1 输入不变性 |
| §5.1 job 隔离 | §2.1-6／7 ＋ B3 |
| §5.1 恢复 | `delivery_verify/` 记为一条 `orphans`（`no_manifest`），不下钻不终止 |
| §5.1 manifest | §2.1-8 |
| §5.1 判定纯函数 | §2.1-11 ＋ R-1 |
| §5.1 三端 parity | §7（含失败夹具） |
| §5.2 回归 | 78 例全绿（4＋42＋32）＋ 前端既有 6 例 ＋ tsc exit 0 ＋ 隔离 build exit 0 |
| 新增 | B2 DB 只读、B4 取消语义、B5 生产只读兼容、B6 证据写域 |

## 11 回退

删除 4 个新增源文件＋回退 4 个修改文件片段；回退点＝实施前 `backup-<ts>` 分支＋13 件 size/SHA 记录；前端三处独立回退；job 只需删 `delivery_verify/` 命名空间目录，**不触碰交付包与库**。

## 12 知识反哺检索留痕（铁律 21/22 R1）

知识反哺：[无命中] `knowledge/**`（族＋domain：交付/校验/manifest/只读面/verify-only）＋ `knowleage_base` 对应域 MOC，2026-12-07。

新增能力型；报告真相不算漂移，但不得引起既有行为回退。

## 13 边界声明

不授权：export／import、生产库、daemon、SQL、排程、GUI 启动、外发、Git 变更。实施期只在 §9.1／9.2 内落码；§9.3 须另行批准。
