"""质量检查 1–9（Web 侧，语义对齐 GUI `quality_tab.py`，D14=2A 语义级）。

输入 `run(sql) -> list[tuple]`（只读执行器）；输出逐项 `{id, name, result, detail, count}`。
与 GUI 的差异仅限：不做样本行展开（GUI 用 `_sample`），结果/计数语义保持一致。
"""
from __future__ import annotations

import time

OHLC_TABLES = ["stock_daily", "index_daily", "etf_daily"]
UNIT_TABLES = ["stock_daily", "etf_daily"]
UNIT_RATIO_LO, UNIT_RATIO_HI = 0.5, 2.0
EXPECTED_EMPTY = {"tick"}

NAMES = {
    "1": "表行数统计", "2": "OHLC 价格逻辑", "3": "价格非正数",
    "4": "单位校验（amount/vol）", "5": "负值检查（vol/amount）",
    "6": "主键重复", "7": "涨跌幅合理性（分板块）",
    "8": "未来函数（time>现在）", "9": "isST 缺失",
}


def _scalar(run, sql: str):
    rows = run(sql)
    return int(rows[0][0]) if rows else 0


def _list_tables(run) -> list[str]:
    rows = run("SELECT table_name FROM information_schema.tables "
               "WHERE table_schema='main' ORDER BY table_name")
    return [r[0] for r in rows]


def check_rowcount(run) -> tuple[str, str, int]:
    lines, unexpected = [], []
    for t in _list_tables(run):
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM {t}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"  {t}: 跳过 ({type(exc).__name__})")
            continue
        if cnt == 0 and t not in EXPECTED_EMPTY:
            unexpected.append(t)
            status = "⚠ 空表(非预期)"
        elif cnt == 0:
            status = "○ 空(预期)"
        else:
            status = "✅"
        lines.append(f"  {t}: {cnt} 行 {status}")
    result = "✅ 通过" if not unexpected else f"⚠ {len(unexpected)} 张非预期空表"
    return result, "\n".join(lines), len(unexpected)


def check_ohlc(run) -> tuple[str, str, int]:
    total, lines = 0, []
    where = ("high < open OR high < low OR high < close "
             "OR low > open OR low > high OR low > close")
    for t in OHLC_TABLES:
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM {t} WHERE {where}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"  {t}: 跳过 ({type(exc).__name__})")
            continue
        total += cnt
        lines.append(f"  {t}: {cnt} 行违反")
    result = "✅ 通过" if total == 0 else f"❌ {total} 条违反"
    return result, "\n".join(lines), total


def check_price_positive(run) -> tuple[str, str, int]:
    total, lines = 0, []
    where = "open <= 0 OR high <= 0 OR low <= 0 OR close <= 0"
    for t in OHLC_TABLES:
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM {t} WHERE {where}")
        except Exception:  # noqa: BLE001
            continue
        total += cnt
        lines.append(f"  {t}: {cnt} 行价格<=0")
    result = "✅ 通过" if total == 0 else f"❌ {total} 条价格非正"
    return result, "\n".join(lines), total


def check_unit(run) -> tuple[str, str, int]:
    total, lines = 0, []
    cond = (f"volume > 0 AND close > 0 AND (amount/(close*volume) < {UNIT_RATIO_LO} "
            f"OR amount/(close*volume) > {UNIT_RATIO_HI})")
    for t in UNIT_TABLES:
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM {t} WHERE {cond}")
        except Exception:  # noqa: BLE001
            continue
        total += cnt
        lines.append(f"  {t}: {cnt} 行单位异常 (ratio∉[{UNIT_RATIO_LO},{UNIT_RATIO_HI}])")
    result = "✅ 通过" if total == 0 else f"⚠ {total} 条异常"
    return result, "\n".join(lines), total


