"""Path B W3 dedicated tests: real-trait bridge build helpers, fixture gates, dual-track G1.

All tests are offline. Synthetic fixtures are generated under short temp roots;
real-prep integration tests are read-only and locate the frozen r2/E1 inputs via
PATHB_W3_PREP_ROOT (default D:\\orca-evidence\\path-b-offline\\w3-prep-20261228).
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from quantstudio.strategy_compiler import path_b_g1 as g1
from quantstudio.strategy_compiler import render_rust as rr
from quantstudio.strategy_compiler.build_strategy_ir import build_strategy_ir

SDD_SHA = "324abe1bb1297b4398d6fe6461a190240bbb06deabd6a751af16f5dd3112158d"
BASELINE_SHA = "b09f9481ecee969ca092d511a977593fe74def5962b6eb81b550c069d7e1f399"
HERE = Path(__file__).resolve()
REPO_ROOT = HERE.parents[1]
PREP_ROOT = Path(os.environ.get("PATHB_W3_PREP_ROOT", r"D:\orca-evidence\path-b-offline\w3-prep-20261228"))
RO_EXTERNAL_J_SCHEMA = Path(
    os.environ.get(
        "PATH_B_ARTIFACT_V2_SCHEMA",
        r"D:\orca-evidence\path-b-offline\readonly-ref\schemas\strategy_artifact_v2.schema.json",
    )
)


@pytest.fixture(autouse=True)
def short_tmp():
    """Short temp root so the long-TMPDIR run stays below MAX_PATH."""
    path = Path(tempfile.mkdtemp(prefix="w3_"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def sha(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def raw_json(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def base_spec() -> dict[str, Any]:
    return {
        "spec_version": "1.0",
        "strategy_id": "pathb_w3_g1_synthetic",
        "strategy_name": "Path B W3 synthetic supported spec",
        "strategy_type": "timing",
        "asset_class": "stock",
        "target_platforms": ["quantstudio", "ptrade-default"],
        "contract_versions": {
            "strategy_spec_version": "1.0.0",
            "engine_semantics_version": "0.1.0",
            "provider_contract_version": "1.0.0",
            "security_code_rules_version": "1.0.0",
            "ptrade_profile_version": "1.0.0",
            "renderer_version": "0.0.0",
            "skill_version": "0.0.0",
        },
        "time_model": {
            "market_data_frequency": "1d",
            "factor_frequency": "1d",
            "signal_frequency": "1d",
            "decision_clock": "before_trading_start",
            "execution_clock": "market_open",
            "portfolio_valuation_frequency": "1d",
            "holding_period_unit": "trading_day",
            "signal_data_cutoff": "T-1-close",
        },
        "engine_profile": {
            "profile_id": "daily-bar-v1",
            "event_type": "bar",
            "bar_frequency": "1d",
            "market_depth": "L1",
            "order_book_levels": 0,
            "schema_supported": True,
            "execution_status": "READY",
        },
        "universe": {"kind": "single_stock", "parameters": {"code": "600570.SH"}},
        "hard_filters": {
            "exclude_st": True,
            "exclude_suspended": True,
            "exclude_delisted": True,
            "exclude_delisting_sorting": True,
            "exclude_star_market": True,
            "exclude_bse": True,
            "min_listing_trade_days": 252,
            "exclude_invalid_price": True,
            "exclude_zero_volume": True,
            "block_limit_up_buy": True,
            "block_limit_down_sell": True,
            "enforce_t1": True,
            "round_lot": 100,
        },
        "signals": {
            "steps": [
                {"id": "ma5", "operation": "ma", "parameters": {"field": "close", "lookback": 5}},
                {"id": "ma10", "operation": "ma", "parameters": {"field": "close", "lookback": 10}},
                {
                    "id": "cross_signal",
                    "operation": "cross",
                    "parameters": {"sources": ["ma5", "ma10"], "direction": "golden"},
                },
            ]
        },
        "portfolio": {
            "kind": "single_position",
            "parameters": {"max_positions": 1, "rebalance": "signal_triggered", "target_weight": 1.0},
        },
        "execution": {
            "mode": "native",
            "match_price_mode": "open",
            "order_type": "market",
            "allow_partial_fill": False,
        },
        "risk": {"kind": "position_limits", "parameters": {"max_single_weight": 1.0, "cash_buffer": 0.0}},
        "costs": {
            "commission_rate": 0.0003,
            "minimum_commission": 5.0,
            "stamp_tax_rate": 0.0005,
            "transfer_fee_rate": 0.00001,
            "slippage_bps": 5.0,
        },
        "data_requirements": {
            "datasets": [
                {
                    "dataset": "stock_daily",
                    "frequency": "1d",
                    "fields": ["close"],
                    "required": True,
                    "pit_required": True,
                }
            ]
        },
        "capability_requirements": ["stock_daily_backtest", "stock_status_filter"],
        "approximations": [],
        "user_confirmations": [
            {
                "confirmation_id": "synthetic_w3",
                "status": "CONFIRMED",
                "confirmed_at": "2026-12-27T00:00:00+08:00",
                "note": "synthetic W3 test only",
            }
        ],
        "validation_policy": {
            "no_lookahead": "BLOCK",
            "hard_filters": "BLOCK",
            "strict_public_api": True,
            "smoke_backtest": "WHEN_READY",
        },
        "output": {"root": "output/strategy-compiler", "overwrite": False},
    }


PY_TEMPLATE = """import numpy as np


def initialize(context):
    g.security = {code!r}


def before_trading_start(context, data):
    pass


def handle_data(context, data):
    h = get_history(
        {lookback}, '1d', field=['close'], security_list=g.security,
        fq='pre', include=False, is_dict=True
    )
    frame = h[g.security]
    if frame is None or 'close' not in frame:
        return
    close_data = np.asarray(frame['close'].values, dtype=float)
    if len(close_data) == 0 or not np.all(np.isfinite(close_data)):
        return
    fast = _get_ma(close_data, {fast})
    slow = _get_ma(close_data, {slow})
    cash = context.portfolio.cash
    position = get_position(g.security)
    if fast > slow and position.amount == 0:
        order_value(g.security, cash)
    elif fast < slow and position.enable_amount > 0:
        order_target(g.security, 0)


def _get_ma(close_array, num):
    return round(close_array[-num:].mean(), 2)
