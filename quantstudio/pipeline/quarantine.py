"""
Quarantine — 校验失败数据隔离区 [E-2]

强制原则（基线 §1.2 第2条）：
- 校验失败数据不得写入 Canonical 层
- 但也不直接丢弃，进隔离区保留原 payload + 失败规则 + 批次ID
- 默认保留 30 天，超期归档（不自动删除，人工 review 后才可删）
- 可修复后重放（重跑对齐+校验+入库）

表结构（Quarantine）：
    quarantine_id (PK) / batch_id / table / source / original_payload(JSON)
    / failed_rules(JSON list) / error_values(JSON) / contract_version / status
    / ingested_at / fixed_at / replayed_at

status 流转：pending_repair → fixed → replayed / dropped(仅人工)
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

logger = logging.getLogger(__name__)


CREATE_QUARANTINE_DDL = """
CREATE TABLE IF NOT EXISTS quarantine (
    quarantine_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id        TEXT    NOT NULL,
    table_name      TEXT    NOT NULL,
    source          TEXT    NOT NULL,
    original_payload TEXT   NOT NULL,    -- JSON 原始行
    failed_rules    TEXT    NOT NULL,    -- JSON list of rule names
    error_values    TEXT,                -- JSON {field: bad_value}
    contract_version TEXT,
    status          TEXT    NOT NULL DEFAULT 'pending_repair',
    ingested_at     TEXT    NOT NULL,
    fixed_at        TEXT,
    replayed_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_quarantine_batch ON quarantine(batch_id);
CREATE INDEX IF NOT EXISTS idx_quarantine_status ON quarantine(status);
"""


class QuarantineFullError(RuntimeError):
    """隔离区顶格背压信号（D2 最小面·2026-10-16 ②审通过）。

    语义：**容器级写不进去**（pending_repair 达 max_rows）⇒ 与「本批无有效行（0 行）」
    必须可区分。原实现 `return 0` 是成功语义 ⇒ 静默丢弃（10-13 实证 9 小时 712 批被丢），
    且会吞掉 D1 的按行隔离登记成果。⇒ 改为抛出本异常，由调用方中止本批并上报。
    注意：本异常**不得**被 `except Exception` 静默吞并后继续返回 0（那会退回原缺陷）。
    """


class QuarantineStatusError(RuntimeError):
    """受控 status 写入错误（code + HTTP 状态）。"""

    def __init__(self, code: str, http_status: int, message: str):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.message = message


class Quarantine:
    """校验失败数据隔离区（SQLite 存储，轻量零依赖）

    使用：
        q = Quarantine("data/quarantine.db")
        q.write(batch_id="batch_20260713_001", table="stock_daily", source="baostock",
                rows=[{...}, {...}], failed_rules=["PricePositive"], error_values={"close": -5.0})
        pending = q.list_pending()
    """

    def __init__(self, db_path: str | Path,
                 max_rows: int = 500_000,
                 retention_days: int = 7,
                 rate_alert_threshold: int = 1000):
        """隔离区。

        防膨胀三机制（2026-07-17 新增，曾因 bug 误隔离 3天攒 949万行/9.9GB）：
            max_rows: 硬上限，总行数超过则拒绝写入 + ERROR 告警（正常 pipeline 不超几千行）
            retention_days: pending_repair 超 N 天自动转 archived（默认7天，原设计30天过松）
            rate_alert_threshold: 单规则单日隔离超 N 行告警（表示有 bug 持续触发）
        """
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_rows = max_rows
        self.retention_days = retention_days
        self.rate_alert_threshold = rate_alert_threshold
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(CREATE_QUARANTINE_DDL)
            conn.commit()

    def write(self, batch_id: str, table: str, source: str,
              rows: List[Dict], failed_rules: List[str],
              error_values: Optional[Dict[str, Any]] = None,
              contract_version: str = "1.0") -> int:
        """写入隔离区（不丢弃）。返回写入条数。

        防膨胀三机制（每次写入顺带执行，无需调用方改动）：
            1. 硬上限：总行数超 max_rows 拒绝写入（防 bug 导致无限膨胀）
            2. 自动归档：pending_repair 超 retention_days 转 archived
            3. 速率告警：单规则单日超 rate_alert_threshold 行打 ERROR
        """
        if not rows:
            return 0
        now = datetime.now().isoformat()
        today = now[:10]  # YYYY-MM-DD
        rules_key = ",".join(sorted(failed_rules))

        with sqlite3.connect(self.db_path) as conn:
            # ---- 防护2：自动归档超期 pending_repair（在写入前清理，腾出配额）----
            self._auto_archive_expired(conn)

            # ---- 防护1：硬上限检查 ----
            # 只统计 pending_repair：archived 是历史归档（永不删），计入会让上限被占满成定时炸弹
            current = conn.execute(
                "SELECT COUNT(*) FROM quarantine WHERE status='pending_repair'").fetchone()[0]
            if current >= self.max_rows:
                # 报告隔离区「实际」规则分布（而非本次被拒批次的 failed_rules 参数），
                # 避免误导成单一规则 bug。full_range 全量拉取时依赖表(valuation/float_share)
                # 批量拒绝属正常量级，不应误判为 bug。
                dist = conn.execute(
                    "SELECT failed_rules, COUNT(*) c FROM quarantine "
                    "WHERE status='pending_repair' GROUP BY failed_rules ORDER BY c DESC"
                ).fetchall()
                dist_str = ", ".join(f"{r[0]}={r[1]}" for r in dist) or "空"
                logger.error(
                    f"[Quarantine] 达到硬上限 {self.max_rows} 行，拒绝写入 "
                    f"(batch={batch_id} table={table} {len(rows)} rows)。"
                    f"当前隔离区规则分布: {dist_str}。"
                    f"若来自全量拉取(full_range)，依赖表(valuation/float_share)批量拒绝属正常；"
                    f"**遇顶格需人工腾退**：运行 archive_expired 或调高 max_rows（当前 {self.max_rows}）。")
                # ── D2 最小面：背压替代静默 return 0（顶格=容器级写不进，登记无门可入）──
                raise QuarantineFullError(
                    f"隔离区顶格（{current} >= {self.max_rows}）：batch={batch_id} table={table} "
                    f"{len(rows)} rows 未入库。需人工腾退（archive_expired 或调高 max_rows）后重跑。"
                    f"规则分布: {dist_str}")

            records = []
            for row in rows:
                # pandas Timestamp 等不可 JSON 序列化的对象转字符串
                payload = {k: (str(v) if hasattr(v, "isoformat") else v) for k, v in row.items()}
                records.append(
                    (batch_id, table, source, json.dumps(payload, ensure_ascii=False, default=str),
                     json.dumps(failed_rules, ensure_ascii=False),
                     json.dumps(error_values or {}, ensure_ascii=False, default=str),
                     contract_version, "pending_repair", now, None, None))
            conn.executemany(
                "INSERT INTO quarantine (batch_id, table_name, source, original_payload, "
                "failed_rules, error_values, contract_version, status, ingested_at, fixed_at, replayed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                records)
            conn.commit()

            # ---- 防护3：速率告警（单规则单日隔离数）----
            today_count = conn.execute(
                "SELECT COUNT(*) FROM quarantine WHERE failed_rules=? AND ingested_at LIKE ?",
                (json.dumps(failed_rules, ensure_ascii=False), today + "%")).fetchone()[0]
            if today_count >= self.rate_alert_threshold:
                logger.warning(
                    f"[Quarantine] 速率提示：规则 {failed_rules} 今日已隔离 {today_count} 行 "
                    f"(阈值 {self.rate_alert_threshold})。若为全量拉取依赖表批量拒绝属正常；"
                    f"否则请检查该规则或 source_priority。")

        logger.warning(f"[Quarantine] batch={batch_id} table={table} "
                       f"{len(records)} rows quarantined (rules={failed_rules})")
        return len(records)

    def _auto_archive_expired(self, conn):
        """防护2：自动归档超期 pending_repair（转 archived，不删除）"""
        cutoff = (datetime.now() - timedelta(days=self.retention_days)).isoformat()
        cur = conn.execute(
            "UPDATE quarantine SET status='archived' "
            "WHERE status='pending_repair' AND ingested_at < ?", (cutoff,))
        n = cur.rowcount
        if n > 0:
            logger.info(f"[Quarantine] 自动归档 {n} 行超期 pending_repair (>{self.retention_days}d)")

    def list_pending(self, table: Optional[str] = None) -> pd.DataFrame:
        """列出待修复的隔离数据"""
        q = "SELECT * FROM quarantine WHERE status='pending_repair'"
        params = []
        if table:
            q += " AND table_name=?"
            params.append(table)
        q += " ORDER BY ingested_at DESC"
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return pd.read_sql_query(q, conn, params=params)

    def mark_fixed(self, quarantine_ids: List[int]):
        """标记已修复（待重放）"""
        now = datetime.now().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                "UPDATE quarantine SET status='fixed', fixed_at=? WHERE quarantine_id=?",
                [(now, qid) for qid in quarantine_ids])
            conn.commit()

    def mark_replayed(self, quarantine_ids: List[int]):
        """标记已重放成功"""
        now = datetime.now().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                "UPDATE quarantine SET status='replayed', replayed_at=? WHERE quarantine_id=?",
                [(now, qid) for qid in quarantine_ids])
            conn.commit()

    # ------------------------------------------------------------------
    # M1 第二批：受控 status 写入（转换表 + 单事务 + 备份/回滚支撑）
    # ------------------------------------------------------------------
    # OI-14 用户裁定（「1、选他线（宽）。2、路线 A。」）放宽两条边：
    # pending_repair→replayed 与 fixed→archived 纳入受控写入口；
    # 风险说明：跳过回放直接归档（fixed→archived / pending_repair→replayed）需在调用/审计侧留痕。
    # archived 与 replayed 均为终态。既有 mark_fixed()/mark_replayed() 保留原行为，不走本表。
    STATUS_TRANSITIONS = {
        "pending_repair": frozenset({"fixed", "replayed", "archived"}),
        "fixed": frozenset({"replayed", "archived"}),
        "replayed": frozenset(),
        "archived": frozenset(),
    }
    ALLOWED_TARGET_STATUS = frozenset({"fixed", "replayed", "archived"})

    def rows_for_status(self, quarantine_ids: List[int]) -> List[Dict]:
        ids = [int(x) for x in quarantine_ids]
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT quarantine_id, status, fixed_at, replayed_at FROM quarantine "
                f"WHERE quarantine_id IN ({placeholders})", ids).fetchall()
        return [dict(r) for r in rows]

    def set_status(self, quarantine_ids: List[int], status: str, *,
                   expect_preimage: List[Dict] | None = None) -> Dict:
        """受控状态转换；非法状态 422、缺失 404、非法转换 409；单事务。

        老师第 32 轮（Q2.2）：`BEGIN IMMEDIATE` **只覆盖数据库事务**。
        为保证备份确实对应被更新的版本，调用方把已保存的前像经
        ``expect_preimage`` 传入，本方法在**事务内重读**逐条比对三字段
        （status/fixed_at/replayed_at）；不一致 ⇒ ``PREIMAGE_MISMATCH`` 409，
        备份与失败审计由调用方保留。
        """
        status = str(status)
        if status not in self.ALLOWED_TARGET_STATUS:
            raise QuarantineStatusError("VALIDATION", 422, f"非法状态：{status}")
        ids = [int(x) for x in quarantine_ids]
        if not ids:
            raise QuarantineStatusError("VALIDATION", 422, "ids 不能为空")
        pre_by_id: dict[int, Dict] = {}
        if expect_preimage is not None:
            for rec in expect_preimage:
                if not isinstance(rec, dict) or "quarantine_id" not in rec:
                    raise QuarantineStatusError(
                        "VALIDATION", 422, "前像记录结构不完整")
                pre_by_id[int(rec["quarantine_id"])] = rec
        placeholders = ",".join("?" * len(ids))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    f"SELECT quarantine_id, status, fixed_at, replayed_at "
                    f"FROM quarantine WHERE quarantine_id IN ({placeholders})",
                    ids).fetchall()
                found = {int(r[0]): str(r[1]) for r in rows}
                current = {int(r[0]): {"status": r[1], "fixed_at": r[2],
                                       "replayed_at": r[3]} for r in rows}
                missing = [i for i in ids if i not in found]
                if missing:
                    raise QuarantineStatusError("NOT_FOUND", 404,
                                                f"记录不存在：{missing[:10]}")
                # 前像比对（事务内，与更新同一 BEGIN IMMEDIATE）
                if pre_by_id:
                    drift = []
                    for qid in ids:
                        exp = pre_by_id.get(qid)
                        if exp is None:
                            continue
                        cur = current[qid]
                        for field in ("status", "fixed_at", "replayed_at"):
                            if exp.get(field) != cur[field]:
                                drift.append((qid, field))
                                break
                    if drift:
                        raise QuarantineStatusError(
                            "PREIMAGE_MISMATCH", 409,
                            f"前像已变化，拒绝覆盖：{drift[:10]}")
                invalid = [(i, found[i]) for i in ids
                           if status not in self.STATUS_TRANSITIONS.get(found[i], frozenset())]
                if invalid:
                    raise QuarantineStatusError(
                        "QUARANTINE_TRANSITION_INVALID", 409,
                        f"不允许的转换：{invalid[:10]}")
                now = datetime.now().isoformat()
                for qid in ids:
                    if status == "fixed":
                        conn.execute("UPDATE quarantine SET status=?, fixed_at=? "
                                     "WHERE quarantine_id=?", (status, now, qid))
                    elif status == "replayed":
                        conn.execute("UPDATE quarantine SET status=?, replayed_at=? "
                                     "WHERE quarantine_id=?", (status, now, qid))
                    else:
                        conn.execute("UPDATE quarantine SET status=? "
                                     "WHERE quarantine_id=?", (status, qid))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {"updated": len(ids),
                "transitions": [{"quarantine_id": i, "from": found[i], "to": status}
                                for i in ids]}

    def restore_status(self, records: List[Dict]) -> int:
        """按已验证备份原样恢复（仅 rollback 使用，不做转换校验）。

        老师第 32 轮（Q2.3）：
        - 允许恢复正常迁移表不允许的旧状态（回滚本就该这样）
        - **整批先校验**：记录结构、ID 唯一性、对应行存在
        - 原样保留 NULL，不擅自填充
        - 坏记录或缺失行 ⇒ **整批拒绝**，库中数据无变化
        """
        if not records:
            return 0
        # ① 结构 + ID 唯一性校验（在任何 SQL 之前）
        seen: set[int] = set()
        for rec in records:
            if not isinstance(rec, dict) or "quarantine_id" not in rec:
                raise QuarantineStatusError("VALIDATION", 422,
                                            "备份记录结构不完整")
            try:
                qid = int(rec["quarantine_id"])
            except (TypeError, ValueError):
                raise QuarantineStatusError(
                    "VALIDATION", 422,
                    f"备份记录 quarantine_id 非法：{rec.get('quarantine_id')!r}")
            if qid in seen:
                raise QuarantineStatusError(
                    "VALIDATION", 422, f"备份记录 quarantine_id 重复：{qid}")
            seen.add(qid)

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                # ② 对应行存在性校验（同一事务内）
                placeholders = ",".join("?" * len(seen))
                rows = conn.execute(
                    f"SELECT quarantine_id FROM quarantine "
                    f"WHERE quarantine_id IN ({placeholders})",
                    sorted(seen)).fetchall()
                existing = {int(r[0]) for r in rows}
                missing = sorted(seen - existing)
                if missing:
                    raise QuarantineStatusError(
                        "NOT_FOUND", 404, f"备份记录对应行不存在：{missing[:10]}")
                # ③ 原样恢复（保留 NULL）
                for rec in records:
                    conn.execute(
                        "UPDATE quarantine SET status=?, fixed_at=?, replayed_at=? "
                        "WHERE quarantine_id=?",
                        (rec.get("status"), rec.get("fixed_at"), rec.get("replayed_at"),
                         int(rec["quarantine_id"])))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return len(records)

    def archive_expired(self, retention_days: int = 30) -> int:
        """归档超期未修复的数据（status → archived，不删除）"""
        cutoff = (datetime.now() - timedelta(days=retention_days)).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE quarantine SET status='archived' "
                "WHERE status='pending_repair' AND ingested_at < ?", (cutoff,))
            conn.commit()
            n = cur.rowcount
        if n:
            logger.info(f"[Quarantine] archived {n} expired rows (>{retention_days}d)")
        return n

    def stats(self) -> Dict[str, int]:
        """统计各状态数量"""
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "SELECT status, COUNT(*) FROM quarantine GROUP BY status")
            return dict(cur.fetchall())
