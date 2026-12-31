# -*- coding: utf-8 -*-
"""Item 172 / 253 / 269 T2 统一修复批回归测试（v1.0.5）。

[SDD-SYNC: v1.0.5 SPEC-CONV-QMT-VIEW-001 SPEC-CONV-FILTER-BATCH-001 SPEC-CONV-FILTER-ONLY-001]

覆盖：
- QMT _QmtPortfolioView 六别名（portfolio_value / available_cash）与视图行为；
- PTrade filter_stock_by_status 500 分批、全形态解析、call-local miss、日界正价缓存、
  结构化脱敏告警、预算与单股零回退；
- filter-only 真实产物 _bare_code 公共依赖、自包含日期提取与 math/pandas 回退；
- 快照/多批/跨日/部分命中/探针失败/无日期真实产物/旧夹具兼容边界。
"""
import ast
import math
import textwrap
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import quantstudio.strategy_compiler.source_import as si
import quantstudio.strategy_compiler.source_import_qmt as sq
from quantstudio.strategy_compiler.source_import import convert_source

DAY1 = "2026-07-01"
DAY2 = "2026-07-02"


def _day_df(rows, day=DAY1):
    return pd.DataFrame([(str(c), pd.Timestamp(day + " 15:00:00"), px) for c, px in rows],
                        columns=["code", "time", "close"])


class _Log:
    def __init__(self, warnings=None):
        self.warnings = warnings if warnings is not None else []

    def warning(self, msg, *a, **k):
        self.warnings.append(str(msg))

    def info(self, msg, *a, **k):
        pass


def _mk_ns(history_fn, native_result=None, pd_alias=True, warnings=None):
    calls = {"native": [], "history": []}

    def _native(stocks, filter_type=None, query_date=None, *a, **k):
        calls["native"].append((tuple(stocks), filter_type))
        return list(native_result if native_result is not None else stocks)

    def _hist(*a, **k):
        calls["history"].append(dict(k))
        return history_fn(*a, **k)

    log = _Log(warnings)
    ns = {"filter_stock_by_status": _native, "get_history": _hist, "log": log}
    exec(si._PTRADE_HELPERS.format(marker="# m"), ns)
    exec(si._QS_FILTER_STATUS_EXT.format(marker="# m"), ns)
    if pd_alias:
        ns["_qs_pd"] = pd
        ns["_qs_np"] = np
    ns["_calls"] = calls
    ns["_warnings"] = log.warnings
    return ns


def _set_holder(ns, day):
    ns["_QSContextHolder"] = type("_QSContextHolder", (), {
        "ctx": SimpleNamespace(current_dt=pd.Timestamp(day))})


def _real_filter_only(tmp_path, codes, extra_body=""):
    src = (
        "def initialize(context):\n"
        "    g.out = []\n\n"
        "def handle_data(context, data):\n"
        "    g.out = filter_stock_by_status(" + repr(list(codes)) + ", 'ST')\n"
        + extra_body
    )
    path = tmp_path / "filter_only_quantstudio.py"
    path.write_text(textwrap.dedent(src), encoding="utf-8")
    res = convert_source(path, strategy_id="filter_only", verbose=False)
    assert res.errors == []
    return res.converted_code


def _exec_real(code, native_result, history_fn, extra=None):
    calls = {"history": [], "single": []}

    def _stub(*a, **k):
        count = k.get("count")
        if count is None and a:
            count = a[0]
        kw = dict(k)
        if "security_list" in kw:
            sec = kw.get("security_list")
        elif "security" in kw:
            sec = kw.get("security")
        elif a:
            sec = a[-1]
        else:
            sec = None
        calls["history"].append({"count": count, "sec": sec, "kw": kw})
        if count == 5:
            calls["single"].append(sec)
        return history_fn(count=count, sec=sec, kw=kw)

    def _native(stocks, filter_type=None, query_date=None, *a, **k):
        return list(native_result)

    log = _Log()
    ns = {"filter_stock_by_status": _native, "get_history": _stub, "log": log,
          "g": SimpleNamespace(out=None)}
    if extra:
        ns.update(extra)
    exec(compile(code, "<filter_only_product>", "exec"), ns)
    ns["_calls"] = calls
    ns["_log"] = log
    return ns


# ---------------------------------------------------------------------------
# QMT condition 1: _QmtPortfolioView aliases
# ---------------------------------------------------------------------------

_QMT_VIEW_NS = None


def _qmt_view_ns():
    global _QMT_VIEW_NS
    if _QMT_VIEW_NS is None:
        ns = {"_qs_get_positions": lambda C: getattr(C, "_positions", {})}
        exec(sq._QS_QMT_CONTEXT_VIEW_EXT, ns)
        ns["get_trade_detail_data"] = lambda *a, **k: []
        _QMT_VIEW_NS = ns
    return dict(_QMT_VIEW_NS)


