# -*- coding: utf-8 -*-
"""P0_SYNTHETIC_SMOKE · Item 172 C4a reconcile CLI / extractor / adapter tests.

All fixtures here are synthetic (``P0_SYNTHETIC_SMOKE``; 仅作工程冒烟，绝不替代正式 W5
三标杆验收). Tests run the real CLI in subprocesses with -B / PYTHONDONTWRITEBYTECODE=1.
No production data, platform client, network or database is touched.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from quantstudio.strategy_compiler.validators import w5_acceptance as wa

P0_LABEL = "P0_SYNTHETIC_SMOKE"
P0_CAVEAT = "仅作工程冒烟，绝不替代正式 W5 三标杆验收"

REPO = Path(__file__).resolve().parents[2]
SUITE_PATH = REPO / "config" / "item172_test_suite.json"
CLI_PATH = REPO / "scripts" / "w5_platform_reconcile.py"
SPEC_PATH = REPO / "docs" / "item172-ptrade-qmt-recon-sdd-20261229" / "spec.md"
LIST_PATH = REPO / "docs" / "item172-ptrade-qmt-recon-sdd-20261229" / "未完成与独立登记清单.md"

DATES4 = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06"]
EQUITY4 = ["100000", "100500", "100200", "101000"]
BENCH4 = ["100", "101", "100.5", "102"]
RANK_CODES = [
    "512480.SH",
    "512100.SH",
    "510300.SH",
    "512800.SH",
    "512720.SH",
    "512010.SH",
    "512170.SH",
    "512660.SH",
    "515050.SH",
    "516160.SH",
]
RANK_SCORES = ["0.800", "0.700", "0.600", "0.950", "0.500", "0.400", "0.300", "0.200", "0.100", "0.050"]
SELECTED = RANK_CODES[:3]
SELECTED_WEIGHTS = {"512480.SH": "0.300", "512100.SH": "0.300", "510300.SH": "0.200"}
HEDGE_CODE = "511010.SH"
HEDGE_WEIGHT = "0.100"
SID = "tech_etf_mvo_rotation"

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_D = "d" * 64
HEX_E = "e" * 64
HEX_F = "f" * 64

RULES = {
    "R1_AWS_AKIA": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "R2_PRIVATE_KEY_HEADER": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "R3_SK_PK_KEY": re.compile(r"(?i)\b(?:sk|pk)[-_][A-Za-z0-9_-]{16,}\b"),
    "R4_GITHUB_TOKEN": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    "R5_SLACK_TOKEN": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "R6_GOOGLE_API_KEY": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "R7_CREDENTIAL_ASSIGN": re.compile(
        r"(?i)\b(?:api[_-]?key|token|secret|password|passwd|pwd)\s*[:=]\s*[\"']?[A-Za-z0-9_./+=@-]{8,}"
    ),
    "R8_BEARER_TOKEN": re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*"),
    "R9_DB_URL_CRED": re.compile(
        r"\b(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|amqp|mssql)://[^/\s:@]{1,64}:[^@\s]{1,128}@|//[^/\s:@]+:[^@\s]+@"
    ),
    "R10_CN_SECRET_ASSIGN": re.compile(r"(?:密码|口令|私钥)\s*[:=：]\s*[^\s，。；,;]{4,}"),
    "R11_AWS_SECRET_ASSIGN": re.compile(r"(?i)aws_secret_access_key\s*[:=]\s*[A-Za-z0-9/+=]{20,}"),
    "R12_ACCOUNT_DIGITS": re.compile(r"(?:资金账号|证券账号|account_id|accountID)\s*[:=：]?\s*\d{5,}"),
    "R13_IPV4_PORT": re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d):\d{1,5}\b"),
    "R14_EMAIL": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "R15_COOKIE_SESSION_ASSIGN": re.compile(r"(?i)\b(?:cookie|session)\b\s*[:=]\s*[\"']?[A-Za-z0-9._-]{8,}"),
}


def load_suite() -> dict:
    return json.loads(SUITE_PATH.read_text(encoding="utf-8"))


def load_cli_module():
    spec = importlib.util.spec_from_file_location("item172_w5_platform_reconcile_mod", str(CLI_PATH))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


CLI = load_cli_module()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree_hashes(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = sha256_bytes(p.read_bytes())
    return out


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def write_text_lf(path: Path, text: str, encoding: str = "utf-8") -> None:
    data = text.replace("\r\n", "\n").replace("\r", "\n")
    if data and not data.endswith("\n"):
        data += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode(encoding))


def write_csv_sig(path: Path, header: list[str], rows: list[list[str]]) -> None:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))


def raw_code_for_style(code: str, style: str) -> str:
    if style == "platform" and code.endswith(".SH"):
        return code[:-3] + ".SS"
    return code


def build_tech_etf_log(
    dates: list[str],
    style: str,
    *,
    codes: list[str] | None = None,
    scores: list[str] | None = None,
    weights: dict[str, str] | None = None,
    include_weights: bool = True,
    fallback: bool = False,
    extra_after_rank: dict[str, list[str]] | None = None,
    sid: str = SID,
    hedge: bool = True,
    date_override: str | None = None,
) -> str:
    """Build real-prefix local stderr or platform Log.txt text."""
    codes = list(codes or RANK_CODES)
    scores = list(scores or RANK_SCORES)
    weights = dict(weights or SELECTED_WEIGHTS)
    lines: list[str] = []
    for d in dates:
        log_date = date_override or d
        if style == "local":
            p1 = "10:00:00 INFO quantstudio.backtest.ptrade_api: "
            p2 = "10:00:01 INFO quantstudio.backtest.ptrade_api: "
        else:
            p1 = f"{d} 10:00:00 - INFO - "
            p2 = f"{d} 10:00:01 - INFO - "
        items = ", ".join(
            f"{raw_code_for_style(c, style)}={s}" for c, s in zip(codes, scores)
        )
        lines.append(f"{p1}[{sid}] {log_date} 评分排名: {items}")
        for extra in (extra_after_rank or {}).get(d, []):
            lines.append(f"{p2}[{sid}] {extra}")
        if fallback:
            sel_raw = ", ".join(raw_code_for_style(c, style) for c in codes[:3])
            lines.append(f"{p2}[{sid}] MVO 回退等权: [{sel_raw}]")
        if include_weights:
            for c in [x for x in codes[:3] if x in weights]:
                raw = raw_code_for_style(c, style)
                lines.append(
                    f"{p2}[{sid}] 调仓: {raw} 目标权重 {weights[c]} 市值 30000"
                )
            if hedge:
                raw_h = raw_code_for_style(HEDGE_CODE, style)
                lines.append(f"{p2}[{sid}] 调仓: {raw_h} 目标权重 {HEDGE_WEIGHT} 市值 10000")
    return "\n".join(lines) + "\n"


def default_params(suite: dict, strategy: str) -> dict:
    entry = next(s for s in suite["strategies"] if s["id"] == strategy)
    return {
        "schema_version": "item172_frozen_params_v1",
        "strategy_id": strategy,
        "window": {"start": "2026-07-01", "end": "2026-07-31"},
        "benchmark": "000300.SS",
        "initial_capital": "100000",
        "currency": "CNY",
        "adjustment": "pre",
        "fees": {
            "commission_rate": "0.00035",
            "min_commission": "5.0",
            "stamp_tax_rate": "0.0005",
            "transfer_fee_rate": "0.00001",
        },
        "slippage": "0.0",
        "match_mode": "close",
        "data_snapshot_sha256": HEX_A,
        "local_version": "local-synth-v1",
        "platform_version": "ptrade-synth-v1",
        "library": "python311-stdlib",
        "flows_adjusted": True,
        "decision_precision": 3,
        "adjustment_anchor": {
            "mode": "pre",
            "anchor_date": "2026-07-31",
            "factor_snapshot_sha256": HEX_B,
            "per_code_anchor_verified": True,
        },
        "timezone": "Asia/Shanghai",
        "calendar_sha256": HEX_C,
        "code_mapping_sha256": HEX_D,
        "data_snapshot": {
            "backup_id": "synth-backup-001",
            "wal_closed": True,
            "per_table_sha256": {"daily_bars": HEX_E, "trades": HEX_F},
        },
        "qmt_environment": copy.deepcopy(suite["qmt_environment"]),
        "strategy_source_sha256": entry["sha256"],
        "converted_artifact_sha256": "2" * 64,
        "artifact_sha256": "2" * 64,
        "top_n": 3,
        "strategy_params": {"top_n": 3},
        "metric_rules": copy.deepcopy(suite["metric_rules"]),
    }


def make_fixture(
    root: Path,
    strategy: str = "tech_etf",
    *,
    dates: list[str] | None = None,
    local_equity: list[str] | None = None,
    platform_equity: list[str] | None = None,
    platform_bench: list[str] | None = None,
    local_bench: list[str] | None = None,
    log_dates: list[str] | None = None,
    local_log_text: str | None = None,
    platform_log_text: str | None = None,
    platform_log_only: bool = False,
    params_extra: dict | None = None,
):
    dates = list(dates or DATES4)
    n = len(dates)
    local_equity = list(local_equity or (EQUITY4[:n] if n <= 4 else EQUITY4 + ["101000"] * (n - 4)))
    platform_equity = list(platform_equity or local_equity)
    local_bench = list(local_bench or (BENCH4[:n] if n <= 4 else BENCH4 + ["102"] * (n - 4)))
    platform_bench = list(platform_bench or local_bench)
    root = Path(root)
    local = root / "local"
    platform = root / "platform"
    local.mkdir(parents=True, exist_ok=True)
    platform.mkdir(parents=True, exist_ok=True)
    suite = load_suite()
    params = default_params(suite, strategy)
    if params_extra:
        params.update(params_extra)

    # local config.csv (utf-8-sig BOM on purpose per E5)
    write_csv_sig(
        local / "config.csv",
        [
            "strategy_file",
            "strategy",
            "start_time",
            "end_time",
            "init_capital",
            "commission_rate",
            "min_commission",
            "stamp_tax_rate",
            "transfer_fee_rate",
            "slippage_rate",
            "match_price_mode",
            "top_n",
        ],
        [
            [
                strategy + ".py",
                strategy,
                "2026-07-01",
                "2026-07-31",
                "100000",
                "0.00035",
                "5.0",
                "0.0005",
                "0.00001",
                "0.0",
                "close",
                "3",
            ]
        ],
    )
    write_csv_sig(
        local / "daily_stats.csv",
        ["date", "total_asset", "cash", "market_value", "benchmark", "daily_return"],
        [
            [d, eq, "10000", str(int(float(eq)) - 10000), b, "0"]
            for d, eq, b in zip(dates, local_equity, local_bench)
        ],
    )
    write_csv_sig(
        local / "trades.csv",
        ["datetime", "code", "action", "volume", "price", "commission", "tax", "pnl"],
        [
            ["2026-07-01 09:35:00", "510300.SH", "buy", "100", "4.000", "5.0", "0", "0"],
            ["2026-07-03 14:00:00", "510300.SH", "sell", "100", "4.100", "5.0", "0.41", "10.0"],
        ],
    )
    write_csv_sig(
        local / "benchmark.csv",
        ["date", "close"],
        [[d, b] for d, b in zip(dates, local_bench)],
    )
    write_text_lf(
        local / "ptrade_metrics.json",
        json.dumps(
            {"summary": {"strategy_return_pct": 999.0, "sharpe_ratio": 99.0}, "round_trips": []},
            ensure_ascii=False,
            indent=2,
        ),
    )

    if strategy == "tech_etf":
        ld = log_dates if log_dates is not None else dates
        ltext = local_log_text if local_log_text is not None else build_tech_etf_log(ld, "local")
        ptext = platform_log_text if platform_log_text is not None else build_tech_etf_log(ld, "platform")
        write_text_lf(local / "stderr.txt", ltext)
        if platform_log_only:
            # only Log.txt (with PTrade EOD lines + order lines + tech_etf lines); no CSV exports
            lines = [
                f"{d} 15:00:00 - INFO - [synth][盘后] 日期={d}，组合净值={eq}，持仓市值=50000，可用资金=50000，历史高点=101000，当前回撤=0%"
                for d, eq in zip(dates, platform_equity)
            ]
            lines.append("2026-07-01 09:35:00 - INFO - 生成订单，订单号:SYNTH0001，股票代码：510300.SH，数量：买入100股")
            lines.append("2026-07-03 14:00:00 - INFO - [synth][交易] 委托已提交，方向=卖出，代码=510300.SH，委托数量=100")
            write_text_lf(platform / "Log.txt", "\n".join(lines) + "\n" + ptext)
            params_path = root / "frozen_params.json"
            write_text_lf(params_path, json.dumps(params, ensure_ascii=False, indent=2))
            return {"root": root, "local": local, "platform": platform, "params": params_path, "suite": SUITE_PATH, "params_obj": params}
        else:
            write_text_lf(platform / "Log.txt", ptext)
    else:
        write_text_lf(local / "stderr.txt", "10:00:00 INFO quantstudio.backtest.ptrade_api: [synth] no selection list\n")

    write_csv_sig(
        platform / "daily.csv",
        ["date", "equity", "benchmark"],
        [[d, eq, b] for d, eq, b in zip(dates, platform_equity, platform_bench)],
    )
    write_csv_sig(
        platform / "trades.csv",
        ["time", "code", "side", "price", "qty", "pnl", "status"],
        [
            ["2026-07-01 09:35:00", "510300.SH", "buy", "4.000", "100", "0", "filled"],
            ["2026-07-03 14:00:00", "510300.SH", "sell", "4.100", "100", "10.0", "filled"],
        ],
    )
    write_text_lf(
        platform / "summary.json",
        json.dumps({"strategy_return_pct": 999.0, "sharpe_ratio": 99.0}, ensure_ascii=False, indent=2),
    )
    params_path = root / "frozen_params.json"
    write_text_lf(params_path, json.dumps(params, ensure_ascii=False, indent=2))
    return {"root": root, "local": local, "platform": platform, "params": params_path, "suite": SUITE_PATH, "params_obj": params}


def run_cli(suite, strategy, local, platform, params, out, platform_kind="ptrade", extra_args=None):
    cmd = [
        sys.executable,
        "-B",
        str(CLI_PATH),
        "--suite",
        str(suite),
        "--strategy",
        strategy,
        "--local",
        str(local),
        "--platform",
        str(platform),
        "--params",
        str(params),
        "--out",
        str(out),
        "--platform-kind",
        platform_kind,
    ]
    if extra_args is not None:
        cmd = [sys.executable, "-B", str(CLI_PATH)] + list(extra_args)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)


def read_verdict(out: Path) -> dict:
    return json.loads((out / "verdict.json").read_text(encoding="utf-8"))


def rewrite_params(path: Path, mutator) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    mutator(data)
    write_text_lf(path, json.dumps(data, ensure_ascii=False, indent=2))


def scan_credentials(paths: list[Path]) -> dict[str, int]:
    counts = {k: 0 for k in RULES}
    for p in paths:
        text = p.read_bytes().decode("utf-8", "replace")
        for k, rx in RULES.items():
            counts[k] += len(rx.findall(text))
    return counts


# ---------------------------------------------------------------- config / K-3


def test_suite_config_contract_and_k3_metric_rules_match_baseline():
    """P0_SYNTHETIC_SMOKE: suite config frozen fields + K-3 metric rules align baseline ptrade_metrics.py."""
    raw = SUITE_PATH.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    suite = json.loads(raw.decode("utf-8"))
    assert suite["schema_version"] == "item172_test_suite_v1"
    assert suite["baseline_commit"] == "a2d2d7376a1a36a7e4a12f78c77629024899cc3b"
    assert suite["window"] == {"start": "2026-07-01", "end": "2026-07-31"}
    assert suite["capital"] == "100000"
    assert suite["benchmark"] == "000300.SS"
    assert suite["qmt_numeric_tolerance"] is None
    assert suite["exit_codes"] == {"PASS": 0, "FAIL": 1, "UNKNOWN": 2, "INPUT_ERROR": 3}
    expected_strategies = {
        "canslim": (
            "quantstudio/backtest/strategies/CANSLIM突破成长选股策略.py",
            21181,
            "53262acd2db3d47e3b37e9036c5b1a32e47f9dc347c6a9d674923f2df11891bf",
        ),
        "weekly_smallcap": (
            "quantstudio/backtest/strategies/周频小市值成长动量（三层止损）.py",
            22089,
            "3e3bbdedc1a9bf6c0d239f52a5a61ede7529ce06fd696b05be990ea4ebe00b08",
        ),
        "tech_etf": (
            "quantstudio/backtest/strategies/tech_etf_mvo_rotation_quantstudio.py",
            15889,
            "df481d055b18ac7aa8fef24fe9342fe2a83e57312cfef3114ccc9c0e9c8e0053",
        ),
    }
    by_id = {s["id"]: s for s in suite["strategies"]}
    for sid, (src, nbytes, sha) in expected_strategies.items():
        assert by_id[sid]["source_path"] == src
        assert by_id[sid]["bytes"] == nbytes
        assert by_id[sid]["sha256"] == sha
        blob = subprocess.check_output(["git", "-C", str(REPO), "show", f"HEAD:{src}"])
        assert sha256_bytes(blob) == sha
        assert len(blob) == nbytes
    # K-3 expected rules (independent dict) and code constants
    expected_rules = {
        "id": "qs_w5_metric_rules_v1",
        "annual_trading_days": 250,
        "risk_free_rate": "0.03",
        "std_ddof": 0,
        "volatility_divisor": "calendar_business_day_span",
        "win_rate_pairing": "per_sell_trade",
        "recompute_both_ends": True,
        "reuse_self_reported_metrics": False,
    }
    assert suite["metric_rules"] == expected_rules
    assert wa.METRIC_RULES == expected_rules
    baseline_text = (REPO / "quantstudio" / "backtest" / "ptrade_metrics.py").read_text(encoding="utf-8")
    assert "TRADING_DAYS_PER_YEAR = 250" in baseline_text
    assert "RISK_FREE_RATE = 0.03" in baseline_text
    assert "centered = full_strategy_returns - full_strategy_returns.mean()" in baseline_text
    assert "volatility = float(np.sqrt((TRADING_DAYS_PER_YEAR / business_days) * np.sum(centered ** 2)))" in baseline_text
    assert "len(pd.bdate_range(merged['date'].iloc[0], merged['date'].iloc[-1]))" in baseline_text
    assert "win_rate = float(len(winning_trades) / len(sells)) if len(sells) else 0.0" in baseline_text
    assert "trades_df[trades_df['action'].astype(str).str.lower() == 'sell']" in baseline_text
    # K-1 suite fields
    required = suite["required_frozen_fields"]
    for field in list(wa.REQUIRED_FROZEN_FIELDS) + ["strategy_source_sha256", "converted_artifact_sha256", "artifact_sha256", "top_n"]:
        assert field in required
    qenv = suite["qmt_environment"]
    assert qenv["version"] == "2.1.36.0"
    assert qenv["python"] == "3.6.8"
    assert qenv["numpy"] == "1.19.1"
    assert qenv["pandas"] == "0.22.0"
    assert qenv["pytz"] == "UNAVAILABLE"
    assert qenv["timer_in_backtest"] == "NOT_TRIGGERED"
    assert qenv["full_market_snapshot"] == "NOT_PROVIDED"
    assert qenv["file_io"] == "FORBIDDEN"
    assert qenv["encoding"] == "gbk"
    joined = " | ".join(qenv["unknowns"])
    for token in ("np.linalg.inv", "ewm", "rolling", "ContextInfo", "run_daily", "面板", "导出格式", "get_market_data_ex", "末根", "passorder", "T+1", "复权锚"):
        assert token in joined
    assert suite["w5_thresholds"] == {
        "selection_symmetric_diff": 0,
        "selection_order_errors": 0,
        "weight_exact_at_decision_precision": True,
        "curve_max_abs_pp": "0.01",
        "curve_rms_pp": "0.005",
        "metric_pct_abs_pp": "0.01",
        "sharpe_abs": "0.01",
        "trades_diff": 0,
    }
    assert suite["report_contract"] == {
        "t1_html_sections": 7,
        "t2_quality_sections": 7,
        "encoding": "utf-8",
        "line_endings": "lf",
        "bom": False,
    }
    # no credential pattern hits in suite config
    hits = scan_credentials([SUITE_PATH])
    assert sum(hits.values()) == 0


# ---------------------------------------------------------------- K-2 extractor unit


def test_k2_extract_tech_etf_real_two_prefixes_order_and_shared_function():
    """P0_SYNTHETIC_SMOKE K-2: real local/platform prefixes, original order preserved, wrong sid rejected."""
    local_text = build_tech_etf_log(DATES4, "local")
    platform_text = build_tech_etf_log(DATES4, "platform")
    assert " INFO quantstudio.backtest.ptrade_api: [" in local_text
    assert re.search(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} - INFO - \[", platform_text, re.M)
    le = CLI.extract_tech_etf_log(local_text, top_n=3, dates=DATES4)
    pe = CLI.extract_tech_etf_log(platform_text, top_n=3, dates=DATES4)
    assert le["status"] == "OK" and pe["status"] == "OK"
    for e in (le, pe):
        for d in DATES4:
            entry = e["by_date"][d]
            # first 3 in original order, even though item 4 score 0.950 is higher
            assert entry["selected"] == SELECTED
            assert entry["weights"]["512480.SH"] == "0.300"
            assert entry["weights"]["510300.SH"] == "0.200"
            assert entry["ranking"][3]["score"] == "0.950"
    # bare [sid] compatibility accepted
    bare = "\n".join(
        f"[{SID}] {DATES4[0]} 评分排名: " + ", ".join(f"{c}={s}" for c, s in zip(RANK_CODES, RANK_SCORES))
    ) + "\n"
    be = CLI.extract_tech_etf_log(bare, top_n=3, dates=DATES4)
    assert be["status"] == "OK"
    # wrong sid is not accepted and is flagged
    wrong = local_text.replace(f"[{SID}]", "[other_strategy]", 1)
    we = CLI.extract_tech_etf_log(wrong, top_n=3, dates=DATES4)
    assert we["status"] == "UNKNOWN"
    assert "LOG_SID_MISMATCH" in we["reasons"]
    assert DATES4[0] not in we["by_date"]


@pytest.mark.parametrize(
    "mutator,expected",
    [
        (lambda t: t.replace("512480.SH=0.800", "512480.XX=0.800", 1), ("INVALID_CODE", "LOG_PARSE_UNKNOWN")),
        (lambda t: t.replace("512480.SH=0.800", "512480.SH=0.80", 1), ("SCORE_PRECISION_INVALID",)),
        (lambda t: t.replace("目标权重 0.300", "目标权重 0.3000", 1), ("LOG_PARSE_UNKNOWN",)),
    ],
)
def test_k2_extract_malformed_target_lines_unknown(mutator, expected):
    """P0_SYNTHETIC_SMOKE K-2: invalid code / non-3-decimal score / non-3-decimal weight -> UNKNOWN."""
    text = build_tech_etf_log(DATES4, "local")
    mutated = mutator(text)
    assert mutated != text
    e = CLI.extract_tech_etf_log(mutated, top_n=3, dates=DATES4)
    assert e["status"] == "UNKNOWN"
    assert any(r in e["reasons"] for r in expected)


def test_k2_extract_out_of_window_date_unknown_and_top_n_invalid():
    """P0_SYNTHETIC_SMOKE K-2: out-of-window log date and invalid top_n -> UNKNOWN."""
    text = build_tech_etf_log([DATES4[0]], "local")
    e = CLI.extract_tech_etf_log(text, top_n=3, dates=["2026-07-02"])
    assert e["status"] == "UNKNOWN"
    assert "LOG_DATE_OUT_OF_WINDOW" in e["reasons"]
    e2 = CLI.extract_tech_etf_log(text, top_n=0, dates=DATES4)
    assert e2["status"] == "UNKNOWN"
    assert "TOP_N_INVALID" in e2["reasons"]
    # ranking fewer than top_n -> incomplete
    short = build_tech_etf_log(DATES4, "local", codes=RANK_CODES[:2], scores=RANK_SCORES[:2], weights={"512480.SH": "0.300", "512100.SH": "0.300"})
    e3 = CLI.extract_tech_etf_log(short, top_n=3, dates=DATES4)
    assert e3["status"] == "UNKNOWN"
    assert "RANKING_INCOMPLETE" in e3["reasons"]


def test_k2_extract_mvo_fallback_two_branches_and_failure_markers():
    """P0_SYNTHETIC_SMOKE K-2: MVO fallback without/with weights; 委托失败/清仓委托失败 conservative block."""
    no_weights = build_tech_etf_log(DATES4, "local", include_weights=False, fallback=True)
    e1 = CLI.extract_tech_etf_log(no_weights, top_n=3, dates=DATES4)
    assert e1["status"] == "UNKNOWN"
    assert "WEIGHT_EVIDENCE_INCOMPLETE" in e1["reasons"]
    with_weights = build_tech_etf_log(DATES4, "local", include_weights=True, fallback=True)
    e2 = CLI.extract_tech_etf_log(with_weights, top_n=3, dates=DATES4)
    assert e2["status"] == "OK"
    assert e2["by_date"][DATES4[0]]["markers"]["mvo_fallback"] is True
    for marker in ("委托失败: 512480.SH -> 1000", "清仓委托失败: 510300.SH"):
        text = build_tech_etf_log(DATES4, "local", extra_after_rank={DATES4[0]: [marker]})
        e = CLI.extract_tech_etf_log(text, top_n=3, dates=DATES4)
        assert e["status"] == "UNKNOWN"
        assert "WEIGHT_EVIDENCE_INCOMPLETE" in e["reasons"]


def test_k2_extract_duplicate_rank_and_weight_lines_unknown():
    """P0_SYNTHETIC_SMOKE K-2: duplicate rank line / duplicate weight line -> UNKNOWN."""
    text = build_tech_etf_log(DATES4, "local")
    lines = text.splitlines()
    rank_line = next(l for l in lines if "评分排名:" in l)
    dup_rank = text + rank_line + "\n"
    e1 = CLI.extract_tech_etf_log(dup_rank, top_n=3, dates=DATES4)
    assert e1["status"] == "UNKNOWN"
    assert "DUPLICATE_RANK_LINE" in e1["reasons"]
    weight_line = next(l for l in lines if "调仓: 512480.SH" in l)
    dup_weight = text + weight_line + "\n"
    e2 = CLI.extract_tech_etf_log(dup_weight, top_n=3, dates=DATES4)
    assert e2["status"] == "UNKNOWN"
    assert "DUPLICATE_WEIGHT_LINE" in e2["reasons"]


def test_extract_selection_evidence_structural_unknown():
    """P0_SYNTHETIC_SMOKE G8-22 unit: CANSLIM/weekly -> NO_SELECTION_EVIDENCE_STRUCTURAL."""
    for sid in ("canslim", "weekly_smallcap"):
        ev = CLI.extract_selection_evidence(sid)
        assert ev["status"] == "UNKNOWN"
        assert ev["reason"] == "NO_SELECTION_EVIDENCE_STRUCTURAL"
        assert ev["evidence"] == "missing"


# ---------------------------------------------------------------- G8-20 / G8-26


def test_g8_20_tech_etf_real_prefix_positive_pass_and_g8_26_output_contract(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-20 + G8-26: real-prefix double-end logs -> PASS/0, output/readonly/credential contract."""
    fx = make_fixture(tmp_path / "f")
    before = {
        "local": tree_hashes(fx["local"]),
        "platform": tree_hashes(fx["platform"]),
        "params": sha256_bytes(fx["params"].read_bytes()),
    }
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 0, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "PASS"
    assert v["exit_code"] == 0
    assert v["formal_w5"] is True
    assert v["dimensions"]["logic"]["status"] == "WITHIN"
    assert v["dimensions"]["logic"]["max_symmetric_difference"] == 0
    assert v["dimensions"]["logic"]["order_error_dates"] == []
    assert v["dimensions"]["logic"]["weight_diff_dates"] == []
    assert v["dimensions"]["curve"]["status"] == "WITHIN"
    assert v["dimensions"]["metrics"]["status"] == "WITHIN"
    # K-3 self-reported values are display-only; recomputed formal metrics are not 999
    assert v["diagnostic"]["self_reported_local"]["strategy_return_pct"] == 999.0
    assert v["metrics"]["recomputed_local"]["total_return_pp"] != "999"
    assert v["directions"] == "platform-local"
    assert v["thresholds_version"] == "SPEC-W5-TOL-001/v2.0"
    # output files and 7 sections
    assert (out / "verdict.json").is_file()
    assert (out / "quality_report.md").is_file()
    for name in ("selection_diff.csv", "curve_diff.csv", "metric_diff.csv", "trades_match.csv"):
        assert (out / "diffs" / name).is_file()
    assert (out / "MANIFEST-SHA256.txt").is_file()
    report = (out / "quality_report.md").read_text(encoding="utf-8")
    for heading in ("## ① 判定横幅", "## ② 冻结口径核对表", "## ③ 三维正式结果", "## ④ 逐笔成交/信号对账摘要", "## ⑤ 持仓与收益误差", "## ⑥ 首处分叉与归因建议", "## ⑦ 证据索引"):
        assert heading in report
    assert "PASS" in report
    # MANIFEST recompute
    manifest_lines = (out / "MANIFEST-SHA256.txt").read_text(encoding="utf-8").splitlines()
    listed = set()
    for line in manifest_lines:
        digest, rel = line.split("  ", 1)
        target = out / rel
        assert target.is_file()
        assert sha256_bytes(target.read_bytes()) == digest
        listed.add(rel)
    actual = {
        p2.relative_to(out).as_posix()
        for p2 in out.rglob("*")
        if p2.is_file() and p2.name != "MANIFEST-SHA256.txt"
    }
    assert listed == actual
    # encoding LF/no BOM
    for p2 in out.rglob("*"):
        if p2.is_file():
            raw = p2.read_bytes()
            assert not raw.startswith(b"\xef\xbb\xbf")
            assert b"\r" not in raw
            assert raw.endswith(b"\n")
    # readonly inputs
    after = {
        "local": tree_hashes(fx["local"]),
        "platform": tree_hashes(fx["platform"]),
        "params": sha256_bytes(fx["params"].read_bytes()),
    }
    assert before == after
    # credential scan over output (excluding manifest? include all then manifest too)
    hits = scan_credentials([p2 for p2 in out.rglob("*") if p2.is_file()])
    assert sum(hits.values()) == 0
    # MVO fallback disclosure positive branch
    fx2 = make_fixture(
        tmp_path / "f2",
        local_log_text=build_tech_etf_log(DATES4, "local", fallback=True),
        platform_log_text=build_tech_etf_log(DATES4, "platform", fallback=True),
    )
    out2 = tmp_path / "out2"
    p2 = run_cli(fx2["suite"], "tech_etf", fx2["local"], fx2["platform"], fx2["params"], out2)
    assert p2.returncode == 0, p2.stderr
    v2 = read_verdict(out2)
    assert v2["verdict"] == "PASS"
    assert v2["diagnostic"]["extraction_mvo_fallback_dates"] == DATES4


