# -*- coding: utf-8 -*-
"""Item 172 e6391/e6469 T1-B hardening L2-Lite regressions (W-02/W-03/W-04/W-06).

All fixtures are synthetic under pytest tmp_path; no production DB / real frozen
slice / network / platform is touched. Dirty-slice adversarial cases exercise
the W-02 data precheck, W-03 explicit PIT db_path, W-04 suite param contract and
W-06 symlink/reparse/git-tree/worktree fail-closed defenses.
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import time
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.item172_c2_p0 import test_item172_t1_acceptance as T1

REPO = T1.REPO
SUITE_PATH = T1.SUITE_PATH
ACC = T1.ACC
PYTHON = sys.executable


# ---------------------------------------------------------------------------
# Synthetic 13-table DuckDB slice builder (fast, fully local)
# ---------------------------------------------------------------------------


def _ms(day: date) -> int:
    dt = datetime(day.year, day.month, day.day, tzinfo=timezone(timedelta(hours=8)))
    return int(dt.timestamp()) * 1000


def _open_days() -> tuple[list[date], list[date]]:
    win_start, win_end = date(2026, 7, 1), date(2026, 7, 31)
    window_days: list[date] = []
    cur = win_start
    while cur <= win_end:
        if cur.weekday() < 5:
            window_days.append(cur)
        cur += timedelta(days=1)
    warmup_days: list[date] = []
    cur = win_start - timedelta(days=1)
    while len(warmup_days) < 260:
        if cur.weekday() < 5:
            warmup_days.append(cur)
        cur -= timedelta(days=1)
    warmup_days.reverse()
    return warmup_days, window_days


def _create_base_db(db_path: Path, *, calendar_warmup: int = 260,
                    etf_warmup_limit: int | None = None) -> None:
    import duckdb

    warmup_days, window_days = _open_days()
    all_days = warmup_days + window_days
    all_ms = [_ms(d) for d in all_days]
    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    try:
        con.execute(
            "CREATE TABLE trade_calendar (cal_date BIGINT, is_open BOOLEAN, exchange VARCHAR)"
        )
        cal_days = warmup_days[-calendar_warmup:] + window_days if calendar_warmup > 0 else window_days
        con.executemany(
            "INSERT INTO trade_calendar VALUES (?, ?, ?)",
            [(_ms(d), True, "SSE") for d in cal_days],
        )
        con.execute(
            "CREATE TABLE stock_daily (code VARCHAR, time BIGINT, open DOUBLE, high DOUBLE, "
            "low DOUBLE, close DOUBLE, preClose DOUBLE, suspendFlag INTEGER, volume DOUBLE, "
            "amount DOUBLE, pctChg DOUBLE, close_front DOUBLE, open_front DOUBLE, "
            "high_front DOUBLE, low_front DOUBLE)"
        )
        con.executemany(
            "INSERT INTO stock_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [("000001", ms, 10.0, 10.5, 9.8, 10.2, 10.0, 0, 1000.0, 10000.0, 2.0,
              10.2, 10.0, 10.5, 9.8) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE etf_daily (code VARCHAR, time BIGINT, open DOUBLE, high DOUBLE, "
            "low DOUBLE, close DOUBLE, preClose DOUBLE, volume DOUBLE, amount DOUBLE, "
            "pctChg DOUBLE, close_front DOUBLE, open_front DOUBLE, high_front DOUBLE, "
            "low_front DOUBLE)"
        )
        etf_days = warmup_days + window_days
        if etf_warmup_limit is not None:
            etf_days = warmup_days[-etf_warmup_limit:] + window_days
        etf_ms = [_ms(d) for d in etf_days]
        con.executemany(
            "INSERT INTO etf_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [("510300", ms, 4.0, 4.1, 3.9, 4.05, 4.0, 1000.0, 4000.0, 1.25,
              4.05, 4.0, 4.1, 3.9) for ms in etf_ms],
        )
        con.execute(
            "CREATE TABLE index_daily (code VARCHAR, time BIGINT, open DOUBLE, "
            "high DOUBLE, low DOUBLE, close DOUBLE)"
        )
        con.executemany(
            "INSERT INTO index_daily VALUES (?,?,?,?,?,?)",
            [("000300", ms, 4000.0, 4010.0, 3990.0, 4005.0) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE stock_basic (code VARCHAR, name VARCHAR, list_date BIGINT, "
            "delist_date BIGINT, list_status VARCHAR, exchange VARCHAR)"
        )
        con.execute(
            "INSERT INTO stock_basic VALUES ('000001','PINGAN',?,NULL,'L','SZ')",
            [_ms(date(1991, 4, 3))],
        )
        con.execute(
            "CREATE TABLE etf_basic (code VARCHAR, name VARCHAR, list_date BIGINT, "
            "delist_date BIGINT, exchange VARCHAR, status VARCHAR)"
        )
        con.execute(
            "INSERT INTO etf_basic VALUES ('510300','HS300ETF',?,NULL,'SH','L')",
            [_ms(date(2012, 5, 28))],
        )
        con.execute(
            "CREATE TABLE stock_daily_valuation (code VARCHAR, time BIGINT, circ_mv DOUBLE, "
            "total_mv DOUBLE, pe_ttm DOUBLE, pb DOUBLE, free_share DOUBLE, turnover_rate DOUBLE)"
        )
        con.executemany(
            "INSERT INTO stock_daily_valuation VALUES (?,?,?,?,?,?,?,?)",
            [("000001", ms, 1000.0, 2000.0, 8.0, 1.0, 100.0, 1.5) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE stock_float_share (code VARCHAR, end_date BIGINT, ann_date BIGINT, "
            "free_share DOUBLE, total_share DOUBLE, circ_mv DOUBLE, total_mv DOUBLE)"
        )
        con.execute(
            "INSERT INTO stock_float_share VALUES ('000001',?,?,100.0,200.0,1000.0,2000.0)",
            [_ms(date(2026, 6, 30)), _ms(date(2026, 7, 10))],
        )
        con.execute(
            "CREATE TABLE fin_indicator (code VARCHAR, ann_date BIGINT, end_date BIGINT, "
            "eps DOUBLE, bps DOUBLE, roe DOUBLE)"
        )
        con.execute(
            "INSERT INTO fin_indicator VALUES ('000001',?,?,1.2,15.0,8.0)",
            [_ms(date(2026, 4, 30)), _ms(date(2026, 3, 31))],
        )
        con.execute(
            "CREATE TABLE stock_namechange (code VARCHAR, change_date BIGINT, "
            "name_before VARCHAR, name_after VARCHAR, status_after VARCHAR)"
        )
        con.execute(
            "INSERT INTO stock_namechange VALUES ('000001',?,'OLD','NEW','NORMAL')",
            [_ms(date(2020, 1, 2))],
        )
        con.execute(
            "CREATE TABLE stock_delist (code VARCHAR, list_date BIGINT, "
            "delist_date BIGINT, market VARCHAR)"
        )
        con.execute(
            "CREATE TABLE stock_dividend (code VARCHAR, ex_date BIGINT, "
            "cash_div_before_tax DOUBLE, cash_div_after_tax DOUBLE, "
            "cash_div DOUBLE, stk_div DOUBLE)"
        )
        con.execute(
            "INSERT INTO stock_dividend VALUES ('000001',?,0.1,0.09,0.1,0.0)",
            [_ms(date(2026, 7, 10))],
        )
        con.execute(
            "CREATE TABLE etf_dividend (code VARCHAR, ex_date BIGINT, "
            "div_cash DOUBLE, div_proc VARCHAR)"
        )
        con.execute(
            "INSERT INTO etf_dividend VALUES ('510300',?,0.05,'实施')",
            [_ms(date(2026, 7, 10))],
        )
    finally:
        con.close()


def _write_manifest(sdir: Path, suite: dict, raw: bytes, mutate=None) -> None:
    manifest = {
        "schema_version": "item172_frozen_slice_v1",
        "backup_id": "synth-hardening-slice-001",
        "source": "waterline-zero-lock-frozen-slice",
        "captured_at": "2026-12-30T00:00:00Z",
        "wal_closed": True,
        "db_file": "quantstudio.db",
        "db_bytes": len(raw),
        "db_sha256": ACC._sha256_bytes(raw),
        "window": copy.deepcopy(suite["window"]),
        "calendar_sha256": "c" * 64,
        "per_table_sha256": {"daily_bars": "e" * 64},
        "adjustment": suite["adjustment"],
        "adjustment_anchor": {
            "mode": "rolling_latest_factor_snapshot",
            "anchor_date": "2026-07-31",
            "factor_snapshot_sha256": "f" * 64,
            "per_code_anchor_verified": True,
        },
        "notes": "synthetic P0_SYNTHETIC_SMOKE slice for hardening tests only",
    }
    if mutate is not None:
        mutate(manifest)
    T1.write_lf(sdir / "frozen_slice.json", json.dumps(manifest, ensure_ascii=False, indent=2))


def make_slice(tmp_path: Path, suite: dict, name: str = "slice", *, sql=(),
               manifest_mutate=None, db_bytes=None, calendar_warmup: int = 260,
               etf_warmup_limit: int | None = None) -> Path:
    sdir = tmp_path / name
    sdir.mkdir(parents=True, exist_ok=True)
    db = sdir / "quantstudio.db"
    if db_bytes is not None:
        db.write_bytes(db_bytes)
    else:
        _create_base_db(db, calendar_warmup=calendar_warmup, etf_warmup_limit=etf_warmup_limit)
        if sql:
            import duckdb

            con = duckdb.connect(str(db))
            try:
                for stmt in sql:
                    con.execute(stmt)
            finally:
                con.close()
    raw = db.read_bytes()
    _write_manifest(sdir, suite, raw, manifest_mutate)
    return sdir


def _expect_invalid(sdir: Path, suite: dict, token: str):
    with pytest.raises(ACC.InputError) as exc:
        ACC.validate_shadow_slice(str(sdir), suite, REPO, [REPO], {})
    msg = str(exc.value)
    assert msg.startswith("SHADOW_SLICE_INVALID:"), msg
    assert token in msg, msg
    return msg


# ---------------------------------------------------------------------------
# W-02 valid baseline + dirty slice adversarial
# ---------------------------------------------------------------------------


def test_w02_valid_synthetic_slice_passes_with_data_validation(tmp_path):
    suite = T1.base_suite()
    t0 = time.time()
    sdir = make_slice(tmp_path, suite)
    elapsed = time.time() - t0
    assert elapsed < 5.0
    meta = ACC.validate_shadow_slice(str(sdir), suite, REPO, [REPO], {})
    assert meta["provided"] is True
    dv = meta["data_validation"]
    assert dv["tables"] == 13
    assert dv["window_open_days"] == 23
    assert dv["warmup_open_days"] == 260
    assert dv["benchmark_days"] == 283  # 260 warmup + 23 window open days in synthetic slice
    assert dv["duplicates"] == 0


@pytest.mark.parametrize("table", ["etf_dividend", "stock_dividend", "trade_calendar"])
def test_w02_missing_core_table_rejected(tmp_path, table):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name=f"missing_{table}",
                      sql=[f'DROP TABLE "{table}"'])
    _expect_invalid(sdir, suite, f"SLICE_TABLE_MISSING:{table}")


@pytest.mark.parametrize("sql,table,col", [
    ("ALTER TABLE stock_daily DROP COLUMN close_front", "stock_daily", "close_front"),
    ("ALTER TABLE etf_dividend DROP COLUMN div_cash", "etf_dividend", "div_cash"),
])
def test_w02_missing_key_column_rejected(tmp_path, sql, table, col):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name=f"missing_col_{table}", sql=[sql])
    _expect_invalid(sdir, suite, f"SLICE_COLUMN_MISSING:{table}:{col}")


def test_w02_insufficient_calendar_warmup_rejected(tmp_path):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="short_cal", calendar_warmup=100)
    _expect_invalid(sdir, suite, "SLICE_CALENDAR_WARMUP_INSUFFICIENT")


def test_w02_etf_short_warmup_rejected(tmp_path):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="short_etf", etf_warmup_limit=200)
    msg = _expect_invalid(sdir, suite, "SLICE_WARMUP_INSUFFICIENT:etf_daily:510300:200")
    assert "253" not in msg  # reason token carries actual count


def test_w02_benchmark_missing_rejected(tmp_path):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="no_bench",
                      sql=["DELETE FROM index_daily WHERE code = '000300'"])
    _expect_invalid(sdir, suite, "SLICE_BENCHMARK_COVERAGE_MISSING:000300:")


def test_w02_benchmark_missing_days_rejected(tmp_path):
    suite = T1.base_suite()
    warmup_days, window_days = _open_days()
    target_ms = _ms(window_days[5])
    sdir = make_slice(tmp_path, suite, name="bench_gap",
                      sql=[f"DELETE FROM index_daily WHERE time = {target_ms}"])
    _expect_invalid(sdir, suite, "SLICE_BENCHMARK_COVERAGE_MISSING:000300:1")


def test_w02_window_missing_day_rejected(tmp_path):
    suite = T1.base_suite()
    _warmup_days, window_days = _open_days()
    target_ms = _ms(window_days[3])
    sdir = make_slice(tmp_path, suite, name="window_gap",
                      sql=[f"DELETE FROM stock_daily WHERE time = {target_ms}"])
    _expect_invalid(sdir, suite, "SLICE_WINDOW_COVERAGE_MISSING:stock_daily:1")


def test_w02_valuation_and_etf_window_missing_rejected(tmp_path):
    suite = T1.base_suite()
    _warmup_days, window_days = _open_days()
    target_ms = _ms(window_days[4])
    sdir = make_slice(
        tmp_path, suite, name="val_etf_gap",
        sql=[
            f"DELETE FROM stock_daily_valuation WHERE time = {target_ms}",
            f"DELETE FROM etf_daily WHERE time = {target_ms}",
        ],
    )
    msg = _expect_invalid(sdir, suite, "SLICE_WINDOW_COVERAGE_MISSING:stock_daily_valuation:1")
    assert "SLICE_WINDOW_COVERAGE_MISSING:etf_daily:1" in msg


def test_w02_duplicate_key_rejected(tmp_path):
    suite = T1.base_suite()
    _warmup_days, window_days = _open_days()
    target_ms = _ms(window_days[0])
    sdir = make_slice(
        tmp_path, suite, name="dup_key",
        sql=[
            "INSERT INTO stock_daily SELECT * FROM stock_daily "
            f"WHERE code = '000001' AND time = {target_ms}"
        ],
    )
    _expect_invalid(sdir, suite, "SLICE_DUPLICATE_KEY:stock_daily")


def test_w02_calendar_complete_but_warmup_missing_one_day_rejected(tmp_path):
    """Power-loss / disorder case: calendar full, stock_daily missing one warmup day."""
    suite = T1.base_suite()
    warmup_days, _window_days = _open_days()
    target_ms = _ms(warmup_days[17])
    sdir = make_slice(tmp_path, suite, name="warmup_gap",
                      sql=[f"DELETE FROM stock_daily WHERE time = {target_ms}"])
    _expect_invalid(sdir, suite, "SLICE_WARMUP_INSUFFICIENT:stock_daily:1")


# ---------------------------------------------------------------------------
# W-03 explicit PIT db_path (no cwd fallback)
# ---------------------------------------------------------------------------


def _make_delist_db(path: Path, rows) -> None:
    import duckdb

    con = duckdb.connect(str(path))
    try:
        con.execute("CREATE TABLE stock_delist (code VARCHAR, delist_date BIGINT)")
        con.executemany("INSERT INTO stock_delist VALUES (?, ?)", rows)
    finally:
        con.close()


def _ptrade_api_cls():
    from quantstudio.backtest.ptrade_api import PtradeAPI

    return PtradeAPI


def _new_api(**attrs):
    api = _ptrade_api_cls().__new__(_ptrade_api_cls())
    for k, v in attrs.items():
        setattr(api, k, v)
    return api


def test_w03_explicit_db_path_via_reference_data_filters(tmp_path):
    db = tmp_path / "slice.db"
    _make_delist_db(db, [("600000", 20260630)])
    ref = types.SimpleNamespace(_data=types.SimpleNamespace(_db_path=str(db)))
    api = _new_api(_reference=ref)
    kept = api._filter_delisted_pit(["600000.SH", "000001.SZ"], "2026-07-01")
    assert kept == ["000001.SZ"]
    assert ("600000", "20260630") in api._delisted_set_cache
    assert getattr(api, "_delisted_degrade_reason", None) is None


def test_w03_explicit_db_path_via_cfg_filters(tmp_path):
    db = tmp_path / "slice_cfg.db"
    _make_delist_db(db, [("600000", 20260630)])
    cfg = types.SimpleNamespace(db_path=str(db))
    api = _new_api(_cfg=cfg)
    kept = api._filter_delisted_pit(["600000.SH", "000001.SZ"], "2026-07-01")
    assert kept == ["000001.SZ"]
    assert getattr(api, "_delisted_degrade_reason", None) is None


def test_w03_no_path_degrades_explicitly_without_cwd(tmp_path, monkeypatch, caplog):
    # Decoy cwd DB would drop 000001 if a relative fallback were still used.
    decoy = tmp_path / "data" / "quantstudio.db"
    decoy.parent.mkdir(parents=True, exist_ok=True)
    _make_delist_db(decoy, [("000001", 20260630)])
    monkeypatch.chdir(tmp_path)
    api = _new_api()
    with caplog.at_level("WARNING"):
        kept = api._filter_delisted_pit(["000001.SZ", "600000.SH"], "2026-07-01")
    assert kept == ["000001.SZ", "600000.SH"]
    assert api._delisted_degrade_reason == "PIT_DB_PATH_MISSING"
    assert any("QS_PIT_DELIST_DEGRADED" in rec.getMessage() for rec in caplog.records)


def test_w03_relative_path_rejected_and_decoy_not_read(tmp_path, monkeypatch, caplog):
    decoy = tmp_path / "data" / "quantstudio.db"
    decoy.parent.mkdir(parents=True, exist_ok=True)
    _make_delist_db(decoy, [("000001", 20260630)])
    monkeypatch.chdir(tmp_path)
    api = _new_api(_pit_db_path="data/quantstudio.db")
    with caplog.at_level("WARNING"):
        kept = api._filter_delisted_pit(["000001.SZ", "600000.SH"], "2026-07-01")
    assert kept == ["000001.SZ", "600000.SH"]
    assert api._delisted_degrade_reason == "PIT_DB_PATH_RELATIVE"
    assert any("QS_PIT_DELIST_DEGRADED" in rec.getMessage() for rec in caplog.records)
    # cfg.db_path relative is also rejected (no cwd interpretation)
    api2 = _new_api(_cfg=types.SimpleNamespace(db_path="data/quantstudio.db"))
    kept2 = api2._filter_delisted_pit(["000001.SZ"], "2026-07-01")
    assert kept2 == ["000001.SZ"]
    assert api2._delisted_degrade_reason == "PIT_DB_PATH_RELATIVE"


def test_w03_absolute_not_found_and_unavailable_reasons(tmp_path):
    missing = tmp_path / "missing" / "quantstudio.db"
    api = _new_api(_pit_db_path=str(missing))
    kept = api._filter_delisted_pit(["000001.SZ"], "2026-07-01")
    assert kept == ["000001.SZ"]
    assert api._delisted_degrade_reason == "PIT_DB_PATH_NOT_FOUND"
    # Existing file but not a valid DuckDB / missing table -> PIT_DB_UNAVAILABLE:<ExcType>
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a duckdb file")
    api2 = _new_api(_pit_db_path=str(bad))
    kept2 = api2._filter_delisted_pit(["000001.SZ"], "2026-07-01")
    assert kept2 == ["000001.SZ"]
    assert str(api2._delisted_degrade_reason).startswith("PIT_DB_UNAVAILABLE:")


# ---------------------------------------------------------------------------
# W-04 suite parameter contract
# ---------------------------------------------------------------------------


def _load_suite_mutated(tmp_path, suite: dict, tag: str):
    rec_mod = ACC._load_reconcile_module(REPO)
    p = tmp_path / f"suite_{tag}.json"
    T1.write_lf(p, json.dumps(suite, ensure_ascii=False, indent=2))
    return ACC._load_suite(p, rec_mod)


@pytest.mark.parametrize("field,mutate", [
    ("costs", lambda s: s["costs"].__setitem__("commission_rate", "0.0004")),
    ("costs", lambda s: s["costs"].pop("min_commission")),
    ("costs", lambda s: s["costs"].__setitem__("extra_key", "1")),
    ("slippage", lambda s: s.__setitem__("slippage", "0.1")),
    ("benchmark", lambda s: s.__setitem__("benchmark", "000905.SS")),
    ("currency", lambda s: s.__setitem__("currency", "USD")),
    ("decision_precision", lambda s: s.__setitem__("decision_precision", 2)),
    ("decision_precision", lambda s: s.__setitem__("decision_precision", True)),
    ("metric_rules", lambda s: s["metric_rules"].__setitem__("id", "other_rules_v2")),
])
def test_w04_load_suite_param_contract_fail_closed(tmp_path, field, mutate):
    suite = T1.base_suite()
    mutate(suite)
    with pytest.raises(ACC.InputError) as exc:
        _load_suite_mutated(tmp_path, suite, f"{field}_{time.time_ns()}")
    assert f"SUITE_PARAM_CONTRACT_MISMATCH:{field}" in str(exc.value)


def test_w04_build_shadow_engine_input_passes_six_params(tmp_path):
    suite = T1.base_suite()
    entry = next(s for s in suite["strategies"] if s["id"] == "canslim")
    out_root = tmp_path / "t1"
    ctx = ACC.build_cell_ctx(
        suite, entry, "ptrade", out_root, REPO,
        {"provided": True, "db_path": tmp_path / "slice" / "quantstudio.db",
         "slice_dir": tmp_path / "slice"},
        worktrees=[REPO], env={},
    )
    doc = ACC._build_shadow_engine_input(ctx, tmp_path / "s.py", out_root, ctx["slice_meta"])
    assert doc["costs"] == suite["costs"]
    assert doc["slippage"] == "0.0"
    assert doc["benchmark"] == "000300.SS"
    assert doc["currency"] == "CNY"
    assert doc["decision_precision"] == 3
    assert doc["metric_rules"] == suite["metric_rules"]
    # shallow copy: mutating source dict must not silently alias nested input dict
    assert doc["costs"] is not suite["costs"]


def _engine_doc(tmp_path: Path, suite: dict, **overrides) -> dict:
    sdir = tmp_path / "fake_slice"
    sdir.mkdir(parents=True, exist_ok=True)
    db = sdir / "quantstudio.db"
    db.write_bytes(b"placeholder")
    t1_root = tmp_path / "t1_root"
    out_root = t1_root / "_work" / "shadow_runs" / "orig" / "root"
    out_root.mkdir(parents=True, exist_ok=True)
    doc = {
        "strategy_path": str(tmp_path / "s.py"),
        "start": "2026-07-01", "end": "2026-07-31", "profile": "daily-bar-v1",
        "db_path": str(db), "slice_dir": str(sdir),
        "out_root": str(out_root), "t1_root": str(t1_root),
        "capital": 100000, "match_price_mode": "close", "engine_profile": "daily-bar-v1",
        "costs": copy.deepcopy(suite["costs"]),
        "slippage": suite["slippage"],
        "benchmark": suite["benchmark"],
        "currency": suite["currency"],
        "decision_precision": suite["decision_precision"],
        "metric_rules": copy.deepcopy(suite["metric_rules"]),
        "forbidden_data_paths": [],
    }
    doc.update(overrides)
    p = tmp_path / "engine_input.json"
    T1.write_lf(p, json.dumps(doc, ensure_ascii=False, indent=2))
    return p


def test_w04_shadow_engine_main_rejects_missing_or_drifted_params(tmp_path, capsys):
    suite = T1.base_suite()
    p = _engine_doc(tmp_path, suite)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc.pop("costs")
    T1.write_lf(p, json.dumps(doc, ensure_ascii=False))
    assert ACC._shadow_engine_main(p) == 3
    err = capsys.readouterr().err
    assert "ERROR:" in err

    for key, value in (("slippage", "0.1"), ("benchmark", "000905.SS"),
                       ("currency", "USD"), ("decision_precision", 2),
                       ("metric_rules", {"id": "other"})):
        p2 = _engine_doc(tmp_path, suite, **{key: value})
        assert ACC._shadow_engine_main(p2) == 3
        assert "ERROR:" in capsys.readouterr().err


def test_w04_shadow_engine_main_passes_cost_and_verifies_engine(tmp_path, monkeypatch, capsys):
    suite = T1.base_suite()
    import quantstudio.backtest.run_ptrade_strategy as rps
    from quantstudio.backtest.backtest_engine import TradeCost
    from quantstudio.backtest import ptrade_api as pa

    captured = {}
    orig_root = rps.ROOT

    def fake_ok(strategy_path, start, end, **kwargs):
        captured.update(kwargs)
        out_dir = (tmp_path / "t1_root" / "_work" / "shadow_runs" / "orig"
                   / "root" / "output" / "backtest_results")
        out_dir.mkdir(parents=True, exist_ok=True)
        engine = types.SimpleNamespace(cost=kwargs["cost"])
        return types.SimpleNamespace(), out_dir, engine

    monkeypatch.setattr(rps, "run_backtest", fake_ok)
    try:
        rc = ACC._shadow_engine_main(_engine_doc(tmp_path, suite))
    finally:
        rps.ROOT = orig_root
    assert rc == 0
    assert isinstance(captured["cost"], TradeCost)
    assert captured["cost"].commission_rate == 0.00035
    assert captured["cost"].min_commission == 5.0
    assert captured["cost"].stamp_tax_rate == 0.001
    assert captured["cost"].transfer_fee_rate == 0.00001
    assert captured["cost"].slippage_rate == 0.0
    assert "结果导出:" in capsys.readouterr().out

    # engine cost mismatch -> 3
    def fake_bad_cost(strategy_path, start, end, **kwargs):
        engine = types.SimpleNamespace(cost=TradeCost(commission_rate=0.0004))
        return types.SimpleNamespace(), tmp_path, engine

    monkeypatch.setattr(rps, "run_backtest", fake_bad_cost)
    try:
        rc_bad = ACC._shadow_engine_main(_engine_doc(tmp_path, suite))
    finally:
        rps.ROOT = orig_root
    assert rc_bad == 3
    assert "cost mismatch" in capsys.readouterr().err

    # missing engine.cost -> 3
    def fake_no_cost(strategy_path, start, end, **kwargs):
        return types.SimpleNamespace(), tmp_path, types.SimpleNamespace()

    monkeypatch.setattr(rps, "run_backtest", fake_no_cost)
    try:
        rc_nocost = ACC._shadow_engine_main(_engine_doc(tmp_path, suite))
    finally:
        rps.ROOT = orig_root
    assert rc_nocost == 3
    assert "ERROR:" in capsys.readouterr().err

    # benchmark mismatch via ptrade_api._api._benchmark -> 3
    monkeypatch.setattr(rps, "run_backtest", fake_ok)
    monkeypatch.setattr(pa._api, "_benchmark", "000905.SH")
    try:
        rc_bench = ACC._shadow_engine_main(_engine_doc(tmp_path, suite))
    finally:
        rps.ROOT = orig_root
    assert rc_bench == 3
    assert "benchmark mismatch" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# W-02 false-PASS advisory warnings + resolve_cell_status preservation
# ---------------------------------------------------------------------------


def _run_shadow_with_exports(tmp_path, monkeypatch, *, daily_rows, bench_rows,
                             trade_rows):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="shadow_slice")
    slice_meta = ACC.validate_shadow_slice(str(sdir), suite, REPO, [REPO], {})
    out_root = tmp_path / "t1_out"
    entry = next(s for s in suite["strategies"] if s["id"] == "canslim")
    ctx = ACC.build_cell_ctx(
        suite, entry, "ptrade", out_root, REPO, slice_meta,
        worktrees=[REPO], env={},
    )
    cell_dir = out_root / "canslim" / "ptrade"
    cell_dir.mkdir(parents=True, exist_ok=True)
    artifact = cell_dir / "artifact.py"
    artifact.write_text("x = 1\n", encoding="utf-8")

    def fake_exec(input_doc, env, cwd, input_file, timeout):
        out_dir = Path(input_doc["out_root"]) / "output" / "backtest_results"
        out_dir.mkdir(parents=True, exist_ok=True)
        T1.write_csv_sig(
            out_dir / "daily_stats.csv",
            ["date", "total_asset", "cash", "market_value", "benchmark", "daily_return", "positions"],
            daily_rows,
        )
        T1.write_csv_sig(
            out_dir / "trades.csv",
            ["datetime", "code", "action", "volume", "price", "commission", "tax", "pnl", "amount"],
            trade_rows,
        )
        if bench_rows is not None:
            T1.write_csv_sig(
                out_dir / "benchmark.csv",
                ["date", "close"],
                bench_rows,
            )
        return {"returncode": 0, "stdout": f"结果导出: {out_dir}\n".encode("utf-8"), "stderr": b""}

    monkeypatch.setattr(ACC, "_execute_shadow_worker", fake_exec)
    result = ACC._run_shadow_cell(ctx, cell_dir, artifact)
    return result, cell_dir, slice_meta, suite


def _clean_cell_for_resolve():
    return {
        "strategy_id": "canslim", "target": "ptrade",
        "checks": [
            {"check_id": "T1-CONV", "status": "PASS", "blocking": True},
            {"check_id": "T1-PT-SYNTAX-DUAL", "status": "PASS", "blocking": True},
        ],
        "blocking_rules": [], "warnings": [],
        "shadow": {}, "attribution": {}, "next_action": "",
    }


def test_w02_both_sides_zero_trades_warning_and_manual_review(tmp_path, monkeypatch):
    daily = [["2026-07-01", "100000", "50000", "50000", "4000", "0", "1"],
             ["2026-07-02", "100500", "50000", "50500", "4010", "0", "1"]]
    result, cell_dir, _slice_meta, _suite = _run_shadow_with_exports(
        tmp_path, monkeypatch, daily_rows=daily, bench_rows=None, trade_rows=[],
    )
    assert result["status"] == "PASS"
    assert "SHADOW_BOTH_SIDES_ZERO_TRADES" in result["warnings"]
    assert result["manual_review_required"] is True
    shadow_json = json.loads((cell_dir / "shadow" / "compare_result.json").read_text(encoding="utf-8"))
    assert shadow_json["warnings"] == result["warnings"]
    assert shadow_json["manual_review_required"] is True
    assert shadow_json["suite_params"]["benchmark"] == "000300.SS"
    assert shadow_json["suite_params"]["costs"] == _suite["costs"]

    resolved = ACC.resolve_cell_status(
        _clean_cell_for_resolve(), "ptrade", slice_provided=True, shadow_result=result
    )
    assert resolved["status"] == "PASS"  # advisory only; status semantics unchanged
    assert resolved["shadow"]["warnings"] == result["warnings"]
    assert resolved["shadow"]["manual_review_required"] is True
    assert "SHADOW_BOTH_SIDES_ZERO_TRADES" in resolved["warnings"]
    chk = next(c for c in resolved["checks"] if c["check_id"] == "T1-PT-SHADOW")
    assert "MANUAL_REVIEW_REQUIRED" in chk["warnings"]
    assert "MANUAL_REVIEW_REQUIRED" in chk["summary"]
    assert any("MANUAL_REVIEW_REQUIRED" in m for m in chk["messages"])


def test_w02_both_sides_return_equals_benchmark_warning(tmp_path, monkeypatch):
    daily = [["2026-07-01", "100000", "50000", "50000", "4000", "0", "1"],
             ["2026-07-02", "110000", "50000", "60000", "4400", "0", "1"]]
    bench = [["2026-07-01", "4000"], ["2026-07-02", "4400"]]
    trade = [["2026-07-01 09:35:00", "510300.SH", "buy", "100", "4.000", "5.0", "0", "0", "400"]]
    result, _cell_dir, _slice_meta, _suite = _run_shadow_with_exports(
        tmp_path, monkeypatch, daily_rows=daily, bench_rows=bench, trade_rows=trade,
    )
    assert result["status"] == "PASS"
    assert "SHADOW_BOTH_SIDES_RETURN_EQUALS_BENCHMARK" in result["warnings"]
    assert result["manual_review_required"] is True
    resolved = ACC.resolve_cell_status(
        _clean_cell_for_resolve(), "ptrade", slice_provided=True, shadow_result=result
    )
    chk = next(c for c in resolved["checks"] if c["check_id"] == "T1-PT-SHADOW")
    assert "MANUAL_REVIEW_REQUIRED" in chk["warnings"]
    assert resolved["shadow"]["manual_review_required"] is True


def test_w02_resolve_cell_status_all_branches_keep_warning_fields():
    for status, extra in (("PASS", {}), ("FAIL", {}), ("UNKNOWN", {"reason": "SHADOW_ENGINE_ERROR"})):
        sr = {"status": status, "warnings": ["SHADOW_BOTH_SIDES_ZERO_TRADES"],
              "manual_review_required": True, **extra}
        resolved = ACC.resolve_cell_status(
            _clean_cell_for_resolve(), "ptrade", slice_provided=True, shadow_result=sr
        )
        assert resolved["shadow"]["warnings"] == ["SHADOW_BOTH_SIDES_ZERO_TRADES"]
        assert resolved["shadow"]["manual_review_required"] is True
        chk = next(c for c in resolved["checks"] if c["check_id"] == "T1-PT-SHADOW")
        assert "MANUAL_REVIEW_REQUIRED" in chk["warnings"]
        assert "MANUAL_REVIEW_REQUIRED" in chk["summary"]
    # default branches preserve fields as [] / False
    no_slice = ACC.resolve_cell_status(
        _clean_cell_for_resolve(), "ptrade", slice_provided=False
    )
    assert no_slice["shadow"]["warnings"] == []
    assert no_slice["shadow"]["manual_review_required"] is False
    qmt = ACC.resolve_cell_status(_clean_cell_for_resolve(), "qmt", slice_provided=False)
    assert qmt["shadow"]["warnings"] == []
    assert qmt["shadow"]["manual_review_required"] is False


# ---------------------------------------------------------------------------
# W-06 fail-closed worktree / symlink / reparse / git-tree defenses
# ---------------------------------------------------------------------------


def test_w06_git_worktree_roots_fail_closed(monkeypatch):
    class _Proc:
        def __init__(self, rc, out):
            self.returncode = rc
            self.stdout = out
            self.stderr = ""

    monkeypatch.setattr(ACC.subprocess, "run", lambda *a, **k: _Proc(128, ""))
    with pytest.raises(ACC.InputError) as exc:
        ACC._git_worktree_roots(REPO)
    assert "GIT_WORKTREE_LIST_FAILED" in str(exc.value)

    def _timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)

    monkeypatch.setattr(ACC.subprocess, "run", _timeout)
    with pytest.raises(ACC.InputError) as exc2:
        ACC._git_worktree_roots(REPO)
    assert "GIT_WORKTREE_LIST_FAILED" in str(exc2.value)

    def _oserr(*a, **k):
        raise OSError("git missing")

    monkeypatch.setattr(ACC.subprocess, "run", _oserr)
    with pytest.raises(ACC.InputError) as exc3:
        ACC._git_worktree_roots(REPO)
    assert "GIT_WORKTREE_LIST_FAILED" in str(exc3.value)

    monkeypatch.setattr(ACC.subprocess, "run", lambda *a, **k: _Proc(0, "not a worktree line\n"))
    with pytest.raises(ACC.InputError) as exc4:
        ACC._git_worktree_roots(REPO)
    assert "GIT_WORKTREE_LIST_FAILED" in str(exc4.value)

    # success keeps repo root + parsed worktree lines
    monkeypatch.setattr(
        ACC.subprocess, "run",
        lambda *a, **k: _Proc(0, f"worktree {REPO}\nHEAD abc\nworktree {REPO / 'sub'}\n"),
    )
    roots = ACC._git_worktree_roots(REPO)
    assert REPO.resolve() in roots
    assert (REPO / "sub").resolve() in roots


@pytest.mark.parametrize("git_kind", ["dir", "file"])
def test_w06_slice_in_external_git_tree_rejected(tmp_path, git_kind):
    fake_repo = tmp_path / "external_repo"
    (fake_repo / "sub").mkdir(parents=True)
    if git_kind == "dir":
        (fake_repo / ".git").mkdir()
    else:
        (fake_repo / ".git").write_text("gitdir: somewhere\n", encoding="utf-8")
    sdir = fake_repo / "sub" / "slice"
    sdir.mkdir()
    with pytest.raises(ACC.InputError) as exc:
        ACC._assert_shadow_slice_safety(sdir, REPO, [REPO], {})
    assert "SHADOW_SLICE_IN_GIT_TREE" in str(exc.value)


def test_w06_slice_dir_junction_or_symlink_rejected(tmp_path):
    suite = T1.base_suite()
    target = make_slice(tmp_path, suite, name="real_slice")
    link = tmp_path / "linked_slice"
    created = False
    if os.name == "nt":
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
            created = True
        except Exception:
            created = False
    if not created:
        try:
            os.symlink(str(target), str(link), target_is_directory=True)
            created = True
        except OSError:
            created = False
    if not created:
        pytest.skip("environment cannot create junction/symlink; covered by monkeypatch below")
    with pytest.raises(ACC.InputError) as exc:
        ACC._assert_shadow_slice_safety(link, REPO, [REPO], {})
    assert "SHADOW_SLICE_SYMLINK_OR_REPARSE" in str(exc.value)


def test_w06_slice_symlink_component_detected_via_monkeypatch(tmp_path, monkeypatch):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="mp_slice")
    orig = ACC._is_symlink_or_reparse
    target_component = (sdir / "sub").resolve()
    target_component.mkdir()
    monkeypatch.setattr(
        ACC, "_is_symlink_or_reparse",
        lambda p: True if Path(p).resolve() == target_component else orig(p),
    )
    with pytest.raises(ACC.InputError) as exc:
        ACC._assert_shadow_slice_safety(sdir / "sub" / "inner", REPO, [REPO], {})
    assert "SHADOW_SLICE_SYMLINK_OR_REPARSE" in str(exc.value)


def test_w06_manifest_and_db_symlink_or_reparse_rejected(tmp_path, monkeypatch):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="symlink_manifest")
    manifest = sdir / "frozen_slice.json"
    orig = ACC._is_symlink_or_reparse
    monkeypatch.setattr(
        ACC, "_is_symlink_or_reparse",
        lambda p: True if Path(p).resolve() == manifest.resolve() else orig(p),
    )
    with pytest.raises(ACC.InputError) as exc:
        ACC.validate_shadow_slice(str(sdir), suite, REPO, [REPO], {})
    assert "SLICE_MANIFEST_SYMLINK_OR_REPARSE" in str(exc.value)
    monkeypatch.setattr(ACC, "_is_symlink_or_reparse", orig)

    sdir2 = make_slice(tmp_path, suite, name="symlink_db")
    db = sdir2 / "quantstudio.db"
    monkeypatch.setattr(
        ACC, "_is_symlink_or_reparse",
        lambda p: True if Path(p).resolve() == db.resolve() else orig(p),
    )
    with pytest.raises(ACC.InputError) as exc2:
        ACC.validate_shadow_slice(str(sdir2), suite, REPO, [REPO], {})
    assert "SLICE_DB_SYMLINK_OR_REPARSE" in str(exc2.value)


# ---------------------------------------------------------------------------
# e6602/e6607 pathfix: child/parent relative export path, guard, persistent
# exports + MANIFEST, 40/64-bit run_baseline_commit and strict _is_hex64.
# ---------------------------------------------------------------------------


def _pathfix_ctx(tmp_path: Path, name: str):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name=f"{name}_slice")
    slice_meta = ACC.validate_shadow_slice(str(sdir), suite, REPO, [REPO], {})
    out_root = tmp_path / f"{name}_out"
    entry = next(s for s in suite["strategies"] if s["id"] == "canslim")
    ctx = ACC.build_cell_ctx(
        suite, entry, "ptrade", out_root, REPO, slice_meta,
        worktrees=[REPO], env={},
    )
    cell_dir = out_root / "canslim" / "ptrade"
    cell_dir.mkdir(parents=True, exist_ok=True)
    artifact = cell_dir / "artifact.py"
    artifact.write_text("x = 1\n", encoding="utf-8")
    return suite, out_root, ctx, cell_dir, artifact


def _pathfix_rows():
    daily = [
        ["2026-07-01", "100000", "50000", "50000", "4000", "0", "1"],
        ["2026-07-02", "100500", "50000", "50500", "4020", "0", "1"],
    ]
    trades = [
        ["2026-07-01 09:35:00", "510300.SH", "buy", "100", "4.000", "5.0", "0", "0", "400"],
    ]
    bench = [["2026-07-01", "4000"], ["2026-07-02", "4080"]]
    return daily, trades, bench


def _write_relative_exports(cwd, daily, trades, bench) -> Path:
    rel = Path("output") / "backtest_results" / "rel_run"
    out_dir = Path(cwd) / rel
    out_dir.mkdir(parents=True, exist_ok=True)
    T1.write_csv_sig(
        out_dir / "daily_stats.csv",
        ["date", "total_asset", "cash", "market_value", "benchmark", "daily_return", "positions"],
        daily,
    )
    T1.write_csv_sig(
        out_dir / "trades.csv",
        ["datetime", "code", "action", "volume", "price", "commission", "tax", "pnl", "amount"],
        trades,
    )
    T1.write_csv_sig(out_dir / "benchmark.csv", ["date", "close"], bench)
    return rel


def _fake_relative_exec(daily, trades, bench, rc: int = 0):
    def fake_exec(input_doc, env, cwd, input_file, timeout):
        rel = _write_relative_exports(cwd, daily, trades, bench)
        return {
            "returncode": rc,
            "stdout": f"结果导出: {rel.as_posix()}\n".encode("utf-8"),
            "stderr": b"",
        }
    return fake_exec


def test_pathfix_child_engine_resolves_relative_output_against_own_cwd(tmp_path, monkeypatch, capsys):
    suite = T1.base_suite()
    work_root = tmp_path / "work"
    out_root = work_root / "orig"
    child_cwd = out_root / "cwd"
    child_cwd.mkdir(parents=True)
    sdir = tmp_path / "slice"
    sdir.mkdir()
    db = sdir / "quantstudio.db"
    db.write_bytes(b"placeholder")
    p = _engine_doc(
        tmp_path, suite, out_root=str(out_root), t1_root=str(work_root),
        db_path=str(db), slice_dir=str(sdir),
    )
    import quantstudio.backtest.run_ptrade_strategy as rps

    orig_root = rps.ROOT
    rel = Path("output") / "backtest_results" / "child_rel"

    def fake_rel(strategy_path, start, end, **kwargs):
        (child_cwd / rel).mkdir(parents=True, exist_ok=True)
        return types.SimpleNamespace(), rel, types.SimpleNamespace(cost=kwargs["cost"])

    monkeypatch.setattr(rps, "run_backtest", fake_rel)
    monkeypatch.chdir(child_cwd)
    try:
        rc = ACC._shadow_engine_main(p)
    finally:
        rps.ROOT = orig_root
    assert rc == 0
    out = capsys.readouterr().out
    line = next(l for l in out.splitlines() if l.startswith("结果导出:"))
    got = Path(line.split("结果导出:", 1)[1].strip())
    assert got.is_absolute()
    assert got == (child_cwd / rel).resolve()


def test_pathfix_child_engine_rejects_outside_and_reparse_export_path(tmp_path, monkeypatch, capsys):
    suite = T1.base_suite()
    work_root = tmp_path / "work"
    out_root = work_root / "orig"
    child_cwd = out_root / "cwd"
    child_cwd.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    sdir = tmp_path / "slice"
    sdir.mkdir()
    db = sdir / "quantstudio.db"
    db.write_bytes(b"placeholder")
    p = _engine_doc(
        tmp_path, suite, out_root=str(out_root), t1_root=str(work_root),
        db_path=str(db), slice_dir=str(sdir),
    )
    import quantstudio.backtest.run_ptrade_strategy as rps

    orig_root = rps.ROOT

    def fake_outside(strategy_path, start, end, **kwargs):
        return types.SimpleNamespace(), outside, types.SimpleNamespace(cost=kwargs["cost"])

    monkeypatch.setattr(rps, "run_backtest", fake_outside)
    monkeypatch.chdir(child_cwd)
    try:
        rc1 = ACC._shadow_engine_main(p)
    finally:
        rps.ROOT = orig_root
    cap1 = capsys.readouterr()
    assert rc1 == 3
    assert "结果导出:" not in cap1.out
    assert "shadow export path rejected" in cap1.err

    inside_rel = Path("output") / "backtest_results" / "ok"
    (child_cwd / inside_rel).mkdir(parents=True, exist_ok=True)

    def fake_rel(strategy_path, start, end, **kwargs):
        return types.SimpleNamespace(), inside_rel, types.SimpleNamespace(cost=kwargs["cost"])

    monkeypatch.setattr(rps, "run_backtest", fake_rel)
    orig_link = ACC._is_symlink_or_reparse
    flagged = child_cwd / "output"
    monkeypatch.setattr(
        ACC, "_is_symlink_or_reparse",
        lambda q: True if Path(q).resolve() == flagged.resolve() else orig_link(q),
    )
    try:
        rc2 = ACC._shadow_engine_main(p)
    finally:
        rps.ROOT = orig_root
    cap2 = capsys.readouterr()
    assert rc2 == 3
    assert "结果导出:" not in cap2.out
    assert "SYMLINK_OR_REPARSE" in cap2.err


def test_pathfix_parent_resolves_relative_stdout_from_side_cwd_and_persists_exports(
    tmp_path, monkeypatch
):
    _suite, _out_root, ctx, cell_dir, artifact = _pathfix_ctx(tmp_path, "relparent")
    daily, trades, bench = _pathfix_rows()
    parent_cwd = tmp_path / "unrelated_parent_cwd"
    decoy = parent_cwd / "output" / "backtest_results" / "rel_run"
    decoy.mkdir(parents=True, exist_ok=True)
    T1.write_csv_sig(
        decoy / "trades.csv",
        ["datetime", "code", "action", "volume", "price", "commission", "tax", "pnl", "amount"],
        [["2026-07-01 09:35:00", "510300.SH", "buy", "100", "9.999", "5.0", "0", "0", "999.9"]],
    )
    monkeypatch.chdir(parent_cwd)
    monkeypatch.setattr(ACC, "_execute_shadow_worker", _fake_relative_exec(daily, trades, bench))
    result = ACC._run_shadow_cell(ctx, cell_dir, artifact)
    assert result["status"] == "PASS"
    assert result["compare"]["status"] == "PASS"
    sj = json.loads((cell_dir / "shadow" / "compare_result.json").read_text(encoding="utf-8"))
    for side in ("original", "converted"):
        side_meta = sj["sides"][side]
        assert side_meta["returncode"] == 0
        assert side_meta["raw_returncode"] == 0
        assert side_meta["path_guard_error"] is None
        exp_dir = cell_dir / "shadow" / side / "exports"
        for name in ("trades.csv", "daily_stats.csv", "benchmark.csv"):
            assert (exp_dir / name).is_file(), (side, name)
        assert any(e["path"].endswith("/exports/trades.csv") for e in result["exports"][side])
    assert result["tables"]["trades_compare"][0]["match_status"] == "MATCH"
    assert result["tables"]["trades_compare"][0]["price"] == "4.000"
    assert result["tables"]["nav_diff"][0]["diff_pp"] == "0"
    assert not re.search(r"[A-Za-z]:[\\/]", (cell_dir / "shadow" / "compare_result.json").read_text(encoding="utf-8"))


def test_pathfix_relative_escape_and_raw_returncode_separated(tmp_path, monkeypatch):
    _suite, out_root, ctx, cell_dir, artifact = _pathfix_ctx(tmp_path, "escape")
    side_cwd_guess = out_root / "_work" / "shadow_runs" / "canslim_ptrade" / "original" / "cwd"
    assert not side_cwd_guess.exists()

    def fake_bad(rc):
        def _inner(input_doc, env, cwd, input_file, timeout):
            return {
                "returncode": rc,
                "stdout": "结果导出: ../../outside\n".encode("utf-8"),
                "stderr": b"",
            }
        return _inner

    for rc in (0, 7):
        monkeypatch.setattr(ACC, "_execute_shadow_worker", fake_bad(rc))
        result = ACC._run_shadow_cell(ctx, cell_dir, artifact)
        assert result["status"] != "PASS"
        assert result["compare"]["status"] == "ENGINE_ERROR"
        sj = json.loads((cell_dir / "shadow" / "compare_result.json").read_text(encoding="utf-8"))
        orig = sj["sides"]["original"]
        assert orig["returncode"] == rc
        assert orig["raw_returncode"] == rc
        assert str(orig["path_guard_error"]).startswith("SHADOW_EXPORT_PATH_")
        assert not (cell_dir / "shadow" / "original" / "exports").exists()
        assert not (cell_dir / "shadow" / "converted" / "exports").exists()


def test_pathfix_symlink_escape_and_non_regular_export_file_rejected(tmp_path, monkeypatch):
    _suite, out_root, ctx, cell_dir, artifact = _pathfix_ctx(tmp_path, "symlink")
    daily, trades, bench = _pathfix_rows()
    outside_target = tmp_path / "outside_target"
    (outside_target / "backtest_results" / "x").mkdir(parents=True, exist_ok=True)
    link_state = {"created": False}

    def fake_link(input_doc, env, cwd, input_file, timeout):
        cwd_p = Path(cwd)
        link = cwd_p / "output"
        if not os.path.lexists(link):
            ok = False
            if os.name == "nt":
                try:
                    import _winapi
                    _winapi.CreateJunction(str(outside_target), str(link))
                    ok = True
                except Exception:
                    ok = False
            if not ok:
                try:
                    os.symlink(str(outside_target), str(link), target_is_directory=True)
                    ok = True
                except OSError:
                    ok = False
            link_state["created"] = ok
        return {
            "returncode": 0,
            "stdout": f"结果导出: {(Path('output') / 'backtest_results' / 'x').as_posix()}\n".encode("utf-8"),
            "stderr": b"",
        }

    monkeypatch.setattr(ACC, "_execute_shadow_worker", fake_link)
    res_link = ACC._run_shadow_cell(ctx, cell_dir, artifact)
    assert res_link["status"] != "PASS"
    sj_link = json.loads((cell_dir / "shadow" / "compare_result.json").read_text(encoding="utf-8"))
    orig_link = sj_link["sides"]["original"]
    assert orig_link["returncode"] == 0 and orig_link["raw_returncode"] == 0
    assert str(orig_link["path_guard_error"]).startswith("SHADOW_EXPORT_")
    assert not (cell_dir / "shadow" / "original" / "exports").exists()

    # deterministic detection of a reparse/link component inside the allowed root
    _suite2, out_root2, ctx2, cell_dir2, artifact2 = _pathfix_ctx(tmp_path, "symlinkmp")
    monkeypatch.setattr(ACC, "_execute_shadow_worker", _fake_relative_exec(daily, trades, bench))
    expected_side_root = out_root2 / "_work" / "shadow_runs" / "canslim_ptrade" / "original"
    flagged_component = expected_side_root / "cwd" / "output"
    orig = ACC._is_symlink_or_reparse
    monkeypatch.setattr(
        ACC, "_is_symlink_or_reparse",
        lambda q: True if Path(q).resolve() == flagged_component.resolve() else orig(q),
    )
    res_component = ACC._run_shadow_cell(ctx2, cell_dir2, artifact2)
    assert res_component["status"] != "PASS"
    sj_component = json.loads(
        (cell_dir2 / "shadow" / "compare_result.json").read_text(encoding="utf-8")
    )
    assert "SYMLINK_OR_REPARSE" in str(sj_component["sides"]["original"]["path_guard_error"])
    assert sj_component["sides"]["original"]["raw_returncode"] == 0

    # a symlinked/non-regular export file inside an otherwise valid export dir is rejected
    _suite3, out_root3, ctx3, cell_dir3, artifact3 = _pathfix_ctx(tmp_path, "filelink")
    monkeypatch.setattr(ACC, "_execute_shadow_worker", _fake_relative_exec(daily, trades, bench))
    flagged_file = (out_root3 / "_work" / "shadow_runs" / "canslim_ptrade"
                    / "original" / "cwd" / "output" / "backtest_results" / "rel_run" / "benchmark.csv")
    monkeypatch.setattr(
        ACC, "_is_symlink_or_reparse",
        lambda q: True if Path(q).resolve() == flagged_file.resolve() else orig(q),
    )
    res_file = ACC._run_shadow_cell(ctx3, cell_dir3, artifact3)
    assert res_file["status"] != "PASS"
    sj_file = json.loads((cell_dir3 / "shadow" / "compare_result.json").read_text(encoding="utf-8"))
    assert "SYMLINK_OR_REPARSE" in str(sj_file["sides"]["original"]["path_guard_error"])
    assert sj_file["sides"]["original"]["raw_returncode"] == 0
    assert not (cell_dir3 / "shadow" / "original" / "exports").exists()


def test_pathfix_offline_e2e_cleanup_keeps_persistent_exports_and_numeric_tables(tmp_path, monkeypatch):
    suite = T1.base_suite()
    sdir = make_slice(tmp_path, suite, name="e2e_slice")
    daily, trades, bench = _pathfix_rows()
    monkeypatch.setattr(ACC, "_execute_shadow_worker", _fake_relative_exec(daily, trades, bench))
    out = tmp_path / "e2e_out"

    def runner(ctx):
        cell = T1.fake_pass_cell(ctx)
        if ctx["target"] == "ptrade":
            cell_dir = Path(ctx["out_root"]) / ctx["strategy_id"] / "ptrade"
            artifact_path = Path(ctx["out_root"]) / cell["artifact_path"]
            shadow_result = ACC._run_shadow_cell(ctx, cell_dir, artifact_path)
            cell["shadow"] = shadow_result
            cell["_shadow_rows"] = shadow_result["tables"]
        return cell

    code, acc = ACC.run_acceptance(
        suite_path=SUITE_PATH, out_dir=out, shadow_slice=str(sdir),
        cell_runner=runner, repo_root=REPO, worktrees=[REPO], env={},
        reconcile_module=ACC._load_reconcile_module(REPO),
    )
    assert code == 0
    assert acc["overall"] == "T1_OFFLINE_PASS"
    assert not (out / "_work").exists()
    expected_head = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    assert acc["run_baseline_commit"] == expected_head
    assert len(expected_head) in (40, 64)
    assert all(c in "0123456789abcdef" for c in expected_head)

    for sid in ACC.STRATEGY_ORDER:
        for side in ("original", "converted"):
            exp = out / sid / "ptrade" / "shadow" / side / "exports"
            for name in ("trades.csv", "daily_stats.csv", "benchmark.csv"):
                p = exp / name
                assert p.is_file() and p.stat().st_size > 0, (sid, side, name)
        cell = next(c for c in acc["cells"] if (c["strategy_id"], c["target"]) == (sid, "ptrade"))
        assert cell["shadow"]["status"] == "PASS"

    head_t, rows_t = T1.read_csv_rows(out / "tables" / "trades_compare.csv")
    assert "price" in head_t and "match_status" in head_t
    trade_rows = [r for r in rows_t if r.get("match_status") == "MATCH" and r.get("price") == "4.000"]
    assert {r["strategy_id"] for r in trade_rows} == set(ACC.STRATEGY_ORDER)
    assert all(r.get("volume") == "100" and r.get("amount") in ("400", "400.0") for r in trade_rows)
    head_n, rows_n = T1.read_csv_rows(out / "tables" / "nav_diff.csv")
    assert "diff_pp" in head_n
    nav_rows = [r for r in rows_n if r.get("date") == "2026-07-02" and r.get("diff") == "0"]
    assert {r["strategy_id"] for r in nav_rows} == set(ACC.STRATEGY_ORDER)
    assert all(r.get("orig_total_asset") == "100500" and r.get("diff_pp") == "0" for r in nav_rows)
    head_p, rows_p = T1.read_csv_rows(out / "tables" / "position_diff.csv")
    assert "positions_summary_match" in head_p
    pos_rows = [r for r in rows_p if r.get("date") == "2026-07-02" and r.get("positions_summary_match") == "MATCH"]
    assert {r["strategy_id"] for r in pos_rows} == set(ACC.STRATEGY_ORDER)

    manifest = (out / "evidence" / "MANIFEST-SHA256.txt").read_text(encoding="utf-8").splitlines()
    assert manifest
    for line in manifest:
        sha, rel = line.split("  ", 1)
        assert "_work" not in rel
        assert ACC._sha256_file(out / rel) == sha, rel
    for sid in ACC.STRATEGY_ORDER:
        for side in ("original", "converted"):
            for name in ("trades.csv", "daily_stats.csv", "benchmark.csv"):
                rel = f"{sid}/ptrade/shadow/{side}/exports/{name}"
                assert any(line.endswith("  " + rel) for line in manifest), rel


def test_pathfix_git_head_commit_40_64_and_hex64_strict(monkeypatch):
    class _Proc:
        def __init__(self, rc, out):
            self.returncode = rc
            self.stdout = out
            self.stderr = ""

    for value in ("a" * 40, "0123456789abcdef" * 4, "0" * 64):
        monkeypatch.setattr(ACC.subprocess, "run", lambda *a, v=value, **k: _Proc(0, v + "\n"))
        assert ACC._git_head_commit(REPO) == value
    for bad in ("a" * 39, "a" * 41, "a" * 63, "a" * 65, "A" * 40, "g" * 40, "", "UNKNOWN"):
        monkeypatch.setattr(ACC.subprocess, "run", lambda *a, v=bad, **k: _Proc(0, v))
        assert ACC._git_head_commit(REPO) == "UNKNOWN"
    monkeypatch.setattr(ACC.subprocess, "run", lambda *a, **k: _Proc(128, "a" * 40))
    assert ACC._git_head_commit(REPO) == "UNKNOWN"

    def _raise(*a, **k):
        raise OSError("git missing")

    monkeypatch.setattr(ACC.subprocess, "run", _raise)
    assert ACC._git_head_commit(REPO) == "UNKNOWN"
    assert ACC._is_hex64("a" * 64) is True
    assert ACC._is_hex64("a" * 40) is False
    assert ACC._is_hex64("a" * 63) is False
    assert ACC._is_hex64("A" * 64) is False
    assert ACC._is_hex_commit("a" * 40) is True
    assert ACC._is_hex_commit("a" * 64) is True
    assert ACC._is_hex_commit("a" * 39) is False


def test_pathfix_file_hash_field_still_rejects_40_hex(tmp_path):
    suite = T1.base_suite()
    sdir = make_slice(
        tmp_path, suite, name="sha40slice",
        manifest_mutate=lambda m: m.__setitem__("db_sha256", "a" * 40),
    )
    _expect_invalid(sdir, suite, "SLICE_DB_SHA_INVALID")
    assert ACC._is_hex64("a" * 40) is False
