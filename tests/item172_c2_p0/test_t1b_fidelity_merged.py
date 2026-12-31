# -*- coding: utf-8 -*-
"""Item 172 e6917 sanitized regression tests for T1-B three-file fidelity merged fix.

Covers:
  A. Generalized lifecycle/run_daily callback context capture injection; pure run_daily
     strategy (no handle_data) buying 515050 has non-None cash budget and no
     QS_CASH_BUDGET_ZERO budget=None.
  B. Single-code window cache on-demand expansion (count=5 -> count=260), short real
     history 48 rows not padded, status cache bare/suffixed key interop with zero
     fallback, local Order(status='filled') zero false-positive warnings.
  C. Local get_fundamentals platform field aliases (basic_eps ->
     operating_revenue_grow_rate) return non-empty local columns with normalized
     cache key; before_trading_start captures T-1 on first day and next week (no T-2).
All data is synthetic and sanitized; no real production data, network, HOLD worktree
or old evidence directory is touched. 15-minute shadow smoke != production acceptance.
"""
from __future__ import annotations

import ast
import json
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from quantstudio.backtest.backtest_engine import Order  # noqa: E402
from quantstudio.backtest.providers.duckdb_data_access import DuckDBDataAccess  # noqa: E402
from quantstudio.backtest.providers.duckdb_provider import DuckDBFundamentalDataProvider  # noqa: E402
from quantstudio.backtest.ptrade_api import PtradeAPI  # noqa: E402
from quantstudio.strategy_compiler import source_import as si  # noqa: E402

FIXTURE_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "t1b_fidelity_merged"
    / "dirty_slices.json"
)
P0_LABEL = "P0_SYNTHETIC_SMOKE"
P0_CAVEAT = "仅作工程冒烟，绝不替代正式 W5 三标杆验收"


class _Log:
    def __init__(self):
        self.warnings = []
        self.infos = []
        self.errors = []
        self.debugs = []

    @staticmethod
    def _fmt(msg, args):
        try:
            return msg % args if args else msg
        except Exception:
            return str(msg)

    def warning(self, msg, *args):
        self.warnings.append(self._fmt(msg, args))

    def info(self, msg, *args):
        self.infos.append(self._fmt(msg, args))

    def error(self, msg, *args):
        self.errors.append(self._fmt(msg, args))

    def debug(self, msg, *args):
        self.debugs.append(self._fmt(msg, args))

    def all_msgs(self):
        return self.warnings + self.infos + self.errors + self.debugs


def _load_fixture():
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert data["label"] == P0_LABEL
    assert data["caveat"] == P0_CAVEAT
    assert data["formal_w5_pass"] is False
    assert data["fixture_version"] == "t1b_fidelity_merged_dirty_v1"
    assert set(data["dirty_slices"]) == {"out_of_order", "duplicate", "power_gap"}
    clock = data["fixed_clock"]
    assert clock["date"] == "2026-07-01" and clock["previous_date"] == "2026-06-30"
    assert clock["next_week_previous_date"] == "2026-07-10"
    return data


def _write_source(tmp_path, name, source):
    p = tmp_path / name
    p.write_text(source, encoding="utf-8")
    return p


def _extract_func_source(code, func_name):
    tree = ast.parse(code)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            seg = ast.get_source_segment(code, node)
            assert seg
            return textwrap.dedent(seg)
    raise AssertionError("function not found: %s" % func_name)


def _next_body_line(code, def_line):
    lines = code.splitlines()
    idx = lines.index(def_line)
    assert idx + 1 < len(lines)
    return lines[idx + 1]


class _G(object):
    pass


