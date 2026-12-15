"""
ResidentCollector — 常驻采集进程（Layer 1 模块⑤，Phase 2 核心）

职责：7×24 常驻运行，循环执行 collector_tasks.json 里的任务：
    拉取(adapter) → 对齐(aligner) → 校验(validator) → 入库(writer) → 水位推进
失败数据自动进 Quarantine；任务失败不推进水位，下周期重试。

特性：
- 指数退避重试（来自 adapter）
- filelock 单实例锁（防多进程并发写）
- 优雅退出（SIGINT/SIGTERM 完成当前批次后退出）
- 批次审计（BatchAudit 记录每批次的 raw/aligned/validated/written 数量）
- 健康检查（数据新鲜度告警）

部署：
    前台调试：python -m quantstudio.pipeline.daemon
    Windows 服务：scripts/install_windows_service.bat（NSSM）
    Linux 服务：scripts/install_linux_service.sh（systemd）
"""
from __future__ import annotations

from quantstudio.pipeline.snapshot_lock import locked_connect  # 3A 写锁收口

# B3/B4（六步③·2026-10-23）：写作用域 defer 异常 + 串行表集合。
# 为什么用 try/except 兜底：daemon 与 writers 的导入链历史上曾出现过延迟导入需求
# （GUI/CLI 复用路径），兜底定义保证即使导入失败也不会让 daemon 起不来；真实路径下
# 必定走 writers 的正式定义（同一异常类，except 才能命中）。
try:  # pragma: no cover - 正常路径恒成功
    from quantstudio.pipeline.writers import (
        WriteScopeDeferred as _WriteScopeDeferred,
        _SERIAL_WRITE_TABLES as _SERIAL_WRITE_TABLES,
        price_scope_mark_deferred as _price_scope_mark_deferred)
except Exception:  # pragma: no cover
    class _WriteScopeDeferred(Exception):
        """兜底：让行超时 ⇒ defer 本批。"""
        waited_s = 0.0

    _SERIAL_WRITE_TABLES = frozenset({"stock_minutes", "etf_minutes"})

    def _price_scope_mark_deferred():
        return None
from .task_resume import (  # 停止语义 v3.1：协作式停止 + 续传游标
    UNIT_STOCK,
    UNIT_TRADE_DATE,
    TaskCancelled,
    TaskResumeCursor,
    next_trade_date_after,
)
from .qfq_snapshot import (  # T3 抽取：QFQ 全局因子快照公共工具（甲形态）
    load_qfq_global_snapshot,
    qfq_snapshot_kwargs,
)

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Optional

import pandas as pd
import sqlite3
from filelock import FileLock

from .aligner import FieldAligner
from .quarantine import Quarantine
from .validator import PreIngestValidator
from .writers import create_writer, _is_batch_checkpoint_enabled
from .sources import create_adapter

logger = logging.getLogger(__name__)

# 分钟频段集合（客户反馈包 2026-09-23 问题3 选项1：分钟表独立拒绝率门禁）。
# 与 validator 的频率白名单、alignment_rules 的 freq 取值保持一致。
_MINUTE_FREQS = frozenset({"1min", "5min", "15min", "30min", "60min"})

# 项目根
ROOT = Path(__file__).resolve().parent.parent.parent
from quantstudio._paths import db_path, quarantine_db_path, DATA_ROOT


