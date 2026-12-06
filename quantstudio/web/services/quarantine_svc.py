"""隔离区只读服务（批次 3；契约对齐 §5.8）。

- 只读：`file:...?mode=ro` + `PRAGMA query_only=ON`；缺库不创建、不回退读写；
- 统计字段：`{total, by_reason, by_table, oldest_ts}`；
- 记录字段：quarantine 全列 + 展开后的 original_payload 键（保留原串 `original_payload`）。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from ..core.errors import DB_BUSY, QUARANTINE_NOT_FOUND
from ..core.db import WebDbError

# §5.4 忙态契约：SQLite 锁冲突属于可预期忙态，映射为 409 DB_BUSY
_BUSY_MARKERS = ("database is locked", "database table is locked",
                 "database schema is locked", "sqlite_busy")

# §5.8：status 合法值（quarantine.py 流转 + 实值）
LEGAL_STATUSES = ("pending_repair", "fixed", "replayed", "dropped", "archived")

_COLUMNS = ("quarantine_id", "batch_id", "table_name", "source", "original_payload",
            "failed_rules", "error_values", "status", "ingested_at", "fixed_at",
            "replayed_at")


def _connect(path: str | Path):
    p = Path(path)
    if not p.exists():
        raise WebDbError(QUARANTINE_NOT_FOUND, 404, "隔离区数据库不存在", {"path": str(p)})
    uri = "file:" + quote(p.as_posix(), safe="/:")
    conn = sqlite3.connect(f"{uri}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    return conn


def _raise_if_busy(exc: sqlite3.OperationalError, path: str | Path) -> None:
    """SQLite 锁冲突 → 409 DB_BUSY；其它 OperationalError 原样抛出。"""
    text = str(exc).lower()
    if any(marker in text for marker in _BUSY_MARKERS):
        raise WebDbError(DB_BUSY, 409, "隔离区数据库正被占用（采集/写入中）",
                         {"path": str(Path(path))})


def stats(path: str | Path) -> dict:
    try:
        with closing(_connect(path)) as conn:
            total = conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
            by_status = conn.execute(
                "SELECT status, COUNT(*) FROM quarantine GROUP BY status").fetchall()
            by_table = conn.execute(
                "SELECT table_name, COUNT(*) FROM quarantine GROUP BY table_name").fetchall()
            by_reason = conn.execute(
                "SELECT failed_rules, COUNT(*) FROM quarantine GROUP BY failed_rules").fetchall()
            oldest = conn.execute("SELECT MIN(ingested_at) FROM quarantine").fetchone()[0]
    except sqlite3.OperationalError as exc:
        _raise_if_busy(exc, path)
        raise
    return {
        "total": int(total),
        "by_status": {str(k): int(v) for k, v in by_status},
        "by_table": {str(k): int(v) for k, v in by_table},
        "by_reason": {str(k): int(v) for k, v in by_reason},
        "oldest_ts": oldest,
    }


def _decode(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001 - 保留原串
        return raw


def records(path: str | Path, *, table: str | None = None, reason: str | None = None,
            status: str | None = None, limit: int = 200) -> list[dict]:
    sql = f"SELECT {', '.join(_COLUMNS)} FROM quarantine WHERE 1=1"
    params: list = []
    if table:
        sql += " AND table_name = ?"
        params.append(table)
    if reason:
        sql += " AND failed_rules LIKE ?"
        params.append(f"%{reason}%")
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY quarantine_id DESC LIMIT ?"
    params.append(int(limit))
    try:
        with closing(_connect(path)) as conn:
            rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as exc:
        _raise_if_busy(exc, path)
        raise

    out = []
    for values in rows:
        rec = dict(zip(_COLUMNS, values))
        payload = _decode(rec.get("original_payload"))
        rec["failed_rules"] = _decode(rec.get("failed_rules"))
        rec["error_values"] = _decode(rec.get("error_values"))
        if isinstance(payload, dict):
            for key, val in payload.items():
                rec.setdefault(key, val)      # 展开 payload 字段（不覆盖列值）
        out.append(rec)
    return out
