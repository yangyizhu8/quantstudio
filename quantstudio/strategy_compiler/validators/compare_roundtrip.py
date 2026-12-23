# -*- coding: utf-8 -*-
"""compare_roundtrip：G2 逐位断言——原策略 vs 转换产物同窗口回测，逐位相等。

铁规（T5 审核预警）：
1. 容差 0：np.array_equal / pd.testing.assert_frame_equal 逐位相等，"差异很小"一律不过；
2. 差异处理：只能显式降级 approximation + known_limitations，禁止调容差蒙混；
3. 排除清单：FQ WARN_KEEP/外部数据源策略不进断言，但必须显式标注"未做 1:1 断言及原因"。

用法：
    python -m quantstudio.strategy_compiler.validators.compare_roundtrip \
        <strategy.py> <converted.py> --start 2026-01-01 --end 2026-04-29
"""
from __future__ import annotations

import os
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

# [SDD-SYNC: v1.4 SPEC-W5-GAP-M1-01]
# 与 G2 的逐位断言分开。输入为同批冻结交易日及双端记录，缺证不补零。


def _number(value):
    if isinstance(value, (bool, float)):
        raise ValueError("需提供未舍入十进制值")
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("非有限值")
    return number


def _text(value):
    with localcontext() as ctx:
        ctx.prec = 50
        if isinstance(value, Fraction):
            value = Decimal(value.numerator) / value.denominator
        return format(value, "f")


def _daily(side, dates):
    rows = side["daily"]
    if [r["date"] for r in rows] != dates:
        raise ValueError("日历缺漏、重复或乱序")
    return rows


def _nav(side, dates):
    base = Fraction(_number(side["initial"]))
    if base <= 0 or side.get("flows_adjusted") is not True:
        raise ValueError("期初权益或出入金口径未确认")
    return [Fraction(_number(r["equity"])) / base for r in _daily(side, dates)]


def _drawdown(nav):
    peak, worst = 1, 0
    for value in nav:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst * 100


def _selection(left, right, dates):
    changed, order, weights = [], [], []
    maximum = 0
    for day, a, b in zip(dates, _daily(left, dates), _daily(right, dates)):
        x, y = a["decisions"], b["decisions"]
        if not x or not isinstance(x, list) or not isinstance(y, list) or len(x) != len(y):
            raise ValueError("决策序号缺失")
        for u, v in zip(x, y):
            for records in (u, v):
                if not isinstance(records, list):
                    raise ValueError("选股记录格式错误")
                for code, weight in records:
                    if not isinstance(code, str) or not code.strip():
                        raise ValueError("缺少证券代码")
                    _number(weight)
                if len(dict(records)) != len(records):
                    raise ValueError("选股代码重复")
            first, second = dict(u), dict(v)
            diff = len(first.keys() ^ second.keys())
            maximum = max(maximum, diff)
            if not diff and list(first) != list(second):
                order.append(day)
            if any(first[k] != second[k] for k in first.keys() & second.keys()):
                weights.append(day)
            if diff or day in order or day in weights:
                changed.append(day)
    return dict(status="EXCEEDS" if changed else "WITHIN",
                max_symmetric_difference=maximum, different_dates=sorted(set(changed)),
                first_date=changed[0] if changed else None, order_dates=sorted(set(order)),
                weight_dates=sorted(set(weights)))


def _metric(delta, limit=Fraction(1, 100)):
    return dict(delta=_text(delta), status="WITHIN" if abs(delta) <= limit else "EXCEEDS")


