# -*- coding: utf-8 -*-
"""Item 172 e7158 T1-B share-tail isolation regression tests (sanitized, offline).

Covers:
  A. 001336 2026-07-01 raw-price order sizing (400, not 500) and the 100-share
     floor boundaries; includes the legacy fq='pre' red-proof (500) and the
     preserved _qs_px_exec fallback to _qs_last_close_lookup.
  B. 515050 2026-07-06 800 vs 2000 cache pollution, 7/27 direction reversal
     (buy 400 vs sell 700), and the T-1 cache preservation contract.
  C. Omitted include get_history(fq='pre') still records; explicit truthy
     include=True (keyword, count-first positional args[5], and the actual
     get_index_day_bar shim) neither clears nor overwrites T-1 state.
All data is synthetic/sanitized; no production DB, platform, network or HOLD
worktree is touched.
"""
from __future__ import annotations

import ast
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from quantstudio.strategy_compiler import source_import as si  # noqa: E402


class _Log:
    def __init__(self):
        self.lines = []

    def _add(self, level, msg, *args):
        try:
            text = msg % args if args else str(msg)
        except Exception:
            text = str(msg)
        self.lines.append((level, text))

    def debug(self, msg, *args):
        self._add("debug", msg, *args)

    def info(self, msg, *args):
        self._add("info", msg, *args)

    def warning(self, msg, *args):
        self._add("warning", msg, *args)

    def error(self, msg, *args):
        self._add("error", msg, *args)


def _mk_df(day, close, code, full=False):
    ts = pd.Timestamp(day + " 15:00:00")
    row = {"code": code, "time": ts, "close": float(close)}
    if full:
        row.update({
            "open": float(close), "high": float(close), "low": float(close),
            "pctChg": 0.0, "volume": 1000.0, "amount": 100000.0,
        })
    return pd.DataFrame([row])


def _parse_request(args, kwargs):
    """Parse both keyword and count-first positional get_history call shapes."""
    fq = kwargs.get("fq")
    include = kwargs.get("include", False)
    if args and isinstance(args[0], int):
        if len(args) >= 5 and fq is None:
            fq = args[4]
        if len(args) >= 6:
            include = args[5]
    return fq, bool(include) if include is not None else False


def _make_ns(handler, positions=None, cash=1_000_000.0):
    captured = {"orders": [], "target_orig": []}
    log = _Log()
    pos = positions or {}

    def _position(code):
        amt = pos.get(str(code))
        if amt is None:
            return None
        return SimpleNamespace(amount=amt)

    ns = {
        "order_target_value": lambda *a, **k: (
            captured["target_orig"].append((a, k)) or "PLAT_TARGET"),
        "order": lambda security, amount, *a, **k: (
            captured["orders"].append((security, amount)) or "OID"),
        "order_value": lambda *a, **k: "PLAT_VALUE",
        "order_percent": lambda *a, **k: None,
        "order_target_percent": lambda *a, **k: None,
        "get_history": handler,
        "get_stock_status": lambda *a, **k: {},
        "get_positions": lambda: [],
        "get_position": _position,
        "get_order": lambda oid: None,
        "log": log,
        "pd": pd,
        "g": SimpleNamespace(state={}),
    }
    exec(compile(si._PTRADE_HELPERS.format(marker=""), "<qs_helpers>", "exec"), ns)
    exec(compile(si._QS_ORDER_SPLIT_EXT.format(marker=""), "<qs_order_ext>", "exec"), ns)
    ns["_QS_RUNTIME_CTX"] = SimpleNamespace(
        portfolio=SimpleNamespace(cash=float(cash)))
    return ns, captured, log


