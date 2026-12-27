"""Path B W2 tests: SPEC-B-MAP-001 rendering/mapping and SPEC-B-REJECT-001."""

from __future__ import annotations

import ast
import copy
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from quantstudio.strategy_compiler import render_rust as rr
from quantstudio.strategy_compiler.build_strategy_ir import build_strategy_ir

ROOT = Path(__file__).resolve().parents[1]
SDD_SPEC = Path(
    r"C:\Users\Administrator\.orca\bots\antigravity-2\memory\path-b-phase0-20261227"
    r"\02-跨仓策略转Rust离线契约独立SDD-v1.0.0.md"
)
BASELINE_SPEC = Path(
    r"C:\Users\Administrator\.orca\bots\antigravity-2\memory\path-b-phase0-20261227"
    r"\01-下游Rust引擎消费契约基准-草案.md"
)
RO_EXTERNAL_SCHEMA = Path(
    r"D:\orca-evidence\path-b-offline\readonly-ref\schemas\strategy_artifact_v2.schema.json"
)
RO_EXTERNAL_GOLDEN = Path(r"D:\orca-evidence\path-b-offline\readonly-ref\fixtures")
SDD_SHA = "324abe1bb1297b4398d6fe6461a190240bbb06deabd6a751af16f5dd3112158d"
BASELINE_SHA = "b09f9481ecee969ca092d511a977593fe74def5962b6eb81b550c069d7e1f399"


