"""M2 指标下沉：稳定的指标计算入口（纯封装，不改变既有口径）。

复用 `ptrade_metrics.py` 与 `result_exporter.py` 的既有实现；字段名、顺序、
序列化形态保持不变。回测撮合、数据边界、费用、持仓、净值与生命周期行为不变。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from .ptrade_metrics import (PtradeMetricsResult, calculate_ptrade_like_metrics,
                             export_ptrade_like_metrics)
from .result_exporter import export_result

__all__ = ["PtradeMetricsResult", "compute_metrics", "metrics_to_dict",
           "export_metrics", "export_backtest_result"]


def compute_metrics(result: Any, engine: Any) -> PtradeMetricsResult:
    """与既有调用完全同源（不再复制计算逻辑）。"""
    return calculate_ptrade_like_metrics(result, engine)


def metrics_to_dict(metrics: PtradeMetricsResult) -> Dict[str, Any]:
    """固定序列化形态：``{"summary": {...}, "round_trips": [...]}``（字段顺序不变）。"""
    return {"summary": metrics.summary, "round_trips": metrics.round_trips}


def export_metrics(result: Any, engine: Any, output_dir: Path | str):
    return export_ptrade_like_metrics(result, engine, Path(output_dir))


def export_backtest_result(result: Any, engine: Any, output_dir: Path | str):
    """既有 CSV 产物导出（config/trades/daily_stats/benchmark + metrics）。"""
    return export_result(result, engine, Path(output_dir))