class BatchAudit:
    """批次审计：记录每个采集批次的结果（SQLite）"""

    def __init__(self, db_path: str | Path):
        import sqlite3
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS batch_audit (
                    batch_id TEXT PRIMARY KEY,
                    task_name TEXT, source TEXT, table_name TEXT, freq TEXT,
                    rows_raw INTEGER, rows_aligned INTEGER,
                    rows_passed INTEGER, rows_rejected INTEGER,
                    rows_written INTEGER, rows_fixed INTEGER, status TEXT,
                    error TEXT, started_at TEXT, finished_at TEXT
                )""")
            # 兼容迁移：为旧表补 rows_new / rows_updated 列（审计准确性）
            cols = {r[1] for r in conn.execute("PRAGMA table_info(batch_audit)").fetchall()}
            if "rows_new" not in cols:
                conn.execute("ALTER TABLE batch_audit ADD COLUMN rows_new INTEGER DEFAULT 0")
            if "rows_updated" not in cols:
                conn.execute("ALTER TABLE batch_audit ADD COLUMN rows_updated INTEGER DEFAULT 0")
            if "rows_fixed" not in cols:
                conn.execute("ALTER TABLE batch_audit ADD COLUMN rows_fixed INTEGER")
            conn.commit()

    def record(self, batch_id: str, task_name: str, source: str, table: str, freq: str,
               rows_raw: int, rows_aligned: int, rows_passed: int, rows_rejected: int,
               rows_written: int, status: str, error: Optional[str] = None,
               started_at: str = None, finished_at: str = None,
               rows_new: Optional[int] = 0, rows_updated: Optional[int] = 0,
               rows_fixed: Optional[int] = None, *, full_scope=None):
        """rows_new/rows_updated 允许 None（R1 write-integrity 裁定③：记账失效批写
        NULL——列本就允许 NULL，比假 0/假新增诚实；正常批语义不变）。"""
        import sqlite3
        if full_scope is not None:
            # SPEC-T3-FULL-001: never implicitly create an audit database.
            from contextlib import closing
            with closing(sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=rw",
                                         timeout=0, uri=True)) as conn:
                conn.execute(
                    "INSERT INTO batch_audit (batch_id, task_name, source, table_name, freq, "
                    "rows_raw, rows_aligned, rows_passed, rows_rejected, rows_written, status, "
                    "error, started_at, finished_at, rows_new, rows_updated, rows_fixed) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (batch_id, task_name, source, table, freq, rows_raw, rows_aligned, rows_passed,
                     rows_rejected, rows_written, status, error, started_at, datetime.now().isoformat(),
                     rows_new, rows_updated, rows_fixed))
                conn.commit()
                if conn.execute("SELECT status,error FROM batch_audit WHERE batch_id=?",
                                (batch_id,)).fetchone() != (status, error):
                    raise RuntimeError("audit readback mismatch")
            return
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO batch_audit "
                "(batch_id, task_name, source, table_name, freq, "
                " rows_raw, rows_aligned, rows_passed, rows_rejected, "
                " rows_written, rows_new, rows_updated, rows_fixed, status, error, started_at, finished_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [batch_id, task_name, source, table, freq, rows_raw, rows_aligned,
                 rows_passed, rows_rejected, rows_written, rows_new, rows_updated,
                 rows_fixed, status, error,
                 started_at or datetime.now().isoformat(),
                 finished_at or datetime.now().isoformat()])
            conn.commit()

    def recent(self, limit: int = 20) -> pd.DataFrame:
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            return pd.read_sql_query(
                f"SELECT * FROM batch_audit ORDER BY finished_at DESC LIMIT {limit}", conn)


# ── Q2b ①③（2026-09-25，jabberwock 案）：因子刷新 degraded 分类留痕 + 死信告警 ──────
# 裁定：①分类留痕（纯增量）②未知异常**保留 degraded 保守语义**（fail-closed 以防漏）
#       ③死信通道**默认仅告警**（连续 N 轮同因触发，N=3 可配）——三者均**不改变 hold 决策**。
QFQ_DEGRADED_DEADLETTER_N_ENV = "QS_QFQ_DEGRADED_DEADLETTER_N"
_QFQ_DEGRADED_DEFAULT_N = 3

# 已知「因子/取数链」异常清单（分类用；按**类名**匹配，避免 daemon 顶层导入 MCP 包引发环）：
#   MCP 客户端家族：传输/工具/协议/校验/预算
#   数据访问层：duckdb（IOException 等）/ sqlite3（OperationalError 等）
#   数据形态：ValueError/KeyError/TypeError/IndexError（列缺失、键缺失、类型不符）
#   文件系统：OSError 及其子类（parquet 缺失/权限）
_QFQ_KNOWN_ERROR_NAMES = frozenset({
    "MCPClientError", "MCPAuthError", "MCPTransportError", "MCPRetryBudgetExhausted",
    "MCPProtocolError", "MCPToolError", "MCPChecksumError", "MCPExportBudgetError",
    "IOException", "OperationalError", "DatabaseError", "IntegrityError", "ProgrammingError",
    "ValueError", "KeyError", "TypeError", "IndexError",
    "OSError", "FileNotFoundError", "PermissionError", "IOError",
})


def _assemble_write_failure_features(table: str, batch_id: str,
                                       exc: BaseException) -> str:
    """§10.2 归因小件（2026-10-11 总调度裁定①）：**daemon 侧单点组装**判别特征。

    分工：writers 侧只出原始标识（`note_write_context`/`last_write_context`），
    此处组装为**一行**判别特征——供写冲突复发时当场归因（回灌判别特征原则）。
    纪律：只增观测——不改异常传播、不吞异常、不参与任何判定；组装自身失败不得抛。
    """
    try:
        from quantstudio.pipeline.writers import (last_write_context,
                                                  last_write_failure)
        _fail = last_write_failure()
        if _fail.get("exc_type"):
            # §10.2 修正（2026-10-12）：优先用**失败写自身**的上下文——
            # 全局「最近写」槽会与失败写错配（首例实战 ctx_table=sw_weight 即证）。
            ctx, src = _fail, "failure"
        else:
            ctx, src = last_write_context(), "last"
    except Exception:
        ctx, src = {}, "?"
    try:
        msg = str(exc)
        key = ""
        if "write-write conflict on key" in msg:
            key = msg.split("write-write conflict on key", 1)[1].strip().lstrip(": ").strip()[:120]
        return ("table=%s batch=%s path=%s serial=%s ctx_src=%s ctx_table=%s ctx_path=%s "
                "ctx_exc=%s exc=%s conflict_key=%s peers_n=%s cross_proc=%s peers=%s"
                % (table, batch_id, ctx.get("path") or "?",
                   ctx.get("serial"),
                   src,
                   ctx.get("table") or "?",
                   ctx.get("path") or "?",
                   ctx.get("exc_type") or "-",
                   type(exc).__name__,
                   key or "无",
                   # A1 指认字段（2026-10-22 六步③）：同表同时段并发写者 + 跨进程候选
                   ctx.get("peers_n", "-"),
                   ctx.get("cross_process_candidate", "-"),
                   (",".join("%s/%s" % (p.get("path"), p.get("batch") or "-")
                             for p in (ctx.get("peers") or [])[:3]) or "-")))
    except Exception as _e:  # 组装失败绝不影响主流程
        return "组装失败(%s)" % type(_e).__name__


def _classify_qfq_factor_error(exc: BaseException) -> str:
    """因子链异常分类（**仅用于留痕与死信计数**，不改变 degraded/hold 决策）。"""
    name = type(exc).__name__
    return f"known:{name}" if name in _QFQ_KNOWN_ERROR_NAMES else f"unknown:{name}"


def _qfq_degraded_deadletter_limit() -> int:
    """死信阈值 N（连续同因失败轮数）；env `QS_QFQ_DEGRADED_DEADLETTER_N`，默认 3。"""
    try:
        return max(1, int(os.environ.get(QFQ_DEGRADED_DEADLETTER_N_ENV, _QFQ_DEGRADED_DEFAULT_N)))
    except Exception:
        return _QFQ_DEGRADED_DEFAULT_N


class ResidentCollector:
    """常驻采集进程主类

    使用：
        collector = ResidentCollector.from_configs(
            ROOT/"config/data_config.json",
            ROOT/"config/sources_config.json",
            ROOT/"config/profiles/mcp_only/collector_tasks.json",
            ROOT/"config/profiles/mcp_only/alignment_rules.json")
        collector.run_forever()
    """

    # —— QFQ 常驻编排器字段（类级缺省，兼容绕过 __init__ 的构造路径，
    # 如测试中 ResidentCollector.__new__() 手动设属性；缺省 None →
    # _qfq_config() 返回 enabled=False 安全默认 → 旧路径 writer.advance_watermark，
    # 行为逐位不变（紧急回退开关）。真实 __init__ 仍会显式赋同样的值。 ——
    _qfq_cfg_obj = None      # QFQOrchestratorConfig（惰性加载）
    _qfq_orch = None         # QFQResidentOrchestrator（惰性构造）
    _qfq_cycle_id = None     # 当前活跃协调周期
    # Read-only metadata from the latest public execute_task call. GUI-only;
    # it never changes data, gate, or watermark decisions.
    _last_qfq_cycle_summary = None
    _last_task_actual_source = None
    _last_task_watermark_candidate_created = False
    _last_task_qfq_managed = False
    # —— 工作包 D（防线 1）：QFQ 写入自检状态（类级缺省 None，惰性初始化，
    #    兼容 ResidentCollector.__new__() 构造路径；线程安全见 _qfq_inv_state）。
    #    注意（任务书补充 B）：这里存的是告警升级计数，不是快照——快照必须
    #    用调用栈局部变量沿调用链传入（per_date/per_stock 多线程，实例级
    #    缓存快照会竞争错配），禁止把 adj_latest_map 存到实例上。 ——
    # —— P2（2026-11-04）：单周期因子查询缓存（仅自检观测；禁止写入/复权路径复用）——
    _qfq_factor_cache = None      # OrderedDict[(table, lo, hi, codes_fp)] -> lookup
    _qfq_factor_cache_stats = None  # {"hit":0,"miss":0,"evict":0}
    _qfq_inv_lock = None          # threading.Lock（惰性创建）
    _qfq_bad_streaks = None       # {table: 连续 bad 批数}（告警升级链，N=3 阻断）
    _qfq_blocked_tables = None    # set[table]（达到阻断阈值后拦下一轮该表任务）

    def __init__(self, data_cfg: Dict, sources_cfg: Dict, tasks_cfg: Dict,
                 aligner: FieldAligner, validator: PreIngestValidator,
                 writer, quarantine: Quarantine, batch_audit: BatchAudit):
        self.data_cfg = data_cfg
        self.sources_cfg = sources_cfg
        self.tasks_cfg = tasks_cfg
        self.aligner = aligner
        self.validator = validator
        self.writer = writer
        self.quarantine = quarantine
        self.batch_audit = batch_audit

        self._running = True
        self._adapters: Dict[str, object] = {}  # source → adapter 实例（复用连接）
        # 同 candidate 幂等短路："source:table:freq" → 上次真实拉取时间戳（进程内锚）
        self._deferred_replay_last_pull: Dict[str, float] = {}

        # —— A4 变更检测器（UpdateDetector，默认 Mock 零行为变化）——
        # MCP server 工具上线后，在 _get_adapter 后替换为 MCPUpdateDetector。
        from .update_detector import MockUpdateDetector
        self._update_detector = MockUpdateDetector()

        # —— QFQ 常驻编排器（resident orchestrator v2）——
        # enabled=false（默认）时以下三个字段全程保持 None/未用，
        # 水位推进走旧路径 writer.advance_watermark，行为逐位不变（紧急回退开关）。
        self._qfq_cfg_obj = None      # QFQOrchestratorConfig（惰性加载）
        self._qfq_orch = None         # QFQResidentOrchestrator（惰性构造）
        self._qfq_cycle_id: Optional[str] = None  # 当前活跃协调周期
        self._last_qfq_cycle_summary = None
        self._last_task_actual_source: Optional[str] = None
        self._last_task_watermark_candidate_created = False
        self._last_task_qfq_managed = False

    def close(self):
        """v3：释放所有持连接子组件（主要是 writer._shared_conn）。

        daemon 每轮采集后、GUI 手动操作后都必须调用，确保空闲期不持有 DuckDB
        读写连接，避免跨进程读库冲突。writer.close() 已存在（writers.py），
        对其它组件做防御性 try/except（aligner/quarantine/validator 当前不持有
        长连接，但接口预留）。

        **笔3（2026-09-23 GUI 启动卡死案）**：释放连接后追加一次**安全检查点**——
        残留 WAL 会让下一次任何打开都先回放（实测 2.33 GB → 22.3 分钟），而检查点本体
        仅 7.3 s、无 WAL 时为空操作。带超时放弃，绝不阻塞收尾（见 db_checkpoint）。
        """
        main_db = getattr(getattr(self, "writer", None), "db_path", None)
        for comp_attr in ("writer", "aligner", "quarantine", "validator"):
            comp = getattr(self, comp_attr, None)
            if comp is not None and hasattr(comp, "close"):
                try:
                    comp.close()
                except Exception as e:
                    logger.debug(f"[ResidentCollector.close] {comp_attr}.close() 异常: {e}")
        # 关闭已缓存的 adapter 连接（如 xtquant/baostock 的 session）
        for adapter in self._adapters.values():
            if hasattr(adapter, "close"):
                try:
                    adapter.close()
                except Exception:
                    pass
        self._adapters.clear()
        # 笔3：连接已释放 → 收敛 WAL（失败/超时只记日志，不影响收尾）
        if main_db:
            try:
                from quantstudio.pipeline.db_checkpoint import checkpoint_database

                ok, detail = checkpoint_database(main_db)
                logger.debug(f"[ResidentCollector.close] WAL 检查点: ok={ok} {detail}")
            except Exception as e:
                logger.debug(f"[ResidentCollector.close] WAL 检查点异常（忽略）: {e}")

    @classmethod
    def from_configs(cls, data_cfg_path, sources_cfg_path, tasks_cfg_path, align_rules_path):
        data_cfg = _load_json(data_cfg_path)
        sources_cfg = _load_json(sources_cfg_path)
        tasks_cfg = _load_json(tasks_cfg_path)

        aligner = FieldAligner.from_config(align_rules_path)
        # 隔离区防膨胀配置（从 data_config 读取，默认收紧：7天归档/10万上限/1000速率告警）
        q_cfg = data_cfg.get("quarantine", {})
        quarantine = Quarantine(
            q_cfg.get("path", str(quarantine_db_path())),
            max_rows=q_cfg.get("max_rows", 100_000),
            retention_days=q_cfg.get("retention_days", 7),
            rate_alert_threshold=q_cfg.get("rate_alert_threshold", 1000))
        validator = PreIngestValidator.from_config(align_rules_path, quarantine)
        writer = create_writer(data_cfg)
        # 将 Canonical 库路径注入 aligner，支撑 pctChg 垃圾值 DB 兜底推导（前一日 close_front）
        aligner.db_path = getattr(writer, "db_path", None)
        # 注入 writer 的持久连接 provider，避免 aligner DB 兜底开 read_only 与 write 并发冲突
        aligner.shared_conn_provider = getattr(writer, "shared_conn", None)
        batch_audit = BatchAudit(data_cfg.get("batch_audit_path",
                                               str(db_path("batch_audit.db"))))
        # 启动时配置校验（fail-fast：错误配置阻止启动，防调试残留/缺 PIT 门禁等）
        from .config_lint import assert_configs_ok
        # config_lint 只需 schemas 部分（FieldAligner 已加载并暴露）
        pseudo_align_rules = {"schemas": aligner.schemas}
        assert_configs_ok(data_cfg, sources_cfg, tasks_cfg, pseudo_align_rules)
        # D5-e（2026-11-04）：**路由记录自动换代自愈**（客户零操作）。
        # 我方 2026-08-07 做 B-5 正式 cutover 时把**开发机（Windows）绝对路径**写进了
        # qfq_source_cutover，该记录随库流到客户机 ⇒ 客户侧路由解析拼出畸形路径 ⇒
        # 取数前崩溃。此处启动即检测"异平台绝对路径"且本机候选存在 ⇒ 自动换代到本机路径。
        # 只在两个条件同时成立时动手（不猜路径）；失败**不阻断启动**。
        try:
            from .qfq_cutover_tools import ensure_local_cutover
            _conn = getattr(writer, "shared_conn", None)
            _conn = _conn() if callable(_conn) else None
            if _conn is not None:
                _dbp = Path(str(getattr(writer, "db_path", ".")))
                _rep = ensure_local_cutover(
                    _conn, config_dir=Path(tasks_cfg_path).parent,
                    audit_path=_dbp.parent / "logs" / "qfq_cutover_repair_audit.log",
                    operator="quantstudio-daemon")
                if _rep.get("repaired"):
                    logger.warning(
                        "[qfq] 检测到迁移遗留的异平台路由记录，已自动换代到本机路径（客户无需操作）：%s",
                        "; ".join(_rep.get("details") or []))
                elif _rep.get("needs_manual"):
                    logger.warning(
                        "[qfq] 路由记录需人工处理（未自动修改）：%s",
                        "; ".join(_rep.get("needs_manual") or []))
        except Exception as _e:      # noqa: BLE001  自愈失败绝不阻断启动
            logger.warning("[qfq] 路由记录自动换代自愈跳过（不影响启动）：%s: %s",
                           type(_e).__name__, _e)
        return cls(data_cfg, sources_cfg, tasks_cfg, aligner, validator,
                   writer, quarantine, batch_audit)

    # ---------------- QFQ 协调周期（resident orchestrator v2）----------------
    def _qfq_config(self):
        """惰性加载 qfq_orchestrator 配置块（缺失/未启用 → enabled=False 安全默认）。

        from_configs 启动时 config_lint 已 fail-fast 校验过该块，这里不会因
        非法配置在任务中途才抛错。
        """
        if self._qfq_cfg_obj is None:
            from .qfq_orchestrator_types import QFQOrchestratorConfig
            block = self.tasks_cfg.get("qfq_orchestrator", {}) or {}
            self._qfq_cfg_obj = QFQOrchestratorConfig.from_dict(dict(block))
        return self._qfq_cfg_obj

    def qfq_enabled(self) -> bool:
        return bool(self._qfq_config().enabled)

    def _qfq_orchestrator(self):
        """惰性构造编排器（fresh fetcher 按 price_source 经共享工厂构造；calendar 走主库交易日历）。"""
        if self._qfq_orch is None:
            from .qfq_resident_orchestrator import QFQResidentOrchestrator
            from .qfq_fresh_fetcher_factory import build_qfq_fresh_fetcher
            from .qfq_calendar import CalendarService
            cfg = self._qfq_config()
            # v2.4 P0-1：fresh fetcher 经共享工厂构造（daemon 与 CLI 共用，防漂移）
            fetcher = build_qfq_fresh_fetcher(cfg, self.sources_cfg, str(self.writer.db_path))
            if cfg.price_source == "mcp":
                logger.info("[qfq] 编排器使用 McpFreshFetcher（price_source=mcp）")
            self._qfq_orch = QFQResidentOrchestrator(
                cfg, main_db=str(self.writer.db_path),
                fetcher=fetcher,
                calendar=CalendarService(main_db=self.writer.db_path),
                watermark_advancer=self.writer.advance_watermark)
            # TD-D2 阻断修复：orchestrator 内部 aux 路由与 daemon 同一 released 门
            # （_resolve_dynamic_identity → resolve_runtime_aux_path 同源）
            self._qfq_orch.qfq_aux_paths_config = getattr(
                self, "qfq_aux_paths_config", None)
        return self._qfq_orch

    def qfq_begin_cycle(self) -> Optional[str]:
        """开启 QFQ 协调周期（daemon 每轮增量任务开始前调用）。

        enabled=false → 返回 None（旧路径，逐位不变）。
        enabled=true  → 幂等建 schema + supersede 崩溃残留 intent（restart 语义）
                        + 建 qfq_cycle_run，返回 cycle_id；此后四价格表水位
                        一律 defer，直到 qfq_run_post_ingest 的 gate 决定提交/保持。
        """
        if not self.qfq_enabled():
            return None
        orch = self._qfq_orchestrator()
        conn = self.writer.shared_conn()
        aux_conn = None
        try:
            # B-5: resolve generation/cutover and its immutable aux route before opening SQLite.
            orch.init_schema(conn)
            if orch.aux_db:
                import sqlite3 as _sqlite3
                _lc = locked_connect(lambda: _sqlite3.connect(str(orch.aux_db)), "daemon:282")  # 3A 写锁
                aux_conn = _lc.__enter__()
                orch.init_schema(conn, aux_conn)
                aux_conn.commit()
        finally:
            if aux_conn is not None:
                aux_conn.close()
                _lc.__exit__(None, None, None)  # 3A 写锁随连接释放
        # FP-3（2026-10-18 firefly 水位线案）：开新周期前回收「上一进程遗留且非终态」
        # 的悬挂周期。纯恢复型——只补 DB 终态（started/recovering/applying → interrupted），
        # **不推进水位、不改 intent、不影响 gate**。双条件门防误杀活进程的长 applying：
        #   ① updated_at < now−4h；② started_at < 本进程启动时刻。
        # 回收失败一律降级（不阻断采集）。
        if self._qfq_cycle_id is None:
            try:
                import psutil as _psutil
                _proc_start_ms = int(_psutil.Process().create_time() * 1000)
                # 2026-10-21 缺陷修复：必须先解析动态世代，否则 _ident 仍是
                # pre_cutover 默认哨兵（xtquant-legacy），与 mcp-gen1 的周期行
                # 世代不匹配 → 回收零命中且无日志（10-20 受控窗实证：
                # cyc_e9e72441d15e 未被回收，FP-3 行计数=0）。
                orch._resolve_dynamic_identity(conn)
                _reaped = orch.reap_stale_cycles(conn, process_start_ms=_proc_start_ms)
                if not _reaped:
                    logger.info("[qfq] FP-3 无悬挂周期需回收（ident=%s/%s）",
                                orch._ident.get("source_generation"),
                                orch._ident.get("cutover_id"))
                if _reaped:
                    logger.warning(
                        f"[qfq] FP-3 悬挂周期回收 {len(_reaped)} 条（终态 interrupted，"
                        f"水位/intent 未动）：{[r['cycle_id'] for r in _reaped]}")
            except Exception as e:
                logger.warning(f"[qfq] FP-3 周期回收失败（不阻断采集）: {type(e).__name__}: {e}")
        self._qfq_cycle_id = orch.begin_cycle(conn)
        logger.info(f"[qfq] 协调周期开启 cycle_id={self._qfq_cycle_id}"
                    f"（四价格表水位延迟到周期结束统一提交）")
        return self._qfq_cycle_id

    def qfq_run_post_ingest(self, run_id: str, should_stop=None):
        """增量任务全部结束后执行 post-ingest 闭环（recover→discover→claim→
        reanchor→gate→commit/hold watermarks）。disabled 或未开周期 → no-op None。

        P2（2026-11-04）：本函数会写/更新复权因子 ⇒ **进入前先失效因子查询缓存**
        （显式事件失效，不依赖 aux 文件 mtime 轮询——逐批 stat 会因 post-ingest
        每次写入都变 mtime 而永久 miss）。
        """
        try:
            self._qfq_invalidate_factor_cache("post_ingest")
        except Exception:   # noqa: BLE001  失效失败不得阻断 post-ingest
            pass
        if not self.qfq_enabled() or self._qfq_cycle_id is None:
            return None
        import time as _time
        orch = self._qfq_orchestrator()
        # —— 任务2.2：因子刷新（主动拉股票/ETF 因子），决定本轮检测器是否可信 ——
        detector_degraded = False
        if self._qfq_config().factor_refresh_enabled:
            detector_degraded = self._qfq_refresh_factors(orch)
        conn = self.writer.shared_conn()
        try:
            summary = orch.run_post_ingest(
                conn, cycle_id=self._qfq_cycle_id, run_id=run_id,
                as_of_ms=int(_time.time() * 1000),
                detector_degraded=detector_degraded,
                # ① 分类留痕：把 degraded 的**分类**透传给编排器写入 hold_reason
                detector_degraded_kind=getattr(self, "_qfq_last_degraded_kind", ""),
                # P1.0：透传可中断回调（None = 旧行为，applying 相位不可中断）
                should_stop=should_stop)
        finally:
            self._qfq_cycle_id = None
        return summary

    def qfq_abort_cycle(self, reason: str) -> bool:
        """FP-4（2026-10-18 firefly 水位线案）：停止路径把本周期置 DB 终态。

        背景：停止时只写 sidecar（run_state / qfq_cycle_terminal），DB 的
        ``qfq_cycle_run`` 永久停在 ``started``（生产实测 10 条悬挂）。
        本方法只补终态字段：**不推进水位、不改 intent、不改 trigger、不进 gate**。
        无活跃周期 / 编排器未启用 / 异常 → 返回 False（静默降级，不影响停止主流程）。
        """
        cid = self._qfq_cycle_id
        if cid is None or not self.qfq_enabled():
            return False
        try:
            orch = self._qfq_orchestrator()
            return bool(orch.close_cycle_interrupted(
                self.writer.shared_conn(), cycle_id=cid, reason=reason))
        except Exception as e:
            logger.warning(f"[qfq] FP-4 停止路径周期终态补齐失败（忽略）: "
                           f"{type(e).__name__}: {e}")
            return False
        finally:
            self._qfq_cycle_id = None

    # ── Q2b ①③：degraded 分类留痕 + 死信计数（不改 hold 决策）────────────────
    def _qfq_degraded_reset(self) -> None:
        """③ 成功（非 degraded）→ 清零连续失败计数与分类留痕。"""
        self._qfq_degraded_streak = {}
        self._qfq_last_degraded_kind = ""

    def _note_qfq_degraded(self, kind: str, detail: str) -> None:
        """③ 记录一次 degraded（连续**同因**计数）；达阈值输出**死信锚点** ERROR 告警。

        默认**仅告警**：不改变水位/门禁行为（hold 仍按原语义执行）。
        """
        streak = getattr(self, "_qfq_degraded_streak", None)
        if streak is None:
            streak = self._qfq_degraded_streak = {}
        streak[kind] = streak.get(kind, 0) + 1
        n = streak[kind]
        limit = _qfq_degraded_deadletter_limit()
        self._qfq_last_degraded_kind = kind
        if n == limit:
            logger.error(
                f"[qfq] 因子刷新连续 {n} 轮同因失败（{kind}）达死信阈值 N={limit} → "
                f"**死信告警**（水位仍 hold，未改变行为；建议运维介入检查因子/artifact 服务）；"
                f"detail={str(detail)[:200]}")
        elif n > limit and n % limit == 0:
            logger.error(
                f"[qfq] 因子刷新同因失败累计 {n} 轮（{kind}）——死信持续（阈值 N={limit}）")

    # ── 案二（2026-11）：trade_calendar 前置上游化——启动即日历可用性校验 ──────
    def _calendar_preflight(self) -> None:
        """启动期日历可用性校验（docs/design-trade-calendar-upstream-first-20261105.md §2.1）。

        可用 → 一行 INFO；不可用 → ERROR + degraded 同因计数留痕（沿用
        _note_qfq_degraded 模式，kind=calendar_preflight）。**默认仅告警放行**
        （不改变现行采集可用性语义，不新增启动失败面——对齐 daemon_hold_gate
        硬不变量 1 先例）；env QS_CALENDAR_PREFLIGHT_STRICT=1（默认关）→ 启动即
        显式失败（运维显式选择 fail-fast 拒启）；env QS_CALENDAR_PREFLIGHT=0 →
        整体关闭本校验（回退开关之一）。
        """
        if str(os.environ.get("QS_CALENDAR_PREFLIGHT", "1")).strip().lower() \
                in ("0", "false", "off"):
            return
        try:
            from .qfq_calendar import calendar_preflight
            info = calendar_preflight(self.writer.db_path)
        except Exception as e:  # 校验自身异常不得阻断启动（默认路径）
            logger.warning(f"[calendar] preflight 自身异常（忽略，不阻断启动）: "
                           f"{type(e).__name__}: {e}")
            return
        if info.get("ok"):
            logger.info(f"[calendar] preflight OK: {info['detail']}")
            return
        logger.error(f"[calendar] preflight FAIL: {info['detail']} —— 默认放行"
                     f"（per-date 日历将回落 tushare 现拉）")
        self._note_qfq_degraded("calendar_preflight", info["detail"])
        if str(os.environ.get("QS_CALENDAR_PREFLIGHT_STRICT", "0")).strip().lower() \
                in ("1", "true", "on"):
            raise RuntimeError(
                f"[calendar] preflight STRICT 拒启: {info['detail']}")

    def _qfq_refresh_factors(self, orch) -> bool:
        """任务2.2：调用 QFQFactorRefresher 主动刷股票/ETF 因子。

        返回 True 表示本轮 detector 不可信（刷新失败/异常）→ 调用方须 hold 水位。
        任何异常一律 fail-safe 降级为 degraded=True，绝不抛到上层破坏 post-ingest。

        **Q2b ①③（2026-09-25，jabberwock 案）**：
        - ① **分类留痕**：失败按「已知因子/取数链异常清单」分类（`known:<类型>` / `unknown:<类型>`），
          随日志与死信锚点输出，并通过返回值旁的属性 `_qfq_last_degraded_kind` 传给编排器写入
          `hold_reason`；**不改变 hold 决策**（纯留痕）。
        - ③ **死信通道（默认仅告警）**：连续 N 轮**同因**失败 → 死信锚点 ERROR 告警
          （`N = QS_QFQ_DEGRADED_DEADLETTER_N`，默认 3）；成功后清零。**默认不改变水位行为**。
        - ② **未知异常保留 degraded 保守语义**（fail-closed 以防漏），仅细化分类与告警。
        """
        try:
            from .qfq_factor_refresh import QFQFactorRefresher
            from .qfq_maintenance import get_stock_universe, get_etf_universe
            refresher = QFQFactorRefresher(aux_db=orch.aux_db)
            # 数据源唯一化（2026-08-28，对拍定谳）：MCP 架构下因子随行情任务常态注入
            # （mcp_adapter._QFQ_ADJFACTOR_TABLES 覆盖全部行情表 → _upsert_adj_factors
            # 每次拉取自动写 qfq_aux.db）——refresher 的"主动独立拉取"职责已被架构性
            # 吸收，MCP 下短路返回 False（非 degraded；tushare 独立 API 路径随其停用废止）。
            adapter = self._get_adapter("mcp", None)
            if isinstance(adapter, __import__("quantstudio.pipeline.sources.mcp_adapter", fromlist=["MCPAdapter"]).MCPAdapter):
                logger.info("[qfq] MCP 唯一源：因子随行情任务常态注入，refresher 短路（非 degraded）")
                self._qfq_degraded_reset()          # ③ 非 degraded → 清零连续失败计数
                return False
            main_db = str(self.writer.db_path)
            stock_universe = get_stock_universe(main_db)
            etf_universe = get_etf_universe(main_db)
            cfg = self._qfq_config()
            overlap_days = int(getattr(cfg, "factor_overlap_lookback_days", 5))
            lookback_days = 365
            rate_limiter = getattr(adapter, "rate_limiter", None)
            res = refresher.refresh(
                adapter, stock_universe, etf_universe,
                overlap_days=overlap_days, lookback_days=lookback_days,
                rate_limiter=rate_limiter)
            if res.degraded:
                _kind = (_classify_qfq_factor_error(res.error)
                         if isinstance(res.error, BaseException) else "degraded:result")
                logger.warning(
                    f"[qfq] 因子刷新 degraded（kind={_kind}, stock_failed={res.stock_failed}, "
                    f"etf_failed={res.etf_failed}, err={res.error}）→ 水位 hold（① 分类留痕）")
                self._note_qfq_degraded(_kind, str(res.error))
                return True
            logger.info(
                f"[qfq] 因子刷新完成 stock={res.stock_refreshed}/"
                f"etf={res.etf_refreshed}（degraded=False）")
            self._qfq_degraded_reset()          # ③ 成功 → 清零连续失败计数
            return False
        except Exception as e:
            # ② 无法归类为已知因子链异常时，**保留 degraded 保守语义**（fail-closed 以防漏），
            #    但不再静默：分类 + 死信计数 + exc_info 全留痕。
            _kind = _classify_qfq_factor_error(e)
            logger.warning(
                f"[qfq] 因子刷新异常（kind={_kind}）→ degraded=True（水位 hold，② 保守语义）: {e}",
                exc_info=True)
            self._note_qfq_degraded(_kind, str(e))
            return True

    def _advance_or_defer_watermark(self, source: str, table: str, freq: str,
                                    new_watermark, batch_id: str) -> None:
        """水位推进唯一入口（红线）。

        - 编排器 enabled 且 table ∈ 四价格表 且协调周期已开 → defer_watermark
          （写 qfq_watermark_intent，gate 通过才统一提交）；
        - enabled 但周期未开（如 GUI 手动跑任务）→ fail-closed **保持水位不动**
          （绝不提前推进；旧水位下轮幂等重拉，安全）；
        - disabled / 非价格表 → 旧路径 writer.advance_watermark，逐位不变。
        """
        cfg = self._qfq_config()
        if cfg.can_coordinate_watermark(table):
            if self._qfq_cycle_id is not None:
                # Record that the public task produced a watermark candidate.
                # Diagnostic metadata only; defer/commit/hold semantics are unchanged.
                self._last_task_watermark_candidate_created = True
                orch = self._qfq_orchestrator()
                orch.defer_watermark(
                    self.writer.shared_conn(), cycle_id=self._qfq_cycle_id,
                    source=source, table=table, freq=freq,
                    candidate_watermark=new_watermark)
                logger.info(f"[qfq] {source}/{table}/{freq} 水位延迟提交 "
                            f"candidate={new_watermark} cycle={self._qfq_cycle_id}")
            else:
                logger.warning(
                    f"[qfq] {source}/{table}/{freq} 水位保持不动：qfq_orchestrator "
                    f"enabled 但无活跃协调周期（candidate={new_watermark} 丢弃，"
                    f"下轮 daemon 周期从旧水位幂等重拉后统一提交）")
            return
        self.writer.advance_watermark(source, table, freq, new_watermark, batch_id)

    def _maybe_skip_deferred_replay(self, source: str, table: str, freq: str,
                                    a4_verdict: int, batch_id: str):
        """同 candidate 幂等短路（建议 1）：返回 (skip, reason)。

        仅对 qfq 协调的价格表生效；其余表/源恒不短路（行为逐位不变）。
        """
        if not deferred_shortcircuit_enabled():
            return False, "disabled-by-env"
        cfg = self._qfq_config()
        if not cfg.can_coordinate_watermark(table):
            return False, "not-coordinated"
        key = "%s:%s:%s" % (source, table, freq)
        try:
            stored = self.writer.get_last_date(source, table, freq)
            skip, why = should_skip_deferred_replay(
                self.writer.shared_conn(), stored, source=source, table=table, freq=freq,
                a4_verdict=a4_verdict, last_pull_ts=self._deferred_replay_last_pull.get(key),
                now_ts=time.time())
        except Exception as e:      # 任何异常 ⇒ 保守不短路（不得阻断主流程）
            return False, "probe-error: %s" % str(e)[:80]
        if skip:
            logger.info(f"[{batch_id}] 同 candidate 幂等短路判定命中：{why}")
        # 裁定 b：**未命中也留痕**（含四判据实测值），消除回看黑箱
        _SC_LOG.debug("[%s] 短路判定：skip=%s 理由=%s (source=%s table=%s freq=%s)",
                      batch_id, skip, why, source, table, freq)
        return skip, why

    # ---------------- 单任务执行（核心流水线，硬编码顺序不可绕过）----------------
    class _FullRangeRun(dict):
        """One task's original configuration and range. Never persist diagnostic data."""

        def __init__(self, task):
            from datetime import timezone

            super().__init__(task)
            self.observed = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
            self.configured = (self.get("start_date", "2018-01-01"),
                               self.get("end_date") or self.observed)
            self.outer = None
            self.source_key = None
            self.last = None

        def calculate(self, collector, source, *, prefetched=None):
            key = (source, self["table"], self.get("freq", "daily"))
            if self.source_key != key:
                self.last = (prefetched[1] if prefetched is not None and prefetched[0] == key
                             else collector._get_safe_watermark(*key))
                self.source_key = key
                if self.get("mode") == "full_range":
                    self.outer = self.configured
                else:
                    self.outer = (collector._bump_date(self.last) or self.get("start_date", "2020-01-01"),
                                  self.observed)
            return self.outer

    def _range_run(self, task):
        # SPEC-T3-FULL-001: ordinary incremental tasks keep the existing local-day path.
        if not task.get("passthrough") and task.get("mode") != "full_range":
            return task
        return self._FullRangeRun(task)

    def _range_mcp_source(self, task):
        """Only the current single-source case can be decided without touching client."""
        from .sources.mcp_adapter import _MCP_SUPPORTED, MCPAdapter

        sources = getattr(self, "sources_cfg", {})
        configs = sources.get("sources", {})
        if not configs.get("mcp", {}).get("enabled", False):
            return False
        if task.get("authoritative_source") and not task.get("allow_fallback", True):
            names = ["mcp"] if task["authoritative_source"] == "mcp" else []
        else:
            names = list(task.get("source_priority") or [])
            for source in [task.get("source"), *(sources.get("default_source_priority") or [])]:
                if source and source not in names:
                    names.append(source)
        enabled = [n for n in names if configs.get(n, {}).get("enabled", False)]
        adapter = getattr(self, "_adapters", {}).get("mcp")
        return (enabled == ["mcp"] and (adapter is None or type(adapter) is MCPAdapter)
                and (task.get("table"), task.get("freq", "daily")) in _MCP_SUPPORTED)

    def _reject_reversed_full_range(self, task, *, calculated=None, batch_id=None):
        """Reject a reversed whole-object window before A4, dependencies or a cold handshake."""
        if not isinstance(task, self._FullRangeRun):
            if getattr(task, "full_scope", None) is not None:
                return False
            task = self._range_run(task)
            if not isinstance(task, self._FullRangeRun):
                return False
        if calculated is None and self._date_range_empty(*task.configured):
            reason = "configured"
        else:
            if calculated is None:
                if not task.get("passthrough") or task.get("mode") == "full_range":
                    return False
                if not self._range_mcp_source(task):
                    return False
                # SPEC-T3-FULL-001: this read precedes the ordinary per-source try.
                # A failed read must not look like an absent cursor or a reversed window.
                key = ("mcp", task["table"], task.get("freq", "daily"))
                try:
                    last = self._get_safe_watermark(*key)
                except (TaskCancelled, _WriteScopeDeferred):
                    raise
                except Exception as exc:
                    batch = uuid.uuid4().hex
                    code = "FULL_SCOPE_WATERMARK_READ_FAILED"
                    logger.error(
                        "[%s] %s task=%s source=%s table=%s freq=%s observed=%s "
                        "configured=%s..%s outer=未计算 request=未发出 stage=watermark_read type=%s",
                        batch, code, task["name"], *key, task.observed, *task.configured,
                        type(exc).__name__,
                    )
                    try:
                        self.batch_audit.record(batch, task["name"], *key,
                                                0, 0, 0, 0, 0, "failed", code)
                    except (TaskCancelled, _WriteScopeDeferred):
                        raise
                    except Exception as audit_exc:
                        logger.error("[%s] AUDIT_UNAVAILABLE task=%s type=%s",
                                     batch, task["name"], type(audit_exc).__name__)
                    return True
                calculated = task.calculate(self, key[0], prefetched=(key, last))
            if not self._date_range_empty(*calculated):
                return False
            reason = "outer"
        batch_id = batch_id or uuid.uuid4().hex
        source = task.source_key[0] if task.source_key else task.get("source")
        error = "FULL_SCOPE_REVERSED_RANGE"
        logger.warning(
            "[%s] %s task=%s source=%s mode=%s observed=%s configured=%s..%s "
            "outer=%s reason=%s request=未发出",
            batch_id, error, task["name"], source, task.get("mode", "incremental"),
            task.observed, *task.configured,
            "%s..%s" % calculated if calculated is not None else "未计算", reason,
        )
        self.batch_audit.record(batch_id, task["name"], source, task.get("table"),
                                task.get("freq", "daily"), 0, 0, 0, 0, 0, "failed", error)
        return True

    def _execute_task(self, task: Dict) -> bool:
        """回退调度器：按 source_priority 依次尝试候选源，首个成功（含空数据）即止。

        数据源唯一化（2026-08-28）终态：唯一候选 = mcp。弹性入口保留（回退链/
        enabled 过滤逻辑不变），但唯一化后非 mcp 源在工厂即拒——如未来恢复某源，
        属显式运维决策（从 git 历史恢复 sources/__init__.py registry 并重估
        跨源复权基准一致性）。
        回退链优先级：task.source_priority > task.source > 全局 default_source_priority，
        每个候选再经「已启用 + supports_task(table,freq)」过滤。
        """
        scope = getattr(task, "full_scope", None)
        if scope is None and not isinstance(task, self._FullRangeRun):
            task = self._range_run(task)
            if self._reject_reversed_full_range(task):
                return False
        name = task["name"]
        table = task.get("table")
        freq = task.get("freq", "daily")
        # 工作包 D 防线 1 告警升级链（任务书 §1.4）：该表连续 N=3 批自洽偏离或
        # 单批偏离率 >5% → 阻断下一轮任务（标记 failed，水位不推进）。
        if table and self.qfq_invariant_should_block(table):
            logger.error(f"[task={name}] QFQ 写入自检阻断（{table} 连续偏离达阈值），"
                         f"本轮跳过，水位不推进。请排查 [QFQ-Invariant] 告警后重启 daemon 解除。")
            return False
        if scope is not None:
            chain = scope.source_chain(self, task)
        else:
            chain = self._resolve_source_chain(task)
        if not chain:
            logger.error(f"[task={name}] 无可用数据源（{table}/{freq}）："
                         f"source_priority/source 中无已启用且支持该表+freq 的源")
            return False
        last_err = None
        for idx, source in enumerate(chain):
            batch_id = f"{name}_{source}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
            if scope is not None:
                batch_id = scope.result["batch_id"]
            started_at = datetime.now().isoformat()
            try:
                ok = self._run_with_source(task, source, batch_id, started_at)
                if scope is not None and not ok:
                    return False
                if ok:
                    self._last_task_actual_source = source
                    if source != chain[0]:
                        logger.warning(f"[task={name}] ⚠️ 权威源回退生效：首选 {chain[0]} 不可用，"
                                       f"改用 {source}")
                    return True
                logger.warning(f"[task={name}] 源={source} 执行返回失败，尝试下一个候选 {chain[idx+1:]}")
            except TaskCancelled:
                # 用户停止：不得降级为「换源重试」（那等于把已停止的任务重新拉一遍）
                raise
            except _WriteScopeDeferred:
                # B4（六步③·2026-10-23）：让行超时 ⇒ 本批 defer（不是源故障，禁止换源重试）
                raise
            except Exception as e:
                if scope is not None:
                    raise
                last_err = e
                logger.warning(f"[task={name}] 源={source} 执行异常: {type(e).__name__}: {e}，"
                               f"尝试下一个候选")
        logger.error(f"[task={name}] 所有候选源均失败: {chain}；last_err={last_err}")
        return False

    def _needs_manual_qfq_cycle(self, task: Dict) -> bool:
        """Whether a direct GUI/CLI price task must own a QFQ cycle.

        Resident scheduling opens one cycle around the whole queue.  GUI and
        ``run_once`` call :meth:`execute_task` directly; before this guard those
        calls had no active cycle, so ``_advance_or_defer_watermark`` correctly
        failed closed but silently discarded the candidate watermark.  The
        manual task therefore wrote rows successfully while ``source_watermark``
        stayed absent/stale.

        Only QFQ-managed price tables are wrapped, and an already-open resident
        cycle is never nested.
        """
        if self._qfq_cycle_id is not None or not self.qfq_enabled():
            return False
        return self._qfq_config().can_coordinate_watermark(str(task.get("table", "")))

    def execute_task(self, task: Dict, mode: Optional[str] = None,
                     run_quality_audit: bool = True,
                     cancel_check=None,
                     progress_cb=None, *, full_scope=None) -> bool:
        """Public task entry shared by GUI, CLI and resident scheduling.

        The task is copied before the run so mode overrides cannot mutate the
        persisted/shared configuration. Every mode uses the same mandatory
        fetch -> align -> validate -> write pipeline.

        Direct GUI/CLI execution of a QFQ-managed price table owns a one-task
        coordination cycle.  This preserves the watermark gate instead of
        bypassing it, while fixing the historical PyQt full-pull behaviour where
        a successful write had no active cycle and therefore never created or
        advanced its watermark.
        """
        if mode not in (None, "full_range", "incremental"):
            raise ValueError(f"unsupported collection mode: {mode!r}")
        if full_scope is not None:
            return self._execute_scoped(task, mode, full_scope, run_quality_audit, cancel_check)
        run_task = dict(task)
        if mode is not None:
            run_task["mode"] = mode
        run_task = self._range_run(run_task)
        if self._reject_reversed_full_range(run_task):
            return False
        task_ok = False
        audit_ok = True
        owns_qfq_cycle = False
        self._last_qfq_cycle_summary = None
        self._last_task_actual_source = None
        self._last_task_watermark_candidate_created = False
        self._last_task_qfq_managed = bool(
            self.qfq_enabled()
            and self._qfq_config().can_coordinate_watermark(
                str(run_task.get("table", ""))))
        # 停止语义 v3.1：协作式停止谓词 + 续传游标会话。仅在一次性任务下发
        # cancel_check 时启用——常驻 daemon 链零变化（设计红线「零触碰 daemon 执行链」）。
        self._task_cancel_check = cancel_check
        self._task_cancelled = False
        self._task_resume = None
        # 段级进度回调（可选）：A4 修复段等待期文案需要把 A4 进度送到 GUI
        # ——停止等待提示若只承诺主循环粒度，用户会误判「没反应」。
        self._task_progress_cb = progress_cb
        try:
            if self._needs_manual_qfq_cycle(run_task):
                owns_qfq_cycle = self.qfq_begin_cycle() is not None
            task_ok = self._execute_task(run_task)
        except TaskCancelled:
            # 边界收口：本路径未到达任何水位提交点（水位保持）；QFQ cycle 悬置
            # （不调 qfq_run_post_ingest——v2 定案：停止代码不读写 cycle 状态机）；
            # 游标保留供下次续传（§9.2 R3）。
            self._task_cancelled = True
            _cursor = self._task_resume
            if _cursor is not None:
                try:
                    _cursor.mark_stopped(getattr(self, "_qfq_cycle_id", None))
                except Exception:
                    pass
            logger.info("[task=%s] 已按停止请求在边界收口（水位保持、游标保留）",
                        run_task.get("name"))
            raise
        finally:
            _cancelled = bool(self._task_cancelled)
            if (not _cancelled) and owns_qfq_cycle and self._qfq_cycle_id is not None:
                run_id = f"manual_{run_task.get('name', 'task')}_{uuid.uuid4().hex[:12]}"
                self._last_qfq_cycle_summary = self.qfq_run_post_ingest(run_id)
            if run_quality_audit and not _cancelled:
                # A5（Phase 1）：单任务入口同样走 task 域（只审本任务表 + 全局段）。
                _task_tbl = str(run_task.get("table", "") or "")
                if not _task_tbl:
                    logger.warning(
                        "[QualityAudit] task=%s 无 table 字段 ⇒ 审计范围保守取全库",
                        run_task.get("name"))
                audit_ok = self._run_full_quality_audit(
                    tables=[_task_tbl] if _task_tbl else None)
            # R3 清除规则：自然成功完成 → 游标清除（官方水位已接管）。
            if task_ok and not _cancelled and self._task_resume is not None:
                self._task_resume.clear(reason="completed")
            # T1：任务自然成功后清理批级断点（gate 关闭 no-op；异常不外溢）
            if task_ok and not _cancelled:
                try:
                    self.writer.batch_checkpoint_clear(
                        run_task.get("name", str(run_task.get("table", ""))),
                        str(run_task.get("table", "")),
                        str(run_task.get("freq", "daily")))
                except Exception as e:
                    logger.warning("[BatchCheckpoint] clear 异常（忽略）: %s", e)
            self._task_cancel_check = None
            self._task_resume = None
            self._task_progress_cb = None
        # A6（Phase 1，2026-10-31）：数据成败与审计完整性**分离**（D1 采纳）。
        # 旧语义 `task_ok and audit_ok` 让「数据已写入成功、只是审计没跑完」被判 failed
        # ——这是本案最大的客户可见伤害（3 个任务实际写入成功却显示红色失败）。
        # 新语义：数据成功即 True；审计未完整由 `_last_quality_audit['incomplete']`
        # 承载，并由 UI 显示第三态「数据成功·审计未完成」（绝不静默变绿，D1-①）。
        # ERROR 级日志保留（D1-②）；`QS_AUDIT_STRICT_FAIL=1` 逐位还原旧语义（D1-③）。
        _strict_fail = str(os.environ.get("QS_AUDIT_STRICT_FAIL", "0")
                           or "0").strip().lower() in ("1", "true", "yes", "on")
        if _strict_fail:
            return task_ok and audit_ok
        if task_ok and not audit_ok:
            logger.error(
                "[QualityAudit] task=%s 数据写入成功但审计未完整（第三态）——"
                "不计入任务失败；详见 run_state.quality_audit.incomplete",
                run_task.get("name"))
        return task_ok

    def _execute_scoped(self, task, mode, scope, audit, cancel_check):
        """SPEC-T3-FULL-001: the protected path uses the original source and writer channels."""
        from .full_scope import ScopeError
        if scope.started:
            raise ScopeError("REPLAY")
        try:
            with scope.exclusive(self):
                return self._run_scoped_locked(task, mode, scope, audit, cancel_check)
        except ScopeError as exc:
            scope.result.update(state="PENDING", reason=str(exc), complete=False)
            return False

    def _run_scoped_locked(self, task, mode, scope, audit, cancel_check):
        from .full_scope import ScopeError
        try:
            run = scope.prepare(self, task, mode)
            if not audit and not scope.outer_audit:
                raise ScopeError("AUDIT_SCOPE")
            scope.cancel_check = cancel_check
            scope.check_cancel()
            if scope.coordinated:
                if self.qfq_begin_cycle() is None:
                    raise ScopeError("QFQ_SCOPE")
            if not self._execute_task(run):
                raise ScopeError("INCOMPLETE")
            scope.verify_result(self)
            scope.finalize(self)
            if audit:
                ok = scope.quality(self)
                if not ok and os.environ.get("QS_AUDIT_STRICT_FAIL", "0").lower() in ("1","true","yes","on"):
                    return False
            return True
        except TaskCancelled:
            scope.interrupted()
            raise
        except _WriteScopeDeferred:
            scope.interrupted("DEFERRED")
            raise
        except Exception as exc:
            return scope.fail(self, exc)
        finally:
            self._sp_probe = None

    def execute_task_with_quality(self, task: Dict) -> bool:
        """Backward-compatible alias for the public task entry."""
        return self.execute_task(task, mode=task.get("mode"), run_quality_audit=True)

    # ---------------- 停止语义 v3.1：边界钩子 + 续传游标会话 ----------------
    def _task_boundary(self, unit_type: str, value) -> None:
        """日批/每股边界钩子：**先推进游标，再查取消**（§9.2 同一钩子两动作）。

        validator PASS + 写入提交之后调用。命中取消 → raise TaskCancelled；
        调用方负责 futures 收口（不派新 + 已运行等待）与水位不推进。
        """
        cursor = getattr(self, "_task_resume", None)
        if cursor is not None:
            cursor.advance(unit_type, value, getattr(self, "_qfq_cycle_id", None))
        check = getattr(self, "_task_cancel_check", None)
        if check is None:
            return
        try:
            hit = bool(check())
        except TaskCancelled:
            raise
        except Exception as e:
            logger.warning("[stop] 取消谓词异常（按未命中处理）: %s", e)
            hit = False
        if hit:
            raise TaskCancelled(
                f"stop requested at boundary {unit_type}={value}")
    def _bc_filter_completed(self, task_name, table, freq, windows):
        """T1：从预枚举窗口列表中剔除 status=completed 的批（gate 关闭时原样返回）。

        断点缺失 / 读取失败 → 原样返回（零回归：按现状全窗重跑）。
        """
        if not _is_batch_checkpoint_enabled():
            return windows
        try:
            done = self.writer.batch_checkpoint_load(task_name, table, freq)
        except Exception as e:
            logger.warning("[BatchCheckpoint] load 异常（按无断点全窗重跑）: %s", e)
            return windows
        if not done:
            return windows
        kept = [w for w in windows if done.get(str(w)) != "completed"]
        skipped = len(windows) - len(kept)
        if skipped:
            logger.info("[BatchCheckpoint] 断点续跑: %s/%s/%s 跳过 %d 个已完成批（共 %d）",
                        task_name, table, freq, skipped, len(windows))
        return kept

    def _bc_commit(self, task_name, table, freq, batch_id, window_key, wr) -> None:
        """T1：批级断点提交（fail-closed；gate 关闭/异常一律 no-op）。

        调用点必须在 ``writer.write()`` 已返回（本批写入提交成功）之后；写失败
        路径不调用本方法 ⇒ 不落断点 ⇒ 下次重跑该批（upsert 幂等保证安全）。
        返回 False（未提交）不回滚已写入数据，只是该窗口下次重放。
        """
        if not _is_batch_checkpoint_enabled():
            return
        try:
            self.writer.batch_checkpoint_commit(
                task_name, table, freq, str(window_key), batch_id, int(wr))
        except Exception as e:  # 断点设施绝不阻断主写入通道
            logger.warning("[BatchCheckpoint] commit 异常（不推进断点）: %s: %s",
                           type(e).__name__, e)


    def _emit_task_progress(self, msg: str) -> None:
        """段级进度上报（可选通道；无回调时静默，零副作用）。"""
        cb = getattr(self, "_task_progress_cb", None)
        if cb is None:
            return
        try:
            cb(msg)
        except Exception as e:
            logger.debug("[progress] 回调异常（忽略）: %s", e)

    def _a4_boundary(self, trade_date, idx: int, total: int) -> None:
        """A4 修复段边界：**先记录 A4 进度，再查取消谓词**（与主循环同谓词）。

        命中 → raise TaskCancelled（不再进入主增量；A4 已修复窗口保留在库）。
        """
        cursor = getattr(self, "_task_resume", None)
        if cursor is not None:
            cursor.advance_a4(trade_date, total=total)
        self._emit_task_progress(f"A4 修复段 {idx}/{total} 窗口完成（{trade_date}）")
        check = getattr(self, "_task_cancel_check", None)
        if check is None:
            return
        try:
            hit = bool(check())
        except TaskCancelled:
            raise
        except Exception as e:
            logger.warning("[stop] 取消谓词异常（按未命中处理）: %s", e)
            hit = False
        if hit:
            raise TaskCancelled(
                f"stop requested at A4 boundary {idx}/{total} ({trade_date})")

    def _open_day_resume(self, task: Dict, source: str, table: str, freq: str,
                         start: str, end: str) -> str:
        """日批路径游标会话 + R2 续传：命中则把 start 推进到 last_completed+1。

        仅一次性任务（cancel_check 非 None）启用；任一环节失败 → 返回原 start
        （v2 语义全窗执行，向安全侧降级）。
        """
        if getattr(self, "_task_cancel_check", None) is None:
            return start
        if not start or not end or str(start) > str(end):
            return start
        mode = task.get("mode", "incremental")
        try:
            wm = self._get_safe_watermark(source, table, freq)
            cursor = TaskResumeCursor(task.get("name", table), mode, start, end, wm)
        except Exception as e:
            logger.warning("[resume] 游标会话创建失败（降级 v2 全窗执行）: %s", e)
            return start
        self._task_resume = cursor
        try:
            data = cursor.try_resume(wm)
        except Exception as e:
            logger.warning("[resume] 续传判定失败（降级 v2 全窗执行）: %s", e)
            return start
        if not data:
            return start
        last = (data.get("last_completed") or {}).get("value")
        nxt = next_trade_date_after(str(last))
        if nxt and str(nxt) > str(start):
            logger.info("[resume] 续传生效: %s 从 %s 起拉（跳过 <= %s）", table, nxt, last)
            return nxt
        return start

    def _open_stock_resume(self, task: Dict, source: str, table: str, freq: str,
                           start: str, end: str, all_codes: list) -> list:
        """per_stock 路径游标会话 + R2 续传：命中则裁剪已完成前缀（§8.1 每股粒度）。

        游标 = 已完成证券的**连续前缀**末端，故绝不跳过未完成证券。
        """
        if getattr(self, "_task_cancel_check", None) is None:
            return all_codes
        mode = task.get("mode", "incremental")
        try:
            wm = self._get_safe_watermark(source, table, freq)
            cursor = TaskResumeCursor(task.get("name", table), mode, start, end, wm)
        except Exception as e:
            logger.warning("[resume] 游标会话创建失败（降级 v2）: %s", e)
            return all_codes
        self._task_resume = cursor
        try:
            data = cursor.try_resume(wm)
        except Exception as e:
            logger.warning("[resume] 续传判定失败（降级 v2）: %s", e)
            return all_codes
        if not data:
            return all_codes
        last = str((data.get("last_completed") or {}).get("value") or "")
        if last and last in all_codes:
            idx = all_codes.index(last)
            logger.info("[resume] 续传生效: %s 已完成前缀 %d 只（至 %s），从第 %d 只起拉",
                        table, idx + 1, last, idx + 2)
            return all_codes[idx + 1:]
        return all_codes

    def _run_with_source(self, task: Dict, source: str,
                         batch_id: str, started_at: str) -> bool:
        """执行单个源的数据采集流水线（拉取→对齐→校验→入库→水位推进）。

        由 _execute_task 回退调度器调用；source 为本次实际采用的源。
        """
        scope = getattr(task, "full_scope", None)
        name = task["name"]
        table = task["table"]
        freq = task.get("freq", "daily")
        codes_cfg = task.get("codes")

        # P2-4 权威源守卫（复权一致性，2026-07-21 用户批准，扩展支持 MCP 传输通道）：
        # 区分 transport_source（传输通道：xtquant/tushare/mcp）与 upstream_authority
        # （上游数据权威：xtquant）。MCP 仅作传输通道，其上游权威声明在 sources_config
        # （mcp.upstream_authority，默认 xtquant）。仅当声明的上游权威命中权威集才放行，
        # 绝不简单用 source in ("xtquant","mcp") 而不核查上游权威 lineage。
        # 分钟表权威上游=xtquant（三段式复权基准敏感）；日线权威上游=xtquant/tushare。
        # 显式能力错误（缺数据停更）优于混源静默污染（不可检测的错误答案）。
        # 若需历史回填，是一次性显式运维 + 重建全表复权列，绝不作日常 fallback。
        #
        # 数据源唯一化（2026-08-28）：唯一权威源 = MCP——transport 与 upstream_authority
        # 合一（2026-07-21"transport≠upstream"分离契约随唯一化废止，此为复权一致性
        # 契约变更留痕）。守卫收敛为单值集合；若现"生产写者被拒"意外（如某写者仍报
        # 旧身份），回退 = 恢复旧声明（git 历史）+ 登记，不在现场调参。
        def _declared_upstream(src: str) -> str:
            return "mcp"  # 唯一权威源

        MINUTE_UPSTREAM = {"mcp"}
        DAILY_UPSTREAM = {"mcp"}
        if table in ("stock_minutes", "etf_minutes"):
            up = _declared_upstream(source)
            if up not in MINUTE_UPSTREAM:
                logger.error(
                    f"[task={name}] 分钟表 {table} 上游权威必须=mcp"
                    f"（transport={source}，declared_upstream={up}，数据源唯一化 2026-08-28——"
                    f"2026-07-21 分离契约已废止），拒绝写入以避免跨源复权基准漂移。"
                    f"若需历史回填请显式运维并重建全表复权列。")
                return False
        elif table in ("stock_daily", "etf_daily"):
            up = _declared_upstream(source)
            if up not in DAILY_UPSTREAM:
                logger.error(
                    f"[task={name}] 日线表 {table} 上游权威必须=mcp"
                    f"（transport={source}，declared_upstream={up}，数据源唯一化 2026-08-28——"
                    f"2026-07-21 分离契约已废止），拒绝写入以避免跨源复权基准台阶。"
                    f"若需历史回填请显式运维并重建全表复权列。")
                return False

        # 通用权威源守卫（task 级 authoritative_source 声明，覆盖所有表类型）
        authoritative = task.get("authoritative_source")
        if authoritative and source != authoritative:
            allow_fb = task.get("allow_fallback", True)
            if not allow_fb:
                # allow_fallback=false：严格锁定，拒绝任何非权威源写入
                logger.error(
                    f"[task={name}] 任务权威源锁定为 {authoritative}"
                    f"（allow_fallback=false），拒绝用 {source} 写入。")
                return False
            else:
                # allow_fallback=true：允许回退源，但记录 warning
                logger.warning(
                    f"[task={name}] 当前源 {source} 非权威源 {authoritative}"
                    f"（allow_fallback=true，作为回退写入）。")

        logger.info(f"[{batch_id}] === START task={name} source={source} table={table}/{freq} ===")

        # 全市场（ALL）→ 逐只股票并行拉取+入库
        # baostock/akshare/xtquant: 按股票遍历（每只一次API）
        # tushare 日线 + 流通股本: 按交易日遍历（每天一次全市场），效率高 10 倍
        # ETF 日线（fund_daily）: 按 ts_code 遍历（trade_date 全市场模式有权限限制），走 per_stock
        # 【MCP 例外】：MCP 的 export_dataset 是全量导出模型（一次按时间范围拉全市场），
        # 逐只拉取会有 5000+ 次 job 创建开销（单只~100s，全市场 18 小时，不可接受）。
        # 故 MCP 行情表跳过 per_stock，走下面的普通全量路径（fetch_table codes=None）。
        is_all_market = codes_cfg == ["ALL"] or codes_cfg == "ALL" or codes_cfg is None
        # 数据源唯一化（2026-08-28）：以下 tushare/per_stock 分支不可达（source 恒=mcp，
        # 工厂仅注册 mcp）——保留作历史路径文档；恢复属显式运维决策。
        if is_all_market and source == "tushare" and table in ("stock_daily", "stock_float_share", "stock_daily_valuation"):
            return self._execute_task_per_trade_date(task, batch_id, started_at, source)
        if (is_all_market and source != "mcp"
                and table in ("stock_daily", "stock_minutes", "index_daily", "etf_daily", "etf_minutes", "fin_indicator", "stock_daily_valuation", "stock_dividend")):
            return self._execute_task_per_stock(task, batch_id, started_at, source)

        # 普通模式（指定 codes 或非全市场）
        rows_raw = rows_aligned = rows_passed = rows_rejected = rows_written = 0
        try:
            # 1. 确定拉取时间范围
            mode = task.get("mode", "incremental")
            if isinstance(task, self._FullRangeRun):
                start, end = task.calculate(self, source)
                last = task.last
            else:
                last = self._get_safe_watermark(source, table, freq) if scope is None else None
                if mode == "full_range":
                    start = task.get("start_date", "2018-01-01")
                    end = task.get("end_date") or datetime.now().strftime("%Y-%m-%d")
                else:
                    start = self._bump_date(last) or task.get("start_date", "2020-01-01")
                    end = datetime.now().strftime("%Y-%m-%d")
            if mode == "full_range":
                logger.info(f"[{batch_id}] FULL_RANGE: {start} → {end} (忽略水位线 {last})")
            else:
                logger.info(f"[{batch_id}] INCREMENTAL: {start} → {end} (last_watermark={last})")
                if not last:
                    # ── D7（2026-10-13 六步①统一方案·②审裁②）──────────────────────
                    # **无锚点（首次/升级后）⇒「增量」静默退化为全量**：原实现照常全区间拉取
                    # 且不向调用方提示，是客户「以为只拉一点、结果两天跑不完」的**第一因**
                    # （移交件 §7.4）。处置：显式 WARNING + **「建基线」语义** + 天数/量级暴露
                    # + 下游后果提示（避免只治下游）。
                    try:
                        _nd = (datetime.strptime(end, "%Y-%m-%d")
                               - datetime.strptime(start, "%Y-%m-%d")).days
                    except Exception:
                        _nd = -1
                    _scale = {
                        "stock_minutes": "全市场分钟级（≈4.8 亿行量级）",
                        "etf_minutes": "全市场 ETF 分钟级（≈亿行量级）",
                        "stock_daily": "全市场日线（≈千万行量级）",
                        "etf_daily": "全市场 ETF 日线（≈百万行量级）",
                    }.get(table, "全历史口径")
                    logger.warning(
                        f"[{batch_id}] **无锚点（首次/升级后）⇒ 增量退化为「建基线」全量拉取**："
                        f"{start} → {end}（≈{_nd} 天，{_scale}）——**代价显著**"
                        f"（小时至数十小时量级），完成后将产生大量因子事件、可能触发全市场重锚；"
                        f"**如需中止请立即停止本任务**。")

            if self._date_range_empty(start, end):
                if self._reject_reversed_full_range(task, calculated=(start, end), batch_id=batch_id):
                    return False
                logger.info(f"[{batch_id}] 水位已追平，无需拉取: {start} > {end}")
                self.batch_audit.record(batch_id, name, source, table, freq,
                                        0, 0, 0, 0, 0, "empty", None, started_at)
                return True

            # 2. 拉取
            adapter = self._get_adapter(source, task)
            if scope is not None:
                scope.check_adapter(adapter)

            # A4 变更检测：增量模式 + MCP 源时，拉取前检测云端更新并局部重拉
            _a4_verdict = 0
            if mode != "full_range":
                _a4_verdict = self._check_cloud_updates_and_repull(source, table, freq, adapter, batch_id)

            # 同 candidate 幂等短路（2026-09-20 批准，建议 1）：
            # A4 判「无需重拉」+ 水位被 qfq gate hold ⇒ 本轮重放必然同产 ⇒ 跳过拉取。
            # 详情与四条判据见模块级 should_skip_deferred_replay。
            if mode != "full_range":
                _skip, _why = self._maybe_skip_deferred_replay(source, table, freq, _a4_verdict, batch_id)
                if _skip:
                    self.batch_audit.record(batch_id, name, source, table, freq,
                                            0, 0, 0, 0, 0, "empty",
                                            "deferred_replay_short_circuit: " + _why, started_at)
                    logger.info(f"[{batch_id}] 同 candidate 幂等短路：跳过本轮重放（{_why}）")
                    return True
                # 真实拉取 ⇒ 刷新锚（30 天强放旁路的计时起点）
                self._deferred_replay_last_pull["%s:%s:%s" % (source, table, freq)] = time.time()

            # stock_daily 任务：自动先拉依赖表 stock_daily_valuation
            # 范围跟随 stock_daily：start 前推 30 自然日（≈20交易日），满足回测/采集期
            # 近20日 circ_mv 回看，避免 stock_daily 最早一段 is_delisting_risk 退化为 close<1 兜底
            if table == "stock_daily" and scope is None:
                sdv_task = next((t for t in self.tasks_cfg.get("tasks", [])
                                 if t.get("table") == "stock_daily_valuation"), None)
                if sdv_task and sdv_task.get("enabled", True):
                    try:
                        import datetime as _dt
                        _sdv_start = (_dt.datetime.strptime(start, "%Y-%m-%d") - _dt.timedelta(days=30)).strftime("%Y-%m-%d")
                        _sdv_run = dict(sdv_task)   # 浅拷贝：不污染 tasks_cfg 原对象/磁盘配置
                        _sdv_run["mode"] = "full_range"
                        _sdv_run["start_date"] = _sdv_start
                        _sdv_run["end_date"] = end
                        logger.info(f"[{batch_id}] 自动触发依赖表 stock_daily_valuation（跟随范围 {_sdv_start}→{end}）...")
                        self._execute_task(_sdv_run)
                    except Exception as e:
                        logger.warning(f"[{batch_id}] 依赖表拉取失败: {e}")

            # stock_daily 任务：自动先拉依赖表 stock_namechange（ST 更名历史，hidden 任务）。
            # 适配 stock_daily 所有数据源（tushare/akshare/baostock/xtquant），
            # 只需首次触发全量拉取（7445 行深市简称变更），后续复用已入库数据。
            # is_st_reliable PIT 依赖 namechange，缺失时留 False 不阻断主流程。
            nc_pull_failed = False   # F-1（D-4）：区分「网络拉取失败」与「依赖表缺失/未准备」
            if table == "stock_daily" and scope is None:
                nc_task = next((t for t in self.tasks_cfg.get("tasks", [])
                                 if t.get("table") == "stock_namechange"), None)
                if nc_task and nc_task.get("enabled", True):
                    try:
                        _nc_cnt = self.writer.execute_read("SELECT COUNT(*) FROM stock_namechange")[0][0]
                        if _nc_cnt == 0:
                            logger.info(f"[{batch_id}] 自动触发依赖表 stock_namechange（首次全量拉取）...")
                            _nc_run = dict(nc_task)
                            _nc_run["mode"] = "full_range"
                            self._execute_task(_nc_run)
                    except Exception as e:
                        nc_pull_failed = True   # 网络语义不变：既有重试+告警
                        logger.warning(f"[{batch_id}] 依赖表 stock_namechange 拉取失败（is_st_reliable 留 False）: {e}")

            codes = task.get("codes")
            adapter.configure_execution(task)

            # === 类别B passthrough 路由：跳过权威源守卫/aligner/validator/watermark ===
            # task 配置 passthrough=true（collector_tasks.json）即路由到专用路径，
            # 直接 query_snapshot 取 raw → CREATE OR REPLACE TABLE 全量覆盖 → 不推进水位。
            if task.get("passthrough"):
                return self._run_passthrough_task(
                    task, batch_id, source, started_at, adapter)

            # === WP7-E3 阶段 2B：流式分片路径（仅 mcp 源 + 5 类行情大表）===
            # 逐片 align→validate→write（累加计数器），循环外门禁一次 + 水位推进一次。
            # 与普通路径语义等价：水位推进时机不变、门禁用累计计数、aligner/validator
            # 调用方式不变。非 mcp 源或非行情大表 → 走原普通路径（零影响）。
            from .sources.mcp_adapter import MCPAdapter
            _use_streaming = (
                source == "mcp"
                and isinstance(adapter, MCPAdapter)
                and table in MCPAdapter._STREAMING_TABLES
                and hasattr(adapter, "fetch_table_streaming"))
            if _use_streaming:
                return self._run_with_source_streaming(
                    task, source, batch_id, started_at, adapter,
                    table, freq, codes, start, end)

            raw_df, metadata = adapter.fetch_table(table, start, end, freq=freq, codes=codes)
            rows_raw = len(raw_df)
            if scope is not None:
                scope.receive(metadata)
                scope.raw = rows_raw
                if not rows_raw:
                    return True
            if rows_raw == 0:
                logger.info(f"[{batch_id}] no new data, skip")
                self.batch_audit.record(batch_id, name, source, table, freq,
                                        0, 0, 0, 0, 0, "empty", None, started_at)
                return True

            # P-D14b（K-001 防复发）：日线表写入点 trade_date 归零归一。
            # 根因（探针 P1，2026-08-27）：MCP 补拉（日线）trade_date 可能为
            # 含 08:00:00 时刻的 datetime64/字符串，经 aligner.to_ms_timestamp 的
            # pd.Timestamp 路径（保留时刻）→ 08:00 CST（=UTC 日界，%86400000=0），
            # 与正常 00:00（%86400000=57600000）形成双 time 值（K-001 范围审计批准：
            # 覆盖 etf_daily 8244 + stock_daily 16619 行——同一 MCP 补拉路径）。
            # 修复：在 align 前把日线表日期列统一归零为纯日期（含时刻只取日期）。
            # 不动全局 to_ms_timestamp（分钟数据依赖时刻）。
            if table in ("stock_daily", "etf_daily"):
                _date_cols = [c for c in ("trade_date", "date") if c in raw_df.columns]
                if _date_cols:
                    _c = _date_cols[0]
                    try:
                        _arr = raw_df[_c].astype(str).str.strip()
                        _arr = _arr.str.replace(r"\s.*$", "", regex=True)  # 去时刻（含 08:00:00）
                        _arr = _arr.str.replace("-", "")
                        raw_df[_c] = _arr
                    except Exception as _e:
                        logger.warning(
                            f"[{batch_id}] {table} trade_date 归零失败（跳过，K-001 防复发）: {_e}")

            # 3. 对齐（硬编码，不可跳过）
            # 日线/分钟任务：自动拉取 adj_factor 传给 aligner 计算 8 个复权字段
            # baostock 路径：adapter 已提供 front/back（3 次 adjustflag），不需 adj_factor
            # tushare 路径：用 adj_factor 计算 front/back；ETF 用 fund_adj
            adj_factor_df = None
            if table in ("stock_daily", "stock_minutes", "etf_daily") and source == "tushare":
                # 从已拉取的 raw_df 提取 codes（兼容全市场拉取无 task.codes 的情况）
                raw_codes = codes
                if not raw_codes and len(raw_df) > 0:
                    code_col = next((c for c in ["ts_code", "code", "stock_code", "股票代码"]
                                     if c in raw_df.columns), None)
                    if code_col:
                        raw_codes = raw_df[code_col].unique().tolist()
                is_etf = (table in ("etf_daily", "etf_minutes"))
                adj_factor_df = self._fetch_adj_factor(adapter, raw_codes, start, end, is_etf=is_etf)
            elif (source == "mcp" and table in ("stock_daily", "stock_minutes", "etf_daily", "etf_minutes")
                  and "adj_factor" in raw_df.columns):
                # P2-4 §7.2-B 补齐：普通模式（指定 codes）与 per_stock 路径对称。
                # raw_df 已含 adj_factor 列（原样返回），直接提取并标准化为 aligner 期望格式，
                # 走 aligner tushare 计算路径（front=raw×adj_i/adj_latest, back=raw×adj_i/adj_earliest）。
                from .sources.mcp_adapter import normalize_mcp_adj_factor_df
                asset_type = "ETF" if table.startswith("etf") else "STOCK"
                adj_factor_df = normalize_mcp_adj_factor_df(raw_df, freq, asset_type)
                # 严格对齐 aligner._apply_qfq 期望的列名（code / time / adj_factor），
                # 避免 merge 时列名不匹配导致 KeyError（P3-2 第8个 bug 防御）。
                tk = self.aligner.schemas[table].get("time_key", "time")
                rename_map = {}
                if "time" in adj_factor_df.columns and tk != "time":
                    rename_map["time"] = tk
                if "code" not in adj_factor_df.columns and adj_factor_df.columns[0] != "code":
                    rename_map[adj_factor_df.columns[0]] = "code"
                if rename_map:
                    adj_factor_df = adj_factor_df.rename(columns=rename_map)
                if len(adj_factor_df) == 0:
                    logger.warning(f"[{batch_id}] MCP adj_factor 标准化后为空（表={table}），"
                                   f"复权字段将留 NULL")
                # P3-2 第8个 bug 根因修复：raw_df 仍含原始 adj_factor 列（MCP 原样返回），
                # 而 aligner._apply_qfq 的 merge(right=adj_factor_df 也含 adj_factor) 会产生
                # adj_factor_x/adj_factor_y 列名冲突 → merged["adj_factor"] KeyError。
                # daemon 已单独提取 adj_factor_df（不走 aligner 字段映射），此处从 raw_df 显式
                # drop 原始 adj_factor 列，确保 df(left) 不含该列，merge 不冲突。
                # 注：aligner._map_columns 用 rename（不删列），故仅删 column_map 条目不足以去列，
                # 必须在此处 drop。
                if "adj_factor" in raw_df.columns:
                    raw_df = raw_df.drop(columns=["adj_factor"]).reset_index(drop=True)
            # Step 5：stock_float_share 补算 circ_mv 需要收盘价（从 stock_daily 查）
            close_df = None
            if table == "stock_float_share":
                # 提取本次拉取涉及的 codes：
                #   - tushare 路径已赋值 raw_codes（具体 ts_code 列表）
                #   - 非 tushare 路径或 codes_cfg=['ALL']/None → 从 raw_df 提取实际 code
                # 关键：codes=['ALL'] / None / 空 都不能直接用，必须 fallback 到 raw_df
                fs_codes = None
                try:
                    fs_codes = raw_codes  # tushare 路径已赋值（具体 codes）
                except NameError:
                    fs_codes = codes  # task.codes，可能是 ['ALL']/None/具体列表
                # codes_cfg 是 ['ALL'] / None / 空 → 视为无具体 codes，必须从 raw_df 提取
                fs_codes_is_placeholder = (
                    not fs_codes
                    or (isinstance(fs_codes, list) and len(fs_codes) == 1
                        and str(fs_codes[0]).upper() in ("ALL", "NONE"))
                )
                if (fs_codes_is_placeholder or not fs_codes) and len(raw_df) > 0:
                    code_col = next((c for c in ["code", "stock_code", "ts_code", "股票代码"]
                                     if c in raw_df.columns), None)
                    if code_col:
                        fs_codes = raw_df[code_col].unique().tolist()
                close_df = self._prepare_close_df(fs_codes, start, end)
            # stock_daily 任务额外准备：namechange（从已入库读取）+ valuation（delisting_risk 兜底）
            # namechange 已由上方 auto-trigger 保证入库，此处仅从 DB 读（零网络开销）
            namechange_df = None
            valuation_df = None
            if table == "stock_daily":
                try:
                    namechange_df = self._prepare_namechange_df()
                except Exception as e:
                    logger.warning(f"[{batch_id}] namechange 准备失败: {e}")
                try:
                    valuation_df = self._prepare_valuation_df(start, end)
                except Exception as e:
                    logger.warning(f"[{batch_id}] valuation 准备失败: {e}")
                # F-1（D-4 2026-10-10）：依赖表缺失/未准备 → fail-loud（网络失败不触发）
                if not self._namechange_gate(namechange_df, batch_id, pull_failed=nc_pull_failed):
                    raise RuntimeError(
                        "依赖表 stock_namechange 缺失/未准备：拒绝写入 stock_daily"
                        "（防 is_st_reliable 静默全 False）")
            etf_daily_bounds_df = None
            if table == "etf_basic":
                etf_daily_bounds_df = self._prepare_etf_daily_bounds()
            # 工作包 D（R3/补充 B）：快照先存调用栈局部变量，同一份同时供 align
            # 与写入自检（防线 1 口径 A）；禁止实例级缓存（多线程竞争）。
            _qfq_snap = self._qfq_snapshot_kwargs(table, batch_id)
            std_df, align_meta = self.aligner.align(raw_df, table, source,
                                                     adj_factor_df=adj_factor_df,
                                                     close_df=close_df,
                                                     namechange_df=namechange_df,
                                                     valuation_df=valuation_df,
                                                     etf_daily_bounds_df=etf_daily_bounds_df,
                                                     freq=freq,
                                                     **_qfq_snap)
            rows_aligned = len(std_df)
            # F-3（D-4 2026-10-10）：ST 真值覆盖率门——fail-loud，防静默写全 False
            if table == "stock_daily" and not self._st_coverage_gate(std_df, namechange_df, batch_id):
                raise RuntimeError(
                    "ST 覆盖率门未过：namechange 有 ST 记录但 is_st_reliable 全为 False（推导未生效）")

            # 4. 校验（硬编码 + 失败进 Quarantine [E-2]）
            res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
            rows_passed = len(res.passed_df)
            rows_rejected = len(res.rejected_rows)
            if scope is not None:
                scope.rejected = rows_rejected
                scope.observe_validated(res.passed_df, rows_raw, rows_rejected)
            # 修复（2026-08-03 _run_with_source 拒绝率阈值）：之前没传 is_reject=True 和 source，
            # 导致拒绝率用拉取失败率阈值（0.01%）而非拒绝率阈值（应放宽）。MCP/xtquant
            # 的拒绝率应放宽到 1%（QuestDB/xtquant 数据异常行属正常质量过滤）。
            accepted, reject_rate, threshold = self._failure_gate(
                task, rows_rejected, rows_raw, source=source, is_reject=True,
                freq=freq)
            if not accepted or (rows_raw > 0 and rows_passed == 0):
                raise RuntimeError(
                    f"校验拒绝率超限或无可入库数据: rejected={rows_rejected}/{rows_raw} "
                    f"rate={reject_rate:.6%}, threshold={threshold:.6%}")

            # 5. 入库（幂等）
            write_new = write_updated = 0
            _acct_degraded = 0          # R1 write-integrity：记账失效批计数（-1 哨兵）
            if rows_passed > 0:
                wr = self._stamp_and_write(res, table, batch_id, source, task=task,
                                           adj_latest_map=_qfq_snap.get("adj_latest_map"))
                rows_written = wr
                _wr_new = getattr(wr, "new", 0)
                _wr_updated = getattr(wr, "updated", 0)
                if _wr_new < 0 or _wr_updated < 0:
                    # R1 哨兵：pre-count 记账失效 → 不累计假数、审计账本写 NULL（裁定③）
                    _acct_degraded += 1
                    write_new = None
                    write_updated = None
                else:
                    write_new = _wr_new
                    write_updated = _wr_updated
                if scope is not None:
                    return True
                # T1：写入成功后提交批级断点（fail-closed；gate 关闭 no-op）
                self._bc_commit(name, table, freq, batch_id,
                                self._max_date(res.passed_df, table), wr)

            # 6. 水位推进（仅成功）
            if task.get("dataset_kind") == "snapshot":
                new_watermark = self._snapshot_watermark(end)
            else:
                new_watermark = self._max_date(res.passed_df, table)
            if new_watermark:
                # 红线：水位推进唯一入口（qfq enabled 时四价格表延迟提交）
                self._advance_or_defer_watermark(source, table, freq, new_watermark, batch_id)

            # R1：degraded 批汇总行显示 ? 并行尾追加 accounting-degraded 计数（与
            # writer 侧「新增 ? + 更新 ? 记账失效」同口径；正常批逐位不变）
            _new_txt = write_new if write_new is not None else "?"
            _upd_txt = write_updated if write_updated is not None else "?"
            logger.info(f"[{batch_id}] ✅ raw={rows_raw} aligned={rows_aligned} "
                        f"passed={rows_passed} rejected={rows_rejected} written={rows_written} "
                        f"(new {_new_txt} + upd {_upd_txt}) "
                        f"watermark→{new_watermark}"
                        + (f" accounting-degraded={_acct_degraded}" if _acct_degraded else ""))
            # P1-⑥ 追溯：MCP qfq→raw 还原行数 metadata.restored_rows（由
            # mcp_adapter._restore_to_raw 产出）仅作 metadata 追溯，**不并入 rows_fixed**。
            # rows_fixed 的语义是 validator 的修正计数（res.fixed_count），
            # 而 restored_rows 是全部数据的还原总量（960 万），相加会导致
            # StageCountConservation 校验失败（aligned != passed+rejected+fixed）。
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    rows_raw, rows_aligned, rows_passed, rows_rejected,
                                    rows_written, "success", None, started_at,
                                    rows_new=write_new, rows_updated=write_updated,
                                    rows_fixed=res.fixed_count or 0)
            # A4：增量拉取成功后持久化 last_sync 基准（按 table 粒度）
            if mode != "full_range":
                try:
                    from .update_detector import save_last_sync
                    save_last_sync(self.writer.shared_conn(), table)
                except Exception:
                    pass  # last_sync 持久化失败不影响采集
            return True

        except TaskCancelled:
            # 协作式停止：不记为批次失败、不改水位，向上抛给 execute_task 收口
            raise
        except Exception as e:
            if scope is not None:
                scope.classify_error(e)
            logger.error(f"[{batch_id}] ❌ FAILED: {e}", exc_info=True)
            logger.error("[%s] 写失败判别特征: %s",
                 batch_id, _assemble_write_failure_features(table, batch_id, e))
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    rows_raw, rows_aligned, rows_passed, rows_rejected,
                                    rows_written, "failed", str(e), started_at)
            return False  # 不推进水位，下周期重试

    # ------------------------------------------------------------------
    # QFQ 复权基准 bug 修复（2026-08-14）：全局因子快照统一构建
    # ------------------------------------------------------------------
    _QFQ_PRICE_TABLES = frozenset({"stock_daily", "stock_minutes",
                                    "etf_daily", "etf_minutes"})

    def _load_qfq_global_snapshot(self, table: str):
        """从 qfq_aux.db 实时读取全局因子基准（adj_latest / adj_earliest per code）。

        QFQ 复权基准 bug 修复：aligner._apply_qfq 现要求调用方必须传入全局快照，
        禁止批次内 groupby 作基准（流式分片窗口不含最新因子时 front 会被错算成 raw，
        实测 1442 万行被破坏——2026-08-14）。

        - ETF 表读 fund_adj，STOCK 表读 adj_factor（修复 ETF 读错表缺陷）；
        - 实时读 qfq_aux.db（不依赖 adj_factor_snapshot 缓存，修复快照陈旧风险）；
        - 非价格表返回 (None, None)（aligner 直通，不触发 QFQ）。

        Returns:
            (adj_latest_map, adj_earliest_map)：{裸码: 因子值}；非价格表返回 (None, None)。
        """
        # T3 抽取（2026-09-14）：实现已移至 pipeline/qfq_snapshot.py（甲形态显式入参）。
        # 保留同序守卫——原实现先判价格表、后解析 aux/db 路径；勿改为先求值入参。
        if table not in self._QFQ_PRICE_TABLES:
            return None, None
        return load_qfq_global_snapshot(
            table,
            price_tables=self._QFQ_PRICE_TABLES,
            qfq_aux_path=self._qfq_aux_path(),
            main_db_path=getattr(self.writer, "db_path", None))

    def _qfq_snapshot_kwargs(self, table: str, batch_id: str = "") -> Dict:
        """价格表 align 调用的全局快照 kwargs（非价格表返回空 dict 直通）。

        用法：self.aligner.align(..., **self._qfq_snapshot_kwargs(table, batch_id))
        自动展开为 adj_latest_map=..., adj_earliest_map=...（价格表）或 {}（非价格表）。
        """
        # T3 抽取：实现移至 pipeline/qfq_snapshot.py；保留同序守卫（非价格表不解析路径）
        if table not in self._QFQ_PRICE_TABLES:
            return {}
        return qfq_snapshot_kwargs(
            table, batch_id,
            price_tables=self._QFQ_PRICE_TABLES,
            qfq_aux_path=self._qfq_aux_path(),
            main_db_path=getattr(self.writer, "db_path", None))

    def _run_with_source_streaming(self, task: Dict, source: str, batch_id: str,
                                    started_at: str, adapter,
                                    table: str, freq: str, codes,
                                    start: str, end: str) -> bool:
        """WP7-E3 阶段 2B：行情大表流式分片路径（逐片 align→validate→write）。

        与普通 _run_with_source 语义等价：
        - 水位推进：全部片写完后一次（与普通路径一致，不改 A1 修复后语义）；
        - 门禁：用累计 raw/rejected 计数一次判定（仿 per_trade_date 路径）；
        - aligner/validator/writer：调用方式不变，只是每片调一次。
        内存收益：fetch_table_streaming 逐片 yield 不 concat，峰值=单分片量级。
        """
        scope = getattr(task, "full_scope", None)
        name = task.get("name", table)
        # 停止语义 v3.1 R2：续传游标命中则把起点推进到 last_completed+1
        if scope is None:
            start = self._open_day_resume(task, source, table, freq, start, end)
        rows_raw = rows_aligned = rows_passed = rows_rejected = rows_written = 0
        write_new = write_updated = 0
        _acct_degraded = 0          # R1 write-integrity：记账失效分片计数（-1 哨兵）
        last_passed_df = None
        fixed_count = 0
        # A1a 阶段打点（2026-09-14）：**按批累计、末尾一行汇总**（非按分片逐行，避开热路径）。
        # 目的：定位端到端耗时构成（写段外 vs 写段内）。纯日志，零行为变更。
        import time as _tprobe
        _sp_t0 = _tprobe.perf_counter()
        # 2026-11-11（节点⑳·R-03/耗时结构）：`_sp` 原有三桶（align/validate/write），
        # 其余全部落入 `other`（实测 stock_minutes 2246.6s / etf_minutes 926.4s 为黑盒）。
        # 新增两桶把 `other` 主体拆开：
        #   fetch = 等待下一个 shard（= 线1 还原 + export 取数，发生在 next() 内）
        #   norm  = normalize_mcp_adj_factor_df（每分片重复的 adj_factor 标准化）
        # 残余 other 仍为 total - 五桶（真正的「其他」）。
        _sp = {"align": 0.0, "validate": 0.0, "write": 0.0, "fetch": 0.0, "norm": 0.0}
        _sp_shards = 0
        self._sp_probe = _sp          # 供 _stamp_and_write 累计 write 桶三分（下一刀）
        # QFQ 快照优化：流式路径入口预查一次全局快照（循环内复用，避免每分片
        # 重复查 SQLite——实测每分片 8s × 200 分片 = 28min 纯开销）
        _qfq_snap = self._qfq_snapshot_kwargs(table, batch_id)
        # 【M-1 2026-10-11，方案 docs/st-truth-path-coverage-design-20261011.md】
        # 分片流式路径此前**未向 aligner 传 namechange_df/valuation_df** ⇒ stock_daily 的
        # is_st_reliable/is_delisting_risk/估值字段恒为 False/NULL，且每轮批次都会覆盖此前
        # 正确值（2026-10-10 事故根因）。此处按 stock_daily 准备依赖；其余表保持 None ⇒
        # 行为逐位不变。
        _nc_df = None
        _val_df = None
        if table == "stock_daily":
            try:
                _nc_df = self._prepare_namechange_df()
            except Exception as e:
                logger.warning(f"[{batch_id}] namechange 准备失败（分片路径）: {e}")
                _nc_df = None
            try:
                _val_df = self._prepare_valuation_df(start, end)
            except Exception as e:
                logger.warning(f"[{batch_id}] valuation 准备失败（分片路径）: {e}")
                _val_df = None
            # F-1（M-2）：依赖表缺失/未准备 → fail-loud（本路径不触发网络拉取 ⇒ pull_failed=False）
            if not self._namechange_gate(_nc_df, batch_id, pull_failed=False):
                return False
        # CASE-003b（2026-09-08）：流式路径快照新鲜度——预查快照在拉取前构建，
        # 全新机冷启动（首分片还原触发 aux 注入）发生在拉取中，预查快照陈旧为空
        # → 对齐器按 2026-08-14 防线正确 fail-fast。修复：首分片处理时若快照为空
        # 且为价格表，重建一次（此时冷启动注入已落库）；仍空则维持 fail-fast 语义。
        _snap_refreshed = False
        try:
            meta, shard_iter = adapter.fetch_table_streaming(
                table, start, end, freq=freq, codes=codes)
            if scope is not None:
                scope.receive(meta)
            # R-03 埋点（2026-11-12 修正）：必须用**显式 next()** 计时。
            # 首版用 `for df_shard in shard_iter:` + 循环内累加 `now - _t_fetch` 是错的——
            # `_t_fetch` 在上一轮**循环体开头**重置，故下一轮累加值 =
            # 「上一轮 align+validate+write 全长 + 本轮纯等待」，导致 fetch 虚高到接近 total
            # （实测 stock_minutes fetch=6800.6s 而 total=6821.1s，五段之和 11907.5s > total
            #  ⇒ 自证重复累计）。改 while+next 后，fetch 只含「等下一个分片」的纯等待
            # （= export 取数 + 线1 还原 中发生在 next() 内的部分）。
            _shard_it = iter(shard_iter)
            while True:
                _t_fetch = _tprobe.perf_counter()
                try:
                    df_shard = next(_shard_it)
                except StopIteration:
                    break
                _sp["fetch"] += _tprobe.perf_counter() - _t_fetch
                if scope is not None:
                    scope.check_cancel()
                if len(df_shard) == 0:
                    continue
                if (not _snap_refreshed and table in self._QFQ_PRICE_TABLES
                        and not _qfq_snap.get("adj_latest_map")):
                    _snap_refreshed = True  # 只重建一次，防循环内重复查
                    _refreshed = self._qfq_snapshot_kwargs(
                        table, batch_id + ":snap-refresh")
                    if _refreshed.get("adj_latest_map"):
                        _qfq_snap = _refreshed
                        logger.info(
                            f"[{batch_id}] [QFQ] 流式快照新鲜度重建：{table} 预查为空"
                            f"（冷启动已注入），重建获 "
                            f"{len(_refreshed['adj_latest_map'])} code")
                rows_raw += len(df_shard)
                _sp_shards += 1
                # adj_factor 提取（与普通路径 636-652 一致）
                adj_factor_df = None
                if (source == "mcp" and table in ("stock_daily", "stock_minutes",
                       "etf_daily", "etf_minutes") and "adj_factor" in df_shard.columns):
                    from .sources.mcp_adapter import normalize_mcp_adj_factor_df
                    asset_type = "ETF" if table.startswith("etf") else "STOCK"
                    _t_norm = _tprobe.perf_counter()   # R-03 埋点
                    adj_factor_df = normalize_mcp_adj_factor_df(df_shard, freq, asset_type)
                    _sp["norm"] += _tprobe.perf_counter() - _t_norm
                    tk = self.aligner.schemas[table].get("time_key", "time")
                    rename_map = {}
                    if "time" in adj_factor_df.columns and tk != "time":
                        rename_map["time"] = tk
                    if "code" not in adj_factor_df.columns and adj_factor_df.columns[0] != "code":
                        rename_map[adj_factor_df.columns[0]] = "code"
                    if rename_map:
                        adj_factor_df = adj_factor_df.rename(columns=rename_map)
                    # 从 raw_df 移除原始 adj_factor 列避免 merge 冲突（普通路径 659-664）
                    if "adj_factor" in df_shard.columns:
                        df_shard = df_shard.drop(columns=["adj_factor"])

                _ta = _tprobe.perf_counter()
                std_df, align_meta = self.aligner.align(
                    df_shard, table, source, adj_factor_df=adj_factor_df, freq=freq,
                    namechange_df=_nc_df, valuation_df=_val_df,
                    **_qfq_snap)
                _sp["align"] += _tprobe.perf_counter() - _ta
                # F-3（M-2 2026-10-11）：ST 真值覆盖率门——fail-loud，防静默写全 False
                if table == "stock_daily" and not self._st_coverage_gate(std_df, _nc_df, batch_id):
                    return False
                rows_aligned += len(std_df)
                _tv = _tprobe.perf_counter()
                res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
                _sp["validate"] += _tprobe.perf_counter() - _tv
                rows_passed += len(res.passed_df)
                rows_rejected += len(res.rejected_rows)
                fixed_count += getattr(res, "fixed_count", 0) or 0
                if scope is not None:
                    scope.raw = rows_raw
                    scope.rejected = rows_rejected
                    scope.observe_validated(res.passed_df, len(df_shard), len(res.rejected_rows))
                if len(res.passed_df) > 0:
                    _tw = _tprobe.perf_counter()
                    wr = self._stamp_and_write(res, table, batch_id, source, task=task,
                                               adj_latest_map=_qfq_snap.get("adj_latest_map"))
                    _sp["write"] += _tprobe.perf_counter() - _tw
                    rows_written += wr
                    _wr_new = getattr(wr, "new", 0)
                    _wr_updated = getattr(wr, "updated", 0)
                    if _wr_new < 0 or _wr_updated < 0:
                        # R1 哨兵：记账失效分片跳过累计（防 -1 污染合计），计数 degraded
                        _acct_degraded += 1
                    else:
                        write_new += _wr_new
                        write_updated += _wr_updated
                    last_passed_df = res.passed_df
                    # 停止语义 v3.1：日批边界（validator PASS + 写入提交之后）
                    # → 同一钩子先推进续传游标，再查取消谓词（命中抛 TaskCancelled）
                    _shard_unit = self._max_date(res.passed_df, table)
                    if _shard_unit and scope is None:
                        # T1：写入成功后提交批级断点（fail-closed；gate 关闭 no-op）
                        self._bc_commit(name, table, freq, batch_id, _shard_unit, wr)
                        self._task_boundary(UNIT_TRADE_DATE, _shard_unit)

            if scope is not None and rows_raw == 0:
                return True
            if rows_raw == 0:
                logger.info(f"[{batch_id}] no new data (streaming), skip")
                self.batch_audit.record(batch_id, name, source, table, freq,
                                        0, 0, 0, 0, 0, "empty", None, started_at)
                return True

            # 累计门禁一次判定
            accepted, reject_rate, threshold = self._failure_gate(
                task, rows_rejected, rows_raw, source=source, is_reject=True,
                freq=freq)
            if not accepted or (rows_raw > 0 and rows_passed == 0):
                raise RuntimeError(
                    f"校验拒绝率超限或无可入库数据(streaming): rejected={rows_rejected}/{rows_raw} "
                    f"rate={reject_rate:.6%}, threshold={threshold:.6%}")

            if scope is not None:
                return True
            # 水位推进（全部片写完后一次）
            new_watermark = None
            if task.get("dataset_kind") == "snapshot":
                new_watermark = self._snapshot_watermark(end)
            elif last_passed_df is not None:
                new_watermark = self._max_date(last_passed_df, table)
            if new_watermark:
                self._advance_or_defer_watermark(source, table, freq, new_watermark, batch_id)

            # R1：degraded 分片存在时合计不可知 → 显示 ? 并行尾追加 degraded 分片数
            _new_txt = "?" if _acct_degraded else write_new
            _upd_txt = "?" if _acct_degraded else write_updated
            logger.info(f"[{batch_id}] ✅[streaming] raw={rows_raw} aligned={rows_aligned} "
                        f"passed={rows_passed} rejected={rows_rejected} written={rows_written} "
                        f"(new {_new_txt} + upd {_upd_txt}) watermark→{new_watermark}"
                        + (f" accounting-degraded={_acct_degraded}" if _acct_degraded else ""))
            # A1a 阶段时延汇总（每批一行；other = 取数/迭代/校验门禁等未细分部分）
            # 2026-11-11 R-03：other 已细分 fetch（等分片=线1还原+取数）/ norm（adj_factor 标准化），
            # 残余 other = total − 五桶（真正的「其他」）。
            _sp_total = _tprobe.perf_counter() - _sp_t0
            _sp_other = max(0.0, _sp_total - _sp["align"] - _sp["validate"]
                            - _sp["write"] - _sp["fetch"] - _sp["norm"])
            logger.info(
                f"[{batch_id}] [阶段时延] table={table} shards={_sp_shards} rows={rows_written} "
                f"total={_sp_total:.1f}s | other={_sp_other:.1f}s align={_sp['align']:.1f}s "
                f"validate={_sp['validate']:.1f}s write={_sp['write']:.1f}s | "
                f"fetch={_sp['fetch']:.1f}s norm={_sp['norm']:.1f}s | "
                f"write_share={100.0 * _sp['write'] / _sp_total:.1f}% | "
                f"write_split: copy={_sp.get('copy', 0.0):.1f}s "
                f"invariant={_sp.get('invariant', 0.0):.1f}s "
                f"sqlwrite={_sp.get('sqlwrite', 0.0):.1f}s")
            self._sp_probe = None
            # R1：degraded 分片 → rows_new/rows_updated 写 NULL（合计不可知，裁定③）
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    rows_raw, rows_aligned, rows_passed, rows_rejected,
                                    rows_written, "success", None, started_at,
                                    rows_new=(None if _acct_degraded else write_new),
                                    rows_updated=(None if _acct_degraded else write_updated),
                                    rows_fixed=fixed_count)
            # A4：增量拉取成功后持久化 last_sync 基准（按 table 粒度）
            if task.get("mode", "incremental") != "full_range":
                try:
                    from .update_detector import save_last_sync
                    save_last_sync(self.writer.shared_conn(), table)
                except Exception:
                    pass
            return True

        except TaskCancelled:
            # 协作式停止：流式路径不记失败、不推进水位（水位推进在其后，未到达）
            raise
        except Exception as e:
            if scope is not None:
                scope.classify_error(e)
            logger.error(f"[{batch_id}] ❌ FAILED[streaming]: {e}", exc_info=True)
            logger.error("[%s] 写失败判别特征: %s",
                 batch_id, _assemble_write_failure_features(table, batch_id, e))
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    rows_raw, rows_aligned, rows_passed, rows_rejected,
                                    rows_written, "failed", str(e), started_at)
            return False

    def _run_passthrough_task(self, task: Dict, batch_id: str, source: str,
                              started_at: str, adapter) -> bool:
        """类别B passthrough 同名表专用路径：跳过权威源守卫/aligner/validator/watermark。

        语义：query_snapshot 全量 → DuckDB CREATE OR REPLACE TABLE（全量覆盖，不 upsert）
        → 不推进 source_watermark（passthrough 表不进入增量水位体系）。
        DuckDB 表名/列名 = QuestDB 原样（ts_code/trade_date 等保留）。
        """
        scope = getattr(task, "full_scope", None)
        name = task.get("name", task.get("table"))
        table = task["table"]
        freq = task.get("freq", "daily")
        # Even an incremental host invocation fetches the original passthrough window.
        if isinstance(task, self._FullRangeRun):
            start, end = task.configured
        else:
            start = task.get("start_date", "2018-01-01")
            end = task.get("end_date") or datetime.now().strftime("%Y-%m-%d")
        codes = task.get("codes")
        logger.info(f"[{batch_id}] PASSTHROUGH {name}: {table} {start}→{end} (source={source})")

        try:
            raw_df, metadata = adapter.fetch_table(table, start, end, freq=freq, codes=codes)
            rows_raw = len(raw_df)
            if scope is not None:
                scope.receive(metadata)
                scope.raw = rows_raw
                if not rows_raw:
                    return True  # only the outer verifier may classify a proven empty
                scope.observe(raw_df)
            if rows_raw == 0:
                logger.info(f"[{batch_id}] passthrough no data, skip")
                self.batch_audit.record(batch_id, name, source, table, freq,
                                        0, 0, 0, 0, 0, "empty", None, started_at)
                return True
            # 全量覆盖写入（CREATE OR REPLACE TABLE），不走 aligner/validator upsert
            # 【PASSTHROUGH-CHANNEL 通道契约声明】（任务一 A2.2，2026-09-06）：
            # 全量覆盖语义（CREATE OR REPLACE TABLE）/ 无增量水位（不推进 source_watermark）/
            # 独立于 stamp 通道（不走 aligner/validator upsert 与 QFQ 自检——快照类表专用）。
            # 写入通道契约：全管线 writer.write 仅此 passthrough 通道与 _stamp_and_write
            # （stamp 主通道）两处合法——禁止第三条裸 write 路径（tests/test_writer_channel_contract.py 锁定）。
            written = self.writer.write(raw_df, table, batch_id, passthrough=True,
                                        **({"full_scope": scope} if scope is not None else {}))
            if scope is not None:
                return True  # data readback and audit precede final success
            rows_written = written if isinstance(written, int) else len(raw_df)
            # passthrough 表：不推进 source_watermark（全量覆盖语义，无增量水位）
            logger.info(f"[{batch_id}] ✅ passthrough raw={rows_raw} written={rows_written} "
                        f"(CREATE OR REPLACE, 不推进水位)")
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    rows_raw, rows_raw, rows_written, 0,
                                    rows_written, "success", None, started_at,
                                    rows_new=rows_written, rows_updated=0)
            return True
        except Exception as e:
            if scope is not None:
                scope.classify_error(e)
            logger.error(f"[{batch_id}] ❌ PASSTHROUGH FAILED: {e}", exc_info=True)
            logger.error("[%s] 写失败判别特征: %s",
                 batch_id, _assemble_write_failure_features(table, batch_id, e))
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    0, 0, 0, 0, 0, "failed", str(e), started_at)
            return False

    def _execute_task_per_trade_date(self, task: Dict, batch_id: str, started_at: str,
                                  source: str = "tushare") -> bool:
        """tushare 日线专用：按交易日遍历（每天一次全市场 API），比逐只快 10 倍。
        tushare daily(trade_date=XXX) 一次返回全市场 5000+ 只当日数据。
        source 由回退调度器传入（通常为 tushare，但支持回退到其他源）。"""
        import time as _time
        import tushare as ts
        name = task["name"]
        table = task["table"]
        freq = "daily"
        mode = task.get("mode", "incremental")
        max_workers = task.get("max_workers", 4)

        last = self._get_safe_watermark(source, table, freq)
        if mode == "full_range":
            start = task.get("start_date", "2018-01-01")
            end = task.get("end_date") or datetime.now().strftime("%Y-%m-%d")
        else:
            start = self._bump_date(last) or task.get("start_date", "2018-01-01")
            end = datetime.now().strftime("%Y-%m-%d")
        # 停止语义 v3.1 R2：续传游标命中则从 last_completed+1 起拉（跳过已完成日批）
        start = self._open_day_resume(task, source, table, freq, start, end)
        logger.info(f"[{batch_id}] PER_DATE(tushare全市场按天): {start} → {end} (last={last})")
        if self._date_range_empty(start, end):
            logger.info(f"[{batch_id}] 水位已追平，无需拉取: {start} > {end}")
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    0, 0, 0, 0, 0, "empty", None, started_at)
            return True

        adapter = self._get_adapter(source, task)
        token = adapter.token

        # Trade calendar also uses the task-level limiter/retry policy.
        # pro 无条件构建：后段 adj_factor/daily/daily_basic 等仍需 pro（pro_api 仅
        # 构造本地 client，无网络往返）；案二本地优先省的是 trade_cal 现拉本身。
        pro = ts.pro_api(token, timeout=30)

        # 案二（2026-11）：日历获取本地优先——本地 trade_calendar 覆盖完整时直接取
        # is_open 日列表（零网络调用，消除 30s~210s 现拉等待）；未命中（None）原样
        # 回落 tushare 现拉（下方代码逐字保留）。env QS_CALENDAR_LOCAL_FIRST=0
        # 可整体关闭（缺省开）。
        from .qfq_calendar import local_first_trade_days
        trade_days = local_first_trade_days(
            self.writer.db_path, start, end, tag=batch_id)
        if trade_days is None:
            try:
                cal = adapter._retry_with_backoff(
                    pro.trade_cal, exchange="SSE",
                    start_date=start.replace("-", ""), end_date=end.replace("-", ""))
                trade_days = cal[cal["is_open"] == 1]["cal_date"].tolist()
            except Exception as e:
                logger.error(f"[{batch_id}] trade calendar fetch failed: {e}")
                return False

        # T1：断点续跑——剔除已完成日批（gate 关闭时原样返回，零回归）
        trade_days = self._bc_filter_completed(name, table, freq, trade_days)
        total = len(trade_days)
        logger.info(f"[{batch_id}] {start}~{end} 共 {total} 个交易日，{max_workers} 线程并行")

        # 静默子模块日志
        for mod_name in ["quantstudio.pipeline.aligner", "quantstudio.pipeline.validator",
                         "quantstudio.pipeline.writers"]:
            logging.getLogger(mod_name).setLevel(logging.WARNING)

        total_raw = [0]
        total_passed = [0]
        total_rejected = [0]
        total_fixed = [0]
        total_written = [0]
        total_new = [0]      # 真实新增行数（审计准确性）
        total_updated = [0]  # upsert 更新行数
        fail_count = [0]
        done_count = [0]
        write_lock = __import__("threading").Lock()

        def record_validation(raw_count, res):
            with write_lock:
                total_raw[0] += int(raw_count)
                total_passed[0] += len(res.passed_df)
                total_rejected[0] += len(res.rejected_rows)
                total_fixed[0] += int(getattr(res, "fixed_count", 0))
        t0 = _time.time()


        # TD-1 修复：PER_DATE 路径所有 pro.XXX 调用必须走限流 + 重试
        # （原先裸调绕过 rate_limiter，4 线程并发易触发 429）
        def _api(api_fn, **kwargs):
            """限流 + 指数退避重试的 tushare 调用封装（替代裸 pro.XXX）"""
            return adapter._retry_with_backoff(api_fn, **kwargs)

        # === 预拉全量 adj_factor + 计算复权快照（方案A：修复 per_trade_date 复权失效）===
        # 全量模式：逐日拉取 start~end 的 adj_factor，计算 per code 的 (adj_latest, adj_earliest) 快照
        # 增量模式：从 qfq_aux.db 读上次全量保存的快照复用
        adj_latest_map = None
        adj_earliest_map = None
        if table == "stock_daily":
            from .qfq_maintenance import QFQMaintenance
            # TD-D2：因子库路径统一路由（不再经主库路径推导）
            qfq = QFQMaintenance(self._qfq_aux_path())
            if mode == "full_range":
                # 优化：不再把 2067×全市场(约千万行) 全部拼进内存再 iterrows 落盘
                # （原实现会吃到 3GB+ 内存、且 concat+iterrows+executemany 全程无日志，易被误判为卡死）。
                # 改为「逐日归一化后立即增量写 SQLite」，最后用 SQL GROUP BY 直接从
                # SQLite 计算 adj_latest/adj_earliest 快照，内存峰值回到正常水位。
                from .aligner import normalize_code, to_ms_timestamp
                logger.info(f"[{batch_id}] 预拉全量 adj_factor（{len(trade_days)} 天，逐日增量写盘）...")
                _adj_t0 = _time.time()
                _lc = locked_connect(lambda: sqlite3.connect(qfq.db_path, timeout=30), "daemon:1145")  # 3A 写锁
                conn = _lc.__enter__()
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=30000")
                conn.execute("DELETE FROM adj_factor")  # 全量重拉，先清旧
                _rows_total = 0
                for _i, day in enumerate(trade_days):
                    if _i % 200 == 0 and _i > 0:
                        _elapsed = _time.time() - _adj_t0
                        _eta = _elapsed / _i * (len(trade_days) - _i)
                        logger.info(f"[{batch_id}] adj_factor 预拉进度: {_i}/{len(trade_days)} "
                                    f"({_i*100//len(trade_days)}%) 已用{_elapsed:.0f}s 剩余~{_eta:.0f}s")
                    try:
                        adj_raw = _api(pro.adj_factor, trade_date=day)
                    except Exception:
                        continue
                    if len(adj_raw) == 0:
                        continue
                    # 当天数据归一化 → 立即落盘（增量写，避免千万行大表驻留内存）
                    _recs = []
                    for _, r in adj_raw.iterrows():
                        _c = normalize_code(str(r["ts_code"]), "tushare_to_raw")
                        _ms = to_ms_timestamp(str(r["trade_date"]))
                        if _c and _ms:
                            _recs.append((_c, int(_ms), float(r["adj_factor"])))
                    if _recs:
                        conn.executemany("INSERT OR REPLACE INTO adj_factor VALUES (?,?,?)", _recs)
                        _rows_total += len(_recs)
                conn.commit()
                # 从 SQLite 直接算快照（GROUP BY），不依赖内存 DataFrame。
                # adj_latest = 每码最大时间对应的 adj_factor；adj_earliest = 历史 min（与原 save_snapshot 语义一致）。
                _snap = pd.read_sql_query(
                    "SELECT s.code, "
                    "(SELECT adj_factor FROM adj_factor x WHERE x.code = s.code "
                    " ORDER BY time DESC LIMIT 1) AS adj_latest, "
                    "s.adj_earliest AS adj_earliest "
                    "FROM (SELECT DISTINCT code, "
                    "(SELECT adj_factor FROM adj_factor e WHERE e.code = a.code ORDER BY time ASC LIMIT 1) "
                    "AS adj_earliest FROM adj_factor a) s",
                    conn)
                conn.execute("DELETE FROM adj_factor_snapshot")
                conn.executemany(
                    "INSERT OR REPLACE INTO adj_factor_snapshot VALUES (?,?,?,?)",
                    [(row["code"], float(row["adj_latest"]), float(row["adj_earliest"]), end)
                     for _, row in _snap.iterrows()])
                conn.commit()
                conn.close()
                _lc.__exit__(None, None, None)  # 3A 写锁随连接释放
                adj_latest_map, adj_earliest_map = qfq.load_snapshot()
                logger.info(f"[{batch_id}] adj_factor 快照已构建: {len(adj_latest_map) if adj_latest_map else 0} 只股票（入库 {_rows_total} 行）")
            else:
                # 增量模式：读上次全量快照
                adj_latest_map, adj_earliest_map = qfq.load_snapshot()
                if adj_latest_map:
                    logger.info(f"[{batch_id}] 复用 adj_factor 快照: {len(adj_latest_map)} 只股票")
                else:
                    logger.warning(f"[{batch_id}] 无 adj_factor 快照（未跑过全量），复权可能不准确")

        # stock_daily 任务：自动先拉依赖表 stock_daily_valuation（hidden 任务，用户不可见）
        # 与 per_stock（xtquant）路径保持一致：tushare 全市场按天路径也需前置拉取 valuation，
        # 否则 stock_daily 的 is_delisting_risk 仅靠 close<1 兜底，与 xtquant 口径不一致（影响回测与 ptrade 对齐）。
        # 该表源固定为 akshare（免积分），与 stock_daily 权威源无关。
        # 范围跟随 stock_daily：start 前推 30 自然日（≈20交易日），满足回测/采集期近20日
        # circ_mv 回看，避免 stock_daily 最早一段 is_delisting_risk 退化为 close<1 兜底。
        if table == "stock_daily":
            sdv_task = next((t for t in self.tasks_cfg.get("tasks", [])
                             if t.get("table") == "stock_daily_valuation"), None)
            if sdv_task and sdv_task.get("enabled", True):
                try:
                    import datetime as _dt
                    _sdv_start = (_dt.datetime.strptime(start, "%Y-%m-%d") - _dt.timedelta(days=30)).strftime("%Y-%m-%d")
                    _sdv_run = dict(sdv_task)   # 浅拷贝：不污染 tasks_cfg 原对象/磁盘配置
                    _sdv_run["mode"] = "full_range"
                    _sdv_run["start_date"] = _sdv_start
                    _sdv_run["end_date"] = end
                    logger.info(f"[{batch_id}] 自动触发依赖表 {sdv_task.get('table')}（跟随范围 {_sdv_start}→{end}）...")
                    self._execute_task(_sdv_run)
                except Exception as e:
                    logger.warning(f"[{batch_id}] 依赖表 stock_daily_valuation 拉取失败（is_delisting_risk 仅靠 close<1）: {e}")

        # stock_daily 任务：自动先拉依赖表 stock_namechange（ST 更名历史，hidden 任务）。
        # 适配 stock_daily 所有数据源，只需首次触发全量拉取，后续复用已入库数据。
        nc_pull_failed = False   # F-1（D-4）：区分「网络拉取失败」与「依赖表缺失/未准备」
        if table == "stock_daily":
            nc_task = next((t for t in self.tasks_cfg.get("tasks", [])
                             if t.get("table") == "stock_namechange"), None)
            if nc_task and nc_task.get("enabled", True):
                try:
                    _nc_cnt = self.writer.execute_read("SELECT COUNT(*) FROM stock_namechange")[0][0]
                    if _nc_cnt == 0:
                        logger.info(f"[{batch_id}] 自动触发依赖表 stock_namechange（首次全量拉取）...")
                        _nc_run = dict(nc_task)
                        _nc_run["mode"] = "full_range"
                        self._execute_task(_nc_run)
                except Exception as e:
                    nc_pull_failed = True   # 网络语义不变：既有重试+告警
                    logger.warning(f"[{batch_id}] 依赖表 stock_namechange 拉取失败（is_st_reliable 留 False）: {e}")

        # stock_daily 任务额外准备：namechange（从已入库读取）+ valuation（delisting_risk 兜底）
        # namechange 已由上方 auto-trigger 保证入库，此处仅从 DB 读（零网络开销）
        namechange_df = None
        valuation_df = None
        if table == "stock_daily":
            # 1. namechange：从已入库 stock_namechange 读（auto-trigger 已保证入库）
            try:
                namechange_df = self._prepare_namechange_df()
            except Exception as e:
                logger.warning(f"[{batch_id}] namechange 准备失败（is_st_reliable 将留 False）: {e}")
                namechange_df = None
            # F-1（D-4 2026-10-10）：依赖表缺失/未准备 → fail-loud（网络失败不触发）
            if not self._namechange_gate(namechange_df, batch_id, pull_failed=nc_pull_failed):
                return False
            # 2. valuation：从已入库 stock_daily_valuation 读（要求该表先入库）
            try:
                valuation_df = self._prepare_valuation_df(start, end)
            except Exception as e:
                logger.warning(f"[{batch_id}] valuation 准备失败（is_delisting_risk 仅靠 close<1 兜底）: {e}")
                valuation_df = None

        adapter.configure_execution(task)
        def process_one_day(trade_day):
            """单日全市场：拉取→对齐→校验→入库"""
            try:
                # stock_float_share 表：直接从 daily_basic 提取流通股本+市值
                if table == "stock_float_share":
                    basic_df = _api(pro.daily_basic, trade_date=trade_day,
                        fields="ts_code,trade_date,circ_mv,total_mv,free_share,total_share,turnover_rate")
                    if len(basic_df) == 0:
                        return 0
                    # 单位转换：万元→元, 万股→股
                    basic_df["circ_mv"] = basic_df["circ_mv"] * 10000
                    basic_df["total_mv"] = basic_df["total_mv"] * 10000
                    basic_df["free_share"] = basic_df["free_share"] * 10000
                    basic_df["total_share"] = basic_df["total_share"] * 10000
                    std_df, _ = self.aligner.align(basic_df, table, source, freq=freq)
                    res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
                    record_validation(len(std_df), res)
                    if len(res.passed_df) > 0:
                        with write_lock:
                            wr = self._stamp_and_write(res, table, batch_id, source)
                            _wr_new = getattr(wr, "new", 0)
                            _wr_updated = getattr(wr, "updated", 0)
                            # R1 write-integrity：记账失效批（-1 哨兵）跳过累计，防合计被污染
                            if _wr_new >= 0:
                                total_new[0] += _wr_new
                            if _wr_updated >= 0:
                                total_updated[0] += _wr_updated
                            return wr
                    return 0

                # stock_daily_valuation 表：从 daily_basic 提取每日估值+流通股本（circ_mv/free_share/pe/pb/turnover）
                if table == "stock_daily_valuation":
                    basic_df = _api(pro.daily_basic, trade_date=trade_day,
                        fields="ts_code,trade_date,circ_mv,total_mv,free_share,pe_ttm,pb,turnover_rate")
                    if len(basic_df) == 0:
                        return 0
                    # 单位转换：万元→元（circ_mv/total_mv），万股→股（free_share）
                    basic_df["circ_mv"] = basic_df["circ_mv"] * 10000
                    basic_df["total_mv"] = basic_df["total_mv"] * 10000
                    if "free_share" in basic_df.columns:
                        basic_df["free_share"] = basic_df["free_share"] * 10000
                    std_df, _ = self.aligner.align(basic_df, table, source, freq=freq)
                    res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
                    record_validation(len(std_df), res)
                    if len(res.passed_df) > 0:
                        with write_lock:
                            wr = self._stamp_and_write(res, table, batch_id, source)
                            _wr_new = getattr(wr, "new", 0)
                            _wr_updated = getattr(wr, "updated", 0)
                            # R1 write-integrity：记账失效批（-1 哨兵）跳过累计，防合计被污染
                            if _wr_new >= 0:
                                total_new[0] += _wr_new
                            if _wr_updated >= 0:
                                total_updated[0] += _wr_updated
                            return wr
                    return 0

                # stock_daily 表：daily + daily_basic merge + isST + adj_factor
                day_str = f"{trade_day[:4]}-{trade_day[4:6]}-{trade_day[6:8]}"
                raw_df = _api(pro.daily, trade_date=trade_day)
                if len(raw_df) == 0:
                    return 0
                try:
                    basic_df = _api(pro.daily_basic, trade_date=trade_day)
                    if len(basic_df) > 0:
                        keep = ["ts_code","trade_date","turnover_rate","pe_ttm","pb","ps_ttm"]
                        basic_df = basic_df[[c for c in keep if c in basic_df.columns]]
                        raw_df = raw_df.merge(basic_df, on=["ts_code","trade_date"], how="left")
                except Exception:
                    pass
                # 补充 isST 列（tushare daily/daily_basic 不含 isST，需从 ST 列表判断）
                # ST 列表缓存（回测期间不变，只拉一次）
                # TD-2 修复：st_codes 是裸码 {600000}，ts_code 是 600000.SH，需 split 后比较
                if "isST" not in raw_df.columns:
                    if not hasattr(self, '_st_codes_cache'):
                        try:
                            self._st_codes_cache = set(adapter.get_st_codes())
                            logger.info(f"ST 列表缓存: {len(self._st_codes_cache)} 只")
                        except Exception:
                            self._st_codes_cache = set()
                    st_codes = self._st_codes_cache
                    raw_df["isST"] = raw_df["ts_code"].apply(
                        lambda c: 1 if str(c).split(".")[0] in st_codes else 0)
                # 拉当日全市场 adj_factor
                adj_df = None
                try:
                    adj_raw = _api(pro.adj_factor, trade_date=trade_day)
                    if len(adj_raw) > 0:
                        from .aligner import normalize_code, to_ms_timestamp
                        adj_df = pd.DataFrame({
                            "code": [normalize_code(str(c), "tushare_to_raw") for c in adj_raw["ts_code"]],
                            "time": [to_ms_timestamp(str(d)) for d in adj_raw["trade_date"]],
                            "adj_factor": adj_raw["adj_factor"].astype(float),
                        })
                except Exception:
                    pass
                # 传入快照 map（QFQ bug 修复：改为实时读 qfq_aux.db，不再依赖
                # adj_factor_snapshot 缓存——缓存快照陈旧时增量行同样会算错 front）
                # 工作包 D（R3/补充 B）：快照局部变量化，同一份供 align 与写入自检
                _qfq_snap = self._qfq_snapshot_kwargs(table, batch_id)
                # namechange_df + valuation_df 用于推导 is_st_reliable + is_delisting_risk
                std_df, _ = self.aligner.align(raw_df, table, source, adj_factor_df=adj_df,
                                               **_qfq_snap,
                                               namechange_df=namechange_df, valuation_df=valuation_df,
                                               freq=freq)
                # F-3（D-4 2026-10-10）：ST 真值覆盖率门——fail-loud，防静默写全 False
                if table == "stock_daily" and not self._st_coverage_gate(std_df, namechange_df, batch_id):
                    return 0
                res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
                record_validation(len(std_df), res)
                if len(res.passed_df) > 0:
                    with write_lock:
                        wr = self._stamp_and_write(res, table, batch_id, source,
                                                   adj_latest_map=_qfq_snap.get("adj_latest_map"))
                        _wr_new = getattr(wr, "new", 0)
                        _wr_updated = getattr(wr, "updated", 0)
                        # R1 write-integrity：记账失效批（-1 哨兵）跳过累计，防合计被污染
                        if _wr_new >= 0:
                            total_new[0] += _wr_new
                        if _wr_updated >= 0:
                            total_updated[0] += _wr_updated
                        # T1：写入成功后提交批级断点（fail-closed；gate 关闭 no-op）
                        self._bc_commit(name, table, freq, batch_id, trade_day, wr)
                        return wr
                return 0
            except Exception as e:
                fail_count[0] += 1
                if fail_count[0] <= 5:
                    logger.warning(f"[{batch_id}] {trade_day} 失败: {e}")
                return 0

        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {}
            for i, day in enumerate(trade_days):
                if not self._running:
                    break
                if (getattr(self, "_task_cancel_check", None) is not None
                        and self._task_cancel_check()):
                    logger.info(f"[{batch_id}] 收到停止请求：停止派发新日批（L2 日批边界）")
                    break
                futures[pool.submit(process_one_day, day)] = i

            for f in as_completed(futures):
                total_written[0] += f.result()
                done_count[0] += 1
                # 停止语义 v3.1：日批边界（该日 futures 完成 = 已写入提交）
                try:
                    self._task_boundary(UNIT_TRADE_DATE, trade_days[futures[f]])
                except TaskCancelled:
                    # §8.2：不再派发新 futures；未启动的走 cancel()；
                    # 已运行的由 with 退出时 shutdown(wait=True) 有界收口（不 hang）
                    for _fut in futures:
                        if not _fut.done():
                            _fut.cancel()
                    raise
                if done_count[0] % 20 == 0 or done_count[0] == total:
                    elapsed = _time.time() - t0
                    speed = done_count[0] / elapsed if elapsed > 0 else 0
                    eta = (total - done_count[0]) / speed if speed > 0 else 0
                    logger.info(f"[{batch_id}] 进度: {done_count[0]}/{total} ({done_count[0]*100//total}%) "
                                f"已入库 {total_written[0]} 行, 失败 {fail_count[0]}, "
                                f"已用 {elapsed:.0f}s, 剩余 {eta:.0f}s")

        fetch_ok, failure_rate, threshold = self._failure_gate(task, fail_count[0], done_count[0], source=source)
        reject_ok, reject_rate, _ = self._failure_gate(task, total_rejected[0], total_raw[0], source=source, is_reject=True, freq=freq)
        has_usable_result = total_written[0] > 0 or (mode == "incremental" and fail_count[0] == 0)
        task_ok = fetch_ok and reject_ok and has_usable_result

        # 允许失败率内视为本轮完成并推进到 end；超阈值不推进，下轮从旧水位重试。
        if task_ok:
            # W2-0.8 缺陷 B：full_range 成功后执行 authority reconciliation（清除既有
            # 非 authoritative 历史行 + watermark），使 authority-locked 表单源收敛。
            # 失败则降级为 batch failed，不推进水位。
            recon = self._authority_reconcile(task, source, table, batch_id)
            if recon["enabled"] and recon["ran"] and not recon["ok"]:
                task_ok = False
                logger.error(
                    f"[{batch_id}] authority_reconciliation failed: {recon['reason']}; "
                    f"batch 降级 failed，不推进水位")
        if task_ok:
            self._advance_actual_watermark(source, table, freq, batch_id)

        elapsed = _time.time() - t0
        level = logger.info if task_ok else logger.error
        level(f"[{batch_id}] {'✅' if task_ok else '❌'} PER_DATE 完成: {done_count[0]}天, "
              f"入库{total_written[0]}行 (new {total_new[0]} + upd {total_updated[0]}), "
              f"拉取失败{fail_count[0]}, 拉取失败率={failure_rate:.6%}, "
              f"拒绝{total_rejected[0]}行, 拒绝率={reject_rate:.6%} "
              f"(阈值={threshold:.6%}), 耗时{elapsed:.0f}s")
        audit_status = "success" if task_ok else "failed"
        error = None if task_ok else (
            f"failed={fail_count[0]}/{done_count[0]} rate={failure_rate:.8f} "
            f"rejected={total_rejected[0]}/{total_raw[0]} reject_rate={reject_rate:.8f} "
            f"threshold={threshold:.8f} written={total_written[0]}")
        self.batch_audit.record(batch_id, name, source, table, freq,
                                total_raw[0], total_raw[0], total_passed[0], total_rejected[0],
                                total_written[0], audit_status, error,
                                started_at, rows_new=total_new[0], rows_updated=total_updated[0], rows_fixed=total_fixed[0])
        return task_ok

    def _execute_task_per_stock(self, task: Dict, batch_id: str, started_at: str,
                                 source: str = "tushare") -> bool:
        """全市场逐只股票并行拉取+入库（多线程加速，线程安全写入）。
        每只股票独立：拉取→对齐→校验→入库。中断后已入库的不丢。
        source 由回退调度器传入。"""
        import time as _time
        from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
        import threading
        name = task["name"]
        table = task["table"]
        freq = task.get("freq", "daily")
        mode = task.get("mode", "incremental")
        max_workers = task.get("max_workers", 4)  # 默认4线程，可配

        # 确定日期范围
        last = self._get_safe_watermark(source, table, freq)
        if mode == "full_range":
            start = task.get("start_date", "2018-01-01")
            end = task.get("end_date") or datetime.now().strftime("%Y-%m-%d")
        else:
            start = self._bump_date(last) or task.get("start_date", "2018-01-01")
            end = datetime.now().strftime("%Y-%m-%d")
        logger.info(f"[{batch_id}] PER_STOCK(并行{max_workers}线程): {start} → {end} (last={last})")
        if self._date_range_empty(start, end):
            logger.info(f"[{batch_id}] 水位已追平，无需拉取: {start} > {end}")
            self.batch_audit.record(batch_id, name, source, table, freq,
                                    0, 0, 0, 0, 0, "empty", None, started_at)
            return True

        adapter = self._get_adapter(source, task)

        # 获取全市场代码列表（按表类型选择正确的代码获取方法）
        if table in ("etf_daily", "etf_minutes") and hasattr(adapter, "get_etf_codes"):
            all_codes = adapter.get_etf_codes()
        elif table == "index_daily" and hasattr(adapter, "get_index_daily_universe"):
            # F5：正式动态指数宇宙 = 普通指数 + SW2021 L1 申万行业指数
            all_codes = adapter.get_index_daily_universe()
        elif table == "index_daily" and hasattr(adapter, "get_index_codes"):
            all_codes = adapter.get_index_codes()
        elif hasattr(adapter, "get_all_stock_codes"):
            all_codes = adapter.get_all_stock_codes()
        else:
            logger.error(f"[{batch_id}] {source} 不支持全市场获取")
            return False

        # 停止语义 v3.1 R2：续传游标命中则裁剪「已完成证券前缀」（§8.1 每股粒度）
        all_codes = self._open_stock_resume(
            task, source, table, freq, start, end, all_codes)
        # T1：断点续跑——剔除已完成证券批（gate 关闭时原样返回，零回归）
        all_codes = self._bc_filter_completed(name, table, freq, all_codes)
        total = len(all_codes)
        logger.info(f"[{batch_id}] 全市场 {total} 只，{max_workers} 线程并行拉取")

        # 静默子模块日志（避免刷屏）
        for mod_name in ["quantstudio.pipeline.aligner", "quantstudio.pipeline.validator",
                         "quantstudio.pipeline.writers", "quantstudio.pipeline.sources.baostock_adapter"]:
            logging.getLogger(mod_name).setLevel(logging.WARNING)

        # stock_daily 任务：自动先拉依赖表 stock_daily_valuation（hidden 任务，用户不可见）
        # 全量拉取时，若依赖表无对应日期的数据，自动触发全量拉取；增量时按水位线自动触发
        # 范围跟随 stock_daily：start 前推 30 自然日（≈20交易日），满足回测/采集期近20日
        # circ_mv 回看，避免 stock_daily 最早一段 is_delisting_risk 退化为 close<1 兜底。
        if table == "stock_daily":
            sdv_task = next((t for t in self.tasks_cfg.get("tasks", [])
                             if t.get("table") == "stock_daily_valuation"), None)
            if sdv_task and sdv_task.get("enabled", True):
                try:
                    import datetime as _dt
                    _sdv_start = (_dt.datetime.strptime(start, "%Y-%m-%d") - _dt.timedelta(days=30)).strftime("%Y-%m-%d")
                    _sdv_run = dict(sdv_task)   # 浅拷贝：不污染 tasks_cfg 原对象/磁盘配置
                    _sdv_run["mode"] = "full_range"
                    _sdv_run["start_date"] = _sdv_start
                    _sdv_run["end_date"] = end
                    logger.info(f"[{batch_id}] 自动触发依赖表 {sdv_task.get('table')}（跟随范围 {_sdv_start}→{end}）...")
                    self._execute_task(_sdv_run)
                except Exception as e:
                    logger.warning(f"[{batch_id}] 依赖表 stock_daily_valuation 拉取失败（is_delisting_risk 仅靠 close<1）: {e}")

        # stock_daily 任务：自动先拉依赖表 stock_namechange（ST 更名历史，hidden 任务）。
        # 适配 stock_daily 所有数据源，只需首次触发全量拉取，后续复用已入库数据。
        nc_pull_failed = False   # F-1（D-4）：区分「网络拉取失败」与「依赖表缺失/未准备」
        if table == "stock_daily":
            nc_task = next((t for t in self.tasks_cfg.get("tasks", [])
                             if t.get("table") == "stock_namechange"), None)
            if nc_task and nc_task.get("enabled", True):
                try:
                    _nc_cnt = self.writer.execute_read("SELECT COUNT(*) FROM stock_namechange")[0][0]
                    if _nc_cnt == 0:
                        logger.info(f"[{batch_id}] 自动触发依赖表 stock_namechange（首次全量拉取）...")
                        _nc_run = dict(nc_task)
                        _nc_run["mode"] = "full_range"
                        self._execute_task(_nc_run)
                except Exception as e:
                    nc_pull_failed = True   # 网络语义不变：既有重试+告警
                    logger.warning(f"[{batch_id}] 依赖表 stock_namechange 拉取失败（is_st_reliable 留 False）: {e}")

        # stock_daily 任务额外准备：namechange（从已入库读取）+ valuation（与 per_trade_date 路径同款注入）
        namechange_df = None
        valuation_df = None
        if table == "stock_daily":
            try:
                namechange_df = self._prepare_namechange_df()
            except Exception as e:
                logger.warning(f"[{batch_id}] namechange 准备失败: {e}")
            # F-1（D-4 2026-10-10）：依赖表缺失/未准备 → fail-loud（网络失败不触发）
            if not self._namechange_gate(namechange_df, batch_id, pull_failed=nc_pull_failed):
                return False
            try:
                valuation_df = self._prepare_valuation_df(start, end)
            except Exception as e:
                logger.warning(f"[{batch_id}] valuation 准备失败: {e}")

        # 线程安全：写库用一个锁（DuckDB 单连接不支持并发写）
        adapter.configure_execution(task)
        write_lock = threading.Lock()
        total_raw = [0]
        total_passed = [0]
        total_rejected = [0]
        total_fixed = [0]
        total_restored = [0]  # 本批次 MCP qfq→raw 还原行数聚合（P1-⑥ 追溯）
        total_written = [0]  # 用 list 包装以便线程内修改
        total_new = [0]      # 真实新增行数（审计准确性）
        total_updated = [0]  # upsert 更新行数
        fail_count = [0]
        done_count = [0]
        t0 = _time.time()

        def process_one(code):
            """单只股票：拉取→对齐→校验→入库（线程安全写入）"""
            try:
                raw_df, meta = adapter.fetch_table(table, start, end, freq=freq, codes=[code])
                if len(raw_df) == 0:
                    return 0
                # tushare 需要拉复权因子计算复权价；baostock 直通（adapter 已提供）
                # MCP（P2-4 §7.2-B）：raw_df 已含 adj_factor 列（原样返回），直接提取并
                # 标准化为 aligner 期望格式（SH/SZ 后缀、UTC→Asia/Shanghai、交易日连接、
                # 去重、清洗），走 aligner tushare 计算路径
                # （_apply_qfq: front=raw×adj_i/adj_latest, back=raw×adj_i/adj_earliest）。
                # ETF 用 fund_adj 口径（asset_type=ETF），股票用 adj_factor。
                adj_factor_df = None
                if source == "tushare" and table in ("stock_daily", "stock_minutes", "etf_daily", "etf_minutes"):
                    adj_factor_df = self._fetch_adj_factor(adapter, [code], start, end,
                                                           is_etf=(table in ("etf_daily", "etf_minutes")))
                elif source == "mcp" and "adj_factor" in raw_df.columns \
                        and table in ("stock_daily", "stock_minutes", "etf_daily", "etf_minutes"):
                    from .sources.mcp_adapter import normalize_mcp_adj_factor_df
                    asset_type = "ETF" if table.startswith("etf") else "STOCK"
                    adj_factor_df = normalize_mcp_adj_factor_df(raw_df, freq, asset_type)
                    if len(adj_factor_df) == 0:
                        logger.warning(f"[{code}] MCP adj_factor 标准化后为空（表={table}），"
                                       f"复权字段将留 NULL")
                # 工作包 D（R3/补充 B）：快照局部变量化，同一份供 align 与写入自检
                _qfq_snap = self._qfq_snapshot_kwargs(table, batch_id)
                std_df, _ = self.aligner.align(raw_df, table, source, adj_factor_df=adj_factor_df,
                                               namechange_df=namechange_df, valuation_df=valuation_df,
                                               freq=freq,
                                               **_qfq_snap)
                # F-3（D-4 2026-10-10）：ST 真值覆盖率门——fail-loud，防静默写全 False
                if table == "stock_daily" and not self._st_coverage_gate(std_df, namechange_df, batch_id):
                    return 0
                res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
                with write_lock:
                    total_raw[0] += len(std_df)
                    total_passed[0] += len(res.passed_df)
                    total_rejected[0] += len(res.rejected_rows)
                    total_fixed[0] += int(getattr(res, "fixed_count", 0))
                    # P1-⑥ 追溯：聚合本只股票的 MCP qfq→raw 还原行数
                    total_restored[0] += int(meta.get("restored_rows", 0) or 0)
                if len(res.passed_df) > 0:
                    with write_lock:  # 线程安全写库
                        n = self._stamp_and_write(res, table, batch_id, source,
                                                  adj_latest_map=_qfq_snap.get("adj_latest_map"))
                        _wr_new = getattr(n, "new", 0)
                        _wr_updated = getattr(n, "updated", 0)
                        # R1 write-integrity：记账失效批（-1 哨兵）跳过累计，防合计被污染
                        if _wr_new >= 0:
                            total_new[0] += _wr_new
                        if _wr_updated >= 0:
                            total_updated[0] += _wr_updated
                        # T1：写入成功后提交批级断点（fail-closed；gate 关闭 no-op）
                        self._bc_commit(name, table, freq, batch_id, code, n)
                        return n
                return 0
            except Exception as e:
                fail_count[0] += 1
                if fail_count[0] <= 5:
                    logger.warning(f"[{batch_id}] {code} 失败: {e}")
                return 0

        # 并行拉取，但分批提交（每批 max_workers 只，控制并发）
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {}
            for i, code in enumerate(all_codes):
                if not self._running:
                    break
                if (getattr(self, "_task_cancel_check", None) is not None
                        and self._task_cancel_check()):
                    logger.info(f"[{batch_id}] 收到停止请求：停止派发新证券（L2 每股边界）")
                    break
                futures[pool.submit(process_one, code)] = i
            # 注：提交阶段不打进度日志（submit 是瞬时的，done_count≈0 无意义，
            # 真实进度在下方 as_completed 循环里按完成数打印）

            # 等待全部完成 + 统计
            # 分钟数据单只约 17 秒、8 线程 → 旧"每 50 只"打一次 ≈ 106 秒无输出，
            # 看起来像卡住。改用完成数(约每 2% / 至少 10 只) + 时间兜底(每 30 秒) 双触发：
            # 即使单只慢，也至少每 30 秒打一行心跳，避免误判卡死。
            log_step = max(10, total // 50)  # 约 2% 一次，至少 10 只
            last_progress_ts = _time.time()
            pending = set(futures)
            while pending and self._running:
                done, pending = wait(pending, timeout=30.0, return_when=FIRST_COMPLETED)
                for f in done:
                    total_written[0] += f.result()
                    done_count[0] += 1
                    # 停止语义 v3.1：每股完成回收点 = 该路径的日批边界
                    try:
                        self._task_boundary(UNIT_STOCK, all_codes[futures[f]])
                    except TaskCancelled:
                        # §8.2：不再派发新 futures；未启动的走 cancel()；
                        # 已运行的由 with 退出时 shutdown(wait=True) 有界收口（不 hang）
                        for _fut in pending:
                            _fut.cancel()
                        raise
                now = _time.time()
                # 触发条件：完成数跨过 log_step 整数倍 / 全部完成 / 距上次打点超 30 秒
                time_heartbeat = now - last_progress_ts >= 30.0
                count_step = done_count[0] % log_step == 0
                if done_count[0] == total or count_step or time_heartbeat:
                    elapsed = now - t0
                    speed = done_count[0] / elapsed if elapsed > 0 else 0
                    # speed=0（尚无完成）时 ETA 显示 "--" 避免误导为"即将完成"
                    eta_str = f"{(total - done_count[0]) / speed:.0f}s" if speed > 0 else "--"
                    tag = "心跳" if (time_heartbeat and not count_step) else "进度"
                    logger.info(f"[{batch_id}] {tag}: {done_count[0]}/{total} "
                                f"({done_count[0]*100//total}%) "
                                f"已入库 {total_written[0]} 行, 失败 {fail_count[0]}, "
                                f"已用 {elapsed:.0f}s, 剩余 {eta_str}")
                    last_progress_ts = now

        fetch_ok, failure_rate, threshold = self._failure_gate(task, fail_count[0], done_count[0], source=source)
        reject_ok, reject_rate, _ = self._failure_gate(task, total_rejected[0], total_raw[0], source=source, is_reject=True, freq=freq)
        has_usable_result = total_written[0] > 0 or (mode == "incremental" and fail_count[0] == 0)
        task_ok = fetch_ok and reject_ok and has_usable_result

        # 允许失败率内视为本轮完成并推进到 end；超阈值不推进，下轮从旧水位重试。
        if task_ok:
            # W2-0.8 缺陷 B：full_range 成功后执行 authority reconciliation（清除既有
            # 非 authoritative 历史行 + watermark），使 authority-locked 表单源收敛。
            # 失败则降级为 batch failed，不推进水位。
            recon = self._authority_reconcile(task, source, table, batch_id)
            if recon["enabled"] and recon["ran"] and not recon["ok"]:
                task_ok = False
                logger.error(
                    f"[{batch_id}] authority_reconciliation failed: {recon['reason']}; "
                    f"batch 降级 failed，不推进水位")
        if task_ok:
            self._advance_actual_watermark(source, table, freq, batch_id)

        elapsed = _time.time() - t0
        level = logger.info if task_ok else logger.error
        level(f"[{batch_id}] {'✅' if task_ok else '❌'} PER_STOCK 完成: "
              f"{done_count[0]}只({max_workers}线程), 入库{total_written[0]}行 "
              f"(new {total_new[0]} + upd {total_updated[0]}), 拉取失败{fail_count[0]}, "
              f"拉取失败率={failure_rate:.6%}, 拒绝{total_rejected[0]}行, "
              f"拒绝率={reject_rate:.6%} (阈值={threshold:.6%}), 耗时{elapsed:.0f}s")
        audit_status = "success" if task_ok else "failed"
        error = None if task_ok else (
            f"failed={fail_count[0]}/{done_count[0]} rate={failure_rate:.8f} "
            f"rejected={total_rejected[0]}/{total_raw[0]} reject_rate={reject_rate:.8f} "
            f"threshold={threshold:.8f} written={total_written[0]}")
        # P1-⑥ 追溯：rows_fixed 含本批次 MCP qfq→raw 还原行数聚合（total_restored[0]）
        self.batch_audit.record(batch_id, name, source, table, freq,
                                total_raw[0], total_raw[0], total_passed[0], total_rejected[0],
                                total_written[0], audit_status, error,
                                started_at, rows_new=total_new[0], rows_updated=total_updated[0],
                                rows_fixed=total_fixed[0] + total_restored[0])
        return task_ok

    # ---------------- 事件循环（统一每日调度）----------------
    def run_forever(self, max_iterations: Optional[int] = None):
        """DEPRECATED v3：旧版常驻循环，长期持有 DuckDB _shared_conn，与 GUI 跨进程
        读库冲突。新常驻模式由 ``DaemonLifecycle``（daemon_lifecycle.py）负责轻量调度，
        空闲期不持有 collector/连接。此方法保留作回退，**新代码不应调用**。

        7×24 常驻循环（旧语义）：
        - incremental 任务：每天 daemon_schedule.daily_time 自动执行一轮
        - full_range 任务：不参与自动循环，仅 run_once / GUI 手动触发
        """
        lock_path = DATA_ROOT / ".collector.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(lock_path), timeout=5,
                        preserve_lock_file=True)  # T2 锁文件常驻（DEPRECATED 路径同参，§一六四裁定）

        # 优雅退出信号：仅在主解释器主线程注册。
        # 原因：signal.signal() 只能在主线程调用；GUI 通过 DaemonWorker(QThread) 跑
        # run_forever 时当前线程非主线程，注册会抛
        # ValueError: signal only works in main thread of the main interpreter。
        # GUI 场景的优雅退出由 DaemonWorker.stop() 设 self._running=False 实现，
        # 不依赖 signal handler；CLI 独立进程场景仍在主线程，signal 注册有效（Ctrl+C 退出）。
        def _stop(signum, frame):
            logger.info(f"[Daemon] received signal {signum}, graceful shutdown...")
            self._running = False
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, _stop)
            try:
                signal.signal(signal.SIGTERM, _stop)
            except (AttributeError, ValueError, OSError):
                pass
        else:
            logger.info("[Daemon] 非主线程运行（如 GUI DaemonWorker），跳过 signal 注册；"
                        "退出由 stop() 触发 self._running=False。")

        # 读调度配置
        sched_cfg = self.tasks_cfg.get("daemon_schedule", {})
        daily_time = sched_cfg.get("daily_time", "17:00")
        check_interval = sched_cfg.get("check_interval_sec", 300)
        # A5 调度链：skip_weekdays 配置跳过日（如 [6]=周日，避免与云端全量推送竞态）
        skip_weekdays = set(sched_cfg.get("skip_weekdays", []))
        logger.info(f"[Daemon] 启动。增量任务每天 {daily_time} 自动执行，"
                    f"检查间隔 {check_interval}s，跳过星期 {sorted(skip_weekdays) or '无'}。"
                    f"full_range 任务需手动触发。")

        with lock:
            last_run_date = ""  # 记录上次自动执行的日期（防止同一天重复）
            while self._running:
                now = datetime.now()
                today_str = now.strftime("%Y-%m-%d")
                now_hm = now.strftime("%H:%M")
                # 到达 daily_time 且今天还没执行过 → 执行所有 incremental 任务
                if now_hm >= daily_time and last_run_date != today_str:
                    if now.weekday() in skip_weekdays:
                        # 跳过日（如周日）：记录防重复触发，不执行
                        logger.info(f"[Daemon] {today_str} 为跳过日（skip_weekdays="
                                    f"{sorted(skip_weekdays)}），跳过定时增量")
                        last_run_date = today_str
                    else:
                        logger.info(f"[Daemon] === 每日定时执行 {daily_time} 开始（{today_str}）===")
                        self._run_incremental_cycle()
                        last_run_date = today_str
                        logger.info(f"[Daemon] === 每日定时执行完成 ===")
                # 健康检查
                self._health_check()
                # 睡眠等待下次检查
                if max_iterations is not None:
                    break
                self._interruptible_sleep(check_interval)

        logger.info("[Daemon] ResidentCollector 已停止")

    def run_once(self, task_name: Optional[str] = None,
                 mode: str = "incremental",
                 quality_audit: str = "full", *, full_scope=None):
        """Run one task or all enabled tasks with explicit range semantics.

        Returns a dict result (W2-0.8 缺陷 D/E 修复):
            {"task_found": bool, "task_ok": bool, "audit_run": bool, "audit_ok": bool,
             "audit_table_ok": bool|None, "audit_global_ok": bool|None}
            —— D1 归因细分位：表级失败 ⇒ exit 1；仅全局段失败 ⇒ exit 0 + AUDIT_GLOBAL_FAIL。

        `quality_audit`:
            "full" (default, production-safe) — run the full-DB quality audit after
              the task and include its result in the returned aggregate. This
              preserves the existing resident/GUI semantic.
            "task" (Phase 1 A5, 2026-10-31) — audit only the tables this invocation
              actually ran (plus the global segments, which are never narrowed).
              Used by GUI single-task/batch delegation so that 73 serial tasks no
              longer mean 73 full-DB scans.
            "none" — skip the full-DB audit. Used by staging phase_run_task for
              staged loads (each target table loaded separately; the final unified
              audit is run by staging Phase 6). A not-yet-loaded sibling target
              table must NOT cause a staged task to appear failed.
        """

        if full_scope is not None:
            # Only an explicit single-task request is admitted. No ambient CHECKPOINT.
            return full_scope.run_once(self, task_name, mode, quality_audit)

        # T2.3（2026-11-08 P0 治本）：入口 CHECKPOINT —— 收敛上一进程遗留 WAL。
        # 逐入口一行（②审条件①）：once 入口必加（强杀遗留 WAL 在此收干净）。
        try:
            from .checkpoint_policy import format_on_open_log
            from .db_checkpoint import checkpoint_database as _ckpt
            from quantstudio._paths import DATA_ROOT as _DR
            _ok, _detail = _ckpt(_DR / "quantstudio.db")
            logger.info(format_on_open_log("once", _ok, _detail))
        except Exception as _e:  # noqa: BLE001 — 入口自检不得阻断任务
            logger.debug(f"[T2.3] 入口 CHECKPOINT 异常（忽略）: {_e}")
        # 案二（2026-11）：启动期日历可用性校验（默认仅告警放行；strict env 可选拒启）。
        self._calendar_preflight()
        if mode not in ("full_range", "incremental"):
            raise ValueError(f"unsupported collection mode: {mode!r}")
        if quality_audit not in ("full", "task", "none"):
            raise ValueError(f"unsupported quality_audit mode: {quality_audit!r}")
        tasks = self.tasks_cfg.get("tasks", [])
        task_found = False
        task_ok = True
        audit_ok = True
        audit_run = False
        task_deferred = 0          # B4（2026-10-23）：让行超时 ⇒ defer 的批次计数
        # A5（Phase 1，2026-10-31）：task 域审计的「本批实际跑过的表」。
        ran_tables = []
        try:
            for task in tasks:
                if task_name and task["name"] != task_name:
                    continue
                if not task_name and not task.get("enabled", True):
                    logger.info(f"[Daemon] skip disabled task: {task['name']}")
                    continue
                task_found = True
                _tbl = str(task.get("table", "") or "")
                if _tbl and _tbl not in ran_tables:
                    ran_tables.append(_tbl)
                try:
                    ok = self.execute_task(task, mode=mode, run_quality_audit=False)
                except _WriteScopeDeferred as _dfr:
                    # B4（六步③·2026-10-23）：引擎在程写作用域未在 WAIT_S 内释放 ⇒
                    # **放弃本批（defer）**：不判失败、不推进水位，下轮水位内自然重拉。
                    # 为什么不能降级 A6 重试：引擎单元实测可达 63min，重试 3 次必耗尽，
                    # 等于 10-23 第 18/19 次失败原样重演（②审实质条件）。
                    task_deferred += 1
                    _price_scope_mark_deferred()
                    logger.warning(
                        "[Daemon] task=%s deferred（写作用域让行超时 %.0fs，在程 %s 个）"
                        "——本批放弃，水位不推进，下轮重拉",
                        task.get("name"), getattr(_dfr, "waited_s", 0.0),
                        getattr(_dfr, "remaining", "?"))
                    continue
                if not ok:
                    task_ok = False
            if task_name and not task_found:
                logger.error(f"[Daemon] task not found: {task_name}")
                task_ok = False
        finally:
            # A5（Phase 1，2026-10-31）：full = 全库（旧行为 / 逃生门）；
            # task = 只审本批实际跑过的表 + 全局段（GUI 单任务/批量委托）。
            if quality_audit in ("full", "task"):
                audit_run = True
                scope_tables = None if quality_audit == "full" else list(ran_tables)
                audit_ok = self._run_full_quality_audit(tables=scope_tables)
                # A6（Phase 1，2026-10-31）：审计未完整时的**机读第三态标记**。
                # GUI 委托是独立子进程，其日志是唯一回传通道 ⇒ 用固定 token
                # `QUALITY_AUDIT_INCOMPLETE` 供 workers.py 精确解析（不做模糊文案匹配），
                # 使界面能显示「数据成功·审计未完成」而非静默判成功或误判失败。
                _qa = getattr(self, "_last_quality_audit", None) or {}
                if _qa.get("incomplete"):
                    logger.error(
                        "[QualityAudit] QUALITY_AUDIT_INCOMPLETE skipped_oom=%s "
                        "query_error=%s timeout=%s interrupted=%s —— "
                        "数据写入成功但审计未完整（第三态，不计入任务失败）",
                        _qa.get("skipped_oom"), _qa.get("query_error"),
                        _qa.get("timeout"), _qa.get("interrupted"))
        _qa_scope = getattr(self, "_last_quality_audit", None) or {}
        return {
            "task_found": task_found,
            "task_ok": task_ok,
            "task_deferred": task_deferred,
            "audit_run": audit_run,
            "audit_ok": audit_ok,
            # D1 归因细分位：表级失败 ⇒ exit 1；仅全局段失败 ⇒ exit 0 + AUDIT_GLOBAL_FAIL
            "audit_table_ok": _qa_scope.get("audit_table_ok"),
            "audit_global_ok": _qa_scope.get("audit_global_ok"),
        }

    def _run_incremental_cycle(self):
        """执行一轮常驻增量任务；无论成功、失败或中断，结束后必跑质量审计。"""
        # 案二（2026-11）：启动期日历可用性校验（默认仅告警放行；strict env 可选拒启）。
        self._calendar_preflight()
        try:
            for task in self.tasks_cfg.get("tasks", []):
                if not self._running:
                    break
                if not task.get("enabled", True):
                    continue
                # Legacy configs may still persist mode=full_range. Resident
                # scheduling never runs those tasks; GUI/CLI can invoke them
                # explicitly through the same execute_task() entry.
                if task.get("mode", "incremental") != "incremental":
                    continue
                try:
                    self.execute_task(task, mode="incremental", run_quality_audit=False)
                except Exception as e:
                    logger.error(f"[Daemon] {task['name']} 执行失败: {e}", exc_info=True)
        finally:
            self._run_full_quality_audit()

    def _authority_reconcile(self, task: Dict, source: str, table: str,
                              batch_id: str) -> Dict:
        """W2-0.9 缺陷 B：通用 authority reconciliation（完整契约 + 原子事务）。

        在 full_range 成功写入后，清除目标表中**既有的非权威/NULL data_source 行**，
        使 authority-locked 表收敛到单一权威源。这是纯 upsert 无法做到的（upsert 只触及
        本次有数据的 code，旧 NULL/akshare 历史行残留会导致 SourceTraceability/
        AuthoritySourceViolation 审计失败）。

        配置契约（严格）：
            authority_reconciliation:
              enabled: true
              mode: purge_non_authoritative      # 仅支持此值
              scope: full_range_only             # 仅支持此值
              cleanup_source_watermark: true|false
        未声明该键的旧任务行为不变。enabled=true 但 mode/scope 为未知值 → fail-fast（ok=False，
        不执行 DELETE），绝不在忽略未知配置后执行删除。

        真实触发条件（全部满足才执行 DELETE）：
          - authority_reconciliation.enabled == true
          - mode == "purge_non_authoritative" 且 scope == "full_range_only"
          - task.authoritative_source 非空
          - task.allow_fallback == false
          - task.mode == "full_range"（runtime）
          - 本轮 actual source == authoritative_source
        cleanup_source_watermark=False 时只删数据行，不删任何 watermark。

        事务：表数据 DELETE、可选 watermark DELETE、后置 source 集合校验位于同一事务
        （BEGIN/COMMIT/ROLLBACK）。任一步失败 → ROLLBACK，不留半删除状态。
        后置结果必须为 source 集合恰好等于 {authoritative}；full_range 有可用写入结果
        却得到空表时不静默 PASS。

        返回 dict：{enabled, ran, ok, reason, mode, scope, cleanup_source_watermark,
                   authoritative_source, actual_source, rows_purged, watermarks_purged,
                   source_set_after}
        失败时 ok=False，调用方将 batch 标记 failed 且不推进水位。
        """
        import re as _re
        result = {"enabled": False, "ran": False, "ok": True, "reason": "",
                  "mode": None, "scope": None, "cleanup_source_watermark": True,
                  "authoritative_source": None, "actual_source": source,
                  "rows_purged": 0, "watermarks_purged": 0, "source_set_after": []}
        recon_cfg = task.get("authority_reconciliation") or {}
        if not recon_cfg.get("enabled", False):
            return result
        result["enabled"] = True

        # 严格契约校验：mode/scope 必须是受支持值，否则 fail-fast（不执行 DELETE）
        rec_mode = recon_cfg.get("mode")
        rec_scope = recon_cfg.get("scope")
        cleanup_wm = recon_cfg.get("cleanup_source_watermark", True)
        result["mode"] = rec_mode
        result["scope"] = rec_scope
        result["cleanup_source_watermark"] = cleanup_wm
        if rec_mode != "purge_non_authoritative":
            result["ok"] = False
            result["reason"] = f"unsupported authority_reconciliation.mode={rec_mode!r}"
            logger.error(f"[{batch_id}] authority_reconciliation BLOCKED: {result['reason']}")
            return result
        if rec_scope != "full_range_only":
            result["ok"] = False
            result["reason"] = f"unsupported authority_reconciliation.scope={rec_scope!r}"
            logger.error(f"[{batch_id}] authority_reconciliation BLOCKED: {result['reason']}")
            return result

        # 触发条件
        authoritative = task.get("authoritative_source")
        result["authoritative_source"] = authoritative
        allow_fb = task.get("allow_fallback", True)
        rt_mode = task.get("mode", "incremental")
        if not authoritative:
            result["reason"] = "authoritative_source not set"
            return result
        if allow_fb:
            result["reason"] = "allow_fallback=true (not strict)"
            return result
        if rt_mode != "full_range":
            result["reason"] = f"runtime mode={rt_mode} (reconciliation is full_range-only)"
            return result
        if source != authoritative:
            result["reason"] = (f"actual source {source!r} != authoritative "
                                f"{authoritative!r}")
            return result

        # 标识符校验：table 必须是可信 schema 标识符（字母/数字/下划线），防 SQL 注入
        if not _re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            result["ok"] = False
            result["reason"] = f"invalid table identifier: {table!r}"
            logger.error(f"[{batch_id}] authority_reconciliation BLOCKED: {result['reason']}")
            return result

        # 触发条件全部满足：执行 purge（原子事务）
        # NOTE: shared_conn() 内部 acquire/release _conn_lock 并返回持久 read_write 连接。
        # 不要外层再套 `with self.writer._conn_lock`（非重入锁会自死锁）。once 模式单表
        # 单线程，在 shared conn 上操作无需再加锁。
        result["ran"] = True
        conn = self.writer.shared_conn()
        try:
            conn.execute("BEGIN")
            rows_before = conn.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            # NULL-safe: IS DISTINCT FROM treats NULL != authoritative correctly
            conn.execute(
                f"DELETE FROM {table} "
                f"WHERE data_source IS DISTINCT FROM ?", [authoritative])
            rows_after = conn.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            result["rows_purged"] = rows_before - rows_after
            wm_before = 0
            wm_after = 0
            if cleanup_wm:
                wm_before = conn.execute(
                    "SELECT COUNT(*) FROM source_watermark WHERE table_name = ?",
                    [table]).fetchone()[0]
                conn.execute(
                    "DELETE FROM source_watermark "
                    "WHERE table_name = ? AND source IS DISTINCT FROM ?",
                    [table, authoritative])
                wm_after = conn.execute(
                    "SELECT COUNT(*) FROM source_watermark WHERE table_name = ?",
                    [table]).fetchone()[0]
                result["watermarks_purged"] = wm_before - wm_after
            # 后置校验：source 集合必须恰好为 {authoritative}（不能是空表——
            # full_range 有可用写入结果却得到空表说明回填未生效，不得静默 PASS）
            remaining = conn.execute(
                f"SELECT DISTINCT data_source FROM {table}").fetchall()
            remaining_sources = {r[0] for r in remaining}
            result["source_set_after"] = sorted(s for s in remaining_sources if s is not None)
            if remaining_sources != {authoritative}:
                # 回滚整个事务，不留半删除状态
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                result["ok"] = False
                if not remaining_sources:
                    result["reason"] = (f"post-reconcile {table} is empty — full_range "
                                        f"produced no usable authoritative rows")
                else:
                    result["reason"] = (f"post-reconcile source set {remaining_sources} "
                                        f"!= {{{authoritative}}}")
                logger.error(f"[{batch_id}] authority_reconciliation FAILED "
                             f"(rolled back): {result['reason']}")
                return result
            conn.execute("COMMIT")
            logger.info(
                f"[{batch_id}] authority_reconciliation: purged "
                f"{result['rows_purged']} non-{authoritative} rows + "
                f"{result['watermarks_purged']} watermarks from {table} "
                f"(source_set_after={result['source_set_after']})")
        except Exception as e:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            result["ok"] = False
            result["reason"] = f"reconciliation error: {e}"
            logger.error(f"[{batch_id}] authority_reconciliation FAILED "
                         f"(rolled back): {e}", exc_info=True)
        return result

    def _run_full_quality_audit(self, should_stop: Optional[Callable[[], bool]] = None,
                                tables: Optional[List[str]] = None):
        """采集完成后执行 Canonical 质量审计。

        should_stop: 由收尾调用方（daemon_lifecycle.run_one_cycle）注入的停请求判据；
        判据只读**已缓存**的 stop 标志（daemon_stop.request 在收尾前已被消费删除，
        重读恒 False）。缺省 None ⇒ 与改前逐位一致（CLI / 测试 / 其余调用点）。
        审计被中断 ⇒ 记录 self._last_quality_audit 并返回 False（未完整审计，非失败）。

        tables（Phase 1 A5，2026-10-31）：表白名单。
        **None ⇒ 全库（旧行为 / CLI 手动逃生门 / daemon 常驻轮次）**；
        给定时只审这些表 + 全局段。env ``QS_AUDIT_SCOPE=all`` 可强制覆盖为全库
        （排障用，优先级高于调用方传入值）。
        """
        # 本轮审计结论（供 run_one_cycle 落 run_state）；空 dict = 未产出结论。
        self._last_quality_audit = {}
        hc = self.tasks_cfg.get("health_check", {})
        if not hc.get("full_quality_after_run", True):
            return True
        # A5（Phase 1）：env 覆盖优先级最高（排障 / 逃生门）。
        _scope_env = str(os.environ.get("QS_AUDIT_SCOPE", "") or "").strip().lower()
        if _scope_env == "all":
            tables = None
        elif _scope_env == "task" and tables is None:
            # env 显式要求 task 域但调用方未给白名单 ⇒ 无法确定范围，保守走全库
            # 并留痕（绝不静默降级为「一个表都不审」）。
            logger.warning(
                "[QualityAudit] QS_AUDIT_SCOPE=task 但调用方未提供表白名单 ⇒ 保守按全库审计")
        logger.info("[QualityAudit] 审计范围=%s",
                    "all(全库)" if tables is None else f"task(表 {len(tables)}: {tables})")
        _audit_t0 = time.perf_counter()
        _scope_tables = tables
        try:
            from .quality_audit import DataQualityAuditor
            # 传入 writer 的持久 read_write 连接，避免 quality_audit 自开 read_only
            # 与 writer 的 read_write 并发触发「different configuration」冲突。
            # 此处采集已完成（_run_full_quality_audit 在 execute_task 末尾调用），
            # 无并发 write，独占 shared_conn 安全。
            authority_rules = build_authority_rules(self.tasks_cfg)
            # QFQ 专项门控：仅编排器 enabled 时启用（None → 完全跳过，disabled
            # 行为逐位不变，不会因历史 qfq 表残留数据新增审计失败）。
            qfq_block = self.tasks_cfg.get("qfq_orchestrator", {}) or {}
            qfq_thresholds = (dict(qfq_block.get("quality_thresholds", {}) or {})
                              if qfq_block.get("enabled") else None)
            _no_wm = set()
            try:
                from quantstudio.delivery.constants import NO_WATERMARK_TABLES as _NW
                _no_wm |= set(_NW)
            except Exception:
                pass
            try:
                for _t in (self.tasks_cfg.get("tasks") or []):
                    if isinstance(_t, dict) and _t.get("passthrough"):
                        _tb = str(_t.get("table") or "").strip()
                        if _tb:
                            _no_wm.add(_tb)
            except Exception:
                pass
            report = DataQualityAuditor(
                self.writer.db_path, self.aligner.schemas,
                no_watermark_tables=_no_wm,
                batch_audit_path=self.batch_audit.db_path,
                quarantine_path=self.quarantine.db_path,
                authority_rules=authority_rules,
                shared_conn=self.writer.shared_conn(),
                qfq_thresholds=qfq_thresholds,
                should_stop=should_stop,
                tables=tables).run()
            interrupted = bool(getattr(report, "interrupted", False))
            # A7（Phase 1，2026-10-31）：审计摘要五键入 run_state，供监控面消费。
            # incomplete = 「本轮审计未完整跑完」（中断 / OOM 跳过 / 查询失败 / 超时），
            # **不含**「审计发现了 error 级问题」（那是审计结论，不是未完成）。
            _issues = list(getattr(report, "issues", []) or [])
            # D1：归因细分位（全局段 vs 表级），供 CLI 退出码与 GUI 文案使用
            _table_ok = bool(getattr(report, "table_ok", True))
            _global_ok = bool(getattr(report, "global_ok", True))
            try:
                self._last_quality_audit["audit_table_ok"] = _table_ok
                self._last_quality_audit["audit_global_ok"] = _global_ok
            except Exception:
                pass
            _skipped_oom = sum(1 for i in _issues
                               if getattr(i, "check", "") == "audit_skipped_oom")
            _query_err = sum(1 for i in _issues
                             if getattr(i, "check", "") == "audit_query_error")
            _timeouts = sum(1 for i in _issues
                            if getattr(i, "check", "") == "audit_timeout")
            self._last_quality_audit = {
                "interrupted": interrupted,
                "skipped_after_stop": int(getattr(report, "skipped_after_stop", 0)),
                "elapsed_s": round(time.perf_counter() - _audit_t0, 1),
                "tables_audited": (len(_scope_tables) if _scope_tables is not None
                                   else len(getattr(self.aligner, "schemas", {}) or {})),
                "scope": "all" if _scope_tables is None else "task",
                "skipped_oom": _skipped_oom,
                "query_error": _query_err,
                "timeout": _timeouts,
                "incomplete": bool(interrupted or _skipped_oom
                                   or _query_err or _timeouts),
            }
            if interrupted:
                # 诚实：本轮审计**未完整**（≠ 审计失败，与下方 except 路径文案可区分）
                logger.warning(
                    f"[QualityAudit] 收到停止请求，审计已中止：已完成 "
                    f"{report.checks_run} 项、跳过 {report.skipped_after_stop} 项"
                    f"（本项为未完整审计，非审计失败）")
                return False
            errors = [issue for issue in report.issues if issue.severity == "error"]
            warnings = [issue for issue in report.issues if issue.severity == "warning"]
            if errors:
                logger.error(f"[QualityAudit] {len(errors)} 类错误，{len(warnings)} 类警告；"
                             f"checks={report.checks_run}")
                for issue in errors[:20]:
                    logger.error(f"[QualityAudit] {issue.table}/{issue.check}: "
                                 f"count={issue.count} {issue.detail}")
            elif warnings:
                logger.warning(f"[QualityAudit] 0 类错误，{len(warnings)} 类警告；"
                               f"checks={report.checks_run}")
            else:
                logger.info(f"[QualityAudit] 全部通过；checks={report.checks_run}")
            return not errors
        except Exception as e:
            logger.error(f"[QualityAudit] 全库审计执行失败: {e}", exc_info=True)
            return False

    # ---------------- 私有 ----------------
    def _get_adapter(self, source: str, task: Optional[Dict] = None):
        if source not in self._adapters:
            src_cfg = self.sources_cfg.get("sources", {}).get(source, {})
            if not src_cfg.get("enabled", False):
                raise RuntimeError(f"数据源 {source} 未启用（sources_config.json）")
            # 替换 ${ENV_VAR} 占位符为环境变量值
            cfg = {}
            for k, v in src_cfg.items():
                if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
                    env_key = v[2:-1]
                    cfg[k] = os.environ.get(env_key, "")
                else:
                    cfg[k] = v
            cfg["name"] = source
            # 修复（2026-08-03 main_db 未配置）：MCP 需 main_db 定位 qfq_aux.db
            # （线1还原依赖因子快照）。daemon 按 data_config.path（writer.db_path）注入，
            # 与 sources_config.json 的注释约定一致。
            if source == "mcp" and "main_db" not in cfg:
                cfg["main_db"] = str(self.writer.db_path)
            self._adapters[source] = create_adapter(source, cfg)
            # A4：MCP adapter 创建时，切换 UpdateDetector 为 MCP 后端
            if source == "mcp":
                from .update_detector import MCPUpdateDetector
                self._update_detector = MCPUpdateDetector(self._adapters[source].client)
        adapter = self._adapters[source]
        # TD-D2：MCP adapter 因子库路径统一路由注入（每次获取刷新——daemon 长跑中
        # ⑤ 释放（released 置 true）后路由结果变化，缓存 adapter 的 override 必须跟随）
        if source == "mcp":
            try:
                adapter.qfq_aux_override = self._qfq_aux_path()
            except Exception as exc:
                logger.warning(f"[QFQ-AuxRoute] MCP adapter 路由注入失败（保留默认）: {exc}")
        if task is not None:
            adapter.configure_execution(task)
        return adapter

    # ---------------- 数据源回退链 ----------------
    def resolve_source_chain(self, task: Dict) -> List[str]:
        """Return the exact enabled runtime fallback chain for a task."""
        return self._resolve_source_chain(dict(task))

    def _resolve_source_chain(self, task: Dict) -> List[str]:
        """解析该 task 的候选源有序列表（去重、保留优先级、仅含已启用且支持该表+freq 的源）。

        优先级来源：
            1. task.source_priority（显式声明的回退顺序，预留替代权威源）
            2. task.source（兼容旧配置，作为兜底首选）
            3. 全局 sources_config.default_source_priority
        过滤：仅保留 sources_config 中 enabled=true 且 adapter.supports_task(table,freq) 为 True 的源。
        适配器实例化失败（如 xtquant 未安装）的源直接跳过。
        """
        table = task.get("table")
        freq = task.get("freq", "daily")
        authoritative = task.get("authoritative_source")
        allow_fallback = task.get("allow_fallback", True)

        # 权威源锁定：当 allow_fallback=false 且 authoritative_source 已设置时，
        # 仅使用该权威源（不追加全局 default_source_priority，不启用任何回退链）。
        if authoritative and not allow_fallback:
            chain: List[str] = [authoritative]
        else:
            chain: List[str] = list(task.get("source_priority") or [])
            s = task.get("source")
            if s and s not in chain:
                chain.append(s)
            global_pri = self.sources_cfg.get("default_source_priority") or []
            for g in global_pri:
                if g not in chain:
                    chain.append(g)

        out: List[str] = []
        for src in chain:
            cfg = self.sources_cfg.get("sources", {}).get(src)
            if not cfg or not cfg.get("enabled", False):
                logger.debug(f"[SourceChain] 源 '{src}' 未启用，跳过")
                continue
            try:
                adapter = self._get_adapter(src, task)
                ok, reason = adapter.supports_task(table, freq)
            except Exception as e:
                logger.debug(f"[SourceChain] 源 '{src}' 适配器不可用: {e}")
                continue
            if not ok:
                logger.debug(f"[SourceChain] 源 '{src}' 不支持 {table}/{freq}: {reason}")
                continue
            out.append(src)
        if len(out) < len(chain):
            skipped = [c for c in chain if c not in out]
            logger.info(f"[SourceChain] task={task.get('name')} 候选链 {chain} → 可用 {out}"
                        f"（跳过未启用/不支持: {skipped}）")
        # 警告：如果声明了 authoritative_source 但未出现在可用源链中
        if authoritative and authoritative not in out:
            logger.warning(
                f"[SourceChain] task={task.get('name')} authoritative_source='{authoritative}' "
                f"不在可用源链 {out} 中（源可能未启用或不支持 {table}/{freq}）")
        return out

    # F-3.3：A4 熔断阈值（方案 §3.3——stale last_sync 积压征兆上限）
    _A4_MAX_WINDOWS = 20

    def _check_cloud_updates_and_repull(self, source: str, table: str, freq: str,
                                         adapter, batch_id: str) -> int:
        """A4 变更检测：增量拉取前查云端 cloud_updated_log，对 repair/full 类
        更新局部重拉（DEDUP 幂等覆盖）。

        仅对 MCP 源生效（tushare 源无云端更新概念，跳过）。
        无 last_sync 基准（首次）→ 跳过检测（不阻塞）。
        detector 返回空 → 零额外开销。

        Returns: 局部重拉的窗口数（0 = 无更新或跳过）。
        """
        if source != "mcp":
            return 0  # 修正 2：仅 MCP 源接入
        try:
            from .update_detector import load_last_sync
            conn = self.writer.shared_conn()
            last_sync = load_last_sync(conn, table)
            if last_sync is None:
                logger.info(f"[{batch_id}] A4 跳过检测：{table} 无 last_sync 基准（首次/升级后）")
                return 0
            updates = self._update_detector.query_updated_since(last_sync)
            if not updates:
                logger.debug(f"[{batch_id}] A4 无云端更新（{table} since {last_sync}）")
                return 0
            # 只处理当前 table + repair/full 类更新
            repull_dates = []
            for u in updates:
                if u.get("table_name") == table and u.get("update_source") in ("repair", "full"):
                    repull_dates.append(str(u.get("trade_date", ""))[:10])
            if not repull_dates:
                logger.info(f"[{batch_id}] A4 有更新但无需重拉（{table} 无 repair/full）")
                return 0
            # F-3.3 熔断（2026-09-08，方案 §3.3）：窗口数超阈值 → 申报跳过不逐日直跑。
            # 实证：stale last_sync（历轮死于写回前）积压 365 窗口，逐日直跑在
            # invalidated 毒化下全败且耗时数小时；窗口应由 last_sync 推进收敛或运维 runbook 处置。
            if len(repull_dates) > self._A4_MAX_WINDOWS:
                logger.warning(
                    f"[{batch_id}] A4 熔断：{table} 检出 {len(repull_dates)} 个 repair/full "
                    f"窗口 > 阈值 {self._A4_MAX_WINDOWS}（stale last_sync 积压征兆），"
                    f"申报跳过逐日重拉——待 last_sync 推进收敛或人工处置: "
                    f"{repull_dates[:5]}...{repull_dates[-3:]}")
                return -1  # 负数 = 熔断跳过（区别于 0=无更新）
            logger.info(f"[{batch_id}] A4 检测到 {table} 有 {len(repull_dates)} 个 "
                        f"repair/full 更新窗口，开始局部重拉: {repull_dates[:5]}")
            # 逐日局部重拉（全市场单日，DEDUP 幂等）
            # ① 停止语义 v3.1：A4 修复段同样要有取消检查点——否则停止请求在 A4 段
            #    被完全忽略（用户已点停止，GUI 仍在逐窗口重拉，且文案只承诺主循环粒度）。
            # ② A4 段进度记账：每窗口完成后写入游标（a4.completed_windows），
            #    停止后再次运行跳过已修复窗口（否则 A4 段进度整段丢失、重复修复）。
            _a4_done = set()
            _a4_cursor = getattr(self, "_task_resume", None)
            if _a4_cursor is not None:
                try:
                    _a4_done = _a4_cursor.a4_completed()
                except Exception:
                    _a4_done = set()
            _a4_total = len(repull_dates)
            _a4_idx = 0
            if _a4_done:
                logger.info(f"[{batch_id}] A4 续传：跳过已修复窗口 "
                            f"{len(_a4_done)}/{_a4_total} 个")
            _a4_invalidated = False
            # 【M-3 2026-10-11】A4 局部重拉同属 stock_daily 写入路径，同样需依赖 + 门
            _a4_nc_df = None
            _a4_val_df = None
            if table == "stock_daily":
                try:
                    _a4_nc_df = self._prepare_namechange_df()
                except Exception as e:
                    logger.warning(f"[{batch_id}] namechange 准备失败（A4）: {e}")
                    _a4_nc_df = None
                try:
                    _a4_val_df = self._prepare_valuation_df(
                        repull_dates[0], repull_dates[-1])
                except Exception as e:
                    logger.warning(f"[{batch_id}] valuation 准备失败（A4）: {e}")
                    _a4_val_df = None
                if not self._namechange_gate(_a4_nc_df, batch_id, pull_failed=False):
                    logger.error(f"[{batch_id}] A4 段中止：依赖表缺失/未准备（防写全 False）")
                    return _a4_idx
            for trade_date in repull_dates:
                if str(trade_date) in _a4_done:
                    _a4_idx += 1
                    continue
                try:
                    raw_df, _ = adapter.fetch_table(
                        table, trade_date, trade_date, freq=freq, codes=["ALL"])
                    if len(raw_df) == 0:
                        # 空窗口不写库，但**仍走段边界**（否则该窗口绕过取消检查）
                        pass
                    else:
                        std_df, _ = self.aligner.align(
                            raw_df, table, source, freq=freq,
                            namechange_df=_a4_nc_df, valuation_df=_a4_val_df)
                        # F-3（M-3 2026-10-11）：覆盖率门未过 ⇒ 中止 A4 段（防覆盖正确值）
                        if table == "stock_daily" and not self._st_coverage_gate(
                                std_df, _a4_nc_df, batch_id):
                            logger.error(f"[{batch_id}] A4 段中止：ST 覆盖率门未过（{trade_date}）")
                            break
                        res = self.validator.validate(std_df, table, batch_id, source, expected_freq=freq)
                        if len(res.passed_df) > 0:
                            self._stamp_and_write(res, table, batch_id, source)
                        logger.info(f"[{batch_id}] A4 重拉 {table}/{trade_date}: "
                                    f"{len(res.passed_df)} 行入库（幂等覆盖）")
                except Exception as e:
                    # F-5 修复（2026-09-08，方案 §3.2）：invalidated/FATAL 属连接级毒化，
                    # 继续"不影响增量"只会让剩余窗口全败+毒化主增量——首个即中止 A4 段。
                    if "invalidated" in str(e).lower() or "Fatal" in str(e):
                        _a4_invalidated = True
                        logger.error(
                            f"[{batch_id}] A4 中止（F-5）：{table}/{trade_date} 写入 "
                            f"invalidated/FATAL（连接毒化），剩余窗口中止——主增量前重建连接: {e}")
                        break
                    logger.warning(f"[{batch_id}] A4 重拉 {table}/{trade_date} 失败（不影响增量）: {e}")
                # ①+② A4 段边界（窗口完成后）：先记账 A4 进度，再查取消（同主循环谓词）。
                # 命中 → TaskCancelled 上抛至 execute_task 收口：不再进入主增量、
                # 水位不推进、A4 已修复窗口保留在库。TaskCancelled 不走上面 except Exception，
                # 因此**不会**被 F-5 判定或降级为「不影响增量」。
                _a4_idx += 1
                self._a4_boundary(trade_date, _a4_idx, _a4_total)
            # F-5：毒化后重建写连接，防主增量继承 invalidated 连接
            if _a4_invalidated:
                try:
                    self.writer.reconnect()
                    logger.info(f"[{batch_id}] A4 毒化后写连接已重建")
                except Exception as re_conn:
                    logger.error(f"[{batch_id}] A4 毒化后重连失败: {re_conn}")
            return len(repull_dates)
        except TaskCancelled:
            # 停止请求在 A4 段命中：**不得**降级为「A4 异常跳过」——那会带着
            # 用户已停止的任务继续跑主增量。上抛至 execute_task 统一收口。
            raise
        except Exception as e:
            logger.warning(f"[{batch_id}] A4 变更检测异常（降级跳过，不影响增量）: {e}")
            return 0

    def _get_safe_watermark(self, source: str, table: str, freq: str) -> Optional[str]:
        """读取水位，并在其领先于 Canonical 实际数据时回退到表内最大日期。"""
        stored = self.writer.get_last_date(source, table, freq)
        if not stored:
            return None
        schema = self.aligner.schemas.get(table, {})
        time_col = schema.get("time_key")
        if not time_col:
            return stored
        try:
            # 用 writer 持久 read_write 连接（避免 read_only 与 write 并发配置冲突）
            columns = {row[0] for row in self.writer.execute_read(f'DESCRIBE "{table}"')}
            where = []
            params = []
            if "data_source" in columns:
                where.append("data_source=?")
                params.append(source)
            if "freq" in columns:
                where.append("freq=?")
                params.append(freq)
            clause = " WHERE " + " AND ".join(where) if where else ""
            rows = self.writer.execute_read(
                f'SELECT MAX("{time_col}") FROM "{table}"{clause}', params or None)
            actual = rows[0][0] if rows else None
            if actual is not None and int(stored) > int(actual):
                logger.warning(f"[Watermark] {source}/{table}/{freq} 水位领先实际数据："
                               f"stored={stored}, actual={actual}，本轮从实际最大日期续拉")
                return str(int(actual))
        except Exception as e:
            logger.warning(f"[Watermark] 校验 {source}/{table}/{freq} 失败，沿用存储水位: {e}")
        return stored

    def _advance_actual_watermark(self, source: str, table: str, freq: str,
                                  batch_id: str) -> Optional[int]:
        """按 Canonical 中本次源的实际最大业务日期推进水位。"""
        schema = self.aligner.schemas.get(table, {})
        time_col = schema.get("time_key")
        if not time_col:
            return None
        try:
            # 用 writer 持久 read_write 连接（避免 read_only 与 write 并发配置冲突）
            columns = {row[0] for row in self.writer.execute_read(f'DESCRIBE "{table}"')}
            where = []
            params = []
            if "data_source" in columns:
                where.append("data_source=?")
                params.append(source)
            if "freq" in columns:
                where.append("freq=?")
                params.append(freq)
            clause = " WHERE " + " AND ".join(where) if where else ""
            rows = self.writer.execute_read(
                f'SELECT MAX("{time_col}") FROM "{table}"{clause}', params or None)
            actual = rows[0][0] if rows else None
            if actual is not None:
                # 红线：水位推进唯一入口（qfq enabled 时四价格表延迟提交）
                self._advance_or_defer_watermark(source, table, freq, int(actual), batch_id)
                return int(actual)
        except Exception as e:
            logger.error(f"[Watermark] 推进 {source}/{table}/{freq} 失败: {e}", exc_info=True)
        return None

    # —— 工作包 D 防线 1：写入后精确自洽（观测，不承担 fail-fast 职责）——

    def _qfq_inv_state(self):
        """防线 1 告警升级状态（惰性初始化；锁保护，per_date/per_stock 多线程安全）。

        D 修复：streak 按 distinct batch_id 聚合（_qfq_bad_streaks: {table: [batch_id,
        ...]} 有序去重）——流式每分片/per_stock 每 code/per_date 每交易日各调一次
        _stamp_and_write，同一坏批次散到多片不得重复计数，否则 1 个坏批误触
        "连续 3 批"阻断。good 批清空 streak 并自动解除 blocked（此前仅重启解除）。
        存的是告警计数，不是快照——快照必须调用栈局部变量沿调用链传入
        （任务书补充 B：禁实例级缓存快照）。
        """
        import threading
        if self._qfq_inv_lock is None:
            self._qfq_inv_lock = threading.Lock()
            self._qfq_bad_streaks = {}      # {table: [batch_id, ...]} distinct 有序
            self._qfq_blocked_tables = set()
        return self._qfq_inv_lock, self._qfq_bad_streaks, self._qfq_blocked_tables

    def _qfq_selfcheck_log(self, table: str, batch_id: str, result: Dict,
                           status: str = "checked") -> None:
        """自检审计落库（append-only，写 batch_audit.db 独立表，G 修复）。

        G 修复：此前写 qfq_aux.db（因子库应保持只读，且写的还是 legacy 路径）。
        改写到 BatchAudit 同库（data_cfg.batch_audit_path，默认 batch_audit.db）
        的独立 append 表——同库同域满足任务书 §1.4"落审计计数"，不污染
        per-batch REPLACE 语义的 batch_audit 主表，也不碰任何因子库。
        供防线 2.1 周期扫描汇总（S1：含 skipped_no_snapshot 健康计数）。
        """
        try:
            import sqlite3
            from quantstudio._paths import db_path as _dbp
            audit_path = self.data_cfg.get(
                "batch_audit_path", str(_dbp("batch_audit.db")))
            with sqlite3.connect(audit_path, timeout=30) as conn:
                conn.execute("PRAGMA busy_timeout=30000")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS qfq_selfcheck_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts TEXT, batch_id TEXT, table_name TEXT, status TEXT,
                        sampled INTEGER, bad INTEGER, skipped INTEGER,
                        missing_factor_rows INTEGER, detail TEXT)""")
                # T1 观测增补（过审硬约束"UNKNOWN 占比可发现"落库面）：
                # unknown_rows/anchor_source 两列扩展——旧库 ALTER 失败仅降级
                # 为「日志可见」不回退失败（观测不扰主路径）。
                _cols = [r[1] for r in conn.execute(
                    "PRAGMA table_info(qfq_selfcheck_log)").fetchall()]
                if "unknown_rows" not in _cols:
                    try:
                        conn.execute("ALTER TABLE qfq_selfcheck_log "
                                     "ADD COLUMN unknown_rows INTEGER")
                        conn.execute("ALTER TABLE qfq_selfcheck_log "
                                     "ADD COLUMN anchor_source TEXT")
                        _cols += ["unknown_rows", "anchor_source"]
                    except sqlite3.Error:
                        pass
                if "unknown_rows" in _cols:
                    conn.execute(
                        "INSERT INTO qfq_selfcheck_log "
                        "(ts, batch_id, table_name, status, sampled, bad, skipped, "
                        " missing_factor_rows, detail, unknown_rows, anchor_source) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        [datetime.now().isoformat(timespec="seconds"), batch_id,
                         table, status, int(result.get("sampled", 0)),
                         int(result.get("bad", 0)), int(result.get("skipped", 0)),
                         int(result.get("missing_factor_rows", 0)),
                         json.dumps(result.get("bad_detail", [])[:20],
                                    ensure_ascii=False, default=float),
                         int(result.get("unknown_rows", 0)),
                         str(result.get("anchor_source", "caller"))])
                else:
                    conn.execute(
                        "INSERT INTO qfq_selfcheck_log "
                        "(ts, batch_id, table_name, status, sampled, bad, skipped, "
                        " missing_factor_rows, detail) VALUES (?,?,?,?,?,?,?,?,?)",
                        [datetime.now().isoformat(timespec="seconds"), batch_id,
                         table, status, int(result.get("sampled", 0)),
                         int(result.get("bad", 0)), int(result.get("skipped", 0)),
                         int(result.get("missing_factor_rows", 0)),
                         json.dumps(result.get("bad_detail", [])[:20],
                                    ensure_ascii=False, default=float)])
                conn.commit()
        except Exception as exc:
            logger.warning(f"[QFQ-Invariant] 自检审计落库失败（不影响写入）: {exc}")

    def _qfq_aux_path(self):
        """TD-D2 统一 QFQ 因子库路由：写入锚/读取锚/防线监测全部走这里（无参）。

        双条件（resolve_runtime_aux_path，任务书 v1.1 §2.1）：
          ① ⑤ 释放门 qfq_aux_paths.json "released": true（当前 false）；
          ② 主库 qfq_active_cutover 存在记录（writer.execute_read 只读查询）。
        任一不满足/不可判定 → fail-secure legacy。
        ⚠️ 当前真实态：b6_formal_20260807_v2 已 active（v6.7.43）但 ⑤ 未释放
        （released=false）→ 必须仍走 legacy；此方法同时修复工作包 D 遗留的
        分叉（防线 2/3 曾经 orch.aux_db 优先 → dynamic 解析指向空 gen1 库）。
        路由结果带 reason 随 _qfq_aux_route_reason 可查（审计日志用）。
        """
        from .qfq_aux_router import resolve_runtime_aux_path
        try:
            ps = self._qfq_config().price_source
        except Exception:
            ps = "mcp"   # 防御：无 tasks_cfg 的构造路径（测试/mock）→ mcp 缺省
        path, reason = resolve_runtime_aux_path(
            main_db=self.writer.db_path,
            # getattr 防御：兼容旧版/mock writer（无 execute_read → 条件②不可判定
            # → fail-secure legacy，不阻断采集）
            duckdb_read=getattr(self.writer, "execute_read", None),
            price_source=ps,
            config_path=getattr(self, "qfq_aux_paths_config", None),
            logger=logger)
        self._qfq_aux_route_reason = reason
        return path

    _qfq_aux_route_reason = "unresolved"

    def _qfq_align_aux_path(self):
        """TD-D2 收敛后保留的兼容别名（防线 1 调用点）——统一走 _qfq_aux_path()。"""
        return self._qfq_aux_path()

    def _qfq_aux_db_routed(self):
        """TD-D2 收敛后保留的兼容别名（防线 2.1/3 调用点）——统一走 _qfq_aux_path()。

        原实现（orch.aux_db 优先）已废弃：dynamic 模式下 orch.aux_db 会被解析为
        世代库（当前空 gen1），导致防线 2/3 读空库分叉——统一路由双条件修复此问题。
        """
        return self._qfq_aux_path()

    # ---------------- P2：因子查询缓存（单周期）----------------
    _QFQ_FACTOR_CACHE_ENV = "QS_QFQ_INVARIANT_FACTOR_CACHE"
    # 2026-11-11（节点⑳·总调度裁甲）：容量原硬编码 8，但实测一轮 13 shard × 5 表 = 65 个
    # 不同 key（key 含 lo_ms/hi_ms 时间窗），容量 8 < 需求 65 ⇒ 写入即 evict ⇒ hit_rate 恒 0%
    # （日志实测 hit=0 miss=65 evict=57 hit_rate=0.0% size=8）。
    # 改为 env 可配，默认 512（足够容纳一轮全部 key）；置 8 即退回改动前行为。
    _QFQ_FACTOR_CACHE_MAX_ENV = "QS_QFQ_FACTOR_CACHE_MAX"
    _QFQ_FACTOR_CACHE_MAX_DEFAULT = 512
    _QFQ_FACTOR_CACHE_MAX = 8  # 保留旧常量（回退语义/外部引用兼容），实际容量走 _qfq_factor_cache_max()

    def _qfq_factor_cache_max(self) -> int:
        """缓存容量上限：env 覆盖 > 默认 512。非法值/异常一律回落默认（fail-safe）。"""
        import os as _os
        raw = str(_os.environ.get(self._QFQ_FACTOR_CACHE_MAX_ENV, "")).strip()
        if not raw:
            return self._QFQ_FACTOR_CACHE_MAX_DEFAULT
        try:
            v = int(raw)
        except (TypeError, ValueError):
            return self._QFQ_FACTOR_CACHE_MAX_DEFAULT
        return max(1, v)

    def _qfq_factor_cache_enabled(self) -> bool:
        import os as _os
        return str(_os.environ.get(self._QFQ_FACTOR_CACHE_ENV, "1")).strip().lower() \
            not in ("0", "false", "no", "off")

    def _qfq_factor_lookup_cached(self, adj_table: str, codes, lo_ms, hi_ms):
        """按 (table, 窗口, code 指纹) 缓存的因子查询。开关关闭 ⇒ 直查（不缓存）。"""
        from .qfq_invariant import _load_factor_lookup, open_ro_sqlite

        def _direct():
            ap = self._qfq_align_aux_path()
            con = open_ro_sqlite(ap)
            try:
                return _load_factor_lookup(con, adj_table, list(codes),
                                          day_lo_ms=lo_ms, day_hi_ms=hi_ms)
            finally:
                con.close()

        if not self._qfq_factor_cache_enabled():
            return _direct()
        import hashlib
        from collections import OrderedDict
        if self._qfq_factor_cache is None:
            self._qfq_factor_cache = OrderedDict()
            self._qfq_factor_cache_stats = {"hit": 0, "miss": 0, "evict": 0}
        fp = hashlib.sha1(",".join(codes).encode("utf-8")).hexdigest()[:16]
        key = (adj_table, lo_ms, hi_ms, fp)
        cache = self._qfq_factor_cache
        if key in cache:
            cache.move_to_end(key)
            self._qfq_factor_cache_stats["hit"] += 1
            return cache[key]
        self._qfq_factor_cache_stats["miss"] += 1
        val = _direct()
        cache[key] = val
        _cache_max = self._qfq_factor_cache_max()  # 循环外读一次，避免每次迭代读 env
        while len(cache) > _cache_max:
            cache.popitem(last=False)
            self._qfq_factor_cache_stats["evict"] += 1
        st = self._qfq_factor_cache_stats
        _denom = st["hit"] + st["miss"]
        logger.info("[qfq] 因子查询缓存 hit=%d miss=%d evict=%d hit_rate=%.1f%% (size=%d/%d)",
                    st["hit"], st["miss"], st["evict"],
                    100.0 * st["hit"] / _denom if _denom else 0.0, len(cache), _cache_max)
        return val

    def _qfq_invalidate_factor_cache(self, reason: str = "") -> None:
        """显式失效（P2 主失效路径）：post-ingest 写因子后 / reanchor 后 / 周期结束。"""
        if self._qfq_factor_cache:
            n = len(self._qfq_factor_cache)
            self._qfq_factor_cache.clear()
            logger.info("[qfq] 因子查询缓存失效（%s）：清 %d 条", reason or "-", n)

    # ---------------- REPLAY-SKIP：分钟表按行去重（2026-11-04）----------------
    _MINUTE_DEDUPE_TABLES = frozenset({"stock_minutes", "etf_minutes"})
    _MINUTE_DEDUPE_ENV = "QS_MINUTE_DEDUPE"
    _MINUTE_DEDUPE_CHUNK = 200_000        # 时间窗内单次读取上限（防爆内存）

    def _minute_dedupe_enabled(self, table, task) -> bool:
        """分钟表是否启用按行去重（RS）。显式配置优先，其次表名默认，env 可全局关闭。"""
        import os as _os
        if str(_os.environ.get(self._MINUTE_DEDUPE_ENV, "1")).strip().lower() \
                in ("0", "false", "no", "off"):
            return False
        task = task or {}
        if task.get("dedupe_unchanged") is False:
            return False
        if task.get("skip_unchanged") is False:
            return False
        if task.get("dedupe_unchanged") is True:
            return True
        return isinstance(table, str) and table in self._MINUTE_DEDUPE_TABLES

    def _filter_unchanged_rows_scoped(self, df, table: str, exclude=None):
        """**按本批时间窗**查库比对，剔出内容完全相同的行（分钟表专用）。

        与 _filter_unchanged_snapshot_rows 的关键差异：后者 `SELECT ... FROM table`
        **全表读**（stock_minutes 2.47 亿行 / etf_minutes 1.42 亿行 ⇒ 会读爆），
        本函数只读 `time BETWEEN 本批 min/max` 的窗口行（≈本批规模）。
        """
        if df is None or len(df) == 0:
            return df
        schema = self.aligner.schemas.get(table, {})
        pk = [c for c in schema.get("primary_key", []) if c in df.columns]
        if not pk or "time" not in df.columns:
            return df
        exclude = set(exclude or [])
        # 2026-11-04 真机首验修复：df 含 **aligner 中间列**（如 adj_factor、is_qfq 等）而表里没有
        # ⇒ 直接用于 SELECT 会 Binder Error（实测：「Referenced column "adj_factor" not found」）
        # ⇒ 必须与**表实际列**取交集。取不到列清单时退回原行为（仍可能报错并被 except 兜住）。
        try:
            _table_cols = set(self.writer._table_columns(table))
        except Exception:      # noqa: BLE001
            _table_cols = set(df.columns)
        pk = [c for c in pk if c in _table_cols] or pk
        compare_cols = [c for c in df.columns
                        if c not in set(pk) | exclude and c in _table_cols]
        if not compare_cols:
            return df
        try:
            t_ser = pd.to_numeric(df["time"], errors="coerce").dropna()
            if t_ser.empty:
                return df
            tmin, tmax = int(t_ser.min()), int(t_ser.max())
            selected = pk + compare_cols
            quoted = ", ".join('"' + c.replace('"', '""') + '"' for c in selected)
            existing = self.writer.read_df(
                f'SELECT {quoted} FROM "{table}" '
                f'WHERE time >= {tmin} AND time <= {tmax}')
        except Exception as exc:      # noqa: BLE001  比对失败 ⇒ 回到全量写（保守）
            logger.warning(f"[MinuteDiff] {table} 窗口读失败，回退全量 upsert: {exc}")
            return df
        if existing is None or existing.empty:
            return df
        incoming = df.set_index(pk, drop=False)
        current = existing.drop_duplicates(pk, keep="last").set_index(pk, drop=False)
        aligned = current.reindex(incoming.index)
        changed = pd.Series(~incoming.index.isin(current.index),
                            index=incoming.index, dtype=bool)
        for col in compare_cols:
            a, b = incoming[col], aligned[col]
            equal = a.eq(b) | (a.isna() & b.isna())
            changed |= ~equal.fillna(False)
        out = incoming.loc[changed.to_numpy()].reset_index(drop=True)
        logger.info(f"[MinuteDiff] {table}: validated={len(df)} changed={len(out)} "
                    f"unchanged={len(df)-len(out)} exclude={sorted(exclude)}")
        return out[df.columns]

    def _qfq_factor_cache_report(self) -> dict:
        st = dict(self._qfq_factor_cache_stats or {"hit": 0, "miss": 0, "evict": 0})
        _d = st["hit"] + st["miss"]
        st["hit_rate"] = round(100.0 * st["hit"] / _d, 1) if _d else 0.0
        st["size"] = len(self._qfq_factor_cache or {})
        return st

    def _qfq_invariant_after_align(self, df, table: str, batch_id: str, source: str,
                                   adj_latest_map=None) -> None:
        """写入前自洽自检（_filter_unchanged 之后对最终写入 df 做；告警优先不阻断）。

        口径 A（R3）：优先用调用链传入的本批 align 实际使用的 adj_latest_map；
        不可得时兜底重新加载并落 warning（自检锚可能与写入锚不一致）。
        仅守 MCP 权威源（tushare/xtquant 保留待废弃，不做废弃源维护面——
        任务书 §1.3 用户澄清，R1 撤回）。
        """
        try:
            if table not in self._QFQ_PRICE_TABLES or source != "mcp":
                return
            if df is None or len(df) == 0:
                return
            latest = adj_latest_map
            _anchor_src = "caller"
            if not latest:
                latest, _earliest = self._load_qfq_global_snapshot(table)  # 兜底
                if latest:
                    _anchor_src = "r3_reload"  # T1：自检锚可能与写入锚不一致
                    logger.warning(
                        f"[QFQ-Invariant] {table} {batch_id} 自检锚缺失，回退重新加载"
                        f"（可能与写入锚不一致，R3 兜底路径）")
            if not latest:
                # S1 防线健康监控：快照不可得 → 记 skipped 计数（防静默空转）
                self._qfq_selfcheck_log(table, batch_id, {}, status="skipped_no_snapshot")
                return
            from .qfq_invariant import check_qfq_invariant
            r = check_qfq_invariant(df, table, latest,
                                    aux_path=self._qfq_align_aux_path(),
                                    source=source, anchor_source=_anchor_src,
                                    lookup_fn=self._qfq_factor_lookup_cached)
            if r["bad"] > 0 or r["sampled"] > 0 or r["skipped"] > 0:
                self._qfq_selfcheck_log(table, batch_id, r)
            # T1 观测增补（过审硬约束）：UNKNOWN 占比>20% → mass_unknown 可见，
            # 防 UNKNOWN 沦为吞异常后门（检查器覆盖退化须可被发现）。
            _unk = int(r.get("unknown_rows", 0))
            _udenom = _unk + int(r.get("sampled", 0))
            if _udenom and _unk / _udenom > 0.20:
                logger.warning(
                    f"[QFQ-Invariant] {table} {batch_id} mass_unknown："
                    f"UNKNOWN 占比 {_unk}/{_udenom}（anchor_source={_anchor_src}"
                    f" cross_source_adj_i={r.get('cross_source_adj_i', 0)}）"
                    f"——检查器覆盖退化，须排查 map 传递链")
            # 告警升级链（任务书 §1.4，D 修复：streak 按 distinct batch_id；
            # 错误一 T2 修订 2026-09-22：单批 rate>5% 立即阻断撤销——9-06 33 次
            # CRITICAL 实证该阈值在锚演进/重载窗下大面积误报；改为
            #   连续 ≥3 distinct 坏批，或 双批且单批 rate>20%（真错写快通道）。
            # r3_reload 路径偏离已计 unknown 不计 bad（streak 天然不被锚不一致推高）。
            if r["bad"] > 0:
                rate = r["bad"] / max(r["sampled"], 1)
                logger.error(
                    f"[QFQ-Invariant] {table} {batch_id} 自洽偏离 {r['bad']}/{r['sampled']}"
                    f" 行（rate={rate:.2%} unknown={_unk}"
                    f" xsrc={r.get('cross_source_adj_i', 0)}）例: {r['bad_detail'][:3]}")
                lock, streaks, blocked = self._qfq_inv_state()
                with lock:
                    batches = streaks.setdefault(table, [])
                    if batch_id not in batches:
                        batches.append(batch_id)
                    if len(batches) >= 3 or (rate > 0.20 and len(batches) >= 2):
                        blocked.add(table)
                        logger.critical(
                            f"[QFQ-Invariant] {table} 自洽偏离达阻断阈值："
                            f"连续 {len(batches)} 个批次（或双批且单批 {rate:.2%}>20%）"
                            f"→ 阻断下一轮该表任务（水位不推进，任务书 §1.4；"
                            f"good 批自动解除；解除须重启 daemon 或 good 批）")
            else:
                lock, streaks, blocked = self._qfq_inv_state()
                with lock:
                    streaks[table] = []
                    blocked.discard(table)   # D 修复：good 批自动解除阻断
        except Exception as exc:
            # 自检是观测：任何内部异常不得影响写入主流程
            logger.warning(f"[QFQ-Invariant] {table} {batch_id} 自检异常（不影响写入）: {exc}")

    def qfq_invariant_should_block(self, table: str) -> bool:
        """任务执行入口检查：该表是否已被防线 1 阻断（连续 N 批偏离）。"""
        try:
            lock, _streaks, blocked = self._qfq_inv_state()
            with lock:
                return table in blocked
        except Exception:
            return False

    # —— 工作包 D 防线 2.1：因子表完整性扫描（必然执行点调用，不依赖编排器）——

    def _make_tushare_cross_fn(self):
        """构造独立交叉源抽核函数（tushare 官方 adj_factor/fund_adj）。

        独立性以 MCP 为唯一权威因子源的终态为前提（R2）：库内因子来自聚源、
        核验来自 tushare，两源不同。过渡期 tushare 历史因子被抽中为同源核验
        （已知可接受，终态由 MCP 全量覆盖后消除）。构造失败返回 None（不阻断）。

        C 修复：真实配置结构为 sources_config.json 的 sources.tushare 嵌套
        （顶层是 _note/sources/default_source_priority），此前读顶层 .get("tushare")
        恒为空 → 交叉核验为死代码。mcp_only profile 中 tushare enabled=false 且
        无 token（QFQ 闭环改用 mcp 驱动 discovery）→ 明确 warning 后跳过。
        """
        try:
            import tushare as ts
            # C 修复：读 sources.tushare 嵌套（真实结构），并尊重 enabled 开关
            src_cfg = (self.sources_cfg.get("sources", {})
                       .get("tushare", {})) or {}
            if not src_cfg.get("enabled", False):
                logger.warning("[QFQ-FactorAudit] 交叉源 tushare enabled=false"
                               "（mcp_only 禁用），独立交叉源抽核不可用——"
                               "因子源错只能靠防线 1+缺日/跳变/突增监测兜底")
                return None
            tok = src_cfg.get("token") or os.environ.get("TUSHARE_TOKEN")
            if not tok:
                logger.warning("[QFQ-FactorAudit] 交叉源 tushare 无 token，抽核跳过")
                return None
            pro = ts.pro_api(tok)

            def _cross(code: str):
                from .aligner import normalize_code
                bare = normalize_code(str(code), "tushare_to_raw") or str(code)
                suffix = ".SH" if bare.startswith(("5", "6", "9")) else ".SZ"
                api_name = "fund_adj" if bare.startswith(("5", "1")) else "adj_factor"
                api = getattr(pro, api_name)
                df = api(ts_code=f"{bare}{suffix}",
                         start_date="20200101",
                         end_date=datetime.now().strftime("%Y%m%d"))
                if df is None or len(df) == 0:
                    return None
                return float(df.sort_values("trade_date")["adj_factor"].iloc[-1])
            return _cross
        except Exception as exc:
            logger.warning(f"[QFQ-FactorAudit] 交叉源构造失败（抽核跳过）: {exc}")
            return None

    def _audit_qfq_factor_integrity(self, cross_source_fn=None) -> Dict:
        """因子表完整性扫描（只读扫 qfq_aux.db，产出告警，不写库）。

        挂点（任务书 §2.1 补充 A）：由 daemon_lifecycle 在常驻轮次末尾
        _run_full_quality_audit（finally 必跑）的并列位置调用——编排器
        disabled 时 post_ingest 是 no-op，而因子监测不应依赖编排器开关。
        同时汇总 S1 防线健康计数（qfq_selfcheck_log 近 24h skipped_no_snapshot）。
        """
        from .qfq_invariant import audit_factor_integrity, open_ro_sqlite
        aux_conn = None
        cal_conn = None
        try:
            # A 修复：跟随编排器动态路由（orch.aux_db 优先：dynamic 模式下
            # mcp-gen1 → qfq_aux_mcp_gen1.db；未构造回退 legacy）——权威因子源监测
            aux_conn = open_ro_sqlite(self._qfq_aux_db_routed())
            try:
                import duckdb
                cal_conn = duckdb.connect(str(self.writer.db_path), read_only=True)
            except Exception as exc:
                logger.debug(f"[QFQ-FactorAudit] 主库只读打开失败（缺日检查跳过）: {exc}")
                cal_conn = None
            cross_cfg = False
            try:
                cross_cfg = bool(getattr(self._qfq_config(),
                                         "factor_cross_check_enabled", False))
            except Exception:
                cross_cfg = False
            fn = cross_source_fn
            if fn is None and cross_cfg:
                fn = self._make_tushare_cross_fn()
            r = audit_factor_integrity(aux_conn, cal_conn, cross_source_fn=fn)
            for w in r.get("warnings", []):
                logger.warning(f"[QFQ-FactorAudit] {w}")
            for e in r.get("errors", []):
                logger.error(f"[QFQ-FactorAudit][ERROR] {e}")
            # S1：防线自身健康监控——近 24h 快照不可得导致自检跳过的计数
            # （G 修复后日志在 batch_audit.db，不在因子库查）
            try:
                import sqlite3 as _sq
                from quantstudio._paths import db_path as _dbp
                _audit_db = self.data_cfg.get(
                    "batch_audit_path", str(_dbp("batch_audit.db")))
                with _sq.connect(_audit_db, timeout=10) as _ac:
                    since = (datetime.now() - timedelta(hours=24)).isoformat(timespec="seconds")
                    row = _ac.execute(
                        "SELECT COUNT(*) FROM qfq_selfcheck_log "
                        "WHERE status='skipped_no_snapshot' AND ts >= ?",
                        [since]).fetchone()
                    n_skip = int(row[0]) if row else 0
                if n_skip > 0:
                    logger.warning(f"[QFQ-FactorAudit] 防线1健康监控：近24h 自检因快照"
                                   f"不可得跳过 {n_skip} 批（aux 库可能故障，S1）")
                    r["selfcheck_skipped_24h"] = n_skip
            except Exception:
                pass  # 表不存在（自检从未运行）→ 正常
            self._qfq_selfcheck_log("factor_audit", "lifecycle",
                                    {"sampled": 0, "bad": len(r.get("errors", [])),
                                     "skipped": 0, "missing_factor_rows": 0,
                                     "bad_detail": r.get("errors", [])[:20]},
                                    status="factor_audit")
            return r
        except Exception as exc:
            logger.warning(f"[QFQ-FactorAudit] 因子完整性扫描异常（不阻断）: {exc}")
            return {"warnings": [f"扫描异常: {exc}"], "errors": [], "stats": {}}
        finally:
            try:
                if aux_conn is not None:
                    aux_conn.close()
            except Exception:
                pass
            try:
                if cal_conn is not None:
                    cal_conn.close()
            except Exception:
                pass

    # —— 工作包 D 防线 3：黄金行启动冒烟（不阻断启动）——

    def qfq_golden_row_smoke(self) -> Dict:
        """启动黄金行冒烟自检（定位：冒烟测试，非防线；不匹配仅告警）。

        A 修复：aux 路径跟随编排器动态路由（_qfq_aux_db_routed）；主库连接用
        writer.shared_conn()（F 修复：不自开 read_only 连接，避免与 writer 的
        read_write 并发 different-configuration 冲突；调用方负责借用生命周期）。
        """
        from .qfq_invariant import check_golden_rows
        conn = None
        try:
            conn = self.writer.shared_conn()
            r = check_golden_rows(main_conn=conn,
                                  aux_path=self._qfq_aux_db_routed())
            if r.get("mismatched", 0) > 0:
                logger.error(f"[QFQ-Golden] 黄金行冒烟不匹配 {r['mismatched']}/{r['checked']}："
                             f"{[d for d in r['details'] if d.get('mismatch')]}")
            elif r.get("checked", 0) > 0:
                logger.info(f"[QFQ-Golden] 黄金行冒烟通过 {r['checked']}/{r['checked']}")
            for d in r.get("details", []):
                if d.get("error"):
                    logger.warning(f"[QFQ-Golden] 黄金行 {d.get('code')}@{d.get('date')}: {d['error']}")
            return r
        except Exception as exc:
            logger.warning(f"[QFQ-Golden] 黄金行冒烟异常（不阻断启动）: {exc}")
            return {"checked": 0, "mismatched": 0, "details": [], "skipped": 0}


    def _stamp_and_write(self, res, table: str, batch_id: str, source: str,
                         task: Optional[Dict] = None,
                         adj_latest_map: Optional[Dict] = None):
        """Stamp provenance, then write only changed rows for snapshot datasets.

        工作包 D 防线 1：可选参数 adj_latest_map = 本批 align 实际使用的全局快照
        （口径 A，沿调用链传入的调用栈局部变量；任务书 R3/补充 B）。自检点在
        _filter_unchanged_snapshot_rows 之后、writer.write 之前——对最终要写入的
        df 做（skip_unchanged 过滤后 df 才与实际写入行一致）。
        """
        task = task or {}
        # A1a 下一刀（2026-09-17）：仅在流式打点探针在场时累计三段耗时（零行为变更；
        # 探针不在场时仅为两次 getattr 判断）。用于把 "write" 桶拆成 copy / invariant / sqlwrite。
        _probe = getattr(self, "_sp_probe", None)
        import time as _tsp
        _t_seg = _tsp.perf_counter() if _probe is not None else None
        df = res.passed_df
        if df is not None and len(df) > 0:
            df = df.copy()
        if _probe is not None:
            _probe["copy"] = _probe.get("copy", 0.0) + (_tsp.perf_counter() - _t_seg)
            _t_seg = _tsp.perf_counter()
        if df is not None and len(df) > 0 and "data_source" in self.writer._table_columns(table):
            df["data_source"] = task.get("data_source_label", source)
        if (df is not None and len(df) > 0
                and task.get("dataset_kind") == "snapshot"
                and task.get("skip_unchanged", False)):
            df = self._filter_unchanged_snapshot_rows(
                df, table, exclude=task.get("change_compare_exclude", ["update_time"]))
        elif df is not None and len(df) > 0 and self._minute_dedupe_enabled(table, task):
            # REPLAY-SKIP（2026-11-04）：分钟表按**内容**去重（不是按时间）——
            # 数据已在库且内容相同 ⇒ 跳过写入（原本无条件全量 upsert，229 批全部
            # 「新增 0 + 更新 50000」= 100% 无效重写）。用时间窗限定读，避免全表读。
            df = self._filter_unchanged_rows_scoped(
                df, table, exclude=task.get("change_compare_exclude", ["update_time"]))
        # —— 防线 1：写入前自洽自检（只读观测；bad 落审计+告警，不阻断本次写入）——
        self._qfq_invariant_after_align(df, table, batch_id, source,
                                        adj_latest_map=adj_latest_map)
        if _probe is not None:
            _probe["invariant"] = _probe.get("invariant", 0.0) + (_tsp.perf_counter() - _t_seg)
            _t_seg = _tsp.perf_counter()
        # —— B3/B4（六步③·2026-10-23）：写作用域检测 + 让行/defer ——
        # 为什么：引擎对 minute 表的分段 front UPDATE（apply_minute_segments /
        # apply_fresh_minute_staged）与任务 streaming upsert 写**同一行**（不同列），
        # DuckDB 按 tuple 级 MVCC 判冲突 ⇒ 提交期 write-write conflict（key 恒定为分段
        # 首根 bar）。锁只能串行「同表写入口」，且引擎段级写未被 A1 登记覆盖（peers=0 实弹）
        # ⇒ 唯一可靠手段：写前查在程作用域，命中则让行；超时 ⇒ defer 本批（②审条件：
        # 不降级 A6 重试——引擎单元可达 63min，重试 3 次必耗尽等于旧失败原样重演）。
        if (isinstance(table, str) and df is not None and len(df) > 0
                and table in _SERIAL_WRITE_TABLES):
            try:
                from quantstudio.pipeline.writers import (
                    _scope_enabled, price_scope_conflicts, wait_for_scope,
                    WriteScopeDeferred as _WSD)
                if _scope_enabled():
                    _codes = (set(df["code"].astype(str))
                              if "code" in df.columns else None)
                    _t_ser = (pd.to_numeric(df["time"], errors="coerce")
                              if "time" in df.columns else None)
                    _tmin = (int(_t_ser.min()) if _t_ser is not None
                             and _t_ser.notna().any() else None)
                    _tmax = (int(_t_ser.max()) if _t_ser is not None
                             and _t_ser.notna().any() else None)
                    if price_scope_conflicts(table, _codes, _tmin, _tmax):
                        _released, _waited, _rem = wait_for_scope(
                            table, _codes, _tmin, _tmax)
                        if not _released:
                            logger.warning(
                                "[DuckDBWriter] %s batch=%s 让行超时 %.0fs"
                                "（在程作用域 %d 个）⇒ defer 本批（不判失败、水位不推进）",
                                table, batch_id, _waited, len(_rem))
                            raise _WSD(table=table, batch_id=batch_id,
                                       waited_s=_waited, remaining=len(_rem))
            except _WSD:
                raise                          # defer 必须上抛（不得被吞成普通写失败）
            except Exception:
                pass                           # 检测自身失败绝不阻断正常写入
        scope = getattr(task, "full_scope", None)
        result = self.writer.write(df, table, batch_id,
                                   **({"full_scope": scope} if scope is not None else {}))
        if _probe is not None:
            _probe["sqlwrite"] = _probe.get("sqlwrite", 0.0) + (_tsp.perf_counter() - _t_seg)
        if table == "index_constituents" and df is not None and len(df) > 0:
            # F3 修订：成分批次写入后立即打 snapshot_meta 完整性契约
            # （expected_count/status 在打点确定，不依赖未来数据）。
            from quantstudio.pipeline.index_constituents_meta import refresh_snapshot_meta
            with self.writer._conn_lock:
                conn = self.writer._conn()
                try:
                    refresh_snapshot_meta(
                        conn, index_codes=sorted(df["index_code"].astype(str).unique()))
                finally:
                    conn.close()
        return result

    def _filter_unchanged_snapshot_rows(self, df: pd.DataFrame, table: str,
                                        exclude=None) -> pd.DataFrame:
        """Keep new/changed snapshot rows; never delete locally retained history."""
        schema = self.aligner.schemas.get(table, {})
        pk = [c for c in schema.get("primary_key", []) if c in df.columns]
        if not pk:
            return df
        exclude = set(exclude or [])
        compare_cols = [c for c in df.columns if c not in set(pk) | exclude]
        if not compare_cols:
            return df
        try:
            selected = pk + compare_cols
            quoted = ", ".join('"' + c.replace('"', '""') + '"' for c in selected)
            existing = self.writer.read_df(f'SELECT {quoted} FROM "{table}"')
        except Exception as exc:
            logger.warning(f"[SnapshotDiff] {table} existing-read failed; falling back to full-batch upsert: {exc}")
            return df
        if existing is None or existing.empty:
            return df

        incoming = df.set_index(pk, drop=False)
        current = existing.drop_duplicates(pk, keep="last").set_index(pk, drop=False)
        aligned = current.reindex(incoming.index)
        changed = pd.Series(~incoming.index.isin(current.index), index=incoming.index, dtype=bool)
        for col in compare_cols:
            equal = incoming[col].eq(aligned[col]) | (incoming[col].isna() & aligned[col].isna())
            changed |= ~equal.fillna(False)
        out = incoming.loc[changed.to_numpy()].reset_index(drop=True)
        logger.info(f"[SnapshotDiff] {table}: validated={len(df)} changed={len(out)} "
                    f"unchanged={len(df)-len(out)} exclude={sorted(exclude)}")
        return out[df.columns]

    @staticmethod
    def _snapshot_watermark(end: str) -> str:
        """Store snapshot success date as Asia/Shanghai midnight milliseconds."""
        stamp = pd.Timestamp(str(end))
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("Asia/Shanghai")
        else:
            stamp = stamp.tz_convert("Asia/Shanghai")
        return str(int(stamp.normalize().timestamp() * 1000))

    def _fetch_adj_factor(self, adapter, codes: Optional[list], start: str, end: str,
                          is_etf: bool = False):
        """拉取复权因子供 aligner 计算 8 个复权字段。
        仅 tushare 支持 adj_factor/fund_adj API；其他源返回 None（复权字段留 NULL，不影响主流程）。
        复权因子存 SQLite（qfq_aux.db），避免重复拉取。is_etf=True 时用 fund_adj 接口。"""
        from .qfq_maintenance import QFQMaintenance, resolve_ts_codes
        from .aligner import normalize_code, to_ms_timestamp
        qfq = QFQMaintenance(self._qfq_aux_path())   # TD-D2：统一路由
        # codes 可能是裸码或带后缀；统一用 resolve_ts_codes 解析为 Tushare ts_code
        # （元数据优先，资产类型感知前缀 fallback）。修复：market_of_code 对 ETF
        # 裸码（5/1 开头）会误判 BJ，改用 resolve_ts_codes 保证 daemon 与
        # QFQFactorRefresher 后缀推导一致。
        raw_codes = [str(c).strip() for c in (codes or [])]
        if raw_codes:
            asset_type = "ETF" if is_etf else "STOCK"
            tushare_codes = resolve_ts_codes(
                raw_codes, asset_type=asset_type, main_db=str(self.writer.db_path))
        else:
            tushare_codes = []
        # 转裸码列表（用于 SQL 查询过滤）
        bare_codes = [normalize_code(c, "tushare_to_raw") for c in tushare_codes]
        try:
            qfq.fetch_adj_factor(adapter, tushare_codes, start, end, is_etf=is_etf)
            # 从 qfq_aux.db 读回当前 code 的数据（而非全表，性能优化）
            # QFQ bug 修复（2026-08-14）：ETF 因子写入 fund_adj 表，必须分表读——
            # 原固定 SELECT FROM adj_factor 导致 ETF 路径读空/读残留错因子。
            aux_tbl = "fund_adj" if is_etf else "adj_factor"
            import sqlite3
            import pandas as pd
            codes_in = "','".join(bare_codes)
            with sqlite3.connect(qfq.db_path, timeout=30) as conn:
                conn.execute("PRAGMA busy_timeout=30000")
                adj_df = pd.read_sql_query(
                    f"SELECT * FROM {aux_tbl} WHERE code IN ('{codes_in}')", conn)
            if len(adj_df) == 0:
                return None
            logger.debug(f"[QFQ] adj_factor 准备就绪: {len(adj_df)} 行")
            return adj_df
        except Exception as e:
            logger.warning(f"[QFQ] adj_factor 拉取失败（复权字段将留 NULL）: {e}")
            return None

    def _prepare_close_df(self, codes: Optional[list], start: str, end: str) -> Optional["pd.DataFrame"]:
        """为 stock_float_share 补算 circ_mv 准备收盘价 DataFrame（列 code/time/close）。

        从 DuckDB stock_daily 查询 codes 在 start~end 范围的收盘价。
        aligner 的 _derive_market_value 用 merge_asof 按 end_date 取最近交易日 close。
        返回 None 表示无行情数据（补算跳过）。
        """
        try:
            import pandas as pd
            import duckdb
            from .aligner import normalize_code, to_ms_timestamp
            db_path = self.writer.db_path
            # 过滤 None/空 + 去重（codes 可能含 None 导致 join 失败）
            bare_codes = list({normalize_code(str(c), "tushare_to_raw")
                               for c in (codes or []) if c is not None and str(c).strip()})
            bare_codes = [c for c in bare_codes if c and c != "None"]
            if not bare_codes:
                return None
            start_ms = to_ms_timestamp(start)
            end_ms = to_ms_timestamp(end) + 86_400_000  # 含 end 当天
            # 用 writer 持久 read_write 连接（避免 read_only 与 write 并发配置冲突）
            df = self.writer.read_df("""
                SELECT code, time, close FROM stock_daily
                WHERE code IN (SELECT unnest(?))
                  AND time >= ? AND time <= ?
            """, [bare_codes, start_ms, end_ms])
            if len(df) == 0:
                logger.debug(f"[Daemon] _prepare_close_df: stock_daily 无 {start}~{end} 行情（补算将跳过）")
                return None
            logger.debug(f"[Daemon] _prepare_close_df: {len(df)} 行 close（{len(bare_codes)} codes）")
            return df
        except Exception as e:
            logger.warning(f"[Daemon] _prepare_close_df 失败（市值补算将跳过）: {e}")
            return None

    def _namechange_gate(self, namechange_df, batch_id: str, pull_failed: bool = False) -> bool:
        """F-1（D-4，2026-10-10）：stock_daily 的 ST 推导依赖表缺失/未准备 → fail-loud。

        范围精确（②审修订）：**仅**「依赖表缺失/未准备」fail-loud；
        「网络拉取失败」（pull_failed=True）维持既有重试+告警语义，本门不触发。
        返回 False ⇒ 调用方中止该批次（拒绝写入 ST 列全 False 的数据）。
        """
        if pull_failed:
            return True
        if namechange_df is not None and len(namechange_df) > 0:
            return True
        msg = "依赖表 stock_namechange 缺失/未准备：拒绝写入 stock_daily（防 is_st_reliable 静默全 False）"
        logger.error("[%s] %s", batch_id, msg)
        try:
            self.batch_audit.record(batch_id, "stock_daily", "unknown", "stock_daily", "daily",
                                    0, 0, 0, 0, 0, "failed", msg, datetime.now().isoformat())
        except Exception:
            pass
        return False

    def _st_coverage_gate(self, std_df, namechange_df, batch_id: str) -> bool:
        """F-3（D-4 新增检测型）：stock_daily 的 ST 真值覆盖率门。

        规则：若 namechange 在本批日期区间内存在 ST/*ST 记录（code 在批内、变更日 ≤ 批末日），
        而写出行 `is_st_reliable` 无任何 True ⇒ 判定推导未生效（2026-08~09 事故形态），fail-loud。
        返回 False ⇒ 调用方跳过写入。
        """
        try:
            if std_df is None or len(std_df) == 0:
                return True
            if 'is_st_reliable' not in getattr(std_df, 'columns', []):
                return True
            if namechange_df is None or len(namechange_df) == 0:
                return True
            import pandas as _pd
            nc = namechange_df
            if 'status_after' not in nc.columns or 'change_date' not in nc.columns:
                return True
            st_rows = nc[nc['status_after'].astype(str).isin(('ST', '*ST'))]
            if len(st_rows) == 0:
                return True
            codes = set(std_df['code'].astype(str))
            max_t = _pd.to_numeric(std_df['time'], errors='coerce').max()
            hit = st_rows[st_rows['code'].astype(str).isin(codes)
                          & (_pd.to_numeric(st_rows['change_date'], errors='coerce') <= max_t)]
            if len(hit) == 0:
                return True
            n_true = int(_pd.Series(std_df['is_st_reliable']).fillna(False).astype(bool).sum())
            if n_true == 0:
                msg = (f"ST 覆盖率门未过：namechange 命中 {len(hit)} 条 ST 记录，"
                       f"但本批 is_st_reliable 全为 False（推导未生效）→ 拒绝写入")
                logger.error("[%s] %s", batch_id, msg)
                try:
                    self.batch_audit.record(batch_id, "stock_daily", "unknown", "stock_daily", "daily",
                                            0, 0, 0, 0, 0, "failed", msg, datetime.now().isoformat())
                except Exception:
                    pass
                return False
            return True
        except Exception as exc:
            logger.warning("[%s] ST 覆盖率门异常（不阻断，按既有语义继续）: %s", batch_id, exc)
            return True

    def _prepare_namechange_df(self) -> Optional["pd.DataFrame"]:
        """为 stock_daily 推导 is_st_reliable 读取已入库简称变更历史。

        stock_namechange 已作为 stock_daily 前置依赖自动触发（全量入库），
        此处仅从 DuckDB 读已入库数据，零网络开销。
        若 DB 为空（auto-trigger 失败或首次未触发），返回 None → is_st_reliable 留 False。
        """
        try:
            # 用 writer 持久 read_write 连接（避免 read_only 与 write 并发配置冲突）
            try:
                df = self.writer.read_df(
                    "SELECT code, change_date, status_after FROM stock_namechange")
                if len(df) > 0:
                    logger.info(f"[Daemon] namechange 复用已入库数据: {len(df)} 行")
                    return df
            except Exception:
                pass  # 表不存在或空
            logger.debug("[Daemon] namechange DB 为空，is_st_reliable 将留 False")
            return None
        except Exception as e:
            logger.warning(f"[Daemon] _prepare_namechange_df 失败: {e}")
            return None

    def _prepare_etf_daily_bounds(self) -> pd.DataFrame:
        """Read first/last etf_daily bars used to fill missing reference dates."""
        try:
            return self.writer.read_df("""
                SELECT code, MIN(time) AS first_bar_ms, MAX(time) AS last_bar_ms
                FROM etf_daily
                GROUP BY code
            """)
        except Exception as exc:
            logger.warning(f"[Daemon] etf_daily bounds unavailable; keeping Tushare null dates: {exc}")
            return pd.DataFrame(columns=["code", "first_bar_ms", "last_bar_ms"])

    def _prepare_valuation_df(self, start: str, end: str) -> Optional["pd.DataFrame"]:
        """为 stock_daily 推导 is_delisting_risk + 估值字段补全 准备每日估值 DataFrame。

        从已入库 stock_daily_valuation 读近 20 日数据（依赖：stock_daily_valuation 任务先入库）。
        - circ_mv：用于 is_delisting_risk（近 20 日 MIN(circ_mv) < 5e8）
        - pe_ttm/pb/turnover_rate：用于 aligner 补 stock_daily 的 peTTM/pbMRQ/turn 列
          （xtquant 不提供这些估值字段，tushare 时代来自 daily_basic；切 xtquant 后由本表 PIT JOIN 补全，
           保持数据适配层 duckdb_data_access.py 读 stock_daily 这些列时拿到非 NULL 值，避免回测层歧义）。
        返回 None 表示无数据（aligner 退化为仅靠 close<1 兜底 + 估值列留 NULL）。

        ⚠️ 依赖顺序：本函数依赖 stock_daily_valuation 的**数据已入库**——该依赖由**代码自动
        前置**满足，不依赖 collector_tasks.json 的数组顺序：stock_daily 任务执行时会自动先跑
        stock_daily_valuation（三条执行路径均有：_run_with_source、_execute_task_per_trade_date、
        _execute_task_per_stock；触发块以该任务 enabled 为门）。
        （2026-10-03 取证订正：原文案「必须在 stock_daily 之前执行（collector_tasks.json 顺序）」
        把机制误归于配置顺序——实为代码自动前置，配置顺序对该依赖不构成约束。）
        """
        try:
            from .aligner import to_ms_timestamp
            db_path = self.writer.db_path
            start_ms = to_ms_timestamp(start) - 20 * 86_400_000   # 多取 20 日做窗口
            end_ms = to_ms_timestamp(end) + 86_400_000
            # 用 writer 持久 read_write 连接（避免 read_only 与 write 并发配置冲突）
            df = self.writer.read_df("""
                SELECT code, time, circ_mv, pe_ttm, pb, turnover_rate
                FROM stock_daily_valuation
                WHERE time >= ? AND time <= ?
            """, [start_ms, end_ms])
            if len(df) == 0:
                logger.warning(f"[Daemon] stock_daily_valuation 无 {start}~{end} 数据"
                               "（is_delisting_risk 仅靠 close<1 兜底，peTTM/pb/turn 留 NULL）")
                return None
            logger.info(f"[Daemon] valuation 准备: {len(df)} 行（用于 delisting_risk PIT + 估值字段补全）")
            return df
        except Exception as e:
            logger.warning(f"[Daemon] _prepare_valuation_df 失败: {e}")
            return None

    @staticmethod
    def _bump_date(last: Optional[str]) -> Optional[str]:
        """把水位推进一天，并返回适配器统一接受的 YYYY-MM-DD。

        source_watermark.last_date 使用毫秒时间戳；旧实现直接返回毫秒数，
        随后被各适配器按日期字符串截断，导致增量请求日期失真。
        同时兼容历史遗留的 YYYY-MM-DD / YYYYMMDD 水位。
        """
        if not last:
            return None
        try:
            value = str(last).strip()
            if value.isdigit() and int(value) > 10**11:
                current = pd.to_datetime(int(value), unit="ms", utc=True).tz_convert("Asia/Shanghai")
            else:
                current = pd.Timestamp(value)
                if current.tzinfo is None:
                    current = current.tz_localize("Asia/Shanghai")
                else:
                    current = current.tz_convert("Asia/Shanghai")
            return (current + timedelta(days=1)).strftime("%Y-%m-%d")
        except (ValueError, TypeError, OverflowError):
            return None

    def _failure_gate(self, task: Dict, failed: int, attempted: int, source: str = None,
                      is_reject: bool = False, freq: str = None):
        """统一分片任务失败率门禁；默认允许失败比例不超过 0.01%。

        PR6b-1 修复（2026-07-23）：拒绝率（is_reject=True）对 xtquant source
        放宽到 1%。原因：xtquant back 复权是逐 tick 累积，同根 K 线 OHLC
        因子有 2-4% 微差（算法固有，非数据错误），validator 已用源感知阈值
        （xtquant back 5%），但仍有一小部分边缘 case 超过 5% 被隔离（~0.5-0.6%）。
        daemon 的 0.01% 拒绝率阈值把这些正常隔离当任务失败，触发无意义的
        源切换链 + 不推进 watermark（导致下次全量重拉）。

        【修复（2026-08-03 MCP 拒绝率放宽）】：MCP 的拒绝率对 source 放宽到 1%。
        原因：QuestDB 数据本身有少量异常行（如 159300 的 amount 数据错误、
        反向拆分后的价格异常），UnitCheck 正确拦截这些异常行属正常数据质量
        过滤，daemon 的 0.01% 阈值把这些正常隔离当任务失败。MCP 数据量巨大
        （stock_daily 960万行/etf_daily 209万行），0.01% 阈值过于严格。

        【分表型校准（客户反馈包 2026-09-23 问题3，用户裁定选项1）】：
        `max_reject_rate_mcp` 的 1% 系**日线口径校准**，对分钟表偏严——分钟表
        真实异常率天然高一个量级，导致「异常被正确拦截、批次却被整体判负、
        水位不推进」。新增按 freq 分键的分钟阈值（沿用 `_health_check` 的
        `*_by_freq` 风格）。

        **本项只调整「批次判负线」，不改变任何行的判拒结果**：越界行仍由
        validator 照常 REJECT → 进隔离区，不因阈值放宽而入库。

        阈值取值依据（实测，见 docs/evidence/mcp-pull-four-issues-acceptance-20260923.md）：
        - 40 个 1 日窗逐窗拒绝率（2025-01~2026-09，etf_minutes + stock_minutes 各 20 窗）：
          etf P50=4.38% / P99=5.05% / max=5.06%；stock P50=0.15% / P99=2.03% / max=2.03%
        - 客户实测判负记录：etf_minutes 全窗 1.4985%（932,382/62.2M）触发 1% 判负
        - 历史记录（既有文档）：etf_minutes 1.49%（905,599/60.6M）触发判负；
          stock_minutes 回补 0.108% 未触发
        - 真实单位错（手/股 ×100）时拒绝率 = 100% ⇒ 阈值须远低于它
        ⇒ 取 max(P99)×1.58 ≈ **8%**（整数、单一值覆盖两表、余量对最大窗 58%）。

        拉取失败率（is_reject=False）保持 0.01% 严格——那是真正的拉取失败，
        不是数据质量过滤。
        """
        cfg = self.tasks_cfg.get("quality_gate", {})
        threshold = float(task.get("max_failure_rate", cfg.get("max_failure_rate", 0.0001)))
        # 拒绝率对 xtquant 放宽（AdjustmentFactorConsistency 算法固有微差）
        if is_reject and source == "xtquant":
            threshold = max(threshold, float(cfg.get("max_reject_rate_xtquant", 0.01)))
        # 拒绝率对 mcp 放宽（QuestDB 数据异常行属正常质量过滤）
        if is_reject and source == "mcp":
            threshold = max(threshold, float(cfg.get("max_reject_rate_mcp", 0.01)))
        # 分表型校准：分钟表独立阈值。判定**只按 freq**，与 source 无关——
        # xtquant 分钟表是历史事故路径（手/股单位错配批量误拒），同样适用。
        # （开发期自纠：初版嵌在 `source == "mcp"` 分支内，测试反证 xtquant 分钟
        #   漏配阈值 0.01，已移出。）
        if is_reject and freq in _MINUTE_FREQS:
            threshold = max(threshold, float(cfg.get("max_reject_rate_minute", 0.08)))
        threshold = max(0.0, threshold)
        rate = (failed / attempted) if attempted > 0 else 0.0
        passed = rate <= threshold
        # 缺陷#11（firefly 2026-10-25，②审预照准参数落地）：小样本豁免——
        # 仅拒批通道（is_reject=True）。纯比率阈值在小分母上失真：同 108 条
        # 真脏行（引擎拦截正确），159,136 行窗口 0.068% 通过，5,384 行窗口
        # 2.006% 整体判负（客户实测，分母缩 30 倍比率放 30 倍）。豁免 =
        # failed ≤ 绝对下限 且 rate ≤ 硬帽（quality_gate.max_reject_abs_floor
        # 默认 200 / max_reject_hard_cap 默认 0.05，均可配）。语义边界沿用
        # 2026-09-23 分表型校准裁定口径：只调「批次判负线」，不改变任何行的
        # 判拒结果（越界行照常 REJECT 进隔离区）；拉取失败通道
        # （is_reject=False，真失败）零变化不豁免。
        if is_reject and not passed:
            _abs_floor = float(cfg.get("max_reject_abs_floor", 200))
            _hard_cap = float(cfg.get("max_reject_hard_cap", 0.05))
            if failed <= _abs_floor and rate <= _hard_cap:
                passed = True
        return passed, rate, threshold

    @staticmethod
    def _date_range_empty(start: str, end: str) -> bool:
        """日期范围已追平时直接跳过，避免向适配器传入 start > end。"""
        try:
            return pd.Timestamp(start) > pd.Timestamp(end)
        except (ValueError, TypeError):
            return False

    def _max_date(self, df: pd.DataFrame, table: str) -> Optional[str]:
        """按 schema.time_key 计算本批最大业务日期，避免表名硬编码漂移。"""
        schema = self.aligner.schemas.get(table, {})
        time_col = schema.get("time_key") or "time"
        if time_col not in df.columns or len(df) == 0:
            return None
        max_val = df[time_col].max()
        try:
            return str(int(max_val))
        except (ValueError, TypeError):
            return None

    def _interruptible_sleep(self, sec: int):
        """可被 _running=False 中断的 sleep（每 5s 检查一次）"""
        for _ in range(sec // 5):
            if not self._running:
                break
            time.sleep(5)

    def _health_check(self):
        """健康检查：数据新鲜度。

        阈值按"缺 1 个完整交易日才算 stale"原则，支持三级 fallback：
            table 级 > freq 级 > 全局默认。
        配置示例（collector_tasks.json::health_check）::

            "stale_alert_hours": 30,                # 全局默认（日线：覆盖过夜 + daemon 17:00 调度窗口）
            "stale_alert_hours_by_freq": {
                "1min": 20                          # 分钟：15:00 收盘 → 次日 11:00 才报
            },
            "stale_alert_hours_by_table": {
                "fin_indicator": 2200,              # 季报：~90 天
                "balance_statement": 2200,
                "income_statement": 2200,
                "cashflow_statement": 2200,
                "stock_float_share": 720            # 流通股本：~30 天
            }

        缺省默认值 30h（向后兼容：旧 config 只有 stale_alert_hours=6 时仍按 6 取，
        不改变既有行为；新 config 显式提高到 30h 才启用分级阈值）。
        """
        hc = self.tasks_cfg.get("health_check", {})
        if not hc:
            return
        global_default = hc.get("stale_alert_hours", 30)
        by_freq = hc.get("stale_alert_hours_by_freq", {}) or {}
        by_table = hc.get("stale_alert_hours_by_table", {}) or {}
        for task in self.tasks_cfg.get("tasks", []):
            chain = self._resolve_source_chain(task)
            source = chain[0] if chain else task.get("source")
            if not source:
                continue
            table = task["table"]
            freq = task.get("freq", "daily")
            # 三级 fallback：table 级 > freq 级 > 全局默认
            if table in by_table:
                stale_hours = by_table[table]
            elif freq in by_freq:
                stale_hours = by_freq[freq]
            else:
                stale_hours = global_default
            last = self._get_safe_watermark(source, table, freq)
            if last:
                try:
                    last_dt = (pd.Timestamp(int(last), unit="ms", tz="UTC")
                               .tz_convert("Asia/Shanghai").tz_localize(None).to_pydatetime())
                except (TypeError, ValueError, OverflowError):
                    logger.warning(f"[HealthCheck] {source}/{table}/{freq} 非法水位: {last}")
                    continue
                age_h = (datetime.now() - last_dt).total_seconds() / 3600
                if age_h > stale_hours:
                    logger.warning(f"[HealthCheck] {source}/{table}/{freq} 数据过期 "
                                   f"(last={last}, age={age_h:.1f}h > {stale_hours}h)")


def _load_json(path) -> Dict:
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_env(value):
    """把 ${ENV_VAR} 占位符替换为环境变量"""
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        return os.environ.get(value[2:-1], "")
    return value


def build_authority_rules(tasks_cfg: Dict) -> Dict:
    """从 collector_tasks 构建 authority_rules，供 quality audit 和 staging 使用。

    Returns: {table_name: {"authoritative_source": str, "allow_fallback": bool}}
    """
    rules = {}
    for task in tasks_cfg.get("tasks", []):
        if not isinstance(task, dict):
            continue
        auth = task.get("authoritative_source")
        if auth:
            rules[task["table"]] = {
                "authoritative_source": auth,
                "allow_fallback": task.get("allow_fallback", True),
            }
    return rules


# ---------------------------------------------------------------------------
# 同 candidate 幂等短路（2026-09-20 批准，建议 1 · 小件）
# 背景：etf_minutes 等价格表的 deferred 水位被 qfq gate 长期 hold 时，每轮
#   从旧水位重放同一窗口（实测 1,214,811 行/轮 × 每日 4–5 轮），空耗配额与 IO。
# 判据（四条同时成立才短路）：
#   ① A4 变更检测裁决 = 0（无 repair/full 变更；有则照常重拉，绝不漏上游修订）；
#   ② 已有锚（本进程内至少做过一次真实拉取）——重启后首轮必真实拉取（兜底）；
#   ③ 距上次真实拉取 < FORCED_REPLAY_DAYS（30 天强放旁路，防上游回溯修订）；
#   ④ qfq_watermark_intent 存在 pending 且其 candidate 领先存储水位。
# 回退：环境变量 QS_DEFERRED_REPLAY_SHORTCIRCUIT=0/off 关闭（等效旧行为）。
# ---------------------------------------------------------------------------
FORCED_REPLAY_DAYS = 1           # 2026-09-22 裁定 a：30→1（上游新增的可见延迟 <=1 天；
                                 # 依据：实测 A4=0 与「上游有新增行」并不互斥 —— 原 30 天会把新增可见性
                                 # 最坏推到 30 天后。每日至少真实拉取一次，仍省掉同日其余轮次重放。）
DEFERRED_SHORTCIRCUIT_ENV = "QS_DEFERRED_REPLAY_SHORTCIRCUIT"
# 未命中留痕专用 logger（2026-09-22 裁定 b）：显式降到 DEBUG —— daemon 的 root 为 INFO，
# 若沿用模块 logger 打 DEBUG 将**不落盘**（实测近 3 日 DEBUG 行数=0）。子 logger 自行放行
# DEBUG 记录、经 root handler 输出，且**只影响本 logger**（模块其它 DEBUG 仍被 INFO 挡住）。
_SC_LOG = logging.getLogger("quantstudio.pipeline.watermark_shortcircuit")
_SC_LOG.setLevel(logging.DEBUG)


def should_skip_deferred_replay(conn, stored_watermark, *, source: str, table: str,
                                freq: str, a4_verdict: int, last_pull_ts,
                                now_ts: float,
                                forced_replay_days: int = FORCED_REPLAY_DAYS):
    """纯判定：本轮是否可因「同 candidate 延迟提交」而跳过重放。

    Returns: (skip: bool, reason: str)
    """
    age_h = ("n/a" if last_pull_ts is None
             else "%.2f" % ((float(now_ts) - float(last_pull_ts)) / 3600.0))
    ctx = "a4=%s anchor_age_h=%s wm=%s forced_replay_days=%s" % (
        a4_verdict, age_h, stored_watermark, forced_replay_days)
    if a4_verdict != 0:
        return False, "a4_verdict=%s（有 repair/full 或熔断 ⇒ 照常重拉）| %s" % (a4_verdict, ctx)
    if last_pull_ts is None:
        return False, "no-anchor（本进程内尚未真实拉取过）| %s" % ctx
    age = float(now_ts) - float(last_pull_ts)
    if age >= float(forced_replay_days) * 86400.0:
        return False, ("forced-replay-due（锚龄 %.2f 天 >= %d 天）| %s"
                       % (age / 86400.0, forced_replay_days, ctx))
    try:
        row = conn.execute(
            "SELECT MAX(CAST(candidate_watermark AS BIGINT)) FROM qfq_watermark_intent "
            "WHERE source=? AND table_name=? AND freq=? AND status='pending'",
            [source, table, freq]).fetchone()
    except Exception as e:  # 表缺失/历史库 ⇒ 不短路（保守）
        return False, "intent 查询失败（保守不短路）: %s | %s" % (str(e)[:80], ctx)
    cand = row[0] if row else None
    ctx2 = "%s pending_candidate=%s" % (ctx, cand)
    if cand is None:
        return False, "no-pending-intent | %s" % ctx2
    if stored_watermark is None:
        return False, "no-stored-watermark | %s" % ctx2
    try:
        if int(cand) <= int(stored_watermark):
            return False, ("candidate-not-ahead（cand=%s <= wm=%s）| %s"
                           % (cand, stored_watermark, ctx2))
    except (TypeError, ValueError):
        return False, "candidate-unparsable | %s" % ctx2
    return True, ("pending candidate %s > watermark %s，A4=0，锚龄 %.1f 小时"
                  % (cand, stored_watermark, age / 3600.0))


def deferred_shortcircuit_enabled() -> bool:
    """环境回退开关：默认开；=0/false/off/空以外任意值仍视为开（fail-open 语义同 writer 闸）。"""
    v = os.environ.get(DEFERRED_SHORTCIRCUIT_ENV, "").strip().lower()
    return v not in ("0", "false", "off")


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def _get_git_commit() -> str:
    """获取当前 git commit hash（启动日志打印，便于精确验收）。失败返回 'unknown'。"""
    try:
        import subprocess
        root = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root), capture_output=True, text=True, timeout=2)
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return "unknown"


# ── D1（节点⑳ ②审）：审计裁决与退出码契约（纯函数，便于固化开关优先级表）──
# 开关写死表（**优先级从上到下**）：
#   ① QS_AUDIT_STRICT_FAIL=1        ⇒ 旧语义逐位还原：任何 audit 失败 ⇒ exit 1（最高优先级）
#   ② QS_AUDIT_SCOPE_ATTRIBUTION=legacy ⇒ 旧归因：全局段失败按表级处理 ⇒ exit 1
#   ③ 默认（新语义）                 ⇒ 表级失败 ⇒ exit 1；仅全局段失败 ⇒ exit 0 + AUDIT_GLOBAL_FAIL
# 互斥关系：①与②同向（同为"从严"），不冲突；③只在前两者都未启用时生效。
AUDIT_GLOBAL_FAIL_TOKEN = "AUDIT_GLOBAL_FAIL"


def resolve_audit_exit(*, task_ok: bool, audit_run: bool, audit_ok: bool,
                       audit_table_ok=None, audit_global_ok=None,
                       env=None) -> Tuple[int, str]:
    """返回 (exit_code, reason)。纯函数：不含 I/O，便于单测固化优先级与互斥。"""
    env = os.environ if env is None else env

    def _flag(name: str) -> bool:
        return str(env.get(name, "0") or "0").strip().lower() in ("1", "true", "yes", "on")

    if not audit_run:
        return (0 if task_ok else 1), "task-only"
    if audit_ok:
        return (0 if task_ok else 1), "audit-pass"
    strict = _flag("QS_AUDIT_STRICT_FAIL")
    legacy = str(env.get("QS_AUDIT_SCOPE_ATTRIBUTION", "") or "").strip().lower() == "legacy"
    table_bad = (audit_table_ok is False)
    global_bad = (audit_global_ok is False)
    if strict:
        return 1, "strict-fail(any audit issue ⇒ 1)"
    if legacy:
        return 1, "legacy-attribution(global issue counted as table)"
    if table_bad:
        return 1, "table-scope audit failure"
    if global_bad:
        return 0, f"{AUDIT_GLOBAL_FAIL_TOKEN}(global-scope only)"
    return 1, "audit failed(unclassified)"



def main():
    # 笔5（2026-09-23 A 案裁定①）：版本闸 —— 非 1.4.x 拒启。
    # 覆盖 daemon 的两种入口形态：`-m quantstudio.pipeline.daemon` 与**直启** `python daemon.py`。
    from quantstudio.pipeline.duckdb_version_gate import require_duckdb_version

    require_duckdb_version("daemon (quantstudio.pipeline.daemon)")

    parser = argparse.ArgumentParser(description="QuantStudio 常驻采集进程")
    parser.add_argument("--mode", choices=["forever", "once"], default="forever",
                        help="forever=7×24常驻 / once=单次执行")
    parser.add_argument("--task", default=None, help="once 模式下指定任务名")
    parser.add_argument("--pull-mode", choices=["full_range", "incremental"],
                        default="incremental",
                        help="once mode range: full_range or incremental")
    parser.add_argument("--max-iter", type=int, default=None,
                        help="forever 模式下最大迭代次数（测试用）")
    parser.add_argument("--config-dir", default=str(ROOT / "config"),
                        help="配置目录")
    parser.add_argument("--instance-token", default=None,
                        help="v3: GUI 启动传入的实例 token（用于身份校验）。"
                             "CLI 手动启动可不传，daemon 自行生成。")
    parser.add_argument("--runtime-manifest", default=None, type=str,
                        help="Absolute path to write runtime manifest JSON after collector init (atomic write)")
    parser.add_argument("--runtime-nonce", default=None, type=str,
                        help="Nonce UUID to embed in runtime manifest for replay protection")
    # W2-0.8 缺陷 E：显式控制单任务后的全库审计。默认 full（生产/常驻语义不变）；
    # staging 分阶段装载用 none，避免尚未回填的兄弟目标表导致当前任务假失败。
    parser.add_argument("--quality-audit", choices=["full", "task", "none"], default="full",
                        help="once 模式下任务后的质量审计：full=全库(默认/逃生门) | "
                             "task=仅本任务表+全局段(GUI 单任务/批量委托) | none=不审")
    parser.add_argument("--allow-non-main-target", action="store_true",
                        help="允许写入非主库目标（默认拒绝：目标库必须为主库 data/quantstudio.db）。"
                             "2026-09-13 裁定①：误选 profile 导致数据落 staging 库的同类错误不再靠人工兜底。")
    args = parser.parse_args()

    # v3 日志：TimedRotatingFileHandler（午夜轮转，保留 14 天）+ 控制台
    from logging.handlers import TimedRotatingFileHandler
    from quantstudio._paths import DATA_ROOT
    log_dir = DATA_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = TimedRotatingFileHandler(
        log_dir / "daemon.log", when="midnight", backupCount=14, encoding="utf-8")
    file_handler.suffix = "%Y-%m-%d"
    stream_handler = logging.StreamHandler()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=[stream_handler, file_handler])
    # Review FIX-5：GUI 启动场景（stdout/stderr 重定向到 bootstrap_{token}.log）下，
    # logging 初始化后移除 StreamHandler，避免 bootstrap 文件持续接收整份日志副本
    # 且无轮转能力。CLI 手动启动场景保留 StreamHandler（输出到终端）。
    # bootstrap 文件只捕获 basicConfig 之前的 import/启动崩溃，符合其设计目的。
    if args.instance_token and sys.platform == "win32":
        # GUI 启动：stdout 是 bootstrap 文件 fd
        if not sys.stdout.isatty():
            logging.getLogger().removeHandler(stream_handler)
            logger.info("[CLI] GUI 启动场景：已移除 StreamHandler，"
                        "后续日志仅写 daemon.log（bootstrap 文件停止增长）")

    cdir = Path(args.config_dir)

    if args.mode == "once":
        # once 模式：collector_run.lock 内 from_configs + run_once + close（不写 daemon status）
        from .daemon_lifecycle import CollectorRunLock
        logger.info(f"[CLI] 单次执行模式 task={args.task or 'ALL'}")
        # ── 目标库显式校验（2026-09-13 裁定①：自动兜底，不靠人工判据复核）──
        # 教训：误选 prehandover_staging profile（其 data_config.path 指向
        # data/staging/.../quantstudio.db）→ 拉取成功但未入主库，直至人工判据①复核才暴露。
        # 规则：once 模式的写入目标**必须为主库**；非主库目标需显式 --allow-non-main-target。
        try:
            _cfg = json.loads((cdir / "data_config.json").read_text(encoding="utf-8"))
            _raw = str(_cfg.get("path", "") or "")
            _tgt = Path(_raw)
            _resolved = (_tgt if _tgt.is_absolute() else (ROOT / _tgt)).resolve()
            _main = Path(db_path()).resolve()
            logger.info(f"[CLI] 目标库校验: config_dir={cdir} path={_raw} -> {_resolved}")
            if _resolved != _main and not args.allow_non_main_target:
                logger.error(
                    "[CLI] 目标库非主库，拒绝执行（防同类 profile 误选）：\n"
                    f"       解析目标 = {_resolved}\n"
                    f"       主库     = {_main}\n"
                    f"       如确需写非主库目标，请显式加 --allow-non-main-target")
                # 用 SystemExit 保证非零退出码（入口未 sys.exit(main())，
                # 单纯 return 会让调用方误判成功）
                raise SystemExit(2)
        except FileNotFoundError as _e:
            logger.error(f"[CLI] data_config.json 缺失: {_e}")
            raise SystemExit(2)

        try:
            with CollectorRunLock(timeout=30):  # once 模式给较长等锁时间
                collector = ResidentCollector.from_configs(
                    cdir / "data_config.json",
                    cdir / "sources_config.json",
                    cdir / "collector_tasks.json",
                    cdir / "alignment_rules.json")
                # Runtime manifest: atomic write after real component construction
                if args.runtime_manifest:
                    import os as _os
                    from datetime import datetime as _dt
                    try:
                        from quantstudio._paths import DATA_ROOT as _DATA_ROOT
                        from quantstudio.pipeline.daemon_lifecycle import (
                            collector_run_lock_path as _crlock,
                            daemon_lock_path as _dlock,
                            daemon_status_path as _dstatus,
                        )
                        _imported_data_root = str(_DATA_ROOT.resolve())
                        _collector_lock = str(_crlock().resolve())
                        _daemon_lock = str(_dlock().resolve())
                        _daemon_status = str(_dstatus().resolve())
                    except Exception:
                        _imported_data_root = ""
                        _collector_lock = ""
                        _daemon_lock = ""
                        _daemon_status = ""
                    _manifest = {
                        "format_version": "1.0",
                        "task": args.task,
                        "pid": _os.getpid(),
                        "nonce": args.runtime_nonce,
                        "created_at": _dt.now().isoformat(),
                        "QUANTSTUDIO_DATA_ROOT": _os.environ.get("QUANTSTUDIO_DATA_ROOT", ""),
                        "imported_DATA_ROOT": _imported_data_root,
                        "writer_db_path": str(collector.writer.db_path) if hasattr(collector, 'writer') else "",
                        "batch_audit_db_path": str(collector.batch_audit.db_path) if hasattr(collector, 'batch_audit') else "",
                        "quarantine_db_path": str(collector.quarantine.db_path) if hasattr(collector, 'quarantine') else "",
                        "daemon_log_path": str((_DATA_ROOT / "logs" / "daemon.log").resolve()) if _imported_data_root else "",
                        "collector_lock_path": _collector_lock,
                        "daemon_lock_path": _daemon_lock,
                        "daemon_status_path": _daemon_status,
                        "config_dir": args.config_dir or "",
                        "manifest_path": args.runtime_manifest,
                        "python_executable": sys.executable,
                    }
                    # Pre-write validation: all paths must be under DATA_ROOT
                    _staging_root_str = _os.environ.get("QUANTSTUDIO_DATA_ROOT", "")
                    if _staging_root_str:
                        _sr = Path(_staging_root_str).resolve()
                        for _k in ("writer_db_path", "batch_audit_db_path", "quarantine_db_path",
                                    "daemon_log_path", "collector_lock_path", "daemon_lock_path", "daemon_status_path"):
                            _v = _manifest.get(_k, "")
                            if _v:
                                try:
                                    Path(_v).resolve().relative_to(_sr)
                                except ValueError:
                                    logger.error(f"Runtime manifest BLOCK: {_k}={_v} not under staging root {_sr}")
                                    return 1
                    _tmp = args.runtime_manifest + ".tmp"
                    import json as _json
                    with open(_tmp, 'w', encoding='utf-8') as _f:
                        _json.dump(_manifest, _f, indent=2, ensure_ascii=False)
                    _os.replace(_tmp, args.runtime_manifest)
                    logger.info(f"Runtime manifest written: {args.runtime_manifest}")
                try:
                    result = collector.run_once(
                        task_name=args.task, mode=args.pull_mode,
                        quality_audit=args.quality_audit)
                finally:
                    collector.close()
            # W2-0.8 缺陷 D：CLI 退出码必须反映任务+审计结果，不能总返回 0。
            # task 不存在 / task failed / 启用了 audit 且 audit failed → exit 1。
            if not result["task_found"]:
                logger.error(f"[CLI] task not found: {args.task}")
                sys.exit(1)
            if not result["task_ok"]:
                logger.error(f"[CLI] task failed (see batch_audit ledger)")
                sys.exit(1)
            # D1（节点⑳ ②审）：退出码按**归因细分位**判定（纯函数，含开关优先级表）。
            _code, _reason = resolve_audit_exit(
                task_ok=bool(result.get("task_ok")),
                audit_run=bool(result.get("audit_run")),
                audit_ok=bool(result.get("audit_ok")),
                audit_table_ok=result.get("audit_table_ok"),
                audit_global_ok=result.get("audit_global_ok"),
            )
            if _code != 0:
                logger.error(f"[CLI] quality audit failed (reason={_reason})")
                sys.exit(_code)
            if _reason.startswith(AUDIT_GLOBAL_FAIL_TOKEN):
                logger.warning(
                    "[CLI] %s 全局段审计告警（表级无错）——数据写入成功，按归因口径 exit 0；"
                    "全局段问题请另行跟进（reason=%s）",
                    AUDIT_GLOBAL_FAIL_TOKEN, _reason)
            logger.info("[CLI] once 完成（task 成功；audit 归因=%s）", _reason)
            # D2（节点⑳ ②审）：把本次裁决写回 runtime-manifest（**结构化真源**），
            # 供 GUI 批量 worker 判读（不再靠 grep 人类日志短语）。
            try:
                import json as _json2
                from pathlib import Path as _Path2

                _mf = _Path2(args.runtime_manifest)
                if _mf.exists():
                    _doc = _json2.loads(_mf.read_text(encoding="utf-8"))
                    _doc["verdict"] = {
                        "verdict_version": "1.0",
                        "task_ok": bool(result.get("task_ok")),
                        "audit_run": bool(result.get("audit_run")),
                        "audit_ok": bool(result.get("audit_ok")),
                        "audit_table_ok": result.get("audit_table_ok"),
                        "audit_global_ok": result.get("audit_global_ok"),
                        "exit_code": _code,
                        "audit_reason": _reason,
                        "audit_global_fail": bool(_reason.startswith(AUDIT_GLOBAL_FAIL_TOKEN)),
                    }
                    _mf.write_text(_json2.dumps(_doc, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
            except Exception as _exc:
                logger.warning("[CLI] 回写 manifest verdict 失败（不影响任务结论）: %s", _exc)
        except Exception as e:
            if "collector_run" in str(e).lower() or "timeout" in str(e).lower():
                logger.error(f"[CLI] collector_run.lock 获取失败（daemon 或 GUI 正在采集）: {e}")
                sys.exit(1)
            else:
                raise
    else:
        # forever 模式：v3 走 DaemonLifecycle 轻量调度（不调用旧 run_forever）
        from .daemon_lifecycle import DaemonLifecycle
        # 三轮裁定 §3.3 #3：hold 门兜底（必选）——防绕过 launcher 直跑本模块
        # （`python -m quantstudio.pipeline.daemon`）。时点：取 .daemon.lock **之前**
        # （下方 lifecycle.acquire_instance_lock）。命中 ⇒ 非零退出 + 留痕。
        from .daemon_hold_gate import enforce_hold_or_exit
        enforce_hold_or_exit("quantstudio.pipeline.daemon::main")
        # Review FIX-6：启动日志打印 git commit hash，便于精确验收
        git_commit = _get_git_commit()
        logger.info(f"[CLI] 常驻模式（v3 DaemonLifecycle）max_iter={args.max_iter} "
                    f"token={'provided' if args.instance_token else 'auto-generated'} "
                    f"git_commit={git_commit}")
        lifecycle = DaemonLifecycle(
            config_dir=cdir,
            instance_token=args.instance_token,
            max_iterations=args.max_iter)
        if not lifecycle.acquire_instance_lock():
            # FP-2（2026-10-23 方案 docs/daemon-gui-start-failure-design-20261023.md）：
            # GUI 场景下 StreamHandler 已在 logging 初始化后被移除（FIX-5），
            # 本行致命原因此前只写 daemon.log ⇒ GUI 读到的 bootstrap 为 0B、用户无从诊断。
            # 此处向 stdout（= bootstrap 文件 fd）补写**一行**，不改 FIX-5 防增长初衷；
            # 条件与 FIX-5 移除 handler 的条件完全一致（GUI 场景且非 tty），
            # CLI 手动启动（无 instance_token / isatty）不打屏，避免与 logger 重复。
            if (args.instance_token and sys.platform == "win32"
                    and not sys.stdout.isatty()):
                try:
                    print(f"[bootstrap] 启动失败：另一个 daemon 已在运行"
                          f"（token={str(args.instance_token)[:8]}，"
                          f"状态文件：data/daemon_status.json）",
                          file=sys.stdout, flush=True)
                except Exception:  # 打印失败绝不影响退出语义（fail-soft）
                    pass
            logger.error("[CLI] 另一个 daemon 已在运行，退出")
            sys.exit(1)
        try:
            # Review FIX-4：publish_status 可能因 alive_other/denied 抛 RuntimeError
            lifecycle.publish_status()
            lifecycle.run_forever()
        except RuntimeError as e:
            # publish_status 拒绝启动（alive_other / AccessDenied）
            logger.error(f"[CLI] 启动被拒绝: {e}")
            # 不清 status（不是自己的），仅释放 .daemon.lock
            lifecycle.release_instance_lock()
            sys.exit(1)
        except Exception:
            # 未预期异常：释放 .daemon.lock + 清自己的 status（如已发布）
            logger.exception("[CLI] daemon 异常退出")
            try:
                lifecycle.clear_own_status()
            except Exception:
                pass
            lifecycle.release_instance_lock()
            sys.exit(1)
        finally:
            # 正常退出路径：clear_own_status 已在 run_forever() 末尾调用；
            # 此处作为崩溃兜底（run_forever 抛未捕获异常时仍保证 status 清理）。
            try:
                lifecycle.clear_own_status()
            except Exception:
                pass
            lifecycle.release_instance_lock()


if __name__ == "__main__":
    # 注（笔5 实测）：`python quantstudio/pipeline/daemon.py`（直启文件形态）**结构上不支持**——
    # 本模块使用相对导入（`from .task_resume import …`），无包上下文必然
    # ImportError: attempted relative import with no known parent package。
    # 受支持的入口：`-m quantstudio.pipeline.daemon`、GUI 拉起的子进程、
    # 以及 `python -c "from quantstudio.pipeline.daemon import main; main()"`；
    # 三者均在 main() 首行过版本闸。daemon_status.json 记的 cmdline 在 `-m` 下与直启同形，
    # 不能据此判断启动形态（A 案卷宗已更正）。
    main()