def check_negative(run) -> tuple[str, str, int]:
    total, lines = 0, []
    for t in ["stock_daily", "etf_daily", "index_daily"]:
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM {t} WHERE volume < 0 OR amount < 0")
        except Exception:  # noqa: BLE001
            continue
        total += cnt
        if cnt > 0:
            lines.append(f"  {t}: {cnt} 行负值")
    result = "✅ 通过" if total == 0 else f"❌ {total} 条负值"
    return result, "\n".join(lines) if lines else "✅ 通过\n  无负值", total


def check_pk_duplicate(run) -> tuple[str, str, int]:
    total, lines = 0, []
    for t in ["stock_daily", "index_daily", "etf_daily"]:
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM (SELECT code, time FROM {t} "
                               f"GROUP BY code, time HAVING COUNT(*) > 1)")
        except Exception:  # noqa: BLE001
            continue
        total += cnt
        lines.append(f"  {t}: {cnt} 组重复(code,time)")
    result = "✅ 通过" if total == 0 else f"❌ {total} 组主键重复"
    return result, "\n".join(lines), total


def check_pctchg(run) -> tuple[str, str, int]:
    lines = []
    n_calc = _scalar(run, "SELECT COUNT(*) FROM stock_daily WHERE preClose > 0 AND "
                          "ABS(pctChg - (close/preClose-1)*100) > 1.0")
    lines.append(f"  (a) pctChg 与 close/preClose 偏差>1%: {n_calc} 行（入库计算/复权问题）")
    n_ext = _scalar(run, "SELECT COUNT(*) FROM stock_daily WHERE ABS(pctChg) > 50")
    lines.append(f"  (b) |pctChg|>50% 极端值: {n_ext} 行（需确认是否新股/数据源问题）")
    total = n_calc + n_ext
    result = "✅ 通过" if total == 0 else f"⚠ {total} 条需确认"
    return result, "\n".join(lines), total


def check_future_time(run) -> tuple[str, str, int]:
    now_ms = int(time.time() * 1000)
    total, lines = 0, []
    for t in ["stock_daily", "index_daily", "etf_daily"]:
        try:
            cnt = _scalar(run, f"SELECT COUNT(*) FROM {t} WHERE time > {now_ms}")
        except Exception:  # noqa: BLE001
            continue
        total += cnt
        if cnt > 0:
            lines.append(f"  {t}: {cnt} 行 time>现在")
    result = "✅ 通过" if total == 0 else f"❌ {total} 条未来数据"
    return result, "\n".join(lines) if lines else "✅ 通过\n  无未来数据", total


def check_isst_null(run) -> tuple[str, str, int]:
    try:
        cnt = _scalar(run, "SELECT COUNT(*) FROM stock_daily WHERE isST IS NULL")
    except Exception as exc:  # noqa: BLE001
        return "○ 跳过", f"stock_daily 无 isST 列或查询失败: {type(exc).__name__}", 0
    status = "✅" if cnt == 0 else f"⚠ {cnt} NULL"
    return (f"✅ 通过" if cnt == 0 else f"⚠ {cnt} 条 isST 缺失"), \
        f"  stock_daily isST IS NULL: {cnt} 行 {status}", cnt


CHECKS = {
    "1": check_rowcount, "2": check_ohlc, "3": check_price_positive,
    "4": check_unit, "5": check_negative, "6": check_pk_duplicate,
    "7": check_pctchg, "8": check_future_time, "9": check_isst_null,
}

DEFAULT_CHECK_IDS = list("123456789")


def run_checks(run, ids: list[str] | None = None) -> list[dict]:
    out = []
    for cid in (ids or DEFAULT_CHECK_IDS):
        cid = str(cid).strip()
        fn = CHECKS.get(cid)
        if fn is None:
            out.append({"id": cid, "name": "未知检查", "result": "○ 跳过",
                        "detail": "未实现的检查编号", "count": 0})
            continue
        try:
            result, detail, count = fn(run)
        except Exception as exc:  # noqa: BLE001 - 单项失败不拖垮整组
            result, detail, count = "❌ 异常", f"{type(exc).__name__}: {exc}", 0
        out.append({"id": cid, "name": NAMES.get(cid, cid), "result": result,
                    "detail": detail, "count": count})
    return out