"""


@pytest.fixture(scope="module")
def synthetic_source_bundle():
    spec = base_spec()
    py_text = PY_TEMPLATE.format(code="600570.SH", lookback=20, fast=5, slow=10)
    spec_raw = raw_json(spec)
    ir_raw = raw_json(build_strategy_ir(spec).to_dict())
    py_raw = py_text.encode("utf-8")
    prepared = g1.load_source_and_render(
        spec_raw,
        ir_raw,
        py_raw,
        expected_python_sha256=sha(py_raw),
        expected_rendered={
            "rust/Cargo.toml": None,
            "rust/src/lib.rs": None,
        },
    )
    return {
        "prepared": prepared,
        "spec": spec,
        "spec_raw": spec_raw,
        "ir_raw": ir_raw,
        "py_raw": py_raw,
        "py": py_text,
    }


def closes_for(mode: str, slow: int = 10) -> list[float]:
    n = slow * 2
    if mode == "buy":
        return [9.0] * (n - 5) + [10.0] * 5
    if mode == "sell":
        return [10.0] * (n - 5) + [9.0] * 5
    if mode == "equal":
        return [10.0] * n
    raise AssertionError(mode)


def make_fixture(
    root: Path,
    bundle: dict[str, Any],
    *,
    modes: tuple[str, ...] = ("buy", "sell", "equal"),
    opens: dict[int, tuple[float, float, float]] | None = None,
    accounts: dict[int, dict[str, Any]] | None = None,
    capital_override: dict[str, Any] | None = None,
    day_mutator: Any = None,
    config_mutator: Any = None,
    events_mutator: Any = None,
    with_meta: bool = True,
    meta_overrides: dict[str, Any] | None = None,
    exercise: bool = True,
) -> dict[str, Any]:
    source = bundle["prepared"].source
    bp = source.blueprint
    strategy_id = bp.strategy_id
    prefix = "b_" + sha(strategy_id)
    cash = 100000.0
    default_capital = {
        "is_use": True,
        "base_max_position": 100000.0,
        "max_position": 100000.0,
        "realized_pnl": 0.0,
        "auto_adjust": False,
        "min_interval_sec": 0,
        "catchup_threshold": 0.5,
    }
    if capital_override:
        default_capital.update(capital_override)
    parameters = {
        "fast_window": bp.fast_window,
        "slow_window": bp.slow_window,
        "lookback": bp.lookback,
        "round_lot": bp.round_lot,
        "min_listing_days": bp.min_listing_days,
        "security_code": bp.security_code,
    }
    config = {
        "schema": "path-b-source-config.v1",
        "strategy_id": strategy_id,
        "strategy_version": "1.0.0",
        "config_version": "cfg-w3-test",
        "capital_key": strategy_id,
        "parameters": parameters,
        "params_sha256": g1._expected_params_sha(parameters),
        "capital": copy.deepcopy(default_capital),
    }
    if config_mutator:
        config_mutator(config)
    config_bytes = raw_json(config)
    config_sha = sha(config_bytes)

    start = dt.date(2024, 12, 1)
    warmup = 20
    n = len(modes)
    calendar_dates = [(start + dt.timedelta(days=i)).isoformat() for i in range(warmup + n)]
    eval_dates = calendar_dates[warmup:]
    calendar = {
        "schema": "trading_calendar.v1",
        "calendar_id": "synthetic-w3-calendar",
        "exchange": "SSE",
        "timezone": "Asia/Shanghai",
        "symbol": bp.security_code,
        "source": "synthetic test only",
        "warmup_count": warmup,
        "eval_count": n,
        "dates": calendar_dates,
    }
    calendar_bytes = raw_json(calendar)
    calendar_sha = sha(calendar_bytes)
    tick_table = {
        "schema": "tick_table.v1",
        "default_tick_size": 0.01,
        "symbols": {
            bp.security_code: {
                "tick_size": 0.01,
                "price_unit": "CNY",
                "round_lot": 100,
                "exchange": "SSE",
                "board": "MAIN_BOARD",
            }
        },
    }
    tick_bytes = raw_json(tick_table)
    factor_sha = sha("synthetic-factor")
    days: list[dict[str, Any]] = []
    event_rows: list[dict[str, Any]] = []
    open_count = 0
    for index, mode in enumerate(modes):
        date_text = eval_dates[index]
        idx = calendar_dates.index(date_text)
        prev_date = calendar_dates[idx - 1]
        hist_days = calendar_dates[idx - 2 * bp.slow_window : idx]
        asof = f"{date_text}T09:00:00+08:00"
        suspended = mode == "halted"
        closes = closes_for("equal" if suspended else mode, bp.slow_window)
        account_obj = {
            "asof": asof,
            "cash": cash,
            "amount": 0,
            "enable_amount": 0,
            "bought_today": 0,
        }
        if mode == "sell":
            account_obj.update({"amount": 2000, "enable_amount": 2000, "bought_today": 0})
        if accounts and index in accounts:
            account_obj.update(accounts[index])
        selection = {
            "is_st": False,
            "is_suspended": suspended,
            "is_delisted": False,
            "is_delisting_sorting": False,
            "is_star_market": False,
            "is_bse": False,
            "listing_trade_days": 300,
            "prev_raw_close": 10.0,
            "prev_raw_volume": 100000.0,
        }
        payload = {
            "schema": "b.day.v1",
            "strategy_id": strategy_id,
            "strategy_version": "1.0.0",
            "prefix": prefix,
            "capital_key": strategy_id,
            "config_version": "cfg-w3-test",
            "spec_sha256": source.locks.raw_spec_sha256,
            "ir_sha256": source.locks.raw_ir_sha256,
            "params_sha256": config["params_sha256"],
            "calendar_sha256": calendar_sha,
            "date": date_text,
            "prev_date": prev_date,
            "asof": asof,
            "symbol": bp.security_code,
            "adjustment_id": "same-source-pre-synthetic-v1",
            "factor_sha256": factor_sha,
            "status_asof": f"{prev_date}T15:10:00+08:00",
            "selection": selection,
            "history": [
                {"day": d, "close_pre": close, "visible_at": f"{d}T15:05:00+08:00"}
                for d, close in zip(hist_days, closes)
            ],
            "account": account_obj,
            "capital": copy.deepcopy(config["capital"]),
        }
        raw = raw_json(payload)
        if day_mutator:
            raw = day_mutator(index, payload, raw)
        days.append({"date": date_text, "raw": raw, "payload": payload, "mode": mode})
        if not suspended:
            open_price, limit_up, limit_down = (opens or {}).get(index, (10.0, 11.0, 9.0))
            event_rows.append(
                {
                    "day": date_text,
                    "asof": f"{date_text}T09:30:00+08:00",
                    "seq": 1,
                    "event": "OPEN",
                    "symbol": bp.security_code,
                    "tick_size": 0.01,
                    "halt": False,
                    "limit_up": limit_up,
                    "limit_down": limit_down,
                    "open_source": "official_open",
                    "snapshot": {
                        "open": open_price,
                        "ts": f"{date_text}T09:30:00+08:00",
                        "quotes": {
                            bp.security_code: {
                                "last_price": open_price,
                                "ts": f"{date_text}T09:30:00+08:00",
                            }
                        },
                    },
                }
            )
            open_count += 1
    if events_mutator:
        event_rows = events_mutator(event_rows)
    events_bytes = b"".join(
        (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        for row in event_rows
    )
    root.mkdir(parents=True, exist_ok=True)
    inputs_dir = root / "inputs"
    inputs_dir.mkdir(exist_ok=True)
    (root / "source-config.json").write_bytes(config_bytes)
    (root / "trading_calendar.json").write_bytes(calendar_bytes)
    (root / "tick_table.json").write_bytes(tick_bytes)
    (root / "events.jsonl").write_bytes(events_bytes)
    for item in days:
        fname = f"{prefix}_day_input_{item['date'].replace('-', '')}.json"
        (inputs_dir / fname).write_bytes(item["raw"])
    result = {
        "root": root,
        "days": days,
        "config": config,
        "config_bytes": config_bytes,
        "calendar": calendar,
        "calendar_bytes": calendar_bytes,
        "calendar_sha256": calendar_sha,
        "tick_bytes": tick_bytes,
        "events_bytes": events_bytes,
        "events_rows": event_rows,
        "open_count": open_count,
        "factor_sha": factor_sha,
        "prefix": prefix,
        "source": source,
    }
    if with_meta:
        meta = {
            "schema": "w3-fixture-meta-synthetic",
            "strategy_id": strategy_id,
            "strategy_version": "1.0.0",
            "config_version": "cfg-w3-test",
            "prefix": prefix,
            "spec_sha256": source.locks.raw_spec_sha256,
            "ir_sha256": source.locks.raw_ir_sha256,
            "python_sha256": source.locks.python_sha256,
            "protected_config_sha256": source.locks.protected_config_sha256,
            "params_sha256": config["params_sha256"],
            "calendar_sha256": calendar_sha,
            "factor_sha256": factor_sha,
            "symbol": bp.security_code,
            "fast_window": bp.fast_window,
            "slow_window": bp.slow_window,
            "lookback": bp.lookback,
            "round_lot": bp.round_lot,
            "min_listing_days": bp.min_listing_days,
            "tick_size": 0.01,
            "source_config_sha256": config_sha,
            "warmup_dates": warmup,
            "eval_dates": n,
            "day_inputs": n,
            "open_events": open_count,
        }
        if meta_overrides:
            meta.update(meta_overrides)
        (root / "fixture_meta.json").write_bytes(raw_json(meta))
        result["meta"] = meta
    return result


def load_fixture_set(fixture: dict[str, Any], *, extra_files: dict[str, str] | None = None) -> g1.FixtureSet:
    return g1.load_fixtures(fixture["root"], fixture["source"], extra_fixture_files=extra_files)


def row(
    impl: str,
    *,
    day: str = "2024-01-02",
    asof: str = "2024-01-02T09:30:00+08:00",
    seq: int = 1,
    symbol: str = "SYM",
    ordinal: int = 0,
    fast: str | None = "10.00",
    slow: str | None = "9.00",
    intent: str = "BUY",
    side: str | None = None,
    qty: int = 100,
    price: str | None = "10.00",
    tick: str = "0.01",
    reason: str = "NEW",
    case: str = "C1",
    strategy: str = "S1",
) -> dict[str, Any]:
    if side is None:
        side = intent
    return {
        "impl": impl,
        "case": case,
        "strategy": strategy,
        "day": day,
        "asof": asof,
        "seq": seq,
        "symbol": symbol,
        "ordinal": ordinal,
        "fast": fast,
        "slow": slow,
        "intent": intent,
        "side": side,
        "qty": qty,
        "price": price,
        "tick": tick,
        "reason": reason,
    }


def two_year_dates(n: int = 260) -> list[str]:
    first = [dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(130)]
    second = [dt.date(2025, 1, 1) + dt.timedelta(days=i) for i in range(n - 130)]
    return [d.isoformat() for d in first + second]


def uniform_tracks(
    *,
    intent: str = "BUY",
    fast: str | None = "10.00",
    slow: str | None = "9.00",
    price: str | None = "10.00",
    qty: int = 100,
    reason: str = "NEW",
    n: int = 260,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    py_rows = []
    rs_rows = []
    for day in two_year_dates(n):
        asof = f"{day}T09:30:00+08:00"
        py_rows.append(
            row(
                "python",
                day=day,
                asof=asof,
                fast=fast,
                slow=slow,
                intent=intent,
                qty=qty,
                price=price,
                reason=reason,
            )
        )
        rs_rows.append(
            row(
                "rust",
                day=day,
                asof=asof,
                fast=fast,
                slow=slow,
                intent=intent,
                qty=qty,
                price=price,
                reason=reason,
            )
        )
    return py_rows, rs_rows


def run_reconcile(
    py_rows: list[dict[str, Any]],
    rs_rows: list[dict[str, Any]],
    *,
    tick_map: dict[str, Decimal] | None = None,
    fixture_hash: str = "0" * 64,
    expected_days: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    return g1.reconcile_tracks(
        g1._encode_jsonl(py_rows),
        g1._encode_jsonl(rs_rows),
        tick_by_symbol=tick_map if tick_map is not None else {"SYM": Decimal("0.01")},
        round_lot=100,
        fixture_hash=fixture_hash,
        expected_days=expected_days,
        expected_warmup_days=20,
    )


def expect_error(code: str, fn: Any):
    with pytest.raises(rr.PathBRenderError) as exc:
        fn()
    assert exc.value.code == code
    return exc.value


# ---------------------------------------------------------------------------
# Preconditions, module surface, manifest verification
# ---------------------------------------------------------------------------


def test_frozen_sdd_and_baseline_constants():
    assert g1.SPEC_B_G1_ID == "SPEC-B-G1-001"
    assert g1.SDD_VERSION == "1.0.0"
    assert g1.JOIN_KEYS == ("case", "strategy", "day", "asof", "seq", "symbol", "ordinal")
    assert len(g1.OUTPUT_COLUMNS) == 16
    assert g1.RELATIVE_TOLERANCE == Decimal("1e-9")
    assert g1.MIN_VALID_DAYS == 252 and g1.MIN_YEARS == 2
    assert len(g1.EXPECTED_VENDOR_CRATES) == 11
    assert SDD_SHA.startswith("324abe1b")
    assert BASELINE_SHA.startswith("b09f9481")


def test_diagnostic_eight_fields_via_shared_w2_error():
    err = expect_error(
        "E11",
        lambda: g1.parse_track_bytes(b"", impl="python"),
    )
    data = err.to_dict()
    assert set(data) == {
        "code",
        "stage",
        "strategy_id",
        "node_id",
        "day",
        "expected",
        "actual",
        "source_hash",
    }
    assert data["code"] == "E11" and data["stage"] == "parity"


def test_verify_manifest_dir_ok_and_negative_controls(short_tmp):
    root = short_tmp / "m"
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_bytes(b"a\n")
    (root / "sub" / "b.txt").write_bytes(b"b\n")
    a_dig = sha(b"a\n")
    b_dig = sha(b"b\n")
    manifest = f"{a_dig}  a.txt\n{b_dig}  sub/b.txt\n"
    (root / "MANIFEST-SHA256.txt").write_text(manifest, encoding="utf-8", newline="\n")
    manifest_sha = sha(manifest)
    ok = g1.verify_manifest_dir(root, expected_manifest_sha256=manifest_sha)
    assert ok["ok"] is True and ok["entries"] == 2
    # manifest hash mismatch
    bad_hash = g1.verify_manifest_dir(root, expected_manifest_sha256="0" * 64)
    assert bad_hash["ok"] is False
    # extra file
    (root / "sub" / "c.txt").write_bytes(b"c\n")
    extra = g1.verify_manifest_dir(root)
    assert extra["ok"] is False and extra["extra"] == ["sub/c.txt"]
    (root / "sub" / "c.txt").unlink()
    # missing file
    (root / "a.txt").unlink()
    missing = g1.verify_manifest_dir(root)
    assert missing["ok"] is False and missing["missing"] == ["a.txt"]
    (root / "a.txt").write_bytes(b"a\n")
    # byte mismatch
    (root / "sub" / "b.txt").write_bytes(b"changed\n")
    mismatch = g1.verify_manifest_dir(root)
    assert mismatch["ok"] is False and len(mismatch["mismatches"]) == 1
    (root / "sub" / "b.txt").write_bytes(b"b\n")


def test_verify_manifest_dir_exclude_prefixes_and_allow_extra(short_tmp):
    root = short_tmp / "m2"
    (root / "build").mkdir(parents=True)
    (root / "a.txt").write_bytes(b"a\n")
    (root / "build" / "x.bin").write_bytes(b"x")
    a_dig = sha(b"a\n")
    manifest = f"{a_dig}  a.txt\n"
    (root / "MANIFEST-SHA256.txt").write_text(manifest, encoding="utf-8", newline="\n")
    res = g1.verify_manifest_dir(root, exclude_prefixes=("build/",), allow_extra=("note.txt",))
    assert res["ok"] is True
    (root / "note.txt").write_bytes(b"n\n")
    res2 = g1.verify_manifest_dir(root, exclude_prefixes=("build/",), allow_extra=("note.txt",))
    assert res2["ok"] is True
    res3 = g1.verify_manifest_dir(root, exclude_prefixes=("build/",))
    assert res3["ok"] is False and res3["extra"] == ["note.txt"]


def test_verify_manifest_rejects_crlf_and_bad_lines(short_tmp):
    root = short_tmp / "m3"
    root.mkdir()
    (root / "a.txt").write_bytes(b"a\n")
    a_dig = sha(b"a\n")
    (root / "MANIFEST-SHA256.txt").write_bytes(f"{a_dig}  a.txt\r\n".encode("utf-8"))
    assert g1.verify_manifest_dir(root)["ok"] is False
    (root / "MANIFEST-SHA256.txt").write_bytes(b"not-a-manifest-line\n")
    assert g1.verify_manifest_dir(root)["ok"] is False


# ---------------------------------------------------------------------------
# Source validation + rendered crate lock
# ---------------------------------------------------------------------------


def test_load_source_and_render_synthetic_locks(synthetic_source_bundle):
    prepared = synthetic_source_bundle["prepared"]
    assert prepared.source.strategy_id == "pathb_w3_g1_synthetic"
    assert 300 <= prepared.rendered["rust/Cargo.toml"]["bytes"] < 600
    assert prepared.rendered["rust/src/lib.rs"]["bytes"] > 1000
    assert prepared.python_raw == synthetic_source_bundle["py_raw"]
    assert prepared.spec_raw == synthetic_source_bundle["spec_raw"]
    assert "pub mod pathb_core" in prepared.crate.lib_rs
    assert "SignalEngine" in prepared.crate.lib_rs


def test_load_source_and_render_expected_lock_mismatch_e01(synthetic_source_bundle):
    with pytest.raises(rr.PathBRenderError) as exc:
        g1.load_source_and_render(
            synthetic_source_bundle["spec_raw"],
            synthetic_source_bundle["ir_raw"],
            synthetic_source_bundle["py_raw"],
            expected_rendered={"rust/src/lib.rs": "f" * 64},
        )
    assert exc.value.code == "E01"
    assert "RENDERED_LOCK_MISMATCH" in str(exc.value)


def test_load_source_and_render_expected_python_lock_mismatch_e01(synthetic_source_bundle):
    with pytest.raises(rr.PathBRenderError) as exc:
        g1.load_source_and_render(
            synthetic_source_bundle["spec_raw"],
            synthetic_source_bundle["ir_raw"],
            synthetic_source_bundle["py_raw"],
            expected_python_sha256="0" * 64,
        )
    assert exc.value.code == "E01"


def test_load_source_and_render_rejects_include_true_legacy_python_e05():
    spec = base_spec()
    bad_py = PY_TEMPLATE.format(code="600570.SH", lookback=20, fast=5, slow=10).replace(
        "include=False", "include=True"
    )
    with pytest.raises(rr.PathBRenderError) as exc:
        g1.load_source_and_render(
            raw_json(spec),
            raw_json(build_strategy_ir(spec).to_dict()),
            bad_py,
        )
    assert exc.value.code == "E05"


# ---------------------------------------------------------------------------
# Frozen fixture validation (b.day.v1 strict 2s + events/accounts/capital)
# ---------------------------------------------------------------------------


def test_fixture_validation_valid_and_fixture_hash(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, with_meta=False)
    loaded = load_fixture_set(fx)
    assert len(loaded.eval_dates) == 3
    assert len(loaded.warmup_dates) == 20
    assert len(loaded.calendar_dates) == 23
    assert len(loaded.day_inputs) == 3
    assert all(len(item.history) == 20 for item in loaded.day_inputs.values())
    assert len(loaded.fixture_hash) == 64
    assert all(len(entry[2]) == 64 for entry in loaded.fixture_entries)
    # deterministic + sensitive to extra fixture file content
    extra1 = short_tmp / "mirror_qs.csv"
    extra1.write_bytes(b"v1\n")
    h1 = load_fixture_set(fx, extra_files={"extra/note.txt": str(extra1)}).fixture_hash
    extra1.write_bytes(b"v2\n")
    h2 = load_fixture_set(fx, extra_files={"extra/note.txt": str(extra1)}).fixture_hash
    assert h1 != h2


def test_fixture_meta_validated_against_source_and_config(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, with_meta=True)
    loaded = load_fixture_set(fx)
    assert loaded.meta["strategy_id"] == loaded.source_config["strategy_id"]
    assert loaded.meta["calendar_sha256"] == sha(loaded.calendar_bytes)
    # meta symbol drift
    bad = make_fixture(
        short_tmp / "fx2",
        synthetic_source_bundle,
        meta_overrides={"symbol": "600000.SH"},
    )
    err = expect_error("E06", lambda: load_fixture_set(bad))
    assert "META_SYMBOL_MISMATCH" in str(err)
    # meta spec hash drift
    bad2 = make_fixture(
        short_tmp / "fx3",
        synthetic_source_bundle,
        meta_overrides={"spec_sha256": "0" * 64},
    )
    err2 = expect_error("E01", lambda: load_fixture_set(bad2))
    assert "META_SPEC_SHA256_MISMATCH" in str(err2)
    # meta day count drift
    bad3 = make_fixture(
        short_tmp / "fx4",
        synthetic_source_bundle,
        meta_overrides={"day_inputs": 99},
    )
    err3 = expect_error("E06", lambda: load_fixture_set(bad3))
    assert "META_DAY_INPUTS_COUNT_MISMATCH" in str(err3)


def test_source_config_parameter_hash_and_drift_e01(short_tmp, synthetic_source_bundle):
    def bad_hash(cfg):
        cfg["params_sha256"] = "0" * 64

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, config_mutator=bad_hash)
    err = expect_error("E01", lambda: load_fixture_set(fx))
    assert "SOURCE_PARAMS_SHA256_MISMATCH" in str(err)

    def bad_param(cfg):
        cfg["parameters"]["fast_window"] = 3
        cfg["params_sha256"] = g1._expected_params_sha(cfg["parameters"])

    fx2 = make_fixture(short_tmp / "fx2", synthetic_source_bundle, config_mutator=bad_param)
    err2 = expect_error("E01", lambda: load_fixture_set(fx2))
    assert "SOURCE_PARAMETER_DRIFT" in str(err2)


def test_calendar_duplicate_and_unsorted_e06(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle)
    path = fx["root"] / "trading_calendar.json"
    cal = json.loads(path.read_text(encoding="utf-8"))
    cal["dates"][5], cal["dates"][6] = cal["dates"][6], cal["dates"][5]
    path.write_bytes(raw_json(cal))
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "TRADING_CALENDAR_NOT_UNIQUE_ASCENDING" in str(err)


def test_day_input_file_set_mismatch_e06(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle)
    first = sorted((fx["root"] / "inputs").glob("*.json"))[0]
    first.unlink()
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "DAY_INPUT_SET_MISMATCH" in str(err)


def test_day_input_filename_mismatch_e06(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle)
    first = sorted((fx["root"] / "inputs").glob("*.json"))[0]
    first.rename(first.with_name("wrong-name.json"))
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "DAY_INPUT_FILENAME_MISMATCH" in str(err)


def test_day_input_spec_hash_mismatch_e01(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        payload["spec_sha256"] = "0" * 64
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E01", lambda: load_fixture_set(fx))
    assert "SPEC_SHA256_MISMATCH" in str(err)


@pytest.mark.parametrize("count", [0, 17, 19, 21])
def test_day_input_strict_2s_length_gate_e06(short_tmp, synthetic_source_bundle, count):
    def mutate(index, payload, raw):
        if index == 0:
            if count == 0:
                payload["history"] = []
            elif count < len(payload["history"]):
                payload["history"] = payload["history"][:count]
            else:
                while len(payload["history"]) < count:
                    payload["history"].append(copy.deepcopy(payload["history"][-1]))
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "HISTORY_LENGTH_NOT_2S" in str(err)


def test_day_input_history_contiguity_and_last_prev_date_e06(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        if index == 0:
            payload["history"][3]["day"] = payload["history"][2]["day"]
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "HISTORY_DAY_NOT_CONTIGUOUS_CALENDAR" in str(err)

    def mutate_last(index, payload, raw):
        if index == 0:
            payload["prev_date"] = payload["history"][-2]["day"]
        return raw_json(payload)

    fx2 = make_fixture(short_tmp / "fx2", synthetic_source_bundle, day_mutator=mutate_last)
    err2 = expect_error("E06", lambda: load_fixture_set(fx2))
    assert "PREV_DATE_NOT_PRIOR_TRADING_DAY" in str(err2) or "HISTORY_LAST_DAY_NOT_PREV_DATE" in str(err2)


def test_day_input_wrong_symbol_e06(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        if index == 0:
            payload["symbol"] = "600000.SH"
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "SYMBOL_NOT_SPEC_UNIVERSE" in str(err)


def test_day_input_visible_after_asof_e05(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        if index == 0:
            payload["history"][-1]["visible_at"] = f"{payload['date']}T09:00:01+08:00"
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E05", lambda: load_fixture_set(fx))
    assert "HISTORY_VISIBLE_AFTER_ASOF" in str(err)


def test_day_input_duplicate_key_and_bom_e06(short_tmp, synthetic_source_bundle):
    def dup_mutator(index, payload, raw):
        if index == 0:
            return raw.replace(b'"schema": "b.day.v1",', b'"schema": "b.day.v1", "schema": "b.day.v1",', 1)
        return raw

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=dup_mutator)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "DUPLICATE_JSON_KEY" in str(err)

    def bom_mutator(index, payload, raw):
        return b"\xef\xbb\xbf" + raw if index == 0 else raw

    fx2 = make_fixture(short_tmp / "fx2", synthetic_source_bundle, day_mutator=bom_mutator)
    err2 = expect_error("E06", lambda: load_fixture_set(fx2))
    assert "BOM_REJECTED" in str(err2)


def test_account_partial_sellable_and_t1_conflicts_e07(short_tmp, synthetic_source_bundle):
    # Mirror 02 initial partial-sellable account (total 2000 / available 1000 / frozen 1000).
    fx = make_fixture(
        short_tmp / "fx",
        synthetic_source_bundle,
        accounts={0: {"amount": 2000, "enable_amount": 1000, "bought_today": 1000}},
    )
    err = expect_error("E07", lambda: load_fixture_set(fx))
    assert "PARTIAL_SELLABLE_POSITION" in str(err)

    fx2 = make_fixture(
        short_tmp / "fx2",
        synthetic_source_bundle,
        accounts={0: {"amount": 2000, "enable_amount": 2000, "bought_today": 1000}},
    )
    err2 = expect_error("E07", lambda: load_fixture_set(fx2))
    assert "T1_OR_PARTIAL_AVAILABILITY_CONTRADICTION" in str(err2)


def test_account_and_capital_e07_guards(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, capital_override={"auto_adjust": True})
    err = expect_error("E07", lambda: load_fixture_set(fx))
    assert "AUTO_ADJUST_FORBIDDEN" in str(err)

    def drop_key(cfg):
        del cfg["capital"]["min_interval_sec"]

    fx2 = make_fixture(short_tmp / "fx2", synthetic_source_bundle, config_mutator=drop_key)
    err2 = expect_error("E07", lambda: load_fixture_set(fx2))
    assert "MISSING_FIELD" in str(err2)

    fx3 = make_fixture(
        short_tmp / "fx3",
        synthetic_source_bundle,
        accounts={0: {"cash": 200000.0}},
    )
    err3 = expect_error("E07", lambda: load_fixture_set(fx3))
    assert "CASH_EXCEEDS_STRATEGY_LIMIT" in str(err3)


def test_capital_config_drift_e07(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        if index == 0:
            payload["capital"]["realized_pnl"] = 1.0
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E07", lambda: load_fixture_set(fx))
    assert "CAPITAL_CONFIG_DRIFT" in str(err)


def test_events_duplicate_open_and_missing_open_e06(short_tmp, synthetic_source_bundle):
    def duplicate(rows):
        first = rows[0]
        dup = copy.deepcopy(first)
        dup["seq"] = 2
        return [first, dup] + rows[1:]

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, events_mutator=duplicate)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "DUPLICATE_OFFICIAL_OPEN_EVENT" in str(err)

    def remove_first_day(rows):
        return [row for row in rows if row["day"] != rows[0]["day"]]

    fx2 = make_fixture(short_tmp / "fx2", synthetic_source_bundle, events_mutator=remove_first_day)
    err2 = expect_error("E06", lambda: load_fixture_set(fx2))
    assert "MISSING_OFFICIAL_OPEN_WITHOUT_HALT_EVIDENCE" in str(err2)


def test_events_suspended_with_open_e06(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        if index == 0:
            payload["selection"]["is_suspended"] = True
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, day_mutator=mutate)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "SUSPENDED_STOCK_HAS_OFFICIAL_OPEN" in str(err)


def test_events_tick_and_clock_and_band_e06_e05(short_tmp, synthetic_source_bundle):
    def wrong_tick(rows):
        rows[0]["tick_size"] = 0.02
        return rows

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, events_mutator=wrong_tick)
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "INVALID_TICK_SIZE" in str(err)

    def wrong_ts(rows):
        rows[0]["snapshot"]["quotes"]["600570.SH"]["ts"] = rows[0]["day"] + "T09:30:01+08:00"
        return rows

    fx2 = make_fixture(short_tmp / "fx2", synthetic_source_bundle, events_mutator=wrong_ts)
    err2 = expect_error("E06", lambda: load_fixture_set(fx2))
    assert "STALE_OR_UNALIGNED_QUOTE_TS" in str(err2)

    def outside_band(rows):
        rows[0]["snapshot"]["open"] = 12.0
        rows[0]["snapshot"]["quotes"]["600570.SH"]["last_price"] = 12.0
        return rows

    fx3 = make_fixture(short_tmp / "fx3", synthetic_source_bundle, events_mutator=outside_band)
    err3 = expect_error("E06", lambda: load_fixture_set(fx3))
    assert "OPEN_OUTSIDE_LIMIT_BAND" in str(err3)

    def auction_fallback(rows):
        rows[0]["open_source"] = "auction_last_price_fallback"
        return rows

    fx4 = make_fixture(short_tmp / "fx4", synthetic_source_bundle, events_mutator=auction_fallback)
    err4 = expect_error("E05", lambda: load_fixture_set(fx4))
    assert "AUCTION_FALLBACK_NOT_OFFICIAL_OPEN" in str(err4)

    def wrong_day(rows):
        rows[0]["day"] = "2024-01-01"
        return rows

    fx5 = make_fixture(short_tmp / "fx5", synthetic_source_bundle, events_mutator=wrong_day)
    err5 = expect_error("E06", lambda: load_fixture_set(fx5))
    assert "EVENT_DAY_NOT_IN_EVAL" in str(err5)


def test_events_crlf_rejected_e06(short_tmp, synthetic_source_bundle):
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle)
    path = fx["root"] / "events.jsonl"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    err = expect_error("E06", lambda: load_fixture_set(fx))
    assert "JSONL_CRLF" in str(err)


# ---------------------------------------------------------------------------
# Python reference track (approved strategy + independent execution contract)
# ---------------------------------------------------------------------------


def test_python_track_buy_sell_equal_limit_up(short_tmp, synthetic_source_bundle):
    fx = make_fixture(
        short_tmp / "fx",
        synthetic_source_bundle,
        modes=("buy", "sell", "equal", "buy"),
        opens={3: (11.0, 11.0, 9.0)},
    )
    loaded = load_fixture_set(fx)
    rows, stats = g1.run_python_track(loaded, loaded_source(loaded), case="T")
    assert len(rows) == 4
    assert [r["intent"] for r in rows] == ["BUY", "SELL", "NONE", "BLOCK"]
    assert [r["reason"] for r in rows] == ["NEW", "Rebalance", "EQUAL", "LIMIT_UP"]
    assert rows[0]["qty"] == 10000 and rows[0]["price"] == "10.00"
    assert rows[0]["fast"] == "10.00" and rows[0]["slow"] == "9.50"
    assert rows[1]["qty"] == 2000 and rows[1]["price"] == "10.00"
    assert rows[1]["fast"] == "9.00" and rows[1]["slow"] == "9.50"
    assert rows[2]["qty"] == 0 and rows[2]["price"] is None and rows[2]["fast"] == "10.00"
    assert rows[3]["qty"] == 0 and rows[3]["price"] is None and rows[3]["reason"] == "LIMIT_UP"
    assert stats["buy"] == 1 and stats["sell"] == 1 and stats["none"] == 1 and stats["block"] == 1


def loaded_source(fixtures: g1.FixtureSet) -> rr.ValidatedSource:
    # Reuse the source object via the module-level synthetic bundle when possible.
    return _CURRENT_SOURCE[0]


_CURRENT_SOURCE: list[Any] = [None]


@pytest.fixture(autouse=True)
def _bind_synthetic_source(synthetic_source_bundle):
    _CURRENT_SOURCE[0] = synthetic_source_bundle["prepared"].source


def test_python_track_below_lot_and_zero_cash(short_tmp, synthetic_source_bundle):
    fx = make_fixture(
        short_tmp / "fx",
        synthetic_source_bundle,
        modes=("buy", "buy"),
        accounts={0: {"cash": 50.0}, 1: {"cash": 0.0}},
    )
    # capital max_position must cover cash; 100000 does.
    loaded = load_fixture_set(fx)
    rows, _ = g1.run_python_track(loaded, loaded_source(loaded), case="T")
    assert [r["intent"] for r in rows] == ["BLOCK", "BLOCK"]
    assert [r["reason"] for r in rows] == ["BELOW_LOT", "ZERO_CASH"]
    assert all(r["qty"] == 0 and r["price"] is None for r in rows)


def test_python_track_limit_down_block(short_tmp, synthetic_source_bundle):
    fx = make_fixture(
        short_tmp / "fx",
        synthetic_source_bundle,
        modes=("sell",),
        opens={0: (9.0, 11.0, 9.0)},
    )
    loaded = load_fixture_set(fx)
    rows, _ = g1.run_python_track(loaded, loaded_source(loaded), case="T")
    assert len(rows) == 1
    assert rows[0]["intent"] == "BLOCK" and rows[0]["reason"] == "LIMIT_DOWN"
    assert rows[0]["qty"] == 0 and rows[0]["price"] is None
    assert rows[0]["fast"] == "9.00" and rows[0]["slow"] == "9.50"


def test_python_track_halted_day_block(short_tmp, synthetic_source_bundle):
    fx = make_fixture(
        short_tmp / "fx",
        synthetic_source_bundle,
        modes=("buy", "halted"),
    )
    loaded = load_fixture_set(fx)
    rows, stats = g1.run_python_track(loaded, loaded_source(loaded), case="T")
    assert len(rows) == 2
    assert rows[0]["intent"] == "BUY"
    assert rows[1]["intent"] == "BLOCK"
    assert rows[1]["reason"] == "HALTED"
    assert rows[1]["fast"] is None and rows[1]["slow"] is None
    assert rows[1]["qty"] == 0 and rows[1]["price"] is None
    assert stats["halted"] == 1


def test_python_track_disabled_day_none_disabled(short_tmp, synthetic_source_bundle):
    fx = make_fixture(
        short_tmp / "fx",
        synthetic_source_bundle,
        modes=("buy",),
        capital_override={"is_use": False},
    )
    loaded = load_fixture_set(fx)
    rows, stats = g1.run_python_track(loaded, loaded_source(loaded), case="T")
    assert len(rows) == 1
    assert rows[0]["intent"] == "NONE" and rows[0]["reason"] == "DISABLED"
    assert rows[0]["fast"] is None and rows[0]["slow"] is None
    assert rows[0]["qty"] == 0 and rows[0]["price"] is None
    assert stats["disabled"] == 1


def test_python_track_not_selected_day(short_tmp, synthetic_source_bundle):
    def mutate(index, payload, raw):
        if index == 0:
            payload["selection"]["is_st"] = True
        return raw_json(payload)

    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, modes=("buy",), day_mutator=mutate)
    loaded = load_fixture_set(fx)
    rows, _ = g1.run_python_track(loaded, loaded_source(loaded), case="T")
    assert len(rows) == 1
    assert rows[0]["intent"] == "NONE" and rows[0]["reason"] == "NOT_SELECTED"
    assert rows[0]["fast"] is None and rows[0]["slow"] is None


# ---------------------------------------------------------------------------
# 7-key reconciliation, tolerance boundaries, negative controls
# ---------------------------------------------------------------------------


def test_reconcile_pass_full_sequence():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    diff, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "PASS"
    assert parity["days"] == 260 and parity["years"] == 2
    assert parity["key_count"] == 260 and parity["matched_keys"] == 260
    assert parity["failure_total"] == 0 and parity["mismatch_keys"] == 0
    assert parity["direction_agreement_percent"] == "100.000000"
    assert parity["required_denominator"] == 260
    assert parity["trigger_signals"] == 260
    assert parity["max_fast_rel_error"]["value"] == "0"
    assert parity["max_price_abs_error"]["value"] == "0.00"
    assert all(d["ok"] for d in diff)
    assert len(diff) == 260
    assert sum(1 for d in diff if d["first_error"]) == 0
    for entry in diff[:13]:
        assert entry["direction_equal"] is True
        assert entry["python_row"]["impl"] == "python"
        assert entry["rust_row"]["impl"] == "rust"
        assert entry["missing"] == {"python": False, "rust": False}
        assert entry["duplicate"] == {"python": False, "rust": False}


def test_reconcile_diff_fields_and_first_error_flag():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    idx = 7
    rs_rows[idx]["reason"] = "OTHER_REASON"
    diff, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "FAIL"
    assert parity["failures"]["reason_mismatch"] == 1
    assert parity["failure_total"] == 1
    assert parity["first_error"]["key"]["day"] == py_rows[idx]["day"]
    assert parity["first_error"]["mismatches"] == ["reason"]
    failing = [d for d in diff if not d["ok"]]
    assert len(failing) == 1
    assert failing[0]["first_error"] is True
    assert failing[0]["mismatches"] == ["reason"]
    for key in (
        "python_line",
        "rust_line",
        "python_row",
        "rust_row",
        "missing",
        "duplicate",
        "direction_equal",
        "fast_abs_diff",
        "fast_rel_diff",
        "slow_abs_diff",
        "slow_rel_diff",
        "price_abs_diff",
        "price_error_ticks",
    ):
        assert key in failing[0]


@pytest.mark.parametrize("field_name", ["intent", "side", "reason", "qty", "tick"])
def test_reconcile_exact_field_mismatch_param(field_name):
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    if field_name == "intent":
        rs_rows[3]["intent"] = "NONE"
        rs_rows[3]["side"] = "NONE"
        rs_rows[3]["qty"] = 0
        rs_rows[3]["price"] = None
    elif field_name == "side":
        rs_rows[3]["side"] = "NONE"
    elif field_name == "reason":
        rs_rows[3]["reason"] = "HOLD"
    elif field_name == "qty":
        rs_rows[3]["qty"] = 200
    elif field_name == "tick":
        _, parity = g1.reconcile_tracks(
            g1._encode_jsonl(py_rows),
            g1._encode_jsonl(
                [
                    {**r, "tick": "0.02"} if i == 3 else r
                    for i, r in enumerate(rs_rows)
                ]
            ),
            tick_by_symbol=None,
            round_lot=100,
            fixture_hash="0" * 64,
        )
        assert parity["verdict"] == "FAIL"
        assert parity["failures"]["tick_mismatch"] == 1
        assert parity["first_error"]["mismatches"] == ["tick"]
        return
    tick_map = {"SYM": Decimal("0.01")}
    diff, parity = run_reconcile(py_rows, rs_rows, tick_map=tick_map)
    assert parity["verdict"] == "FAIL"
    assert parity["failures"][f"{field_name}_mismatch"] == 1
    assert field_name in parity["first_error"]["mismatches"]


def test_reconcile_tick_authority_mismatch_invalid_input_e11():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    rs_rows[0]["tick"] = "0.02"
    with pytest.raises(rr.PathBRenderError) as exc:
        run_reconcile(py_rows, rs_rows, tick_map={"SYM": Decimal("0.01")})
    assert exc.value.code == "E11"
    assert "TRACK_TICK_AUTHORITY_MISMATCH" in str(exc.value)


def test_reconcile_price_tolerance_exact_one_tick_boundary():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    rs_rows[0]["price"] = "10.01"
    diff, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "PASS"
    assert parity["max_price_error_ticks"]["value"] == "1"
    assert parity["max_price_abs_error"]["value"] == "0.01"
    assert diff[0]["price_abs_diff"] == "0.01"
    # just beyond one tick
    rs_rows[0]["price"] = "10.0100001"
    _, parity2 = run_reconcile(py_rows, rs_rows)
    assert parity2["verdict"] == "FAIL"
    assert parity2["failures"]["price_mismatch"] == 1


def test_reconcile_price_null_presence_mismatch():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    rs_rows[0]["intent"] = "NONE"
    rs_rows[0]["side"] = "NONE"
    rs_rows[0]["qty"] = 0
    rs_rows[0]["price"] = None
    _, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "FAIL"
    assert parity["failures"]["price_mismatch"] == 1
    assert "price_presence" in parity["first_error"]["mismatches"]


def test_reconcile_fast_slow_relative_tolerance_boundary():
    py_rows, rs_rows = uniform_tracks(intent="BUY", fast="10.00", slow="9.00")
    # abs diff 1e-9 * 10 = 1e-8 => relative exactly 1e-9 passes
    rs_rows[0]["fast"] = "10.00000001"
    _, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "PASS"
    assert Decimal(parity["max_fast_rel_error"]["value"]) == Decimal("1E-9")
    # exceed tolerance
    rs_rows[0]["fast"] = "10.000000011"
    _, parity2 = run_reconcile(py_rows, rs_rows)
    assert parity2["verdict"] == "FAIL"
    assert parity2["failures"]["fast_mismatch"] == 1
    # P=0 accepts only R=0
    py2, rs2 = uniform_tracks(intent="BUY", fast="0.00", slow="0.00")
    _, pzero = run_reconcile(py2, rs2)
    assert pzero["verdict"] == "PASS"
    rs2[0]["fast"] = "0.01"
    _, pzero_bad = run_reconcile(py2, rs2)
    assert pzero_bad["verdict"] == "FAIL"
    assert pzero_bad["failures"]["fast_mismatch"] == 1


def test_reconcile_slow_mismatch_and_no_rounding_before_compare():
    py_rows, rs_rows = uniform_tracks(intent="BUY", slow="9.00")
    rs_rows[0]["slow"] = "9.000000001"  # rel ~1.1e-10 passes
    _, p1 = run_reconcile(py_rows, rs_rows)
    assert p1["verdict"] == "PASS"
    rs_rows[0]["slow"] = "9.0000000091"  # > 1e-9 fails
    _, p2 = run_reconcile(py_rows, rs_rows)
    assert p2["verdict"] == "FAIL"
    assert p2["failures"]["slow_mismatch"] == 1


def test_reconcile_missing_python_and_missing_rust_rows():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    _, p_missing_py = run_reconcile(py_rows[:-1], rs_rows)
    assert p_missing_py["verdict"] == "FAIL"
    assert p_missing_py["failures"]["missing_python"] == 1
    assert p_missing_py["key_count"] == 260
    _, p_missing_rs = run_reconcile(py_rows, rs_rows[:-1])
    assert p_missing_rs["verdict"] == "FAIL"
    assert p_missing_rs["failures"]["missing_rust"] == 1


def test_reconcile_duplicate_rows_both_sides():
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    py_rows.append(copy.deepcopy(py_rows[2]))
    _, p_dup_py = run_reconcile(py_rows, rs_rows)
    assert p_dup_py["verdict"] == "FAIL"
    assert p_dup_py["failures"]["duplicate_python"] == 1
    assert p_dup_py["python_rows"] == 261
    rs_rows.append(copy.deepcopy(rs_rows[4]))
    _, p_dup_rs = run_reconcile(py_rows[:-1], rs_rows)
    assert p_dup_rs["verdict"] == "FAIL"
    assert p_dup_rs["failures"]["duplicate_rust"] == 1


@pytest.mark.parametrize(
    "key_field,mutator",
    [
        ("case", lambda r: r.__setitem__("case", "CASE2")),
        ("strategy", lambda r: r.__setitem__("strategy", "S2")),
        ("day", lambda r: r.__setitem__("day", "2025-12-31")),
        ("asof", lambda r: r.__setitem__("asof", "2025-12-31T09:31:00+08:00")),
        ("seq", lambda r: r.__setitem__("seq", 2)),
        ("symbol", lambda r: r.__setitem__("symbol", "ALT")),
        ("ordinal", lambda r: r.__setitem__("ordinal", 1)),
    ],
)
def test_reconcile_per_join_key_negative_control(key_field, mutator):
    py_rows, rs_rows = uniform_tracks(intent="BUY")
    mutator(rs_rows[5])
    tick_map = {"SYM": Decimal("0.01"), "ALT": Decimal("0.01")}
    _, parity = run_reconcile(py_rows, rs_rows, tick_map=tick_map)
    assert parity["verdict"] == "FAIL"
    assert parity["failures"]["missing_python"] == 1
    assert parity["failures"]["missing_rust"] == 1
    # join key mutation creates an extra key and leaves one unmatched
    assert parity["key_count"] == 261
    assert key_field in parity["first_error"]["key"]


def test_reconcile_denominator_requirements_252_days_two_years():
    # 251 unique days fails the minimum-day gate
    py_rows, rs_rows = uniform_tracks(intent="BUY", n=251)
    py_rows = [r for r in py_rows if not r["day"].startswith("2025")]
    rs_rows = [r for r in rs_rows if not r["day"].startswith("2025")]
    # 131 days in 2024 only -> <252 days and <2 years
    _, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "FAIL"
    assert parity["days"] == 130  # 251 split has 130 in 2024
    assert parity["years"] == 1
    assert parity["denominator_ok"] is False
    # 252+ days across two years passes
    py2, rs2 = uniform_tracks(intent="BUY", n=260)
    _, parity2 = run_reconcile(py2, rs2)
    assert parity2["verdict"] == "PASS"
    assert parity2["days"] == 260 and parity2["years"] == 2


def test_reconcile_empty_sequence_and_all_none_fail():
    # 260 days of NONE -> empty trigger sequence is invalid even though all match
    py_rows, rs_rows = uniform_tracks(
        intent="NONE", price=None, qty=0, reason="HOLD", fast="10.00", slow="9.00"
    )
    _, parity = run_reconcile(py_rows, rs_rows)
    assert parity["verdict"] == "FAIL"
    assert parity["empty_signal_sequence"] is True
    assert parity["trigger_signals"] == 0


@pytest.mark.parametrize(
    "mutator,needle",
    [
        (lambda r: r.__setitem__("intent", "buy"), "DIRECTION_ENUM_INVALID"),
        (lambda r: r.__setitem__("side", "long"), "DIRECTION_ENUM_INVALID"),
        (lambda r: r.__setitem__("qty", -1), "TRACK_INTEGER_FIELD_INVALID"),
        (lambda r: r.__setitem__("qty", True), "TRACK_INTEGER_FIELD_INVALID"),
        (lambda r: r.pop("reason"), "TRACK_ROW_COLUMNS_MISMATCH"),
        (lambda r: r.__setitem__("extra", 1), "TRACK_ROW_COLUMNS_MISMATCH"),
        (lambda r: r.__setitem__("impl", "other"), "TRACK_IMPL_MISMATCH"),
        (lambda r: r.__setitem__("price", "10.00"), "NONE_BLOCK_ROW_SHAPE_INVALID"),
        (lambda r: r.__setitem__("fast", "ten"), "INVALID_DECIMAL_STRING"),
        (lambda r: r.__setitem__("fast", None), "TRACK_MA_PARTIAL_NULL"),
        (lambda r: (r.__setitem__("fast", None), r.__setitem__("slow", None), r.__setitem__("reason", "NEW")), "UNCOMPUTED_INDICATORS_WITHOUT_PREBLOCK_EVIDENCE"),
    ],
)
def test_parse_track_malformed_row_e11(mutator, needle):
    py_rows, _ = uniform_tracks(intent="NONE", price=None, qty=0, reason="HOLD")
    mutator(py_rows[0])
    with pytest.raises(rr.PathBRenderError) as exc:
        g1.parse_track_bytes(
            g1._encode_jsonl(py_rows),
            impl="python",
            tick_by_symbol={"SYM": Decimal("0.01")},
        )
    assert exc.value.code == "E11"
    assert needle in str(exc.value)


def test_parse_track_rejects_missing_file_bom_crlf_duplicate_json_keys():
    py_rows, _ = uniform_tracks(intent="BUY")
    raw = g1._encode_jsonl(py_rows)
    with pytest.raises(rr.PathBRenderError) as e1_:
        g1.parse_track_bytes(raw.replace(b"\n", b"\r\n"), impl="python")
    assert e1_.value.code == "E11"
    with pytest.raises(rr.PathBRenderError) as e2_:
        g1.parse_track_bytes(b"\xef\xbb\xbf" + raw, impl="python")
    assert e2_.value.code == "E11"
    lines = raw.split(b"\n")
    lines[0] = lines[0][:-1] + b',"case":"C1"}'
    dup = b"\n".join(lines)
    with pytest.raises(rr.PathBRenderError) as e3_:
        g1.parse_track_bytes(dup, impl="python")
    assert e3_.value.code == "E11"


def test_parse_track_requires_order_shape_and_preblock_null():
    py_rows, _ = uniform_tracks(intent="BUY")
    py_rows[0]["qty"] = 150
    with pytest.raises(rr.PathBRenderError) as exc:
        g1.parse_track_bytes(g1._encode_jsonl(py_rows), impl="python", tick_by_symbol={"SYM": Decimal("0.01")})
    assert "ORDER_ROW_NOT_ROUND_LOT" in str(exc)
    py_rows, _ = uniform_tracks(intent="BUY")
    py_rows[0]["price"] = None
    with pytest.raises(rr.PathBRenderError) as exc2:
        g1.parse_track_bytes(g1._encode_jsonl(py_rows), impl="python", tick_by_symbol={"SYM": Decimal("0.01")})
    assert "ORDER_ROW_PRICE_NULL" in str(exc2)
    # pre-block null indicators allowed only with evidence reason
    py_rows, _ = uniform_tracks(intent="NONE", price=None, qty=0, reason="DISABLED", fast=None, slow=None)
    track = g1.parse_track_bytes(g1._encode_jsonl(py_rows), impl="python", tick_by_symbol={"SYM": Decimal("0.01")})
    assert len(track.rows) == 260


def test_deterministic_signal_id_and_sell_intent_validator(short_tmp, synthetic_source_bundle):
    payload = ["S1", "1.0.0", "a" * 64, "2025-01-02", "SYM", "SELL", "market_open", 0]
    expected = sha(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    assert (
        g1._deterministic_signal_id("S1", "1.0.0", "a" * 64, "2025-01-02", "SYM", "SELL")
        == expected
    )
    fx = make_fixture(short_tmp / "fx", synthetic_source_bundle, modes=("sell",))
    loaded = load_fixture_set(fx)
    cfg = loaded.source_config
    sell = {
        "day": loaded.eval_dates[0],
        "asof": f"{loaded.eval_dates[0]}T09:30:00+08:00",
        "seq": 1,
        "symbol": "600570.SH",
        "id": g1._deterministic_signal_id(
            cfg["strategy_id"], cfg["strategy_version"], cfg["params_sha256"],
            loaded.eval_dates[0], "600570.SH", "SELL",
        ),
        "strategy_id": cfg["strategy_id"],
        "quantity": 2000,
        "price": "10.00",
        "reason": "Rebalance",
        "target": 0,
    }
    rows = g1._validate_sell_intents(g1._encode_jsonl([sell]), fixtures=loaded, expected_sell_count=1)
    assert len(rows) == 1
    bad = copy.deepcopy(sell)
    bad["id"] = "0" * 64
    expect_error(
        "E11",
        lambda: g1._validate_sell_intents(g1._encode_jsonl([bad]), fixtures=loaded, expected_sell_count=1),
    )


# ---------------------------------------------------------------------------
# Real frozen fixture integration (read-only; no cargo)
# ---------------------------------------------------------------------------


def require_prep() -> None:
    if not PREP_ROOT.is_dir():
        pytest.skip(f"frozen W3 prep root unavailable: {PREP_ROOT}")


@pytest.fixture(scope="module")
def real_bundle(short_tmp_factory):
    require_prep()
    root = short_tmp_factory()
    e1 = PREP_ROOT / "e1-positive-600570"
    lock = json.loads((e1 / "e1-positive-locks.json").read_text(encoding="utf-8"))
    expected_locks = {
        "raw_spec_sha256": lock["spec"]["raw_sha256"],
        "canonical_spec_sha256": lock["spec"]["canonical_sha256"],
        "raw_ir_sha256": lock["ir"]["raw_sha256"],
        "canonical_ir_sha256": lock["ir"]["canonical_sha256"],
        "python_sha256": lock["python"]["sha256"],
        "protected_config_sha256": lock["protected_config"]["raw_lf_sha256"],
    }
    config_bytes = rr.DEFAULT_PROTECTED_CONFIG.read_bytes().replace(b"\r\n", b"\n")
    assert sha(config_bytes) == lock["protected_config"]["raw_lf_sha256"]
    cfg_path = root / "protected.json"
    cfg_path.write_bytes(config_bytes)
    prepared = g1.load_source_and_render(
        (e1 / "e1-positive-spec.json").read_bytes(),
        (e1 / "e1-positive-ir.json").read_bytes(),
        (e1 / "e1-positive-strategy.py").read_bytes(),
        config_path=cfg_path,
        expected_locks=expected_locks,
        expected_python_sha256=lock["python"]["sha256"],
        expected_rendered=lock["rendered"],
    )
    mirror = PREP_ROOT / "mirror"
    fixture_dir = PREP_ROOT / "w3-ready-fixtures" / "r2" / "fixtures"
    fixtures = g1.load_fixtures(
        fixture_dir,
        prepared.source,
        extra_fixture_files={
            "mirror/qs.csv": mirror / "qs.csv",
            "mirror/tdx.csv": mirror / "tdx.csv",
            "mirror/quest.csv": mirror / "quest.csv",
        },
    )
    return {"prepared": prepared, "fixtures": fixtures, "lock": lock}


@pytest.fixture(scope="module")
def short_tmp_factory():
    dirs: list[Path] = []

    def make() -> Path:
        path = Path(tempfile.mkdtemp(prefix="w3r_"))
        dirs.append(path)
        return path

    yield make
    for path in dirs:
        shutil.rmtree(path, ignore_errors=True)


def test_real_frozen_source_rendered_and_fixture_counts(real_bundle):
    prepared = real_bundle["prepared"]
    fixtures = real_bundle["fixtures"]
    lock = real_bundle["lock"]
    assert prepared.rendered_sha256()["rust/Cargo.toml"] == lock["rendered"]["rust/Cargo.toml"]["sha256"]
    assert prepared.rendered_sha256()["rust/src/lib.rs"] == lock["rendered"]["rust/src/lib.rs"]["sha256"]
    assert prepared.source.strategy_id == "e1_dual_ma_positive_draft_20261228"
    assert fixtures.meta["symbol"] == "600570.SH"
    assert len(fixtures.calendar_dates) == 505
    assert len(fixtures.warmup_dates) == 20
    assert len(fixtures.eval_dates) == 485
    assert len(fixtures.day_inputs) == 485
    assert len(fixtures.event_validations) == 485
    assert all(len(item.history) == 18 for item in fixtures.day_inputs.values())
    assert sum(1 for item in fixtures.day_inputs.values() if not item.selection_passed) == 0
    assert len(fixtures.fixture_hash) == 64
    # deterministic fixture hash across two loads
    again = g1.load_fixtures(
        PREP_ROOT / "w3-ready-fixtures" / "r2" / "fixtures",
        prepared.source,
        extra_fixture_files={
            "mirror/qs.csv": PREP_ROOT / "mirror" / "qs.csv",
            "mirror/tdx.csv": PREP_ROOT / "mirror" / "tdx.csv",
            "mirror/quest.csv": PREP_ROOT / "mirror" / "quest.csv",
        },
    )
    assert again.fixture_hash == fixtures.fixture_hash


def test_real_python_track_485_days_no_case_hardcoding(real_bundle):
    prepared = real_bundle["prepared"]
    fixtures = real_bundle["fixtures"]
    rows, stats = g1.run_python_track(fixtures, prepared.source, case="W3-G1")
    assert len(rows) == len(fixtures.eval_dates)
    assert stats["days"] == len(fixtures.eval_dates)
    assert stats["buy"] + stats["sell"] + stats["none"] + stats["block"] == len(rows)
    assert all(r["impl"] == "python" and r["case"] == "W3-G1" for r in rows)
    assert all(r["day"] in fixtures.day_inputs for r in rows)
    assert all(r["tick"] == "0.01" for r in rows)
    # Independent check of Python row indicators on first/middle/last days using numpy.
    import numpy as np

    for index in (0, 200, 484):
        row_item = rows[index]
        day = fixtures.day_inputs[row_item["day"]]
        closes = np.asarray([float(h.close_pre) for h in day.history], dtype=float)
        fast = f"{round(float(closes[-4:].mean()), 2):.2f}"
        slow = f"{round(float(closes[-9:].mean()), 2):.2f}"
        assert row_item["fast"] == fast
        assert row_item["slow"] == slow


def test_real_e01_day_input_spec_hash_mismatch(real_bundle):
    fixtures = real_bundle["fixtures"]
    date = fixtures.eval_dates[0]
    day = fixtures.day_inputs[date]
    raw = fixtures.day_input_raw[date]
    payload = json.loads(raw.decode("utf-8"))
    payload["spec_sha256"] = "0" * 64
    mutated = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    err = expect_error(
        "E01",
        lambda: rr.validate_day_input_bytes(
            mutated,
            expectation=day.expectation,
            calendar_days=fixtures.calendar_dates,
            path=fixtures.day_input_paths[date],
        ),
    )
    assert "SPEC_SHA256_MISMATCH" in str(err)


@pytest.mark.parametrize("new_len", [0, 17, 19])
def test_real_e06_strict_2s_length_gate(real_bundle, new_len):
    fixtures = real_bundle["fixtures"]
    date = fixtures.eval_dates[10]
    day = fixtures.day_inputs[date]
    assert len(day.history) == 2 * real_bundle["prepared"].source.blueprint.slow_window == 18
    raw = fixtures.day_input_raw[date]
    payload = json.loads(raw.decode("utf-8"))
    if new_len == 0:
        payload["history"] = []
    elif new_len < len(payload["history"]):
        payload["history"] = payload["history"][:new_len]
    else:
        while len(payload["history"]) < new_len:
            payload["history"].append(copy.deepcopy(payload["history"][-1]))
    mutated = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    err = expect_error(
        "E06",
        lambda: rr.validate_day_input_bytes(
            mutated,
            expectation=day.expectation,
            calendar_days=fixtures.calendar_dates,
            path=fixtures.day_input_paths[date],
        ),
    )
    assert "HISTORY_LENGTH_NOT_2S" in str(err)


def test_real_e06_event_negative_controls(real_bundle):
    fixtures = real_bundle["fixtures"]
    date = fixtures.eval_dates[20]
    day = fixtures.day_inputs[date]
    rows = [dict(r) for r in fixtures.events_rows_by_day[date]]
    assert len(rows) == 1
    first = copy.deepcopy(rows[0])
    seq_row = copy.deepcopy(first)
    seq_row["seq"] = 2
    err = expect_error(
        "E06",
        lambda: rr.validate_events(rows + [seq_row], day, expected_tick_size=Decimal("0.01")),
    )
    assert "DUPLICATE_OFFICIAL_OPEN_EVENT" in str(err)
    # suspended stock cannot have official open
    suspended_payload = json.loads(fixtures.day_input_raw[date].decode("utf-8"))
    suspended_payload["selection"]["is_suspended"] = True
    suspended_day = rr.validate_day_input_bytes(
        json.dumps(suspended_payload, ensure_ascii=False).encode("utf-8"),
        expectation=day.expectation,
        calendar_days=fixtures.calendar_dates,
        path=fixtures.day_input_paths[date],
    )
    err2 = expect_error(
        "E06",
        lambda: rr.validate_events(rows, suspended_day, expected_tick_size=Decimal("0.01")),
    )
    assert "SUSPENDED_STOCK_HAS_OFFICIAL_OPEN" in str(err2)
    # missing OPEN without halt evidence
    err3 = expect_error(
        "E06",
        lambda: rr.validate_events([], day, expected_tick_size=Decimal("0.01")),
    )
    assert "MISSING_OFFICIAL_OPEN_WITHOUT_HALT_EVIDENCE" in str(err3)


def test_real_e07_account_and_capital_negative_controls(real_bundle):
    fixtures = real_bundle["fixtures"]
    date = fixtures.eval_dates[30]
    day = fixtures.day_inputs[date]
    raw = fixtures.day_input_raw[date]
    payload = json.loads(raw.decode("utf-8"))
    # mirror 02 partial-sellable initial state -> E07
    payload["account"].update({"amount": 2000, "enable_amount": 1000, "bought_today": 1000})
    mutated = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    err = expect_error(
        "E07",
        lambda: rr.validate_day_input_bytes(
            mutated,
            expectation=day.expectation,
            calendar_days=fixtures.calendar_dates,
            path=fixtures.day_input_paths[date],
        ),
    )
    assert "PARTIAL_SELLABLE_POSITION" in str(err)
    # T+1 contradiction
    payload["account"].update({"amount": 2000, "enable_amount": 2000, "bought_today": 1000})
    mutated2 = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    err2 = expect_error(
        "E07",
        lambda: rr.validate_day_input_bytes(
            mutated2,
            expectation=day.expectation,
            calendar_days=fixtures.calendar_dates,
            path=fixtures.day_input_paths[date],
        ),
    )
    assert "T1_OR_PARTIAL_AVAILABILITY_CONTRADICTION" in str(err2)
    # auto_adjust true
    payload["account"].update({"amount": 0, "enable_amount": 0, "bought_today": 0})
    payload["capital"]["auto_adjust"] = True
    mutated3 = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    err3 = expect_error(
        "E07",
        lambda: rr.validate_day_input_bytes(
            mutated3,
            expectation=day.expectation,
            calendar_days=fixtures.calendar_dates,
            path=fixtures.day_input_paths[date],
        ),
    )
    assert "AUTO_ADJUST_FORBIDDEN" in str(err3)


def test_real_e01_source_config_and_meta_drift(real_bundle, short_tmp):
    # Render-lock mismatch against frozen E1 rendered hashes
    prepared = real_bundle["prepared"]
    e1 = PREP_ROOT / "e1-positive-600570"
    with pytest.raises(rr.PathBRenderError) as exc:
        g1.load_source_and_render(
            (e1 / "e1-positive-spec.json").read_bytes(),
            (e1 / "e1-positive-ir.json").read_bytes(),
            (e1 / "e1-positive-strategy.py").read_bytes(),
            config_path=None,
            expected_rendered={"rust/src/lib.rs": "0" * 64},
        )
    assert exc.value.code == "E01"


# ---------------------------------------------------------------------------
# Runtime helper contracts (build parser / lock verifier / adapter prefix)
# ---------------------------------------------------------------------------


def test_parse_test_result_vendor_summary():
    sample = """