def _order_ns(price=4.7491, order_status="filled", with_g=True):
    log = _Log()
    issued = []
    get_order_calls = []
    counter = {"n": 0}

    def _order(security, amount, *a, **k):
        counter["n"] += 1
        oid = "ORD-%d" % counter["n"]
        issued.append((security, amount, oid))
        amt = abs(int(amount or 0))
        return Order(
            order_id=oid,
            security=security,
            direction="buy" if (amount or 0) > 0 else "sell",
            target=abs(float(amount or 0)) * price,
            filled=amt * price,
            target_amount=amt,
            filled_amount=amt,
            price=price,
            status=order_status,
        )

    def _get_order(oid):
        get_order_calls.append(oid)
        return None

    def _get_history(*args, **kwargs):
        count = kwargs.get("count")
        sec = kwargs.get("security_list") or kwargs.get("security")
        if isinstance(sec, (list, tuple)):
            return pd.DataFrame({
                "code": [str(s).split(".")[0] for s in sec],
                "close": [price] * len(sec),
            })
        return pd.DataFrame({"close": [price]})

    ns = {
        "order_target_value": lambda *a, **k: "PLAT_TARGET",
        "order": _order,
        "order_value": lambda *a, **k: "PLAT_VALUE",
        "order_percent": lambda *a, **k: "PLAT_PCT",
        "order_target_percent": lambda *a, **k: "PLAT_TPCT",
        "get_history": _get_history,
        "get_positions": lambda: [],
        "get_position": lambda s: None,
        "get_stock_status": lambda *a, **k: {},
        "get_order": _get_order,
        "log": log,
    }
    if with_g:
        g = _G()
        g.state = {}
        g.pending_order_audit = {}
        g.n = 0
        ns["g"] = g
    exec(compile(si._PTRADE_HELPERS.format(marker=""), "<qs_helpers>", "exec"), ns)
    exec(compile(si._QS_ORDER_SPLIT_EXT.format(marker=""), "<qs_order_ext>", "exec"), ns)
    ns["_qs_last_close_lookup"] = lambda s: price
    ns["_log"] = log
    ns["_issued"] = issued
    ns["_get_order_calls"] = get_order_calls
    return ns


def _bar_rows(rows_ms_close, code):
    out = []
    for ms_v, close in rows_ms_close:
        c = float(close)
        out.append((
            code, int(ms_v), c, c, c, c, 1000.0, 100000.0, 0.0, c, 1.0,
            None, None, c, c, c, c,
        ))
    return out


def _make_bars_db(tmp_path, rows_by_code, name="bars.db"):
    db = tmp_path / name
    con = duckdb.connect(str(db))
    con.execute(
        "CREATE TABLE stock_daily (code VARCHAR, time BIGINT, open DOUBLE, high DOUBLE, "
        "low DOUBLE, close DOUBLE, volume DOUBLE, amount DOUBLE, pctChg DOUBLE, "
        "preClose DOUBLE, turn DOUBLE, peTTM DOUBLE, pbMRQ DOUBLE, open_front DOUBLE, "
        "high_front DOUBLE, low_front DOUBLE, close_front DOUBLE)"
    )
    for code, rows in rows_by_code.items():
        payload = _bar_rows(rows, code)
        if payload:
            con.executemany(
                "INSERT INTO stock_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                payload,
            )
    con.close()
    return db


def _make_fund_db(tmp_path, fund_rows, include_or_yoy=True, name="fund.db"):
    db = tmp_path / name
    con = duckdb.connect(str(db))
    cols = (
        "code VARCHAR, ann_date BIGINT, end_date BIGINT, eps DOUBLE, bps DOUBLE, "
        "roe DOUBLE, pe_ttm DOUBLE, pb DOUBLE, ps_ttm DOUBLE, np_yoy DOUBLE"
    )
    if include_or_yoy:
        cols += ", or_yoy DOUBLE"
    con.execute("CREATE TABLE fin_indicator (" + cols + ")")
    for row in fund_rows:
        if include_or_yoy:
            con.execute(
                "INSERT INTO fin_indicator VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    row["code"], int(row["ann_date"]), int(row["end_date"]),
                    row["eps"], row["bps"], row["roe"], row["pe_ttm"],
                    row["pb"], row["ps_ttm"], row["np_yoy"], row["or_yoy"],
                ],
            )
        else:
            con.execute(
                "INSERT INTO fin_indicator VALUES (?,?,?,?,?,?,?,?,?,?)",
                [
                    row["code"], int(row["ann_date"]), int(row["end_date"]),
                    row["eps"], row["bps"], row["roe"], row["pe_ttm"],
                    row["pb"], row["ps_ttm"], row["np_yoy"],
                ],
            )
    con.close()
    return db


