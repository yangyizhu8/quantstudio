# `RFP-M2-004`（`M2-S3` / `OI-03` / `T5`）Step ④ 验收报告（`ptrade_deploy_svc` 跨进程 L2 锁与 `cancel()` 落盘时序修复）

| 属性 | 值 |
|---|---|
| 提案编号 | `RFP-M2-004`（对应 `spec.md v1.0 ACTIVE §4.2 / §6.1 / §8 M2`、`M2-S3`、台账 `OI-03`、移交任务 `T5`） |
| 流程阶段 | **Step ④ 验收报告（待审核会话复核放行 Step ⑤；尚未合并 `main`、尚未 `push`、未写交易仓）** |
| 隔离分支与基点 | `rfp-m2-004-m2-s3-ptrade-deploy-l2-lock`（基于 `430bdea10c8c33dba899eab355d4682e4a5c7fa2`） |
| 代码提交（Commit A / Commit A2） | Commit A = `d93655f89e3399d5bf784bb66f62cf785c850b76`；Commit A2（单点豁免与 `v1.3`）= `cd65322f812ac8aeb1b748cf0b42bc0a4803b492` |
| Layer 1 处置口径 | **Layer 1 复用（不重跑）**（依据 `2026-12-16 15:50` 裁定 2：`430bdea1` 未变、同解释器 `Python 3.11.9 / pytest 8.4.2`、已核 3 件 L1 工件原样入清单并附原始采样时刻） |
| 本轮知识反哺（`R4`） | 本轮沉淀：`N/A`（理由：本轮系按既定 `D4=选型A` 补齐 `ptrade_deploy_svc` 跨进程 L2 锁与三段式取消时序，复用了既有 `ManifestStore`/`LockScope` 协议，未新增跨策略通用新缺陷族条目） |
| 铁律 20 口径声明 | 本次交付仅限 Python 侧 `ptrade_deploy_svc` 与对应测试，不含 `.rs` 或 Python↔Rust 语义对齐；**严格不宣称已满足项目铁律 20** |
| 日期 | `2026-12-16`（北京时间） |

---

## 一、Step ③ 审核条件（`C1`/`C2` + 2 条建议）与 `15:50` 两问裁定闭环对照

| 来源 / 编号 | 要求与根因摘要 | 闭环实现与验证结果 | 状态 |
|---|---|---|---|
| **Step ③ `C1`** | 原设计 `v1.1 §5.1` 将 `T5-09`/`T5-10`/`T5-11` 标为 `须全绿`，与基点实际 `14F/2P` 不符 | `v1.2 §5.1`/`§5.2` 将 `T5-09`–`T5-11` 改标为`修前必红（新行为）`，如实记 `14 failed, 2 passed`（`11` 预期缺陷红 + `3` 新行为红），并在本报告如实披露 | `CLOSED`（`pre-fix-red-recheck` 实证 `14F/2P`） |
| **Step ③ `C2`** | `_recover()` 在 `__init__` 内两处 `with self._job_lock(jid):`（`svc:548, 560`）未捕 `LockTimeoutError`，外部长持锁将致 Web 启动崩溃 | `ptrade_deploy_svc.py` 两处均包 `try ... except LockTimeoutError` → `logger.warning` 跳过且零改被锁 `job.json`、继续恢复其余作业；`T5-13` 第 3 段实测覆盖 | `CLOSED`（`T5-13` 通过） |
| **Step ③ 建议 1** | `create()` `spawn` 失败清理 `except LockScopeError: pass` 吞锁错可能留下 `running` 预留记录 | `ptrade_deploy_svc.py:295-296` 增补 `logger.warning("create spawn-failed cleanup lock error for %s: %s", job_id, exc)`，并于本报告 §二登记为已知并发项 | `CLOSED`（已记录已知项） |
| **Step ③ 建议 2** | `_monitor()` 与 `cancel()` 阶段 ② `proc.terminate()` 未捕 `OSError`，抛错会跳过阶段 ③ | `_monitor()`（L351–354）与 `cancel()`（L812–815）均单独包 `try: proc.terminate() except OSError: pass`，确保继续 `wait()` 与阶段 ③ 收口 | `CLOSED` |
| **15:50 裁定 1（`test_d2_04b` 单点豁免）** | `tests/test_web_deploy_ptrade_fix.py:988` 仅等 `proc.kill_calls >= 1`，未等 `_monitor` 阶段 ③ L2 落盘（Windows `FileLock`+落盘实测约 `8.23ms`），致 `2/10` 通过 | 在 L988 后**仅增 1 行** `_wait(lambda: mgr.status(jid).get("exit_code") == -9 and mgr.status(jid).get("manual_check") == "required", 6.0)`，**原三断言一字未改**；设计升 `v1.3` 记入 `§4.1`/`§4.2`/`§5`；修订后 `10/10 PASSED` | `CLOSED`（`10/10` 实测通过） |
| **15:50 裁定 2（Layer 1 复用）** | `430bdea1` 未变且已核 3 件 L1 工件自洽，准予复用 L1（省 ~31 分钟） | 确认 `430bdea1`、解释器 `Python 3.11.9 / pytest 8.4.2` 未变，3 件 L1 工件（含原始 SHA 与采样 mtime）原样入 `MANIFEST` 且未被覆盖，补齐 `pre-fix-red-recheck` 与 Layer 2 全套 | `CLOSED` |