running 2 tests
test g1_bridge_constraints::g1_bridge_implements_real_signal_engine_trait ... ok
test g1_driver::g1_real_trait_fixture_driver ... ok

test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
"""
    parsed = g1._parse_test_result(sample)
    assert parsed["passed"] == 2 and parsed["failed"] == 0 and parsed["ignored"] == 0
    assert any("g1_driver::g1_real_trait_fixture_driver ... ok" in line for line in parsed["test_lines"])


def test_cargo_lock_verifier_expected_11_registry_3_local(short_tmp):
    lock_lines = ["# This file is automatically @generated by Cargo.", "version = 4", ""]
    for (name, version), checksum in sorted(g1.EXPECTED_VENDOR_CRATES.items()):
        lock_lines += [
            "[[package]]",
            f'name = "{name}"',
            f'version = "{version}"',
            'source = "registry+https://github.com/rust-lang/crates.io-index"',
            f'checksum = "{checksum}"',
            "",
        ]
    for name in sorted(g1.LOCAL_CRATES):
        lock_lines += ["[[package]]", f'name = "{name}"', 'version = "0.1.0"', ""]
    path = short_tmp / "Cargo.lock"
    path.write_text("\n".join(lock_lines), encoding="utf-8", newline="\n")
    report = g1.verify_cargo_lock(path)
    assert report["ok"] is True
    assert report["registry_count"] == 11 and report["local_count"] == 3 and report["package_count"] == 14
    # tamper a checksum
    bad_text = path.read_text(encoding="utf-8").replace(
        g1.EXPECTED_VENDOR_CRATES[("serde", "1.0.229")], "0" * 64
    )
    path.write_text(bad_text, encoding="utf-8", newline="\n")
    bad = g1.verify_cargo_lock(path)
    assert bad["ok"] is False and bad["problems"]


def test_bridge_adapter_prefix_requires_real_trait_and_test_marker(short_tmp):
    vendor = short_tmp / "vendor"
    src = vendor / "project" / "src"
    src.mkdir(parents=True)
    lib = """