def test_qmt_view_template_and_rendered_minimal_strategy():
    src = (
        "def initialize(ctx):\n"
        "    g.pool = ['600000.SS']\n\n"
        "def handle_data(ctx, data):\n"
        "    total = float(context.portfolio.portfolio_value)\n"
        "    log.info(str(total))\n"
    )
    result = sq.QmtSourceConverter(src).convert()
    assert result.errors == []
    code = result.converted_code
    assert "float(context.portfolio.portfolio_value)" in code
    assert "def portfolio_value(self):" in code
    assert "def available_cash(self):" in code
    assert "return self.total_value" in code
    assert "return self.cash" in code
    # 策略体保留；产物 GBK 可编码
    assert "total = float(context.portfolio.portfolio_value)" in code
    assert code.encode("gbk").startswith(b"#coding:gbk")


def test_qmt_portfolio_view_empty_account_six_aliases():
    ns = _qmt_view_ns()
    C = SimpleNamespace(capital=100000, accountID="")
    p = ns["_QmtPortfolioView"](C)
    assert p.cash == 100000.0
    assert p.available_cash == 100000.0
    assert p.positions_value == 0.0
    assert p.market_value == 0.0
    assert p.total_value == 100000.0
    assert p.portfolio_value == 100000.0
    for name in ("portfolio_value", "available_cash", "cash", "positions_value",
                 "total_value", "market_value"):
        val = getattr(p, name)
        assert val is not None
        assert float(val) == val
    assert getattr(p, "no_such_field", None) is None


def test_qmt_portfolio_view_with_position_and_context_view():
    ns = _qmt_view_ns()
    closes = pd.DataFrame({"close": [2.0]})

    class _C:
        capital = 100000.0
        accountID = ""
        barpos = 0

        def __init__(self):
            self._positions = {"600000.SH": SimpleNamespace(amount=100)}

        def get_bar_timetag(self, bp):
            return 1782864000000

        def get_market_data_ex(self, fields, codes, **kw):
            return {codes[0]: closes}

    C = _C()
    p = ns["_QmtPortfolioView"](C)
    assert p.positions_value == 200.0
    assert p.market_value == p.positions_value
    assert p.portfolio_value == p.total_value
    assert p.available_cash == p.cash
    assert p.total_value == p.cash + p.positions_value

    v = ns["_QmtContextView"](C)
    assert v.portfolio_value == v.portfolio.total_value
    assert float(v.portfolio.portfolio_value) == p.total_value
    assert getattr(v.portfolio, "no_such_field", None) is None
    C.extra_attr = "passthrough"
    assert getattr(v, "extra_attr") == "passthrough"


# ---------------------------------------------------------------------------
# Filter template safety / self-contained dependencies
# ---------------------------------------------------------------------------

def test_filter_template_format_py35_ast_and_no_naked_conditional_names():
    formatted = si._QS_FILTER_STATUS_EXT.format(marker="# m")
    tree = ast.parse(formatted, feature_version=(3, 5))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    forbidden = {"_QSLastCloseState", "_qs_record_trade_day", "_QSContextHolder",
                 "_qs_pd", "_qs_np", "_qs_bare"}
    assert not (names & forbidden), sorted(names & forbidden)
    # filter-only public dependency _bare_code exists in unconditionally injected helpers
    assert "def _bare_code(" in si._PTRADE_HELPERS.format(marker="# m")
    assert "_qs_bare" not in formatted


def test_filter_extract_day_and_structured_parse_without_pd_alias():
    ns = _mk_ns(lambda *a, **k: None, pd_alias=False)
    assert ns["_qs_status_extract_day"](_day_df([("000001.SZ", 0.8)], DAY1)) == DAY1
    assert ns["_qs_status_extract_day"]({"time": pd.Timestamp(DAY2)}) == DAY2
    assert ns["_qs_status_extract_day"]({"000001.SZ": _day_df([("000001.SZ", 0.8)], DAY2)}) == DAY2
    arr = np.array([
        ("000001.SZ", 0.80, DAY1),
        ("000001.SZ", 0.90, DAY2),
    ], dtype=[("code", "U10"), ("close", "f8"), ("trade_date", "U10")])
    assert ns["_qs_status_extract_day"](arr) == DAY2
    assert ns["_qs_status_extract_day"]([pd.Timestamp(DAY1), pd.Timestamp(DAY2)]) == DAY2
    assert ns["_qs_status_extract_day"](float("nan")) == ""
    assert ns["_qs_status_extract_day"](None) == ""
    # structured array conversion: no _qs_pd alias -> local import pandas fallback
    prices, reasons, ok = ns["_qs_status_parse_response"](arr, ["000001.SZ"])
    assert ok is True
    assert prices == {"000001": 0.90}
    assert reasons == {}
    # math.isfinite boundary without numpy alias
    assert ns["_qs_status_parse_close"](float("inf")) == (None, "nan")
    assert ns["_qs_status_parse_close"](float("nan")) == (None, "nan")
    assert ns["_qs_status_parse_close"](0) == (None, "nonpositive")
    assert ns["_qs_status_parse_close"](-1) == (None, "nonpositive")
    assert ns["_qs_status_parse_close"](0.80) == (0.80, "")