@pytest.fixture(autouse=True)
def short_tmp():
    """Short temp root so the long-TMPDIR run stays below MAX_PATH."""
    path = Path(tempfile.mkdtemp(prefix="w2_"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def sha(text: str | bytes) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha256(text).hexdigest()


def bits(value: float) -> str:
    return format(struct.unpack("<Q", struct.pack("<d", float(value)))[0], "016x")


def unbits(text: str) -> float:
    return struct.unpack("<d", struct.pack("<Q", int(text, 16)))[0]


def base_spec() -> dict[str, Any]:
    return {
        "spec_version": "1.0",
        "strategy_id": "pathb_w2_ok",
        "strategy_name": "Path B W2 synthetic supported spec",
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
        "risk": {
            "kind": "position_limits",
            "parameters": {"max_single_weight": 1.0, "cash_buffer": 0.0},
        },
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
                "confirmation_id": "synthetic_w2",
                "status": "CONFIRMED",
                "confirmed_at": "2026-12-27T00:00:00+08:00",
                "note": "synthetic W2 test only",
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
        fq='pre', include={include}, is_dict=True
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


def python_source(
    *,
    code: str = "600570.SH",
    lookback: int = 20,
    fast: int = 5,
    slow: int = 10,
    include: str = "False",
) -> str:
    return PY_TEMPLATE.format(
        code=code, lookback=lookback, fast=fast, slow=slow, include=include
    )


def raw_json(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def build_ir(spec: dict[str, Any]) -> dict[str, Any]:
    return build_strategy_ir(spec).to_dict()


def make_source(
    spec: dict[str, Any] | None = None,
    ir: dict[str, Any] | None = None,
    py: str | None = None,
    *,
    validate: bool = True,
):
    spec_obj = base_spec() if spec is None else spec
    ir_obj = build_ir(spec_obj) if ir is None else ir
    py_text = python_source() if py is None else py
    spec_raw = raw_json(spec_obj)
    ir_raw = raw_json(ir_obj)
    if not validate:
        return spec_obj, ir_obj, py_text, spec_raw, ir_raw
    source = rr.validate_source_bundle(spec_raw, ir_raw, py_text)
    return source


@pytest.fixture(scope="module")
def valid_source():
    return make_source()


def day_calendar() -> list[str]:
    # 22 synthetic calendar dates ending at D; last 20 are D-2..D-1 history.
    start = dt.date(2025, 1, 1)
    return [(start + dt.timedelta(days=i)).isoformat() for i in range(22)]


def expectation_for(source, *, date_text: str = "2025-01-22") -> rr.DayExpectation:
    bp = source.blueprint
    return rr.DayExpectation(
        strategy_id=source.strategy_id,
        strategy_version="1.0.0",
        config_version="cfg-w2",
        spec_sha256=source.locks.raw_spec_sha256,
        ir_sha256=source.locks.raw_ir_sha256,
        params_sha256=sha("w2-params"),
        calendar_sha256=sha("w2-calendar"),
        date=date_text,
        prefix="b_" + sha(source.strategy_id),
        run_batch="runw2",
        security_code=bp.security_code,
        fast_window=bp.fast_window,
        slow_window=bp.slow_window,
        factor_sha256=sha("w2-factor"),
        min_listing_days=bp.min_listing_days,
    )


def day_closes(mode: str = "buy", slow: int = 10) -> list[float]:
    """Return 2*slow closes without D; buy=sell/equal cases deterministic."""
    n = slow * 2
    if mode == "buy":
        # last 5 = 10, prior 5 = 9, older = 9 -> fast=10 > slow=9.5
        values = [9.0] * (n - 5) + [10.0] * 5
    elif mode == "sell":
        # last 5 = 9, prior 5 = 10, older = 10 -> fast=9 < slow=9.5
        values = [10.0] * (n - 5) + [9.0] * 5
    elif mode == "equal":
        values = [10.0] * n
    else:
        values = [9.0] * (n - 1) + [10.0]
    return values


def make_day_input(
    source,
    *,
    closes: list[float] | None = None,
    calendar: list[str] | None = None,
    account: dict[str, Any] | None = None,
    capital: dict[str, Any] | None = None,
    selection: dict[str, Any] | None = None,
    symbol: str | None = None,
    date_text: str = "2025-01-22",
    prev_date: str | None = None,
    **overrides: Any,
) -> tuple[dict[str, Any], rr.DayExpectation, list[str], Path]:
    cal = day_calendar() if calendar is None else list(calendar)
    if prev_date is None:
        idx = cal.index(date_text)
        prev_date = cal[idx - 1]
    bp = source.blueprint
    if closes is None:
        closes = day_closes("buy", bp.slow_window)
    hist_days = cal[-1 - len(closes) : -1]
    asof = f"{date_text}T09:00:00+08:00"
    account_obj = account if account is not None else {
        "asof": asof,
        "cash": 100000.0,
        "amount": 0,
        "enable_amount": 0,
        "bought_today": 0,
    }
    capital_obj = capital if capital is not None else {
        "is_use": True,
        "base_max_position": 100000.0,
        "max_position": 100000.0,
        "realized_pnl": 0.0,
        "auto_adjust": False,
        "min_interval_sec": 0,
        "catchup_threshold": 0.5,
    }
    selection_obj = selection if selection is not None else {
        "is_st": False,
        "is_suspended": False,
        "is_delisted": False,
        "is_delisting_sorting": False,
        "is_star_market": False,
        "is_bse": False,
        "listing_trade_days": 300,
        "prev_raw_close": 10.0,
        "prev_raw_volume": 100000,
    }
    exp = expectation_for(source, date_text=date_text)
    if not isinstance(symbol, str):
        symbol = bp.security_code
    payload = {
        "schema": "b.day.v1",
        "strategy_id": source.strategy_id,
        "strategy_version": "1.0.0",
        "prefix": "b_" + sha(source.strategy_id),
        "capital_key": source.strategy_id,
        "config_version": "cfg-w2",
        "spec_sha256": source.locks.raw_spec_sha256,
        "ir_sha256": source.locks.raw_ir_sha256,
        "params_sha256": sha("w2-params"),
        "calendar_sha256": sha("w2-calendar"),
        "date": date_text,
        "prev_date": prev_date,
        "asof": asof,
        "symbol": symbol,
        "adjustment_id": "same-source-pre-v1",
        "factor_sha256": sha("w2-factor"),
        "status_asof": f"{prev_date}T15:10:00+08:00",
        "selection": selection_obj,
        "history": [
            {
                "day": d,
                "close_pre": close,
                "visible_at": f"{d}T15:05:00+08:00",
            }
            for d, close in zip(hist_days, closes)
        ],
        "account": account_obj,
        "capital": capital_obj,
    }
    payload.update(overrides)
    fname = f"{payload['prefix']}_day_input_{date_text.replace('-', '')}.json"
    # Pure path identity for filename/run-batch validation (no file write).
    path = Path(tempfile.gettempdir()) / "runw2" / fname
    return payload, exp, cal, path


def make_events(
    day_input,
    *,
    open_price: float = 10.0,
    limit_up: float = 11.0,
    limit_down: float = 9.0,
    quote_ts: str | None = None,
    seq: int = 1,
    open_source: str = "official_open",
    halt: bool = False,
    snapshot_ts: str = "stale-display-ts",
    tick_size: float = 0.01,
    include_open: bool = True,
    extra_ticks: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    date_text = day_input["date"]
    asof = f"{date_text}T09:30:00+08:00"
    qts = asof if quote_ts is None else quote_ts
    symbol = day_input["symbol"]
    row = {
        "day": date_text,
        "asof": asof,
        "seq": seq,
        "event": "OPEN" if include_open else "TICK",
        "symbol": symbol,
        "tick_size": tick_size,
        "halt": halt,
        "limit_up": limit_up,
        "limit_down": limit_down,
        "open_source": open_source,
        "snapshot": {
            "open": open_price,
            "ts": snapshot_ts,
            "quotes": {
                symbol: {"last_price": open_price, "ts": qts}
            },
        },
    }
    rows = [] if extra_ticks is None else copy.deepcopy(extra_ticks)
    if include_open:
        rows.append(row)
    else:
        # Non-open tick uses source none by convention.
        row["open_source"] = "none" if open_source == "official_open" else open_source
        rows.append(row)
    return rows


def extract_core(lib_rs: str) -> str:
    begin = "// [PATHB-CORE-BEGIN]\n"
    end = "// [PATHB-CORE-END]"
    start = lib_rs.index(begin)
    stop = lib_rs.index(end, start)
    return lib_rs[start + len(begin) : stop]


def compile_probe(lib_rs: str, harness: str, tmp: Path) -> Path:
    rustc = shutil.which("rustc")
    assert rustc is not None, "rustc is required for the W2 Rust probe (no Cargo build)"
    tmp.mkdir(parents=True, exist_ok=True)
    source = extract_core(lib_rs) + "\n" + harness
    src_path = tmp / "p.rs"
    exe_path = tmp / "p.exe"
    src_path.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [rustc, "--edition=2021", "-O", str(src_path), "-o", str(exe_path)],
        cwd=str(tmp),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, (
        f"rustc probe failed rc={result.returncode}\n{result.stdout}\n{result.stderr}"
    )
    return exe_path


def run_probe(exe: Path, lines: list[str], tmp: Path, *, timeout: int = 60) -> list[str]:
    stdin = "\n".join(lines) + ("\n" if lines else "")
    result = subprocess.run(
        [str(exe)],
        cwd=str(tmp),
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert result.returncode == 0, f"probe rc={result.returncode}\n{result.stderr}"
    return result.stdout.splitlines()


RUST_HARNESS = r'''
use std::collections::HashMap;
use std::io::Read;
use pathb_core::*;

fn hex_f64(s: &str) -> Option<f64> {
    match u64::from_str_radix(s, 16) {
        Ok(v) => Some(f64::from_bits(v)),
        Err(_) => None,
    }
}

fn parse_u32(s: &str) -> Option<u32> {
    match s.parse::<u32>() {
        Ok(v) => Some(v),
        Err(_) => None,
    }
}

fn parse_u64(s: &str) -> Option<u64> {
    match s.parse::<u64>() {
        Ok(v) => Some(v),
        Err(_) => None,
    }
}

fn parse_usize(s: &str) -> Option<usize> {
    match s.parse::<usize>() {
        Ok(v) => Some(v),
        Err(_) => None,
    }
}

fn flag(s: &str) -> bool {
    s == "1"
}

fn price_text(p: Option<f64>) -> String {
    match p {
        Some(v) => format!("{:016x}", v.to_bits()),
        None => String::from("NONE"),
    }
}

fn fix_text(v: &Option<String>) -> &str {
    match v {
        Some(text) => text.as_str(),
        None => "NONE",
    }
}

fn main() {
    let mut input = String::new();
    let _ = std::io::stdin().read_to_string(&mut input);
    for raw in input.lines() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        let parts: Vec<&str> = line.split('|').collect();
        if parts.is_empty() {
            println!("BAD|empty");
            continue;
        }
        if parts[0] == "m" {
            if parts.len() < 3 {
                println!("BAD|m_args");
                continue;
            }
            let window = match parse_usize(parts[1]) {
                Some(v) => v,
                None => { println!("BAD|window"); continue; }
            };
            let mut values: Vec<f64> = Vec::new();
            let mut bad = false;
            for token in &parts[2..] {
                match hex_f64(token) {
                    Some(v) => values.push(v),
                    None => { bad = true; break; }
                }
            }
            if bad {
                println!("BAD|value");
                continue;
            }
            match numpy_mean_tail(&values, window) {
                Ok(v) => println!("OK|{:016x}", v.to_bits()),
                Err(e) => println!("ERR|{}|{}", e.code, e.reason),
            }
        } else if parts[0] == "r" {
            if parts.len() != 2 {
                println!("BAD|r_args");
                continue;
            }
            let value = match hex_f64(parts[1]) {
                Some(v) => v,
                None => { println!("BAD|value"); continue; }
            };
            match round_binary64_2_half_even(value) {
                Ok(v) => println!("OK|{}", v),
                Err(e) => println!("ERR|{}|{}", e.code, e.reason),
            }
        } else if parts[0] == "i" {
            if parts.len() != 7 {
                println!("BAD|i_args");
                continue;
            }
            match deterministic_signal_id(parts[1], parts[2], parts[3], parts[4], parts[5], parts[6]) {
                Ok(v) => println!("OK|{}", v),
                Err(e) => println!("ERR|{}|{}", e.code, e.reason),
            }
        } else if parts[0] == "b" {
            if parts.len() != 7 {
                println!("BAD|b_args");
                continue;
            }
            let cash = match hex_f64(parts[1]) {
                Some(v) => v,
                None => { println!("BAD|cash"); continue; }
            };
            let open = match hex_f64(parts[3]) {
                Some(v) => v,
                None => { println!("BAD|open"); continue; }
            };
            let lot = match parse_u32(parts[5]) {
                Some(v) => v,
                None => { println!("BAD|lot"); continue; }
            };
            match plan_buy_quantity(cash, parts[2], open, parts[4], lot, parts[6]) {
                Ok(plan) => println!("OK|{}|{}|{}", plan.raw_shares, plan.quantity, match plan.blocked_reason { Some(r)=>r, None=>"NONE" }),
                Err(e) => println!("ERR|{}|{}", e.code, e.reason),
            }
        } else if parts[0] == "d" {
            if parts.len() != 27 {
                println!("BAD|d_args|{}", parts.len());
                continue;
            }
            let f = match parse_usize(parts[1]) { Some(v)=>v, None=>{ println!("BAD|f"); continue; } };
            let s = match parse_usize(parts[2]) { Some(v)=>v, None=>{ println!("BAD|s"); continue; } };
            let amount = match parse_u32(parts[3]) { Some(v)=>v, None=>{ println!("BAD|amount"); continue; } };
            let enable_amount = match parse_u32(parts[4]) { Some(v)=>v, None=>{ println!("BAD|enable"); continue; } };
            let bought_today = match parse_u32(parts[5]) { Some(v)=>v, None=>{ println!("BAD|bought"); continue; } };
            let cash = match hex_f64(parts[6]) { Some(v)=>v, None=>{ println!("BAD|cash"); continue; } };
            let open = match hex_f64(parts[8]) { Some(v)=>v, None=>{ println!("BAD|open"); continue; } };
            let limit_up = match hex_f64(parts[10]) { Some(v)=>v, None=>{ println!("BAD|limup"); continue; } };
            let limit_down = match hex_f64(parts[11]) { Some(v)=>v, None=>{ println!("BAD|limdown"); continue; } };
            let halt = flag(parts[12]);
            let is_use = flag(parts[13]);
            let quarantine = flag(parts[14]);
            let has_open = flag(parts[15]);
            let listing = match parse_u32(parts[22]) { Some(v)=>v, None=>{ println!("BAD|listing"); continue; } };
            let prev_close = match hex_f64(parts[23]) { Some(v)=>v, None=>{ println!("BAD|prevclose"); continue; } };
            let prev_volume = match hex_f64(parts[24]) { Some(v)=>v, None=>{ println!("BAD|prevvol"); continue; } };
            let dup = flag(parts[25]);
            let mut closes: Vec<f64> = Vec::new();
            let mut bad = false;
            for token in parts[26].split(',') {
                if token.is_empty() { bad = true; break; }
                match hex_f64(token) {
                    Some(v) => closes.push(v),
                    None => { bad = true; break; }
                }
            }
            if bad { println!("BAD|closes"); continue; }
            let spec_raw = "1".repeat(64);
            let spec_canon = "2".repeat(64);
            let ir_raw = "3".repeat(64);
            let ir_canon = "4".repeat(64);
            let params_hash = "5".repeat(64);
            let calendar_hash = "6".repeat(64);
            let factor_hash = "7".repeat(64);
            let strategy_id = String::from("w2probe");
            let params = StrategyParams {
                strategy_id: strategy_id.clone(),
                security_code: String::from("600570.SH"),
                spec_raw_sha256: spec_raw.clone(),
                spec_canonical_sha256: spec_canon,
                ir_raw_sha256: ir_raw.clone(),
                ir_canonical_sha256: ir_canon,
                fast_window: f,
                slow_window: s,
                round_lot: 100,
                min_listing_days: 252,
            };
            let date_text = String::from("2025-01-22");
            let prev_date = String::from("2025-01-21");
            let asof = String::from("2025-01-22T09:00:00+08:00");
            let total = match s.checked_mul(2) { Some(v)=>v, None=>{ println!("BAD|s_overflow"); continue; } };
            if closes.len() != total { println!("BAD|closes_len"); continue; }
            let mut history: Vec<HistoryBar> = Vec::new();
            for (index, close) in closes.iter().enumerate() {
                let day_number = 22u32 - (total as u32) + (index as u32);
                let day = format!("2025-01-{:02}", day_number);
                let visible = format!("{}T15:05:00+08:00", day);
                history.push(HistoryBar { day, close_pre: *close, visible_at: visible });
            }
            let selection = SelectionState {
                is_st: flag(parts[16]),
                is_suspended: flag(parts[17]),
                is_delisted: flag(parts[18]),
                is_delisting_sorting: flag(parts[19]),
                is_star_market: flag(parts[20]),
                is_bse: flag(parts[21]),
                listing_trade_days: listing,
                prev_raw_close: prev_close,
                prev_raw_volume: prev_volume,
            };
            let account = Account {
                asof: asof.clone(),
                cash,
                cash_text: parts[7].to_string(),
                amount,
                enable_amount,
                bought_today,
            };
            let capital = Capital {
                is_use,
                base_max_position: 100000.0,
                max_position: 100000.0,
                realized_pnl: 0.0,
                auto_adjust: false,
                min_interval_sec: 0,
                catchup_threshold: Some(0.5),
            };
            let prefix = format!("b_{}", sha256_hex(strategy_id.as_bytes()));
            let day = DayInput {
                schema: String::from("b.day.v1"),
                strategy_id: strategy_id.clone(),
                strategy_version: String::from("1.0.0"),
                prefix,
                capital_key: strategy_id.clone(),
                config_version: String::from("cfg-w2"),
                spec_sha256: spec_raw,
                ir_sha256: ir_raw,
                params_sha256: params_hash,
                calendar_sha256: calendar_hash,
                date: date_text.clone(),
                prev_date,
                asof,
                symbol: String::from("600570.SH"),
                adjustment_id: String::from("same-source-pre-v1"),
                factor_sha256: factor_hash,
                status_asof: String::from("2025-01-21T15:10:00+08:00"),
                selection,
                history,
                account,
                capital,
            };
            let open_event = if has_open {
                let mut quotes = HashMap::new();
                quotes.insert(
                    String::from("600570.SH"),
                    Quote { last_price: open, ts: String::from("2025-01-22T09:30:00+08:00") },
                );
                Some(OpenEvent {
                    day: date_text.clone(),
                    asof: String::from("2025-01-22T09:30:00+08:00"),
                    seq: 1,
                    event: String::from("OPEN"),
                    symbol: String::from("600570.SH"),
                    tick_size: 0.01,
                    halt,
                    limit_up,
                    limit_up_text: format!("{}", limit_up),
                    limit_down,
                    limit_down_text: format!("{}", limit_down),
                    open_source: String::from("official_open"),
                    snapshot: EventSnapshot {
                        open,
                        open_text: parts[9].to_string(),
                        ts: String::from("stale-display-ts"),
                        quotes,
                    },
                })
            } else {
                None
            };
            let mut engine = match CoreEngine::new(params, day, open_event) {
                Ok(v) => v,
                Err(e) => { println!("ERR|{}|{}|cand=0", e.code, e.reason); continue; }
            };
            if quarantine {
                engine.inject_quarantined(&[String::from("w2probe")]);
            }
            let candidate_count = engine.candidate_symbols().len();
            let mut runtime_quotes = HashMap::new();
            runtime_quotes.insert(
                String::from("600570.SH"),
                Quote { last_price: open, ts: String::from("2025-01-22T09:30:00+08:00") },
            );
            let snap = MarketSnapshot { ts: String::from("ignored-snap-ts"), quotes: runtime_quotes };
            let mut out: Vec<BuySignal> = Vec::new();
            match engine.apply_snapshot(&snap, &mut out) {
                Err(e) => println!("ERR|{}|{}|cand={}", e.code, e.reason, candidate_count),
                Ok(decision) => {
                    let sell = engine.take_sell_intent();
                    let dup_code = if dup {
                        match engine.apply_snapshot(&snap, &mut out) {
                            Err(e) => e.code.to_string(),
                            Ok(_) => String::from("OK"),
                        }
                    } else {
                        String::from("NA")
                    };
                    let price = price_text(decision.price);
                    let (buy_count, buy_id, buy_qty, buy_price) = match out.first() {
                        Some(sig) => (out.len().to_string(), sig.id.clone(), sig.quantity.to_string(), price_text(Some(sig.price))),
                        None => (String::from("0"), String::from("NONE"), String::from("0"), String::from("NONE")),
                    };
                    let (sell_present, sell_id, sell_qty, sell_price, sell_reason) = match sell {
                        Some(intent) => (
                            String::from("1"),
                            intent.id,
                            intent.quantity.to_string(),
                            price_text(Some(intent.price)),
                            intent.reason,
                        ),
                        None => (String::from("0"), String::from("NONE"), String::from("0"), String::from("NONE"), String::from("NONE")),
                    };
                    let last_err = match engine.last_error() {
                        Some(e) => e.code.to_string(),
                        None => String::from("NONE"),
                    };
                    println!(
                        "OK|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}",
                        decision.intent.as_str(),
                        decision.side.as_str(),
                        decision.qty,
                        price,
                        fix_text(&decision.fast),
                        fix_text(&decision.slow),
                        decision.reason,
                        decision.disabled,
                        engine.guard_consumed(),
                        candidate_count,
                        buy_count,
                        buy_id,
                        buy_qty,
                        buy_price,
                        sell_present,
                        sell_id,
                        sell_qty,
                        sell_price,
                        sell_reason,
                        dup_code,
                        last_err,
                    );
                }
            }
        } else {
            println!("BAD|unknown_command");
        }
    }
}
'''


@pytest.fixture(scope="module")
def rust_probe():
    tmp = Path(tempfile.mkdtemp(prefix="w2c"))
    try:
        source = make_source()
        crate = rr.render_rust_crate(source)
        exe = compile_probe(crate.lib_rs, RUST_HARNESS, tmp)
        yield exe, tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 0. Frozen inputs, diagnostic contract, and raw JSON / digest locks
# ---------------------------------------------------------------------------


def test_frozen_sdd_and_baseline_hashes():
    assert sha(SDD_SPEC.read_bytes()) == SDD_SHA
    assert sha(BASELINE_SPEC.read_bytes()) == BASELINE_SHA


def test_diagnostic_contract_exactly_eight_fields_for_all_codes():
    expected_keys = [
        "code",
        "stage",
        "strategy_id",
        "node_id",
        "day",
        "expected",
        "actual",
        "source_hash",
    ]
    for code in rr.ERROR_CODES:
        err = rr.PathBRenderError(
            code,
            "TEST_REASON",
            stage=rr.ERROR_DEFAULT_STAGE[code],
            strategy_id="s1",
            node_id="node",
            day="2025-01-22",
            expected="exp",
            actual={"x": 1},
            source_hash=sha("raw"),
        )
        payload = err.to_dict()
        assert list(payload.keys()) == expected_keys
        assert len(payload) == 8
        assert payload["code"] == code
        assert payload["stage"] in rr.STAGES
        assert payload["source_hash"] == sha("raw")
        assert err.to_json() == json.dumps(
            payload, ensure_ascii=False, sort_keys=True
        )
    # E10/E11: diagnostic contract only (no build or parity run in W2).
    assert rr.ERROR_DEFAULT_STAGE["E10"] == "build"
    assert rr.ERROR_DEFAULT_STAGE["E11"] == "parity"
    assert rr.ERROR_CLASSES["E10"] == "BUILD"
    assert rr.ERROR_CLASSES["E11"] == "PARITY"


def test_raw_json_duplicate_keys_rejected_in_spec_ir_day_events(valid_source):
    spec = base_spec()
    ir = build_ir(spec)
    py = python_source()
    spec_dup = raw_json(spec).replace(
        b'"strategy_id": "pathb_w2_ok",',
        b'"strategy_id": "pathb_w2_ok", "strategy_id": "pathb_w2_ok",',
        1,
    )
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(spec_dup, raw_json(ir), py)
    assert exc.value.code == "E01"
    assert len(exc.value.to_dict()) == 8
    assert "DUPLICATE" in exc.value._reason

    ir_dup = raw_json(ir).replace(
        b'"strategy_id": "pathb_w2_ok",',
        b'"strategy_id": "pathb_w2_ok", "strategy_id": "pathb_w2_ok",',
        1,
    )
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), ir_dup, py)
    assert exc.value.code == "E01"
    assert "DUPLICATE" in exc.value._reason

    payload, exp, cal, path = make_day_input(valid_source)
    day_dup = raw_json(payload).replace(
        b'"schema": "b.day.v1",',
        b'"schema": "b.day.v1", "schema": "b.day.v1",',
        1,
    )
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_day_input_bytes(day_dup, expectation=exp, calendar_days=cal, path=path)
    assert exc.value.code == "E06"
    assert "DUPLICATE" in exc.value._reason

    with pytest.raises(rr.PathBRenderError) as exc:
        rr.parse_jsonl_bytes(b'{"a":1,"a":2}\n', code="E06", field_label="events.jsonl")
    assert exc.value.code == "E06"
    assert "DUPLICATE" in exc.value._reason


def test_raw_json_bom_and_nonfinite_rejected():
    for code in ("E01", "E06"):
        with pytest.raises(rr.PathBRenderError) as exc:
            rr.parse_json_bytes(b"\xef\xbb\xbf{}", code=code, field_label="x")
        assert exc.value.code == code
        with pytest.raises(rr.PathBRenderError) as exc:
            rr.parse_json_bytes(b'{"x": NaN}', code=code, field_label="x")
        assert exc.value.code == code
        with pytest.raises(rr.PathBRenderError) as exc:
            rr.parse_json_bytes(b"", code=code, field_label="x")
        assert exc.value.code == code


def test_canonical_and_raw_digest_dual_locks(valid_source):
    spec = base_spec()
    pretty_raw = raw_json(spec)
    compact_raw = json.dumps(
        spec, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    canonical = rr.canonical_spec_sha256(spec)
    assert canonical == build_strategy_ir(spec).source_spec_sha256
    assert canonical != sha(pretty_raw)
    # Same semantics, different formatting: canonical digest unchanged, raw differs.
    spec_compact = json.loads(compact_raw)
    assert rr.canonical_spec_sha256(spec_compact) == canonical
    assert sha(pretty_raw) != sha(compact_raw)
    # A replaced separator changes the canonical digest (must not be swapped).
    swapped = hashlib.sha256(
        json.dumps(spec, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    assert swapped != canonical

    # Both raw and canonical locks are checked when supplied.
    expected = {
        "raw_spec_sha256": valid_source.locks.raw_spec_sha256,
        "canonical_spec_sha256": valid_source.locks.canonical_spec_sha256,
        "raw_ir_sha256": valid_source.locks.raw_ir_sha256,
        "canonical_ir_sha256": valid_source.locks.canonical_ir_sha256,
        "python_sha256": valid_source.locks.python_sha256,
    }
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(
            pretty_raw,
            raw_json(valid_source.ir),
            valid_source.python_source,
            expected_locks={**expected, "canonical_spec_sha256": "0" * 64},
        )
    assert exc.value.code == "E01"
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(
            pretty_raw,
            raw_json(valid_source.ir),
            valid_source.python_source,
            expected_locks={**expected, "raw_ir_sha256": "f" * 64},
        )
    assert exc.value.code == "E01"
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(
            pretty_raw,
            raw_json(valid_source.ir),
            valid_source.python_source,
            expected_python_sha256="0" * 64,
        )
    assert exc.value.code == "E01"
    assert "HAND_EDITED" in exc.value._reason or "DRIFT" in exc.value._reason


def expect_error(code: str, fn) -> rr.PathBRenderError:
    with pytest.raises(rr.PathBRenderError) as exc:
        fn()
    err = exc.value
    assert err.code == code, f"expected {code}, got {err.code}[{err.stage}]:{err._reason} {err.to_dict()}"
    assert len(err.to_dict()) == 8
    return err


# ---------------------------------------------------------------------------
# 1. SPEC-B-MAP-001 source mapping, closed templates and negative classes
# ---------------------------------------------------------------------------


def test_valid_source_renders_closed_rust_crate(valid_source):
    assert valid_source.strategy_id == "pathb_w2_ok"
    assert valid_source.blueprint.fast_window == 5
    assert valid_source.blueprint.slow_window == 10
    assert valid_source.blueprint.lookback == 20
    assert valid_source.blueprint.security_code == "600570.SH"
    assert len(valid_source.ir["nodes"]) == 11
    assert valid_source.ir["source_spec_sha256"] == rr.canonical_spec_sha256(valid_source.spec)
    assert valid_source.locks.raw_spec_sha256 == sha(raw_json(valid_source.spec))
    assert valid_source.locks.canonical_spec_sha256 == rr.canonical_spec_sha256(valid_source.spec)
    assert valid_source.locks.raw_ir_sha256 == sha(raw_json(valid_source.ir))
    crate = rr.render_rust_crate(valid_source)
    assert crate.source is valid_source
    files = crate.files()
    assert set(files) == {"rust/Cargo.toml", "rust/src/lib.rs"}
    assert "{{" not in crate.lib_rs and "{%" not in crate.lib_rs
    assert "pub mod pathb_core" in crate.lib_rs
    assert "SignalEngine" in crate.lib_rs
    assert "fn on_snapshot" in crate.lib_rs
    assert 'pub struct PathBStrategy' in crate.lib_rs
    assert 'strategy_id = pathb_w2_ok' in crate.lib_rs
    assert 'security_code = 600570.SH' in crate.lib_rs
    assert 'pub const FAST_WINDOW: usize = 5;' in crate.lib_rs
    assert 'pub const SLOW_WINDOW: usize = 10;' in crate.lib_rs
    assert rr._forbidden_rust_tokens(crate.lib_rs) == []
    assert "include=True" not in crate.lib_rs
    assert "include=true" not in crate.lib_rs
    # Cargo TOML is valid and has zero external dependencies.
    import tomllib

    cargo = tomllib.loads(crate.cargo_toml)
    assert cargo["package"]["name"] == "path_b_signal_engine"
    assert cargo["package"]["edition"] == "2021"
    assert cargo["lib"]["path"] == "src/lib.rs"
    assert cargo["lib"]["crate-type"] == ["rlib"]
    assert cargo.get("dependencies", {}) == {}
    # Rendering is deterministic.
    crate2 = rr.render_rust_crate(valid_source)
    assert crate2.lib_rs == crate.lib_rs
    assert crate2.cargo_toml == crate.cargo_toml


def test_rendered_rust_has_no_forbidden_tokens_or_side_effect_modules():
    source = make_source()
    crate = rr.render_rust_crate(source)
    for token in ("unwrap(", ".expect(", "expect(", "panic!"):
        assert token not in crate.lib_rs
    for bad in (
        "serde",
        "std::fs",
        "std::net",
        "std::process",
        "std::thread",
        "std::time",
        "reqwest",
        "tokio",
    ):
        assert bad not in crate.lib_rs
    assert "on_snapshot(&mut self, snap: &MarketSnapshot, out: &mut Vec<BuySignal>)" in crate.lib_rs


def test_e01_protected_ids_config_and_bare_python(short_tmp):
    for strategy_id in ("dual_ma_sample", "etf_momentum", "smallcap_guard"):
        spec = base_spec()
        spec["strategy_id"] = strategy_id
        # strategy_name only; synthetic Python initialize must match code
        err = expect_error(
            "E01",
            lambda: rr.validate_source_bundle(
                raw_json(spec), raw_json(build_ir(spec)), python_source()
            ),
        )
        assert "PROTECTED" in err._reason or "INITIALIZE" in err._reason
    spec = base_spec()
    ir = build_ir(spec)
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(
            raw_json(spec), raw_json(ir), python_source(),
            config_path=short_tmp / "missing.json",
        ),
    )
    assert "PROTECTED_CONFIG" in err._reason
    bad_cfg = short_tmp / "bad.json"
    bad_cfg.write_text("{not json", encoding="utf-8")
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(
            raw_json(spec), raw_json(ir), python_source(), config_path=bad_cfg
        ),
    )
    assert "INVALID_JSON" in err._reason or "PROTECTED" in err._reason
    # Bare Python (no Spec/IR) is rejected, never treated as a source of truth.
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(b"", b"", python_source()),
    )
    assert "BARE_PYTHON" in err._reason
    # Python source must agree with the Spec security code.
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(
            raw_json(spec), raw_json(ir), python_source(code="000001.SH")
        ),
    )
    assert "SECURITY_CODE_MISMATCH" in err._reason


def test_e01_spec_ir_version_and_digest_mismatch():
    spec = base_spec()
    ir = build_ir(spec)
    bad_ir = copy.deepcopy(ir)
    bad_ir["source_spec_sha256"] = sha(raw_json(spec))
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad_ir), python_source()),
    )
    assert "SOURCE_SPEC_SHA256" in err._reason
    bad_ir = copy.deepcopy(ir)
    bad_ir["strategy_id"] = "other_id"
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad_ir), python_source()),
    )
    assert "STRATEGY_ID" in err._reason
    bad_ir = copy.deepcopy(ir)
    bad_ir["contract_versions"]["skill_version"] = "9.9.9"
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad_ir), python_source()),
    )
    assert "TOP_LEVEL_DRIFT" in err._reason
    bad_ir = copy.deepcopy(ir)
    bad_ir["strategy_ir_version"] = 1.0
    err = expect_error(
        "E01",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad_ir), python_source()),
    )
    assert "IR_VERSION" in err._reason


