"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 受信宿主提供输入，三端共用只读视图。"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .g2_pass_through import project_diagnose_sync_result
from .stats import diagnose_sync

KEY = ("profile", "source", "table", "freq", "generation", "cutover_id", "tz")
DIMENSIONS = {
    "comparison": "本地比较", "freshness": "时效", "cloud_comparison": "云端原始比较",
    "coverage": "覆盖", "quality_gate": "质量门", "evidence_state": "证据状态",
}
TIMES = {"committed_watermark": "正式水位", "session_max": "本地业务止点",
         "db_max_raw": "数据库原始最大值", "observed_at": "事实采样时间"}
SHANGHAI = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class Context:
    tasks: list
    read_facts: object
    as_of: str
    policy: dict
    budget: dict
    version: str
    verified_empty: bool = False
    # 仅测试装配点允许有界同步源，生产协调器尚未交付。
    offline_reader: bool = False


def unavailable(reason="PROVIDER_NOT_READY"):
    return dict(state="UNAVAILABLE", reason=reason, as_of=None, items=[], reads={}, scope={})


def identity(task):
    return tuple(task.get(k) for k in KEY)


def _safe(value):
    if isinstance(value, (bool, int)) or value is None:
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and (value == "Asia/Shanghai" or
                                   re.fullmatch(r"[\w .:+-]{1,160}", value) and ".." not in value):
        return value
    return None


def _instant(value, unit=None):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if unit not in ("s", "ms", "us"):
            return None
        try:
            return datetime.fromtimestamp(value / {"s": 1, "ms": 1000, "us": 1000000}[unit], SHANGHAI)
        except (ValueError, OSError, OverflowError):
            return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(SHANGHAI)
    return None


def minute_valid(value, unit, verified):
    dt = _instant(value, unit)
    if not dt or verified is not True or dt.second or dt.microsecond:
        return False
    hhmm = dt.hour * 100 + dt.minute
    return 931 <= hhmm <= 1130 or 1301 <= hhmm <= 1500


class _ObservedReader:
    """每次请求独享记录，读取和取消仍归属输入源。"""
    def __init__(self, source):
        self.source = source
        self.attempts = 0
        self.busy = None
        self.facts = {}

    @property
    def supports_limits(self):
        return self.source.supports_limits

    @property
    def in_flight(self):
        return self.source.in_flight

    def __call__(self, key, *, deadline_ns, byte_limit):
        self.attempts += 1
        try:
            fact = self.source(key, deadline_ns=deadline_ns, byte_limit=byte_limit)
        except BlockingIOError:
            self.busy = (self.attempts, tuple(key))
            raise
        self.facts[tuple(key)] = fact
        return fact


def _bound(task):
    key = identity(task)
    return (key[-1] == "Asia/Shanghai" and isinstance(task.get("name"), str) and _safe(task.get("name")) and
            all(_safe(x) or (i == 4 and task.get("generation_required") is False and x in ("", None))
                for i, x in enumerate(key)))


def _fact_ok(fact, key, as_of, policy):
    if not isinstance(fact, Mapping):
        return False
    sampled = _instant(fact.get("observed_at"))
    age = policy.get("max_age_s")
    return (tuple(fact.get("key") or ()) == key and bool(_safe(fact.get("evidence_id"))) and
            fact.get("scope_verified") is True and fact.get("stable") is True and
            bool(fact.get("version_before")) and fact["version_before"] == fact.get("version_after") and
            sampled is not None and type(age) in (int, float) and math.isfinite(age) and
            0 <= (as_of - sampled).total_seconds() <= age)


def _same(item, task):
    return item.get("task") == task["name"] and tuple(item.get("key") or ()) == identity(task)


def _row(task, index, raw, projected, fact, ctx, busy, unseen):
    key = identity(task)
    row = dict(key=key, task=task["name"], ordinal=index, cloud_g2=None,
               reason_codes=[], review=None)
    for field in ("enabled", "mode", "passthrough", "dataset_kind"):
        row[field] = _safe(task.get(field))
    if not _same(raw, task):
        raw = {}
    for field in (*TIMES, *DIMENSIONS, "outside_session", "evidence_id", "calendar_version",
                  "publication_version", "cloud_version"):
        row[field] = _safe(raw.get(field))
    row["reason_codes"] = [_safe(x) for x in raw.get("reason_codes", ())]
    valid = (_fact_ok(fact, key, _instant(ctx.as_of), ctx.policy)
             and raw.get("evidence_id") == fact.get("evidence_id"))
    if not valid or not raw or unseen or busy:
        for field in (*TIMES, *DIMENSIONS, "outside_session", "evidence_id"):
            row[field] = None
        if row["reason_codes"] == ["DISABLED"]:
            row["review"] = "已禁用"
        else:
            row["review"] = "BUSY" if busy else "未读取，待核" if unseen else "证据待核"
        return row, False
    rule = ctx.policy.get("tables", {}).get(key[2], {})
    row["fact_version"] = _safe(fact.get("version_before"))
    if row["committed_watermark"] is None and rule.get("watermark_applicable") is not False:
        row["review"] = "水位待核"
    if key[3] == "1min":
        for field, unit_name in (("session_max", "session_max_unit"), ("db_max_raw", "db_max_unit")):
            if not minute_valid(row[field], rule.get(unit_name), rule.get("regular_session_verified")):
                row["review"] = "时段待核"
                if field == "session_max":
                    row[field] = None
    g2 = projected.get("cloud_g2") if _same(projected, task) else None
    if (not g2 or g2.get("raw_cloud_comparison") != row["cloud_comparison"] or
            tuple(g2.get("key") or ()) != key or g2.get("task") != task["name"]):
        row["review"] = "投影契约错误"
    else:
        row["cloud_g2"] = {field: g2.get(field) for field in (
            "raw_cloud_comparison", "display_cloud_comparison", "footnote_code", "footnote_zh",
            "display_label_zh", "cloud_applicability_status")}
        row["cloud_g2"]["rule_snapshot_version"] = _safe(g2.get("rule_snapshot_version"))
        if g2.get("cloud_applicability_status") == "UNKNOWN":
            row["review"] = "适用性待核"
    if (row["cloud_comparison"] in (None, "UNKNOWN") and
            (row["cloud_g2"] or {}).get("display_cloud_comparison") != "NOT_APPLICABLE"):
        row["review"] = row["review"] or "云端待核"
    if any(row[k] in (None, "UNKNOWN") for k in DIMENSIONS if k != "cloud_comparison"):
        row["review"] = row["review"] or "缺证待核"
    return row, True