def test_k3_recompute_ignores_self_reported_metrics(tmp_path):
    """P0_SYNTHETIC_SMOKE K-3: self-reported equal values do not override recomputed metric FAIL."""
    # platform last equity 102000 vs local 101000 -> total return diff ~0.99pp > 0.01
    platform_eq = ["100000", "100500", "100200", "102000"]
    fx = make_fixture(tmp_path / "f", platform_equity=platform_eq)
    # both self-reported summaries equal (bogus)
    write_text_lf(
        fx["local"] / "ptrade_metrics.json",
        json.dumps({"summary": {"strategy_return_pct": 1.0, "sharpe_ratio": 1.0}}, ensure_ascii=False),
    )
    write_text_lf(
        fx["platform"] / "summary.json",
        json.dumps({"strategy_return_pct": 1.0, "sharpe_ratio": 1.0}, ensure_ascii=False),
    )
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 1, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "FAIL"
    assert v["metrics"]["self_reported_local"]["strategy_return_pct"] == 1.0
    assert v["metrics"]["self_reported_platform"]["strategy_return_pct"] == 1.0
    assert v["dimensions"]["metrics"]["per_key"]["total_return_pp"]["status"] == "EXCEEDS"
    assert v["dimensions"]["curve"]["status"] == "EXCEEDS"