# --------------------------------------------------------------------- A ---


def test_a_pure_run_daily_capture_gives_cash_budget_without_reject(tmp_path):
    data = _load_fixture()
    clock = data["fixed_clock"]
    source = (
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    run_daily(context, weekly_rebalance, time='15:00')\n\n"
        "def weekly_rebalance(context):\n"
        "    order_target_value('515050.SS', 47491)\n"
    )
    src_path = _write_source(tmp_path, "pure_run_daily.py", source)
    res = si.convert_source(str(src_path), strategy_id="pure_run_daily", verbose=False)
    assert res.errors == []
    code = res.converted_code
    assert "def handle_data" not in code
    assert "run_daily_callback_capture_ctx" in res.coverage["injected_helpers"]
    assert not any("捕获未注入" in w for w in res.warnings)
    lines = code.splitlines()
    idx = lines.index("def weekly_rebalance(context):")
    assert lines[idx + 1].strip() == "_qs_capture_ctx(context)"
    idx_init = lines.index("def initialize(context):")
    assert lines[idx_init + 1].strip() != "_qs_capture_ctx(context)"

    func_src = _extract_func_source(code, "weekly_rebalance")
    ns = _order_ns(price=4.7491, order_status="filled")
    exec(compile(func_src, "<weekly_rebalance>", "exec"), ns)
    ctx = SimpleNamespace(
        previous_date=pd.Timestamp(clock["previous_date"]),
        current_dt=pd.Timestamp(clock["date"]),
        portfolio=SimpleNamespace(cash=100000.0),
    )
    ns["weekly_rebalance"](ctx)
    assert ns["_QS_RUNTIME_CTX"] is ctx
    budget = ns["_qs_cash_budget"]("515050.SS")
    assert budget is not None
    assert 0 < budget < 100000.0
    msgs = ns["_log"].all_msgs()
    assert not any("QS_CASH_BUDGET_ZERO" in m for m in msgs), msgs
    assert not any("QS_CASH_BUDGET basis=unavailable" in m for m in msgs), msgs
    assert any("QS_CASH_BUDGET basis=market_pool_conservative" in m for m in msgs)
    assert ns["_issued"], "expected a buy order for 515050 after budget available"
    assert ns["_issued"][0][0] == "515050.SS"
    assert ns["_issued"][0][1] > 0


