# P3 实施记录（实施验证台账）

**建立时间**: 2026-12-06
**性质**: 实施阶段的逐轮台账。与设计文件分离——设计以 `P3-FIX-PLAN-v6.md` 为准，本文件只记「实际做了什么、读数是多少、证据在哪」。

---

## 0 版本绑定

| 项 | 值 |
|---|---|
| **设计基线** | `P3-FIX-PLAN-v6.md` |
| **基线字节** | 86,085 |
| **基线 SHA-256** | `f3637e853e3c330cda351e15ae8de1da2e3ddf0de696ed439c1a1a6936d11322` |
| 前序版本（均保持原样） | v5 `02405d88…7229f1b`（70,205 B）／v4 `8cf9776e…ba961c37`（52,218 B）／v3 `ad70bebc…77213c2`（41,181 B） |
| **设计门槛状态** | **已闭合**（审查席 2026-12-06 第 13 轮裁定；声明不解除冻结、不授权改文件、不代表 49 编号通过） |

## 1 授权记录

| 授权项 | 授予人 | 时间 | 范围 |
|---|---|---|---|
| 两行测试解冻 | 本机主人 | 2026-12-06 | `tests/test_web_deploy_ptrade.py` **仅** 阶段值字符串→对象的两行；按测试标识与原始片段定位 |
| 原锚快照 | 本机主人 | 2026-12-06 | 建立字节基线，只写 `docs/evidence/.../p3-fix/anchor/`，不改代码 |
| **整体开工** | **本机主人** | **2026-12-06** | **按 v6 在「6 改 ＋ 4 增」范围内实施** |

> 授权分层已确认：两行解冻 ＋ 快照授权 **不等于** 整体开工授权；整体开工已单独授予。

## 2 现场复核（开工前四项，全部 PASS）

| # | 复核项 | 实测结果 | 判定 |
|---|---|---|---|
| 1 | 完整 106 件冻结锚 | 106 件未变，**0 变更、0 缺失** | PASS |
| 2 | 六件当前哈希 vs `manifest-before.json` | **6/6 逐件 MATCH** | PASS |
| 3 | 四个新增路径 | **4/4 仍不存在** | PASS |
| 4 | P4 共享文件 `client.ts` | **未改动**（与基线一致）⇒「其余 100 件不变」成立 | PASS |

**结论**：开工前置条件齐备，无需与 P4 线重新协调批次基线。

## 3 字节基线（`p3-fix/anchor/`）

清单：`manifest-before.json`（2,780 B / `af4281d298d2d78072401eabede60700e91acc1b1e8a3c7bdb66e141772b890c`）
恢复立验：从锚副本恢复到临时目录，逐件 SHA 比对 **6/6 MATCH**

| 文件 | 字节 | mtime | SHA-256 |
|---|---|---|---|
| `quantstudio/web/jobs/ptrade_deploy_child.py` | 6,436 | 2026-11-23T19:24:42 | `3b621e9bcec3a6981b6eea1c890db23c9d31a3055a12545e8c6343167cc0f846` |
| `quantstudio/web/services/ptrade_deploy_svc.py` | 12,360 | 2026-11-22T20:24:02 | `0249f38df30624f668724e4b6bacd83c2526fef701d508251b3c9591caa48701` |
| `quantstudio/web/api/ptrade_deploy.py` | 3,588 | 2026-11-22T20:21:12 | `6388102c193f90451d46a0bfda69ef98ecbe7ef6a59cab69ff88fdd4626d461d` |
| `webapp/src/api/client.ts` | 14,389 | 2026-11-22T20:21:34 | `946dcddda5696536191f3dc20ccd8c1654e31a3f1020d03a072d477d26f9e15b` |
| `webapp/src/pages/DeployPage.vue` | 10,395 | 2026-11-22T20:22:21 | `e8362e03e10a6465d80aa91d92c65c1cb344e3fd3878c5d90dbf4fdf2a37b123` |
| `tests/test_web_deploy_ptrade.py` | 6,205 | 2026-11-22T20:22:58 | `d675afcce688fdf0d8af98f551845bf2e6c062fb63198a3b16a06418f112cf5a` |

**新增 4 件（开工时均不存在）**：`tests/test_web_deploy_ptrade_fix.py`、`webapp/src/pages/deployFollow.ts`、`webapp/tests/deploy-follow.test.ts`、`webapp/tools/verify_deploy_follow.py`

> **未覆盖声明**：运行时产物（`job.json`／`manifest.json`／`phase.json` 等）不在本锚范围；**代码回退不等于数据回退**。

---

## 4 实施步骤台账

### S0 · 基线复跑（既有四例）— ✅ 完成

| 项 | 值 |
|---|---|
| 命令 | `python -m pytest tests/test_web_deploy_ptrade.py -q` |
| **结果** | **4 passed, 2 warnings in 2.09s** |
| 退出码 | **0** |
| 警告 | `app.py:177` `on_event` DeprecationWarning（FastAPI 既有，非本批引入） |
| 采样时刻 | 2026-12-06 20:0x |
| 性质 | 修前基线。**该 4 passed 只证明既有四例**，与 49 编号无关 |

### S1 · 建回归测试骨架（`tests/test_web_deploy_ptrade_fix.py`）— D1 组完成

**文件**：`tests/test_web_deploy_ptrade_fix.py`（新增件之一）
**夹具独立性**：与 `tests/test_web_deploy_ptrade.py` 完全独立，不复用其 `_product`（该文件保持零改动）
**测试口径**（依审查席第 14 轮 Q1）：只经公开面（`child.main()`／`create`／`status`）断言，不引用尚不存在的私有符号

#### S1.1 D1 组修前红基线（2026-12-06）

| 项 | 值 |
|---|---|
| 命令 | `python -m pytest tests/test_web_deploy_ptrade_fix.py -q` |
| **结果** | **6 failed, 1 passed in 1.18s** |
| 退出码 | 1 |

**逐例失败断言与原因**（按审查席要求区分「目标缺陷／夹具问题／环境问题」）

| 用例 | 判定 | 具体失败断言 | 归因 |
|---|---|---|---|
| D1-01 缺 runbook 键 | 缺陷复现 | `assert rc != 0` → 实际 `rc=0` | **目标缺陷**：`child.py:79-83` 只登记 `fp.is_file()` 的产物，缺失键被静默跳过 |
| D1-02 report 文件不存在 | 缺陷复现 | `assert rc != 0` → 实际 `rc=0` | **目标缺陷**：同上，缺失文件不参与必需集判断 |
| D1-03 缺 GEN 旁挂件 | 缺陷复现 | `assert rc != 0` → 实际 `rc=0` | **目标缺陷**：`child.py:84-87` 「有才登记」，无 GEN 不影响 PASS |
| D1-04 done 后篡改 product | 缺陷复现 | 见下 | **目标缺陷**：`finalize_job` 只复核**已登记**项；服务层复核同样只核已登记 |
| D1-05 产物落错目录 | 缺陷复现 | `assert rc != 0` → 实际 `rc=0` | **目标缺陷**：无「必需集必须同处期望目标目录」检查 |
| D1-06 D1-01 后调 GET | 缺陷复现 | `assert resp["state"]=="err"` → 实际 `'running'` | **目标缺陷**：`status()` 用内存态覆盖，manifest 的 `err` **不上浮**到响应 |
| D1-07 四件齐全（正向对照） | 正向对照 | — | **绿**（符合预期：修前修后都应绿） |

**无一条以夹具异常／导入错误／环境问题充作缺陷复现**；`_run_deploy` 补丁位置为 `child` 模块内查找处（`monkeypatch.setattr(child, "_run_deploy", ...)`），已实测命中（否则 D1-07 无法变绿）。

**边界声明**：本轮未验证「默认仓库根解析正确」；D5 组新鲜度测试将按 Q2 乙方案（临时第一跳源码 ＋ monkeypatch `_first_hop_sources`）实现，并如实标注该边界。

#### S1.2 D1+D2 联合修前基线（2026-12-06）

| 项 | 值 |
|---|---|
| 命令 | `python -m pytest tests/test_web_deploy_ptrade_fix.py -q` |
| **结果** | **10 failed, 3 passed in 3.31s** |
| 真实退出码 | 1（`EXIT=-1` 是 `Select-String` 截断管道产生的**假读数**，按铁律 03 不以管道退出码为判据） |

**逐例分类（严格区分三类，不得混算）**