# ---------------------------------------------------------------------------
# Parse matrix
# ---------------------------------------------------------------------------

def test_filter_parse_matrix_shapes_and_unattributable():
    ns = _mk_ns(lambda *a, **k: None)
    parse = ns["_qs_status_parse_response"]
    req = ["000001.SZ", "000002.SZ"]

    # long table with duplicates/unsorted time; last row per code wins
    long_df = pd.DataFrame([
        ("000001.SZ", pd.Timestamp(DAY2 + " 15:00:00"), 0.80),
        ("000001.SZ", pd.Timestamp(DAY1 + " 15:00:00"), 8.65),
        ("000002.SZ", pd.Timestamp(DAY1 + " 15:00:00"), 0.99),
    ], columns=["code", "time", "close"])
    prices, reasons, ok = parse(long_df, req)
    assert ok and prices == {"000001": 0.80, "000002": 0.99}

    # wide columns = codes
    wide = pd.DataFrame({"000001.SZ": [8.65, 0.80], "000002.SZ": [0.99, 1.00]})
    prices, reasons, ok = parse(wide, req)
    assert ok and prices == {"000001": 0.80, "000002": 1.00}

    # wide MultiIndex columns
    mi = pd.DataFrame({("close", "000001.SZ"): [8.65, 0.80],
                       ("close", "000002.SZ"): [9.0, 1.01]})
    mi.columns = pd.MultiIndex.from_tuples(mi.columns)
    prices, reasons, ok = parse(mi, req)
    assert ok and prices == {"000001": 0.80, "000002": 1.01}

    # row index = codes, columns = dates/fields
    ri = pd.DataFrame({"2026-06-30": [8.0, 7.0], "2026-07-01": [0.80, 1.00]},
                      index=pd.Index(["000001.SZ", "000002.SZ"], name="code"))
    prices, reasons, ok = parse(ri, req)
    assert ok and prices == {"000001": 0.80, "000002": 1.00}

    # dict mapping code -> df/scalar/structured
    dict_resp = {"000001.SZ": _day_df([("000001.SZ", 0.80)]),
                 "000002.SZ": {"close": 1.00}}
    prices, reasons, ok = parse(dict_resp, req)
    assert ok and prices == {"000001": 0.80, "000002": 1.00}

    # Series indexed by codes
    ser = pd.Series([0.80, 1.00], index=["000001.SZ", "000002.SZ"])
    prices, reasons, ok = parse(ser, req)
    assert ok and prices == {"000001": 0.80, "000002": 1.00}

    # list of dict rows
    rows = [{"code": "000001.SZ", "time": DAY1, "close": 0.80},
            {"code": "000002.SZ", "time": DAY1, "close": 1.00}]
    prices, reasons, ok = parse(rows, req)
    assert ok and prices == {"000001": 0.80, "000002": 1.00}

    # explicit missing/nan/nonpositive per code
    bad = {"000001.SZ": None, "000002.SZ": float("nan")}
    prices, reasons, ok = parse(bad, req)
    assert ok is True and prices == {}
    assert reasons == {"000001": "missing_price", "000002": "nan"}
    bad2 = {"000001.SZ": 0, "000002.SZ": float("inf")}
    prices, reasons, ok = parse(bad2, req)
    assert prices == {} and reasons == {"000001": "nonpositive", "000002": "nan"}

    # multi-code flat table without code column -> unattributable
    flat = pd.DataFrame({"time": [DAY1, DAY1], "close": [0.80, 1.00]})
    prices, reasons, ok = parse(flat, req)
    assert ok is False and prices == {}
    assert set(reasons.values()) == {"unattributable_multi"}

    # single code valid shape allowed; other-code single column not borrowed
    single = pd.DataFrame({"time": [DAY1], "close": [0.80]})
    prices, reasons, ok = parse(single, ["000001.SZ"])
    assert ok and prices == {"000001": 0.80}
    other = pd.DataFrame({"999999.SZ": [0.01]})
    prices, reasons, ok = parse(other, ["000001.SZ"])
    assert ok and prices == {} and reasons == {"000001": "missing_price"}

    # empty shapes
    for empty in (None, pd.DataFrame(), {}, []):
        prices, reasons, ok = parse(empty, req)
        assert ok is False and prices == {}
        assert set(reasons.values()) == {"empty"}


# ---------------------------------------------------------------------------
# Batch budget / threshold / failure / warning
# ---------------------------------------------------------------------------