def test_a_lifecycle_and_callback_capture_injection_idempotent(tmp_path):
    source = (
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    run_daily(context, daily_cb, time='15:00')\n"
        "    run_daily(no_ctx_cb, time='09:35')\n\n"
        "def before_trading_start(context, data):\n"
        "    g.before = 1\n\n"
        "def handle_data(context, data):\n"
        "    order_target_value('515050.SS', 100)\n\n"
        "def after_trading_end(context):\n"
        "    g.after = 1\n\n"
        "def daily_cb(context):\n"
        "    order_target_value('515050.SS', 100)\n\n"
        "def no_ctx_cb():\n"
        "    g.noctx = 1\n"
    )
    src_path = _write_source(tmp_path, "lifecycle_mix.py", source)
    res = si.convert_source(str(src_path), strategy_id="lifecycle_mix", verbose=False)
    assert res.errors == []
    code = res.converted_code
    lines = code.splitlines()
    for def_line in (
        "def before_trading_start(context, data):",
        "def handle_data(context, data):",
        "def after_trading_end(context):",
        "def daily_cb(context):",
    ):
        idx = lines.index(def_line)
        assert lines[idx + 1].strip() == "_qs_capture_ctx(context)", def_line
    idx_init = lines.index("def initialize(context):")
    assert lines[idx_init + 1].strip() != "_qs_capture_ctx(context)"
    idx_noctx = lines.index("def no_ctx_cb():")
    assert lines[idx_noctx + 1].strip() != "_qs_capture_ctx(context)"
    cov = res.coverage["injected_helpers"]
    for key in (
        "handle_data_capture_ctx",
        "before_trading_start_capture_ctx",
        "after_trading_end_capture_ctx",
        "run_daily_callback_capture_ctx",
    ):
        assert key in cov, key
    # Re-running injection on an already-injected product is byte-identical (idempotent skip)
    conv2 = si.SourceConverter(strategy_id="lifecycle_mix", inject_helpers=True)
    out2 = conv2._inject_all(code)
    assert out2 == code
    # Manual first-line capture is respected (no duplicate injection)
    manual = (
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    pass\n\n"
        "def handle_data(context, data):\n"
        "    _qs_capture_ctx(context)\n"
        "    order_target_value('515050.SS', 100)\n"
    )
    conv3 = si.SourceConverter(strategy_id="manual_capture", inject_helpers=True)
    res3 = conv3.convert(manual)
    hd_src = _extract_func_source(res3.converted_code, "handle_data")
    assert hd_src.count("_qs_capture_ctx(context)") == 1
    assert res3.warnings == [] or not any("捕获未注入" in w for w in res3.warnings)


# --------------------------------------------------------------------- B ---


def test_b_window_cache_count5_then_260_and_short_history_no_padding(tmp_path):
    data = _load_fixture()
    clock = data["fixed_clock"]
    before_ms = int(clock["before_ms"])
    normal = data["dirty_slices"]["out_of_order"]
    short = data["dirty_slices"]["power_gap"]
    code = normal["code"]
    short_code = short["short_code"]
    db = _make_bars_db(tmp_path, {
        code: normal["rows_ms_close"],
        short_code: short["short_rows_ms_close"],
    })
    da = DuckDBDataAccess(db)
    wrapped = da.query_bars_by_count_batch([code], 5, before_ms)
    assert len(wrapped[code]) == 5
    impl_calls = []
    orig_impl = da._query_bars_by_count_batch_impl

    def _spy(codes, count, before, use_qfq=False):
        impl_calls.append((list(codes), int(count)))
        return orig_impl(codes, count, before, use_qfq=use_qfq)

    da._query_bars_by_count_batch_impl = _spy
    got260 = da.query_bars_by_count_batch([code], 260, before_ms)[code]
    assert len(got260) == 260, "window cache must expand instead of truncating to 60"
    expected = sorted([(int(t), float(c)) for t, c in normal["rows_ms_close"]])[-260:]
    assert [int(t) for t in got260["time"].tolist()] == [t for t, _ in expected]
    assert [round(float(c), 2) for c in got260["close"].tolist()] == [c for _, c in expected]
    assert got260["trade_date"].is_monotonic_increasing
    assert impl_calls and impl_calls[-1][1] == 260
    n_calls = len(impl_calls)
    got260_again = da.query_bars_by_count_batch([code], 260, before_ms)[code]
    assert len(got260_again) == 260
    assert len(impl_calls) == n_calls, "cached need=260 must not refetch"
    # short real history: 48 rows returned exactly, no padding/zeros
    got5 = da.query_bars_by_count_batch([short_code], 5, before_ms)[short_code]
    assert len(got5) == 5
    short_calls = []
    orig_impl_short = da._query_bars_by_count_batch_impl
    da._query_bars_by_count_batch_impl = lambda codes, count, before, use_qfq=False: (
        short_calls.append((list(codes), int(count))),
        orig_impl_short(codes, count, before, use_qfq=use_qfq),
    )[1]
    got_short = da.query_bars_by_count_batch([short_code], 260, before_ms)[short_code]
    assert len(got_short) == 48
    exp_short = sorted([(int(t), float(c)) for t, c in short["short_rows_ms_close"]])
    assert [int(t) for t in got_short["time"].tolist()] == [t for t, _ in exp_short]
    assert [round(float(c), 2) for c in got_short["close"].tolist()] == [c for _, c in exp_short]
    assert not got_short["close"].isna().any()
    assert (got_short["close"] > 0).all()
    assert short_calls and short_calls[-1][1] == 260
    n_short = len(short_calls)
    da.query_bars_by_count_batch([short_code], 260, before_ms)
    assert len(short_calls) == n_short, "short history max need tracked; no repeat refetch"
    # cross-day window reset still expands correctly
    next_ms = int(clock["next_before_ms"])
    got_next = da.query_bars_by_count_batch([code], 260, next_ms)[code]
    assert len(got_next) == 260
    assert da._bars_window_ms == next_ms