def diagnose_w5(case: dict) -> dict:
    """W5 逐样本 T1 诊断。数值传十进制字符串，方向统一为平台减本地。

    dates 是冻结交易日，daily 每日一条，decisions 按决策序号列出有序
    [代码, 权重] 列表。仅在两端指标定义、配对及样本有效性已核实时传入
    相同的 metric_rules 标识。无有效样本或零方差时相应指标必须留空。
    """
    unknown = {"status": "UNKNOWN"}
    metrics = {k: unknown.copy() for k in (
        "total_return_pp", "max_drawdown_pp", "excess_return_pp", "annual_return_pp",
        "annual_volatility_pp", "win_rate_pp", "sharpe", "trades")}
    result = dict(status="UNKNOWN", diagnostic_only=True, rule="SPEC-W5-GAP-M1-01/v1.4/T1",
                  direction="platform-local", validity=unknown.copy(), logic=unknown.copy(),
                  selection=unknown.copy(), curve=unknown.copy(), metrics=metrics)
    invalid = (KeyError, TypeError, ValueError, ArithmeticError, AttributeError)
    left, right = case.get("local"), case.get("platform")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return result
    try:
        a, b = (_number(s["display_pct"]) for s in (left, right))
        if a.as_tuple().exponent == b.as_tuple().exponent == -2:
            delta = b - a
            result["display"] = dict(delta_pp=_text(delta), interval_pp=[
                _text(delta - Decimal(".01")), _text(delta + Decimal(".01"))])
    except invalid:
        pass
    if left.get("metric_rules") and left["metric_rules"] == right.get("metric_rules"):
        for key in list(metrics)[2:]:
            if key == "excess_return_pp" and (
                    not left.get("benchmark") or left["benchmark"] != right.get("benchmark")):
                continue
            try:
                a, b = (_number(s["metrics"][key]) for s in (left, right))
                if key == "sharpe" and any(
                        _number(s["metrics"].get("annual_volatility_pp")) <= 0
                        for s in (left, right)):
                    continue
                if key == "win_rate_pp" and any(
                        _number(s["metrics"]["closed_pairs"]) <= 0 for s in (left, right)):
                    continue
                if key == "trades" and any(v < 0 or v != int(v) for v in (a, b)):
                    continue
                metrics[key] = _metric(Fraction(b) - Fraction(a),
                                       0 if key == "trades" else Fraction(1, 100))
            except invalid:
                continue
    try:
        dates = case["dates"]
        if not dates or dates != sorted(set(dates)) or any(
                date.fromisoformat(d).isoformat() != d for d in dates):
            raise ValueError("需冻结的有序交易日")
    except invalid:
        return result
    traces = [side.get("logic_trace") for side in (left, right)]
    if all(isinstance(seq, list) and len(seq) == len(dates)
           and all(isinstance(item, str) and item.strip() for item in seq) for seq in traces):
        changed = [d for d, x, y in zip(dates, *traces) if x != y]
        result["logic"] = dict(status="EXCEEDS" if changed else "WITHIN",
                               different_dates=changed, first_date=changed[0] if changed else None)
    try:
        result["selection"] = _selection(left, right, dates)
    except invalid:
        pass
    try:
        a, b = (_nav(side, dates) for side in (left, right))
    except invalid:
        return result
    if all(side.get("input_binding_verified") is True for side in (left, right)):
        result["validity"] = {"status": "DECLARED", "verified_by_tool": False}
    # 分数保留 Decimal 输入的精确比值。先比较均方与阈值平方，仅展示时开方。
    diffs = [(y - x) * 100 for x, y in zip(a, b)]
    peak = max(map(abs, diffs))
    mean_square = sum(d * d for d in diffs) / len(diffs)
    within = peak <= Fraction(1, 100) and mean_square <= Fraction(1, 200) ** 2
    with localcontext() as ctx:
        ctx.prec = 50
        rms = Decimal(_text(mean_square)).sqrt()
    result["curve"] = dict(status="WITHIN" if within else "EXCEEDS",
                           max_abs_pp=_text(peak), rms_pp=_text(rms), last_pp=_text(diffs[-1]),
                           daily_pp=dict(zip(dates, map(_text, diffs))),
                           excess_dates=[d for d, x in zip(dates, diffs) if abs(x) > Fraction(1, 100)])
    metrics["total_return_pp"] = _metric(diffs[-1])
    metrics["max_drawdown_pp"] = _metric(_drawdown(b) - _drawdown(a))
    return result


_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_START = "2026-01-01"
_DEFAULT_END = "2026-04-29"  # B0 标准对照区间


def _run_engine(strategy_path: Path, start: str, end: str,
                profile: str = "daily-bar-v1") -> tuple[int, str, Optional[Path]]:
    """跑引擎，返回 (exit_code, summary, output_dir)。"""
    cmd = [sys.executable, "-m", "quantstudio.backtest.run_ptrade_strategy",
           str(strategy_path), start, end, "--profile", profile]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    # T5 修复：固定哈希种子保证跨进程确定性——本地引擎的 dict/set 迭代顺序受
    # PYTHONHASHSEED 影响，随机种子下浮点加法顺序变化产生 ULP 级差异（max ~4e-11，
    # 实测 72/117 天）；PYTHONHASHSEED=0 下两次运行逐位一致（0 差异）。
    env["PYTHONHASHSEED"] = "0"
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env,
                              timeout=1800)
    except subprocess.TimeoutExpired:
        return 124, f"timeout: {' '.join(cmd)}", None
    out_dir = None
    m = re.search(r"结果导出:\s*(.+)", proc.stdout or "")
    if m:
        out_dir = Path(m.group(1).strip())
    tail = (proc.stdout or "")[-300:]
    return proc.returncode, tail, out_dir


def _load_csvs(out_dir: Path) -> dict[str, Optional[pd.DataFrame]]:
    result: dict[str, Optional[pd.DataFrame]] = {}
    for name in ("daily_stats.csv", "trades.csv", "benchmark.csv"):
        p = out_dir / name
        if p.exists():
            try:
                result[name] = pd.read_csv(p, dtype=str).fillna("")
            except Exception:
                result[name] = None
        else:
            result[name] = None
    return result