@pytest.mark.parametrize(
    "mutator,reason_part",
    [
        (lambda s: s.__setitem__("extra_unlisted", 1), "SPEC"),
        (lambda s: s["universe"]["parameters"].__setitem__("extra", 1), "UNIVERSE"),
        (lambda s: s["risk"]["parameters"].__setitem__("stop_loss", 0.1), "RISK"),
        (lambda s: s["signals"]["steps"][0]["parameters"].__setitem__("extra", 1), "EXTRA"),
        (lambda s: s["portfolio"]["parameters"].__setitem__("max_positions", 2), "POSITIONS"),
        (lambda s: s["signals"]["steps"].__setitem__(
            0, {"id": "ma5", "operation": "ma", "parameters": {"field": "close", "lookback": 10}}
        ), "WINDOWS"),
    ],
)
def test_spec_whitelist_rejections(mutator, reason_part):
    spec = base_spec()
    mutator(spec)
    try:
        ir = build_ir(spec)
    except Exception:
        ir = build_ir(base_spec())
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), raw_json(ir), python_source())
    err = exc.value
    assert len(err.to_dict()) == 8
    assert reason_part in (err._reason + err.node_id + err.actual).upper() or err.code in {"E02", "E03", "E07"}


def test_e02_graph_and_node_drift():
    spec = base_spec()
    ir = build_ir(spec)
    for mutator in (
        lambda x: x["nodes"][1].__setitem__("node_id", "universe"),
        lambda x: x["nodes"][3].__setitem__("node_type", "FactorNode"),
        lambda x: x["nodes"][4]["parameters"].__setitem__("extra", 1),
        lambda x: x["nodes"][5].__setitem__("validation_rules", ["DRIFT"]),
        lambda x: x["nodes"][4].__setitem__("timing", "post_close"),
        lambda x: x["nodes"][6]["platform_mapping"].__setitem__("extra", "x"),
        lambda x: x["nodes"][0].__setitem__("input", ["filtered_universe"]),
        lambda x: x["nodes"][3]["parameters"].__setitem__("lookback", 6),
        lambda x: x["nodes"][5].__setitem__("output", "other_output"),
    ):
        bad = copy.deepcopy(ir)
        mutator(bad)
        err = expect_error(
            "E02",
            lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad), python_source()),
        )
        assert len(err.to_dict()) == 8
    bad = copy.deepcopy(ir)
    bad["nodes"].pop()
    err = expect_error(
        "E02",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad), python_source()),
    )
    assert "NODE" in err._reason or "nodes" in err.node_id
    bad = copy.deepcopy(ir)
    bad["extra"] = 1
    expect_error(
        "E02",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(bad), python_source()),
    )