def test_b_window_cache_pool_states_never_truncate(tmp_path):
    data = _load_fixture()
    clock = data["fixed_clock"]
    before_ms = int(clock["before_ms"])
    normal = data["dirty_slices"]["out_of_order"]
    code = normal["code"]
    for mode in ("no_pool", "pool_filled", "pool_locked"):
        db = _make_bars_db(tmp_path, {code: normal["rows_ms_close"]}, name="pool_%s.db" % mode)
        da = DuckDBDataAccess(db)
        if mode == "pool_filled":
            da.set_pool([code])
            da.query_bars_by_count_batch([code], 5, before_ms)
        elif mode == "pool_locked":
            da.set_pool([code])
            da.query_bars_by_count_batch([code], 5, before_ms)
            da._bars_pool_expand_locked = True
            da._bars_pool_expansions = da._POOL_EXPAND_LIMIT + 1
        got = da.query_bars_by_count_batch([code], 260, before_ms)[code]
        assert len(got) == 260, mode
        assert got["close"].notna().all() and (got["close"] > 0).all()
        # also short-history code under the same pool mode returns actual rows only
        short_code = data["dirty_slices"]["power_gap"]["short_code"]
        if mode == "no_pool":
            # separate DB only needed to prove short rows not padded in empty-pool mode
            db2 = _make_bars_db(tmp_path, {short_code: data["dirty_slices"]["power_gap"]["short_rows_ms_close"]}, name="short_nopool.db")
            da2 = DuckDBDataAccess(db2)
            da2.query_bars_by_count_batch([short_code], 5, before_ms)
            got_short = da2.query_bars_by_count_batch([short_code], 260, before_ms)[short_code]
            assert len(got_short) == 48
            assert (got_short["close"] > 0).all()


def test_b_dirty_power_gap_no_fabricated_rows(tmp_path):
    data = _load_fixture()
    clock = data["fixed_clock"]
    before_ms = int(clock["before_ms"])
    gap = data["dirty_slices"]["power_gap"]
    code = gap["code"]
    gap_dates = set(gap["gap_dates"])
    db = _make_bars_db(tmp_path, {code: gap["rows_ms_close"]})
    da = DuckDBDataAccess(db)
    da.query_bars_by_count_batch([code], 5, before_ms)
    got = da.query_bars_by_count_batch([code], 260, before_ms)[code]
    assert len(got) == 260
    assert not (set(got["trade_date"].tolist()) & gap_dates), "gap dates must not be synthesized"
    expected = sorted([(int(t), float(c)) for t, c in gap["rows_ms_close"]])[-260:]
    assert [int(t) for t in got["time"].tolist()] == [t for t, _ in expected]
    assert [round(float(c), 2) for c in got["close"].tolist()] == [c for _, c in expected]