def test_filter_batch_boundaries_and_budget():
    for n, calls_expected in ((500, 1), (501, 2), (5205, 11)):
        codes = ["%06d.SZ" % (i + 1) for i in range(n)]
        close_map = {"%06d" % (i + 1): 8.65 for i in range(n)}

        def hist(*a, **k):
            sec = k.get("security_list")
            return pd.DataFrame([(str(c), pd.Timestamp(DAY1 + " 15:00:00"),
                                  close_map[str(c).split(".")[0]]) for c in sec],
                                columns=["code", "time", "close"])

        ns = _mk_ns(hist, native_result=codes)
        out = ns["filter_stock_by_status"](codes, "ST")
        assert out == codes
        assert len(ns["_calls"]["history"]) == calls_expected
        for c in ns["_calls"]["history"]:
            assert c["count"] == 1
            assert not c.get("is_dict")
            assert len(c["security_list"]) <= 500
            assert isinstance(c["security_list"], list)
        assert ns["_warnings"] == []


def test_filter_threshold_and_missing_price_semantics():
    codes = ["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ",
             "000005.SZ", "000006.SZ", "000007.SZ", "000008.SZ",
             "000009.SZ", "000010.SZ"]
    resp = {
        "000001.SZ": 0.80, "000002.SZ": 0.99, "000003.SZ": 1.00, "000004.SZ": 1.01,
        "000005.SZ": None, "000006.SZ": float("nan"), "000007.SZ": 0,
        "000008.SZ": -1, "000009.SZ": float("inf"), "000010.SZ": float("-inf"),
    }

    def hist(*a, **k):
        return resp

    ns = _mk_ns(hist, native_result=codes)
    out = ns["filter_stock_by_status"](codes, "ST")
    assert out == ["000003.SZ", "000004.SZ", "000005.SZ", "000006.SZ",
                   "000007.SZ", "000008.SZ", "000009.SZ", "000010.SZ"]
    assert len(ns["_calls"]["history"]) == 1
    assert ns["_calls"]["history"][0]["count"] == 1
    assert len(ns["_warnings"]) == 1
    w = ns["_warnings"][0]
    assert "QS_FILTER_PREFETCH_FAIL" in w
    assert "batch=1/1" in w and "gap=6" in w and "reason=mixed" in w and "exc=none" in w
    # 0.80/0.99 cached as positive values, still <1 filtered next call
    assert ns["_QSFilterStatusState"].cache["000001"] == 0.80
    assert ns["_QSFilterStatusState"].cache["000002"] == 0.99
    assert ns["_QSFilterStatusState"].day == ""


def test_filter_single_code_explicit_bad_price_failopen_warning():
    cases = [
        (None, "missing_price"), (float("nan"), "nan"), (0, "nonpositive"),
        (-2.0, "nonpositive"), (float("inf"), "nan"),
    ]
    for value, reason in cases:
        ns = _mk_ns(lambda *a, **k: {"000001.SZ": value}, native_result=["000001.SZ"])
        out = ns["filter_stock_by_status"](["000001.SZ"], "ST")
        assert out == ["000001.SZ"]
        assert len(ns["_warnings"]) == 1
        w = ns["_warnings"][0]
        assert "QS_FILTER_PREFETCH_FAIL" in w and ("reason=%s" % reason) in w
        assert "gap=1" in w
        assert ns["_calls"]["history"][0]["count"] == 1
        assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])
        assert ns["_QSFilterStatusState"].cache == {}


def test_filter_batch_exception_sanitized_warning_and_single_zero():
    secret_word = "tok" + "en" + "=" + "ABCDEFGH12345678"
    email = "user" + chr(64) + "example.com"
    url = "https" + "://" + "example.com/path"
    ip = ".".join(("10", "20", "30", "40"))
    long_num = "13800138000"
    payload = " ".join((secret_word, email, url, ip, long_num))

    def hist(*a, **k):
        raise RuntimeError("boom " + payload)

    ns = _mk_ns(hist, native_result=["000001.SZ", "000002.SZ"])
    out = ns["filter_stock_by_status"](["000001.SZ", "000002.SZ"], "ST")
    assert out == ["000001.SZ", "000002.SZ"]
    assert len(ns["_warnings"]) == 1
    w = ns["_warnings"][0]
    assert w.startswith("QS_FILTER_PREFETCH_FAIL ")
    assert "batch=1/1" in w and "gap=2" in w and "reason=exception" in w
    assert "exc=RuntimeError" in w
    for raw in (secret_word, email, url, ip, long_num, "example.com"):
        assert raw not in w
    assert len(ns["_calls"]["history"]) == 1
    assert ns["_calls"]["history"][0]["count"] == 1
    assert ns["_QSFilterStatusState"].cache == {}