### 已知项与固有过渡态说明（必须留痕）

1. **`create()` 极罕见双重异常已知项（建议 1）**：当 `self.spawn(cmd, env)` 抛出异常且随后回锁 `self._job_lock(job_id)` 触发 `LockScopeError`（如 `LockTimeoutError`）时，系统已由静默吞错改为记 `logger.warning` 并清理内存 `self._jobs` 后上抛原异常；磁盘若因此残留 `state="running"` 的预留 `job.json`，将在下次 `PTradeDeployManager` 重建执行 `_recover()` 时自动收敛为 `recovery_pending`。
2. **`_monitor()` 阶段 ②~③ 约 `8ms` 异步过渡窗固有语义（裁定 1）**：实测 `with self._job_lock(jid)` 持锁 + 读盘 + 原子写盘（`atomic_json`）+ 释放耗时约 `8.23ms`。因此从 `proc.kill()` 触发至阶段 ③ 完成落盘更新 `self._jobs[job_id]` 之前的约 `8ms` 过渡窗内，无锁只读 `mgr.status(jid)` 可能短暂返回阶段 ① 快照（`manual_check="none"`, `exit_code=None`），这是异步监控线程遵循 L2 磁盘权威与无锁 `status()` 契约的固有语义，非缺陷。
3. **主仓未跟踪设计文档提醒**：主仓 `D:\miniQMT策略实盘\QuantStudio\docs\m2-s3-ptrade-deploy-l2-lock-and-cancel-design.md` 当前与 Commit A2 Blob 逐字节一致（`48,178 B` / `10236218...`），Step ⑤ 合并 `main` 时须按流程一并纳管，不得留双份。

---

## 二、Commit A + Commit A2（`430bdea1..cd65322f`）变更范围与 Git Blob 指纹

> 严格遵守范围红线：**零修改除以下清单外的任何生产源码、保护文件、`v1.0` 冻结目录、策略源码与 `.rs` 文件；主仓 `main` 保持 `430bdea1` 未合并，交易仓 `1a7549f9` 零写入，未执行 `git push`**。

| 文件路径（纯 LF，0 `\r\n`，无 BOM） | `430bdea1` 旧态 | 终态（Commit A2 `cd65322f`）字节 / 行数 / Git Blob 全 64 位 `SHA-256` | 提交与改动说明 |
|---|---|---|---|
| `quantstudio/web/services/ptrade_deploy_svc.py` | 已跟踪（无作业级 L2 锁） | `42,259 B` / `862` 行 / `3D8F1AF8F7981F820EBD8F097C1B92870CC8B853F3E269B81C78CC91474CE674` | Commit A 唯一生产文件：`L2 LockScope` / `_job_lock` / `_arbitrate` / 三段式 `cancel` 与 `_monitor` / 原子 `create` / `_recover` 超时捕获与 `terminate()` 容错 |
| `tests/test_m2_s3_ptrade_deploy_l2_lock.py` | 不存在（`ABSENT`） | `39,172 B` / `955` 行 / `3FAFE041E1A5FC692F204241E8EFF018E46C6A8EB7CF409CA0097A13A1FC8E58` | Commit A 新增 `15` 类 `16` 项 L2 锁与并发竞态测试（含 `T5-13` 超时跳过分支） |
| `docs/m2-s3-ptrade-deploy-l2-lock-and-cancel-design.md` | 未入库（`ABSENT`） | `48,178 B` / `310` 行 / `10236218EC594FFE8A85BA5CB2922A7E8806C21284B9A0386F7C389D9A6FFBA3` | Commit A2 升 `v1.3`（已同步主仓未跟踪同名文件，包含 `C1`–`C6`、Step ③ `C1`/`C2` 与 `15:50` 两问裁定） |
| `tests/test_web_deploy_ptrade_fix.py` | 已跟踪（`43` 项） | `71,545 B` / `1,545` 行 / `A011CF3E674C6A7ACADEF2520A02646AF6339AC8065061BFF3EFB6FAB883DFA8` | Commit A2 **单点豁免**（仅 `+1 / -0` 行）：`test_d2_04b` L988 后增 1 行有界 `_wait`，原三断言零改 |