def _price_handler(*, pre_false=None, pre_true=None, raw=None, index_df=None):
    """Return a fake underlying get_history driven by (fq, include)."""
    pre_false = pre_false or ("2026-07-03", 1.242)
    pre_true = pre_true or ("2026-07-06", 1.202)
    raw = raw or ("2026-07-06", 1.202)

    def _handler(*args, **kwargs):
        fq, include = _parse_request(args, kwargs)
        sec = kwargs.get("security_list") or kwargs.get("security")
        if isinstance(sec, (list, tuple)) and sec:
            sec = sec[0]
        code = str(sec or "000001.SZ")
        if index_df is not None and code.upper().startswith(("000001.SS", "000300.SS")):
            return index_df
        if fq == "pre":
            day, close = pre_true if include else pre_false
            return _mk_df(day, close, code, full=bool(include))
        if fq is None:
            day, close = raw
            return _mk_df(day, close, code, full=bool(include))
        return None

    return _handler


def _seed_t_minus_1(ns, code, day, close):
    ns["get_history"](count=1, frequency="1d", fq="pre", security_list=code)
    assert ns["_qs_last_close_lookup"](code) == pytest.approx(close)
    assert ns["_QSLastCloseState"].stamp == day


# ---------------------------------------------------------------- A group


def test_a_001336_raw_price_rounds_to_400_and_pre_price_would_be_500():
    raw_px = 22.36
    front_px = 17.093485645573427
    target = 9997.455769
    ns, captured, _log = _make_ns(_price_handler(
        pre_false=("2026-06-30", front_px),
        pre_true=("2026-07-01", front_px),
        raw=("2026-07-01", raw_px),
    ))
    _seed_t_minus_1(ns, "001336.SZ", "2026-06-30", front_px)
    ns["order_target_value"]("001336.SZ", target)
    assert captured["orders"] == [("001336.SZ", 400)]
    assert captured["target_orig"] == []
    # Legacy fq='pre' red proof: front-adjusted arithmetic yields 500.
    assert front_px < raw_px
    legacy_orders, legacy_total = ns["_qs_split_order"](
        "001336.SZ", target, front_px, cash_avail=1_000_000.0)
    assert legacy_orders == [("001336.SZ", 500)]
    assert legacy_total == 500
    fixed_orders, fixed_total = ns["_qs_split_order"](
        "001336.SZ", target, raw_px, cash_avail=1_000_000.0)
    assert fixed_orders == [("001336.SZ", 400)]
    assert fixed_total == 400


def test_a_100_share_floor_boundary_at_raw_price():
    raw_px = 22.36
    for value, expected_shares in [
        (8943.99, 300),
        (8944.00, 400),
        (11179.99, 400),
        (11180.00, 500),
    ]:
        ns, captured, _log = _make_ns(_price_handler(
            pre_false=("2026-06-30", 17.093485645573427),
            pre_true=("2026-07-01", 17.093485645573427),
            raw=("2026-07-01", raw_px),
        ))
        _seed_t_minus_1(ns, "001336.SZ", "2026-06-30", 17.093485645573427)
        ns["order_target_value"]("001336.SZ", value)
        assert captured["orders"] == [("001336.SZ", expected_shares)], (
            value, expected_shares, captured["orders"])


def test_a_qs_px_exec_keeps_last_close_lookup_fallback():
    ns, _captured, _log = _make_ns(lambda *a, **k: None)
    ns["_QSLastCloseState"].cache = {"001336": ("2026-06-30", 17.0934856)}
    ns["_QSLastCloseState"].stamp = "2026-06-30"
    assert ns["_qs_px_exec"]("001336.SZ") == pytest.approx(17.0934856)


# ---------------------------------------------------------------- B group


def test_b_515050_0706_uses_t_minus_1_and_orders_800_not_2000():
    ns, captured, _log = _make_ns(
        _price_handler(
            pre_false=("2026-07-03", 1.242),
            pre_true=("2026-07-06", 1.202),
            raw=("2026-07-06", 1.202),
        ),
        positions={"515050.SS": 35600},
        cash=52492.503456,
    )
    _seed_t_minus_1(ns, "515050.SS", "2026-07-03", 1.242)
    ns["order_target_value"]("515050.SS", 45236.0)
    assert captured["orders"] == [("515050.SS", 800)]
    assert captured["target_orig"] == []
    # T-1 cache must survive the order path unchanged.
    assert ns["_qs_last_close_lookup"]("515050.SS") == pytest.approx(1.242)
    assert ns["_QSLastCloseState"].stamp == "2026-07-03"
    # Red-proof arithmetic: using T close 1.202 raises delta to 2444.8 -> 2000.
    old_delta = 45236.0 - 35600 * 1.202
    assert old_delta == pytest.approx(2444.80)
    old_orders, old_total = ns["_qs_split_order"](
        "515050.SS", old_delta, 1.202, cash_avail=52492.503456)
    assert old_orders == [("515050.SS", 2000)]
    assert old_total == 2000