def test_filter_empty_and_unattributable_failopen_warning():
    ns = _mk_ns(lambda *a, **k: None, native_result=["000001.SZ", "000002.SZ"])
    out = ns["filter_stock_by_status"](["000001.SZ", "000002.SZ"], "ST")
    assert out == ["000001.SZ", "000002.SZ"]
    assert any("reason=empty" in w and "gap=2" in w for w in ns["_warnings"])
    assert all(int(c["count"]) == 1 for c in ns["_calls"]["history"])

    flat = pd.DataFrame({"time": [DAY1, DAY1], "close": [0.80, 0.99]})
    ns2 = _mk_ns(lambda *a, **k: flat, native_result=["000001.SZ", "000002.SZ"])
    out2 = ns2["filter_stock_by_status"](["000001.SZ", "000002.SZ"], "ST")
    assert out2 == ["000001.SZ", "000002.SZ"]
    assert any("reason=unattributable_multi" in w and "gap=2" in w for w in ns2["_warnings"])
    assert ns2["_QSFilterStatusState"].cache == {}
    assert all(int(c["count"]) != 5 for c in ns2["_calls"]["history"])


# ---------------------------------------------------------------------------
# Date boundary / cache / recovery
# ---------------------------------------------------------------------------

def test_filter_first_day_single_batch_sets_day_then_next_day_1_00_keeps():
    state = {"day": DAY1, "px": 0.80}

    def hist(*a, **k):
        return _day_df([("000001.SZ", state["px"])], state["day"])

    ns = _mk_ns(hist, native_result=["000001.SZ"])
    out = ns["filter_stock_by_status"](["000001.SZ"], "ST")
    assert out == []
    assert ns["_QSFilterStatusState"].day == DAY1
    assert ns["_QSFilterStatusState"].cache == {"000001": 0.80}
    assert len(ns["_calls"]["history"]) == 1

    state["day"] = DAY2
    state["px"] = 1.00
    out2 = ns["filter_stock_by_status"](["000001.SZ"], "ST")
    assert out2 == ["000001.SZ"]
    assert ns["_QSFilterStatusState"].day == DAY2
    assert ns["_QSFilterStatusState"].cache == {"000001": 1.00}
    assert len(ns["_calls"]["history"]) == 2
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_multi_batch_first_day_not_cleared_by_second_batch():
    codes = ["%06d.SZ" % i for i in range(1000)]

    def hist(*a, **k):
        sec = k.get("security_list")
        rows = []
        for c in sec:
            if str(c) == "000000.SZ":
                rows.append((c, pd.Timestamp(DAY1 + " 15:00:00"), 0.80))
            elif str(c) == "000500.SZ":
                rows.append((c, pd.Timestamp(DAY1 + " 15:00:00"), 1.00))
            else:
                rows.append((c, pd.Timestamp(DAY1 + " 15:00:00"), 8.65))
        return pd.DataFrame(rows, columns=["code", "time", "close"])

    ns = _mk_ns(hist, native_result=codes)
    out = ns["filter_stock_by_status"](codes, "ST")
    assert len(ns["_calls"]["history"]) == 2
    assert "000000.SZ" not in out and "000500.SZ" in out and len(out) == 999
    st = ns["_QSFilterStatusState"]
    assert st.day == DAY1
    assert st.cache["000000"] == 0.80 and st.cache["000500"] == 1.00
    assert len(st.cache) == 1000
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_filter_only_same_day_second_call_one_probe_and_rest_reuse():
    codes = ["%06d.SZ" % i for i in range(1000)]
    mode = {"px": 8.65}

    def hist(*a, **k):
        sec = k.get("security_list")
        rows = [(c, pd.Timestamp(DAY1 + " 15:00:00"), mode["px"]) for c in sec]
        return pd.DataFrame(rows, columns=["code", "time", "close"])

    ns = _mk_ns(hist, native_result=codes)
    ns["filter_stock_by_status"](codes, "ST")
    assert len(ns["_calls"]["history"]) == 2
    out2 = ns["filter_stock_by_status"](codes, "ST")
    assert out2 == codes
    # no independent probe: 1 first-shard day-boundary probe, rest hits cache
    assert len(ns["_calls"]["history"]) == 3
    assert len(ns["_calls"]["history"][2]["security_list"]) == 500
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_filter_only_cross_day_full_hit_refetches_all_shards():
    codes = ["%06d.SZ" % i for i in range(1000)]
    state = {"day": DAY1, "px": 8.65}
    day2_px = {"000000": 1.00, "000500": 0.80}

    def hist(*a, **k):
        sec = k.get("security_list")
        rows = []
        for c in sec:
            bare = str(c).split(".")[0]
            px = day2_px.get(bare, state["px"]) if state["day"] == DAY2 else state["px"]
            rows.append((c, pd.Timestamp(state["day"] + " 15:00:00"), px))
        return pd.DataFrame(rows, columns=["code", "time", "close"])

    ns = _mk_ns(hist, native_result=codes)
    ns["filter_stock_by_status"](codes, "ST")
    assert len(ns["_calls"]["history"]) == 2
    assert ns["_QSFilterStatusState"].day == DAY1
    state["day"] = DAY2
    out2 = ns["filter_stock_by_status"](codes, "ST")
    assert len(ns["_calls"]["history"]) == 4
    assert ns["_QSFilterStatusState"].day == DAY2
    assert ns["_QSFilterStatusState"].cache["000000"] == 1.00
    assert ns["_QSFilterStatusState"].cache["000500"] == 0.80
    assert "000001.SZ" in out2 and "000002.SZ" in out2
    assert "000500.SZ" not in out2  # 000500 bare 0.80 filtered on day2
    assert len(out2) == 999
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_partial_hit_cross_day_cleared_old_codes_miss_failopen_no_single():
    state = {"day": DAY2}

    def hist(*a, **k):
        return _day_df([("000003.SZ", 1.00)], state["day"])

    ns = _mk_ns(hist, native_result=["000001.SZ", "000002.SZ", "000003.SZ"])
    st = ns["_QSFilterStatusState"]
    st.cache = {"000001": 0.80, "000002": 8.65}
    st.day = DAY1
    _set_holder(ns, DAY1)  # independent same-day hint -> only missing C prefetched
    out = ns["filter_stock_by_status"](["000001.SZ", "000002.SZ", "000003.SZ"], "ST")
    assert len(ns["_calls"]["history"]) == 1
    assert ns["_calls"]["history"][0]["security_list"] == ["000003.SZ"]
    # response day changed -> old cache cleared; A/B not refetched -> local miss fail-open
    assert out == ["000001.SZ", "000002.SZ", "000003.SZ"]
    assert st.day == DAY2
    assert st.cache == {"000003": 1.00}
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_independent_same_day_zero_calls_and_partial_only_missing():
    codes = ["000001.SZ", "000002.SZ"]
    mode = {"fail": False, "calls": 0}

    def hist(*a, **k):
        mode["calls"] += 1
        sec = k.get("security_list")
        if mode["fail"]:
            raise RuntimeError("boom")
        return _day_df([(c, 0.80 if c == "000001.SZ" else 8.65) for c in sec], DAY1)

    ns = _mk_ns(hist, native_result=codes)
    _set_holder(ns, DAY1)
    ns["filter_stock_by_status"](codes, "ST")
    assert mode["calls"] == 1
    assert ns["_QSFilterStatusState"].day == DAY1
    # same-day full hit: 0 new calls
    out2 = ns["filter_stock_by_status"](codes, "ST")
    assert out2 == ["000002.SZ"] and mode["calls"] == 1
    # bar/suffix interop: cache keys are bare
    assert set(ns["_QSFilterStatusState"].cache) == {"000001", "000002"}
    # bare/suffixed interop on same-day cache: suffixed then bare request, 0 new calls
    out3 = ns["filter_stock_by_status"](["000001", "000002.SZ"], "ST")
    assert out3 == ["000002.SZ"] and mode["calls"] == 1


