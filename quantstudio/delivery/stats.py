# -*- coding: utf-8 -*-
"""逐表统计与状态判定（FR-006 / FR-018；plan §5、data-model §2.4–2.6）。

**表集边界（②审 Q2 裁定）**：主集 = `questdb_table_map` 的 64 张表 ∩ 主库 introspection
**实际存在**的表。`source_watermark` 行只作状态的数据来源，不参与集合边界——否则
`MISSING`（有数据无水位）在定义上就不可能被报告，而它正是"增量退化为全历史重拉"的预告。

导出侧与复验侧 MUST 共用本模块（同一实现，避免口径分叉）。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from .constants import (
    CALENDAR_TABLES,
    BASIS_SOURCE_ALIGNER,
    BASIS_SOURCE_MAP,
    BASIS_SOURCE_NONE,
    TABLE_SET_RULE,
    TableState,
    UNKNOWN_BASIS,
)

Query = Callable[[str], List[Tuple]]


# ── 配置真源 ────────────────────────────────────────────────────────────────
def load_table_map(path: Path) -> Dict[str, Dict]:
    """读 `questdb_table_map.json` 的 tables 段（逐表 `watermark_basis` 是真相源）。"""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    tables = doc.get("tables") if isinstance(doc, dict) else None
    if not isinstance(tables, dict):
        raise ValueError(f"{path} 缺 tables 段或结构不符")
    return tables


def load_alignment_time_keys(path: Path) -> Dict[str, str]:
    """读 `alignment_rules.json` 的 `schemas[*].time_key`（与运行时 `_get_safe_watermark` 同源）。

    map 未覆盖的水位体系表（如 `etf_daily` / `stock_daily`）靠这里取基准列。
    """
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    schemas = doc.get("schemas") if isinstance(doc, dict) else None
    if not isinstance(schemas, dict):
        return {}
    out: Dict[str, str] = {}
    for table, spec in schemas.items():
        if isinstance(spec, dict):
            key = spec.get("time_key")
            if isinstance(key, str) and key.strip():
                out[str(table)] = key.strip()
    return out


def resolve_basis(table: str, table_map: Dict[str, Dict], time_keys: Dict[str, str]):
    """返回 `(date_basis_col, basis_source)`；两处均无 ⇒ `("unknown", "none")`（不猜）。"""
    spec = table_map.get(table) or {}
    basis = spec.get("watermark_basis")
    if isinstance(basis, str) and basis.strip():
        return basis.strip(), BASIS_SOURCE_MAP
    key = time_keys.get(table)
    if isinstance(key, str) and key.strip():
        return key.strip(), BASIS_SOURCE_ALIGNER
    return UNKNOWN_BASIS, BASIS_SOURCE_NONE


def in_watermark_system(table: str, table_map: Dict[str, Dict], watermark_tables,
                        passthrough_tables=None) -> bool:
    """是否属水位体系（FR-006 v5）：有水位行 **或** map 的 dataset_kind != passthrough。

    例外（2026-11-02 用户批准）：`NO_WATERMARK_TABLES` 里的表即便有水位行也判"不在体系"——
    etf_basic 这类基础资料快照没有"水位"语义，硬判四态只会产出 UNKNOWN-BASIS 噪声。
    """
    from .constants import NO_WATERMARK_TABLES

    if table in NO_WATERMARK_TABLES:
        return False
    # passthrough 任务（collector_tasks.json 的 task.passthrough=true）按 FR-006 v5
    # 属"无水位体系"：全量覆盖、不推进水位 ⇒ 不判四态。**判据取 task 标记，不依赖 map 覆盖**
    # （这些表 out_of_map，map 侧 dataset_kind 恒缺 ⇒ 旧实现会回落成"属水位体系"，
    #  造出永不更新的假 BEHIND；2026-11-02 总调度 V3 裁决）。
    if passthrough_tables and table in set(passthrough_tables):
        return False
    if table in set(watermark_tables):
        return True
    spec = table_map.get(table) or {}
    kind = spec.get("dataset_kind")
    if kind is None:
        # map 未标 dataset_kind ⇒ 保守视为属水位体系（避免把未知当 passthrough 而漏报 MISSING）
        return True
    return str(kind) != "passthrough"


def existing_tables(query: Query) -> List[str]:
    """主库 introspection：实际存在的表名（只读）。"""
    rows = query("SELECT table_name FROM duckdb_tables()")
    return sorted({str(r[0]) for r in rows})


def select_table_set(
    table_map: Dict[str, Dict], present: Iterable[str], watermark_tables: Iterable[str] = ()
) -> List[str]:
    """受统计表集（FR-006 v5）= (应推进水位表 ∪ map 覆盖表) ∩ 库内实际存在。

    顺序稳定：先按 map 声明序，再追加水位体系表（按字母序），保证两次导出可比。
    """
    present_set = {str(x) for x in present}
    names = [name for name in table_map if name in present_set]
    for name in sorted({str(x) for x in watermark_tables}):
        if name in present_set and name not in names:
            names.append(name)
    return names


# ── 水位行 ──────────────────────────────────────────────────────────────────
def load_watermark_rows(rows: Iterable[Tuple]) -> Dict[Tuple[str, str, str], str]:
    """把 `source_watermark` 行转成 {(source, table_name, freq): 'YYYY-MM-DD'}。

    库内 `last_date` 为 epoch 毫秒（见 spec「关键约束依据」表）。
    """
    out: Dict[Tuple[str, str, str], str] = {}
    for source, table_name, freq, last_date in rows:
        key = (str(source), str(table_name), str(freq))
        out[key] = to_date_str(last_date)
    return out


def to_date_str(value) -> Optional[str]:
    """epoch 毫秒 / datetime / date / 字符串 → 'YYYY-MM-DD'（本地时区）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value) / 1000.0).date().isoformat()
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return datetime.fromtimestamp(int(text) / 1000.0).date().isoformat()
    for sep in ("T", " "):
        if sep in text:
            text = text.split(sep)[0]
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except Exception:
        return None


