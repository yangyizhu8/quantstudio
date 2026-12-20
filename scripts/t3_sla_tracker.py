# -*- coding: utf-8 -*-
"""RFP-M2-005 (M2-S4 / T3): 修复分级 SLA 时限、跨窗累计、P0 两段制与 N13 挂起计算器。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "t3_severity_policy.json"
REQUIRED_LEDGER_HEADERS = [
    "事件ID",
    "级别",
    "关联任务与摘要",
    "上报→分级确认耗时",
    "响应耗时",
    "段1回退耗时(P0)",
    "修复耗时",
    "累计挂起时长",
    "等待用户授权",
    "SLA 状态",
]


def load_policy(policy_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(policy_path) if policy_path else DEFAULT_POLICY_PATH
    return json.loads(path.resolve().read_text(encoding="utf-8"))


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"时间戳必须带显式时区信息 (例如 +08:00): {ts}")
    return dt


def _parse_hhmm(hhmm: str) -> time:
    hh, mm = hhmm.split(":", 1)
    return time(int(hh), int(mm), 0)


def _is_workday(d: datetime.date, holidays: set[str], workdays: set[str]) -> bool:
    ds = d.isoformat()
    if ds in workdays:
        return True
    if ds in holidays:
        return False
    return d.weekday() < 5


def _merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    cleaned = sorted((a, b) for a, b in intervals if b > a)
    if not cleaned:
        return []
    merged: list[tuple[datetime, datetime]] = [cleaned[0]]
    for a, b in cleaned[1:]:
        la, lb = merged[-1]
        if a <= lb:
            merged[-1] = (la, max(lb, b))
        else:
            merged.append((a, b))
    return merged


def _build_auth_intervals(auth_waits: list[dict[str, Any]] | None) -> list[tuple[datetime, datetime]]:
    if not auth_waits:
        return []
    raw = [(_parse_iso(w["requested_at"]), _parse_iso(w["resolved_at"])) for w in auth_waits]
    return _merge_intervals(raw)


def _in_any_interval(dt_a: datetime, dt_b: datetime, intervals: list[tuple[datetime, datetime]]) -> bool:
    for a, b in intervals:
        if dt_a >= a and dt_b <= b:
            return True
    return False


def _segment_effective_seconds(
    seg_start: datetime,
    seg_end: datetime,
    *,
    level: str,
    workday_start: time,
    workday_end: time,
    market_start: time,
    market_end: time,
    urgent_window: bool,
    auth_intervals: list[tuple[datetime, datetime]],
    holidays: set[str],
    workdays: set[str],
) -> float:
    if seg_end <= seg_start:
        return 0.0
    if _in_any_interval(seg_start, seg_end, auth_intervals):
        return 0.0
    if urgent_window:
        return (seg_end - seg_start).total_seconds()
    day = seg_start.date()
    if not _is_workday(day, holidays, workdays):
        return 0.0
    tz = seg_start.tzinfo
    if level == "P0":
        mkt_start = datetime.combine(day, market_start, tzinfo=tz)
        mkt_end = datetime.combine(day, market_end, tzinfo=tz)
        if seg_start >= mkt_start and seg_end <= mkt_end:
            return (seg_end - seg_start).total_seconds()
    win_start = datetime.combine(day, workday_start, tzinfo=tz)
    win_end = datetime.combine(day, workday_end, tzinfo=tz)
    if seg_start >= win_start and seg_end <= win_end:
        return (seg_end - seg_start).total_seconds()
    return 0.0


def _collect_day_boundaries(
    day: datetime.date,
    tz: Any,
    workday_start: time,
    workday_end: time,
    market_start: time,
    market_end: time,
    auth_intervals: list[tuple[datetime, datetime]],
) -> list[datetime]:
    pts = [
        datetime.combine(day, time(0, 0, 0), tzinfo=tz),
        datetime.combine(day, workday_start, tzinfo=tz),
        datetime.combine(day, market_start, tzinfo=tz),
        datetime.combine(day, market_end, tzinfo=tz),
        datetime.combine(day, workday_end, tzinfo=tz),
        datetime.combine(day + timedelta(days=1), time(0, 0, 0), tzinfo=tz),
    ]
    day_lo, day_hi = pts[0], pts[-1]
    for a, b in auth_intervals:
        if day_lo < a < day_hi:
            pts.append(a)
        if day_lo < b < day_hi:
            pts.append(b)
    return sorted(set(pts))


def count_effective_seconds(
    start_dt: datetime,
    end_dt: datetime,
    *,
    level: str = "P2",
    urgent_window: bool = False,
    auth_waits: list[dict[str, Any]] | None = None,
    holidays: list[str] | None = None,
    workdays: list[str] | None = None,
    policy_path: str | Path | None = None,
) -> float:
    if end_dt <= start_dt:
        return 0.0
    policy = load_policy(policy_path)
    w_start = _parse_hhmm(policy["c2_1_workday_window"]["start"])
    w_end = _parse_hhmm(policy["c2_1_workday_window"]["end"])
    m_start = _parse_hhmm(policy["p0_continuous_market_window"]["start"])
    m_end = _parse_hhmm(policy["p0_continuous_market_window"]["end"])
    auth_intervals = _build_auth_intervals(auth_waits)
    hol_set = set(holidays or [])
    wrk_set = set(workdays or [])

    total_seconds = 0.0
    cur_day = start_dt.date()
    last_day = end_dt.date()
    tz = start_dt.tzinfo
    while cur_day <= last_day:
        pts = _collect_day_boundaries(cur_day, tz, w_start, w_end, m_start, m_end, auth_intervals)
        for p0, p1 in zip(pts, pts[1:]):
            seg_a = max(p0, start_dt)
            seg_b = min(p1, end_dt)
            if seg_b <= seg_a:
                continue
            total_seconds += _segment_effective_seconds(
                seg_a,
                seg_b,
                level=level,
                workday_start=w_start,
                workday_end=w_end,
                market_start=m_start,
                market_end=m_end,
                urgent_window=urgent_window,
                auth_intervals=auth_intervals,
                holidays=hol_set,
                workdays=wrk_set,
            )
        cur_day += timedelta(days=1)
    return total_seconds


def count_effective_minutes(
    start_dt: datetime,
    end_dt: datetime,
    *,
    level: str = "P2",
    urgent_window: bool = False,
    auth_waits: list[dict[str, Any]] | None = None,
    holidays: list[str] | None = None,
    workdays: list[str] | None = None,
    policy_path: str | Path | None = None,
) -> int:
    secs = count_effective_seconds(
        start_dt,
        end_dt,
        level=level,
        urgent_window=urgent_window,
        auth_waits=auth_waits,
        holidays=holidays,
        workdays=workdays,
        policy_path=policy_path,
    )
    return int(secs // 60)


def _count_market_window_seconds(
    start_dt: datetime,
    end_dt: datetime,
    *,
    auth_waits: list[dict[str, Any]] | None = None,
    holidays: list[str] | None = None,
    workdays: list[str] | None = None,
    policy_path: str | Path | None = None,
) -> float:
    if end_dt <= start_dt:
        return 0.0
    policy = load_policy(policy_path)
    m_start = _parse_hhmm(policy["p0_continuous_market_window"]["start"])
    m_end = _parse_hhmm(policy["p0_continuous_market_window"]["end"])
    auth_intervals = _build_auth_intervals(auth_waits)
    hol_set = set(holidays or [])
    wrk_set = set(workdays or [])

    total_seconds = 0.0
    cur_day = start_dt.date()
    last_day = end_dt.date()
    tz = start_dt.tzinfo
    while cur_day <= last_day:
        if _is_workday(cur_day, hol_set, wrk_set):
            pts = _collect_day_boundaries(cur_day, tz, m_start, m_end, m_start, m_end, auth_intervals)
            mkt_a = datetime.combine(cur_day, m_start, tzinfo=tz)
            mkt_b = datetime.combine(cur_day, m_end, tzinfo=tz)
            for p0, p1 in zip(pts, pts[1:]):
                seg_a = max(p0, start_dt)
                seg_b = min(p1, end_dt)
                if seg_b <= seg_a:
                    continue
                if _in_any_interval(seg_a, seg_b, auth_intervals):
                    continue
                if seg_a >= mkt_a and seg_b <= mkt_b:
                    total_seconds += (seg_b - seg_a).total_seconds()
        cur_day += timedelta(days=1)
    return total_seconds


def compute_deadline(
    start_iso: str,
    budget_minutes: int,
    *,
    level: str = "P2",
    urgent_window: bool = False,
    auth_waits: list[dict[str, Any]] | None = None,
    holidays: list[str] | None = None,
    workdays: list[str] | None = None,
    policy_path: str | Path | None = None,
) -> str:
    start_dt = _parse_iso(start_iso)
    if budget_minutes <= 0:
        return start_dt.isoformat()
    policy = load_policy(policy_path)
    if level not in policy["levels"]:
        raise ValueError(f"未知严重级别: {level}")
    w_start = _parse_hhmm(policy["c2_1_workday_window"]["start"])
    w_end = _parse_hhmm(policy["c2_1_workday_window"]["end"])
    m_start = _parse_hhmm(policy["p0_continuous_market_window"]["start"])
    m_end = _parse_hhmm(policy["p0_continuous_market_window"]["end"])
    auth_intervals = _build_auth_intervals(auth_waits)
    hol_set = set(holidays or [])
    wrk_set = set(workdays or [])

    remaining_seconds = float(budget_minutes * 60)
    cur_day = start_dt.date()
    tz = start_dt.tzinfo
    for _ in range(3650):
        pts = _collect_day_boundaries(cur_day, tz, w_start, w_end, m_start, m_end, auth_intervals)
        for p0, p1 in zip(pts, pts[1:]):
            seg_a = max(p0, start_dt)
            if p1 <= seg_a:
                continue
            eff = _segment_effective_seconds(
                seg_a,
                p1,
                level=level,
                workday_start=w_start,
                workday_end=w_end,
                market_start=m_start,
                market_end=m_end,
                urgent_window=urgent_window,
                auth_intervals=auth_intervals,
                holidays=hol_set,
                workdays=wrk_set,
            )
            if eff <= 0.0:
                continue
            if eff >= remaining_seconds:
                deadline = seg_a + timedelta(seconds=remaining_seconds)
                return deadline.isoformat()
            remaining_seconds -= eff
        cur_day += timedelta(days=1)
    raise RuntimeError("超出 3650 天上限仍未耗尽 SLA 预算")


def _generate_reminders(
    merged_intervals: list[tuple[datetime, datetime]], interval_minutes: int
) -> list[str]:
    """基于归并后的无重叠挂起区间生成 N13 提醒（含恰满整倍数端点：cursor <= res）。"""
    reminders: list[str] = []
    if not merged_intervals or interval_minutes <= 0:
        return reminders
    idx = 0
    step = timedelta(minutes=interval_minutes)
    for req, res in merged_intervals:
        if res <= req:
            continue
        cursor = req + step
        while cursor <= res:
            idx += 1
            reminders.append(f"AUTH_REMINDER #{idx} @ {cursor.strftime('%Y-%m-%d %H:%M')}")
            cursor += step
    return reminders


def evaluate_event(event: dict[str, Any], policy_path: str | Path | None = None) -> dict[str, Any]:
    policy = load_policy(policy_path)
    level = event["level"]
    if level not in policy["levels"]:
        raise ValueError(f"未知级别: {level}")
    lvl_cfg = policy["levels"][level]

    reported = _parse_iso(event["reported_at"])
    triaged = _parse_iso(event["triaged_at"])
    triage_delay_seconds = (triaged - reported).total_seconds()
    if triage_delay_seconds < 0:
        raise ValueError("triaged_at 不得早于 reported_at")
    triage_delay_minutes = int(triage_delay_seconds // 60)
    limit_seconds = int(policy["c1_2_confirm_limit_minutes"]) * 60
    fallback = triage_delay_seconds > limit_seconds
    clock_start = reported if fallback else triaged

    top_waits = list(event.get("auth_waits") or [])
    stage1 = event.get("stage1_rollback")
    stage1_waits = list((stage1 or {}).get("auth_waits") or [])
    all_waits = top_waits + stage1_waits
    merged_all_waits = _merge_intervals(
        [(_parse_iso(w["requested_at"]), _parse_iso(w["resolved_at"])) for w in all_waits]
    )
    suspended_seconds = sum((b - a).total_seconds() for a, b in merged_all_waits)
    suspended_minutes = int(suspended_seconds // 60)

    holidays = event.get("holidays")
    workdays = event.get("workdays")
    urgent = bool(event.get("urgent_window", False))

    first_resp = _parse_iso(event["first_response_at"]) if event.get("first_response_at") else None
    fixed_dt = _parse_iso(event["fixed_at"]) if event.get("fixed_at") else None

    response_seconds = (
        count_effective_seconds(
            clock_start,
            first_resp,
            level=level,
            urgent_window=urgent,
            auth_waits=all_waits,
            holidays=holidays,
            workdays=workdays,
            policy_path=policy_path,
        )
        if first_resp is not None
        else None
    )
    response_minutes = int(response_seconds // 60) if response_seconds is not None else None

    stage1_rollback_minutes: int | None = None
    stage1_rollback_seconds: float | None = None
    stage1_on_time: bool | None = None
    s1_end_dt: datetime | None = None
    if level == "P0" and stage1 is not None:
        s1_start = _parse_iso(stage1["started_at"])
        s1_end_dt = _parse_iso(stage1["completed_at"])
        if s1_end_dt < s1_start:
            raise ValueError("stage1_rollback.completed_at 不得早于 started_at")
        stage1_rollback_seconds = count_effective_seconds(
            s1_start,
            s1_end_dt,
            level=level,
            urgent_window=urgent,
            auth_waits=stage1_waits,
            holidays=holidays,
            workdays=workdays,
            policy_path=policy_path,
        )
        stage1_rollback_minutes = int(stage1_rollback_seconds // 60)
        stage1_on_time = stage1_rollback_seconds <= int(lvl_cfg["stage1_rollback_target_minutes"]) * 60

    # M2: P0 两段制——若显式传入 stage2_started_at 则校验并自该时刻起算；
    # 若存在 stage1_rollback 而缺 stage2_started_at，强制自 stage1.completed_at 起算（严禁计入段 1）
    if event.get("stage2_started_at"):
        fix_start = _parse_iso(event["stage2_started_at"])
        if s1_end_dt is not None and fix_start < s1_end_dt:
            raise ValueError("stage2_started_at 不得早于 stage1_rollback.completed_at")
    elif s1_end_dt is not None:
        fix_start = s1_end_dt
    else:
        fix_start = clock_start

    if fixed_dt is not None and fixed_dt < fix_start:
        raise ValueError("fixed_at 不得早于修复起算点 fix_start")

    fix_seconds = (
        count_effective_seconds(
            fix_start,
            fixed_dt,
            level=level,
            urgent_window=urgent,
            auth_waits=all_waits,
            holidays=holidays,
            workdays=workdays,
            policy_path=policy_path,
        )
        if fixed_dt is not None
        else None
    )
    fix_minutes = int(fix_seconds // 60) if fix_seconds is not None else None

    mkt_end_ref = fixed_dt or first_resp or fix_start
    mkt_seconds = _count_market_window_seconds(
        clock_start,
        mkt_end_ref,
        auth_waits=all_waits,
        holidays=holidays,
        workdays=workdays,
        policy_path=policy_path,
    )
    in_p0_market_window = level == "P0" and mkt_seconds > 0

    short_threshold_seconds = int(lvl_cfg["auth_short_wait_minutes"]) * 60
    if suspended_seconds <= 0:
        wait_state = "NONE"
    elif suspended_seconds > short_threshold_seconds:
        wait_state = "LONG_SUSPEND_AWAITING_AUTH"
    else:
        wait_state = "SHORT_WAIT_AUTH"

    reminder_interval = int(policy["n13_reminder_interval_minutes"])
    reminders = _generate_reminders(merged_all_waits, reminder_interval)

    resp_budget = int(lvl_cfg["response_minutes"])
    fix_budget_minutes = int(lvl_cfg["fix_hours"]) * 60

    response_deadline = compute_deadline(
        clock_start.isoformat(),
        resp_budget,
        level=level,
        urgent_window=urgent,
        auth_waits=all_waits,
        holidays=holidays,
        workdays=workdays,
        policy_path=policy_path,
    )
    fix_deadline = compute_deadline(
        fix_start.isoformat(),
        fix_budget_minutes,
        level=level,
        urgent_window=urgent,
        auth_waits=all_waits,
        holidays=holidays,
        workdays=workdays,
        policy_path=policy_path,
    )

    if fixed_dt is None and event.get("currently_suspended", False):
        sla_status = "SUSPENDED"
    else:
        resp_ok = response_seconds is None or response_seconds <= resp_budget * 60
        fix_ok = fix_seconds is None or fix_seconds <= fix_budget_minutes * 60
        s1_ok = stage1_on_time is None or stage1_on_time
        sla_status = "ON_TIME" if (resp_ok and fix_ok and s1_ok) else "SLA_OVERDUE"

    return {
        "event_id": event.get("event_id", ""),
        "level": level,
        "triage_delay_seconds": int(triage_delay_seconds),
        "triage_delay_minutes": triage_delay_minutes,
        "c1_2_fallback_to_reported": fallback,
        "sla_clock_start": clock_start.isoformat(),
        "fix_clock_start": fix_start.isoformat(),
        "response_minutes": response_minutes,
        "stage1_rollback_minutes": stage1_rollback_minutes,
        "stage1_on_time": stage1_on_time,
        "fix_minutes": fix_minutes,
        "suspended_minutes": suspended_minutes,
        "in_p0_market_window": in_p0_market_window,
        "market_window_minutes": int(mkt_seconds // 60),
        "wait_state": wait_state,
        "reminders": reminders,
        "response_deadline": response_deadline,
        "fix_deadline": fix_deadline,
        "sla_status": sla_status,
    }


_ISO_TS_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?)"
)
_HHMM_TS_RE = re.compile(r"(?<!\d)(\d{2}:\d{2}(?::\d{2})?)(?!\d)")


def _is_valid_ts_token(token: str) -> bool:
    token = token.strip()
    m_iso = _ISO_TS_RE.search(token)
    if m_iso:
        raw = m_iso.group(1)
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            datetime.fromisoformat(raw.replace(" ", "T"))
            return True
        except ValueError:
            return False
    m_hm = _HHMM_TS_RE.search(token)
    if m_hm:
        parts = m_hm.group(1).split(":")
        hh, mm = int(parts[0]), int(parts[1])
        ss = int(parts[2]) if len(parts) == 3 else 0
        return 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59
    return False


def _has_valid_arrow_timestamps(text: str) -> bool:
    """SPEC-T3-TRACKER-EDGE-001: 含 '→' 时，箭头两侧须均含合法时间戳。"""
    if "→" not in text:
        return False
    left, right = text.split("→", 1)
    return _is_valid_ts_token(left) and _is_valid_ts_token(right)


def _has_bare_zero(cell: str) -> str | None:
    stripped = cell.strip()
    m = re.search(r"(?<!\d)(0m|0\s*分钟)(?!\d)", stripped)
    if m and not _has_valid_arrow_timestamps(stripped):
        return m.group(1)
    return None


def validate_ledger_row(row: dict[str, str], policy_path: str | Path | None = None) -> dict[str, Any]:
    policy = load_policy(policy_path)
    errors: list[str] = []
    missing_cols = [h for h in REQUIRED_LEDGER_HEADERS if h not in row]
    if missing_cols:
        errors.append(f"缺少必需列: {missing_cols}")

    vague_words = list(policy.get("forbidden_vague_words", []))
    placeholders = list(policy.get("forbidden_active_placeholders", []))
    bare_zero_cols = set(policy.get("forbidden_bare_zero_columns", ["响应耗时", "修复耗时"]))
    auth_col_text = str(row.get("等待用户授权", ""))
    has_active_wait_claim = any(
        tok in auth_col_text
        for tok in ("SHORT_WAIT_AUTH", "LONG_SUSPEND_AWAITING_AUTH", "卡点=", "AUTH_REMINDER")
    )

    for col, val in row.items():
        text = str(val)
        for word in vague_words:
            if word in text:
                errors.append(f"列 [{col}] 命中模糊禁词: {word}")
        for ph in placeholders:
            if ph in text:
                errors.append(f"列 [{col}] 命中未生效占位符: {ph}")
        if col in bare_zero_cols:
            hit_z = _has_bare_zero(text)
            if hit_z:
                errors.append(f"列 [{col}] 命中无实测时间戳佐证的裸零占位: {hit_z}")
        elif col == "累计挂起时长" and has_active_wait_claim:
            hit_z = _has_bare_zero(text)
            if hit_z:
                errors.append(f"列 [{col}] 与等待授权实录矛盾的零挂起占位: {hit_z}")

    return {"ok": len(errors) == 0, "errors": errors}


def _split_md_cells(line: str) -> list[str]:
    parts = [c.strip() for c in line.strip().strip("|").split("|")]
    return [p.strip("`").strip() for p in parts]


def validate_ledger_markdown(md_text: str, policy_path: str | Path | None = None) -> dict[str, Any]:
    policy = load_policy(policy_path)
    errors: list[str] = []
    vague_words = list(policy.get("forbidden_vague_words", []))
    for idx, line in enumerate(md_text.splitlines(), 1):
        if "〔禁词定义〕" in line:
            continue
        for word in vague_words:
            if word in line:
                errors.append(f"L{idx} 命中模糊禁词: {word}")

    lines = md_text.splitlines()
    headers: list[str] = []
    rows: list[dict[str, str]] = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if ln.startswith("|") and i + 1 < len(lines) and set(lines[i + 1].replace("|", "").replace("-", "").replace(":", "").strip()) == set():
            cand_headers = _split_md_cells(ln)
            if "事件ID" in cand_headers or "等待用户授权" in cand_headers:
                headers = cand_headers
                i += 2
                while i < len(lines) and lines[i].strip().startswith("|"):
                    cells = _split_md_cells(lines[i])
                    if len(cells) != len(headers):
                        errors.append(f"L{i + 1} 列数不对齐: len(cells)={len(cells)} != len(headers)={len(headers)}")
                    else:
                        row = dict(zip(headers, cells))
                        rows.append(row)
                        row_chk = validate_ledger_row(row, policy_path)
                        errors.extend(row_chk["errors"])
                    i += 1
                break
        i += 1

    if not headers:
        errors.append("未找到激活台账明细表头")
    else:
        missing = [h for h in REQUIRED_LEDGER_HEADERS if h not in headers]
        if missing:
            errors.append(f"台账表头缺少必需列: {missing}")

    return {
        "ok": len(errors) == 0,
        "headers": headers,
        "row_count": len(rows),
        "rows": rows,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T3 SLA 跟踪计算与激活台账校验器")
    parser.add_argument("--event-json", default=None, help="事件 JSON 文件路径")
    parser.add_argument("--validate-ledger", default=None, help="待校验台账 Markdown 路径")
    parser.add_argument("--policy", default=None, help="策略 JSON 路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    if not args.event_json and not args.validate_ledger:
        parser.error("至少指定 --event-json 或 --validate-ledger")

    out: dict[str, Any] = {}
    ok = True
    if args.event_json:
        ev = json.loads(Path(args.event_json).read_text(encoding="utf-8"))
        out["event"] = evaluate_event(ev, args.policy)
    if args.validate_ledger:
        md = Path(args.validate_ledger).read_text(encoding="utf-8")
        rep = validate_ledger_markdown(md, args.policy)
        out["ledger"] = rep
        if not rep["ok"]:
            ok = False

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(out)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