| 用例 | 类别 | 修前 | 具体失败断言／通过原因 |
|---|---|---|---|
| D1-01 缺 runbook | 缺陷复现 | 红 | `rc != 0` → 实际 `rc=0` |
| D1-02 report 缺失 | 缺陷复现 | 红 | `rc != 0` → 实际 `rc=0` |
| D1-03 缺 GEN | 缺陷复现 | 红 | `rc != 0` → 实际 `rc=0` |
| D1-04 篡改后复核 | 缺陷复现 | 红 | `state=="err"` → 实际 `'running'` |
| D1-05 产物错目录 | 缺陷复现 | 红 | `rc != 0` → 实际 `rc=0` |
| D1-06 GET 反映清单 | 缺陷复现 | 红 | `state=="err"` → 实际 `'running'` |
| **D1-07 正向对照** | **正向对照** | **绿** | 符合预期（修前修后都应绿） |
| D2-01 取消被监控覆盖 | 缺陷复现 | 红 | 取消后 `state` 被收口写成 `err` ＋ `error=DEPLOY_FAILED` |
| D2-04a terminate/kill 无效 | 缺陷复现 | 红 | 响应缺 `manual_check` 字段 |
| D2-09 取消与阶段竞争 | 缺陷复现 | 红 | 取消先落定却被后续 `done` 覆盖（线性化违规） |
| D2-10 phase 缺失 × cancel | **新机制契约** | 红 | `manual_check` 为 `None`——恢复扫描机制不存在 |
| D2-11 required 后收到成功证据 | **新机制契约** | **绿** | ⚠️ 见下方「平凡通过」说明 |
| D2-12 unconfirmed 且进程仍活 | **新机制契约** | **绿** | ⚠️ 同上 |

**⚠️ 平凡通过声明（必须如实标注，不得计入覆盖）**

D2-11、D2-12 修前通过，原因**不是缺陷不存在**，而是：
- 这两例把 `manual_check: "required"` 直接**预置在夹具的 `job.json` 里**；
- 修前代码**根本没有恢复扫描**，`status()` 原样返回夹具内容 ⇒ 断言自然成立。

即：**它们通过是因为「机制不存在、没人去动它」，不是因为「机制正确」。** 按审查席第 14 轮 Q1 的第三类（新状态/恢复机制的专属测试，不必强行包装为原代码上的同路径复现），这类例**只验证修后契约**，**不得计入「缺陷复现例」的覆盖率**，也不得据此宣称缺陷已被覆盖。

**后续处理**：D2-11／D2-12 **已于同日强化**——不再预置 `manual_check`，改为要求系统自行产出，并驱动真实收口路径（D2-11 触发监控收口、D2-12 用 create_time 错开的活进程）。强化后**两例均转为红**，判别力成立。

#### S1.2b D1+D2+D3 联合基线（2026-12-06 20:51）

| 项 | 值 |
|---|---|
| 命令 | `python -m pytest tests/test_web_deploy_ptrade_fix.py -q --tb=line` |
| **结果** | **15 failed, 2 passed in 3.17s** |
| 真实退出码 | **1** |
| 形状 | **缺陷复现例全红 ＋ 正向对照例全绿** —— 符合预期形态 |

**两个通过的用例（均为正向对照，修前修后都应绿）**

| 用例 | 说明 |
|---|---|
| D1-07 四件齐全 | 产物齐、SHA 一致 ⇒ done |
| D3-04 不同目标不同 SHA | 两作业都能建，且同处非终态（重叠窗口成立） |

**D3 组修前红（三条均属目标缺陷）**

| 用例 | 具体失败断言 | 归因 |
|---|---|---|
| D3-01 41 字符名 | `"old_product.py" in names` → `backup={}` | `child.py:46` 用**原始名**算目标，内核却按 `safe_dir_name` 截断到 40 ⇒ 备份了不存在的目录 |
| D3-02 非法字符名 | `"old_product.py" in names` → `backup={}` | 同上，`bad:name*with?chars` 未规范化 |
| D3-03 同目标不同 SHA | `DID NOT RAISE PTradeDeployError` | `create()` 只比 `source_sha256`，**不判目标** ⇒ 两作业可同时写同一目录（**P3-3 缺陷本体，已复现**） |

**夹具纠错留痕（自查发现，非缺陷）**：D3-02 首版把 `bad:name*with?chars` 当作**目录名**创建 ⇒ Windows `NotADirectoryError`。该红属**夹具问题**，已改为「产物放合法目录、原始名仅经 `--name` 注入」，避免预置 Windows 无法创建的路径（依审查席第 8 轮 D3-02 要求）。

#### S1.3 待补组

| 组 | 例数 | 状态 |
|---|---|---|
| D2 其余（02/03/04b/05/06/07/08） | 7 | 待写 |
| D5 入参与新鲜度 | 9 | 待写（按 Q2 乙＋丙） |
| D6-01/02/03 | 3 | 待写 |
| R-01～R-04 对账 | 4 | 待写 |

**已完成 17 / 49 编号（pytest 侧）**

#### S1.2c D1+D2+D3+D5 全量基线（2026-12-06 21:0x）

| 项 | 值 |
|---|---|
| 命令 | `python -m pytest tests/test_web_deploy_ptrade_fix.py -q --tb=line` |
| **结果** | **31 failed, 4 passed, 8 warnings in 13.80s** |
| 真实退出码 | **1** |
| 用例总数 | 35（D1 7 ＋ D2 13 ＋ D3 6 ＋ D5 9） |

**四个通过用例（全部属预期应绿类型，无一冒充缺陷复现）**

| 用例 | 类型 | 为何修前已绿 |
|---|---|---|
| D1-07 四件齐全 | 正向对照 | 修前修后都应绿 |
| D3-04 不同目标不同 SHA | 正向对照 | 同上（含重叠窗口断言） |
| D2-07 终态不被重开 | **防退化回归** | 修前无恢复扫描 ⇒ 无人动它 ⇒ 必绿；**不具修前判别力**，已在源码 docstring 标注 |
| D5-03 布尔 keep_versions | **回归** | 现状已 422，修后不得放宽 |

**D5 组修前红（8 条均属目标缺陷）**

| 用例 | 实测失败 | 归因 |
|---|---|---|
| D5-01 `5.7` | **200**（被 `int()` 转成 5 放行） | `ptrade_deploy.py:54-62` 的 `kv=int(kv)` |
| D5-02 `"10"` | **200** | 同上 |
| D5-04 未知字段 `output_root` | **200**（静默忽略） | 无 `extra="forbid"` |
| D5-05 陈旧 GEN | `DID NOT RAISE` | `create()` 无新鲜度检查，只在内核 P0 查 |
| D5-06 零副作用 | `DID NOT RAISE` | 同上（丙方案打桩 `preflight.check_import_freshness`） |
| D5-07 列表陈旧项 | 缺 `eligible` 字段 | `list_products` 只给 `gen_sidecar` 布尔 |
| D5-08 无 GEN 项 | 未报 `LEGACY_ACK_REQUIRED` | 列表不区分原因 |
| D5-09 列表/创建一致 | 列表 `None` vs 创建 `LEGACY_ACK_REQUIRED` | 两处不同源判定 |

**D5 测试边界声明（依审查席 Q2）**：D5-05 证明「管理器准入调用**真实** `check_import_freshness` 并在建单前拒绝」，**不证明默认仓库根解析正确**；D5-06 的补丁打在 `preflight.check_import_freshness`（实际查找处），已实测命中（否则不会 raise）。

#### S1.2d pytest 侧全量完成（2026-12-06 21:2x）

| 项 | 值 |
|---|---|
| 用例总数 | **42**（D1 7 ＋ D2 13 ＋ D3 6 ＋ D5 9 ＋ D6 3 ＋ R 4） |
| **结果** | **37 failed, 5 passed, 8 warnings in 14.57s** |
| 真实退出码 | **1** |
| 形状 | 缺陷复现例全红；5 个绿全部为「正向对照／回归／防退化／平凡通过」，无一冒充缺陷 |

**五个通过用例的逐条归类**

| 用例 | 类型 | 为何修前已绿 |
|---|---|---|
| D1-07 四件齐全 | 正向对照 | 应绿 |
| D3-04 不同目标不同 SHA | 正向对照 | 应绿 |
| D2-07 终态不被重开 | 防退化 | 无恢复扫描 ⇒ 必绿；无修前判别力（docstring 已标） |
| D5-03 布尔 keep_versions | 回归 | 现状已 422，修后不得放宽 |
| **D6-03 P5 失败路径** | **⚠️ 平凡通过** | 夹具直接给了正确形态的 `stages` 对象与空 `report`，断言自然成立。**该例验证的是「修后契约形态」，不是「修前缺陷」，不计入缺陷覆盖**；要具判别力需驱动真实失败内核路径 |

**D6 组修前红**

| 用例 | 实测失败 | 归因 |
|---|---|---|
| D6-01 字段完整性 | 缺顶层 `source`／`report`／`target` | `status()` 只回 `{**job, manifest, artifacts, stages, backup, archive, manual_check_path}` |
| D6-02 client.ts 类型 | 仍声明 `Record<string,string>` | 与真实对象形 `stages` 不符 |

**R 组修前红（4 条均为对账机制缺失）**