@pytest.mark.parametrize(
    "mutator",
    [
        lambda s: s.__setitem__("asset_class", "etf"),
        lambda s: s["universe"].__setitem__("kind", "index_constituents"),
        lambda s: s["universe"]["parameters"].__setitem__("code", "688001.SH"),
        lambda s: s["universe"]["parameters"].__setitem__("code", "920001.SH"),
        lambda s: s["signals"]["steps"].__setitem__(
            0, {"id": "ma5", "operation": "pct_change", "parameters": {"field": "close", "lookback": 5}}
        ),
        lambda s: s["signals"]["steps"].__setitem__(
            0, {"id": "ma5", "operation": "ema", "parameters": {"field": "close", "lookback": 5}}
        ),
        lambda s: s["signals"]["steps"][2]["parameters"].__setitem__("sources", ["ma10", "ma5"]),
        lambda s: s["signals"]["steps"][2]["parameters"].__setitem__("direction", "death"),
        lambda s: s["portfolio"].__setitem__("kind", "equal_weight_top_n"),
    ],
)
def test_e03_universe_operation_and_portfolio_rejections(mutator):
    spec = base_spec()
    mutator(spec)
    try:
        ir = build_ir(spec)
    except Exception:
        ir = build_ir(base_spec())
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), raw_json(ir), python_source())
    err = exc.value
    assert err.code in {"E02", "E03"}, f"{err.code}:{err._reason} {err.to_dict()}"


def test_e03_multiple_steps_and_factor_ranking_not_supported():
    spec = base_spec()
    spec["signals"]["steps"].append(
        {"id": "ma20", "operation": "ma", "parameters": {"field": "close", "lookback": 20}}
    )
    ir = build_ir(spec)
    expect_error(
        "E03",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), python_source()),
    )


@pytest.mark.parametrize(
    "mutator",
    [
        lambda s: s["time_model"].__setitem__("execution_clock", "current_bar"),
        lambda s: s["time_model"].__setitem__("execution_clock", "next_open"),
        lambda s: s["time_model"].__setitem__("decision_clock", "after_trading_end"),
        lambda s: s["time_model"].__setitem__("signal_data_cutoff", "T-close"),
        lambda s: s["time_model"].__setitem__("market_data_frequency", "1m"),
        lambda s: s["execution"].__setitem__("match_price_mode", "close"),
        lambda s: s["execution"].__setitem__("match_price_mode", "next_open"),
        lambda s: s["data_requirements"]["datasets"][0].__setitem__("pit_required", False),
    ],
)
def test_e05_clock_and_old_include_true_rejected(mutator):
    spec = base_spec()
    mutator(spec)
    try:
        ir = build_ir(spec)
    except Exception:
        ir = build_ir(base_spec())
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), raw_json(ir), python_source())
    assert exc.value.code in {"E05", "E03", "E02"}, (
        f"{exc.value.code}:{exc.value._reason} {exc.value.to_dict()}"
    )


def test_e05_old_generated_template_include_true_rejected():
    from quantstudio.strategy_compiler.ir_nodes import StrategyIR
    from quantstudio.strategy_compiler.render import render_quantstudio

    spec = base_spec()
    ir = build_ir(spec)
    old_py = render_quantstudio(StrategyIR.from_dict(ir))
    assert "include=True" in old_py
    err = expect_error(
        "E05",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), old_py),
    )
    assert "INCLUDE_TRUE" in err._reason


@pytest.mark.parametrize(
    "snippet",
    [
        "import os\n",
        "import importlib\n",
        "import requests\n",
        "import random\n",
    ],
)
def test_e04_python_forbidden_imports(snippet):
    spec = base_spec()
    ir = build_ir(spec)
    py = snippet + python_source()
    err = expect_error(
        "E04",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), py),
    )
    assert "IMPORT" in err._reason


@pytest.mark.parametrize(
    "stmt",
    [
        "    x = __import__('os')\n",
        "    x = importlib.import_module('os')\n",
        "    x = eval('1')\n",
        "    x = exec('1')\n",
        "    x = getattr(context, 'foo')\n",
        "    x = open('x')\n",
        "    x = lambda: 1\n",
        "    for i in range(3):\n        pass\n",
        "    def inner():\n        pass\n",
        "    class C:\n        pass\n",
    ],
)
def test_e04_python_dynamic_and_unproven_constructs(stmt):
    spec = base_spec()
    ir = build_ir(spec)
    py = python_source().replace(
        "def handle_data(context, data):\n",
        "def handle_data(context, data):\n" + stmt,
        1,
    )
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), raw_json(ir), py)
    # Some statements are caught as E04, an unknown callable could be E99.
    assert exc.value.code in {"E04", "E99"}, f"{exc.value.code}:{exc.value._reason} {exc.value.to_dict()}"


def test_e04_python_nested_def_and_decorator_and_reflection_ast():
    spec = base_spec()
    ir = build_ir(spec)
    py = python_source().replace(
        "def handle_data(context, data):\n",
        "def handle_data(context, data):\n    def inner():\n        pass\n",
        1,
    )
    expect_error("E04", lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), py))
    # Python valid AST but unknown callable -> E99.
    py2 = python_source().replace(
        "    cash = context.portfolio.cash\n",
        "    cash = context.portfolio.cash\n    mystery(context)\n",
        1,
    )
    expect_error("E99", lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), py2))