def test_b_status_cache_bare_suffix_interop_zero_fallback_and_order_object(tmp_path):
    data = _load_fixture()
    dup = data["dirty_slices"]["duplicate"]
    rows = dup["batch_rows"]
    assert len(rows) > len({r["code"] for r in rows}), "fixture must contain duplicate rows"
    log = _Log()
    single_calls = []
    batch_calls = []
    ns = _order_ns(price=10.0, order_status="filled")
    ns["log"] = log
    ns["_log"] = log
    ns["get_history"] = lambda *a, **k: pd.DataFrame()
    ns["filter_stock_by_status"] = lambda stocks, filter_type=None, query_date=None, *a, **k: list(stocks)

    def _hist(*args, **kwargs):
        count = kwargs.get("count")
        if count is None and args:
            count = args[0]
        sec = kwargs.get("security_list") or kwargs.get("security")
        if isinstance(sec, (list, tuple)):
            batch_calls.append(list(sec))
            return pd.DataFrame({
                "code": [r["code"] for r in rows],
                "close": [r["close"] for r in rows],
            })
        single_calls.append((sec, count))
        return pd.DataFrame({"close": [10.0]})

    ns["get_history"] = _hist
    exec(compile(si._QS_FILTER_STATUS_EXT.format(marker=""), "<filter_ext>", "exec"), ns)
    codes = list(dup["codes"])
    out = ns["filter_stock_by_status"](codes, "ST")
    assert out == dup["expected_survivors"]
    assert len(batch_calls) == 1
    assert single_calls == [], "prefetch bare keys must satisfy suffixed lookups (zero fallback)"
    assert set(ns["_QSFilterStatusState"].cache) == {"900001", "900002", "900003"}
    # second call with bare/suffixed mix hits cache (no extra batch / no single fallback)
    out2 = ns["filter_stock_by_status"](["900001", "900002.SZ", "900003"], "ST")
    assert out2 == ["900001", "900003"]
    assert len(batch_calls) == 1
    assert single_calls == []
    # Order object direct state mapping (filled -> final_ok, no get_order false positive)
    ns_obj = _order_ns(price=12.3, order_status="filled")
    filled = Order(order_id="o1", security="900001.SZ", direction="buy",
                   filled=1230.0, filled_amount=100, price=12.3, status="filled")
    state, px = ns_obj["_qs_check_order_state"](filled)
    assert state == "final_ok" and px == 12.3
    assert ns_obj["_get_order_calls"] == []
    rej = Order(order_id="o2", security="900001.SZ", direction="buy", status="rejected")
    assert ns_obj["_qs_check_order_state"](rej)[0] == "final_reject"
    can = Order(order_id="o3", security="900001.SZ", direction="buy", status="cancelled")
    assert ns_obj["_qs_check_order_state"](can)[0] == "final_reject"
    pend = Order(order_id="o4", security="900001.SZ", direction="buy", status="pending")
    assert ns_obj["_qs_check_order_state"](pend)[0] == "pending"
    ns_obj["_qs_report_acceptance"]("order", "900001.SZ", [filled])
    msgs = ns_obj["_log"].all_msgs()
    assert not any("QS_ORDER_MISSING" in m for m in msgs), msgs
    assert not any("QS_ORDER_ACCEPT" in m and "pending=" in m and "pending=0" not in m for m in msgs), msgs
    # string order id path keeps original get_order semantics (None -> missing + warning)
    assert ns_obj["_qs_check_order_state"]("OID-STR")[0] == "missing"
    assert ns_obj["_get_order_calls"] == ["OID-STR"]
    ns_obj["_qs_report_acceptance"]("order", "900001.SZ", ["OID-STR"])
    msgs2 = ns_obj["_log"].all_msgs()
    assert any("QS_ORDER_MISSING" in m for m in msgs2)
    # platform string status path preserved
    assert ns_obj["_qs_check_order_state"].__name__ == "_qs_check_order_state"
    ns_obj["get_order"] = lambda oid: SimpleNamespace(status="5", price=1.5)
    assert ns_obj["_qs_check_order_state"]("P1") == ("final_ok", 1.5)
    ns_obj["get_order"] = lambda oid: SimpleNamespace(status="8", price=1.5)
    assert ns_obj["_qs_check_order_state"]("P2") == ("final_reject", 1.5)