- `git diff --stat 430bdea1..cd65322f`：`4 files changed, 1627 insertions(+), 169 deletions(-)`（完整补丁见 `rfp-m2-004-430bdea1-to-cd65322f.diff`）。

---

## 三、`docs/evidence/rfp-m2-004-step4/` 实跑证据汇总（`12` 件 + 本报告 + `MANIFEST`）

| 文件名（纯 LF 无 BOM） | 字节数 | 行数 | 全 64 位 `SHA-256` | 来源与内容摘要（含复用件原始采样时刻） |
|---|---|---|---|---|
| `pre-fix-red-430bdea1.txt` | `29,718` | `580` | `B782F7C3B29EB3A6AB9D33A3A556F8BA2A916B8FF0AD1B85796B7A9A62D3BFC9` | **L1 复用**（采样 `2026-12-16T14:40:32+08:00`）：Commit A 测试集在 `430bdea1` 实测 `14 failed, 2 passed in 50.38s`；确认 `test_web_deploy_ptrade.py` 在 `430bdea1` 不存在（`False`） |
| `pre-fix-red-recheck-430bdea1.txt` | `29,602` | `579` | `FBD0001AE1C749AEB392754B1DBD37D6C6A061DB4C1F6D1D1F153D43766DF61B` | Commit A2 后在临时洁净 LF 树 `_rfp-m2-004-s4-recheck-wt @ 430bdea1` 复核：`14 failed, 2 passed in 50.93s` |
| `d2-04b-stability-10x.txt` | `1,188` | `14` | `C01F25BD2DEAFA1D8447EC06ADC8368FBA9CB7A29374AF819FED13AEE5C00CE0` | Commit A2 下 `test_d2_04b_kill_effective_records_exit` 连续 10 次独立执行：`10/10 PASSED` |
| `checker-worktree-and-head.json` | `2,067` | `91` | `92D534BAD6D944C711A26DAC6BFA855DA350FD0179DAEA69EED47D40929ABB72` | Commit A2 下三端清单机检（`--source worktree` & `--source head`）：均 `all_passed=true`、`144/144 covered`、`uncovered=0` |
| `post-fix-green.txt` | `5,288` | `70` | `E06821F6AA61FCB04568E04CBA0610369D6E9D69693DF8509BDB0DC7F37A252C` | Commit A2 专项 `16 passed in 48.72s` + 在库 5 套既有回归 `132 passed in 36.32s`（含 `test_web_deploy_ptrade_fix` 等） |
| `eiso-layer1-s54.txt` | `6,413` | `130` | `FAD115C3B4B7DEDCAC61CA22759649F4CD9C885AAD38EC56C73AD40CD52DBDB8` | **L1 复用**（采样 `2026-12-16T14:42:14+08:00`）：`430bdea1` `S54`（54 文件）：`1 failed (eb25b467 存量), 754 passed, 12 skipped in 95.39s` |
| `eiso-layer1-430bdea1.json` | `10,858` | `126` | `A2A9F2E615EADB5C92A4B6A4BF281B5D2490AC36D9D660F9B926A61083F59C10` | **L1 复用**（采样 `2026-12-16T15:13:00+08:00`）：`430bdea1` 全量 `5,527` 项（`5343P / 95F / 16E / 73S`，`1846.05s`） |
| `eiso-layer2-s54.txt` | `6,412` | `130` | `48560E3142F64C92A19111D1D42A2F135454A067178AFBF53D641DB12C573355` | Layer 2（`cd65322f`）`S54`（54 文件）：`1 failed (eb25b467 存量), 754 passed, 12 skipped in 120.10s` |
| `eiso-layer2-cd65322f.json` | `11,235` | `139` | `5F1CD029967A58A3CB058D75132D1C0117A76247B9D52184DC0B728F8CCB5BC2` | Layer 2（`cd65322f`）全量 `5,543` 项（`5359P / 95F / 16E / 73S`，`2395.67s`；`net_added=0, fixed=0`） |
| `pip-freeze-l2.txt` | `8,416` | `432` | `12555ACEC9FA7D346591CAD7F18BE1ABAD696079BFD4116EA95D82BDEF3A068E` | `432` 包 `OI-19` 配方原件（二次运行自校验一致，`normalized_sha256: 62024762...F685A8F`） |
| `eiso-env-eval.json` | `1,592` | `38` | `FBAC5C6DBF199C67167F969F21466B7E30CC1E475A2340D7F3F7A18E593D11BD` | `Python 3.11.9`、`pip_freeze` 匹配、`core_autocrlf=true`、`env_signature_ok=False` 与双口径评估 |
| `rfp-m2-004-430bdea1-to-cd65322f.diff` | `127,858` | `2,034` | `B98A13C6B468A6FF1D1C344DDCC60D69815DFFD5BBFA53F96785C83D8EDB4935` | `git diff 430bdea1..cd65322f` 完整补丁（4 文件） |