def compare_roundtrip(
    strategy_path: str | Path,
    converted_path: str | Path,
    *,
    start: str = _DEFAULT_START,
    end: str = _DEFAULT_END,
    profile: str = "daily-bar-v1",
    excluded: bool = False,
    exclusion_reason: str = "",
) -> dict[str, Any]:
    """G2 逐位断言：原策略 vs 转换产物（容差 0）。

    Returns:
        {
          "status": "PASS" | "FAIL" | "EXCLUDED" | "ENGINE_ERROR",
          "nav_equal": bool | None, "trades_equal": bool | None,
          "nav_diffs": int, "trades_diffs": int,
          "summary": str, "exclusion_reason": str,
        }
    """
    result: dict[str, Any] = {
        "strategy": Path(strategy_path).name,
        "converted": Path(converted_path).name,
        "window": f"{start}~{end}",
        "profile": profile,
    }
    # 排除清单（铁规 3）：显式标注，不静默跳过
    if excluded:
        result.update(status="EXCLUDED", nav_equal=None, trades_equal=None,
                      nav_diffs=0, trades_diffs=0, exclusion_reason=exclusion_reason,
                      summary=f"未做 1:1 断言（排除）：{exclusion_reason}")
        return result

    ec1, tail1, out1 = _run_engine(Path(strategy_path), start, end, profile)
    if ec1 != 0 or out1 is None:
        result.update(status="ENGINE_ERROR", nav_equal=None, trades_equal=None,
                      nav_diffs=0, trades_diffs=0,
                      summary=f"原策略引擎未跑通 (exit={ec1}): {tail1[-200:]}")
        return result
    ec2, tail2, out2 = _run_engine(Path(converted_path), start, end, profile)
    if ec2 != 0 or out2 is None:
        result.update(status="ENGINE_ERROR", nav_equal=None, trades_equal=None,
                      nav_diffs=0, trades_diffs=0,
                      summary=f"转换产物引擎未跑通 (exit={ec2}): {tail2[-200:]}")
        return result

    c1, c2 = _load_csvs(out1), _load_csvs(out2)
    diffs: list[str] = []

    # 每日净值逐位断言（容差 0）
    nav_equal: Optional[bool] = None
    nav_diffs = 0
    if c1.get("daily_stats.csv") is not None and c2.get("daily_stats.csv") is not None:
        try:
            pd.testing.assert_frame_equal(c1["daily_stats.csv"], c2["daily_stats.csv"],
                                          check_dtype=True, check_exact=True)
            nav_equal = True
        except AssertionError as e:
            nav_equal = False
            nav_diffs = int(re.search(r"mismatch.*?(\d+)", str(e), re.S).group(1)) \
                if re.search(r"mismatch.*?(\d+)", str(e), re.S) else -1
            diffs.append(f"daily_stats 不一致: {str(e)[:300]}")
    else:
        diffs.append("daily_stats.csv 缺失（引擎未导出净值）")

    # 成交序列逐位断言（容差 0）
    trades_equal: Optional[bool] = None
    trades_diffs = 0
    if c1.get("trades.csv") is not None and c2.get("trades.csv") is not None:
        try:
            pd.testing.assert_frame_equal(c1["trades.csv"], c2["trades.csv"],
                                          check_dtype=True, check_exact=True)
            trades_equal = True
        except AssertionError as e:
            trades_equal = False
            trades_diffs = int(re.search(r"mismatch.*?(\d+)", str(e), re.S).group(1)) \
                if re.search(r"mismatch.*?(\d+)", str(e), re.S) else -1
            diffs.append(f"trades 不一致: {str(e)[:300]}")
    else:
        diffs.append("trades.csv 缺失（引擎未导出成交）")

    ok = nav_equal is True and trades_equal is True
    result.update(
        status="PASS" if ok else "FAIL",
        nav_equal=nav_equal, trades_equal=trades_equal,
        nav_diffs=nav_diffs, trades_diffs=trades_diffs,
        summary="逐位相等（容差 0）" if ok else ("; ".join(diffs) if diffs else "未知差异"),
    )
    return result


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="G2 round-trip 逐位断言")
    parser.add_argument("strategy", help="原策略 .py")
    parser.add_argument("converted", help="转换产物 .py")
    parser.add_argument("--start", default=_DEFAULT_START)
    parser.add_argument("--end", default=_DEFAULT_END)
    parser.add_argument("--profile", default="daily-bar-v1")
    args = parser.parse_args(argv)
    r = compare_roundtrip(args.strategy, args.converted,
                          start=args.start, end=args.end, profile=args.profile)
    def _safe(s: Any) -> str:
        return str(s).encode("utf-8", "replace").decode("utf-8", "replace")
    print(f"status={r['status']}")
    print(f"  nav_equal={r['nav_equal']} trades_equal={r['trades_equal']}")
    print(f"  summary={_safe(r['summary'])}")
    return 0 if r["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