def test_b_515050_0727_direction_reversal_red_proof_and_buy_400():
    ns, captured, _log = _make_ns(
        _price_handler(
            pre_false=("2026-07-24", 1.027),
            pre_true=("2026-07-27", 1.058),
            raw=("2026-07-27", 1.058),
        ),
        positions={"515050.SS": 39800},
        cash=100000.0,
    )
    _seed_t_minus_1(ns, "515050.SS", "2026-07-24", 1.027)
    target = 41314.0
    ns["order_target_value"]("515050.SS", target)
    assert captured["orders"] == [("515050.SS", 400)]
    assert captured["target_orig"] == []
    assert ns["_qs_last_close_lookup"]("515050.SS") == pytest.approx(1.027)
    assert ns["_QSLastCloseState"].stamp == "2026-07-24"
    # Red-proof: using polluted T close 1.058 flips delta negative -> sell 700.
    wrong_delta = target - 39800 * 1.058
    assert wrong_delta == pytest.approx(-794.40)
    assert wrong_delta < 0
    assert int(abs(wrong_delta) / 1.058 / 100) * 100 == 700


# ---------------------------------------------------------------- C group


def test_c_omitted_include_still_records_and_explicit_true_never_overwrites():
    ns, _captured, _log = _make_ns(_price_handler(
        pre_false=("2026-07-03", 1.242),
        pre_true=("2026-07-06", 1.202),
        raw=("2026-07-06", 1.202),
    ))
    # Omitting include (default) MUST still populate the T-1 cache.
    ns["get_history"](count=1, frequency="1d", fq="pre",
                      security_list="515050.SS")
    cache_before = dict(ns["_QSLastCloseState"].cache)
    assert cache_before["515050"] == ("2026-07-03", 1.242)
    assert ns["_QSLastCloseState"].stamp == "2026-07-03"
    # Explicit include=True must neither clear nor overwrite T-1 state.
    ns["get_history"](count=1, frequency="1d", fq="pre", include=True,
                      security_list="515050.SS")
    assert ns["_QSLastCloseState"].stamp == "2026-07-03"
    assert ns["_QSLastCloseState"].cache == cache_before
    assert ns["_qs_last_close_lookup"]("515050.SS") == pytest.approx(1.242)
    # Explicit include=False still records normally.
    ns["get_history"](count=1, frequency="1d", fq="pre", include=False,
                      security_list="515050.SS")
    assert ns["_QSLastCloseState"].stamp == "2026-07-03"


def test_c_explicit_include_true_does_not_create_cache_when_empty():
    ns, _captured, _log = _make_ns(_price_handler(
        pre_true=("2026-07-06", 1.202)))
    ns["get_history"](count=1, frequency="1d", fq="pre", include=True,
                      security_list="515050.SS")
    assert ns["_QSLastCloseState"].stamp is None
    assert not (ns["_QSLastCloseState"].cache or {})
    assert ns["_qs_last_close_lookup"]("515050.SS") == 0.0


