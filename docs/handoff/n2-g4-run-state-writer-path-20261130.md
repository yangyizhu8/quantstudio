# G4：`run_state` 实际写入路径与调用方（只读定位）

- **作答轮**：round39-live（block_id `800f051ccee4e9d8`），动作 `N2.R39.run-state-writer-path`
- **判据**：`docs/handoff/dispatch-rule29-20261130-round39-live-fa4737b1/handoff.json#/outgoing/1`；`review-actions.json#/actions/27`；任务卡 `N2-SENTINEL-DAILY` r2／G4
- **编制时刻**：2026-11-30 11:05 +08:00
- **边界**：只读代码与日志。生产、Git、启停、排程、外发**沿各自原门**，本轮未触。

---

## 一、文件指纹（本轮所引全部据文件，均为当前盘上实测）

| 文件 | 大小 | **sha256** |
|---|---|---|
| `quantstudio/pipeline/daemon_lifecycle.py` | **76,397 B** | **`d7b704329498057ad52a6a7914b1f2fc52b69eb1f0fba368c79b2c90e4086c4e`** |
| `quantstudio/pipeline/writers.py` | **163,092 B** | **`ec13bb261df182114a467b0748edc32494ad78ee2913c6a713eaa2d50b383a5d`** |
| `quantstudio/pipeline/daemon.py` | **282,021 B** | **`d8a3a9b7bf98d3d6e50570235648ae4b48b49fa067716c1e4bc2f5bdd7178814`** |
| `data/daemon_run_state.json` | 8,482 B | `6577807d1073eee6…`（前 16 位，R36/R37 已引） |

> 采集时刻 2026-11-30 10:50–11:00 +08:00，单次命令内 size/sha 同刻齐打。

## 二、写入路径（G4 主问）

### 2.1 路径定义

`quantstudio/pipeline/daemon_lifecycle.py:52-53`
```python
def daemon_run_state_path() -> Path:
    return _data_root() / "daemon_run_state.json"
```

### 2.2 唯一写入函数

`quantstudio/pipeline/daemon_lifecycle.py:221-254`
```python
221 def write_run_state(**fields):
222     """原子写 run_state（合并已有字段）。
...
236     path = daemon_run_state_path()
237     current = read_run_state() or {}
238     current.update(fields)              # ← 合并语义：只覆盖传入键，其余保留
239     try:
240         from quantstudio.pipeline.writers import write_retry_stats
241         current["write_retry"] = write_retry_stats()
...
249         from quantstudio.pipeline.writers import watermark_decouple_stats
251         current["watermark_decouple"] = watermark_decouple_stats()
254     _atomic_write_json(path, current)   # ← 原子写落盘
```

**语义要点**：
- **合并写**（`current.update(fields)`）——这就是 `run_state` 里出现「旧轮次字段残留」的机理（`quality_audit.elapsed_s=19676.3` 等跨轮不更新）；
- 三个观测块（`write_retry` / `write_scope` / `watermark_decouple`）由 `try/except: pass` 包裹，**取不到就不写**，属只增观测；
- 落盘走 `_atomic_write_json`（原子替换）。

### 2.3 调用方清单（生产代码，`daemon_lifecycle.py` 内 12 处）

| # | 行号 | 写入的字段 | 语义 |
|---|---|---|---|
| 1 | **663** | `skip_reason="skip_weekday"`, `skip_weekday=weekday`, `skip_weekday_date=today_str` | **跳过日自记（对应 11-29）** |
| 2 | 1043 | 轮次开始（`scheduled_date`/`status="running"` 等） | 开轮 |
| 3 | 1084 | `qfq_phase="cycle_started"` | QFQ 阶段 |
| 4 | 1108 | `qfq_phase="begin_failed"` | QFQ 阶段 |
| 5 | **1153** | `success_count`/`failed_count`/`task_summary`/`eligible_task_count`/`attempted_task_count` | **每任务后写计数（对应 11-25 假绿灯）** |
| 6 | 1170 | `qfq_phase="interrupted"` | QFQ 阶段 |
| 7 | 1192 | `qfq_phase="post_ingest_running"` | QFQ 阶段 |
| 8 | 1205 | QFQ 收尾 | QFQ 阶段 |
| 9 | 1248 | `qfq_phase="failed"` | QFQ 阶段 |
| 10 | 1305 | `status="interrupted"` | 中断 |
| 11 | 1345 | 轮次收尾 | 收尾 |
| 12 | 1374 | 轮次收尾 | 收尾 |

另有 4 处**测试**调用（`tests/test_daemon_hold_and_skip_weekdays.py:267,274`、`tests/test_daemon_lifecycle.py:382,389,396`、`tests/test_minutes_write_scope.py:161`），非生产路径。

## 三、两个断点分列（按审核要求，不混同）

### 3.1 11-29 周日跳采 —— 写入链路（**正常**）

**调用链**：`daemon_lifecycle.py` 调度判定 → `write_run_state(skip_reason=...)` → `_atomic_write_json`