pub struct BridgeEngine;
impl RealSignalEngine for BridgeEngine {}

#[cfg(test)]
mod tests {
    #[test]
    fn old() {}
}
"""
    (src / "lib.rs").write_text(lib, encoding="utf-8", newline="\n")
    prefix, digest = g1._bridge_adapter_prefix(vendor)
    assert "impl RealSignalEngine for BridgeEngine" in prefix
    assert "#[cfg(test)]" not in prefix
    assert len(digest) == 64
    (src / "lib.rs").write_text("pub struct X;\n", encoding="utf-8", newline="\n")
    with pytest.raises(rr.PathBRenderError) as exc:
        g1._bridge_adapter_prefix(vendor)
    assert exc.value.code == "E10"


def test_two_decimal_float_format_matches_decimal_for_cent_grid():
    values = [10.0, 10.01, 9.9, 28.579999999999998, 33.3]
    for value in values:
        text = g1._two_decimal_from_float(value)
        assert g1._two_decimal_from_decimal(Decimal(str(value))) == text
        # formatting is stable and parses back to decimal on cent grid
        assert Decimal(text).as_tuple().exponent == -2


def test_run_full_g1_rejects_existing_run_dir_and_bad_spec_e01(short_tmp, synthetic_source_bundle):
    existing = short_tmp / "run"
    existing.mkdir()
    err = expect_error(
        "E09",
        lambda: g1.run_full_g1(
            spec_raw=synthetic_source_bundle["spec_raw"],
            ir_raw=synthetic_source_bundle["ir_raw"],
            python_source=synthetic_source_bundle["py_raw"],
            config_path=rr.DEFAULT_PROTECTED_CONFIG,
            fixtures_dir=short_tmp / "fx",
            vendor_pack_root=PREP_ROOT / "offline-vendor-pack",
            run_dir=existing,
            scratch_root=short_tmp / "scratch",
            j_schema_path=RO_EXTERNAL_J_SCHEMA,
            trading_core_commit="6839f9891def619b4332091f117ac6f04ab1106b",
            quantstudio_commit="7326d9bf95bbcceb991719bebb745e3c43b1cae9",
        ),
    )
    # bad spec lock fails at source before any run directory is created
    bad_spec = raw_json({**base_spec(), "strategy_id": "other"})
    err2 = expect_error(
        "E01",
        lambda: g1.run_full_g1(
            spec_raw=bad_spec,
            ir_raw=synthetic_source_bundle["ir_raw"],
            python_source=synthetic_source_bundle["py_raw"],
            config_path=rr.DEFAULT_PROTECTED_CONFIG,
            fixtures_dir=short_tmp / "fx",
            vendor_pack_root=PREP_ROOT / "offline-vendor-pack",
            run_dir=short_tmp / "run2",
            scratch_root=short_tmp / "scratch2",
            j_schema_path=RO_EXTERNAL_J_SCHEMA,
            trading_core_commit="6839f9891def619b4332091f117ac6f04ab1106b",
            quantstudio_commit="7326d9bf95bbcceb991719bebb745e3c43b1cae9",
        ),
    )
    assert err2.code == "E01"