def _neg_date(value: Optional[str]) -> str:
    """把日期串转成可用于"取较新者"的排序键（越大越新 ⇒ 排序取负序）。"""
    if not value:
        return "9999-12-31"
    return "".join(chr(0x10FFFF - ord(c)) for c in value)


def _days_between(later: Optional[str], earlier: Optional[str]) -> Optional[int]:
    if not later or not earlier:
        return None
    try:
        return (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    except Exception:
        return None


# ── 状态判定（顺序即优先级，data-model §2.6）────────────────────────────────
def judge_state(
    *,
    row_count: Optional[int],
    max_date: Optional[str],
    watermark_date: Optional[str],
    basis: str,
    has_task_config: bool = True,
    in_system: bool = True,
) -> str:
    """返回 TableState 常量之一。

    优先级：NO-WATERMARK-SYSTEM → EMPTY → MISSING → UNKNOWN-BASIS → UNKNOWN-SOURCE → 四态。
    """
    if not in_system:
        return TableState.NO_WATERMARK_SYSTEM
    if row_count is None or row_count < 0:
        return TableState.UNKNOWN_BASIS if basis == UNKNOWN_BASIS else TableState.MISSING
    if row_count == 0 and watermark_date is None:
        return TableState.EMPTY
    if row_count > 0 and watermark_date is None:
        return TableState.MISSING
    if basis == UNKNOWN_BASIS:
        return TableState.UNKNOWN_BASIS
    if not has_task_config:
        return TableState.UNKNOWN_SOURCE
    delta = _days_between(max_date, watermark_date)
    if delta is None:
        return TableState.MISSING
    if delta == 0:
        return TableState.OK
    return TableState.BEHIND if delta > 0 else TableState.AHEAD


# ── 统计 ────────────────────────────────────────────────────────────────────
def collect_table_stats(
    query: Query,
    table_map: Dict[str, Dict],
    table_names: List[str],
    watermark_rows: Dict[Tuple[str, str, str], str],
    *,
    time_keys: Optional[Dict[str, str]] = None,
    watermark_tables: Iterable[str] = (),
    passthrough_tables: Optional[Iterable[str]] = None,
    known_tasks: Optional[Iterable[str]] = None,
    row_count_estimate: bool = False,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> List[Dict]:
    """逐表统计（只读）。`query(sql)` 由调用方注入（导出侧=副本，复验侧=新库）。

    FR-006 v5：受统计表含两类——map 覆盖表（多 passthrough）与水位体系表（map 外）；
    后者基准列取 `alignment_rules.time_key`。passthrough 表标 `NO-WATERMARK-SYSTEM` 且**不输出**水位/max_date。
    """
    task_names = set(known_tasks) if known_tasks is not None else None
    wm_tables = set(watermark_tables)
    keys = dict(time_keys or {})
    total = len(table_names)
    out: List[Dict] = []

    for idx, name in enumerate(table_names, start=1):
        spec = table_map.get(name, {}) or {}
        source = str(spec.get("source") or "questdb")
        freq = str(spec.get("freq") or "unknown")
        target = str(spec.get("target_table") or name)
        task = spec.get("task_name")

        in_system = in_watermark_system(name, table_map, wm_tables,
                                        passthrough_tables=passthrough_tables)

        if row_count_estimate:
            rows = query(
                "SELECT estimated_size FROM duckdb_tables() WHERE table_name = "
                + _sql_literal(name)
            )
            row_count = int(rows[0][0]) if rows and rows[0][0] is not None else None
            method = "estimate"
        else:
            rows = query(f'SELECT count(*) FROM "{name}"')
            row_count = int(rows[0][0]) if rows else None
            method = "exact"

        basis, basis_source = resolve_basis(name, table_map, keys)
        max_date: Optional[str] = None
        if in_system and basis != UNKNOWN_BASIS:
            rows = query(f'SELECT max("{basis}") FROM "{name}"')
            max_date = to_date_str(rows[0][0]) if rows else None

        watermark_date: Optional[str] = None
        if in_system:
            watermark_date = watermark_rows.get((source, target, freq))
            if watermark_date is None:
                # map 未覆盖的表没有 freq/source 真源；同一表可能存在多 source 行
                # （实测：etf_minutes / stock_minutes / stock_namechange 各 2 行）
                # 选取顺序：同 freq 优先 → source 优先级 mcp > akshare > questdb → 日期较新者
                priority = {"mcp": 0, "akshare": 1, "questdb": 2}
                best = None  # (rank_freq, rank_src, neg_date, value, src, frq)
                for (src, tbl, frq), value in watermark_rows.items():
                    if tbl != target:
                        continue
                    rank = (0 if frq == freq else 1, priority.get(src, 9), _neg_date(value))
                    if best is None or rank < best[0]:
                        best = (rank, value, src, frq)
                if best is not None:
                    watermark_date, source, freq = best[1], best[2], best[3]

        has_task = True
        if task_names is not None and task is not None:
            has_task = str(task) in task_names

        state = judge_state(
            row_count=row_count,
            max_date=max_date,
            watermark_date=watermark_date,
            basis=basis,
            has_task_config=has_task,
            in_system=in_system,
        )
        if name in CALENDAR_TABLES:
            # 日历表数据含未来日期（排期到年底）：水位"落后"属正常语义，不进四态
            state = TableState.CALENDAR_NOT_APPLICABLE
        out.append(
            {
                "table": name,
                "source": source,
                "freq": freq,
                "date_basis_col": basis,
                "basis_source": basis_source,
                "row_count": row_count,
                "row_count_method": method,
                "max_date": max_date,
                "watermark_last_date": watermark_date,
                "state": state,
            }
        )
        if progress:
            progress(idx, total, f"stats:{idx}/{total}")

    return out


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def summarize(stats: List[Dict], *, out_of_map: Optional[Iterable[str]] = None) -> Dict:
    """聚合 `table_set` 段（count/empty_count/unknown_basis/out_of_map）。"""
    states: Dict[str, int] = {}
    for row in stats:
        states[row["state"]] = states.get(row["state"], 0) + 1
    return {
        "rule": TABLE_SET_RULE,
        "count": len(stats),
        "empty_count": states.get(TableState.EMPTY, 0),
        "unknown_basis": [r["table"] for r in stats if r["date_basis_col"] == UNKNOWN_BASIS],
        "out_of_map": sorted(str(x) for x in (out_of_map or [])),
        "state_counts": states,
    }


# 「有害态」= 真的会让增量跑错的态；BEHIND / UNKNOWN-BASIS 不在此列。
# 依据（用户裁定 2026-11-01）：MISSING 表示有数据无水位（增量会退化为全历史重拉）⇒ 有害；
# AHEAD 表示水位领先数据（可能重复/错位）⇒ 有害；BEHIND 只是"落后待补拉"，属正常；
# UNKNOWN-BASIS 是配置债（缺基准列声明），既不判四态、也不该让所有客户永远看到 False。
HARMFUL_STATES = frozenset({TableState.MISSING, TableState.AHEAD})


def defect_tables(stats: List[Dict]) -> List[str]:
    """有害表清单（MISSING/AHEAD）——决定 `can_incremental`。"""
    return [r["table"] for r in stats if r["state"] in HARMFUL_STATES]


def attention_tables(stats: List[Dict]) -> List[Dict]:
    """需关注清单（BEHIND / UNKNOWN-BASIS / MISSING / AHEAD）——只展示，不参与可增量判定。

    日历表（CALENDAR-NOT-APPLICABLE）**不在此列**：它的"落后"是语义本身，挂进来只会稀释信号。
    """
    picked = [r for r in stats if r["state"] in (TableState.BEHIND, TableState.UNKNOWN_BASIS,
                                                 TableState.MISSING, TableState.AHEAD)]
    return sorted(picked, key=lambda r: str(r.get("table") or ""))


def can_incremental(stats: List[Dict]) -> bool:
    """仅由有害态驱动：AHEAD / MISSING 存在 ⇒ False；BEHIND 与 UNKNOWN-BASIS 不参与。"""
    return not defect_tables(stats)


def reason_not_incremental(stats: List[Dict]) -> str:
    """不可增量的原因（人读）：只列有害态，避免把配置债混进结论。"""
    bad = defect_tables(stats)
    if not bad:
        return ""
    ahead = [r["table"] for r in stats if r["state"] == TableState.AHEAD]
    missing = [r["table"] for r in stats if r["state"] == TableState.MISSING]
    parts = []
    if ahead:
        parts.append(f"AHEAD {len(ahead)} 张（水位领先数据，可能重复/错位）：{ahead[:5]}")
    if missing:
        parts.append(f"MISSING {len(missing)} 张（有数据无水位，增量会退化为全历史重拉）：{missing[:5]}")
    return "；".join(parts)


# SPEC-T3-OBS-001 — 只读诊断。旧交付统计和导出/复验口径原样保留。
_SYNC_UNKNOWN = "UNKNOWN"
_SYNC_NA = "NOT_APPLICABLE"
_SYNC_FIELDS = ("profile", "source", "table", "freq", "generation", "cutover_id", "tz")


def _sync_key(row):
    """Do not borrow identities from another source, generation or task."""
    return tuple(row.get(k) for k in _SYNC_FIELDS)


def _sync_scope(tasks, policy):
    """Reverse check each supplied watermark once, including non-active identities."""
    from collections import defaultdict

    exact, legacy = defaultdict(list), set()
    grouped = defaultdict(list)
    aliases = policy.get("aliases", {})
    for task in tasks:
        key = _sync_key(task)
        exact[key].append(task)
        legacy.add(key[:4])
        table = task["table"]
        grouped[aliases.get(table, table)].append(task)

    inventory = policy.get("inventory") or {}
    rows = inventory.get("rows") or ()
    counts = {}
    for row in rows:
        key = _sync_key(row)
        counts[key] = counts.get(key, 0) + 1
    dispositions = []
    for row in rows:
        key = _sync_key(row)
        matches = exact.get(key, ())
        if not all(key[:4]) or key[-1] != "Asia/Shanghai":
            status = "UNRESOLVED"
        elif counts[key] != 1:
            status = "CONFLICT"
        elif not matches:
            status = "ORPHAN"
            if key[:4] in legacy:
                status = (
                    "OLD_GENERATION"
                    if key[4] is not None
                    and any(k[:4] == key[:4] and k[4] is not None and k[4] != key[4] for k in exact)
                    else "UNRESOLVED"
                )
        elif not any(t.get("enabled", True) for t in matches):
            status = "DISABLED_ONLY"
        elif all(_sync_exempt(t, policy["tables"].get(t["table"], {})) for t in matches):
            status = "EXEMPT"
        else:
            status = "MATCHED"
        dispositions.append({"key": key, "status": status})
    total = inventory.get("total", len(rows) if "rows" in inventory else None)
    universe = set(policy.get("cloud_tables", ()))
    by_source = []
    for source in sorted(universe | grouped.keys()):
        group = grouped[source]
        enabled = [t for t in group if t.get("enabled", True)]
        state = "ENABLED" if enabled else "DISABLED_ONLY" if group else "NO_DIRECT_TASK"
        by_source.append(
            {
                "source_table": source,
                "state": state,
                "listed": source in universe if universe else None,
                "targets": sorted({t["table"] for t in group}),
                "tasks": [t["name"] for t in group],
                "temporary_full": [t["name"] for t in group if t.get("mode") == "full_range"],
            }
        )
    return {
        "by_source": by_source,
        "watermarks": dispositions,
        "inventory_total": total,
        "inventory_status": "ENUMERATED" if total == len(rows) and "rows" in inventory else "UNRESOLVED",
    }


def _sync_exempt(task, rule):
    return (
        task.get("passthrough") is True
        or task.get("dataset_kind") == "snapshot"
        or rule.get("watermark_applicable") is False
    )


def _sync_time(value, zone, unit=None):
    """Retain date vs instant precision. Never infer the host timezone or epoch unit."""
    from datetime import timedelta

    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        if len(value) == 10:
            return date.fromisoformat(value)
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if type(value) is int and unit in ("s", "ms", "us"):
        value = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(
            microseconds=value * {"s": 1000000, "ms": 1000, "us": 1}[unit]
        )
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("an observation requires a timezone")
    return value.astimezone(zone)


def _sync_upper(raw, session, is_minute, rule):
    if not is_minute:
        return raw, _SYNC_NA
    if raw is None:
        return None, _SYNC_UNKNOWN

    def inside(t):
        if not isinstance(t, datetime):
            return False
        hm = t.hour * 60 + t.minute
        return (571 <= hm <= 690 or 781 <= hm <= 900) and not (t.second or t.microsecond)

    outside = "OUTSIDE_SESSION_REVIEW" if not inside(raw) else "IN_SESSION"
    if rule.get("regular_session_verified") is not True or not isinstance(raw, datetime):
        return None, outside
    if session is None and inside(raw):
        session = raw
    if session is not None and (
        not inside(session)
        or session.date() != raw.date()
        or session > raw
        or (inside(raw) and session != raw)
    ):
        return None, "INCONSISTENT_SESSION"
    return session, outside


def _sync_freshness(upper, rule, calendar, now):
    """The publication map is explicit: day -> approved due instant (includes lag)."""
    if rule.get("daily_expected") is False:
        return None, _SYNC_NA, None
    unknown = (None, _SYNC_UNKNOWN, None)
    if (
        not isinstance(calendar, dict)
        or calendar.get("trusted") is not True
        or calendar.get("exchange") != "SSE"
        or not calendar.get("version")
        or not rule.get("publication_version")
        or not rule.get("publication")
    ):
        return unknown
    try:
        start = date.fromisoformat(calendar["start"])
        end = date.fromisoformat(calendar["end"])
        days = [date.fromisoformat(x) for x in calendar["open_days"]]
        if not (
            start <= now.date() <= end
            and days
            and days == sorted(set(days))
            and start <= days[0] <= days[-1] <= end
        ):
            return unknown
        pairs = [
            (d, _sync_time(rule["publication"][d.isoformat()], now.tzinfo))
            for d in days
            if d <= now.date()
        ]
        if any(not isinstance(t, datetime) or t.date() < d for d, t in pairs):
            return unknown
        if any(a[1] > b[1] for a, b in zip(pairs, pairs[1:])):
            return unknown
        due = max((d for d, t in pairs if t <= now), default=None)
        if due is None:
            return unknown
        local = upper.date() if isinstance(upper, datetime) else upper
        if local is None or local not in days or local > due:
            return due.isoformat(), _SYNC_UNKNOWN, None
        delta = sum(local < d <= due for d in days)
        return due.isoformat(), ("LATE" if delta else "CURRENT"), delta
    except (ValueError, KeyError, TypeError, OverflowError):
        return unknown


def _sync_coverage(facts, rule, empty_status, calendar):
    """Only compare keys that belong to the same independently attested scope."""
    if facts.get("unresolved_ranges") or facts.get("revision_pending"):
        return "GAP" if facts.get("unresolved_ranges") else _SYNC_UNKNOWN, None
    if empty_status in ("EMPTY_UNVERIFIED", "FAILED"):
        return _SYNC_UNKNOWN, None
    if rule.get("coverage_applicable") is False:
        return _SYNC_NA, None
    if (
        facts.get("keys_verified") is not True
        or facts.get("truncated") is not False
        or not facts.get("scope_id")
        or facts.get("expected_scope_id") != facts["scope_id"]
    ):
        return _SYNC_UNKNOWN, None
    if rule.get("requires_universe") and not (
        isinstance(calendar, dict)
        and calendar.get("trusted") is True
        and calendar.get("exchange") == "SSE"
        and calendar.get("version")
        and facts.get("eligibility_verified") is True
        and facts.get("suspensions_verified") is True
    ):
        return _SYNC_UNKNOWN, None
    try:
        expected, observed = facts["expected_keys"], facts["actual_keys"]
        if empty_status == "VERIFIED_EMPTY":
            if facts.get("window_proven_empty") is True and expected == [] and observed == []:
                return "COMPLETE", 0
            return _SYNC_UNKNOWN, None
        if not isinstance(expected, (list, tuple)) or not isinstance(observed, (list, tuple)):
            return _SYNC_UNKNOWN, None
        if not expected or any(
            not isinstance(k, (tuple, list)) or not k or None in k
            for group in (expected, observed)
            for k in group
        ):
            return _SYNC_UNKNOWN, None
        wanted, got = set(map(tuple, expected)), set(map(tuple, observed))
        if len(wanted) != len(expected):
            return _SYNC_UNKNOWN, None
        missing = len(wanted - got)
        return ("GAP" if wanted != got or len(got) != len(observed) else "COMPLETE"), missing
    except (KeyError, TypeError):
        return _SYNC_UNKNOWN, None


def _sync_empty(f):
    if f.get("result") == "failed":
        return "FAILED"
    if f.get("result") != "empty":
        return _SYNC_NA
    if (
        f.get("transport_ok") is True
        and f.get("independent_empty") is True
        and f.get("scope_id")
        and f.get("expected_scope_id") == f["scope_id"]
        and f.get("truncated") is False
    ):
        return "VERIFIED_EMPTY"
    return "EMPTY_UNVERIFIED"


def _sync_record(task):
    return dict(
        task=task["name"],
        key=_sync_key(task),
        business_basis=_SYNC_UNKNOWN,
        identity=None,
        observed_at=None,
        evidence_age_s=None,
        evidence_state=_SYNC_UNKNOWN,
        db_max_raw=None,
        session_max=None,
        outside_session=_SYNC_UNKNOWN,
        committed_watermark=None,
        comparison=_SYNC_UNKNOWN,
        cloud_latest=None,
        cloud_comparison=_SYNC_UNKNOWN,
        expected_completed_day=None,
        freshness=_SYNC_UNKNOWN,
        lag_trading_days=None,
        quality_gate=_SYNC_UNKNOWN,
        audit_complete=None,
        coverage=_SYNC_UNKNOWN,
        missing_keys=None,
        empty_status=_SYNC_UNKNOWN,
        snapshot_success=None,
        verified_ranges=None,
        unresolved_ranges=None,
        health=_SYNC_UNKNOWN,
        reason_codes=[],
    )


def _sync_diagnose_one(task, f, policy, now):
    r = _sync_record(task)
    why = r["reason_codes"]
    rule = policy["tables"][task["table"]]
    if (
        tuple(f.get("key") or ()) != r["key"]
        or not f.get("evidence_id")
        or f.get("scope_verified") is not True
    ):
        why.append("UNBOUND")
        return r
    if not f.get("version_before") or not f.get("version_after"):
        why.append("UNBOUND_VERSION")
        return r
    if (
        f.get("stable") is not True
        or f.get("version_before") != f.get("version_after")
        or (f.get("expected_run_id") is not None and f["expected_run_id"] != f.get("run_id"))
    ):
        why.append("DRIFT")
        return r
    zone = now.tzinfo
    try:
        observed = _sync_time(f.get("observed_at"), zone)
        age = (now - observed).total_seconds()
    except (ValueError, TypeError, OverflowError):
        why.append("UNBOUND_TIME")
        return r
    if age < 0:
        why.append("FUTURE_EVIDENCE")
        return r
    r.update(
        identity=(
            f.get("run_id"),
            r["key"],
            f.get("watermark_updated_at"),
            f.get("last_run_id"),
            f["evidence_id"],
            f.get("evidence_updated_at"),
            f.get("file_mtime"),
            f.get("version_before"),
        ),
        observed_at=observed.isoformat(),
        evidence_age_s=age,
        evidence_state="CURRENT" if age <= policy["max_age_s"] else "STALE",
    )
    if r["evidence_state"] != "CURRENT":
        why.append("STALE_EVIDENCE")
    for name in (
        "verified_ranges",
        "unresolved_ranges",
        "last_attempt",
        "batch_id",
        "cycle_id",
        "candidate",
        "source_revision",
        "report_period",
        "announced_at",
        "revised_at",
        "revision_pending",
        "event_keys",
        "stop_reason",
        "hold_reason",
        "audit_complete",
    ):
        r[name] = f.get(name)
    # A snapshot's completion date is not the business date of its contents.
    if task.get("dataset_kind") == "snapshot":
        r["snapshot_success"] = f.get("snapshot_success")
    if r["audit_complete"] is not None and (not f.get("run_id") or f.get("audit_run_id") != f["run_id"]):
        r["audit_complete"] = None
        why.append("AUDIT_RUN_MISMATCH")
    if r["audit_complete"] is not True:
        why.append("AUDIT_INCOMPLETE")
    basis = rule.get("basis")
    if basis and ("table_map" in policy or "time_keys" in policy):
        declared, _ = resolve_basis(
            task["table"], policy.get("table_map", {}), policy.get("time_keys", {})
        )
        if declared != UNKNOWN_BASIS and declared != basis:
            why.append("BASIS_CONFLICT")
            basis = None
    if basis:
        r["business_basis"] = basis
    elif rule.get("time_applicable") is False:
        r["business_basis"] = _SYNC_NA
    else:
        why.append("UNKNOWN_BASIS")
    minute = task["freq"] == "1min"
    exempt = _sync_exempt(task, rule)

    def parse(name):
        try:
            value = _sync_time(f.get(name), zone, rule.get(name + "_unit"))
            if minute and value is not None and not isinstance(value, datetime):
                raise ValueError("minute precision required")
            return value
        except (TypeError, ValueError, OverflowError):
            why.append("INVALID_VALUE")
            return None

    raw = parse("db_max") if basis else None
    session = parse("session_max") if minute and basis else None
    upper, outside = _sync_upper(raw, session, minute, rule)
    r["db_max_raw"] = raw.isoformat() if raw else None
    r["session_max"] = upper.isoformat() if upper else None
    r["outside_session"] = outside
    if minute and not rule.get("regular_session_verified"):
        why.append("SESSION_UNVERIFIED")
    if minute and outside != "IN_SESSION":
        why.append(outside if outside != _SYNC_UNKNOWN else "UNKNOWN_SESSION")
    r["empty_status"] = _sync_empty(f)
    r["publication_version"] = rule.get("publication_version")
    r["calendar_version"] = (policy.get("calendar") or {}).get("version")
    r["scope_id"] = f.get("scope_id")
    r["cloud_version"] = f.get("cloud_version")
    r["evidence_id"] = f["evidence_id"]
    if r["empty_status"] in ("FAILED", "EMPTY_UNVERIFIED"):
        why.append(r["empty_status"])

    # Absence must be attested separately from an unavailable or corrupt read.
    wm = None
    if exempt:
        r["comparison"] = _SYNC_NA
    elif f.get("watermark_error"):
        why.append("READ_ERROR")
    elif not basis:
        # A missing date basis says nothing about whether a progress row is required.
        pass
    elif f.get("watermark_count") == 0 and f.get("watermark") is None:
        if f.get("has_data") is True:
            r["comparison"] = "MISSING"
        elif f.get("has_data") is False and raw is None:
            r["comparison"] = "EMPTY"
    elif f.get("watermark_count") == 1:
        wm = parse("watermark")
        r["committed_watermark"] = wm.isoformat() if wm else None
        if upper is not None and type(wm) is type(upper):
            r["comparison"] = "EQUAL" if wm == upper else "AHEAD" if wm > upper else "BEHIND"
    else:
        why.append("WATERMARK_UNRESOLVED")
    if not exempt and r["comparison"] != "EQUAL":
        why.append("WATERMARK_" + r["comparison"])

    expected, fresh, lag = _sync_freshness(upper, rule, policy.get("calendar"), now)
    r.update(expected_completed_day=expected, freshness=fresh, lag_trading_days=lag)
    if fresh not in ("CURRENT", _SYNC_NA):
        why.append("FRESHNESS_" + fresh)
    if f.get("cloud_comparable") is True and basis and f.get("cloud_version"):
        cloud = parse("cloud_latest")
        r["cloud_latest"] = cloud.isoformat() if cloud else None
        if upper is not None and type(upper) is type(cloud):
            r["cloud_comparison"] = "EQUAL" if cloud == upper else "NEWER" if cloud > upper else "OLDER"
    if r["cloud_comparison"] != "EQUAL" and rule.get("cloud_applicable", True):
        why.append("CLOUD_" + r["cloud_comparison"])
    r["coverage"], r["missing_keys"] = _sync_coverage(f, rule, r["empty_status"], policy.get("calendar"))
    if r["coverage"] not in ("COMPLETE", _SYNC_NA):
        why.append("COVERAGE_" + r["coverage"])
    if rule.get("coordinated") or f.get("gate") is not None:
        if f.get("cycle_id") and f.get("gate_cycle_id") == f["cycle_id"]:
            if f.get("gate") in ("HELD", "DEFERRED", "PASSED"):
                r["quality_gate"] = f["gate"]
        if r["quality_gate"] != "PASSED":
            why.append("GATE_" + r["quality_gate"])
    else:
        r["quality_gate"] = _SYNC_NA
    if f.get("result") not in ("success", "empty", "failed"):
        why.append("UNKNOWN_RESULT")
    if f.get("has_data") is False and raw is not None:
        why.append("INCONSISTENT_PRESENCE")
    if r["comparison"] == "EQUAL" and f.get("has_data") is not True:
        why.append("PRESENCE_UNKNOWN")
    if task.get("dataset_kind") == "snapshot" and not r["snapshot_success"]:
        why.append("SNAPSHOT_UNVERIFIED")
    if r["evidence_state"] == "STALE" or "INVALID_VALUE" in why:
        # Preserve the dated observations, but don't let them stand as a current verdict.
        r["health"] = _SYNC_UNKNOWN
    elif not why:
        r["health"] = "OK"
    elif (
        fresh == "LATE"
        or r["coverage"] == "GAP"
        or r["empty_status"] == "FAILED"
        or r["comparison"] in ("MISSING", "BEHIND", "AHEAD")
        or r["quality_gate"] in ("HELD", "DEFERRED")
        or r["cloud_comparison"] in ("NEWER", "OLDER")
    ):
        r["health"] = "ATTENTION"
    return r


def diagnose_sync(tasks, *, read_facts, as_of, policy, budget):
    """SPEC-T3-OBS-001: diagnose a batch without opening data sources or publishing state.

    tasks: named projections with profile/source/table/freq/generation/cutover_id/tz.
    policy: tables keyed by allowed target name (basis, daily_expected, publication
    instants, applicability), max_age_s, optional calendar, aliases, cloud_tables,
    and a pre-fetched inventory (rows, total) for reverse reconciliation.

    read_facts is a mapping keyed by the seven-part tuple above, or a synchronous
    reader(key, *, deadline_ns, byte_limit) declaring supports_limits=True.
    Reader budgets are cooperative; the function does not preempt arbitrary Python
    code or meter construction of pre-fetched task and inventory projections. A
    reader must enforce both limits, return bytes_read and own cancellation and
    cross-call in-flight exclusion. TimeoutError.cancel_confirmed defaults false.
    No worker is created here. Bound facts include key, evidence_id, observed_at,
    stable, matching version_before/version_after, scope_verified and per-axis
    observations. Key sets must be independently verified, complete projections
    of the same business window, excluding separately reported outside-session
    points; unverified or truncated sets cannot prove completeness. Audit results must be bound to the corresponding run_id. All instants are aware or
    integer epochs with an explicit <field>_unit; dates have day precision only.

    budget: positive timeout_s, read_timeout_s, max_requests and max_bytes.
    Returned reads count attempts including failures. Mapping bytes are the
    encoded injected payload, not physical I/O. No missing fact implies success.
    """
    from collections.abc import Mapping
    from math import isfinite
    from time import monotonic_ns
    from zoneinfo import ZoneInfo

    def positive(x):
        return (type(x) is int and x > 0) or (type(x) is float and x > 0 and isfinite(x))

    def duration_ns(x):
        n, d = x.as_integer_ratio()
        return n * 1_000_000_000 // d

    zone = ZoneInfo("Asia/Shanghai")
    now = _sync_time(as_of, zone)
    if not isinstance(now, datetime):
        raise ValueError("as_of requires a timezone-aware timestamp")
    if (
        not all(positive(budget.get(k)) for k in ("timeout_s", "read_timeout_s"))
        or not all(type(budget.get(k)) is int and budget[k] > 0 for k in ("max_bytes", "max_requests"))
        or not positive(policy.get("max_age_s"))
    ):
        raise ValueError("invalid diagnostic budget or evidence age")
    start = monotonic_ns()
    deadline = start + duration_ns(budget["timeout_s"])
    per_read = duration_ns(budget["read_timeout_s"])
    if per_read == 0 or deadline == start:
        raise ValueError("timeout below one nanosecond")
    tasks = list(tasks)
    scope = _sync_scope(tasks, policy)
    injected = isinstance(read_facts, Mapping)
    stats = dict(
        attempts=0,
        bytes_read=0,
        bytes_complete=True,
        limits=dict(budget),
        stopped=None,
        byte_basis="injected_json" if injected else "reader_reported",
        cancel_confirmed=None,
        unvisited=0,
    )
    result = []
    for task in tasks:
        r = _sync_record(task)
        result.append(r)
        key = r["key"]
        if not task.get("enabled", True):
            r["reason_codes"].append("DISABLED")
            continue
        if not all(key[:4]) or key[-1] != "Asia/Shanghai" or task["table"] not in policy["tables"]:
            r["reason_codes"].append("UNBOUND")
            continue
        rule = policy["tables"][task["table"]]
        if rule.get("generation_required") and (not key[4] or not key[5]):
            r["reason_codes"].append("UNBOUND_GENERATION")
            continue
        left = budget["max_bytes"] - stats["bytes_read"]
        current = monotonic_ns()
        if stats["stopped"] is None:
            if current >= deadline:
                stats["stopped"] = "TIMEOUT"
            elif left <= 0 or stats["attempts"] >= budget["max_requests"]:
                stats["stopped"] = "BUDGET_EXCEEDED"
            elif not injected:
                if not callable(read_facts) or getattr(read_facts, "supports_limits", False) is not True:
                    stats["stopped"] = "UNAVAILABLE"
                elif getattr(read_facts, "in_flight", False):
                    stats["stopped"] = "IN_FLIGHT_UNKNOWN"
        if stats["stopped"]:
            r["reason_codes"].append(stats["stopped"])
            stats["unvisited"] += 1
            continue

        stop_at = min(deadline, current + per_read)
        stats["attempts"] += 1
        try:
            if injected:
                facts = read_facts.get(key)
                size = len(json.dumps(facts, ensure_ascii=False, default=str).encode("utf8"))
            else:
                facts = read_facts(key, deadline_ns=stop_at, byte_limit=left)
                size = facts.get("bytes_read") if isinstance(facts, Mapping) else None
            if type(size) is not int or size < 0:
                stats["bytes_complete"] = False
                stats["stopped"] = "UNAVAILABLE"
            else:
                stats["bytes_read"] += size
                if size > left:
                    stats["stopped"] = "BUDGET_EXCEEDED"
            if getattr(read_facts, "in_flight", False):
                stats["stopped"] = "IN_FLIGHT_UNKNOWN"
                stats["cancel_confirmed"] = False
            elif monotonic_ns() >= stop_at:
                stats["stopped"] = "TIMEOUT"
                stats["cancel_confirmed"] = True
            if stats["stopped"]:
                r["reason_codes"].append(stats["stopped"])
            elif not isinstance(facts, Mapping):
                r["reason_codes"].append("UNAVAILABLE")
            else:
                result[-1] = _sync_diagnose_one(task, facts, policy, now)
        except TimeoutError as exc:
            stats["bytes_complete"] = False
            stats["cancel_confirmed"] = getattr(exc, "cancel_confirmed", False) is True
            stats["stopped"] = "TIMEOUT"
            r["reason_codes"].append("TIMEOUT")
        except (ConnectionError, PermissionError, BlockingIOError):
            stats["bytes_complete"] = False
            stats["stopped"] = "UNAVAILABLE"
            r["reason_codes"].append("UNAVAILABLE")
        except Exception:
            # A failed read can have an unknown cost. Stop before charging more.
            stats["bytes_complete"] = False
            stats["stopped"] = "READ_ERROR"
            r["reason_codes"].append("READ_ERROR")
        if monotonic_ns() >= deadline and not stats["stopped"]:
            stats["stopped"] = "TIMEOUT"
            result[-1] = r = _sync_record(task)
            r["reason_codes"].append("TIMEOUT")
        if stats["cancel_confirmed"] is False and "IN_FLIGHT_UNKNOWN" not in r["reason_codes"]:
            r["reason_codes"].append("IN_FLIGHT_UNKNOWN")
    stats["elapsed_ns"] = monotonic_ns() - start
    stats["measured_bytes"] = stats["bytes_read"]
    if not stats["bytes_complete"]:
        stats["bytes_read"] = None
    return {"items": result, "scope": scope, "reads": stats}
