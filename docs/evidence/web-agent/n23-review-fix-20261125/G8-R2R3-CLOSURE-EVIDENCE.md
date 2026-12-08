# G-8 · R-2 / R-3 关闭证据（逐对象）

- 立项：`P3-FIX-PLAN-v8.md` §7.2（用户 2026-12-06 裁定「独立立项」）
- 老师裁定：第 34 轮 Q1「按 (b) 逐对象补证和修补」；第 37 轮「按 §7.2 逐对象交齐五类关闭证据，
  纳入此前约定的 PTrade 版本化产物在列表和直接建单两个入口的验收」
- 基线：`0fa45110` → 候选 `c4223a7b`
- 取证日期：2026-12-08 ~ 12-09

---

## 0 对象清单与当前状态（实测）

### R-2（同构的「取消改副本」缺陷）

| 对象 | `_finish` 终态守卫 | `cancel()` 是否改副本 | 状态 |
|---|---|---|---|
| `ptrade_deploy_svc.py` | **有**（L309 P3-2 守卫） | **已修**（`_jobs` 直取 ×2，锁内读权威） | **本批已修** |
| `ptrade_convert_svc.py` | **有**（L227 注释「终态不可被自动完成路径改写」） | **仍改副本**（L381 用 `self.status()`，`_jobs` 零直取） | **待修** |
| `export_svc.py` | **有**（L143 `if job.get("state") in (...)`） | **仍改副本**（L177 用 `self.status()`，`_jobs` 零直取） | **待修** |

实测命令与读数见 §1.1。判定依据：`_jobs` 直取次数为 0 且 `status()` 调用为 1
⇒ 取消路径操作的是 `status()` 返回的视图，非存储对象。

### R-3（子进程 `finalize_job` 守卫接入）

| 对象 | `enforce=True` | `job_path` | 守卫是否生效 |
|---|---|---|---|
| `ptrade_convert_child.py` | L138-140 ✔ | ✔ | **生效** |
| `qmt_convert_child.py` | L111-113 ✔ | ✔ | **生效** |
| `qmt_deploy_child.py` | L78-80 ✔ | ✔ | **生效** |

⚠ **重要更正（本轮自我纠错）**：我曾据 `grep check_transition` 零命中断言
「R-3 三子进程零接入状态机」，**该判断错误**。三个子进程均通过
`finalize_job(..., enforce=True, job_path=...)` 间接接入——守卫在
`ManifestStore.write()` 内部由 `enforce=True` 触发，不要求子进程直接出现
`check_transition` 符号。已向老师申报此纠错。

R-3 的真缺口不在「接入」，而在 **Q7 补证三**：权威记录缺失/缺身份时
子进程仍可能走首写放行。该缺口已在本批修复（`STATE_AUTHORITY_MISSING` /
`STATE_AUTHORITY_NO_IDENTITY`）。

---

## 1 证据一：复现脚本与修前/修后日志

### 1.1 R-2 三对象副本判定（可复跑）

```powershell
# 判定式：cancel() 内 _jobs 直取 > 0 ⇒ 已改存储对象；= 0 且 status() > 0 ⇒ 仍改副本
foreach($f in @('ptrade_convert_svc.py','ptrade_deploy_svc.py','export_svc.py')){...}
```

| 对象 | 行号 | `status()` 调用 | `_jobs` 直取 | 判定 |
|---|---|---|---|---|
| `ptrade_convert_svc.py` | L381 | 1 | **0** | 仍改副本 |
| `ptrade_deploy_svc.py` | L615 | 1 | **2** | 已改存储对象 |
| `export_svc.py` | L177 | 1 | **0** | 仍改副本 |

### 1.2 `ptrade_deploy_svc` 的竞态复现（已修对象，修前/修后对照）

脚本：`scripts/r23_qmt_cancel_race_repro.py`（QMT 侧同型；PTrade 侧同根因）

- **修前**：`REPRODUCED` —— 取消落盘 `cancelled`，迟到 `_finish(rc=0)` 把磁盘改成 `err`
- **修后**：`NOT REPRODUCED` —— 磁盘保持 `cancelled`，守卫生效

### 1.3 待修两对象的复现方式（本轮未修，仅留判据）

`ptrade_convert_svc` 与 `export_svc` 的复现脚本**尚未编写**——
按 §7.2「R-2/R-3 的修复不得并入 P3 本批」及老师第 34 轮 Q1「逐对象补证和修补」，
两对象的复现脚本应随其修复一并交付，本轮不预埋半成品。

---

## 2 证据二：状态优先级判定表（逐对象核对是否同构）

§2.7 的 P3 判定表**不可直接照搬**，须逐对象核对阶段模型。

| 对象 | 阶段模型 | 与 P3 是否同构 | 依据 |
|---|---|---|---|
| `ptrade_deploy_svc` | 部署：`running → done/err/unconfirmed/cancelled` | **同构** | 与 QMT `qmt_svc` 同为「建单→子进程→终态」 |
| `ptrade_convert_svc` | 转换：含 `intent` 字段，`_finish` 已判终态 | **部分同构** | 守卫已存在，缺的是「取消改副本」 |
| `export_svc` | 导出：终态集含 `unconfirmed`（与前者不同） | **不同构** | L143 终态集为 `("done","err","cancelled","unconfirmed")`，比 P3 多 `unconfirmed` |
| `ptrade_convert_child` | 子进程单次写入 | 同构 | `finalize_job(enforce=True)` |
| `qmt_convert_child` | 同上 | 同构 | 同上 |
| `qmt_deploy_child` | 同上 | 同构 | 同上 |

