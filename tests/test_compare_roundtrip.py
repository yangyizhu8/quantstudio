# -*- coding: utf-8 -*-
"""compare_roundtrip 单元测试（T5）。

真实逐位断言需要引擎 + DB 独占访问（qfq_orchestrator 运行期间不可执行），
本文件覆盖不依赖引擎的分支：EXCLUDED（铁规 3 显式标注）、参数与返回结构契约。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from quantstudio.strategy_compiler.validators.compare_roundtrip import (  # noqa: E402
    compare_roundtrip,
)


class TestCompareRoundtripContract:
    def test_excluded_marks_explicitly(self, tmp_path):
        """铁规 3：排除清单必须显式标注原因，不静默跳过。"""
        src = tmp_path / "s.py"
        conv = tmp_path / "s_ptrade.py"
        src.write_text("x = 1\n", encoding="utf-8")
        conv.write_text("x = 1\n", encoding="utf-8")
        r = compare_roundtrip(
            src, conv, start="2026-01-01", end="2026-04-29",
            excluded=True, exclusion_reason="FQ WARN_KEEP: fq='dypost' 保留原值",
        )
        assert r["status"] == "EXCLUDED"
        assert r["nav_equal"] is None and r["trades_equal"] is None
        assert "FQ WARN_KEEP" in r["summary"]  # 原因必须出现在报告中

    def test_missing_source_file_engine_error(self, tmp_path):
        """原策略文件不存在 → ENGINE_ERROR（不崩溃）。"""
        conv = tmp_path / "s_ptrade.py"
        conv.write_text("x = 1\n", encoding="utf-8")
        r = compare_roundtrip(tmp_path / "not_exists.py", conv)
        assert r["status"] in ("ENGINE_ERROR", "FAIL")

    def test_result_schema(self, tmp_path):
        """返回结构契约：status 枚举 + nav/trades 字段齐备。"""
        src = tmp_path / "s.py"
        conv = tmp_path / "s_ptrade.py"
        src.write_text("x = 1\n", encoding="utf-8")
        conv.write_text("x = 1\n", encoding="utf-8")
        r = compare_roundtrip(
            src, conv, excluded=True, exclusion_reason="test")
        assert r["status"] in ("PASS", "FAIL", "EXCLUDED", "ENGINE_ERROR")
        for key in ("nav_equal", "trades_equal", "nav_diffs", "trades_diffs",
                    "summary", "window", "profile"):
            assert key in r


# [SDD-SYNC: v1.4 SPEC-W5-GAP-M1-01]
def _w5_case(offsets):
    from decimal import Decimal
    days = [f"2026-07-{i:02d}" for i in range(1, len(offsets) + 1)]
    def side(deltas):
        return {
            "initial": "100", "flows_adjusted": True, "benchmark": "000300.SH",
            "metric_rules": "frozen-v1", "metrics": {"sharpe": "1.0", "trades": 2, "annual_volatility_pp": "2"},
            "daily": [{"date": d, "equity": str(Decimal("100") + Decimal(v)),
                       "decisions": [[["000001.SZ", "0.50"], ["600000.SH", "0.50"]]]}
                      for d, v in zip(days, deltas)],
        }
    return {"dates": days, "local": side(["0"] * len(days)), "platform": side(offsets)}


@pytest.mark.parametrize("offsets,expected,excess", [
    (["0"], "WITHIN", []),
    ([".01", "0", "0", "0"], "WITHIN", []),
    (["-.005"] * 3, "WITHIN", []),
    ([".0100000001"] + ["0"] * 5, "EXCEEDS", ["2026-07-01"]),
    ([".0050000001", "-.0050000001"], "EXCEEDS", []),
])
def test_w5_curve(offsets, expected, excess):
    from quantstudio.strategy_compiler.validators.compare_roundtrip import diagnose_w5
    from decimal import Decimal
    result = diagnose_w5(_w5_case(offsets))
    assert result["curve"]["status"] == expected
    assert result["curve"]["excess_dates"] == excess
    assert Decimal(result["curve"]["last_pp"]) == Decimal(offsets[-1])
    assert result["diagnostic_only"] is True and result["status"] == "UNKNOWN"


@pytest.mark.parametrize("fault", ["missing", "duplicate", "flow", "nan", "zero", "both_missing"])
def test_w5_invalid(fault):
    from quantstudio.strategy_compiler.validators.compare_roundtrip import diagnose_w5
    case = _w5_case(["0", "0"])
    p = case["platform"]
    if fault in ("missing", "both_missing"):
        p["daily"].pop()
        if fault == "both_missing":
            case["local"]["daily"].pop()
    elif fault == "duplicate":
        p["daily"][1]["date"] = p["daily"][0]["date"]
    elif fault == "flow":
        p["flows_adjusted"] = False
    elif fault == "nan":
        p["daily"][0]["equity"] = "NaN"
    else:
        p["initial"] = 0
    assert diagnose_w5(case)["curve"]["status"] == "UNKNOWN"


def test_w5_selection_and_metrics():
    from quantstudio.strategy_compiler.validators.compare_roundtrip import diagnose_w5
    case = _w5_case(["-1", "0", "-2"])
    p = case["platform"]
    p["daily"][0]["decisions"][0][0][0] = "000002.SZ"
    p["daily"][1]["decisions"][0].reverse()
    p["daily"][2]["decisions"][0][0][1] = "0.49"
    p["metrics"].update(trades=3, sharpe="1.01")
    result = diagnose_w5(case)
    assert result["selection"]["max_symmetric_difference"] == 2
    assert result["selection"]["different_dates"] == case["dates"]
    assert result["selection"]["first_date"] == case["dates"][0]
    assert result["metrics"]["max_drawdown_pp"]["delta"] == "2"
    assert result["metrics"]["trades"]["status"] == "EXCEEDS"
    assert result["metrics"]["sharpe"]["status"] == "WITHIN"
    p["benchmark"] = "000905.SH"
    assert diagnose_w5(case)["metrics"]["excess_return_pp"]["status"] == "UNKNOWN"


def test_w5_display_only(tmp_path, capsys):
    import json
    from scripts.align_diff_report import w5_report
    case = {"local": {"display_pct": "-7.78"}, "platform": {"display_pct": "-10.90"}}
    path = tmp_path / "input.json"
    path.write_text(json.dumps(case), encoding="utf8")
    w5_report(path)
    result = json.loads(capsys.readouterr().out)
    assert result["display"] == {"delta_pp": "-3.12", "interval_pp": ["-3.13", "-3.11"]}
    assert result["curve"]["status"] == result["status"] == "UNKNOWN"
    assert len(result["input_sha256"]) == 64


def test_w5_evidence_boundaries():
    from quantstudio.strategy_compiler.validators.compare_roundtrip import diagnose_w5
    case = _w5_case(["0", "0"])
    for side in (case["local"], case["platform"]):
        side["metrics"].update(excess_return_pp="1", win_rate_pp="50", trades=0,
                               annual_volatility_pp="0")
        side["daily"][0]["decisions"] = []
        side["logic_trace"] = ["a", "b"]
    case["platform"]["benchmark"] = "other"
    case["platform"]["logic_trace"][1] = "c"
    report = diagnose_w5(case)
    assert report["logic"]["status"] == "EXCEEDS"
    assert report["validity"]["status"] == "UNKNOWN"
    assert report["selection"]["status"] == "UNKNOWN"
    for name in ("sharpe", "win_rate_pp", "excess_return_pp"):
        assert report["metrics"][name]["status"] == "UNKNOWN"