# ---------------------------------------------------------------- G8-21 CLI negatives


def test_g8_21_order_swapped_fail_exit1(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: platform swaps two selected codes order -> FAIL/1."""
    codes = list(RANK_CODES)
    codes[0], codes[1] = codes[1], codes[0]
    fx = make_fixture(
        tmp_path / "f",
        platform_log_text=build_tech_etf_log(DATES4, "platform", codes=codes),
    )
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 1, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "FAIL"
    assert v["dimensions"]["logic"]["status"] == "EXCEEDS"
    assert DATES4[0] in v["dimensions"]["logic"]["order_error_dates"]
    assert v["dimensions"]["logic"]["weight_diff_dates"] == []


def test_g8_21_weight_third_digit_diff_fail_exit1(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: weight differs at third decimal by 0.001 -> FAIL/1."""
    ptext = build_tech_etf_log(DATES4, "platform").replace("目标权重 0.300", "目标权重 0.301", 1)
    fx = make_fixture(tmp_path / "f", platform_log_text=ptext)
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 1, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "FAIL"
    assert v["dimensions"]["logic"]["status"] == "EXCEEDS"
    assert v["dimensions"]["logic"]["weight_diff_dates"] == [DATES4[0]]


def test_g8_21_missing_weight_line_unknown_exit2(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: selected code missing weight line -> UNKNOWN/2 WEIGHT_EVIDENCE_INCOMPLETE."""
    lines = build_tech_etf_log(DATES4, "platform").splitlines()
    idx = next(i for i, l in enumerate(lines) if "调仓:" in l and "512480.SS" in l)
    lines.pop(idx)
    ptext = "\n".join(lines) + "\n"
    fx = make_fixture(tmp_path / "f", platform_log_text=ptext)
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert "WEIGHT_EVIDENCE_INCOMPLETE" in v["blocking_reasons"]


def test_g8_21_order_failure_and_clear_failure_unknown_exit2(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: 委托失败 / 清仓委托失败 marker on a day -> UNKNOWN/2."""
    for marker in ("委托失败: 512480.SH -> 1000", "清仓委托失败: 510300.SH"):
        ptext = build_tech_etf_log(DATES4, "platform", extra_after_rank={DATES4[1]: [marker]})
        fx = make_fixture(tmp_path / f"f_{marker[:4]}", platform_log_text=ptext)
        out = tmp_path / f"out_{marker[:4]}"
        p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
        assert p.returncode == 2, p.stderr
        v = read_verdict(out)
        assert v["verdict"] == "UNKNOWN"
        assert "WEIGHT_EVIDENCE_INCOMPLETE" in v["blocking_reasons"]


def test_g8_21_duplicate_lines_unknown_exit2(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: duplicate rank/weight lines -> UNKNOWN/2."""
    base = build_tech_etf_log(DATES4, "platform")
    lines = base.splitlines()
    dup_rank = base + next(l for l in lines if "评分排名:" in l) + "\n"
    fx = make_fixture(tmp_path / "f1", platform_log_text=dup_rank)
    p1 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], tmp_path / "o1")
    assert p1.returncode == 2
    assert "DUPLICATE_RANK_LINE" in read_verdict(tmp_path / "o1")["blocking_reasons"]
    dup_weight = base + next(l for l in lines if "调仓: 512480.SS" in l) + "\n"
    fx2 = make_fixture(tmp_path / "f2", platform_log_text=dup_weight)
    p2 = run_cli(fx2["suite"], "tech_etf", fx2["local"], fx2["platform"], fx2["params"], tmp_path / "o2")
    assert p2.returncode == 2
    assert "DUPLICATE_WEIGHT_LINE" in read_verdict(tmp_path / "o2")["blocking_reasons"]


def test_g8_21_rebalance_day_missing_one_side_unknown_exit2(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: one side missing a rebalance day -> UNKNOWN/2."""
    full = build_tech_etf_log(DATES4, "platform")
    filtered = "\n".join(l for l in full.splitlines() if DATES4[1] not in l) + "\n"
    fx = make_fixture(tmp_path / "f", platform_log_text=filtered)
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert "REBALANCE_DAY_MISSING_ONE_SIDE" in v["blocking_reasons"]


def test_g8_21_trades_without_selection_log_unknown_exit2(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: trades on a day both ends lack rank lines -> UNKNOWN/2."""
    ld = [DATES4[0], DATES4[1]]  # trade occurs on DATES4[2] with no log lines
    fx = make_fixture(tmp_path / "f", log_dates=ld)
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert "TRADES_WITHOUT_SELECTION_LOG" in v["blocking_reasons"]


def test_g8_21_log_encodings_and_corrupted_bytes(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-21: UTF-16LE BOM / UTF-8-SIG / UTF-8 parse; corrupted bytes -> UNKNOWN no crash."""
    base_text = build_tech_etf_log(DATES4, "local")
    for enc in ("utf-16", "utf-8-sig", "utf-8"):
        root = tmp_path / f"f_{enc}"
        fx = make_fixture(root)
        write_text_lf(fx["local"] / "stderr.txt", base_text, encoding=enc)
        out = tmp_path / f"out_{enc}"
        p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
        assert p.returncode == 0, (enc, p.stderr)
        assert read_verdict(out)["verdict"] == "PASS"
    # corrupted target line bytes (invalid utf-8) -> replacement char -> fail-closed UNKNOWN
    root = tmp_path / "f_corrupt"
    fx = make_fixture(root)
    corrupt = base_text.encode("utf-8").replace("512480.SH=0.800".encode("utf-8"), b"512480.\xff\xfe=0.800", 1)
    write_bytes(fx["local"] / "stderr.txt", corrupt)
    out = tmp_path / "out_corrupt"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert any(r in v["blocking_reasons"] for r in ("INVALID_CODE", "LOG_PARSE_UNKNOWN"))


def test_k2_top_n_binding_precheck(tmp_path):
    """P0_SYNTHETIC_SMOKE K-2: top_n missing/invalid/mismatch with suite or local config -> UNKNOWN/2."""
    # missing top_n
    fx = make_fixture(tmp_path / "f1")
    rewrite_params(fx["params"], lambda p: (p.pop("top_n", None), p.pop("strategy_params", None)))
    p1 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], tmp_path / "o1")
    assert p1.returncode == 2
    assert "TOP_N_MISSING" in read_verdict(tmp_path / "o1")["blocking_reasons"]
    # non-int top_n
    fx2 = make_fixture(tmp_path / "f2")
    rewrite_params(fx2["params"], lambda p: p.update(top_n="3"))
    p2 = run_cli(fx2["suite"], "tech_etf", fx2["local"], fx2["platform"], fx2["params"], tmp_path / "o2")
    assert p2.returncode == 2
    assert "TOP_N_INVALID" in read_verdict(tmp_path / "o2")["blocking_reasons"]
    # mismatch with suite default 3
    fx3 = make_fixture(tmp_path / "f3")
    rewrite_params(fx3["params"], lambda p: (p.update(top_n=5), p["strategy_params"].update(top_n=5)))
    p3 = run_cli(fx3["suite"], "tech_etf", fx3["local"], fx3["platform"], fx3["params"], tmp_path / "o3")
    assert p3.returncode == 2
    assert "TOP_N_MISMATCH" in read_verdict(tmp_path / "o3")["blocking_reasons"]
    # local config.csv top_n column mismatch
    fx4 = make_fixture(tmp_path / "f4")
    cfg_path = fx4["local"] / "config.csv"
    cfg_text = cfg_path.read_bytes().decode("utf-8-sig").replace(",3\n", ",4\n")
    cfg_path.write_bytes(cfg_text.encode("utf-8-sig"))
    p4 = run_cli(fx4["suite"], "tech_etf", fx4["local"], fx4["platform"], fx4["params"], tmp_path / "o4")
    assert p4.returncode == 2
    assert "TOP_N_MISMATCH" in read_verdict(tmp_path / "o4")["blocking_reasons"]


# ---------------------------------------------------------------- G8-22


@pytest.mark.parametrize("strategy", ["canslim", "weekly_smallcap"])
def test_g8_22_structural_missing_selection_unknown_no_pass_string(tmp_path, strategy):
    """P0_SYNTHETIC_SMOKE G8-22: CANSLIM/weekly -> UNKNOWN/2, structural banner, no PASS string."""
    fx = make_fixture(tmp_path / f"f_{strategy}", strategy=strategy)
    out = tmp_path / f"out_{strategy}"
    p = run_cli(fx["suite"], strategy, fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert v["exit_code"] == 2
    assert v["formal_w5"] is False
    assert "NO_SELECTION_EVIDENCE_STRUCTURAL" in v["blocking_reasons"]
    report = (out / "quality_report.md").read_text(encoding="utf-8")
    assert "逻辑维度结构性缺证，正式判定 UNKNOWN；诊断单仅供定位" in report
    # diagnostics still produced
    assert v["diagnostic"]["recomputed_local"]
    assert v["diagnostic"]["curve_end_diff"] is not None
    # no formal pass claim / no PASS substring anywhere in output
    for p2 in out.rglob("*"):
        if p2.is_file():
            text = p2.read_bytes().decode("utf-8")
            assert "正式 W5 通过" not in text
            assert "PASS" not in text


# ---------------------------------------------------------------- G8-23


@pytest.mark.parametrize(
    "target,kind",
    [
        ("daily_missing_col", "daily"),
        ("daily_unknown_col", "daily"),
        ("daily_duplicate_col", "daily"),
        ("daily_alias_conflict", "daily"),
        ("trades_unknown_direction", "trades"),
        ("trades_nonfinite_price", "trades"),
        ("trades_noninteger_qty", "trades"),
        ("trades_missing_qty", "trades"),
    ],
)
def test_g8_23_platform_csv_alias_fail_closed(tmp_path, target, kind):
    """P0_SYNTHETIC_SMOKE G8-23: bad platform CSV schema/value -> whole table UNKNOWN/2."""
    fx = make_fixture(tmp_path / "f")
    daily_h = ["date", "equity", "benchmark"]
    daily_rows = [[d, eq, b] for d, eq, b in zip(DATES4, EQUITY4, BENCH4)]
    trades_h = ["time", "code", "side", "price", "qty", "pnl", "status"]
    trades_rows = [
        ["2026-07-01 09:35:00", "510300.SH", "buy", "4.000", "100", "0", "filled"],
        ["2026-07-03 14:00:00", "510300.SH", "sell", "4.100", "100", "10.0", "filled"],
    ]
    if target == "daily_missing_col":
        daily_h = ["date", "benchmark"]
        daily_rows = [[r[0], r[2]] for r in daily_rows]
    elif target == "daily_unknown_col":
        daily_h = ["date", "equity", "benchmark", "mystery_col"]
        daily_rows = [r + ["x"] for r in daily_rows]
    elif target == "daily_duplicate_col":
        daily_h = ["date", "equity", "benchmark", "equity"]
        daily_rows = [r + [r[1]] for r in daily_rows]
    elif target == "daily_alias_conflict":
        daily_h = ["date", "equity", "total_asset", "benchmark"]
        daily_rows = [[r[0], r[1], r[1], r[2]] for r in daily_rows]
    elif target == "trades_unknown_direction":
        trades_rows[0][2] = "hold"
    elif target == "trades_nonfinite_price":
        trades_rows[0][3] = "NaN"
    elif target == "trades_noninteger_qty":
        trades_rows[0][4] = "10.5"
    elif target == "trades_missing_qty":
        trades_h = ["time", "code", "side", "price", "pnl", "status"]
        trades_rows = [[r[0], r[1], r[2], r[3], r[5], r[6]] for r in trades_rows]
    if kind == "daily":
        write_csv_sig(fx["platform"] / "daily.csv", daily_h, daily_rows)
    else:
        write_csv_sig(fx["platform"] / "trades.csv", trades_h, trades_rows)
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert "PLATFORM_SCHEMA_UNKNOWN" in v["blocking_reasons"]
    assert (out / "verdict.json").is_file()


def test_g8_23_log_only_fill_price_missing_and_eod_semantics(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-23: Log.txt lacks per-trade fill price/time -> UNKNOWN/2; eod nav semantics required."""
    # without platform_eod_nav_semantics -> EOD semantics unknown
    fx = make_fixture(tmp_path / "f1", platform_log_only=True)
    out1 = tmp_path / "o1"
    p1 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out1)
    assert p1.returncode == 2, p1.stderr
    v1 = read_verdict(out1)
    assert "PLATFORM_EOD_NAV_SEMANTICS_UNKNOWN" in v1["blocking_reasons"]
    assert v1["verdict"] == "UNKNOWN"
    # with explicit total_equity declaration -> daily parsed, but fill price/time still UNKNOWN -> UNKNOWN/2
    fx2 = make_fixture(tmp_path / "f2", platform_log_only=True)
    rewrite_params(fx2["params"], lambda p: p.update(platform_eod_nav_semantics="total_equity"))
    out2 = tmp_path / "o2"
    p2 = run_cli(fx2["suite"], "tech_etf", fx2["local"], fx2["platform"], fx2["params"], out2)
    assert p2.returncode == 2, p2.stderr
    v2 = read_verdict(out2)
    assert v2["verdict"] == "UNKNOWN"
    assert "PLATFORM_FILL_PRICE_MISSING" in v2["blocking_reasons"]
    assert v2["diagnostic"]["platform_fill_price"] == "UNKNOWN"
    assert v2["diagnostic"]["platform_fill_time"] == "UNKNOWN"
    assert v2["formal_w5"] is False
    trades_csv = (out2 / "diffs" / "trades_match.csv").read_text(encoding="utf-8")
    assert "PLATFORM_FILL_PRICE_MISSING" in trades_csv


# ---------------------------------------------------------------- G8-24


@pytest.mark.parametrize(
    "mutator,expected",
    [
        (lambda p: p["window"].update(end="2026-08-15"), "FROZEN_SUITE_MISMATCH:window"),
        (lambda p: p["fees"].update(commission_rate="0.0005"), "FROZEN_SUITE_MISMATCH:fees.commission_rate"),
        (lambda p: p.update(slippage="0.1"), "FROZEN_SUITE_MISMATCH:slippage"),
        (lambda p: p.update(benchmark="000001.SZ"), "FROZEN_SUITE_MISMATCH:benchmark"),
        (lambda p: p.update(artifact_sha256="9" * 64), "ARTIFACT_HASH_MISMATCH:artifact_sha256"),
        (lambda p: p.update(strategy_source_sha256="8" * 64), "ARTIFACT_HASH_MISMATCH:strategy_source_sha256"),
        (lambda p: p.update(metric_rules={"id": "other_rules"}), "FROZEN_SUITE_MISMATCH:metric_rules"),
        (lambda p: p.pop("adjustment_anchor"), "FROZEN_PARAM_MISSING:adjustment_anchor"),
        (lambda p: p["adjustment_anchor"].update(per_code_anchor_verified=False), "FROZEN_PARAM_MISMATCH:adjustment_anchor.per_code_anchor_verified"),
        (lambda p: p["data_snapshot"].update(wal_closed=False), "FROZEN_PARAM_MISMATCH:data_snapshot.wal_closed"),
        (lambda p: p["qmt_environment"].update(version="2.1.35.0"), "FROZEN_SUITE_MISMATCH:qmt_environment.version"),
    ],
)
def test_g8_24_params_suite_hash_mismatch_unknown_exit2(tmp_path, mutator, expected):
    """P0_SYNTHETIC_SMOKE G8-24: frozen/suite mismatch or hash mismatch -> UNKNOWN/2 with report."""
    fx = make_fixture(tmp_path / "f")
    rewrite_params(fx["params"], mutator)
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert expected in v["blocking_reasons"]
    assert v["exit_code"] == 2


def test_g8_24_local_config_mismatch_unknown_exit2(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-24: local config.csv value mismatch params/suite -> UNKNOWN/2."""
    fx = make_fixture(tmp_path / "f")
    cfg = (fx["local"] / "config.csv").read_bytes().decode("utf-8-sig")
    cfg = cfg.replace(",0.0005,", ",0.0009,")
    (fx["local"] / "config.csv").write_bytes(cfg.encode("utf-8-sig"))
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert "LOCAL_CONFIG_MISMATCH:stamp_tax_rate" in v["blocking_reasons"]


# ---------------------------------------------------------------- G8-25


def test_g8_25_input_environment_errors_exit3_no_partial(tmp_path):
    """P0_SYNTHETIC_SMOKE G8-25: missing args/files, bad JSON/CSV, out non-empty/inside input -> 3 no partial."""
    fx = make_fixture(tmp_path / "f")
    # 1) missing required arg --out
    p1 = run_cli(None, None, None, None, None, None, extra_args=["--suite", str(fx["suite"]), "--strategy", "tech_etf"])
    assert p1.returncode == 3
    # 2) params missing
    out2 = tmp_path / "out2"
    p2 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], tmp_path / "nope.json", out2)
    assert p2.returncode == 3
    assert not out2.exists()
    # 3) params invalid JSON
    bad_params = tmp_path / "bad_params.json"
    write_text_lf(bad_params, "{not-json")
    out3 = tmp_path / "out3"
    p3 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], bad_params, out3)
    assert p3.returncode == 3
    assert not out3.exists()
    # 4) local CSV invalid encoding
    fx4 = make_fixture(tmp_path / "f4")
    write_bytes(fx4["local"] / "daily_stats.csv", b"\xff\xfe\x00\x00bad")
    out4 = tmp_path / "out4"
    p4 = run_cli(fx4["suite"], "tech_etf", fx4["local"], fx4["platform"], fx4["params"], out4)
    assert p4.returncode == 3
    assert not out4.exists()
    # 5) out exists non-empty
    out5 = tmp_path / "out5"
    out5.mkdir()
    sentinel = out5 / "keep.txt"
    sentinel.write_text("keep\n", encoding="utf-8")
    p5 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out5)
    assert p5.returncode == 3
    assert sorted(p.name for p in out5.iterdir()) == ["keep.txt"]
    # 6) out inside local input dir
    out6 = fx["local"] / "nested_out"
    p6 = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out6)
    assert p6.returncode == 3
    assert not out6.exists()
    # 7) platform dir missing
    out7 = tmp_path / "out7"
    p7 = run_cli(fx["suite"], "tech_etf", fx["local"], tmp_path / "no_platform", fx["params"], out7)
    assert p7.returncode == 3
    assert not out7.exists()
    # 8) missing local required file
    fx8 = make_fixture(tmp_path / "f8")
    (fx8["local"] / "trades.csv").unlink()
    out8 = tmp_path / "out8"
    p8 = run_cli(fx8["suite"], "tech_etf", fx8["local"], fx8["platform"], fx8["params"], out8)
    assert p8.returncode == 3
    assert not out8.exists()