def test_e05_python_window_and_clock_variants():
    spec = base_spec()
    ir = build_ir(spec)
    bad = python_source(lookback=21, include="False")
    err = expect_error(
        "E05",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad),
    )
    assert "WINDOW" in err._reason or "CURRENT" in err._reason
    bad = python_source(lookback=19, include="False")
    expect_error(
        "E06",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad),
    )
    bad = python_source().replace("fq='pre'", "fq='none'")
    expect_error(
        "E06",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad),
    )
    bad = python_source().replace("field=['close']", "field=['open']")
    expect_error(
        "E03",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad),
    )
    bad = python_source().replace("get_history(\n        20, '1d'", "get_history(\n        20, '1m'")
    expect_error(
        "E05",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad),
    )


def test_e04_e09_e10_e11_diagnostic_only_boundaries():
    # E09 has real W2 triggers (digest/ref/path/state); E10/E11 are contract-only.
    expect_error(
        "E09",
        lambda: rr.verify_digest_ref("file", "a" * 64, "b" * 64),
    )
    expect_error(
        "E09",
        lambda: rr.verify_unique_refs(["a", "a"]),
    )
    for bad_path in ("../x", "/abs", "a/../b", "a\\b", "C:/x"):
        expect_error("E09", lambda p=bad_path: rr.validate_relative_output_path(p))
    expect_error(
        "E09",
        lambda: rr.validate_output_location(ROOT / "quantstudio"),
    )
    state = {"gate_status": "PASS", "gate_bypassed": True}
    expect_error("E09", lambda: rr.validate_render_state(state))
    state = {"gate_status": "BYPASS", "gate_bypassed": True, "bypass_scope": "live"}
    expect_error("E09", lambda: rr.validate_render_state(state))
    state = {"gate_status": "PASS", "gate_bypassed": False, "rust_status": "pending", "parity_verdict": "PASS"}
    expect_error("E09", lambda: rr.validate_render_state(state))
    state = {"gate_status": "PASS", "gate_bypassed": False, "rust_status": "parity-passed", "parity_verdict": "FAIL"}
    expect_error("E09", lambda: rr.validate_render_state(state))
    ok_state = {"gate_status": "PENDING", "gate_bypassed": False, "rust_status": "built", "parity_verdict": "FAIL"}
    assert rr.validate_render_state(ok_state) == ok_state
    assert rr.ERROR_DEFAULT_STAGE["E10"] == "build"
    assert rr.ERROR_DEFAULT_STAGE["E11"] == "parity"


@pytest.mark.parametrize(
    "mutator,code",
    [
        (lambda s: s["execution"].__setitem__("order_type", "limit"), "E08"),
        (lambda s: s["execution"].__setitem__("allow_partial_fill", True), "E08"),
        (lambda s: s["risk"].__setitem__("kind", "trailing_stop"), "E07"),
        (lambda s: s["time_model"].__setitem__("entry_clock", "market_open"), "E05"),
        (lambda s: s["risk"]["parameters"].__setitem__("stop_loss", 0.05), "E07"),
    ],
)
def test_e07_e08_spec_guards(mutator, code):
    spec = base_spec()
    mutator(spec)
    try:
        ir = build_ir(spec)
    except Exception:
        ir = build_ir(base_spec())
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), raw_json(ir), python_source())
    assert exc.value.code == code, f"{exc.value.code}:{exc.value._reason} {exc.value.to_dict()}"


def test_e08_python_order_api_drift_and_pure_sell_separation():
    spec = base_spec()
    ir = build_ir(spec)
    bad = python_source().replace(
        "order_target(g.security, 0)", "order_target_value(g.security, 0)"
    )
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad)
    assert exc.value.code == "E08"
    bad = python_source().replace(
        "        order_target(g.security, 0)\n",
        "        order_target(g.security, 0)\n        order_target(g.security, 0)\n",
        1,
    )
    expect_error(
        "E08",
        lambda: rr.validate_source_bundle(raw_json(spec), raw_json(ir), bad),
    )


# ---------------------------------------------------------------------------
# 2. b.day.v1, events, account, capital, price/tick and quantization guards
# ---------------------------------------------------------------------------


def test_day_input_valid_and_disabled(valid_source):
    payload, exp, cal, path = make_day_input(valid_source)
    parsed = rr.validate_day_input(
        payload, expectation=exp, calendar_days=cal, path=path,
        raw_sha256=sha(raw_json(payload)),
    )
    assert parsed.strategy_id == "pathb_w2_ok"
    assert parsed.symbol == "600570.SH"
    assert parsed.date == "2025-01-22"
    assert parsed.prev_date == "2025-01-21"
    assert len(parsed.history) == 20
    assert parsed.history[-1].day == parsed.prev_date
    assert parsed.selection_passed is True
    assert parsed.disabled is False
    assert parsed.capital.catchup_threshold == Decimal("0.5")
    assert parsed.prefix == "b_" + sha("pathb_w2_ok")
    assert parsed.account.cash == Decimal("100000")
    parsed_bytes = rr.validate_day_input_bytes(
        raw_json(payload), expectation=exp, calendar_days=cal, path=path
    )
    assert parsed_bytes.history == parsed.history
    assert parsed_bytes.raw_sha256 == sha(raw_json(payload))
    # is_use=false must remain a valid zero-output DISABLED state.
    disabled_payload, _, _, _ = make_day_input(
        valid_source,
        capital={
            "is_use": False,
            "base_max_position": 100000.0,
            "max_position": 100000.0,
            "realized_pnl": 0.0,
            "auto_adjust": False,
            "min_interval_sec": 0,
            "catchup_threshold": 0.5,
        },
    )
    disabled = rr.validate_day_input(
        disabled_payload, expectation=exp, calendar_days=cal, path=path
    )
    assert disabled.disabled is True
    # A suspended selection is a legal pre-open state and it drops candidates.
    suspended_payload, _, _, _ = make_day_input(
        valid_source,
        selection={
            "is_st": False,
            "is_suspended": True,
            "is_delisted": False,
            "is_delisting_sorting": False,
            "is_star_market": False,
            "is_bse": False,
            "listing_trade_days": 300,
            "prev_raw_close": 10.0,
            "prev_raw_volume": 100000,
        },
    )
    suspended = rr.validate_day_input(
        suspended_payload, expectation=exp, calendar_days=cal, path=path
    )
    assert suspended.selection_passed is False


@pytest.mark.parametrize(
    "mutator,code",
    [
        (lambda p: p.__setitem__("schema", "b.day.v0"), "E06"),
        (lambda p: p.__setitem__("prefix", "b_" + "0" * 64), "E06"),
        (lambda p: p.__setitem__("capital_key", "other"), "E07"),
        (lambda p: p.__setitem__("config_version", "cfg-other"), "E07"),
        (lambda p: p.__setitem__("date", "2025-01-23"), "E06"),
        (lambda p: p.__setitem__("prev_date", "2025-01-20"), "E06"),
        (lambda p: p["history"].pop(), "E06"),
        (lambda p: p["history"][0].__setitem__("day", "2025-01-01"), "E06"),
        (lambda p: p["history"][0].__setitem__("close_pre", 0.0), "E06"),
        (lambda p: p["history"][0].__setitem__("close_pre", float("nan")), "E06"),
        (lambda p: p["history"][0].__setitem__("visible_at", "2025-01-22T10:00:00+08:00"), "E05"),
        (lambda p: p.__setitem__("status_asof", "2025-01-22T09:30:00+08:00"), "E06"),
        (lambda p: p.__setitem__("asof", "2025-01-22T09:30:00+08:00"), "E05"),
        (lambda p: p.__setitem__("asof", "2025-01-22T08:00:00Z"), "E05"),
        (lambda p: p.__setitem__("symbol", "688001.SH"), "E06"),
        (lambda p: p.__setitem__("factor_sha256", sha("other-factor")), "E06"),
        (lambda p: p.__setitem__("symbol", "920001.SZ"), "E06"),
        (lambda p: p["selection"].__setitem__("listing_trade_days", -1), "E06"),
        (lambda p: p["selection"].__setitem__("prev_raw_close", "10"), "E06"),
    ],
)
def test_day_input_rejections(valid_source, mutator, code):
    payload, exp, cal, path = make_day_input(valid_source)
    mutator(payload)
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_day_input(
            payload, expectation=exp, calendar_days=cal, path=path,
            raw_sha256=sha("raw-day"),
        )
    assert exc.value.code == code, f"{exc.value.code}:{exc.value._reason} {exc.value.to_dict()}"
    assert len(exc.value.to_dict()) == 8


def test_day_input_expectation_and_filename_rejections(valid_source, short_tmp):
    payload, exp, cal, path = make_day_input(valid_source)
    for field_name in (
        "spec_sha256",
        "ir_sha256",
        "params_sha256",
        "calendar_sha256",
        "strategy_version",
        "security_code",
    ):
        bad = copy.deepcopy(payload)
        if field_name == "security_code":
            exp2 = copy.copy(exp)
            object.__setattr__(exp2, "security_code", "000001.SZ")
            code = "E06"
        elif field_name == "strategy_version":
            bad["strategy_version"] = "9.9.9"
            exp2 = exp
            code = "E06"
        else:
            bad[field_name] = sha("wrong-" + field_name)
            exp2 = exp
            code = "E07" if field_name == "params_sha256" else ("E06" if field_name == "calendar_sha256" else "E01")
        with pytest.raises(rr.PathBRenderError) as exc:
            rr.validate_day_input(bad, expectation=exp2, calendar_days=cal, path=path)
        assert exc.value.code == code, f"{field_name}:{exc.value.code}:{exc.value._reason}"
    # Wrong file day / batch / prefix filename.
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_day_input(
            payload, expectation=exp, calendar_days=cal,
            path=short_tmp / "runw2" / "wrong.json",
        )
    assert exc.value.code == "E06"
    bad_path = path.parent.parent / "otherbatch" / path.name
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_day_input(payload, expectation=exp, calendar_days=cal, path=bad_path)
    assert exc.value.code == "E06"
    # Calendar not contiguous / not ending at D-1.
    bad_cal = cal[:20] + [cal[21]]
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_day_input(payload, expectation=exp, calendar_days=bad_cal, path=path)
    assert exc.value.code == "E06"