def test_filter_recovery_two_batches_second_retry_only_missing():
    codes = ["%06d.SZ" % i for i in range(1000)]
    state = {"round": 1}

    def hist(*a, **k):
        sec = k.get("security_list")
        if state["round"] == 1 and any(str(c) == "000500.SZ" for c in sec):
            raise RuntimeError("boom2")
        rows = []
        for c in sec:
            bare = str(c).split(".")[0]
            px = 8.65
            if bare == "000000":
                px = 0.80
            if state["round"] >= 2 and bare == "000500":
                px = 0.80
            if state["round"] == 1 and bare == "000600":
                px = 0.99
            rows.append((c, pd.Timestamp(DAY1 + " 15:00:00"), px))
        return pd.DataFrame(rows, columns=["code", "time", "close"])

    ns = _mk_ns(hist, native_result=codes)
    _set_holder(ns, DAY1)
    out1 = ns["filter_stock_by_status"](codes, "ST")
    assert len(ns["_calls"]["history"]) == 2
    assert "000000.SZ" not in out1  # healthy batch 0.80 filtered
    assert "000500.SZ" in out1 and "000600.SZ" in out1  # bad batch fail-open (0.99 kept)
    assert len(out1) == 999
    assert any("batch=2/2" in w and "reason=exception" in w and "gap=500" in w
               for w in ns["_warnings"])
    # second call same independent day: only missing 500 codes refetched
    state["round"] = 2
    out2 = ns["filter_stock_by_status"](codes, "ST")
    assert len(ns["_calls"]["history"]) == 3
    assert ns["_calls"]["history"][2]["security_list"][0] == "000500.SZ"
    assert len(ns["_calls"]["history"][2]["security_list"]) == 500
    assert "000500.SZ" not in out2  # recovered as 0.80 -> filtered
    assert "000000.SZ" not in out2
    assert len(out2) == 998
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])
    assert ns["_QSFilterStatusState"].day == DAY1