# ---------------------------------------------------------------- E5 / BOM


def test_e5_local_csv_bom_tolerated(tmp_path):
    """P0_SYNTHETIC_SMOKE E5: all four local CSVs written utf-8-sig with BOM parse successfully."""
    fx = make_fixture(tmp_path / "f")
    for name in ("config.csv", "trades.csv", "daily_stats.csv", "benchmark.csv"):
        raw = (fx["local"] / name).read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out)
    assert p.returncode == 0, p.stderr
    assert read_verdict(out)["verdict"] == "PASS"


# ---------------------------------------------------------------- QMT


def test_qmt_diagnostic_only_no_numeric_pass(tmp_path):
    """P0_SYNTHETIC_SMOKE QMT: diagnostic only, formal_numeric_acceptance=false, exit 2, never PASS."""
    fx = make_fixture(tmp_path / "f")
    out = tmp_path / "out"
    p = run_cli(fx["suite"], "tech_etf", fx["local"], fx["platform"], fx["params"], out, platform_kind="qmt")
    assert p.returncode == 2, p.stderr
    v = read_verdict(out)
    assert v["verdict"] == "UNKNOWN"
    assert v["verdict"] != "PASS"
    assert v["formal_w5"] is False
    assert v["formal_numeric_acceptance"] is False
    assert v["diagnostic"]["qmt_numeric_tolerance"] is None
    assert v["sub_verdict"] == "DIAGNOSTIC_ONLY"
    assert "QMT_DIAGNOSTIC_ONLY" in v["blocking_reasons"]
    report = (out / "quality_report.md").read_text(encoding="utf-8")
    assert "formal_numeric_acceptance=false" in report