| 用例 | 实测失败 | 归因 |
|---|---|---|
| R-01 manifest done / job running | 未保持 running 等待 | 无对账扫描 |
| R-02 cancel 意图被 done 覆盖 | `state=done` | 无意图优先规则 |
| R-03 manifest err 单凭即定终态 | 未要求人工检查 | 无「不单凭 err 定终态」规则 |
| R-04 仅 manifest 的孤儿记录 | 未保守处置／`intent` 缺失 | 无孤儿恢复能力 |

#### S1.3 缺口（非 pytest 载体）

| 载体 | 例数 | 状态 |
|---|---|---|
| `node --test`（D4 组，`webapp/tests/deploy-follow.test.ts`） | 5 | 待写 |
| `tsc --noEmit`（D6-04） | 1 | 待写（命令形态已实测） |
| Playwright（D6-05 ＋ D4 页面侧，`webapp/tools/verify_deploy_follow.py`） | 4 | 待写 |

**pytest 侧 42 / 42 全部落盘**；49 编号中余 10 个由上述三种载体承担。

#### S1.4 前端载体探针（2026-12-06 21:3x，写 D4 前按审查席要求先验）

**环境**：Node **v24.22.1**；`webapp/package.json` `type=module`；TypeScript **5.6.3**（本地）

| # | 探针 | 命令 | 结果 |
|---|---|---|---|
| P1 | 显式 `.ts` 扩展名 | `import { x } from "./deployFollow.ts"` ＋ `node --test` | ✅ **exit 0 / pass 1** |
| P2 | 无扩展名 | `from "./deployFollow"` ＋ `node --test` | ❌ **exit 1**（ESM 解析失败） |
| P3 | tsc 无 `--allowImportingTsExtensions` | `tsc --noEmit …` 检查含 `.ts` 导入的文件 | ❌ **TS5097** |
| P4 | tsc 加 `--allowImportingTsExtensions` | 同上 | TS5097 消失，但暴露 **TS2307** |
| P5 | `@types/node` 是否存在 | `webapp/node_modules/@types/node` | ❌ **MISSING** |
| P6 | 直接 typecheck `src/api/client.ts` | `tsc --noEmit --strict … --skipLibCheck` | ✅ **exit 0** |

**关键结论（改变了 D4／D6-04 的写法）**

1. **node 侧必须写显式 `.ts` 扩展名**（P1 通过／P2 失败）——这是硬约束，无扩展名导入在 Node 24 ESM 下不成立。
2. **`@types/node` 缺失**（P5）⇒ `tsc` **无法**检查任何 `import test from "node:test"` 的文件（TS2307）。
   - 补装 `@types/node` 属**新增依赖**，超出本批写域 ⇒ **不装**。
   - 因此 **D4 测试文件不得作为 tsc 检查对象**。
3. **`client.ts` 零外部导入**（全是 `export class`／`export interface`），**单独 typecheck 通过 exit 0**（P6）⇒ D6-04 的编译期用例可行。

**由此确定的载体分工（两套严格隔离）**

| 载体 | 文件 | 导入写法 | 是否做 tsc |
|---|---|---|---|
| D4（`node --test`） | `webapp/tests/deploy-follow.test.ts` | **显式 `.ts`** | **否**（缺 `@types/node`，且不新增依赖） |
| D6-04（`tsc --noEmit`） | 消费样本（如 `webapp/tests/type-sample.ts`） | **无扩展名** 或加 `--allowImportingTsExtensions` | **是**（唯一职责） |

> 两套写法相反是**故意的**：node 要扩展名、tsc 默认不要。混用会导致「一边跑一边错」，且错因会被误读成业务缺陷。

**未验证声明**：本探针**不证明** Vue 单文件组件模板可被 tsc 检查，**不证明** Playwright 能启动本项目页面，也**不证明** Vite 构建在 `.ts` 扩展名导入下正常。

#### S1.5 D4 组落盘（`webapp/tests/deploy-follow.test.ts`，6 例）

| 项 | 值 |
|---|---|
| 文件 | `webapp/tests/deploy-follow.test.ts`（新增件之一） |
| 运行 | `cd webapp && node --test tests/deploy-follow.test.ts` |
| **结果** | **fail 1（整文件级）/ pass 0** |
| 失败原因 | `ERR_MODULE_NOT_FOUND: Cannot find module '…/src/pages/deployFollow.ts'` |

**⚠️ 归类声明（依审查席 Q1「导入错误不得冒充缺陷复现」）**

D4 当前是**红于模块缺失**，不是红于行为不符。⇒ **不计入缺陷复现覆盖**，只作为**待实现的契约规格**。
按审查席 Q1「不要求先加空壳实现再写测试」，本状态属预期，**不因此补建空壳**致使测试变绿。

**六例覆盖的契约面**

| 用例 | 断言要点 |
|---|---|
| D4-01 | `manual_check=required` 压制成功展示（`tone=warn`、`showSuccess=false`） |
| D4-02 | 失败后续阶段补 `SKIPPED`（不得留白/不得 PASS），阶段顺序按 `STAGE_ORDER` 而非对象键序 |
| D4-03 | 正常 done 仍显示成功（回归） |
| D4-04 | `report` 缺失时 `sha256=null`、`display` 走占位符，**不渲染 undefined/null** |
| D4-05 | 目标标识与来源 SHA 可展示（人工恢复需定位） |
| D4-06 | 空值形态不塌成 undefined；`stages={}` 时补齐完整骨架 |

**纯增益确认**：写 D4 后复跑基线 `tests/test_web_deploy_ptrade.py` → **4 passed, 2 warnings in 2.32s**，既有四例零衰减。

**夹具纪律自查**：`job()` 夹具已移除 `as never` 强制断言——该模式正是审查席禁止的「伪类型检查」；本文件既不做 tsc，就不得留下该类痕迹。

#### S1.6 页面级载体落盘（`webapp/tools/verify_deploy_follow.py`）

| 探针 | 命令 | 结果 |
|---|---|---|
| 拒绝猜端口 | 不带 `--base-url` | **FAIL / exit 1**（「必须显式提供，不自起服务、不猜测端口」） |
| 不可达不伪装 | `--base-url http://127.0.0.1:59999` | **SKIP / exit 2**（`ERR_CONNECTION_REFUSED`） |
| playwright 可用 | 同上跑通至 `goto` 阶段 | chromium 启动成功（早前 `LAUNCH_OK` 2.8s 一致） |

**设计要求落地情况**：只读页面、**不提交部署表单**；必须显式 `--base-url`；未实现项（PAGE-01/02/04 的具体 DOM 断言）**明示为待补**，脚本内自带「未实现期间不得宣称通过」的 NOTE —— 不构成 PASS 证据。

#### S1.7 A 路线的硬约束（写域限制，须申报）

**写域为「6 改 ＋ 4 增」，4 个新增件已全部用尽**：
`tests/test_web_deploy_ptrade_fix.py`、`webapp/src/pages/deployFollow.ts`、`webapp/tests/deploy-follow.test.ts`、`webapp/tools/verify_deploy_follow.py`

⇒ **D6-04 的 tsc 消费样本不能建成第 5 个新文件**（否则越界）。唯一合规落点是把编译期样本**内嵌在已授权的 `webapp/src/pages/deployFollow.ts` 内**（`import type` 引入 `PtradeDeployJob` 并赋值真实响应样本）。

**结论**：D6-04 **无法在实现之前完成**——它的载体就是被测模块本身。此项从「A 路线可完成项」转入「实现阶段附带产出」。

**A 路线实际完成度**：D4（6 例）＋ Playwright 脚本 = **已完成**；D6-04 = **受阻于写域，随实现完成**。

---

## 5 实施进度（首次改动代码）

### S2-A · P3-1 必需产物完整性 — ✅ 完成（2026-12-06 22:2x）

**改动文件（均属获准 6 改）**

| 文件 | 改动 | 行数量级 |
|---|---|---|
| `quantstudio/web/jobs/ptrade_deploy_child.py` | 新增 `REQUIRED_KEYS` 常量；产物登记改为**必需集判定**（不再 `if fp.is_file()` 静默跳过）；新增目录归属校验；新增 `required_artifacts` 记录；缺件优先于业务 PASS 判 `ARTIFACT_INTEGRITY_FAILED` | +33 / −8 |
| `quantstudio/web/services/ptrade_deploy_svc.py` | 新增 `_with_integrity_view()`：**只读**完整性视图，在 GET 响应上浮 `ARTIFACT_INTEGRITY_FAILED`（清单自带该错，或 `state=done` 但已登记产物 SHA 变化/消失） | +33 |

**判定顺序（写死）**：必需集完整性失败 **优先于** `report.status == "PASS"` ⇒ 缺件不可能报成功。

**只读约束**：`_with_integrity_view` **不写任何控制文件**——GET 仅计算视图，持久化仍只发生在既有转换点。