# --------------------------------------------------------------------- C ---


def test_c_platform_field_alias_local_compat_and_cache_key(tmp_path):
    data = _load_fixture()
    clock = data["fixed_clock"]
    db = _make_fund_db(tmp_path, data["fundamental_rows"])
    api = PtradeAPI(fundamental=DuckDBFundamentalDataProvider(db))
    api._query_cache = {}
    calls = []
    orig_get_financial = api._fundamental.get_financial

    def _counting(codes, table, date, fields=None, *a, **k):
        calls.append((list(codes), table, tuple(fields or ())))
        return orig_get_financial(codes, table, date, fields, *a, **k)

    api._fundamental.get_financial = _counting
    prev = clock["previous_date"]
    growth = api.get_fundamentals(
        ["900001.SZ"], "growth_ability",
        fields=["operating_revenue_grow_rate", "publ_date", "end_date"], date=prev)
    assert "or_yoy" in growth.columns
    assert float(growth["or_yoy"].iloc[0]) == pytest.approx(12.5)
    eps = api.get_fundamentals(
        ["900001.SZ"], "eps",
        fields=["basic_eps", "publ_date", "end_date"], date=prev)
    assert "eps" in eps.columns
    assert float(eps["eps"].iloc[0]) == pytest.approx(1.25)
    assert len(calls) == 2
    # Native local field call hits the same normalized cache key (no extra provider call)
    growth_native = api.get_fundamentals(
        ["900001.SZ"], "growth_ability",
        fields=["or_yoy", "publ_date", "end_date"], date=prev)
    assert float(growth_native["or_yoy"].iloc[0]) == pytest.approx(12.5)
    assert len(calls) == 2
    eps_native = api.get_fundamentals(
        ["900001.SZ"], "eps", fields=["eps", "publ_date", "end_date"], date=prev)
    assert float(eps_native["eps"].iloc[0]) == pytest.approx(1.25)
    assert len(calls) == 2
    # Alias + native duplicates normalize and dedupe before cache key/fields
    dedup = api.get_fundamentals(
        ["900001.SZ"], "growth_ability",
        fields=["operating_revenue_grow_rate", "or_yoy", "or_yoy", "publ_date", "end_date"],
        date=prev)
    assert list(dedup.columns) == ["or_yoy", "publ_date", "end_date"]
    assert len(calls) == 2
    # Batch path delegates and returns non-empty local columns
    batch = api.get_fundamentals_batch(
        ["900002.SZ", "900001.SZ"], "growth_ability",
        fields=["operating_revenue_grow_rate", "publ_date"], date=prev)
    assert "or_yoy" in batch.columns
    vals = batch["or_yoy"].dropna().tolist()
    assert sorted(round(float(v), 2) for v in vals) == [-3.5, 12.5]
    # Schema-compat path when fin_indicator lacks or_yoy: column stays NULL/NaN, no fake value
    db2 = _make_fund_db(tmp_path, data["fundamental_rows"], include_or_yoy=False, name="fund_no_or_yoy.db")
    api2 = PtradeAPI(fundamental=DuckDBFundamentalDataProvider(db2))
    miss = api2.get_fundamentals(
        ["900001.SZ"], "growth_ability",
        fields=["operating_revenue_grow_rate", "publ_date", "end_date"], date=prev)
    assert "or_yoy" in miss.columns or len(miss) == 0
    assert miss["or_yoy"].dropna().empty