def test_filter_probe_failure_never_uses_old_price():
    state = {"calls": 0, "fail": False, "day": DAY1, "px": 0.80}

    def hist(*a, **k):
        state["calls"] += 1
        if state["fail"]:
            raise RuntimeError("probe failed")
        return _day_df([("000001.SZ", state["px"])], state["day"])

    ns = _mk_ns(hist, native_result=["000001.SZ"])
    out1 = ns["filter_stock_by_status"](["000001.SZ"], "ST")
    assert out1 == [] and ns["_QSFilterStatusState"].cache == {"000001": 0.80}
    assert ns["_QSFilterStatusState"].day == DAY1
    # day2 probe fails: old 0.80 must not be reused; fail-open keep
    state["fail"] = True
    state["day"] = DAY2
    out2 = ns["filter_stock_by_status"](["000001.SZ"], "ST")
    assert out2 == ["000001.SZ"]
    assert ns["_QSFilterStatusState"].cache == {}
    assert ns["_QSFilterStatusState"].day == ""
    assert state["calls"] == 2  # fixed 1 probe batch
    assert any("reason=exception" in w for w in ns["_warnings"])
    # next call recovers with day2 1.00
    state["fail"] = False
    state["px"] = 1.00
    out3 = ns["filter_stock_by_status"](["000001.SZ"], "ST")
    assert out3 == ["000001.SZ"]
    assert ns["_QSFilterStatusState"].day == DAY2
    assert ns["_QSFilterStatusState"].cache == {"000001": 1.00}
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_no_date_real_artifact_refreshes_each_call():
    codes = ["%06d.SZ" % i for i in range(1000)]
    state = {"px0": 0.80, "calls": 0}

    def hist(*a, **k):
        state["calls"] += 1
        sec = k.get("security_list")
        rows = []
        for c in sec:
            bare = str(c).split(".")[0]
            px = state["px0"] if bare == "000000" else 8.65
            rows.append((c, px))
        return pd.DataFrame(rows, columns=["code", "close"])

    ns = _mk_ns(hist, native_result=codes)
    out1 = ns["filter_stock_by_status"](codes, "ST")
    assert state["calls"] == 2 and ns["_QSFilterStatusState"].day == ""
    assert "000000.SZ" not in out1
    # no date + real artifact (pd/np aliases present) -> full refresh, not 0-call reuse
    state["px0"] = 1.00
    out2 = ns["filter_stock_by_status"](codes, "ST")
    assert state["calls"] == 4
    assert "000000.SZ" in out2
    assert ns["_QSFilterStatusState"].cache["000000"] == 1.00
    assert ns["_QSFilterStatusState"].day == ""
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_filter_legacy_no_wrapper_fixture_compat_reuses_cache():
    rows = [("000001.SZ", 0.80), ("000002.SZ", 8.65)]

    def hist(*a, **k):
        return pd.DataFrame(rows, columns=["code", "close"])

    ns = _mk_ns(hist, native_result=["000001.SZ", "000002.SZ"], pd_alias=False)
    out1 = ns["filter_stock_by_status"](["000001.SZ", "000002.SZ"], "ST")
    assert out1 == ["000002.SZ"]
    assert len(ns["_calls"]["history"]) == 1
    out2 = ns["filter_stock_by_status"](["000001.SZ", "000002.SZ"], "ST")
    assert out2 == ["000002.SZ"]
    assert len(ns["_calls"]["history"]) == 1  # legacy reuse: 0 new calls
    assert ns["_QSFilterStatusState"].day == ""
    assert set(ns["_QSFilterStatusState"].cache) == {"000001", "000002"}
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


# ---------------------------------------------------------------------------
# Real filter-only converted product
# ---------------------------------------------------------------------------

def test_real_filter_only_product_handle_data_nameerror_fixed(tmp_path):
    code = _real_filter_only(tmp_path, ["000001.SZ", "600000.SS"])
    tree = ast.parse(code)
    top_defs = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    assert top_defs.count("_bare_code") == 1
    assert sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Name) and n.func.id == "_qs_bare") == 0
    assert "_qs_bare" not in code

    def hist(count=None, sec=None, kw=None):
        if isinstance(sec, (list, tuple)):
            return _day_df([(c, 0.80 if str(c).startswith("000001") else 8.65) for c in sec])
        return pd.DataFrame([(str(sec), pd.Timestamp(DAY1 + " 15:00:00"), 0.80)],
                            columns=["code", "time", "close"])

    ns = _exec_real(code, ["000001.SZ", "600000.SS"], hist)
    ns["handle_data"](None, None)
    assert ns["g"].out == ["600000.SS"]
    assert ns["_QSFilterStatusState"].cache == {"000001": 0.80, "600000": 8.65}
    assert ns["_QSFilterStatusState"].day == DAY1
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])
    # boundary 0.99 filtered, 1.00 kept
    code2 = _real_filter_only(tmp_path, ["000001.SZ", "000002.SZ", "000003.SZ"])
    def hist2(count=None, sec=None, kw=None):
        vals = {"000001.SZ": 0.99, "000002.SZ": 1.00, "000003.SZ": 8.65}
        return _day_df([(c, vals[str(c)]) for c in sec])
    ns2 = _exec_real(code2, ["000001.SZ", "000002.SZ", "000003.SZ"], hist2)
    ns2["handle_data"](None, None)
    assert ns2["g"].out == ["000002.SZ", "000003.SZ"]