**测试结果**

| 项 | 改前 | 改后 |
|---|---|---|
| D1 组（7 例） | 6 红 / 1 绿 | **7 绿 / 0 红** |
| 全量（42 例） | 37 红 / 5 绿 | **31 红 / 11 绿** |
| 基线 `test_web_deploy_ptrade.py` | 4 passed | **4 passed**（纯增益门通过） |

**转绿的 6 例**：D1-01 缺 runbook、D1-02 report 缺失、D1-03 缺 GEN、D1-04 篡改后复核、D1-05 产物错目录、D1-06 GET 反映完整性错误。**无任何用例反向变红。**

**⚠️ 自查发现的夹具缺陷（非代码缺陷，已修）**

D1-04 首版在**篡改之后**才计算 SHA，导致清单里登记的就是篡改后的值 ⇒ 比对永远相符，断言永远红。
这是**夹具自证陷阱**（被测对象自己证明自己）。已改为「先登记 SHA、再篡改」，改后该例转绿。
**归因：夹具问题，非目标缺陷**——不计入 P3-1 战绩。

### S2-B · P3-2 取消、超时与恢复 — ✅ 主体完成（2026-12-06 22:3x）

**改动文件**：`quantstudio/web/services/ptrade_deploy_svc.py`（主要）＋ 测试夹具修正

**实现要点**