def diagnose(ctx):
    if ctx is None:
        return unavailable()
    if not isinstance(ctx.as_of, str) or not _instant(ctx.as_of) or not isinstance(ctx.version, str) or not _safe(ctx.version) or any(not _bound(t) for t in ctx.tasks):
        return unavailable("UNVERIFIED_CONTEXT")
    if not ctx.tasks and ctx.verified_empty is not True:
        return unavailable("UNVERIFIED_SCOPE")
    for name in ("timeout_s", "read_timeout_s", "max_requests", "max_bytes"):
        value = ctx.budget.get(name)
        types = (int,) if name.startswith("max_") else (int, float)
        if type(value) not in types or not math.isfinite(value) or value <= 0:
            return unavailable("INVALID_BUDGET")
    if not ctx.tasks:
        return dict(state="OK", reason=None, as_of=ctx.as_of, items=[],
                    reads=dict(attempts=0, unvisited=0), scope=dict(inventory_status="ENUMERATED", inventory_total=0))
    source = ctx.read_facts
    reader = None
    if not isinstance(source, Mapping):
        if not ctx.offline_reader or getattr(source, "supports_limits", False) is not True:
            return unavailable("UNBOUNDED_SOURCE")
        if getattr(source, "in_flight", None) is not False:
            return unavailable("IN_FLIGHT_UNKNOWN")
        reader = _ObservedReader(source)
        source = reader
    result = diagnose_sync(ctx.tasks, read_facts=source, as_of=ctx.as_of,
                           policy=ctx.policy, budget=ctx.budget)
    projection = project_diagnose_sync_result(result, policy=ctx.policy,
                                              rule_snapshot_version=ctx.version)
    reads = result["reads"]
    stopped = reads.get("stopped")
    busy = reader.busy if reader and stopped == "UNAVAILABLE" else None
    if busy and busy[0] != reads.get("attempts"):
        busy = None
    facts = reader.facts if reader else source
    rows = []
    known = 0
    original, projected = result["items"], projection["items"]
    # 内核只统计尚未访问的活跃任务，禁用项不占用停止后的名额。
    active = [i for i, task in enumerate(ctx.tasks) if task.get("enabled", True)]
    unvisited = reads.get("unvisited", 0) if stopped else 0
    unseen_indices = set(active[-unvisited:]) if unvisited else set()
    for i, task in enumerate(ctx.tasks):
        key = identity(task)
        unseen = i in unseen_indices
        row, usable = _row(task, i, original[i] if i < len(original) else {},
                           projected[i] if i < len(projected) else {}, facts.get(key), ctx,
                           bool(busy and key == busy[1] and not unseen), unseen)
        rows.append(row)
        known += int(usable)
    reason = "BUSY" if busy else _safe(stopped)
    if reader and (reader.in_flight or (stopped == "TIMEOUT" and reads.get("cancel_confirmed") is not True)):
        reason = "IN_FLIGHT_UNKNOWN"
    if len(original) != len(rows) or len(projected) != len(rows):
        reason = "PROJECTION_MISMATCH"
    if not reason and any(r["review"] for r in rows):
        reason = "REVIEW_REQUIRED"
    state = "UNAVAILABLE" if rows and not known else "PARTIAL" if reason else "OK"
    scope = result["scope"]
    return dict(state=state, reason=reason, as_of=ctx.as_of, items=rows,
                reads={k: _safe(reads.get(k)) for k in (
                    "attempts", "bytes_read", "bytes_complete", "measured_bytes", "unvisited",
                    "stopped", "cancel_confirmed", "byte_basis", "elapsed_ns")},
                scope=dict(inventory_status=_safe(scope.get("inventory_status")),
                           inventory_total=_safe(scope.get("inventory_total")),
                           watermarks=[_safe(w.get("status")) for w in scope.get("watermarks", [])]))


build_readonly_view = diagnose


def describe(row):
    g2 = row.get("cloud_g2") or {}
    parts = [f"任务 {row['ordinal'] + 1} {row['task']}", " · ".join(str(k or "待核") for k in row["key"])]
    for key, label in {**TIMES, **DIMENSIONS, "outside_session": "时段依据",
                       "evidence_id": "证据", "fact_version": "版本"}.items():
        parts.append(f"{label} {row[key] if row.get(key) is not None else '待核'}")
    parts.extend(str(g2[k]) for k in ("raw_cloud_comparison", "display_cloud_comparison",
                 "display_label_zh", "footnote_code", "footnote_zh") if g2.get(k))
    parts.extend(str(x) for x in row["reason_codes"] if x)
    if row["review"]:
        parts.append(row["review"])
    return " · ".join(parts)