# ---------------------------------------------------------------- docs closure (E1/E4)


def test_c4_0_docs_e1_e4_and_e5974_records():
    """P0_SYNTHETIC_SMOKE docs check: E1 PATCH rationale, E4 QMT facts, CONDITIONAL PASS + e5974 recorded."""
    spec = SPEC_PATH.read_text(encoding="utf-8")
    lst = LIST_PATH.read_text(encoding="utf-8")
    sha = "ffea6cb26515a37bce86846d40e7d36b83dbdfe5e81b556236414a1f39e0b9c3"
    assert "定级说明" in spec and "归为 PATCH" in spec and "而非 MINOR" in spec
    assert "CONDITIONAL PASS" in spec and sha in spec
    assert "e5974" in spec
    assert "yangyizhu8/item172-c4-test-align" in spec
    assert "CONDITIONAL PASS" in lst and sha in lst and "e5974" in lst
    u23_line = next(l for l in lst.splitlines() if l.startswith("| `U-CONV-23`"))
    for token in ("msg_0d7c47b9abe0", "2.1.36.0", "3.6.8", "1.19.1", "0.22.0", "pytz", "UNKNOWN", "REGISTERED-WAIT-COLLAB/T2"):
        assert token in u23_line
    for forbidden in ("树外候选，未落位", "待独审与二合一批准"):
        assert forbidden not in spec
        assert forbidden not in lst