def test_c_count_first_positional_args5_include_true_preserves_t_minus_1():
    ns, _captured, _log = _make_ns(_price_handler(
        pre_false=("2026-07-03", 1.242),
        pre_true=("2026-07-06", 1.202),
        raw=("2026-07-06", 1.202),
    ))
    _seed_t_minus_1(ns, "515050.SS", "2026-07-03", 1.242)
    cache_before = dict(ns["_QSLastCloseState"].cache)
    # count-first positional shape: args[0]=count(int), args[5]=include(True);
    # fq also supplied via kwargs so only the args[5] guard can protect the cache.
    result = ns["get_history"](1, "1d", ["close"], ["515050.SS"], "pre", True,
                               fq="pre")
    assert result is not None and len(result) == 1
    assert ns["_QSLastCloseState"].stamp == "2026-07-03"
    assert ns["_QSLastCloseState"].cache == cache_before
    assert ns["_qs_last_close_lookup"]("515050.SS") == pytest.approx(1.242)


def _extract_func_source(code, func_name):
    tree = ast.parse(code)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            seg = ast.get_source_segment(code, node)
            assert seg
            return textwrap.dedent(seg)
    raise AssertionError("function not found: %s" % func_name)


def test_c_get_index_day_bar_shim_include_true_preserves_other_t_minus_1(tmp_path):
    src = tmp_path / "tail_idx_probe.py"
    src.write_text(
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    g.ready = True\n\n"
        "def handle_data(context, data):\n"
        "    idx = get_index_day_bar('000001.SS', count=1, fields=['close'])\n"
        "    if idx is not None:\n"
        "        order_target_value('515050.SS', 1000)\n",
        encoding="utf-8",
    )
    result = si.convert_source(
        str(src), strategy_id="tail_idx_probe", verbose=False,
        engine_profile="daily-bar-v1")
    assert result.errors == []
    assert "def get_index_day_bar" in result.converted_code
    shim_src = _extract_func_source(result.converted_code, "get_index_day_bar")

    index_df = pd.DataFrame([{
        "code": "000001.SS", "time": pd.Timestamp("2026-07-06 15:00:00"),
        "open": 3000.0, "high": 3010.0, "low": 2990.0, "close": 3005.0,
        "pctChg": 0.1, "volume": 1000.0, "amount": 100000.0,
    }])
    ns, _captured, _log = _make_ns(_price_handler(
        pre_false=("2026-07-03", 1.242),
        pre_true=("2026-07-06", 1.202),
        raw=("2026-07-06", 1.202),
        index_df=index_df,
    ))
    _seed_t_minus_1(ns, "515050.SS", "2026-07-03", 1.242)
    cache_before = dict(ns["_QSLastCloseState"].cache)
    exec(compile(shim_src, "<get_index_day_bar>", "exec"), ns)
    out = ns["get_index_day_bar"]("000001.SS", count=1, fields=["close"])
    assert list(out.index) == ["2026-07-06"]
    assert list(out.columns) == ["close"]
    # The shim's include=True call must not clear other codes' T-1 cache.
    assert ns["_QSLastCloseState"].stamp == "2026-07-03"
    assert ns["_QSLastCloseState"].cache == cache_before
    assert ns["_qs_last_close_lookup"]("515050.SS") == pytest.approx(1.242)


# ---------------------------------------------------------------- gate


def test_e7158_exclusive_batch_registration_and_cross_batch_mix_rejected():
    from tests.item172_c2_p0 import test_item172_t1_acceptance as gate_mod

    gate = gate_mod._assert_exclusive_batch_writeset
    assert any(set(ws) == set(gate_mod.E7158_TAIL_FIX_WRITESET)
               for ws in gate_mod.ALLOWED_EXCLUSIVE_BATCHES)
    assert gate(gate_mod.E7158_TAIL_FIX_WRITESET) is True
    # Mixing e7158 with e6917-exclusive (duckdb_data_access.py) must be blocked.
    with pytest.raises(AssertionError) as excinfo:
        gate(list(gate_mod.E7158_TAIL_FIX_WRITESET) +
             ["quantstudio/backtest/providers/duckdb_data_access.py"])
    assert "mixed-batch" in str(excinfo.value)
    # Mixing e7158 with T1B-hardening-exclusive script must be blocked too.
    with pytest.raises(AssertionError):
        gate(list(gate_mod.E7158_TAIL_FIX_WRITESET) +
             ["scripts/item172_conversion_acceptance.py"])