def test_real_filter_only_product_two_batch_partial_failure_and_recovery(tmp_path):
    codes = ["000000.SZ"] + ["%06d.SZ" % (i + 1) for i in range(1, 500)] + ["000600.SZ"]
    code = _real_filter_only(tmp_path, codes)
    state = {"round": 1}

    def hist(count=None, sec=None, kw=None):
        sec = list(sec) if isinstance(sec, (list, tuple)) else [sec]
        if state["round"] == 1 and any(str(c) == "000600.SZ" for c in sec):
            raise RuntimeError("second batch boom")
        rows = []
        for c in sec:
            cs = str(c)
            px = 8.65
            if cs == "000000.SZ":
                px = 0.80
            if cs == "000600.SZ":
                px = 0.80 if state["round"] >= 2 else 0.99
            rows.append((c, pd.Timestamp(DAY1 + " 15:00:00"), px))
        return pd.DataFrame(rows, columns=["code", "time", "close"])

    ns = _exec_real(code, codes, hist)
    ns["handle_data"](None, None)
    out1 = ns["g"].out
    assert len(out1) == 500  # 501 codes: 0.80 filtered; failed batch (000600 0.99) kept
    assert "000000.SZ" not in out1 and "000600.SZ" in out1
    assert len(ns["_calls"]["history"]) == 2
    assert any("batch=2/2" in w and "gap=1" in w and "reason=exception" in w
               for w in ns["_log"].warnings)
    # same-day second call (filter-only: first-shard probe + missing second batch)
    state["round"] = 2
    ns["handle_data"](None, None)
    out2 = ns["g"].out
    assert "000600.SZ" not in out2 and "000000.SZ" not in out2
    assert len(out2) == 499
    assert len(ns["_calls"]["history"]) == 4
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


def test_real_filter_only_product_missing_price_and_warning(tmp_path):
    code = _real_filter_only(tmp_path, ["000001.SZ"])

    def hist(count=None, sec=None, kw=None):
        return {"000001.SZ": None}

    ns = _exec_real(code, ["000001.SZ"], hist)
    ns["handle_data"](None, None)
    assert ns["g"].out == ["000001.SZ"]
    warns = ns["_log"].warnings
    assert len(warns) == 1 and "reason=missing_price" in warns[0] and "gap=1" in warns[0]
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])


# ---------------------------------------------------------------------------
# filter+order combined keeps same filter path
# ---------------------------------------------------------------------------

def test_filter_plus_order_product_uses_same_filter_helper(tmp_path):
    src = (
        "def initialize(context):\n"
        "    g.out = []\n\n"
        "def handle_data(context, data):\n"
        "    picks = filter_stock_by_status(['000001.SZ', '600000.SS'], 'ST')\n"
        "    g.out = picks\n"
        "    order_target_value('600000.SS', 10000)\n"
    )
    path = tmp_path / "filter_order_quantstudio.py"
    path.write_text(src, encoding="utf-8")
    res = convert_source(path, strategy_id="filter_order", verbose=False)
    assert res.errors == []
    code = res.converted_code
    assert "_qs_status_extract_day" in code
    assert "source_import_qmt" not in code

    def hist(count=None, sec=None, kw=None):
        if isinstance(sec, (list, tuple)):
            return _day_df([(c, 0.80 if str(c).startswith("000001") else 8.65) for c in sec])
        return pd.DataFrame([("600000.SS", pd.Timestamp(DAY1 + " 15:00:00"), 8.65)],
                            columns=["code", "time", "close"])

    extras = {
        "order_target_value": lambda *a, **k: None,
        "order": lambda *a, **k: None,
        "order_value": lambda *a, **k: None,
        "order_percent": lambda *a, **k: None,
        "order_target_percent": lambda *a, **k: None,
        "current_price": lambda *a, **k: 8.65,
        "get_positions": lambda *a, **k: {},
        "get_position": lambda *a, **k: None,
    }
    ns = _exec_real(code, ["000001.SZ", "600000.SS"], hist, extra=extras)
    ns["handle_data"](None, None)
    assert ns["g"].out == ["600000.SS"]
    assert all(int(c["count"]) != 5 for c in ns["_calls"]["history"])