def test_day_account_state_rejections(valid_source):
    payload, exp, cal, path = make_day_input(valid_source)
    # Ensure validation itself succeeds first.
    rr.validate_day_input(payload, expectation=exp, calendar_days=cal, path=path)
    asof = payload["asof"]

    def acct(**changes):
        base = {
            "asof": asof,
            "cash": 100000.0,
            "amount": 0,
            "enable_amount": 0,
            "bought_today": 0,
        }
        base.update(changes)
        return base

    cases = [
        ({}, "E07"),  # missing account
        ({"asof": "2025-01-22T08:59:59+08:00"}, "E07"),
        ({"cash": -1.0}, "E07"),
        ({"amount": -1}, "E07"),
        ({"cash": 100001.0}, "E07"),
        ({"amount": 100, "enable_amount": 50, "bought_today": 0}, "E07"),
        ({"amount": 100, "enable_amount": 150, "bought_today": 0}, "E07"),
        ({"amount": 150, "enable_amount": 0, "bought_today": 0}, "E08"),
        ({"amount": 100, "enable_amount": 100, "bought_today": 1}, "E07"),
        ({"amount": 100, "enable_amount": 0, "bought_today": 101}, "E07"),
        ({"amount": 0, "enable_amount": 0, "bought_today": 1}, "E07"),
        ({"amount": True}, "E07"),
        ({"cash": float("inf")}, "E07"),
    ]
    for changes, expected_code in cases:
        if changes == {}:
            p, _, _, _ = make_day_input(valid_source, account={"asof": asof})
        else:
            p, _, _, _ = make_day_input(valid_source, account=acct(**changes))
        with pytest.raises(rr.PathBRenderError) as exc:
            rr.validate_day_input(p, expectation=exp, calendar_days=cal, path=path)
        assert exc.value.code == expected_code, f"{changes}:{exc.value.code}:{exc.value._reason}"
    # Legal states: empty, zero-sellable held 100, full-sellable held 100, bought-today locked.
    for good in (
        acct(amount=0, enable_amount=0, bought_today=0),
        acct(amount=100, enable_amount=0, bought_today=0),
        acct(amount=100, enable_amount=100, bought_today=0),
        acct(amount=100, enable_amount=0, bought_today=100),
    ):
        p, _, _, _ = make_day_input(valid_source, account=good)
        out = rr.validate_day_input(p, expectation=exp, calendar_days=cal, path=path)
        assert out.account.amount == good["amount"]


def test_day_capital_rejections_and_disabled(valid_source):
    payload, exp, cal, path = make_day_input(valid_source)
    rr.validate_day_input(payload, expectation=exp, calendar_days=cal, path=path)

    def cap(**changes):
        base = {
            "is_use": True,
            "base_max_position": 100000.0,
            "max_position": 100000.0,
            "realized_pnl": 0.0,
            "auto_adjust": False,
            "min_interval_sec": 0,
            "catchup_threshold": 0.5,
        }
        base.update(changes)
        return base

    cases = [
        ({"is_use": "true"}, "E07"),
        ({"base_max_position": 0.0}, "E07"),
        ({"max_position": -1.0}, "E07"),
        ({"realized_pnl": float("nan")}, "E07"),
        ({"realized_pnl": float("inf")}, "E07"),
        ({"auto_adjust": True}, "E07"),
        ({"min_interval_sec": -1}, "E07"),
        ({"min_interval_sec": True}, "E07"),
        ({"catchup_threshold": 0.0}, "E07"),
        ({"catchup_threshold": 1.1}, "E07"),
        ({"catchup_threshold": "0.5"}, "E07"),
    ]
    for changes, expected_code in cases:
        p, _, _, _ = make_day_input(valid_source, capital=cap(**changes))
        with pytest.raises(rr.PathBRenderError) as exc:
            rr.validate_day_input(p, expectation=exp, calendar_days=cal, path=path)
        assert exc.value.code == expected_code, f"{changes}:{exc.value.code}:{exc.value._reason}"
    # catchup_threshold omitted is legal.
    no_catchup = cap()
    no_catchup.pop("catchup_threshold")
    p, _, _, _ = make_day_input(valid_source, capital=no_catchup)
    out = rr.validate_day_input(p, expectation=exp, calendar_days=cal, path=path)
    assert out.capital.catchup_threshold is None
    # Extra capital key rejected.
    p, _, _, _ = make_day_input(valid_source, capital=cap(extra=1))
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_day_input(p, expectation=exp, calendar_days=cal, path=path)
    assert exc.value.code == "E07"


def test_events_valid_and_other_ticks_none(valid_source):
    payload, exp, cal, path = make_day_input(valid_source)
    day = rr.validate_day_input(payload, expectation=exp, calendar_days=cal, path=path)
    rows = make_events(payload)
    valid = rr.validate_events(rows, day)
    assert valid.open_event is not None
    assert valid.open_event.day == "2025-01-22"
    assert valid.open_event.snapshot.open == Decimal("10.0")
    # Stale display-only snapshot.ts must not influence timing; Quote.ts is authoritative.
    assert rows[0]["snapshot"]["ts"] == "stale-display-ts"
    # Pre-open and post-open non-open ticks are legal and never re-emit.
    asof_prev = "2025-01-22T09:25:00+08:00"
    asof_after = "2025-01-22T09:31:00+08:00"
    pre_tick = {
        **copy.deepcopy(rows[0]),
        "asof": asof_prev,
        "seq": 0,
        "event": "TICK",
        "open_source": "none",
        "snapshot": {
            "open": 10.0,
            "ts": "any-display",
            "quotes": {"600570.SH": {"last_price": 10.0, "ts": asof_prev}},
        },
    }
    post_tick = {
        **copy.deepcopy(rows[0]),
        "asof": asof_after,
        "seq": 2,
        "event": "TICK",
        "open_source": "none",
        "snapshot": {
            "open": 10.0,
            "ts": "any-display",
            "quotes": {"600570.SH": {"last_price": 10.0, "ts": asof_after}},
        },
    }
    mixed = rr.validate_events([pre_tick, rows[0], post_tick], day)
    assert mixed.open_event is not None
    assert mixed.events_count == 3
    # No open event but confirmed halt/suspension -> legal BLOCK.
    halted_payload, _, _, _ = make_day_input(
        valid_source,
        selection={
            "is_st": False,
            "is_suspended": True,
            "is_delisted": False,
            "is_delisting_sorting": False,
            "is_star_market": False,
            "is_bse": False,
            "listing_trade_days": 300,
            "prev_raw_close": 10.0,
            "prev_raw_volume": 100000,
        },
    )
    halted_day = rr.validate_day_input(
        halted_payload, expectation=exp, calendar_days=cal, path=path
    )
    blocked = rr.validate_events(b"", halted_day)
    assert blocked.open_event is None and blocked.blocked_reason == "HALTED"


@pytest.mark.parametrize(
    "mutator,code",
    [
        (lambda r, p: r.__setitem__("day", "2025-01-23"), "E06"),
        (lambda r, p: r.__setitem__("seq", -1), "E06"),
        (lambda r, p: r.__setitem__("event", "TICK"), None),
        (lambda r, p: r.__setitem__("symbol", "000001.SZ"), "E06"),
        (lambda r, p: r.__setitem__("tick_size", 0.02), "E06"),
        (lambda r, p: r.__setitem__("halt", True), "E06"),
        (lambda r, p: r.__setitem__("limit_up", 9.5), "E06"),
        (lambda r, p: r.__setitem__("limit_down", 10.5), "E06"),
        (lambda r, p: r.__setitem__("open_source", "auction_last_price_fallback"), "E05"),
        (lambda r, p: r.__setitem__("open_source", "unknown"), "E06"),
        (lambda r, p: r["snapshot"].__setitem__("open", 10.005), "E06"),
        (lambda r, p: r["snapshot"].__setitem__("open", 12.0), "E06"),
        (lambda r, p: r["snapshot"]["quotes"][p["symbol"]].__setitem__("last_price", 10.1), "E06"),
        (lambda r, p: r["snapshot"]["quotes"][p["symbol"]].__setitem__("ts", "2025-01-22T09:30:01+08:00"), "E06"),
        (lambda r, p: r["snapshot"]["quotes"][p["symbol"]].__setitem__("ts", "2025-01-23T09:30:00+08:00"), "E05"),
        (lambda r, p: r["snapshot"].__setitem__("quotes", {}), "E06"),
        (lambda r, p: r["snapshot"]["quotes"].__setitem__("other", {"last_price": 10.0, "ts": r["asof"]}), "E06"),
    ],
)
def test_event_rejections(valid_source, mutator, code):
    payload, exp, cal, path = make_day_input(valid_source)
    day = rr.validate_day_input(payload, expectation=exp, calendar_days=cal, path=path)
    rows = make_events(payload)
    mutator(rows[0], payload)
    if code is None:
        # Changing event to TICK with official source is a protocol contradiction.
        expected = "E06"
    else:
        expected = code
    with pytest.raises(rr.PathBRenderError) as exc:
        rr.validate_events(rows, day)
    assert exc.value.code == expected, f"{exc.value.code}:{exc.value._reason} {exc.value.to_dict()}"
    assert len(exc.value.to_dict()) == 8


def test_event_duplicate_open_out_of_order_and_missing_open(valid_source):
    payload, exp, cal, path = make_day_input(valid_source)
    day = rr.validate_day_input(payload, expectation=exp, calendar_days=cal, path=path)
    rows = make_events(payload)
    dup = copy.deepcopy(rows[0])
    dup["seq"] = 2
    expect_error("E06", lambda: rr.validate_events([rows[0], dup], day))
    late_open = copy.deepcopy(rows[0])
    late_open["asof"] = "2025-01-22T09:31:00+08:00"
    late_open["snapshot"]["quotes"][payload["symbol"]]["ts"] = late_open["asof"]
    err = expect_error("E05", lambda: rr.validate_events([late_open], day))
    assert "CLOCK" in err._reason or "09" in err._reason
    # Out of order seq/time.
    late = copy.deepcopy(rows[0])
    late["seq"] = 3
    early = copy.deepcopy(rows[0])
    early["seq"] = 1
    early["asof"] = "2025-01-22T09:30:00+08:00"
    early["snapshot"]["quotes"][payload["symbol"]]["ts"] = early["asof"]
    bad = copy.deepcopy(rows[0])
    bad["seq"] = 1
    bad["asof"] = "2025-01-22T09:31:00+08:00"
    bad["open_source"] = "none"
    bad["event"] = "TICK"
    bad["snapshot"]["quotes"][payload["symbol"]]["ts"] = bad["asof"]
    expect_error("E06", lambda: rr.validate_events([bad, rows[0]], day))
    expect_error("E06", lambda: rr.validate_events([rows[0], late], day))
    # Missing official open without halt evidence.
    no_open = make_events(payload, include_open=False)
    expect_error("E06", lambda: rr.validate_events(no_open, day))
    # Declared suspension but official open present is a contradiction.
    halted_payload, _, _, _ = make_day_input(
        valid_source,
        selection={
            "is_st": False,
            "is_suspended": True,
            "is_delisted": False,
            "is_delisting_sorting": False,
            "is_star_market": False,
            "is_bse": False,
            "listing_trade_days": 300,
            "prev_raw_close": 10.0,
            "prev_raw_volume": 100000,
        },
    )
    halted_day = rr.validate_day_input(
        halted_payload, expectation=exp, calendar_days=cal, path=path
    )
    expect_error("E06", lambda: rr.validate_events(rows, halted_day))
    # halt=true TICK without open is a confirmed halt -> blocked.
    halting = make_events(
        payload,
        include_open=False,
        halt=True,
        extra_ticks=[],
    )
    result = rr.validate_events(halting, day)
    assert result.open_event is None and result.blocked_reason == "HALTED"