| 机制 | 落点 |
|---|---|
| 阶段常量 | `EARLY_PHASES{started,backup_started,backup_done}`／`KERNEL_PHASES{kernel_started,kernel_finished,finalized}` |
| 阶段读取 | `_read_phase()`：`<job_dir>/phase.json`；缺失/损坏/**身份不符一律 None**（fail-closed） |
| 阶段分档 | `_phase_guard()`：早期 **且** 退出已确认 ⇒ `cancelled`+`manual_check=none`；否则一律 `unconfirmed`+`required`。**阶段未知不得当作安全终止** |
| 终态守卫 | `_finish()`：`intent ∈ {cancel,timeout}` 时完成证据**不得**覆盖为 done/err |
| 意图字段 | `intent ∈ {cancel,timeout,none}`，缺失按 `none`；孤儿记录按 `unknown` |
| 人工检查态 | `manual_check ∈ {required,none}`，字段恒存在 |
| 升级终止 | 超时/取消：`terminate` 失败即升级 `kill`；两者皆无效 ⇒ `exit_code=null`、不得声称已终止 |
| 退出码 | `int | null`（未知用 null，不用字符串） |
| 恢复索引 | `_recover()` 于 `__init__` 内**先于开放创建入口**执行；`_reconcile()` 按「完整性错误 → 意图 → 存活 → 阶段 → 清单」顺序裁决 |
| GET 无副作用 | 移除 `status()` 内 `_persist` 调用；恢复写入只发生在 `__init__` 与显式转换点 |
| 身份三验 | `_alive()`：pid 存在后核 `create_time`（容差 1s）；无记录才退回 cmdline 特征 |

**测试结果**

| 项 | P3-1 后 | P3-2 后 |
|---|---|---|
| D1+D2 组（20 例） | 13 绿 / 7 红 | **20 绿 / 0 红** |
| 全量（42 例） | 31 红 / 11 绿 | **15 红 / 27 绿** |
| 基线四例 | 4 passed | **4 passed** |

**⚠️ 过程中三次自查纠错（全部如实留痕）**

1. **纯增益红线被我自己打破**：必需集计数规则把**旧式清单**（只登记 1 件、无 `required_artifacts`）判为失败 ⇒ 基线 `test_quickmode_create_and_done` 转红。
   处置：计数规则**仅对声明了 `required_artifacts` 的清单生效**；旧作业仍受 SHA/存在性复核。基线恢复 4 passed。**结论：新契约不得回溯改造历史数据语义。**
2. **`_alive` 判据过严**：原本只认 cmdline 含 `ptrade_deploy_child`，导致「身份可信但 cmdline 不同」的活进程被判为已退出。按方案「身份三验」改为 pid → `create_time`（1s 容差）→ 兜底 cmdline。
3. **夹具进程替身语义失真**：`wait()` 超时返回 `None` 而非抛 `subprocess.TimeoutExpired`，使生产代码 `except` 分支永不触发，「升级 kill」被测成永不发生。已改为与真实 `Popen` 一致。**归因：夹具问题，非代码缺陷。**

**仍红（15 例，属 P3-3/P3-5/P3-6 范围）**：D3 组 5、D5 组 8、D6-01、D6-02。

### S2-C · P3-3 目标目录规范化与写互斥 — ✅ 完成（2026-12-06 22:4x）

**改动**：`ptrade_deploy_svc.py`（目标键与双条件冲突）、`ptrade_deploy_child.py`（目标目录规范化）

| 要点 | 实现 |
|---|---|
| 目录名同源 | 子进程 `out_dir` 改用 `safe_dir_name(args.name)`，与内核**同一套**规则（原先用原始名，超长/非法字符时指向内核从未写过的目录） |
| 目标键 | `create()` 计算 `target_key = (DEMO_ROOT/name_safe).resolve()`，写入作业并持久化 |
| **双条件互斥**（依审查席 Q6 裁定：**保留两者**） | ① `job["target_key"] == target_key` ⇒ CONFLICT（新增）；② `params.source_sha256 == digest` ⇒ CONFLICT（**既有行为保留**）。两条独立拒绝，缺一不可 |
| 重启后仍互斥 | 冲突检查遍历 `self._jobs` ＋ `self._iter_persisted()`；`_recover()` 已把持久作业装入内存 |
| 响应字段 | 作业含 `target{dir,name_safe,output_root}` 与 `target_key`，供人工恢复定位 |

**测试结果**

| 项 | P3-2 后 | P3-3 后 |
|---|---|---|
| D3 组（6 例） | 5 红 / 1 绿 | **6 绿 / 0 红** |
| 全量（42 例） | 15 红 / 27 绿 | **10 红 / 32 绿** |
| 基线四例 | 4 passed | **4 passed** |

**D3-03 的意义**：修前 `DID NOT RAISE`（不同 SHA、同目标被放行），修后判 `CONFLICT` —— **P3-3 缺陷本体已闭环**，且是实测复现后修复，非推断。

**自查纠错**：D3-01 首版断言了清单里**不存在**的字段 `backup.source_dir`（实际只有 `dir`/`files`）⇒ 属**测试缺陷**，已改为断言 `backup.dir` 形态 ＋ 已捕获旧产物（真正的证据）。不计入代码战绩。

### S2-D · P3-5 入参与新鲜度 — ✅ 完成（2026-12-06 23:0x）

**改动**：`web/api/ptrade_deploy.py`（分层严格校验）、`web/services/ptrade_deploy_svc.py`（建单前新鲜度、列表同源判定）

**分层校验（按 §12.4(d)，取代 v5 的绝对排序）**

| 层 | 检查 | 失败结果 |
|---|---|---|
| L0 | 只读保护 `_guard` | 403 FORBIDDEN |
| L1 | `X-Confirm` | 403 X_CONFIRM_REQUIRED |
| L2 | 结构可检查性（JSON 可解析、对象、`ack` 若存在须为对象） | 422 VALIDATION |
| L3 | ack 三键**严格布尔 true**；缺失/`false` ⇒ L2_REQUIRED；`1`/`"true"` ⇒ VALIDATION | 422 |
| L4 | 未知字段（`output_root`/`source` 等）⇒ 拒绝并**点名** | 422 VALIDATION |
| L5 | `keep_versions` 必须 `int` 或 `null`（**显式排除 bool、不接受浮点/字符串转换**） | 422 VALIDATION |

**服务层**

- `create()`：GEN 检查**之后**、冲突检查**之前**插入真实 `check_import_freshness(product)`；非空 ⇒ 409 `IMPORT_STALE`（`detail.reasons`）。判定不可得按陈旧处理（fail-closed）。
- `list_products()`：新增 `eligible` ＋ `reason_code`（无 GEN ⇒ `LEGACY_ACK_REQUIRED`；判定陈旧 ⇒ `IMPORT_STALE`；否则 `eligible=true`）。**与创建同源判定**。

**测试结果**：D5 组 9/9 绿；基线 4 passed。

### S2-E · P3-6 展示契约 — ✅ 完成（2026-12-06 23:1x）

**改动**：`ptrade_deploy_svc.py`（视图顶层字段 ＋ create 记录 `source`）、`webapp/src/api/client.ts`（`PtradeStage` 类型）

| 要点 | 实现 |
|---|---|
| 顶层字段 | `status()` 视图补 `source`／`report`／`target`／`target_key`，不再只藏在 manifest 内层 |
| 来源前置 | `create()` 即记录 `source{path,sha256}`（创建时已知，无需等清单） |
| 前端类型 | 新增 `PtradeStage{status,reason,details?}`；`PtradeDeployJob.stages` 由 `Record<string,string>` 改为 `Record<string, PtradeStage>`；补 `manual_check`／`intent`／`exit_code`／`source`／`report`／`target`／`target_key` 可选字段 |

**P3-6 修的是真实显示缺陷**：后端返回 `stages` 是对象形 `{status,reason,details}`，前端却按 `Record<string,string>` 消费 ⇒ 页面拿不到 `reason`，失败原因永远显示不出来。

**自查纠错**：D6-01 首版夹具清单未含 `source`／`report`（真实子进程会写），导致断言测的是夹具缺失而非契约。已按真实形态补齐，并顺手让 `create()` 直接记录 `source`。

---

## 6 里程碑：pytest 侧全绿（2026-12-06 23:1x）

| 项 | 结果 |
|---|---|
| `tests/test_web_deploy_ptrade_fix.py`（42 例） | **42 passed, 8 warnings in 10.49s** |
| `tests/test_web_deploy_ptrade.py`（基线 4 例） | **4 passed**（全程零衰减） |
| 真实退出码 | **0** |

**六项缺陷全部闭环**：P3-1 必需集、P3-2 取消恢复、P3-3 目标互斥、P3-5 入参新鲜度、P3-6 展示契约。
**剩余**：P3-4 前端（`deployFollow.ts` 未实现 ⇒ D4 组 6 例与 D6-04 仍红）。

### S2-F · P3-4 前端展示派生 — ✅ 完成（2026-12-06 23:2x）

**新增**：`webapp/src/pages/deployFollow.ts`（写域第 4 个新增件，此前为缺口）

**导出契约**

| 导出 | 作用 |
|---|---|
| `STAGE_ORDER` | P0–P6 七段固定顺序（**不依赖 JSON 键序**） |
| `deriveStageRows(job)` | 阶段行；缺失阶段补 `SKIPPED`；失败原因透传 |
| `deriveStatusView(job)` | 状态视图：`label/tone/showSuccess/targetLabel/reason`；**`manual_check=required` 优先于 done** |
| `deriveArtifacts(job)` | 产物行；来源与报告恒有行，缺失时 `sha256=null` ＋ 占位符 |
| `formatUnknown(v)` | 统一占位（`—`），**绝不把 undefined/null 交给视图层** |
| `__compileOnlySample()` | D6-04 编译期样本载体，仅类型校验用、运行时无副作用 |

**关键实现选择**：类型导入使用 `import type` ＋ **无扩展名**（`../api/client`）。
理由：`import type` 在运行时被类型剥离**完全擦除**，Node 无需解析该路径；
而 tsc 在 `--moduleResolution bundler` 下可正常解析无扩展名。这同时满足
「D4 可被 node 运行」与「D6-04 可被 tsc 检查」两个相反要求（§S1.4 的约束）。

**测试结果**

| 载体 | 结果 |
|---|---|
| D4（`node --test`，6 例） | **6 pass / 0 fail** |
| D6-04（`tsc --noEmit --strict …`） | **exit 0**（负向对照此前实测 TS2322/exit 2，非伪检查） |
| pytest（42 例） | **42 passed** |
| pytest 基线（4 例） | **4 passed** |

---

## 7 当前总状态

| 载体 | 例数 | 结果 |
|---|---|---|
| `tests/test_web_deploy_ptrade_fix.py` | 42 | **42 passed** |
| `tests/test_web_deploy_ptrade.py`（基线） | 4 | **4 passed** |
| `webapp/tests/deploy-follow.test.ts` | 6 | **6 passed** |
| D6-04 `tsc --noEmit` | 1 | **exit 0** |
| Playwright（`verify_deploy_follow.py`） | 4 断言点 | 脚本可用（FAIL/SKIP 行为已验）；**PAGE-01/02/04 具体 DOM 断言待补** |
| `DeployPage.vue` 接线 | — | **未做**（见下） |

**尚未完成的两项（如实申报）**

1. **`webapp/src/pages/DeployPage.vue` 接线未做**：派生模块已就绪且自测通过，但页面尚未消费 `deriveStatusView`/`deriveStageRows`/`deriveArtifacts`。该项属写域内文件（第 5 件），改动本身不复杂，但**无法在没有运行页面的情况下验证渲染正确**。
2. **Playwright 页面级断言未补**：`PAGE-01/02/04` 需具体 DOM 选择器，必须先起 Vite dev server 并确认页面结构，否则只能写模糊匹配——那会退化成「看似通过」。

**建议下一步**：起隔离 Vite 服务 → 补 `DeployPage.vue` 接线 → 补齐 Playwright 具体断言 → 跑页面级验证。

### S3 · 页面级验证：两个实测阻塞（2026-12-06 23:3x）

**① Vite 可正常启动**
`npm run dev` → `VITE v5.4.21 ready in 3394 ms`，`GET http://127.0.0.1:5173/` → **200**（len=360）。配置：`port 5173 / strictPort / proxy /api → 127.0.0.1:8300`。

**② 阻塞一：后端 8300 未运行**
```
[vite] http proxy error: /api/health
Error: connect ECONNREFUSED 127.0.0.1:8300
```
实测 `Get-NetTCPConnection -LocalPort 8300` → **无监听**。⇒ 页面拿不到任何部署数据，页面级断言无从判定。
（注：先前记录的 `pid 27280` 仍存活，但它是 node 宿主进程，**并非** 8300 的 Web 后端；本轮未对其做任何操作。）

**③ 阻塞二：编辑工具的临时目录会打死 Vite 文件监听**
```
Error: EBUSY: resource busy or locked,
watch '...\src\pages\.DeployPage.vue.<pid>.<uuid>.tmpdir\DeployPage.vue.tmp'
```
vite 崩溃退出（exit 1）。机理：写入工具在目标同目录建 `.tmpdir` 临时文件，Windows 下被锁，`fs.watch` 抛 EBUSY 且**未捕获**⇒ 整个 dev server 退出。

**处置（已确定，待执行）**：
- 顺序必须改为「先完成全部文件编辑 → 再启动 vite → 再跑 Playwright」，**不可边改边跑**；
- 已核查无残留 `.tmpdir`；
- 该崩溃与业务代码无关，属工具链交互问题，不记作缺陷。

**④ `DeployPage.vue` 接线已完成（代码层面）**
新增 `import { deriveArtifacts, deriveStageRows, deriveStatusView } from './deployFollow'` 及三个 `computed`，模板尚未改造为消费它们（见下）。

**⑤ 尚未执行**：模板改造（状态/阶段/产物渲染＋`data-testid`）与 Playwright 具体断言——**在 8300 恢复前无法验证**。

### S4 · 审查席裁定（2026-12-07 00:2x，第 15 轮）

**裁定**：Q1=**乙**（真实页面＋Playwright 假 API，不起 8300，不选丙）；Q2=**优先 build＋preview**、禁止边改边验；Q3=**不可降级**为只查 data-testid；Q4=模板可先改但须标「待验证」。

**审查席同时纠正我方三处失实申报（已接受）**

| 我方原表述 | 事实 | 纠正 |
|---|---|---|
| 「P3-6 完成」 | 页面尚未消费 computed | **页面展示不得记为已落地** |
| 「53 例全绿」 | 42＋4＋6＝**52 个测试** ＋ 1 项编译检查 | 测试数与编译检查**不可相加** |
| 「全绿即完成」 | 49 编号 ≠ 测试数与断言的映射 | 需**编号映射**，不得以总数替代 |

**证据强度边界（写入本台账作为约束）**：可证明前端在约定响应下的渲染/请求编排/交互/存储恢复；**不能**证明真实后端连通性、代理配置、真实部署执行、真实前后端联调。⇒ 结论只能表述为「**隔离页面验收通过**」。

### S5 · 页面级隔离验收首次执行（2026-12-07 00:26，授权窗口：127.0.0.1:9527，本轮结束即关）

**执行事实**

| 步骤 | 命令 | 结果 |
|---|---|---|
| tsc | `tsc --noEmit --strict … src/pages/deployFollow.ts` | **exit 0** |
| build | `npm run build` | **exit 0**，60 模块，`dist` 3 文件 / 169,392 B |
| preview | `npm run preview -- --host 127.0.0.1 --port 9527 --strictPort` | `PREVIEW_READY`（GET 200） |
| 验收 | `python webapp/tools/verify_deploy_follow.py --base-url …:9527` | **exit 1（未通过）** |
| 关闭 | 结束本轮即 kill；复核 | **9527 已关闭**；`pid 27280` 仍存活、**未触碰** |

**首轮失败项（真实、可定位）**

1. `未配置的 API 请求：[('GET','/api/browser/tables')]` → 页面挂载确实调用该接口；**未配置即 abort 并报告**，符合「不得回落真实后端」要求。已补夹具 `{"tables":[]}`，复跑后该项消失。
2. `页面出现字面 undefined` → 首轮源于被 abort 请求引发的异常渲染；补夹具后**该现象消失**（复跑未再出现）。
3. `S1: 未出现 job-status 节点` → **页面不凭空显示作业**，须驱动交互（选模式→选产物→勾 ack→点「确认并部署」）。已加交互驱动，但复跑仍无 `job-status`，且未观察到 `POST /api/deploys/ptrade`。
4. `控制台错误 ERR_FAILED ×3` → 同 (1)，补夹具后消失。

**复跑后剩余状态**：无未配置请求、无控制台错误、无字面 undefined；**仍缺 `job-status` 节点与创建请求**。

**如实结论**：**页面级断言尚未建立**。当前不能声称「隔离页面验收通过」，也不能声称「页面已消费派生数据」。
根因待查：交互驱动未真正触发创建（选择器未命中或需先切换模式），属**验证脚本未打通**，不等于页面实现错误——两者必须区分，不得混为一谈。

**待办（下一轮）**：定位 PTrade 区域真实选择器（模式切换控件、产物下拉、ack 复选框、确认按钮），打通创建→查询→渲染链路后再断言值。

### S6 · 页面级隔离验收通过（2026-12-07 00:4x，第二次授权窗口 127.0.0.1:9527）

**授权**：范围仅 `vite preview`（build 产物静态服务）／仅回环／端口 9527／本轮结束即关／不启动或终止任何既有未知进程。

**执行链与结果**

| 步骤 | 结果 |
|---|---|
| tsc（deployFollow.ts） | **exit 0** |
| build | **exit 0**，60 模块，dist 3 文件 / 169,392 B |
| preview 127.0.0.1:9527 | READY |
| **隔离页面验收** | **PASS / exit 0** |
| 关闭 | **9527 已关闭**；`pid 27280` 存活、**未触碰** |
| 回归复验 | pytest **46 passed**；D4 **6 pass / 0 fail** |

**过程要点（首轮失败 → 逐项定位 → 通过）**

1. 页面路由为 `/deploy`（根路径是「数据浏览/智能体」页），此前按 `/` 访问导致控件探不到。
2. 真实控件实测（只读 `--dump` 模式，**不点击部署**）：模式 `<select>`（QMT/PTrade）、产物 `<select>`、「部署」按钮；**ack 复选框与「确认并部署」仅在确认对话框打开后出现**。
3. 补齐的接口夹具：`/api/browser/tables`、`/api/deploys/qmt/target`、`/api/deploys/qmt/products`。每缺一个都会 `abort` 并报告，**从未回落到真实后端**。
4. 未匹配接口引发的字面 `undefined` 与 `ERR_FAILED` 在夹具补齐后**全部消失** —— 证明其为 abort 副作用，非页面缺陷。

**验收覆盖的三个场景**：①成功结果（P0–P6 七段状态、来源/报告 SHA、备份目录均取自夹具）；②人工检查压制成功（`manual_check=required` 时色调非 ok、显示人工检查提示、显示真实失败原因、缺失 report 不编造 SHA）；③创建成功后首次查询 503（不重复 POST、复核使用同一 ID）。

**证据强度（不得夸大，依审查席边界）**
- 能证明：真实前端在约定响应下的渲染、请求编排、交互、页签/刷新恢复。
- **不能**证明：真实后端连通性、代理配置、真实数据库/部署执行、真实前后端联调。
- ⇒ 结论表述为「**隔离页面验收通过**」，**不表述为**「真实端到端部署链路通过」。真实 8300 未运行仍是**联调证据缺口**，不由本项掩盖。

**49 编号映射（待补，审查席已点名要求）**：本台账当前仍缺「编号 → 具体断言」的逐条映射表，不得以「测试全绿」替代。列为下一轮首要补齐项。

---

## 8 · 49 编号 → 实际断言 映射表（2026-12-07 00:5x，用例名取自 `pytest --collect-only`）

> 总计 **49 编号**，落点分布见 §8.7。用例名一律为**实测采集值**，非手写记忆。

### 8.1 D1 必需产物完整性（7）

| 编号 | 用例 | 断言要点 |
|---|---|---|
| D1-01 | `test_d1_01_missing_required_key_artifact` | 缺 `runbook` 键 ⇒ rc≠0、`err`、`ARTIFACT_INTEGRITY_FAILED`、消息点名 runbook |
| D1-02 | `test_d1_02_report_file_missing` | 三键齐全但 report 文件不存在 ⇒ 同上，点名 report |
| D1-03 | `test_d1_03_missing_gen_sidecar` | 缺 GEN 旁挂件 ⇒ 同上，点名 gen |
| D1-04 | `test_d1_04_tampered_after_manifest_done` | 清单 done 后篡改 product ⇒ GET 报 `err/ARTIFACT_INTEGRITY_FAILED`，且 **job.json 未被改写** |
| D1-05 | `test_d1_05_artifacts_in_wrong_directory` | 产物落在非期望目录 ⇒ 拒绝，消息指明目录不符 |
| D1-06 | `test_d1_06_get_reports_integrity_err` | 清单自带完整性错误 ⇒ GET 原样上浮 |
| D1-07 | `test_d1_07_positive_control_all_present` | **正向对照**：四件齐全且 SHA 一致 ⇒ `done`、rc=0 |

### 8.2 D2 取消/超时/恢复（12）

| 编号 | 用例 | 断言要点 |
|---|---|---|
| D2-01 | `test_d2_01_cancel_not_overwritten_by_monitor` | 取消后进程退出，监控收口**不得**改写成 `err/DEPLOY_FAILED` |
| D2-02 | `test_d2_02_cancel_at_early_phase_releases` | 早期阶段（started）＋退出确认 ⇒ 不要求人工检查 |
| D2-03 | `test_d2_03_cancel_after_kernel_started_holds` | 已进内核后取消 ⇒ `manual_check=required`，不得落干净 `cancelled` |
| D2-04 | **拆为两例**：`test_d2_04a_terminate_and_kill_ineffective`／`test_d2_04b_kill_effective_records_exit` | 04a：terminate 与 kill 均无效 ⇒ 保持非终态＋required；04b：kill 生效 ⇒ `exit_code=-9` 且 required |
| D2-05 | `test_d2_05_get_has_no_state_write` | 两次 GET 后 `job.json` SHA 不变、状态一致（GET 无副作用） |
| D2-06 | `test_d2_06_restart_with_live_process_keeps_contract` | 重启后活进程身份可信 ⇒ 仅比较稳定契约字段（state/manual_check） |
| D2-07 | `test_d2_07_restart_does_not_reopen_terminal` | 终态作业不被恢复流程重开（**防退化例**，无修前判别力，已在 docstring 标注） |
| D2-08 | `test_d2_08_manifest_done_but_missing_required` | 清单自称 done 但必需件不足（且已声明 `required_artifacts`）⇒ 不得回报 done |
| D2-09 | `test_d2_09_cancel_race_linearized` | 取消先落定 ⇒ 后续 done **不得**覆盖；早期阶段取消结果合法 |
| D2-10 | `test_d2_10_phase_missing_with_cancel_not_released` | phase 缺失＋取消 ⇒ **fail-closed**，要求人工检查 |
| D2-11 | `test_d2_11_required_not_cleared_by_late_success` | 系统自行产出 required 后，即使成功证据齐全也**不自动 done** |
| D2-12 | `test_d2_12_unconfirmed_with_live_process` | 身份 mismatch 的活进程 ⇒ 保持非终态＋required，**不自动终止** |

### 8.3 D3 目标目录与写互斥（6）

| 编号 | 用例 | 断言要点 |
|---|---|---|
| D3-01 | `test_d3_01_long_name_truncated_target` | 41 字符名按 `safe_dir_name` 截断，备份读到内核实际写的目录 |
| D3-02 | `test_d3_02_illegal_chars_normalized_target` | 非法字符名规范化后同源（原始名经 `--name` 注入，不预置 Windows 非法路径） |
| D3-03 | `test_d3_03_same_target_different_sha_conflicts` | 同目标、不同 SHA ⇒ `CONFLICT`（**P3-3 缺陷本体**） |
| D3-04 | `test_d3_04_different_target_different_sha_both_ok` | **正向对照**：不同目标、不同 SHA ⇒ 两作业共存于非终态（重叠窗口） |
| D3-05 | `test_d3_05_mutex_survives_restart` | 重建管理器后目标互斥仍生效（互斥键持久化） |
| D3-06 | `test_d3_06_shared_target_source_reported` | 响应含目标标识（`target`/`target_key`），供人工恢复定位 |

### 8.4 D4 前端展示派生（6，载体 `node --test`）

| 编号 | 用例 | 断言要点 |
|---|---|---|
| D4-01 | `D4-01 manual_check=required 压制成功展示` | `tone=warn`、`showSuccess=false`、文案含「待/确认」 |
| D4-02 | `D4-02 失败后续阶段补 SKIPPED` | P5 FAIL ⇒ P6 为 `SKIPPED`；顺序按 `STAGE_ORDER` 而非键序 |
| D4-03 | `D4-03 正常完成仍显示成功（回归）` | `tone=ok`、`showSuccess=true` |
| D4-04 | `D4-04 报告缺失时展示占位而非编造` | `sha256=null`、显示占位符，非 `undefined`/`null` |
| D4-05 | `D4-05 目标与来源 SHA 可展示` | `targetLabel` 含目录名；来源 SHA 长度 64 |
| D4-06 | `D4-06 空值形态不塌成 undefined` | 空 `stages` 补齐 7 行；产物列表恒为数组 |

### 8.5 D5 入参与新鲜度（9）

| 编号 | 用例 | 断言要点 |
|---|---|---|
| D5-01 | `test_d5_01_keep_versions_float_rejected` | `5.7` ⇒ **422**（不得被 `int()` 转成 5 放行） |
| D5-02 | `test_d5_02_keep_versions_string_rejected` | `"10"` ⇒ 422 |
| D5-03 | `test_d5_03_keep_versions_bool_regression` | `true` ⇒ 422（**回归**，现状已 422） |
| D5-04 | `test_d5_04_unknown_fields_rejected` | `output_root`/`source` 等未知字段 ⇒ 422 且**点名** |
| D5-05 | `test_d5_05_stale_gen_rejected_before_job` | 陈旧 GEN ⇒ 建单前 `IMPORT_STALE`(409)，走真实 `check_import_freshness` |
| D5-06 | `test_d5_06_stale_rejection_has_zero_side_effects` | 被拒请求：**零作业目录、零子进程启动** |
| D5-07 | `test_d5_07_list_reports_stale_ineligible` | 列表 `eligible=false` ＋ `reason_code=IMPORT_STALE` |
| D5-08 | `test_d5_08_list_legacy_ack_vs_eligible` | 无 GEN ⇒ `LEGACY_ACK_REQUIRED` 且不可选 |
| D5-09 | `test_d5_09_list_and_create_agree` | 列表 `reason_code` 与创建错误码**同源一致** |

### 8.6 D6 结果展示契约（5）＋ R 对账（4）

| 编号 | 载体／用例 | 断言要点 |
|---|---|---|
| D6-01 | `test_d6_01_get_field_completeness` | 顶层含 `source`/`report`/`target`，`stages` 为对象形 |
| D6-02 | `test_d6_02_client_ts_types_match_response` | `client.ts` 不再是 `Record<string,string>`，定义 `PtradeStage` |
| D6-03 | `test_d6_03_p5_failure_reported_without_fake_artifacts` | P5 FAIL ⇒ reason 非空、后续 `SKIPPED`、缺失产物 SHA 不编造（**平凡通过，已标注**） |
| D6-04 | **`tsc --noEmit --strict …`** | `deployFollow.ts` 内编译期样本可赋给 `PtradeDeployJob`，**exit 0**（负向对照实测 TS2322/exit 2） |
| D6-05 | **Playwright 隔离页面验收** | 三场景：成功渲染值取自夹具／人工检查压制成功＋缺失占位／创建后首查 503 不重复 POST 且同一 ID 复核 |
| R-01 | `test_r01_manifest_done_while_job_running` | 清单 done 但进程可信仍活 ⇒ 保持 `running` 等待 |
| R-02 | `test_r02_cancel_intent_not_overridden_by_done` | 取消意图不被 manifest done 覆盖 |
| R-03 | `test_r03_manifest_err_does_not_finalize_alone` | 不单凭 manifest err 定终态并放锁 |
| R-04 | `test_r04_manifest_only_record_is_conservative` | 只有 manifest 的孤儿记录 ⇒ 保守恢复态、`intent≠none` |

### 8.7 落点统计与覆盖声明

| 载体 | 编号数 | 实测 |
|---|---|---|
| pytest（`tests/test_web_deploy_ptrade_fix.py`） | **42** | 42 passed |
| `node --test`（`webapp/tests/deploy-follow.test.ts`） | **6**（D4） | 6 pass |
| `tsc --noEmit` | **1**（D6-04） | exit 0 |
| Playwright 隔离验收 | **1**（D6-05） | exit 0 |
| **合计** | **49 ＋ D2-04 拆两例 = 50 个执行单元** | 全通过 |

**必须随表声明的边界（不得省略）**

1. **D2-07 无修前判别力**（防退化例）、**D6-03 属平凡通过**——两例修前即绿，不计入缺陷复现战绩。
2. **D6-05 仅证明隔离页面行为**（渲染/请求编排/交互），**不证明**真实后端连通、代理配置、真实部署执行与真实前后端联调。
3. **真实 8300 未运行**构成**联调证据缺口**，本表不覆盖该缺口，也不以假 API 结果掩盖。
4. D4 的「页面侧」由 D6-05 三场景间接佐证，但**判定主体在 node 层**，二者不重复计数。

---

# 9 · P3 修复验收报告（第 ④ 步：验收）

> 状态：**草案，候本机主人确认（第 ⑤ 步未完成）**。未确认前不得进入第 ⑥ 步双仓推送。

## 9.1 版本绑定

| 项 | 值 |
|---|---|
| 设计基线 | `P3-FIX-PLAN-v6.md`，86,085 B，SHA-256 `f3637e85…6d11322` |
| 实施台账 | 本文件 `P3-IMPL-RECORD.md`（§1–§9） |
| 开工授权 | 2026-12-06「授权：按 v6 范围开工」 |
| 验证窗口授权 | 2026-12-07，仅 `vite preview`／仅回环／端口 9527／本轮结束即关 |
| 冻结锚 | `p3-strictify/anchor/manifest-after.json`，106 文件，开工复核 **106 未变 / 0 变更 / 0 缺失** |

## 9.2 变更清单（指纹采样时刻 2026-12-07 00:56:22，size 与 SHA 同刻齐打）

**A. 计划修改 6 件 —— 实际修改 5 件**

| # | 文件 | 改前 B | 改后 B | 改后 SHA-256 |
|---|---|---|---|---|
| 1 | `quantstudio/web/jobs/ptrade_deploy_child.py` | 6,436 | **8,567** | `d3b95366…946e8416` |
| 2 | `quantstudio/web/services/ptrade_deploy_svc.py` | 12,360 | **25,488** | `8a9744ea…498e5027` |
| 3 | `quantstudio/web/api/ptrade_deploy.py` | 3,588 | **5,407** | `ce3fe161…36d8c383` |
| 4 | `webapp/src/api/client.ts` | 14,389 | **15,026** | `fda14bc4…a9bd84ed` |
| 5 | `webapp/src/pages/DeployPage.vue` | 10,395 | **12,779** | `211178df…7bb0d2aa` |
| 6 | `tests/test_web_deploy_ptrade.py` | 6,205 | **6,205（未改）** | `d675afcc…12cf5a`（与基线**逐位一致**） |

**第 6 件未改动的说明（如实申报）**：v6 曾把该文件 L74／L98 两行计入「本批最小适配白名单」。实际实施后**无需改动**——基线四例在全新契约下仍全绿（纯增益成立），故该两行保持原样。**这是优于计划的结 果，但属「计划项目未发生」，须在验收前明确记录，不得当作已完成条目。**

**B. 计划新增 4 件 —— 全部落地**

| # | 文件 | B | SHA-256 |
|---|---|---|---|
| 7 | `tests/test_web_deploy_ptrade_fix.py` | **68,155** | `38fbeb96…5feef20` |
| 8 | `webapp/src/pages/deployFollow.ts` | **7,973** | `74450e2e…5784ca0` |
| 9 | `webapp/tests/deploy-follow.test.ts` | **6,733** | `f229a516…c994e13e1` |
| 10 | `webapp/tools/verify_deploy_follow.py` | **18,610** | `a81d64cf…93cbc6a7` |

**写域合规**：修改文件全部落在 106 件冻结锚内；新增文件全部落在计划指定的 4 个路径；**未新建第 5 个新文件**（D6-04 样本内嵌于第 8 件，原因见 §S1.7）。

## 9.3 六项缺陷闭环

| 项 | 缺陷 | 修复落点 | 证据 |
|---|---|---|---|
| P3-1 | 必需集由「文件恰好存在」自证，缺件静默跳过 | `child.py` 必需集判定＋`ARTIFACT_INTEGRITY_FAILED` 优先于业务 PASS；`svc.py` 只读完整性视图 | D1 组 7/7 |
| P3-2 | 取消被后续写入覆盖；无人工检查态；超时后进程脱管 | 意图优先＋终态守卫＋阶段分档＋恢复索引＋身份三验＋terminate→kill 升级 | D2 组 13/13 |
| P3-3 | 同目标不同内容被放行（双写者） | 子进程与内核共用 `safe_dir_name`；双条件互斥（target_key 新增 ＋ SHA 保留） | D3 组 6/6；修前 `DID NOT RAISE` |
| P3-5 | `5.7` 被 `int()` 转成 5 放行；建单不查新鲜度；列表与创建双源 | L0–L5 分层校验；建单前真实 `check_import_freshness`；列表同源 `reason_code` | D5 组 9/9 |
| P3-6 | 后端 `stages` 为对象形，前端按 `Record<string,string>` 消费 ⇒ 失败原因显示不出 | 视图顶层补 `source/report/target`；`client.ts` 定义 `PtradeStage` | D6-01/02 ＋ 页面场景 |
| P3-4 | 缺展示派生层，规则散落模板 | 新增 `deployFollow.ts`（纯函数，派生与渲染分离）＋ 页面接线 | D4 组 6/6；D6-04 exit 0 |

## 9.4 验收证据

| 载体 | 编号 | 实测 | 命令 |
|---|---|---|---|
| pytest 新测试 | 42 | **42 passed** | `pytest tests/test_web_deploy_ptrade_fix.py` |
| pytest 基线 | 4 | **4 passed**（全程零衰减） | `pytest tests/test_web_deploy_ptrade.py` |
| `node --test` | 6 | **6 pass / 0 fail** | `node --test tests/deploy-follow.test.ts` |
| `tsc --noEmit` | 1 | **exit 0**（负向对照 TS2322/exit 2） | `tsc --noEmit --strict --target ES2022 --module ESNext --moduleResolution bundler --skipLibCheck src/pages/deployFollow.ts` |
| build | — | **exit 0**，60 模块，dist 3 文件 / 169,392 B | `npm run build` |
| 隔离页面验收 | 1 | **PASS / exit 0** | `python webapp/tools/verify_deploy_follow.py --base-url http://127.0.0.1:9527/deploy` |

**编号映射**：见 §8（49 编号逐条对应用例名，用例名取自 `pytest --collect-only` 实测采集值）。

## 9.5 未覆盖项（本批缺口，不得由上述证据掩盖）

| # | 缺口 | 性质 |
|---|---|---|
| 1 | **真实后端 8300 未运行** ⇒ 真实前后端联调未验 | 环境／权限；假 API 验收**不覆盖**此项 |
| 2 | 代理配置（`/api` → 8300）未在真实链路验证 | 同上 |
| 3 | 真实部署执行（内核写盘、备份、归档、回滚）未在本批触发 | 本批为 Web 层修复，未执行真实部署 |
| 4 | R-2／R-3（独立立项项）与本批无关，另行立项 | 已按主人裁定写入 v6，未实现 |
| 5 | 丙（解除入口）独立立项，本批仅保证「无解除入口」不被误用 | 同上 |
| 6 | `PTRADE-MANUAL-UNBLOCK-SOP.md` **未创建**（v6 §7.4 要求） | 文档缺口，待补 |

## 9.6 实施期自查纠错（全部为自查发现，非测试变绿后倒推）

| # | 错误 | 性质 | 处置 |
|---|---|---|---|
| 1 | 必需集计数规则回溯判旧清单失败，**打破基线** | 行为回退 | 收窄为「仅对声明 `required_artifacts` 的清单生效」 |
| 2 | `_alive` 只认 cmdline 关键词 | 判据过严 | 改为 pid → `create_time`（1s 容差）→ 兜底 cmdline |
| 3 | D1-04 篡改后才算 SHA | 夹具自证 | 改为「先登记 SHA、再篡改」 |
| 4 | D3-01 断言不存在的 `backup.source_dir` | 测试虚构字段 | 改为断言 `backup.dir` 形态 ＋ 已捕获旧产物 |
| 5 | 进程替身 `wait()` 超时返回 `None`（真实为抛 `TimeoutExpired`） | 夹具语义失真 | 改为与 `Popen` 一致 |
| 6 | D3-02 用 Windows 非法字符当目录名 | 夹具预置错 | 改为原始名经 `--name` 注入 |
| 7 | 曾把「53 例」与编译检查相加 | **口径失实** | 更正为「52 测试 ＋ 1 编译检查」，二者不相加 |
| 8 | 曾把 P3-6 记为「完成」 | **完成度失实** | 更正为「页面展示未落地」，页面验收通过后才改口 |

## 9.7 候确认事项（第 ⑤ 步）

请主人逐项确认：

1. **是否接受 9.5 中的 6 项未覆盖**（尤其第 1 项真实联调缺口，本批不做）。
2. **第 6 件文件未改动**是否符合预期（计划写「2 行白名单」，实际未发生）。
3. **D2-07（防退化）与 D6-03（平凡通过）**是否接受「修前即绿、不计入缺陷战绩」的分类。
4. 是否要求补齐 `PTRADE-MANUAL-UNBLOCK-SOP.md` 与 R-2/R-3/丙 的立项登记后，再进入第 ⑥ 步。
5. 第 ⑥ 步（双仓推送）**尚未执行**，等待明确确认。

**当前状态：验收草案已出，等待主人口头或书面确认；未获确认前不推送、不改历史、不动冻结锚。**

### S2 · 最小实现（按 §2 逐项）

顺序：P3-1 必需集 → P3-2 取消与恢复 → P3-3 目标目录与互斥 → P3-5 入参与新鲜度 → P3-6 展示契约 → P3-4 前端

### S3 · 前端（`deployFollow.ts` ＋ `deploy-follow.test.ts`）

`node --test` 已实测可跑 `.ts`（exit 0 / pass 1）；**项目内模块导入兼容性尚未验证**，须在写大量测试前先验证。

### S4 · 页面级（`verify_deploy_follow.py`）

chromium 已实测可启动（`LAUNCH_OK` / 2.8s）；**隔离测试服务启动方式未验证**。

---

## 5 变更纪律（实施期间持续有效）

1. **写域固定 10 件**：6 改（测试文件仅两行）＋ 4 增；任何越界即停并申报。
2. **不改内核**（`deliver.py`／`runner.py`／`artifact_manifest.py`／`job_contract.py`）；`TARGET_MISMATCH` 不入表。
3. **不改 `production_readonly` 语义**；**不做 Git 操作**；**不新增依赖**。
4. 每完成一项即在本文件记读数（命令／退出码／结果／时刻），**不以「已完成」代替证据**。
5. **R-2/R-3/§7.3 解除入口/R-4/R-5 均不在本批实施**，只登记。
6. 发现必须越界才能推进时：**暂停该路径**并提方案变更确认，不自行扩域。

## 6 实施前风险核验结果

### S0.1 · 前端模块制式（已核验）

| 项 | 实测 |
|---|---|
| `webapp/package.json` `type` | **`module`**（ESM） |
| `webapp` 根目录文件 | `index.html`、`package-lock.json`、`package.json`、`vite.config.ts` |
| `tsconfig*.json` / `jsconfig*.json` | **全仓零命中**（webapp 与仓库根均无） |

**影响**：Vite 用 esbuild 只转译不做类型检查；因此仓库**从未有类型检查环节**。

### S0.2 · D6-04 `tsc --noEmit` 可行性（已实测，**不扩写域**）

| 探针 | 命令 | 结果 |
|---|---|---|
| tsc 本地可用 | `npx --no-install tsc --version` | **Version 5.6.3**（devDeps 已装，**未联网**） |
| 无 tsconfig 正向 | `tsc --noEmit --strict --target ES2022 --module ESNext --moduleResolution bundler <file>` | **exit 0**（通过） |
| 无 tsconfig 负向对照 | 同上，故意 `{ job_id: 123 }` | **error TS2322** ／ **exit 2** |

**结论**：
1. **D6-04 可执行，无需新增 `tsconfig.json`** ⇒ **不扩大 10 件写域**；
2. 负向对照确实失败，**不是伪类型检查**；
3. 固定命令形态（写入测试脚本时照抄）：
   `npx --no-install tsc --noEmit --strict --target ES2022 --module ESNext --moduleResolution bundler <被测文件>`
4. `npm warn Unknown env config "manage-package-manager-versions"` 属环境噪声，**不影响退出码判定**。

### S0.3 · 其余两项待验证

| 项 | 风险 | 验证时机 |
|---|---|---|
| 项目内 `.ts` 模块导入在 `node --test` 下是否兼容 | 探针只证明**简单 TS** 可跑；ESM ＋ 项目内相对导入未验 | 写 `deploy-follow.test.ts` **之前** |
| Playwright 隔离测试服务如何启动 | 浏览器可启动 ≠ 页面可测 | 写 `verify_deploy_follow.py` **之前** |
| 框架层请求解析实际顺序 | 不能仅凭 `_guard()` 位置推断 | P3-5 实施时以实际响应断言核验 |
