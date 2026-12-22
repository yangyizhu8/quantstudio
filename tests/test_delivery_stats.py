# -*- coding: utf-8 -*-
"""逐表统计与状态判定（T015；FR-006 / FR-018 / Q2 裁定）。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from quantstudio.delivery import stats as S
from quantstudio.delivery.constants import TABLE_SET_RULE, TableState


# ── 状态判定矩阵（优先级顺序）────────────────────────────────────────────────
def test_state_empty_when_no_rows_and_no_watermark():
    assert (
        S.judge_state(row_count=0, max_date=None, watermark_date=None, basis="trade_date")
        == TableState.EMPTY
    )


def test_state_missing_when_rows_but_no_watermark():
    """MISSING 是诊断价值最高的一态：增量会退化为全历史重拉（Q2 裁定的核心理由）。"""
    assert (
        S.judge_state(row_count=100, max_date="2026-10-30", watermark_date=None, basis="trade_date")
        == TableState.MISSING
    )


def test_state_unknown_basis_when_basis_missing():
    assert (
        S.judge_state(row_count=100, max_date=None, watermark_date="2026-10-30", basis="unknown")
        == TableState.UNKNOWN_BASIS
    )


def test_state_unknown_source_when_no_task_config():
    assert (
        S.judge_state(
            row_count=10,
            max_date="2026-10-30",
            watermark_date="2026-10-30",
            basis="trade_date",
            has_task_config=False,
        )
        == TableState.UNKNOWN_SOURCE
    )


@pytest.mark.parametrize(
    "max_date, watermark, expected",
    [
        ("2026-10-30", "2026-10-30", TableState.OK),
        ("2026-10-30", "2026-10-25", TableState.BEHIND),
        ("2026-10-25", "2026-10-30", TableState.AHEAD),
    ],
)
def test_state_delta_directions(max_date, watermark, expected):
    assert (
        S.judge_state(
            row_count=5, max_date=max_date, watermark_date=watermark, basis="trade_date"
        )
        == expected
    )


# ── 日期归一 ────────────────────────────────────────────────────────────────
def test_to_date_str_handles_epoch_ms_and_iso():
    epoch_ms = int(datetime(2026, 10, 30, 12, 0).timestamp() * 1000)
    assert S.to_date_str(epoch_ms) == "2026-10-30"
    assert S.to_date_str("2026-10-30T13:00:00") == "2026-10-30"
    assert S.to_date_str("2026-10-30") == "2026-10-30"
    assert S.to_date_str(None) is None


# ── 表集边界（Q2：map ∩ 实际存在）────────────────────────────────────────────
def test_select_table_set_is_intersection_and_stable_order():
    table_map = {"b": {}, "a": {}, "c": {}}
    assert S.select_table_set(table_map, {"a", "c"}) == ["a", "c"]
    assert S.select_table_set(table_map, {"z"}) == []


def test_summarize_counts_states_and_rule():
    rows = [
        {"table": "a", "state": TableState.OK, "date_basis_col": "trade_date"},
        {"table": "b", "state": TableState.EMPTY, "date_basis_col": "trade_date"},
        {"table": "c", "state": TableState.UNKNOWN_BASIS, "date_basis_col": "unknown"},
        {"table": "d", "state": TableState.MISSING, "date_basis_col": "trade_date"},
    ]
    summary = S.summarize(rows, out_of_map=["zzz"])
    assert summary["rule"] == TABLE_SET_RULE
    assert summary["count"] == 4
    assert summary["empty_count"] == 1
    assert summary["unknown_basis"] == ["c"]
    assert summary["out_of_map"] == ["zzz"]
    assert S.defect_tables(rows) == ["d"]
    assert S.can_incremental(rows) is False
    assert S.can_incremental(rows[:2]) is True


# ── 统计（注入 fake query，无需真实 duckdb）─────────────────────────────────
def _fake_query(table_rows, max_dates):
    def query(sql: str):
        if "duckdb_tables()" in sql:
            return [(name,) for name in table_rows]
        if sql.startswith("SELECT count(*)"):
            name = sql.split('FROM "')[1].rstrip('"')
            return [(table_rows[name],)]
        if sql.startswith("SELECT max("):
            name = sql.split('FROM "')[1].rstrip('"')
            return [(max_dates.get(name),)]
        raise AssertionError(f"未预期的 SQL：{sql}")

    return query


def test_collect_table_stats_uses_watermark_and_basis():
    table_map = {
        "stock_daily": {
            "source": "questdb",
            "target_table": "stock_daily",
            "freq": "daily",
            "watermark_basis": "trade_date",
            "task_name": "mcp_stock_daily",
        },
        "stock_minute": {
            "source": "questdb",
            "target_table": "stock_minute",
            "freq": "minute",
            "watermark_basis": "ingest_time",
            "task_name": "mcp_stock_minute",
        },
        "no_basis": {"source": "questdb", "freq": "daily", "task_name": None},
    }
    query = _fake_query(
        {"stock_daily": 100, "stock_minute": 5, "no_basis": 0},
        {"stock_daily": "2026-10-30", "stock_minute": "2026-10-30"},
    )
    watermark = {
        ("questdb", "stock_daily", "daily"): "2026-10-29",
        ("questdb", "stock_minute", "minute"): "2026-10-30",
    }
    rows = S.collect_table_stats(query, table_map, list(table_map), watermark)

    by_name = {r["table"]: r for r in rows}
    assert by_name["stock_daily"]["date_basis_col"] == "trade_date"
    assert by_name["stock_daily"]["state"] == TableState.BEHIND
    assert by_name["stock_minute"]["date_basis_col"] == "ingest_time"
    assert by_name["stock_minute"]["state"] == TableState.OK
    # 缺 watermark_basis ⇒ unknown，且不得输出 max_date（不猜）
    assert by_name["no_basis"]["date_basis_col"] == "unknown"
    assert by_name["no_basis"]["basis_source"] == "none"
    assert by_name["no_basis"]["max_date"] is None
    assert by_name["no_basis"]["state"] == TableState.EMPTY


def test_collect_table_stats_progress_and_estimate():
    table_map = {
        "t1": {"source": "s", "freq": "daily", "watermark_basis": "trade_date", "task_name": "x"},
    }
    seen = []
    query = _fake_query({"t1": 7}, {"t1": "2026-10-30"})
    rows = S.collect_table_stats(
        query,
        table_map,
        ["t1"],
        {},
        progress=lambda done, total, phase: seen.append((done, total, phase)),
    )
    assert seen and seen[-1][0] == 1 and "stats:1/1" in seen[-1][2]
    assert rows[0]["row_count_method"] == "exact"

# ── FR-006 v5 / FR-018 v5：真实配置形状下的表集与标签（W2 验收判据）────────────
def test_fr006v5_table_set_and_labels_on_real_config_shape(tmp_path):
    """用**真实** table_map + alignment_rules 造小库，验证：
    ① 水位体系表进四态；② map 的 passthrough 表标 NO-WATERMARK-SYSTEM；③ 假 MISSING = 0。
    """
    import duckdb

    from quantstudio.delivery.constants import (
        BASIS_SOURCE_ALIGNER,
        BASIS_SOURCE_MAP,
        BASIS_SOURCE_NONE,
        TableState,
    )
    from quantstudio.delivery.stats import (
        collect_table_stats,
        in_watermark_system,
        load_alignment_time_keys,
        load_table_map,
        resolve_basis,
        select_table_set,
    )

    repo = Path(__file__).resolve().parents[1]
    cfg = repo / "config" / "profiles" / "mcp_only"
    table_map = load_table_map(cfg / "questdb_table_map.json")
    time_keys = load_alignment_time_keys(cfg / "alignment_rules.json")

    # 造库：5 张水位表（含 3 种基准列来源）+ 2 张 map passthrough 表 + 1 张无基准水位表
    wm_tables = ["etf_daily", "stock_daily", "balance_statement", "stock_dividend", "block_trade"]
    passthrough = ["cninfo_first_rating", "cyq_chips"]
    db_path = tmp_path / "main.db"
    con = duckdb.connect(str(db_path))
    try:
        for name in wm_tables + passthrough:
            basis, _src = resolve_basis(name, table_map, time_keys)
            col = "trade_date" if basis == "unknown" else basis
            con.execute(f'CREATE TABLE "{name}"({col} BIGINT)')
            con.execute(f'INSERT INTO "{name}" VALUES (1793308800000)')
        con.execute(
            "CREATE TABLE source_watermark(source VARCHAR, table_name VARCHAR, freq VARCHAR, last_date BIGINT)"
        )
        for name in wm_tables:
            freq = "1min" if name.endswith("minutes") else "daily"
            con.execute(
                "INSERT INTO source_watermark VALUES ('mcp', ?, ?, 1793308800000)", [name, freq]
            )
    finally:
        con.close()

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        def query(sql):
            return con.execute(sql).fetchall()

        present = [r[0] for r in query("SELECT table_name FROM duckdb_tables()")]
        wm = {str(r[1]) for r in query("SELECT source, table_name, freq, last_date FROM source_watermark")}
        names = select_table_set(table_map, present, wm)
        rows = collect_table_stats(
            query, table_map, names, {("mcp", t, "daily"): "2026-10-30" for t in wm_tables},
            time_keys=time_keys, watermark_tables=wm,
        )
    finally:
        con.close()

    by_name = {r["table"]: r for r in rows}
    # ① 水位表：有基准的进四态（2026-11-02 起 block_trade 已在 alignment 声明 time_key）
    for name in ("etf_daily", "stock_daily", "balance_statement", "stock_dividend"):
        row = by_name[name]
        assert row["state"] in {TableState.OK, TableState.BEHIND, TableState.AHEAD}, row
        assert row["basis_source"] in {BASIS_SOURCE_MAP, BASIS_SOURCE_ALIGNER}
    # ①b 配置债批次后：block_trade 走 alignment 第二源，进四态、basis 非 unknown
    bt = by_name["block_trade"]
    assert bt["basis_source"] == BASIS_SOURCE_ALIGNER, bt
    assert bt["date_basis_col"] == "trade_date", bt
    assert bt["state"] in {TableState.OK, TableState.BEHIND, TableState.AHEAD}, bt
    assert bt["max_date"] is not None
    # ①c 全库不得再有 UNKNOWN-BASIS（配置债清零的结构性判据）
    assert not [r for r in rows if r["state"] == TableState.UNKNOWN_BASIS], [
        r["table"] for r in rows if r["state"] == TableState.UNKNOWN_BASIS]
    # ② passthrough：NO-WATERMARK-SYSTEM 且不输出水位
    for name in passthrough:
        row = by_name[name]
        assert row["state"] == TableState.NO_WATERMARK_SYSTEM, row
        assert row["watermark_last_date"] is None
        assert row["max_date"] is None
        assert in_watermark_system(name, table_map, wm) is False
    # ③ 假 MISSING = 0
    assert not [r for r in rows if r["state"] == TableState.MISSING]

# ── can_incremental 判据（2026-11-01 用户裁定：只由有害态驱动）──────────────
def _row(table, state, basis="time"):
    return {"table": table, "state": state, "date_basis_col": basis,
            "row_count": 1, "max_date": "2026-10-30", "watermark_last_date": "2026-10-30"}


def test_can_incremental_true_with_unknown_basis_and_behind():
    rows = [_row("a", TableState.OK), _row("b", TableState.BEHIND),
            _row("c", TableState.UNKNOWN_BASIS, basis="unknown"),
            _row("d", TableState.NO_WATERMARK_SYSTEM)]
    assert S.can_incremental(rows) is True, "BEHIND / UNKNOWN-BASIS 不得把可增量判成 False"
    assert S.attention_tables(rows), "它们应进『需关注』清单"
    assert S.reason_not_incremental(rows) == ""


def test_can_incremental_false_on_ahead():
    rows = [_row("a", TableState.AHEAD)]
    assert S.can_incremental(rows) is False
    assert "AHEAD" in S.reason_not_incremental(rows)


def test_can_incremental_false_on_missing():
    rows = [_row("a", TableState.MISSING)]
    assert S.can_incremental(rows) is False
    assert "MISSING" in S.reason_not_incremental(rows)


def test_can_incremental_true_when_only_exclusionary_states():
    rows = [_row("a", TableState.UNKNOWN_BASIS, basis="unknown"),
            _row("b", TableState.NO_WATERMARK_SYSTEM),
            _row("c", TableState.EMPTY)]
    assert S.can_incremental(rows) is True


# SPEC-T3-OBS-001 — N6 甲。真实公共入口，隔离输入，不连接采集服务。
_SYNC_IDS = (
    "C1a C1b C1c C1d C1e C2a C2b C2c C2d C3a C3b C3c C3d C4a C4b C5a "
    "C6a C6b C6c C7a B2a B2b " + " ".join("M1-%02d" % i for i in range(1, 16))
).split()
_SYNC_CLOCK = "2026-12-13T18:00:00+08:00"
_SYNC_BUDGET = dict(timeout_s=30, read_timeout_s=5, max_requests=100, max_bytes=2_000_000)


def _sync_id(case):
    return "SPEC-T3-OBS-001-" + case


def _sync_task(table="stock_daily", freq="daily", **extra):
    return dict(
        name=table,
        profile="mcp_only",
        source="mcp",
        table=table,
        freq=freq,
        generation="g1",
        cutover_id="cut1",
        tz="Asia/Shanghai",
        **extra,
    )


def _sync_test_key(t):
    return tuple(t[k] for k in ("profile", "source", "table", "freq", "generation", "cutover_id", "tz"))


def _sync_policy():
    from datetime import date, timedelta

    # Synthetic calendar A. No assertion about the real production calendar.
    start = date(2026, 11, 20)
    days = [
        (start + timedelta(days=k)).isoformat()
        for k in range(22)
        if (start + timedelta(days=k)).weekday() < 5
    ]
    return {
        "max_age_s": 600,
        "tables": {},
        "calendar": dict(
            open_days=days,
            start=days[0],
            end="2026-12-13",
            exchange="SSE",
            version="cal-a",
            trusted=True,
        ),
    }


def _sync_fixture(case):
    policy = _sync_policy()
    task = _sync_task()
    rule = dict(
        basis="time",
        publication_version="pub-a",
        requires_universe=True,
        publication={d: d + "T16:00:00+08:00" for d in policy["calendar"]["open_days"]},
    )
    facts = dict(
        evidence_id=case,
        run_id="run-1",
        observed_at="2026-12-13T17:59:59+08:00",
        scope_verified=True,
        stable=True,
        file_mtime=123,
        audit_complete=True,
        version_before="w1",
        version_after="w1",
        audit_run_id="run-1",
        result="success",
        keys_verified=True,
        scope_id="A",
        expected_scope_id="A",
        truncated=False,
        eligibility_verified=True,
        suspensions_verified=True,
        expected_keys=[("A", 1)],
        actual_keys=[("A", 1)],
    )
    local = watermark = "2026-11-20"
    if case == "C1a":
        watermark = "2026-09-03"
    elif case in ("C1b", "C1c"):
        task = _sync_task("index_daily")
        if case == "C1c":
            policy["calendar"]["trusted"] = False
    elif case in ("C1d", "C1e", "M1-09"):
        local = watermark = "2026-12-10"
        if case != "C1e":
            rule["publication"]["2026-12-11"] = "2026-12-14T12:00:00+08:00"
        else:
            facts.update(cloud_latest="2026-12-11", cloud_version="snapshot-a", cloud_comparable=True)
        if case == "M1-09":
            watermark = "2026-12-11"
    elif case.startswith("C2") or case in ("C3c", "M1-11"):
        task = _sync_task("etf_minutes" if case == "M1-11" else "stock_minutes", "1min")
        rule.update(regular_session_verified=True)
        local = "2026-11-20T15:30:00+08:00"
        watermark = "2026-11-20T15:00:00+08:00"
        if case in ("C2a", "C2b"):
            keys = [(code, n) for code in ("A", "B") for n in range(1, 241)]
            facts.update(
                session_max=watermark,
                expected_keys=keys,
                actual_keys=keys[:-30] if case == "C2a" else keys[:],
            )
            if case == "C2b":
                facts["extra_session_proof"] = "hypothetical-after-hours"
        elif case in ("C2c", "C2d"):
            facts.update(keys_verified=False)
            if case == "C2d":
                facts.update(actual_keys=[], expected_keys=[])
        elif case == "C3c":
            local = watermark = "2026-11-20T14:30:00+08:00"
        else:
            local = watermark
    elif case in ("C3a", "C3d", "M1-06"):
        watermark = None
        if case == "M1-06":
            local = None
            facts["keys_verified"] = False
    elif case == "C3b":
        local = watermark = "2026-11-19T16:05:00.123Z"
    elif case == "C5a":
        facts.pop("audit_complete")
    elif case.startswith("C6"):
        task = _sync_task("llm_text_raw_feed", passthrough=True)
        rule.update(basis="publish_time", daily_expected=False)
        watermark = None
        facts["result"] = "failed" if case == "C6b" else "empty"
        if case == "C6a":
            facts.update(independent_empty=True, transport_ok=True)
    elif case == "C7a":
        facts["suspensions_verified"] = False
    elif case == "B2a":
        policy["inventory"] = {
            "rows": [_sync_task("orphan"), _sync_task("disabled"), dict(task, generation="previous")],
            "total": 3,
        }
    elif case == "B2b":
        policy["inventory"] = {"total": 21}
    elif case == "M1-01":
        task = _sync_task("balance_statement")
        local = watermark = "2026-09-30"
        rule.update(basis="end_date", daily_expected=False)
        facts.update(
            report_period=local,
            announced_at="2026-10-29",
            revised_at="2026-11-05",
            revision_pending=True,
        )
    elif case == "M1-02":
        task = _sync_task("llm_text_events_enriched", passthrough=True)
        rule.update(basis="publish_time", daily_expected=False)
        watermark = None
        facts.update(
            event_keys=[("2026-11-20T09:00", "A"), ("2026-11-20T09:00", "Z")], revision_pending=True
        )
    elif case in ("M1-03", "M1-04", "M1-05"):
        rule.pop("basis")
        watermark = None
        if case == "M1-03":
            task = _sync_task("stock_basic")
        else:
            task = (
                _sync_task("etf_basic", dataset_kind="snapshot")
                if case == "M1-05"
                else _sync_task("dimension")
            )
            rule.update(watermark_applicable=False, time_applicable=False, daily_expected=False)
            if case == "M1-05":
                facts["snapshot_success"] = "2026-12-11"
    elif case == "M1-08":
        watermark = "not-a-date"
    elif case == "M1-12":
        facts.update(
            result="empty",
            independent_empty=True,
            transport_ok=True,
            scope_id="SSE/2026-12-12..13",
            expected_scope_id="SSE/2026-12-12..13",
            expected_keys=[],
            actual_keys=[],
            window_proven_empty=True,
        )
    if case in ("M1-10", "M1-11"):
        rule["coordinated"] = True
        if case == "M1-10":
            watermark = "2026-09-03"
        facts.update(
            gate="HELD" if case == "M1-11" else "DEFERRED",
            cycle_id="C",
            gate_cycle_id="C",
            candidate=local,
            hold_reason="fixture",
        )
    policy["tables"][task["table"]] = rule
    return task, local, watermark, facts, policy


@pytest.fixture(scope="module")
def _sync_isolated_db(tmp_path_factory):
    import duckdb
    from hashlib import sha256

    root = tmp_path_factory.mktemp("card01")
    db = root / "fixture.duckdb"
    samples = []
    marks = []
    for case in _SYNC_IDS:
        task, local, wm, _, _ = _sync_fixture(case)
        key = _sync_test_key(task)
        if local:
            samples.append((case, *key, local))
        if wm:
            marks.append((case, *key, wm))
        if case in ("C3a", "C3c"):
            for foreign in (
                dict(task, source="old"),
                dict(task, freq="tick"),
                dict(task, generation="old"),
            ):
                target = (case, *_sync_test_key(foreign), "2026-11-20T15:00:00+08:00")
                samples.append(target)
                marks.append(target)
    with duckdb.connect(str(db)) as seed:
        columns = (
            "scenario VARCHAR, profile VARCHAR, source VARCHAR, table_name VARCHAR, "
            "freq VARCHAR, generation VARCHAR, cutover_id VARCHAR, tz VARCHAR, "
        )
        seed.execute("CREATE TABLE observations (" + columns + "observed VARCHAR)")
        seed.execute("CREATE TABLE source_watermark (" + columns + "last_date VARCHAR)")
        seed.executemany("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?)", samples)
        seed.executemany("INSERT INTO source_watermark VALUES (?,?,?,?,?,?,?,?,?)", marks)

    def snapshot():
        return {x.name: sha256(x.read_bytes()).hexdigest() for x in root.iterdir()}

    before = snapshot()
    with duckdb.connect(str(db), read_only=True, config={"threads": "1"}) as conn:
        assert conn.execute("SELECT current_setting('access_mode')").fetchone()[0] == "read_only"
        yield conn
    assert snapshot() == before
    assert not Path(str(db) + ".wal").exists()


class _SyncReader:
    """Test side only: immutable snapshot, exact-key parameters, two bounded selects."""

    supports_limits = True

    def __init__(self, con, case, facts):
        self.con, self.case, self.facts = con, case, facts
        self.calls = 0
        self.in_flight = False

    def __call__(self, key, *, deadline_ns, byte_limit):
        import json
        from time import monotonic_ns

        assert deadline_ns > monotonic_ns() and byte_limit > 0
        self.calls += 1
        if self.case == "C4b":
            raise BlockingIOError("locked")
        if self.case in ("M1-13", "M1-15"):
            self.in_flight = self.case == "M1-15"
            error = TimeoutError()
            error.cancel_confirmed = not self.in_flight
            raise error
        where = (
            " WHERE scenario=? AND profile=? AND source=? AND table_name=? "
            "AND freq=? AND generation=? AND cutover_id=? AND tz=?"
        )
        args = [self.case, *key]
        data = self.con.execute(
            "SELECT observed FROM observations" + where + " LIMIT 1", args
        ).fetchall()
        wm = self.con.execute(
            "SELECT last_date FROM source_watermark" + where + " LIMIT 2", args
        ).fetchall()
        f = dict(
            self.facts,
            key=key,
            has_data=bool(data),
            db_max=data[0][0] if data else None,
            watermark=wm[0][0] if wm else None,
            watermark_count=len(wm),
        )
        if self.case == "M1-07":
            f.update(watermark=None, watermark_error="READ_ERROR")
        f["bytes_read"] = len(json.dumps(f).encode("utf8"))
        return f


@pytest.mark.parametrize("case", _SYNC_IDS, ids=_sync_id)
def test_sync_diagnosis(case, _sync_isolated_db):
    task, _, _, facts, policy = _sync_fixture(case)
    reader = _SyncReader(_sync_isolated_db, case, facts)
    tasks = [task]
    if case == "B2a":
        tasks.append(_sync_task("disabled", enabled=False))
    budget = dict(_SYNC_BUDGET)
    if case in ("M1-13", "M1-14", "M1-15"):
        tasks.append(dict(task, name="next"))
    if case == "M1-14":
        budget["max_requests"] = 1

    def drive():
        return S.diagnose_sync(tasks, read_facts=reader, as_of=_SYNC_CLOCK, policy=policy, budget=budget)

    ret = drive()
    row = ret["items"][0]
    reads = ret["reads"]
    assert row["key"] == _sync_test_key(task)
    assert reader.calls == reads["attempts"] == 1
    if case not in ("C4b", "M1-13", "M1-15"):
        assert row["identity"] is not None, row
        assert row["evidence_age_s"] == 1
    if case in ("C1a", "C1b"):
        assert row["comparison"] == ("BEHIND" if case == "C1a" else "EQUAL")
        assert row["lag_trading_days"] == 15 and row["freshness"] == "LATE"
        assert row["expected_completed_day"] == "2026-12-11"
        assert row["cloud_latest"] is None and row["health"] != "OK"
    elif case == "C1c":
        assert row["comparison"] == "EQUAL" and row["freshness"] == "UNKNOWN"
        assert row["lag_trading_days"] is None and row["health"] != "OK"
    elif case == "C1d":
        assert (row["expected_completed_day"], row["freshness"], row["lag_trading_days"]) == (
            "2026-12-10",
            "CURRENT",
            0,
        )
    elif case == "C1e":
        assert row["cloud_comparison"] == "NEWER" and row["lag_trading_days"] == 1
    elif case.startswith("C2"):
        assert "15:30:00" in row["db_max_raw"]
        assert row["outside_session"] == "OUTSIDE_SESSION_REVIEW"
        assert row["health"] != "OK"
        if case in ("C2a", "C2b"):
            assert "15:00:00" in row["session_max"]
            assert row["coverage"] == ("GAP" if case == "C2a" else "COMPLETE")
            assert row["missing_keys"] == (30 if case == "C2a" else 0)
        else:
            assert row["session_max"] is None and row["coverage"] == "UNKNOWN"
            assert row["comparison"] == "UNKNOWN" and row["freshness"] == "UNKNOWN"
    elif case in ("C3a", "C3d"):
        assert row["comparison"] == "MISSING" and row["committed_watermark"] is None
    elif case == "C3b":
        assert row["db_max_raw"] == "2026-11-20T00:05:00.123000+08:00"
        assert row["comparison"] == "EQUAL"
    elif case == "C3c":
        assert row["session_max"] == "2026-11-20T14:30:00+08:00"
        assert row["comparison"] == "EQUAL"
    elif case == "C4a":
        assert ret["items"] == drive()["items"]
        assert row["identity"][1] == _sync_test_key(task)
    elif case == "C4b":
        assert row["identity"] is None and row["health"] == "UNKNOWN"
        assert reads["stopped"] == "UNAVAILABLE"
    elif case == "C5a":
        assert row["audit_complete"] is None and row["comparison"] == "EQUAL"
        assert "AUDIT_INCOMPLETE" in row["reason_codes"]
    elif case.startswith("C6"):
        assert (
            row["empty_status"] == dict(C6a="VERIFIED_EMPTY", C6b="FAILED", C6c="EMPTY_UNVERIFIED")[case]
        )
        assert row["comparison"] == "NOT_APPLICABLE"
        assert row["coverage"] == "UNKNOWN"
    elif case == "C7a":
        assert row["coverage"] == "UNKNOWN" and row["health"] != "OK"
    elif case == "B2a":
        assert [r["status"] for r in ret["scope"]["watermarks"]] == [
            "ORPHAN",
            "DISABLED_ONLY",
            "OLD_GENERATION",
        ]
    elif case == "B2b":
        assert ret["scope"]["inventory_status"] == "UNRESOLVED"
        assert ret["scope"]["inventory_total"] == 21 and not ret["scope"]["watermarks"]
    elif case == "M1-01":
        assert row["business_basis"] == "end_date" and row["comparison"] == "EQUAL"
        assert (row["report_period"], row["announced_at"], row["revised_at"]) == (
            "2026-09-30",
            "2026-10-29",
            "2026-11-05",
        )
        assert row["coverage"] == "UNKNOWN" and row["health"] != "OK"
    elif case == "M1-02":
        assert row["business_basis"] == "publish_time" and len(set(row["event_keys"])) == 2
        assert row["comparison"] == row["freshness"] == "NOT_APPLICABLE"
        assert row["revision_pending"] and row["coverage"] == "UNKNOWN"
    elif case == "M1-03":
        assert row["business_basis"] == row["freshness"] == row["comparison"] == "UNKNOWN"
        assert row["db_max_raw"] is None
    elif case in ("M1-04", "M1-05"):
        assert row["comparison"] == row["freshness"] == "NOT_APPLICABLE"
        assert row["db_max_raw"] is None
        assert row["snapshot_success"] == ("2026-12-11" if case == "M1-05" else None)
    elif case == "M1-06":
        assert row["comparison"] == "EMPTY" and row["coverage"] == "UNKNOWN"
    elif case in ("M1-07", "M1-08"):
        assert row["comparison"] == "UNKNOWN" and row["committed_watermark"] is None
        assert row["db_max_raw"] == "2026-11-20"
        assert ("READ_ERROR" if case == "M1-07" else "INVALID_VALUE") in row["reason_codes"]
    elif case == "M1-09":
        assert row["comparison"] == "AHEAD" and row["freshness"] == "CURRENT"
        assert row["health"] != "OK"
    elif case in ("M1-10", "M1-11"):
        assert row["quality_gate"] == ("DEFERRED" if case == "M1-10" else "HELD")
        assert row["comparison"] == ("BEHIND" if case == "M1-10" else "EQUAL")
        assert row["candidate"] == facts["candidate"] and row["cycle_id"] == "C"
        assert row["health"] != "OK" and row["hold_reason"] == "fixture"
    elif case == "M1-12":
        assert row["empty_status"] == "VERIFIED_EMPTY" and row["coverage"] == "COMPLETE"
        assert row["comparison"] == "EQUAL" and row["db_max_raw"] == "2026-11-20"
    elif case in ("M1-13", "M1-14", "M1-15"):
        assert reads["unvisited"] == 1 and ret["items"][1]["health"] == "UNKNOWN"
        if case == "M1-14":
            assert reads["stopped"] == "BUDGET_EXCEEDED"
        else:
            assert reads["stopped"] == "TIMEOUT"
            assert reads["cancel_confirmed"] is (case == "M1-13")
            if case == "M1-15":
                assert "IN_FLIGHT_UNKNOWN" in row["reason_codes"]
                assert drive()["reads"]["attempts"] == 0 and reader.calls == 1
                # The test double only models this condition. No background query was started.
                reader.in_flight = False
    else:
        pytest.fail(case)


@pytest.mark.parametrize("tag", ["scope-and-overhead"], ids=_sync_id)
def test_sync_config_and_preloaded_cost(tag):
    import json
    import os
    import time
    import tracemalloc
    from collections import Counter

    cfg = Path(__file__).resolve().parents[1] / "config/profiles/mcp_only"
    raw = json.loads((cfg / "collector_tasks.json").read_text(encoding="utf-8-sig"))["tasks"]
    # Only pass an explicitly projected, non-sensitive task inventory to the API.
    tasks = [
        dict(
            {
                k: v
                for k, v in t.items()
                if k
                in ("name", "source", "freq", "table", "enabled", "mode", "dataset_kind", "passthrough")
            },
            profile="mcp_only",
            generation="g1",
            cutover_id="cut1",
            tz="Asia/Shanghai",
        )
        for t in raw
    ]
    aliases = dict(
        index_constituents="index_weight",
        balance_statement="stock_balancesheet",
        cashflow_statement="stock_cashflow",
        stock_daily_valuation="stock_daily_basic",
        fin_indicator="stock_fina_indicator",
        income_statement="stock_income",
        industry_classification="sw_classify",
        trade_calendar="trade_cal",
        stock_dividend="stock_dividend_full",
        stock_float_share="stock_daily_basic",
    )
    policy = _sync_policy()
    # Independent, synthetic source list for the unmatched branch. Actual 109-table
    # reconciliation is checked against the approved local scope evidence outside pytest.
    sources = {aliases.get(t["table"], t["table"]) for t in tasks}
    policy.update(aliases=aliases, cloud_tables=sources | {"unmapped_fixture"})
    policy["tables"] = {t["table"]: {} for t in tasks}
    prefetched = {
        _sync_test_key(t): dict(
            key=_sync_test_key(t),
            evidence_id="prefetched",
            observed_at=_SYNC_CLOCK,
            stable=True,
            version_before="v",
            version_after="v",
            scope_verified=True,
            watermark_count=0,
        )
        for t in tasks
    }
    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    try:
        start = time.monotonic_ns()
        ret = S.diagnose_sync(
            tasks,
            read_facts=prefetched,
            policy=policy,
            as_of=_SYNC_CLOCK,
            budget=dict(_SYNC_BUDGET, max_requests=len(tasks) + 1),
        )
        elapsed = time.monotonic_ns() - start
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        if not was_tracing:
            tracemalloc.stop()
    rows = {x["source_table"]: x for x in ret["scope"]["by_source"]}
    assert rows["unmapped_fixture"]["state"] == "NO_DIRECT_TASK"
    assert set(rows["stock_daily_basic"]["targets"]) == {"stock_float_share", "stock_daily_valuation"}
    # [SDD-EXEMPT: eb25b467 存量测试自引入即与仓库配置漂移，按现行 SPEC-T3-OBS-001 纯测试同步，无配置或生产行为变化]
    etf_tasks = [t for t in tasks if t["table"] == "etf_daily"]
    assert any(t["name"] == "mcp_etf_daily" and t.get("mode") != "full_range" for t in etf_tasks)
    assert Counter(rows["etf_daily"]["tasks"]) == Counter(t["name"] for t in etf_tasks)
    assert Counter(rows["etf_daily"]["temporary_full"]) == Counter(
        t["name"] for t in etf_tasks if t.get("mode") == "full_range"
    )

    # 真实清单可能没有临时任务，在计时和内存采样结束后独立验证两类任务。
    regular = _sync_task("etf_daily")
    backfill = dict(regular, name="fixture_etf_backfill", mode="full_range")
    fixture_policy = _sync_policy()
    fixture_policy["tables"] = {"etf_daily": {}}
    fixture = S.diagnose_sync(
        [regular, backfill],
        read_facts={},
        policy=fixture_policy,
        as_of=_SYNC_CLOCK,
        budget=dict(_SYNC_BUDGET),
    )
    (etf_row,) = fixture["scope"]["by_source"]
    assert etf_row["source_table"] == "etf_daily"
    assert Counter(etf_row["tasks"]) == Counter(["etf_daily", "fixture_etf_backfill"])
    assert etf_row["temporary_full"] == ["fixture_etf_backfill"]
    assert "etf_daily" not in etf_row["temporary_full"]
    assert Counter(t["name"] for t in tasks) == Counter(x["task"] for x in ret["items"])
    assert len(rows) == len(sources) + 1
    assert ret["reads"]["attempts"] == sum(t.get("enabled", True) for t in tasks)
    assert ret["reads"]["stopped"] is None
    assert all(r["health"] != "OK" for r in ret["items"])
    metrics = dict(
        input_tasks=len(tasks),
        enabled=ret["reads"]["attempts"],
        source_names=len(sources),
        elapsed_ns=elapsed,
        peak_python_bytes=peak,
        clock="monotonic_ns",
        scope="preloaded facts only; not production reader performance",
    )
    if os.environ.get("QS01_PROOF"):
        p = Path(os.environ["QS01_PROOF"])
        assert p.parent == Path(os.environ["QUANTSTUDIO_DATA_ROOT"]).parent
        with p.open("x", encoding="utf8") as out:
            json.dump(metrics, out)


@pytest.mark.parametrize("tag", ["reachable-and-read-only"], ids=_sync_id)
def test_sync_public_entry_boundaries(tag, monkeypatch):
    import ast
    import builtins
    import io
    import os
    import socket
    import sqlite3
    import sys
    import duckdb
    import inspect

    assert S.diagnose_sync.__module__ == "quantstudio.delivery.stats"
    # The verification launcher intercepts the import-time loader before package import.
    if os.environ.get("QS01_PROOF"):
        stub = sys.modules["quantstudio._secrets"]
        assert stub.load_secrets_env.__name__ == "no_credentials"
        assert not getattr(stub, "__file__", None)
        assert "tests.conftest" not in sys.modules
    tree = ast.parse(inspect.getsource(S))
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    forbidden = {
        "load_watermark_rows",
        "to_date_str",
        "collect_table_stats",
        "judge_state",
        "can_incremental",
        "load_last_sync",
        "batch_checkpoint_load",
        "advance_watermark",
        "execute",
        "connect",
        "write",
        "open",
        "write_bytes",
        "write_text",
        "unlink",
    }
    queue = ["diagnose_sync"]
    visited = set()
    while queue:
        fn = queue.pop()
        if fn in visited:
            continue
        visited.add(fn)
        for n in ast.walk(funcs[fn]):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                assert "pipeline" not in ast.unparse(n)
            if isinstance(n, ast.Call):
                name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
                assert name not in forbidden
                if name in funcs:
                    queue.append(name)
    assert "_sync_diagnose_one" in visited

    def forbidden_io(*a, **kw):
        pytest.fail("unexpected side effect in public diagnostic path")

    task, local, wm, f, policy = _sync_fixture("C1b")
    key = _sync_test_key(task)
    f.update(key=key, db_max=local, watermark_count=1, watermark=wm, has_data=True)
    with monkeypatch.context() as patch:
        for obj, attr in [
            (builtins, "open"),
            (io, "open"),
            (os, "open"),
            (os, "remove"),
            (os, "rename"),
            (os, "replace"),
            (socket, "create_connection"),
            (sqlite3, "connect"),
            (duckdb, "connect"),
        ]:
            patch.setattr(obj, attr, forbidden_io)
        result = S.diagnose_sync(
            [task], read_facts={key: f}, as_of=_SYNC_CLOCK, budget=_SYNC_BUDGET, policy=policy
        )
        assert result["items"][0]["comparison"] == "EQUAL"


@pytest.mark.parametrize(
    "case",
    [
        "bytes",
        "uncapable",
        "invalid",
        "drift",
        "stale",
        "foreign",
        "calendar-boundary",
        "local-ahead",
        "extra-previous",
        "bad-empty",
        "audit-binding",
        "success",
        "disconnect",
        "old-version",
        "unverified-date",
    ],
    ids=_sync_id,
)
def test_sync_guards(case):
    task, local, wm, f, policy = _sync_fixture("C1b")
    key = _sync_test_key(task)
    f.update(
        key=key,
        db_max="2026-12-11",
        watermark_count=1,
        watermark="2026-12-11",
        has_data=True,
        cloud_version="snapshot",
        cloud_latest="2026-12-11",
        cloud_comparable=True,
    )
    kwargs = {
        "tasks": [task],
        "read_facts": {key: f},
        "as_of": _SYNC_CLOCK,
        "policy": policy,
        "budget": dict(_SYNC_BUDGET),
    }
    if case == "invalid":
        for k, v in (
            ("timeout_s", float("nan")),
            ("read_timeout_s", float("inf")),
            ("max_bytes", -1),
            ("max_requests", True),
            ("max_requests", 0),
        ):
            kwargs["budget"] = dict(_SYNC_BUDGET, **{k: v})
            with pytest.raises(ValueError):
                S.diagnose_sync(**kwargs)
        return
    if case == "bytes":
        kwargs["budget"]["max_bytes"] = 1
        kwargs["tasks"].append(task.copy())
    elif case == "uncapable":
        kwargs["read_facts"] = lambda *a, **kw: pytest.fail("unbounded reader used")
    elif case == "drift":
        f["version_after"] = "changed"
    elif case == "stale":
        f["observed_at"] = "2026-12-12T00:00:00+08:00"
    elif case == "foreign":
        f["key"] = _sync_test_key(dict(task, generation="g2"))
    elif case == "calendar-boundary":
        policy["tables"]["index_daily"]["publication"]["2026-12-11"] = _SYNC_CLOCK
    elif case == "local-ahead":
        f["db_max"] = "2026-12-14"
    elif case == "extra-previous":
        kwargs["tasks"] = [dict(task, freq="1min")]
        policy["tables"]["index_daily"]["regular_session_verified"] = True
        f.update(
            db_max="2026-12-11T15:30:00+08:00",
            session_max="2026-12-10T15:00:00+08:00",
            key=_sync_test_key(kwargs["tasks"][0]),
        )
        kwargs["read_facts"] = {f["key"]: f}
    elif case == "bad-empty":
        f.update(result="empty", transport_ok=True, independent_empty=True)
    elif case == "audit-binding":
        f.pop("audit_run_id")
    elif case == "disconnect":

        def fail_reader(*a, **kw):
            raise ConnectionError()

        fail_reader.supports_limits = True
        kwargs["read_facts"] = fail_reader
    elif case == "old-version":
        f.pop("version_before")
        f.pop("version_after")
    elif case == "unverified-date":
        f["db_max"] = "2026-12-11T00:00:00"
    ret = S.diagnose_sync(**kwargs)
    row = ret["items"][0]
    if case in ("calendar-boundary", "success"):
        assert row["health"] == "OK" and row["lag_trading_days"] == 0
        return
    assert row["health"] != "OK"
    if case == "bytes":
        assert ret["reads"]["stopped"] == "BUDGET_EXCEEDED" and ret["reads"]["attempts"] == 1
    elif case in ("uncapable", "disconnect"):
        assert ret["reads"]["stopped"] == "UNAVAILABLE"
        assert ret["reads"]["attempts"] == (0 if case == "uncapable" else 1)
    elif case in ("old-version", "drift", "foreign"):
        assert row["identity"] is None
    elif case == "local-ahead":
        assert row["freshness"] == "UNKNOWN" and row["lag_trading_days"] is None
    elif case == "extra-previous":
        assert row["session_max"] is None
    elif case == "bad-empty":
        assert row["coverage"] != "COMPLETE"
    elif case == "stale":
        assert row["evidence_state"] == "STALE"
    elif case == "audit-binding":
        assert row["audit_complete"] is None
    elif case == "unverified-date":
        assert "INVALID_VALUE" in row["reason_codes"]


@pytest.mark.parametrize(
    "case",
    [
        "epoch",
        "duplicate-key",
        "same-size-swap",
        "no-calendar",
        "unbound-generation",
        "basis-conflict",
        "unmetered",
        "request-model",
        "wrong-cycle",
        "wrong-frequency",
        "reader-overrun",
        "deadline",
        "run-mismatch",
        "wrong-empty-version",
        "truncated",
    ],
    ids=_sync_id,
)
def test_sync_evidence_integrity(case, monkeypatch):
    import time

    task, _, _, facts, policy = _sync_fixture("C1b")
    rule = policy["tables"][task["table"]]
    f = dict(
        facts,
        has_data=True,
        db_max="2026-12-11",
        watermark="2026-12-11",
        watermark_count=1,
        cloud_version="test-snapshot",
        cloud_comparable=True,
        cloud_latest="2026-12-11",
    )
    if case == "epoch":
        for k in ("db_max", "watermark", "cloud_latest"):
            f[k] = int(datetime.fromisoformat("2026-12-11T00:00:00.123+08:00").timestamp() * 1000)
            rule[k + "_unit"] = "ms"
    elif case == "duplicate-key":
        f["actual_keys"] = [("A", 1), ("A", 1)]
    elif case == "same-size-swap":
        f["actual_keys"] = [("B", 1)]
    elif case == "no-calendar":
        policy["calendar"]["trusted"] = False
    elif case == "unbound-generation":
        rule["generation_required"] = True
        task.pop("cutover_id")
    elif case == "basis-conflict":
        policy["time_keys"] = {task["table"]: "other_time"}
    elif case == "wrong-cycle":
        f.update(cycle_id="active", gate_cycle_id="old", gate="PASSED")
    elif case == "wrong-frequency":
        f["key"] = _sync_test_key(dict(task, freq="1min"))
    elif case == "run-mismatch":
        f["expected_run_id"] = "different-run"
    elif case == "wrong-empty-version":
        f.update(result="empty", independent_empty=True, transport_ok=True, expected_scope_id="B")
    elif case == "truncated":
        f["truncated"] = True

    key = tuple(
        task.get(k) for k in ("profile", "source", "table", "freq", "generation", "cutover_id", "tz")
    )
    f.setdefault("key", key)
    reader = {key: f}
    calls = []
    if case in ("unmetered", "reader-overrun", "deadline", "request-model"):
        ticks = [100]
        monkeypatch.setattr(time, "monotonic_ns", lambda: ticks[0])

        def bounded(k, *, deadline_ns, byte_limit):
            calls.append(k)
            assert deadline_ns == 100 + 5_000_000_000
            assert byte_limit == _SYNC_BUDGET["max_bytes"]
            if case == "unmetered":
                return f
            if case == "deadline":
                ticks[0] = deadline_ns
            return dict(f, bytes_read=byte_limit + 1 if case == "reader-overrun" else 15)

        bounded.supports_limits = True
        reader = bounded
    output = S.diagnose_sync(
        [task], read_facts=reader, as_of=_SYNC_CLOCK, policy=policy, budget=_SYNC_BUDGET
    )
    row = output["items"][0]
    if case in ("epoch", "request-model"):
        assert row["health"] == "OK"
        if case == "epoch":
            assert row["db_max_raw"] == "2026-12-11T00:00:00.123000+08:00"
        else:
            assert calls == [key] and output["reads"]["bytes_read"] == 15
        return
    assert row["health"] != "OK"
    if case in ("duplicate-key", "same-size-swap"):
        assert row["coverage"] == "GAP"
    elif case in ("no-calendar", "truncated"):
        assert row["coverage"] == "UNKNOWN"
    elif case == "basis-conflict":
        assert "BASIS_CONFLICT" in row["reason_codes"] and row["session_max"] is None
    elif case in ("wrong-frequency", "run-mismatch", "unbound-generation"):
        assert row["identity"] is None
    elif case == "wrong-cycle":
        assert row["quality_gate"] == "UNKNOWN"
    elif case == "wrong-empty-version":
        assert row["empty_status"] == "EMPTY_UNVERIFIED"
    elif case == "deadline":
        assert output["reads"]["stopped"] == "TIMEOUT" and calls == [key]
    elif case == "reader-overrun":
        assert output["reads"]["stopped"] == "BUDGET_EXCEEDED"
    elif case == "unmetered":
        assert output["reads"]["bytes_read"] is None and output["reads"]["stopped"] == "UNAVAILABLE"