def test_python_buy_quantity_float_decimal_boundaries():
    ok = rr.plan_buy_quantity(1000, 10.0)
    assert ok.quantity == 100 and ok.raw_shares == 100 and ok.blocked_reason is None
    small = rr.plan_buy_quantity(999, 10.0)
    assert small.quantity == 0 and small.blocked_reason == "BELOW_LOT"
    zero = rr.plan_buy_quantity(0, 10.0)
    assert zero.quantity == 0 and zero.blocked_reason == "ZERO_CASH"
    # Decimal 9.9999999999999999 / 0.1: float 10.0/0.1 floor 100 vs decimal 99.
    err = expect_error(
        "E08",
        lambda: rr.plan_buy_quantity(Decimal("9.9999999999999999"), Decimal("0.1")),
    )
    assert "FLOAT_DECIMAL" in err._reason
    err = expect_error("E08", lambda: rr.plan_buy_quantity(Decimal("2.3"), Decimal("0.1")))
    assert "FLOAT_DECIMAL" in err._reason
    expect_error("E06", lambda: rr.plan_buy_quantity(1000, 10.005))
    expect_error("E08", lambda: rr.plan_buy_quantity(10**20, 10.0))
    expect_error("E07", lambda: rr.plan_buy_quantity(-1, 10.0))
    # Exact decimal half-even boundary: 0.125 -> 0.12, 0.375 -> 0.38 etc.
    for value, expected in (
        (0.125, "0.12"),
        (0.375, "0.38"),
        (1.005, format(round(1.005, 2), ".2f")),
        (2.675, format(round(2.675, 2), ".2f")),
        (math.nextafter(1.005, math.inf), format(round(math.nextafter(1.005, math.inf), 2), ".2f")),
        (math.nextafter(1.005, -math.inf), format(round(math.nextafter(1.005, -math.inf), 2), ".2f")),
    ):
        assert expected == format(round(value, 2), ".2f")


# ---------------------------------------------------------------------------
# 3. Actual Rust probes (rustc only; no Cargo build, no positive compile/G1)
# ---------------------------------------------------------------------------


def test_rust_probe_mean_round_and_id_actual_measurement(rust_probe):
    exe, tmp = rust_probe
    lines: list[str] = []

    # NumPy-locked pairwise mean, including a vector where left-to-right differs.
    order_values = [1e16] + [1.0] * 129
    naive = 0.0
    for value in order_values:
        naive += value
    np_order_mean = float(np.asarray(order_values, dtype=np.float64).mean())
    assert bits(np_order_mean / 1.0) != bits(naive / 130.0)
    mean_cases: list[tuple[int, list[float]]] = [(130, order_values)]
    rng = np.random.default_rng(20261227)
    for n in (2, 5, 7, 8, 9, 15, 16, 63, 64, 127, 128, 129, 130, 200, 252, 300):
        scale = 10.0 ** float(rng.integers(-3, 4))
        vals = [float(v) for v in rng.uniform(0.01, 10000.0, size=n) * scale]
        mean_cases.append((n, vals))
    mean_cases.append((10, [float(x) for x in day_closes("buy")]))
    mean_cases.append((10, [float(x) for x in day_closes("sell")]))
    expected_mean_lines: list[str] = []
    for window, vals in mean_cases:
        expected = float(np.asarray(vals[-window:], dtype=np.float64).mean())
        expected_mean_lines.append("OK|" + bits(expected))
        lines.append(
            "m|" + str(window) + "|" + "|".join(bits(v) for v in vals)
        )

    # Exact binary64 -> 2-decimal half-even, compared to actual Python round(x, 2).
    round_values: list[float] = [
        0.0,
        0.005,
        0.015,
        0.025,
        0.035,
        0.125,
        0.375,
        0.625,
        0.875,
        1.005,
        1.125,
        1.375,
        2.625,
        3.125,
        2.675,
        10.025,
        12.345,
        99.995,
        1e12 + 0.125,
        float(2**60) + 0.5,
        1e-300,
    ]
    for base in (0.005, 0.015, 0.125, 0.375, 1.005, 2.675, 12.345, 99.995):
        round_values.append(base)
        round_values.append(math.nextafter(base, math.inf))
        round_values.append(math.nextafter(base, -math.inf))
    more = rng.uniform(0.0, 1e6, size=120)
    round_values.extend(float(v) for v in more)
    expected_round_lines: list[str] = []
    for value in round_values:
        expected = format(round(value, 2), ".2f")
        expected_round_lines.append("OK|" + expected)
        lines.append("r|" + bits(value))

    # Deterministic canonical signal id (compact JSON, no ASCII escaping).
    id_cases = [
        ("w2probe", "1.0.0", "5" * 64, "2025-01-22", "600570.SH", "BUY"),
        ("w2probe", "1.0.0", "5" * 64, "2025-01-22", "600570.SH", "SELL"),
        ("策略", "1.0.0-测试", "a" * 64, "2025-01-22", "000001.SZ", "BUY"),
    ]
    expected_id_lines: list[str] = []
    for case in id_cases:
        payload = json.dumps(
            [*case, "market_open", 0], ensure_ascii=False, separators=(",", ":")
        )
        expected_id_lines.append("OK|" + sha(payload))
        lines.append("i|" + "|".join(case))
    lines.append("i|w2probe|1.0.0|" + "5" * 64 + "|2025-01-22|600570.SH|NONE")
    expected_id_lines.append("ERR|E99")

    outputs = run_probe(exe, lines, tmp)
    assert len(outputs) == len(expected_mean_lines) + len(expected_round_lines) + len(expected_id_lines)
    offset = 0
    for expected in expected_mean_lines:
        assert outputs[offset] == expected, f"mean mismatch at {offset}: {outputs[offset]} != {expected}"
        offset += 1
    for expected in expected_round_lines:
        assert outputs[offset] == expected, f"round mismatch at {offset}: {outputs[offset]} != {expected}"
        offset += 1
    for expected in expected_id_lines:
        if expected.startswith("ERR|"):
            assert outputs[offset].startswith("ERR|E99|"), outputs[offset]
        else:
            assert outputs[offset] == expected, f"id mismatch: {outputs[offset]} != {expected}"
        offset += 1


def test_rust_probe_buy_plan_actual_measurement(rust_probe):
    exe, tmp = rust_probe
    cases = [
        ("1000", "10"),
        ("999", "10"),
        ("0", "10"),
        ("9.9999999999999999", "0.1"),
        ("2.3", "0.1"),
        ("100", "0.1"),
        ("100000", "10"),
        ("4294967295", "1"),
        ("4294967295.99", "1"),
        ("4294967296", "1"),
        ("1000", "10.005"),
    ]
    lines: list[str] = []
    expected: list[tuple[str, Any]] = []
    for cash_text, open_text in cases:
        cash_d = Decimal(cash_text)
        open_d = Decimal(open_text)
        lines.append(
            "b|"
            + bits(float(cash_d))
            + "|"
            + cash_text
            + "|"
            + bits(float(open_d))
            + "|"
            + open_text
            + "|100|2025-01-22"
        )
        try:
            plan = rr.plan_buy_quantity(cash_d, open_d)
            expected.append(
                (
                    "OK",
                    f"{plan.raw_shares}|{plan.quantity}|{plan.blocked_reason or 'NONE'}",
                )
            )
        except rr.PathBRenderError as exc:
            expected.append(("ERR", exc.code))
    # Text/f64 mismatch is rejected by the Rust engine.
    lines.append(
        "b|" + bits(2.0) + "|1|" + bits(10.0) + "|10|100|2025-01-22"
    )
    expected.append(("ERR", "E08"))
    outputs = run_probe(exe, lines, tmp)
    assert len(outputs) == len(expected)
    for output, (kind, value) in zip(outputs, expected):
        if kind == "OK":
            assert output == f"OK|{value}", f"{output} != OK|{value}"
        else:
            assert output.startswith(f"ERR|{value}|"), output


def _probe_decision_line(
    *,
    f: int = 5,
    s: int = 10,
    amount: int = 0,
    enable: int = 0,
    bought: int = 0,
    cash: float = 100000.0,
    cash_text: str = "100000",
    open_price: float = 10.0,
    open_text: str = "10",
    limit_up: float = 11.0,
    limit_down: float = 9.0,
    halt: bool = False,
    is_use: bool = True,
    quarantine: bool = False,
    has_open: bool = True,
    is_st: bool = False,
    is_susp: bool = False,
    is_delisted: bool = False,
    is_delisting: bool = False,
    is_star: bool = False,
    is_bse: bool = False,
    listing: int = 300,
    prev_close: float = 10.0,
    prev_volume: float = 100000.0,
    dup: bool = False,
    closes: list[float] | None = None,
) -> str:
    fields = [
        "d",
        str(f),
        str(s),
        str(amount),
        str(enable),
        str(bought),
        bits(cash),
        cash_text,
        bits(open_price),
        open_text,
        bits(limit_up),
        bits(limit_down),
        "1" if halt else "0",
        "1" if is_use else "0",
        "1" if quarantine else "0",
        "1" if has_open else "0",
        "1" if is_st else "0",
        "1" if is_susp else "0",
        "1" if is_delisted else "0",
        "1" if is_delisting else "0",
        "1" if is_star else "0",
        "1" if is_bse else "0",
        str(listing),
        bits(prev_close),
        bits(prev_volume),
        "1" if dup else "0",
        ",".join(bits(v) for v in (day_closes("buy", s) if closes is None else closes)),
    ]
    return "|".join(fields)


def _parse_probe_ok(line: str) -> dict[str, str]:
    tokens = line.split("|")
    assert tokens[0] == "OK", tokens
    names = [
        "intent",
        "side",
        "qty",
        "price",
        "fast",
        "slow",
        "reason",
        "disabled",
        "guard",
        "cand",
        "buy_count",
        "buy_id",
        "buy_qty",
        "buy_price",
        "sell_present",
        "sell_id",
        "sell_qty",
        "sell_price",
        "sell_reason",
        "dup",
        "last_err",
    ]
    values = tokens[1:]
    assert len(values) == len(names), f"{len(values)} != {len(names)}: {line}"
    return dict(zip(names, values))