def test_c_before_trading_start_captures_exact_t_minus_1_first_and_next_week(tmp_path):
    data = _load_fixture()
    clock = data["fixed_clock"]
    source = (
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    g.n = 0\n\n"
        "def before_trading_start(context, data):\n"
        "    g.n = g.n + 1\n\n"
        "def handle_data(context, data):\n"
        "    order_target_value('515050.SS', 1000)\n"
    )
    src_path = _write_source(tmp_path, "before_start_t1.py", source)
    res = si.convert_source(str(src_path), strategy_id="before_start_t1", verbose=False)
    assert res.errors == []
    code = res.converted_code
    lines = code.splitlines()
    idx = lines.index("def before_trading_start(context, data):")
    assert lines[idx + 1].strip() == "_qs_capture_ctx(context)"
    cov = res.coverage["injected_helpers"]
    assert "before_trading_start_capture_ctx" in cov
    assert "handle_data_capture_ctx" in cov
    ns = _order_ns(price=4.7491, order_status="filled")
    ns["g"].n = 0
    ns["get_fundamentals"] = lambda *a, **k: None
    exec(compile(si._QS_FUNDAMENTALS_EXT.format(marker="", eps_basis="basic"), "<fund_ext>", "exec"), ns)
    func_src = _extract_func_source(code, "before_trading_start")
    exec(compile(func_src, "<before_trading_start>", "exec"), ns)
    ctx_first = SimpleNamespace(
        previous_date=pd.Timestamp(clock["previous_date"]),
        current_dt=pd.Timestamp(clock["date"]),
        portfolio=SimpleNamespace(cash=100000.0),
    )
    ns["before_trading_start"](ctx_first, None)
    assert ns["g"].n == 1
    assert ns["_qs_prev_trade_day_str"]() == clock["previous_date"]
    # stale ctx from prior handle_data (T-2 relative to next week) must be overwritten
    ns["_QS_RUNTIME_CTX"] = SimpleNamespace(
        previous_date=pd.Timestamp(clock["stale_t_minus_2"]),
        current_dt=pd.Timestamp(clock["next_week_previous_date"]),
        portfolio=SimpleNamespace(cash=100000.0),
    )
    ctx_next = SimpleNamespace(
        previous_date=pd.Timestamp(clock["next_week_previous_date"]),
        current_dt=pd.Timestamp(clock["next_week_date"]),
        portfolio=SimpleNamespace(cash=100000.0),
    )
    ns["before_trading_start"](ctx_next, None)
    assert ns["g"].n == 2
    assert ns["_qs_prev_trade_day_str"]() == clock["next_week_previous_date"]
    assert ns["_qs_prev_trade_day_str"]() != clock["stale_t_minus_2"]


def test_exclusive_batch_gate_rejects_cross_batch_mix():
    """e6917: actual gate rejects mixing T1B-exclusive and E6917-exclusive files."""
    from tests.item172_c2_p0 import test_item172_t1_acceptance as gate_mod

    t1b_unique = set(gate_mod.T1B_HARDENING_WRITESET) - set(
        gate_mod.E6917_FIDELITY_MERGED_WRITESET
    )
    e6917_unique = set(gate_mod.E6917_FIDELITY_MERGED_WRITESET) - set(
        gate_mod.T1B_HARDENING_WRITESET
    )
    assert t1b_unique and e6917_unique
    assert "scripts/item172_conversion_acceptance.py" in t1b_unique
    assert "quantstudio/strategy_compiler/source_import.py" in e6917_unique
    gate = gate_mod._assert_exclusive_batch_writeset
    assert gate([]) is True
    assert gate(t1b_unique) is True
    assert gate(e6917_unique) is True
    mixed = [
        "scripts/item172_conversion_acceptance.py",
        "quantstudio/strategy_compiler/source_import.py",
    ]
    with pytest.raises(AssertionError) as excinfo:
        gate(mixed)
    assert "mixed-batch" in str(excinfo.value)
    mixed_with_shared = mixed + ["quantstudio/backtest/ptrade_api.py"]
    with pytest.raises(AssertionError):
        gate(mixed_with_shared)
    acc_source = Path(gate_mod.__file__).read_text(encoding="utf-8")
    assert "set(T1B_HARDENING_WRITESET) | set(E6917_FIDELITY_MERGED_WRITESET)" not in acc_source