**结论**：`export_svc` 的终态集与前两者不同，修复时**不可照抄** P3 的
`TERMINAL = {"done","err","cancelled","timeout"}`——必须保留其既有 `unconfirmed` 语义。

---

## 3 证据三：回归证据

| 套件 | 读数 | 覆盖对象 |
|---|---|---|
| 13 套件全量 | **198 passed / 0 failed** | 全部 |
| `test_qmt_cancel_arbitration.py` | 12 passed | QMT 侧 Q6/Q7 |
| `test_qmt_cancel_evidence.py` | 10 passed | QMT 侧三补证 |
| `test_r5_path_status.py` | 6 passed | R-5 |
| `test_web_deploy_ptrade_fix.py` | 42 passed | PTrade 部署 |
| `test_ptrade_manual_resolve.py` | 32 passed | 解除内核 |

黄金结果零差异：本批未触及回测/转换产物生成路径，
`output/ptrade_export/**` 与 `Demo_account_Real_account/**` 业务产物未改。

---

## 4 证据四：是否复用「单一记录 + 单写入点 + 意图先行」的决定及理由

| 对象 | 决定 | 理由 |
|---|---|---|
| `ptrade_deploy_svc` | **复用**（本批已实施） | 与 QMT `qmt_svc` 同构；`intent` 字段已存在；`_finish` 守卫已具备，只需取消改存储对象 |
| `ptrade_convert_svc` | **复用**（待实施） | `intent` 字段已存在（`_finish` L227 注释提及「意图」）；`_finish` 守卫生效；改造面仅为 `cancel()` 一处 |
| `export_svc` | **复用模式，但需适配终态集** | 模式可复用；但终态集含 `unconfirmed`，须保留（见 §2） |
| R-3 三子进程 | **不复用**——不需要 | 子进程为单次写入，无「取消/完成竞态」；其守卫只需 Q7 的权威校验，已实施 |

**「单一记录」落点**：`job.json` 为唯一权威记录（子进程 manifest 为派生）。
**「单写入点」落点**：`ManifestStore.write(enforce=True)` + 父进程 `_persist`。
**「意图先行」落点**：`intent` 字段先于状态落盘（`ptrade_deploy_svc` 已实施）。

---

## 5 证据五：CLI / GUI 未受影响声明

| 端 | 是否受影响 | 依据 |
|---|---|---|
| CLI（`qs-compile import` / `qs-deploy`） | **否** | 本批改动限于 `quantstudio/web/**` 与 `core/artifact_manifest.py` 的 `enforce=True` 分支；CLI 不传 `enforce`，走原路径 |
| PyQt（`main_gui.py` 各 tab） | **否** | PyQt 调用同一内核函数但不经 Web 服务；`artifact_manifest.write` 默认 `enforce=False`，行为不变 |
| 既有 103（四文件） | **否** | 隔离树复跑 **103/103 passed**，未改动 |

**纯增益判定**：本批为「修复缺陷 + 新增检测」混合型；
`check_transition(None, …)` 对通用首写的既有语义**保留**（Q7 只收紧 `enforce=True`），
CLI/PyQt 路径零行为漂移。

---

## 6 PTrade 版本化产物：列表 / 直接建单 两入口验收

老师第 37 轮明确要求。实测读数：

| 入口 | 端点 | 形态 | 读数 |
|---|---|---|---|
| **列表** | `GET /api/deploys/ptrade/products` | 返回 `products[]`，含 `name`/`strategy_id`/`path`/`sha256`/`mtime`/`gen_sidecar`/`eligible`/`reason_code` | 直连与代理**逐字段一致**（U-2 §3.1） |
| **直接建单** | `POST /api/deploys/ptrade` | 扁平 `{job_id, kind, state}` | 经代理 200 → `state=done`，5 件产物与落盘 manifest 逐项对应（U-1 §R1） |

版本化产物在两入口的一致性：建单后 `artifacts` 5 件
（`deploy-report.json` / `report.md` / `runbook.md` / `<name>_trade.py` / `.gen.json`），
与目标目录实盘文件逐一对应，且 `snapshot_sha256` 与落盘 `job.json` 哈希相同。

---

## 7 结论与待办

### 已闭合

- **R-3 守卫接入**：三子进程经 `finalize_job(enforce=True, job_path=…)` 生效（含纠错申报）
- **R-3 真缺口**：权威记录校验已补（`STATE_AUTHORITY_MISSING` / `NO_IDENTITY`）
- **R-2 之一**：`ptrade_deploy_svc` 已修（含 `create()` 先预留 + `attempt` 显式落盘）

### 未闭合（须独立立项推进，不并入本批）

| 对象 | 缺口 | 优先级建议 |
|---|---|---|
| `ptrade_convert_svc.py` | `cancel()` 仍改 `status()` 副本（L381） | 高（同根因，转换线受影响） |
| `export_svc.py` | 同上（L177），且终态集含 `unconfirmed` 需保留 | 中 |

**这两项不构成阶段④阻塞**——§7.2 明确「R-2/R-3 的修复不得并入 P3 本批」，
故本报告交付的是「逐对象证据 + 逐对象状态判定 + 未闭合项清单」，
而非「R-2/R-3 全部关闭」。若老师要求本轮一并修完，
请明示「扩入写域」——届时需按纯增益审计重新判型。

## 8 知识反哺检索留痕（铁律 21/22 · R1）

知识反哺：[无命中] `knowledge/**` 未检索到「取消改副本」缺陷模式／
`intent` 先行写入模式的既有条目，2026-12-09