`daemon_lifecycle.py:653-668`（**核心段**）：
```python
653  # §7-1（裁定 P1）：跳过日整体抑制 —— 含上面的 pending_rerun 补跑分支。
654  # 星期口径沿用旧实现（daemon.py:2136 `now.weekday()`）：0=周一 … 6=周日。
655  # 抑制事实写入 run_state（skip_reason=skip_weekday），使「当日为何未跑」可审计；
656  # 每个跳过日只写/记一次，避免每 tick 刷盘刷日志。
657  weekday = now.weekday()
658  if should_run and weekday in skip_weekdays:
659      should_run = False
660      _skip_state = read_run_state() or {}
661      if not (_skip_state.get("skip_reason") == "skip_weekday"
662              and _skip_state.get("skip_weekday_date") == today_str):
663          write_run_state(skip_reason="skip_weekday", skip_weekday=weekday,
664                          skip_weekday_date=today_str)
665          logger.info(f"[DaemonLifecycle] 今日 weekday={weekday} 属 "
666                      f"skip_weekdays={skip_weekdays}，本日不发起采集轮次"
667                      f"（skip_reason=skip_weekday, pending_rerun="
668                      f"{is_today_pending_rerun()}）")
```

**要点**：L661-662 是**幂等闸**（同一 `skip_weekday_date` 只写一次），与 11-29 日志里只出现 **1 条**该行完全吻合。

| 项 | 值 |
|---|---|
| 日志原文 | `daemon.log.2026-11-29` **L155**：`06:04:13 ... 今日 weekday=6 属 skip_weekdays=[6]，本日不发起采集轮次（skip_reason=skip_weekday, pending_rerun=False）` |
| 落盘字段 | `skip_reason=skip_weekday`、`skip_weekday=6`、`skip_weekday_date="2026-11-29"` |
| 判定 | **写入路径正常、幂等、可审计** |

### 3.2 11-25 分钟表全 skip —— 假绿灯链路（**缺陷**）

**调用链（四层，逐层无行数校验）**：

| 层 | 位置 | 行为 |
|---|---|---|
| **① 写入层** | `writers.py:1921-1927` | `_write_locked()`：`if df is None or len(df) == 0:` → **`logger.info(...0 rows (skip))` → `return 0`**（**正常返回，不抛异常**） |
| **② 任务层** | `daemon.py:716-764` | `_execute_task()` docstring L717 原文：**「首个成功（含空数据）即止」**；`ok = self._run_with_source(...)`；`if ok: return True` |
| **③ 接口层** | `daemon.py:783-884` | `execute_task()` 返回 `task_ok and audit_ok`（**布尔**），`task_ok = self._execute_task(run_task)` |
| **④ 计数层** | `daemon_lifecycle.py:1140-1141` | `result_entry["result"] = "success"` → **`success_count += 1`** |

**⇒ 结论：链路上没有任何一层把「写入 0 行」判为失败。** `rows_written=0` 只在审计表落 `status="success"`（`daemon.py:1458`），**不参与成功判定**。

| 项 | 值 |
|---|---|
| 现象证据（账本） | `docs/evidence/daemon-supply-risk-20261116.md` §39.2（L3409-3444）：`stock_minutes` 11-25 批次 **658/658** 全 `0 rows (skip)`、`etf_minutes` **288/288**，而 `success_count=74` |
| 代码落点 | `writers.py:1925-1927`（return 0）→ `daemon.py:717`（含空数据即止）→ `daemon_lifecycle.py:1140-1141`（计入 success） |
| 判定 | **假绿灯成立**：`success_count` 只反映「任务调用未抛异常」，**不反映数据是否落地** |

## 四、两个断点并列对照（**不可合并归因**）

| 维度 | **11-29（周日）** | **11-25（周三）** |
|---|---|---|
| 日历 | `is_open=False` | `is_open=True` |
| 是否发起轮次 | **否**（L658 `should_run=False`） | **是** |
| `run_state` 写入点 | **L663**（skip 三字段） | **L1153**（计数四字段） |
| 写入性质 | 抑制事实自记，**幂等 1 次** | 每任务后写，**74 次** |
| 数据结果 | 无轮次，不产生数据 | **658/658 + 288/288 全 skip** |
| 记账结果 | 无 `success_count` 变化 | **`success_count=74`（与数据脱钩）** |
| **判定** | **正常（设计内）** | **缺陷（假绿灯）** |

## 五、缺口与待裁（沿用既有编号，不新开）

| 序 | 项 | 状态 |
|---|---|---|
| **C3** | `N2-R35-SENTINEL-OVERLAP`（本席与节点4 哨兵归口） | **待裁**（沿既有号，未变） |
| **1.4 台账负责人** | `duckdb 1.4` 线 EOL 复核 owner | **待总调度指定**（自 2026-11-21 20:31 起未知，**第 10 天**；`eol-review-reminder.md` `as_of=2026-11-29`、`status: open`） |
| G1 | 11-26/27/28 三日调度记录 | 待总调度 |
| **G4** | `run_state` 写入路径与调用方 | **✅ 本轮闭合**（见 §二/§三） |
| G5 | 11-25 全 skip 的**修复方案** | **F-1 归口后由承接方**——本轮只做定位，**未提修复方案**（越界） |
| G6 | 节点4 的 11-29 结论件 | 未取到 |

## 六、本轮边界的自我声明

| 做了 | 没做 |
|---|---|
| 只读打开三个 `.py` 文件、只读查日志与 `run_state` | ❌ 未改任何代码 |
| 定位写入路径与 12 处调用方 | ❌ 未启停进程、未跑采集 |
| 引用文件行号与当前 SHA | ❌ 未执行 git 推送 |
| 分列 11-29 与 11-25 证据 | ❌ 未改排程、未外发 |

---

2026-11-30 11:05 +08:00