---

## 四、`E_iso` 双层回归、`pre-fix-red` 分项披露与环境豁免口径

> **严谨口径声明**：全量 `pytest` 存在既有 `95` failed + `16` errors，`S54` 存在 `1` 例基线 `eb25b467` 遗留失败——**本报告严禁宣称「全量全绿」**。真实结论为：**与本轮 Commit A + A2（`430bdea1..cd65322f`）相关的新增失败为 `0`（`Fail(L2) \ Fail(L1) == ∅` 且 `Error(L2) \ Error(L1) == ∅`）**；新增 `16` 项 `test_m2_s3_ptrade_deploy_l2_lock.py` 用例全部 `PASSED`（`5,343 → 5,359`）。

1. **修前反证精准构成（`14 failed, 2 passed`，符合 `C1` 口径）**：
   - `11` 项预期缺陷红：`T5-01`、`T5-02`、`T5-03`、`T5-05`、`T5-06b`、`T5-07`、`T5-08`、`T5-12`、`T5-13`、`T5-14`、`T5-15`；
   - `3` 项新行为/锁保护红：`T5-09`（`resolve()` L2 锁串行）、`T5-10`（多线程新锁压测与收敛断言）、`T5-11`（`_arbitrate` legacy 无 `attempt` 守卫与 `late_completion.jsonl`）；
   - `2` 项基线通过：`T5-04`、`T5-06a`；
   - 且实测核明 `tests/test_web_deploy_ptrade.py` 在 `430bdea1` 未入库，故在库关联回归集合为 `5` 套（`132` 项）。

| 层级 | `S54` 硬门（54 实存文件） | 全量执行数（`--ignore` 2 缺失候选） | `passed` | `failed` | `errors` | `skipped/xfailed` |
|---|---|---|---|---|---|---|
| **Layer 1（复用）**（`430bdea1`） | `754 passed, 1 failed, 12 skipped`（`95.39s`） | `5,527` | `5,343` | `95` | `16` | `73` |
| **Layer 2**（`cd65322f`） | `754 passed, 1 failed, 12 skipped`（`120.10s`） | `5,543`（`+16` 新单测） | `5,359`（`+16`） | `95`（`+0`） | `16`（`+0`） | `73`（`+0`） |

2. **`S54` 唯一失败归因与全量忽略口径**：
   - `S54` 在 L1 与 L2 均仅失败同一条 `tests/test_delivery_stats.py::test_sync_config_and_preloaded_cost[SPEC-T3-OBS-001-scope-and-overhead]`（他线 `eb25b467` 存量）；
   - 全量命令行保留统一口径 `--ignore=tests/test_consume_whitelist_guard.py --ignore=tests/test_qmt_align_check.py`；
   - 隔离运行全程使用 `QS_FM_EXPORT=0`、`QS_ONDEMAND_EXPORT=0`、`QUANTSTUDIO_DATA_ROOT=<tmp>`，核验工作树 `data/fm_export` 与 `data/qs_export` 均未产生。

3. **`pip_freeze` 与环境签名双口径（`eiso-env-eval.json`）**：
   - 解释器 `Python 3.11.9` / `pytest 8.4.2`；`pip_freeze` 共 `432` 包，`normalized_sha256 = 620247621FA4E6DDA6B4D415C1F86D3826FD2008298E9C4C4A3E37D40F685A8F` 与 `OI-19` 固定基准 `PIP-FREEZE-20261210-R15.txt` 逐位匹配（二次运行自校验通过）；
   - 因共享系统 `.git/config` 为 `core.autocrlf = "true"`，原生门禁如实记录 **`env_signature_ok = False`** 与 **`eiso_gate_raw.unwaived_verdict = False`**；因 L1/L2 隔离树均按 `-c core.autocrlf=false -c core.eol=lf` 检出且全部代码与证据文件的 Git Blob 与磁盘字节实测均纯 LF 无 BOM、`net_added = 0`，豁免验收门禁为 **`eiso_gate_waived.waived_acceptance = True`**。