def _probe_id(side: str) -> str:
    return sha(
        json.dumps(
            [
                "w2probe",
                "1.0.0",
                "5" * 64,
                "2025-01-22",
                "600570.SH",
                side,
                "market_open",
                0,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


def test_rust_probe_engine_buy_sell_empty_equal_boundaries(rust_probe):
    exe, tmp = rust_probe
    cases: list[tuple[str, dict[str, str]]] = []

    buy = _parse_probe_ok(
        run_probe(exe, [_probe_decision_line()], tmp)[0]
    )
    cases.append(("buy", buy))
    assert buy["intent"] == "BUY" and buy["side"] == "BUY"
    assert buy["qty"] == "10000" and buy["price"] == bits(10.0)
    assert buy["fast"] == "10.00" and buy["slow"] == "9.50"
    assert buy["reason"] == "NEW" and buy["disabled"] == "false"
    assert buy["guard"] == "true" and buy["cand"] == "1"
    assert buy["buy_count"] == "1" and buy["buy_id"] == _probe_id("BUY")
    assert buy["buy_qty"] == "10000" and buy["buy_price"] == bits(10.0)
    assert buy["sell_present"] == "0" and buy["dup"] == "NA" and buy["last_err"] == "NONE"

    sell = _parse_probe_ok(
        run_probe(
            exe,
            [
                _probe_decision_line(
                    amount=100,
                    enable=100,
                    bought=0,
                    cash=1000.0,
                    cash_text="1000",
                    closes=day_closes("sell"),
                )
            ],
            tmp,
        )[0]
    )
    assert sell["intent"] == "SELL" and sell["side"] == "SELL"
    assert sell["qty"] == "100" and sell["price"] == bits(10.0)
    assert sell["fast"] == "9.00" and sell["slow"] == "9.50"
    assert sell["reason"] == "Rebalance"
    assert sell["buy_count"] == "0"
    assert sell["sell_present"] == "1" and sell["sell_id"] == _probe_id("SELL")
    assert sell["sell_qty"] == "100" and sell["sell_price"] == bits(10.0)
    assert sell["sell_reason"] == "Rebalance" and sell["guard"] == "true"

    equal = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(amount=0, closes=day_closes("equal"))],
            tmp,
        )[0]
    )
    assert equal["intent"] == "NONE" and equal["reason"] == "EQUAL"
    assert equal["fast"] == "10.00" and equal["slow"] == "10.00"
    assert equal["qty"] == "0" and equal["price"] == "NONE"
    assert equal["buy_count"] == "0" and equal["sell_present"] == "0"

    empty = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(amount=0, closes=day_closes("sell"))],
            tmp,
        )[0]
    )
    assert empty["intent"] == "NONE" and empty["reason"] == "EMPTY_POSITION"
    assert empty["fast"] == "9.00" and empty["slow"] == "9.50"
    assert empty["price"] == "NONE" and empty["qty"] == "0"

    hold = _parse_probe_ok(
        run_probe(
            exe,
            [
                _probe_decision_line(
                    amount=100,
                    enable=100,
                    bought=0,
                    cash=1000.0,
                    cash_text="1000",
                )
            ],
            tmp,
        )[0]
    )
    assert hold["intent"] == "NONE" and hold["reason"] == "HOLD"
    assert hold["fast"] == "10.00" and hold["slow"] == "9.50"
    assert hold["buy_count"] == "0"

    zero_sellable = _parse_probe_ok(
        run_probe(
            exe,
            [
                _probe_decision_line(
                    amount=100,
                    enable=0,
                    bought=100,
                    cash=1000.0,
                    cash_text="1000",
                    closes=day_closes("sell"),
                )
            ],
            tmp,
        )[0]
    )
    assert zero_sellable["intent"] == "NONE"
    assert zero_sellable["reason"] == "ZERO_SELLABLE"
    assert zero_sellable["sell_present"] == "0"

    limit_up = _parse_probe_ok(
        run_probe(
            exe,
            [
                _probe_decision_line(
                    open_price=11.0,
                    open_text="11",
                    limit_up=11.0,
                    limit_down=9.0,
                )
            ],
            tmp,
        )[0]
    )
    assert limit_up["intent"] == "BLOCK" and limit_up["reason"] == "LIMIT_UP"
    assert limit_up["qty"] == "0" and limit_up["price"] == "NONE"
    assert limit_up["fast"] == "10.00" and limit_up["slow"] == "9.50"
    assert limit_up["buy_count"] == "0"

    limit_down = _parse_probe_ok(
        run_probe(
            exe,
            [
                _probe_decision_line(
                    amount=100,
                    enable=100,
                    bought=0,
                    cash=1000.0,
                    cash_text="1000",
                    open_price=9.0,
                    open_text="9",
                    limit_up=11.0,
                    limit_down=9.0,
                    closes=day_closes("sell"),
                )
            ],
            tmp,
        )[0]
    )
    assert limit_down["intent"] == "BLOCK" and limit_down["reason"] == "LIMIT_DOWN"
    assert limit_down["sell_present"] == "0"

    below_lot = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(cash=999.0, cash_text="999")],
            tmp,
        )[0]
    )
    assert below_lot["intent"] == "BLOCK" and below_lot["reason"] == "BELOW_LOT"
    assert below_lot["qty"] == "0" and below_lot["price"] == "NONE"

    zero_cash = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(cash=0.0, cash_text="0")],
            tmp,
        )[0]
    )
    assert zero_cash["intent"] == "BLOCK" and zero_cash["reason"] == "ZERO_CASH"

    # Exact decimal/float boundary mismatch is an E08 rejection, not a silent amount.
    mismatch_out = run_probe(
        exe,
        [
            _probe_decision_line(
                cash=10.0,
                cash_text="9.9999999999999999",
                open_price=0.1,
                open_text="0.1",
                limit_up=1.0,
                limit_down=0.1,
            )
        ],
        tmp,
    )[0]
    assert mismatch_out.startswith("ERR|E08|"), mismatch_out


def test_rust_probe_engine_disabled_quarantine_halt_and_guard(rust_probe):
    exe, tmp = rust_probe
    disabled = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(is_use=False)],
            tmp,
        )[0]
    )
    assert disabled["intent"] == "NONE" and disabled["reason"] == "DISABLED"
    assert disabled["disabled"] == "true"
    assert disabled["fast"] == "NONE" and disabled["slow"] == "NONE"
    assert disabled["cand"] == "0" and disabled["buy_count"] == "0"
    assert disabled["sell_present"] == "0"

    quarantine = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(quarantine=True)],
            tmp,
        )[0]
    )
    assert quarantine["intent"] == "NONE" and quarantine["reason"] == "QUARANTINED"
    assert quarantine["cand"] == "0" and quarantine["fast"] == "NONE"
    assert quarantine["buy_count"] == "0" and quarantine["sell_present"] == "0"

    not_selected = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(is_st=True)],
            tmp,
        )[0]
    )
    assert not_selected["intent"] == "NONE" and not_selected["reason"] == "NOT_SELECTED"
    assert not_selected["cand"] == "0" and not_selected["fast"] == "NONE"

    halted = _parse_probe_ok(
        run_probe(
            exe,
            [
                _probe_decision_line(
                    is_susp=True,
                    has_open=False,
                    closes=day_closes("buy"),
                )
            ],
            tmp,
        )[0]
    )
    assert halted["intent"] == "BLOCK" and halted["reason"] == "HALTED"
    assert halted["guard"] == "false" and halted["cand"] == "0"
    assert halted["fast"] == "NONE" and halted["slow"] == "NONE"
    assert halted["price"] == "NONE" and halted["qty"] == "0"
    assert halted["buy_count"] == "0" and halted["sell_present"] == "0"

    duplicate = _parse_probe_ok(
        run_probe(
            exe,
            [_probe_decision_line(dup=True)],
            tmp,
        )[0]
    )
    assert duplicate["intent"] == "BUY" and duplicate["guard"] == "true"
    assert duplicate["buy_count"] == "1"
    assert duplicate["dup"] == "E06"
    assert duplicate["last_err"] == "E06"

    # Rust CoreEngine independently rejects invalid state / order / clock shapes.
    for kwargs, expected_code in (
        ({"amount": 100, "enable": 50, "bought": 0}, "E07"),
        ({"amount": 150, "enable": 0, "bought": 0}, "E08"),
        ({"amount": 100, "enable": 100, "bought": 1}, "E07"),
        ({"has_open": False, "is_susp": False}, "E06"),
        ({"is_susp": True, "has_open": True}, "E06"),
        ({"halt": True, "has_open": True}, "E06"),
        ({"open_price": 10.005, "open_text": "10.005"}, "E06"),
        ({"open_price": 12.0, "open_text": "12", "limit_up": 11.0}, "E06"),
    ):
        output = run_probe(exe, [_probe_decision_line(**kwargs)], tmp)[0]
        assert output.startswith(f"ERR|{expected_code}|"), f"{kwargs}: {output}"


# ---------------------------------------------------------------------------
# 4. Frozen examples / CLI nonzero diagnostic / convenience entrypoint
# ---------------------------------------------------------------------------


def test_frozen_example_is_not_a_positive_source():
    example = json.loads(
        (ROOT / "quantstudio/strategy_compiler/examples/case1_dual_ma_spec.json").read_text(
            encoding="utf-8-sig"
        )
    )
    ir = build_ir(example)
    err = expect_error(
        "E05",
        lambda: rr.validate_source_bundle(raw_json(example), raw_json(ir), python_source()),
    )
    assert "CLOCK" in err._reason or "EXECUTION" in err._reason


def test_cli_render_and_nonzero_diagnostic(short_tmp):
    spec = base_spec()
    ir = build_ir(spec)
    spec_path = short_tmp / "s.json"
    ir_path = short_tmp / "i.json"
    py_path = short_tmp / "p.py"
    spec_path.write_bytes(raw_json(spec))
    ir_path.write_bytes(raw_json(ir))
    py_path.write_text(python_source(), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "quantstudio.strategy_compiler.render_rust",
            "--spec",
            str(spec_path),
            "--ir",
            str(ir_path),
            "--python",
            str(py_path),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["status"] == "RENDERED"
    assert summary["strategy_id"] == "pathb_w2_ok"
    assert set(summary["files"]) == {"rust/Cargo.toml", "rust/src/lib.rs"}
    assert len(summary["files"]["rust/src/lib.rs"]["sha256"]) == 64
    # Old include=True is a nonzero exit with the eight-field diagnostic only.
    py_path.write_text(python_source(include="True"), encoding="utf-8")
    bad = subprocess.run(
        [
            sys.executable,
            "-m",
            "quantstudio.strategy_compiler.render_rust",
            "--spec",
            str(spec_path),
            "--ir",
            str(ir_path),
            "--python",
            str(py_path),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert bad.returncode != 0
    assert bad.stdout == ""
    diagnostic = json.loads(bad.stderr)
    assert len(diagnostic) == 8
    assert diagnostic["code"] == "E05"
    assert set(diagnostic) == {
        "code",
        "stage",
        "strategy_id",
        "node_id",
        "day",
        "expected",
        "actual",
        "source_hash",
    }
    # Convenience entrypoint produces the same crate.
    crate = rr.render_rust_from_raw(raw_json(spec), raw_json(ir), python_source())
    assert crate.lib_rs == rr.render_rust_crate(make_source()).lib_rs
