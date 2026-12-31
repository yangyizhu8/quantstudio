# -*- coding: utf-8 -*-
"""Item 172 C4b / T1 offline acceptance orchestrator + 7-section HTML report tests.

All synthetic data carries the mandatory ``P0_SYNTHETIC_SMOKE`` labels and never
claims a formal W5 result. Tests run fully offline; temporary files live under
pytest's tmp_path (outside the repository); no production DB/platform/network is
touched and no repo file is written.
"""
from __future__ import annotations

import ast
import copy
import csv
import hashlib
import importlib.util
import io
import json
import os
import re
import socket
import subprocess
import sys
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SUITE_PATH = REPO / "config" / "item172_test_suite.json"
ACC_PATH = REPO / "scripts" / "item172_conversion_acceptance.py"
REPORT_PATH = REPO / "scripts" / "item172_acceptance_report.py"
W5_CLI_PATH = REPO / "scripts" / "w5_platform_reconcile.py"
SPEC_DOC = REPO / "docs" / "item172-ptrade-qmt-recon-sdd-20261229" / "spec.md"
LIST_DOC = REPO / "docs" / "item172-ptrade-qmt-recon-sdd-20261229" / "未完成与独立登记清单.md"
PYTHON = sys.executable
P0_LABEL = "P0_SYNTHETIC_SMOKE"
P0_CAVEAT = "仅作工程冒烟，绝不替代正式 W5 三标杆验收"
DISALLOWED = ("正式 W5 通过", "阶段 1A 收敛")
AUDIT_SHA = "ec81755a44eebc7733e03298171195ba3571155b5973b22e8e6c5044a18bdabb"
WRITESET_9 = [
    "scripts/item172_conversion_acceptance.py",
    "scripts/item172_acceptance_report.py",
    "tests/item172_c2_p0/test_item172_t1_acceptance.py",
    "tests/test_qmt_instrument_snapshot.py",
    "tests/item172_c2_p0/test_three_end_parity_and_drift_meta.py",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md",
    "quantstudio/strategy_compiler/validators/w5_acceptance.py",
    "scripts/w5_platform_reconcile.py",
]
# C3-FOLLOWUP（Item 172 e6294）：本批合法写集（4 M + 2 ??）；test_t1_c4b_25 允许干净树或仅此集合
C3_FOLLOWUP_WRITESET = [
    "quantstudio/strategy_compiler/source_import.py",
    "quantstudio/strategy_compiler/py35_syntax.py",
    "tests/item172_c2_p0/test_item172_c3_followup_py35_downgrade.py",
    "tests/item172_c2_p0/test_item172_t1_acceptance.py",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md",
]
# T1-B hardening（Item 172 e6391 / e6469）：本批合法写集（6 文件：4 M + 1 新增 + 1 适配）；干净树空集也允许
T1B_HARDENING_WRITESET = [
    "scripts/item172_conversion_acceptance.py",
    "quantstudio/backtest/ptrade_api.py",
    "tests/item172_c2_p0/test_item172_t1_acceptance.py",
    "tests/item172_c2_p0/test_item172_t1b_hardening.py",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md",
]
# T1-B 三标杆保真缺陷三文件合包（Item 172 e6917）：合法写集（生产 3 M + 新增测试/夹具 + 文档 2 M + 本适配）
E6917_FIDELITY_MERGED_WRITESET = [
    "quantstudio/strategy_compiler/source_import.py",
    "quantstudio/backtest/providers/duckdb_data_access.py",
    "quantstudio/backtest/ptrade_api.py",
    "tests/item172_c2_p0/test_t1b_fidelity_merged.py",
    "tests/item172_c2_p0/fixtures/t1b_fidelity_merged/dirty_slices.json",
    "tests/item172_c2_p0/test_item172_t1_acceptance.py",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md",
]
# T1-B 股数尾差隔离修复（Item 172 e7158）：合法写集（生产 1 M + 新增测试 1 ?? + 适配 1 M + 文档 2 M）
E7158_TAIL_FIX_WRITESET = [
    "quantstudio/strategy_compiler/source_import.py",
    "tests/item172_c2_p0/test_t1b_tail_fix.py",
    "tests/item172_c2_p0/test_item172_t1_acceptance.py",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md",
]
# T2 统一修复批（Item 172 e7813 / L2-Heavy v1.0.5）：精确 13 文件写集（生产仅 2 文件）
T2_UNIFIED_FIX_WRITESET = [
    "quantstudio/strategy_compiler/source_import.py",
    "quantstudio/strategy_compiler/source_import_qmt.py",
    "tests/item172_c2_p0/test_item172_t2_unified_fix.py",
    "tests/test_ptrade_contract_compliance.py",
    "tests/test_m2_s2_three_end_behavior_parity.py",
    "tests/item172_c2_p0/test_item172_t1_acceptance.py",
    "tests/item172_c2_p0/fixtures/qmt_static_anchors.json",
    "tests/item172_c2_p0/fixtures/edge_seven_categories.json",
    "tests/item172_c2_p0/test_source_lookahead_and_whitelist.py",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md",
    "docs/item172-ptrade-qmt-recon-sdd-20261229/未完成与独立登记清单.md",
    "docs/evidence/fundamentals-contract-matrix.yaml",
    "docs/evidence/fundamentals-contract-matrix.md",
]
ALLOWED_EXCLUSIVE_BATCHES = (
    tuple(T1B_HARDENING_WRITESET),
    tuple(E6917_FIDELITY_MERGED_WRITESET),
    tuple(E7158_TAIL_FIX_WRITESET),
    tuple(T2_UNIFIED_FIX_WRITESET),
)


def _assert_exclusive_batch_writeset(changed_paths, batches=ALLOWED_EXCLUSIVE_BATCHES):
    """Zero-relaxation gate: empty or strictly subset of a single allowed batch.

    Mixing exclusive files from two batches is always rejected; batches may only
    share common files explicitly listed in both tuples. source_import_qmt.py is
    allowed only when the whole changed set is a T2 single-batch subset.
    """
    changed_set = set(changed_paths)
    assert (not changed_set) or any(
        changed_set <= set(ws) for ws in batches
    ), ("changed paths must be empty or contained in a single allowed exclusive batch; "
        "mixed-batch changes rejected: %s" % sorted(changed_set))
    if "quantstudio/strategy_compiler/source_import_qmt.py" in changed_set:
        t2_set = set(T2_UNIFIED_FIX_WRITESET)
        t2_registered = any(tuple(ws) == tuple(T2_UNIFIED_FIX_WRITESET) for ws in batches)
        assert changed_set <= t2_set and t2_registered, (
            "source_import_qmt.py only allowed in a T2 single-batch subset; "
            "mixed-batch changes rejected: %s" % sorted(changed_set))
    return True


def _assert_delivery_exact_t2_writeset(changed_paths):
    """E19 delivery exact gate: in-flight union must equal the 13-file T2 writeset."""
    changed_set = set(changed_paths)
    assert changed_set == set(T2_UNIFIED_FIX_WRITESET), (
        "delivery writeset must equal T2_UNIFIED_FIX_WRITESET (13 files); "
        "mixed-batch or missing/extra paths rejected: %s" % sorted(changed_set))
    _assert_exclusive_batch_writeset(changed_set)
    return True


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ACC = _load_mod("item172_t1_acceptance_under_test", ACC_PATH)
REPORT = _load_mod("item172_t1_report_under_test", REPORT_PATH)


def run_env(extra: dict | None = None) -> dict:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


def base_suite() -> dict:
    return json.loads(SUITE_PATH.read_text(encoding="utf-8"))


def run_cli(args: list[str], cwd: Path | None = None, env: dict | None = None, timeout: int = 300):
    return subprocess.run(
        [PYTHON, "-B", str(ACC_PATH)] + args,
        cwd=str(cwd or REPO),
        env=run_env(env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def run_report_cli(args: list[str], timeout: int = 120):
    return subprocess.run(
        [PYTHON, "-B", str(REPORT_PATH)] + args,
        cwd=str(REPO),
        env=run_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def write_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))


STRATEGY_NAMES = {
    "canslim": "CANSLIM突破成长选股策略",
    "weekly_smallcap": "周频小市值成长动量（三层止损）",
    "tech_etf": "tech_etf_mvo_rotation_quantstudio",
}


def _file_info(out_root: Path, rel: str, data: bytes) -> None:
    p = out_root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def fake_pass_cell(ctx: dict) -> dict:
    sid = ctx["strategy_id"]
    target = ctx["target"]
    out_root = Path(ctx["out_root"])
    cell_dir = out_root / sid / target
    cell_dir.mkdir(parents=True, exist_ok=True)
    artifact_rel = f"{sid}/{target}/artifact.py"
    artifact_bytes = (f"# fake artifact {sid} {target}\n").encode("utf-8")
    _file_info(out_root, artifact_rel, artifact_bytes)
    _file_info(out_root, f"{sid}/{target}/run_card.json",
               json.dumps({"status": "PARTIAL", "stage": "STATIC_VALIDATED",
                           "validation": {"api_portability": "PASS"}}).encode("utf-8"))
    _file_info(out_root, f"{sid}/{target}/stdout.txt", b"fake stdout\n")
    _file_info(out_root, f"{sid}/{target}/stderr.txt", b"fake stderr\n")
    checks = [
        {
            "check_id": "T1-CONV", "label_zh": "转换执行与产物", "status": "PASS",
            "blocking": True, "rule_ids": [], "locations": [], "messages": [],
            "warnings": [], "summary": "fake pass", "attribution_primary": "",
        }
    ]
    if target == "ptrade":
        checks.extend([
            {"check_id": "T1-PT-SYNTAX-DUAL", "label_zh": "3.5/3.11 双轨语法", "status": "PASS",
             "blocking": True, "rule_ids": [], "locations": [], "messages": [],
             "warnings": [], "summary": "ok", "attribution_primary": ""},
            {"check_id": "T1-PT-SHADOW", "label_zh": "离线影子零容差", "status": "PASS",
             "blocking": False, "rule_ids": [], "locations": [], "messages": [],
             "warnings": [], "summary": "PASS", "attribution_primary": ""},
        ])
        shadow = {"status": "PASS", "reason": "逐位相等（容差 0）", "compare": {"status": "PASS"},
                  "max_abs_pp": "0", "rms_pp": "0", "trades_diffs": 0, "nav_diffs": 0}
        artifact_encoding = "utf-8"
    else:
        checks.extend([
            {"check_id": "T1-QMT-GBK", "label_zh": "GBK 编码/首行", "status": "PASS",
             "blocking": True, "rule_ids": [], "locations": [], "messages": [],
             "warnings": [], "summary": "ok", "attribution_primary": ""},
            {"check_id": "T1-QMT-REAL", "label_zh": "QMT 真平台状态",
             "status": "NOT_RUN_PENDING_T2", "blocking": False, "rule_ids": [],
             "locations": [], "messages": ["待 T2"], "warnings": [], "summary": "待 T2",
             "attribution_primary": ""},
        ])
        shadow = {"status": "NOT_APPLICABLE", "reason": "QMT 仅静态检查", "compare": None,
                  "max_abs_pp": None, "rms_pp": None, "trades_diffs": None, "nav_diffs": None}
        artifact_encoding = "gbk"
    return {
        "strategy_id": sid,
        "strategy_name": ctx["strategy_name"],
        "source_path": ctx["source_display"],
        "source_sha256": ctx["source_sha256"],
        "target": target,
        "tool_strategy_id": ctx["tool_strategy_id"],
        "stage": "STATIC_VALIDATED",
        "status": "PASS",
        "conversion_status": "PASS",
        "checks": checks,
        "blocking_rules": [],
        "warnings": ["fake warning"],
        "artifact_path": artifact_rel,
        "artifact_sha256": sha256_bytes(artifact_bytes),
        "artifact_bytes": len(artifact_bytes),
        "artifact_encoding": artifact_encoding,
        "run_card_path": f"{sid}/{target}/run_card.json",
        "source_import_report_path": None,
        "stdout_path": f"{sid}/{target}/stdout.txt",
        "stderr_path": f"{sid}/{target}/stderr.txt",
        "shadow": shadow,
        "qmt_real_status": "NOT_RUN_PENDING_T2",
        "qmt_numeric_shadow": "NOT_APPLICABLE",
        "attribution": {"primary": None, "secondary": [], "rationale": "ok"},
        "next_action": "无",
    }


def make_fake_runner(overrides: dict | None = None):
    overrides = overrides or {}

    def _runner(ctx: dict) -> dict:
        key = (ctx["strategy_id"], ctx["target"])
        if key in overrides:
            cell = overrides[key](ctx) if callable(overrides[key]) else copy.deepcopy(overrides[key])
            cell.setdefault("strategy_id", ctx["strategy_id"])
            cell.setdefault("strategy_name", ctx["strategy_name"])
            cell.setdefault("source_path", ctx["source_display"])
            cell.setdefault("source_sha256", ctx["source_sha256"])
            cell.setdefault("target", ctx["target"])
            cell.setdefault("tool_strategy_id", ctx["tool_strategy_id"])
            return cell
        return fake_pass_cell(ctx)

    return _runner


def run_fake_acceptance(tmp_path: Path, overrides: dict | None = None, **kwargs):
    out = tmp_path / "out"
    rec_mod = ACC._load_reconcile_module(REPO)
    code, acceptance = ACC.run_acceptance(
        suite_path=SUITE_PATH,
        out_dir=out,
        cell_runner=make_fake_runner(overrides),
        repo_root=REPO,
        worktrees=[REPO],
        env={},
        reconcile_module=rec_mod,
        **kwargs,
    )
    return code, acceptance, out


def read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    return list(reader.fieldnames or []), [dict(r) for r in reader]


def _slice_ms(day: date) -> int:
    dt = datetime(day.year, day.month, day.day, tzinfo=timezone(timedelta(hours=8)))
    return int(dt.timestamp()) * 1000


def _build_valid_slice_db(db_path: Path) -> None:
    """Create a minimal legal 13-table DuckDB slice for the suite window (T1-B)."""
    import duckdb

    win_start = date(2026, 7, 1)
    win_end = date(2026, 7, 31)
    window_days: list[date] = []
    cur = win_start
    while cur <= win_end:
        if cur.weekday() < 5:
            window_days.append(cur)
        cur += timedelta(days=1)
    warmup_days: list[date] = []
    cur = win_start - timedelta(days=1)
    while len(warmup_days) < 260:
        if cur.weekday() < 5:
            warmup_days.append(cur)
        cur -= timedelta(days=1)
    warmup_days.reverse()
    all_days = warmup_days + window_days
    all_ms = [_slice_ms(d) for d in all_days]

    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    try:
        con.execute(
            "CREATE TABLE trade_calendar (cal_date BIGINT, is_open BOOLEAN, exchange VARCHAR)"
        )
        con.executemany(
            "INSERT INTO trade_calendar VALUES (?, ?, ?)",
            [(ms, True, "SSE") for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE stock_daily (code VARCHAR, time BIGINT, open DOUBLE, high DOUBLE, "
            "low DOUBLE, close DOUBLE, preClose DOUBLE, suspendFlag INTEGER, volume DOUBLE, "
            "amount DOUBLE, pctChg DOUBLE, close_front DOUBLE, open_front DOUBLE, "
            "high_front DOUBLE, low_front DOUBLE)"
        )
        con.executemany(
            "INSERT INTO stock_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [("000001", ms, 10.0, 10.5, 9.8, 10.2, 10.0, 0, 1000.0, 10000.0, 2.0,
              10.2, 10.0, 10.5, 9.8) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE etf_daily (code VARCHAR, time BIGINT, open DOUBLE, high DOUBLE, "
            "low DOUBLE, close DOUBLE, preClose DOUBLE, volume DOUBLE, amount DOUBLE, "
            "pctChg DOUBLE, close_front DOUBLE, open_front DOUBLE, high_front DOUBLE, "
            "low_front DOUBLE)"
        )
        con.executemany(
            "INSERT INTO etf_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [("510300", ms, 4.0, 4.1, 3.9, 4.05, 4.0, 1000.0, 4000.0, 1.25,
              4.05, 4.0, 4.1, 3.9) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE index_daily (code VARCHAR, time BIGINT, open DOUBLE, "
            "high DOUBLE, low DOUBLE, close DOUBLE)"
        )
        con.executemany(
            "INSERT INTO index_daily VALUES (?,?,?,?,?,?)",
            [("000300", ms, 4000.0, 4010.0, 3990.0, 4005.0) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE stock_basic (code VARCHAR, name VARCHAR, list_date BIGINT, "
            "delist_date BIGINT, list_status VARCHAR, exchange VARCHAR)"
        )
        con.execute(
            "INSERT INTO stock_basic VALUES ('000001','PINGAN',?,NULL,'L','SZ')",
            [_slice_ms(date(1991, 4, 3))],
        )
        con.execute(
            "CREATE TABLE etf_basic (code VARCHAR, name VARCHAR, list_date BIGINT, "
            "delist_date BIGINT, exchange VARCHAR, status VARCHAR)"
        )
        con.execute(
            "INSERT INTO etf_basic VALUES ('510300','HS300ETF',?,NULL,'SH','L')",
            [_slice_ms(date(2012, 5, 28))],
        )
        con.execute(
            "CREATE TABLE stock_daily_valuation (code VARCHAR, time BIGINT, circ_mv DOUBLE, "
            "total_mv DOUBLE, pe_ttm DOUBLE, pb DOUBLE, free_share DOUBLE, turnover_rate DOUBLE)"
        )
        con.executemany(
            "INSERT INTO stock_daily_valuation VALUES (?,?,?,?,?,?,?,?)",
            [("000001", ms, 1000.0, 2000.0, 8.0, 1.0, 100.0, 1.5) for ms in all_ms],
        )
        con.execute(
            "CREATE TABLE stock_float_share (code VARCHAR, end_date BIGINT, ann_date BIGINT, "
            "free_share DOUBLE, total_share DOUBLE, circ_mv DOUBLE, total_mv DOUBLE)"
        )
        con.execute(
            "INSERT INTO stock_float_share VALUES ('000001',?,?,100.0,200.0,1000.0,2000.0)",
            [_slice_ms(date(2026, 6, 30)), _slice_ms(date(2026, 7, 10))],
        )
        con.execute(
            "CREATE TABLE fin_indicator (code VARCHAR, ann_date BIGINT, end_date BIGINT, "
            "eps DOUBLE, bps DOUBLE, roe DOUBLE)"
        )
        con.execute(
            "INSERT INTO fin_indicator VALUES ('000001',?,?,1.2,15.0,8.0)",
            [_slice_ms(date(2026, 4, 30)), _slice_ms(date(2026, 3, 31))],
        )
        con.execute(
            "CREATE TABLE stock_namechange (code VARCHAR, change_date BIGINT, "
            "name_before VARCHAR, name_after VARCHAR, status_after VARCHAR)"
        )
        con.execute(
            "INSERT INTO stock_namechange VALUES ('000001',?,'OLD','NEW','NORMAL')",
            [_slice_ms(date(2020, 1, 2))],
        )
        con.execute(
            "CREATE TABLE stock_delist (code VARCHAR, list_date BIGINT, "
            "delist_date BIGINT, market VARCHAR)"
        )
        con.execute(
            "CREATE TABLE stock_dividend (code VARCHAR, ex_date BIGINT, "
            "cash_div_before_tax DOUBLE, cash_div_after_tax DOUBLE, "
            "cash_div DOUBLE, stk_div DOUBLE)"
        )
        con.execute(
            "INSERT INTO stock_dividend VALUES ('000001',?,0.1,0.09,0.1,0.0)",
            [_slice_ms(date(2026, 7, 10))],
        )
        con.execute(
            "CREATE TABLE etf_dividend (code VARCHAR, ex_date BIGINT, "
            "div_cash DOUBLE, div_proc VARCHAR)"
        )
        con.execute(
            "INSERT INTO etf_dividend VALUES ('510300',?,0.05,'实施')",
            [_slice_ms(date(2026, 7, 10))],
        )
    finally:
        con.close()


def make_slice(tmp_path: Path, suite: dict, *, mutate=None, db_bytes: bytes | None = None):
    sdir = tmp_path / "slice"
    sdir.mkdir(parents=True, exist_ok=True)
    db = sdir / "quantstudio.db"
    if db_bytes is not None:
        db.write_bytes(db_bytes)
        raw = db_bytes
    else:
        _build_valid_slice_db(db)
        raw = db.read_bytes()
    manifest = {
        "schema_version": "item172_frozen_slice_v1",
        "backup_id": "synth-slice-001",
        "source": "waterline-zero-lock-frozen-slice",
        "captured_at": "2026-12-30T00:00:00Z",
        "wal_closed": True,
        "db_file": "quantstudio.db",
        "db_bytes": len(raw),
        "db_sha256": sha256_bytes(raw),
        "window": copy.deepcopy(suite["window"]),
        "calendar_sha256": "c" * 64,
        "per_table_sha256": {"daily_bars": "e" * 64},
        "adjustment": suite["adjustment"],
        "adjustment_anchor": {
            "mode": "rolling_latest_factor_snapshot",
            "anchor_date": "2026-07-31",
            "factor_snapshot_sha256": "f" * 64,
            "per_code_anchor_verified": True,
        },
        "notes": "synthetic slice for P0 tests only",
    }
    if mutate is not None:
        mutate(manifest)
    write_lf(sdir / "frozen_slice.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return sdir


def write_csv_sig(path: Path, header: list[str], rows: list[list[str]]) -> None:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))


def make_synthetic_source(tmp_path: Path, name: str, code: str) -> Path:
    p = tmp_path / f"{name}.py"
    p.write_text(code, encoding="utf-8")
    return p


def build_temp_ctx(tmp_path: Path, name: str, code: str, target: str, out_name: str):
    suite = base_suite()
    src = make_synthetic_source(tmp_path, name, code)
    out = tmp_path / out_name
    entry = {"id": name, "name": name, "source_path": str(src), "sha256": "0" * 64}
    ctx = ACC.build_cell_ctx(
        suite, entry, target, out, REPO, {"provided": False},
        worktrees=[REPO], env={},
    )
    return ctx, out


# ---------------------------------------------------------------- T1-C4B-01


def test_t1_c4b_01_exit_code_aggregation_pure():
    def cells(statuses):
        return [{"status": s, "warnings": []} for s in statuses]

    res = ACC.aggregate_overall(cells(["PASS"] * 6))
    assert (res["exit_code"], res["overall"]) == (0, "T1_OFFLINE_PASS")
    res = ACC.aggregate_overall(cells(["BLOCK"] + ["PASS"] * 5))
    assert (res["exit_code"], res["overall"]) == (1, "T1_BLOCKED")
    res = ACC.aggregate_overall(cells(["FAIL"] + ["PASS"] * 5))
    assert (res["exit_code"], res["overall"]) == (1, "T1_BLOCKED")
    res = ACC.aggregate_overall(cells(["UNKNOWN"] + ["PASS"] * 5))
    assert (res["exit_code"], res["overall"]) == (2, "T1_PARTIAL")
    res = ACC.aggregate_overall(cells(["BLOCK", "UNKNOWN"] + ["PASS"] * 4))
    assert (res["exit_code"], res["overall"]) == (1, "T1_BLOCKED")
    res = ACC.aggregate_overall(cells(["ENV_ERROR"] + ["PASS"] * 5))
    assert (res["exit_code"], res["overall"]) == (3, "T1_PARTIAL")
    res = ACC.aggregate_overall(cells(["UNKNOWN"] * 6))
    assert (res["exit_code"], res["overall"]) == (2, "T1_PARTIAL")
    assert res["counts"]["unknown"] == 6


# ---------------------------------------------------------------- T1-C4B-02


def test_t1_c4b_02_six_cell_order_and_suite_readonly():
    suite_path = tmp_path_suite = None
    before = SUITE_PATH.read_bytes()
    suite = json.loads(before.decode("utf-8"))
    defs = ACC.cells_definition(suite)
    assert [(d["strategy_id"], d["target"]) for d in defs] == [
        ("canslim", "ptrade"), ("canslim", "qmt"),
        ("weekly_smallcap", "ptrade"), ("weekly_smallcap", "qmt"),
        ("tech_etf", "ptrade"), ("tech_etf", "qmt"),
    ]
    assert len(defs) == 6
    assert SUITE_PATH.read_bytes() == before


# ---------------------------------------------------------------- T1-C4B-03


def test_t1_c4b_03_six_pass_orchestration_schema_tables_html(tmp_path):
    suite_before = SUITE_PATH.read_bytes()
    source_before = {
        s["source_path"]: sha256_bytes((REPO / s["source_path"]).read_bytes())
        for s in base_suite()["strategies"]
    }
    code, acc, out = run_fake_acceptance(tmp_path)
    assert code == 0
    assert acc["overall"] == "T1_OFFLINE_PASS"
    assert acc["exit_code"] == 0
    assert REPORT.validate_acceptance(acc) == []
    assert acc["formal_w5_pass"] is False
    assert "正式 W5 结论须待 T2 真平台对账" in acc["overall_zh"]
    assert acc["t1_stages"]["t1_a"].startswith("T1-A")
    assert "frozen_slice_v1" in acc["t1_stages"]["t1_b"]
    assert acc["t1_stages"]["current_mode"] == "T1-A"
    for cell in acc["cells"]:
        assert cell["qmt_real_status"] == "NOT_RUN_PENDING_T2"
        if cell["target"] == "qmt":
            assert cell["shadow"]["status"] == "NOT_APPLICABLE"
    assert (out / "01_T1_主人可视化验收包.html").is_file()
    assert (out / "00_summary" / "acceptance_report.json").is_file()
    tables_dir = out / "tables"
    expected_tables = {
        "cells.csv", "checks.csv", "artifacts.csv", "blockers.csv",
        "trades_compare.csv", "nav_diff.csv", "position_diff.csv", "signals_compare.csv",
    }
    assert {p.name for p in tables_dir.iterdir() if p.is_file()} == expected_tables
    for name, header in ACC.TABLE_HEADERS.items():
        head, _rows = read_csv_rows(tables_dir / f"{name}.csv")
        assert head == header, name
    html = (out / "01_T1_主人可视化验收包.html").read_text(encoding="utf-8")
    for forbidden in DISALLOWED:
        assert forbidden not in html
        assert forbidden not in json.dumps(acc, ensure_ascii=False)
    assert "T1-A" in html and "T1-B" in html and "frozen_slice_v1" in html
    # manifest + core H verification
    manifest_lines = (out / "evidence" / "MANIFEST-SHA256.txt").read_text(encoding="utf-8").splitlines()
    for line in manifest_lines:
        sha, rel = line.split("  ", 1)
        assert sha256_bytes((out / rel).read_bytes()) == sha, rel
    core_lines = []
    for p in sorted(out.rglob("*"), key=lambda x: x.relative_to(out).as_posix()):
        if not p.is_file():
            continue
        rel = p.relative_to(out).as_posix()
        if rel in ("00_summary/acceptance.json", "evidence/MANIFEST-SHA256.txt"):
            continue
        core_lines.append(f"{sha256_bytes(p.read_bytes())}  {rel}\n")
    assert sha256_bytes("".join(core_lines).encode("utf-8")) == acc["evidence_manifest_sha256"]
    # read-only inputs
    assert SUITE_PATH.read_bytes() == suite_before
    for rel, sha in source_before.items():
        assert sha256_bytes((REPO / rel).read_bytes()) == sha
    # C4 disclosures in JSON report
    report_json = json.loads((out / "00_summary" / "acceptance_report.json").read_text(encoding="utf-8"))
    assert report_json["schema_version"] == "item172_t1_report_v1"
    assert "t1_b_scope" in report_json["disclosures"]
    assert "frozen_slice_v1" in report_json["disclosures"]["t1_b_scope"]


# ---------------------------------------------------------------- T1-C4B-04


def _blocked_ptrade_cell(ctx: dict) -> dict:
    cell = fake_pass_cell(ctx)
    cell["status"] = "BLOCK"
    cell["conversion_status"] = "BLOCK"
    cell["checks"] = [
        {"check_id": "T1-CONV", "label_zh": "转换执行与产物", "status": "PASS",
         "blocking": True, "rule_ids": [], "locations": [], "messages": [],
         "warnings": [], "summary": "run_card PARTIAL static ok", "attribution_primary": ""},
        {"check_id": "T1-PT-SYNTAX-DUAL", "label_zh": "3.5/3.11 双轨语法",
         "status": "BLOCK", "blocking": True, "rule_ids": ["PORTABILITY-SYNTAX"],
         "locations": ["line 12, col 4"],
         "messages": ["f-string 在 3.5 轨不兼容"], "warnings": [], "summary": "f-string 双轨阻断",
         "attribution_primary": "CONVERSION_FRAMEWORK"},
        {"check_id": "T1-PT-SHADOW", "label_zh": "离线影子零容差", "status": "SKIPPED",
         "blocking": False, "rule_ids": [], "locations": [],
         "messages": ["转换或静态已 BLOCK，影子未运行（SKIPPED_CONVERSION_BLOCK）"],
         "warnings": [], "summary": "SKIPPED_CONVERSION_BLOCK", "attribution_primary": ""},
    ]
    cell["blocking_rules"] = [{
        "code": "PORTABILITY-SYNTAX", "severity": "BLOCK", "phase": "T1-PT-SYNTAX-DUAL",
        "rule_id": "PORTABILITY-SYNTAX", "location": "line 12, col 4",
        "message": "f-string 在 3.5 轨不兼容",
        "attribution": {
            "primary": "CONVERSION_FRAMEWORK", "secondary": ["STRATEGY_SOURCE"],
            "rationale": "源策略 f-string 原样透传触发 F-1 双轨门；按 U-CONV-25 走 C3-FOLLOWUP",
        },
        "c3_followup_candidate": True,
        "next_action": "另案 C3-FOLLOWUP 修复后复跑 T1",
    }]
    cell["shadow"] = {"status": "SKIPPED_CONVERSION_BLOCK",
                      "reason": "转换或静态已 BLOCK，影子未运行",
                      "compare": None, "max_abs_pp": None, "rms_pp": None,
                      "trades_diffs": None, "nav_diffs": None}
    cell["attribution"] = {
        "primary": "CONVERSION_FRAMEWORK", "secondary": ["STRATEGY_SOURCE"],
        "rationale": "源策略 f-string 透传触发双轨门，走 C3-FOLLOWUP",
    }
    cell["next_action"] = "另案 C3-FOLLOWUP 修复后复跑 T1"
    return cell


def test_t1_c4b_04_single_block_does_not_abort_other_five(tmp_path):
    code, acc, out = run_fake_acceptance(
        tmp_path, {("canslim", "ptrade"): _blocked_ptrade_cell}
    )
    assert code == 1
    assert acc["overall"] == "T1_BLOCKED"
    assert len(acc["cells"]) == 6
    by_key = {(c["strategy_id"], c["target"]): c for c in acc["cells"]}
    blocked = by_key[("canslim", "ptrade")]
    assert blocked["status"] == "BLOCK"
    assert blocked["shadow"]["status"] == "SKIPPED_CONVERSION_BLOCK"
    assert any(r["rule_id"] == "PORTABILITY-SYNTAX" for r in blocked["blocking_rules"])
    rule = next(r for r in blocked["blocking_rules"] if r["rule_id"] == "PORTABILITY-SYNTAX")
    assert rule["location"] == "line 12, col 4"
    assert rule["attribution"]["primary"] == "CONVERSION_FRAMEWORK"
    assert "STRATEGY_SOURCE" in rule["attribution"]["secondary"]
    assert rule["c3_followup_candidate"] is True
    assert blocked["attribution"]["primary"] == "CONVERSION_FRAMEWORK"
    assert "STRATEGY_SOURCE" in blocked["attribution"]["secondary"]
    for key, cell in by_key.items():
        if key != ("canslim", "ptrade"):
            assert cell["status"] == "PASS", key
    html = (out / "01_T1_主人可视化验收包.html").read_text(encoding="utf-8")
    assert 'data-strategy="canslim" data-target="ptrade" data-status="BLOCK"' in html
    assert "PORTABILITY-SYNTAX" in html
    assert "存在阻断，请看⑥" in html
    for forbidden in DISALLOWED:
        assert forbidden not in html


# ---------------------------------------------------------------- T1-C4B-05


def test_t1_c4b_05_shadow_fail_exit1_blockers_csv_and_curve_summary(tmp_path):
    def shadow_fail(ctx: dict) -> dict:
        cell = fake_pass_cell(ctx)
        cell["status"] = "FAIL"
        cell["checks"][-1] = {
            "check_id": "T1-PT-SHADOW", "label_zh": "离线影子零容差", "status": "FAIL",
            "blocking": True, "rule_ids": ["SHADOW_MISMATCH"], "locations": [],
            "messages": ["影子零容差比较不一致"], "warnings": [],
            "summary": "FAIL (tolerance 0)", "attribution_primary": "CONVERSION_FRAMEWORK",
        }
        cell["blocking_rules"] = [{
            "code": "SHADOW_MISMATCH", "severity": "FAIL", "phase": "T1-PT-SHADOW",
            "rule_id": "SHADOW_MISMATCH", "location": "", "message": "影子零容差比较不一致",
            "attribution": {"primary": "CONVERSION_FRAMEWORK", "secondary": [],
                            "rationale": "逐位比较不等"},
            "c3_followup_candidate": False,
            "next_action": "保留导出与差异表，定位首处分叉后另案处理；不得调阈值刷绿",
        }]
        cell["shadow"] = {"status": "FAIL", "reason": "nav/trades diffs>0",
                          "compare": {"status": "FAIL"}, "max_abs_pp": "1.25",
                          "rms_pp": "0.5", "trades_diffs": 2, "nav_diffs": 3}
        cell["attribution"] = {"primary": "CONVERSION_FRAMEWORK", "secondary": [],
                               "rationale": "逐位比较不等"}
        cell["next_action"] = "保留导出与差异表，定位首处分叉后另案处理；不得调阈值刷绿"
        cell["_shadow_rows"] = {
            "nav_diff": [{
                "strategy_id": "weekly_smallcap", "date": "2026-07-01",
                "orig_total_asset": "100000", "conv_total_asset": "101250",
                "diff": "1250", "diff_pp": "1.25", "cash_diff": "0",
                "market_value_diff": "1250", "positions_diff": "DIFF",
                "status": "MISMATCH",
            }, {
                "strategy_id": "weekly_smallcap", "date": "2026-07-02",
                "orig_total_asset": "100000", "conv_total_asset": "101250",
                "diff": "1250", "diff_pp": "1.25", "cash_diff": "0",
                "market_value_diff": "1250", "positions_diff": "DIFF",
                "status": "MISMATCH",
            }],
            "trades_compare": [{
                "strategy_id": "weekly_smallcap", "row_index": "0",
                "datetime": "2026-07-01 09:35:00", "code": "510300.SH",
                "action": "buy", "volume": "100", "price": "4.000",
                "commission": "5.0", "tax": "0", "pnl": "0", "amount": "400",
                "fields_diff": "price", "match_status": "MISMATCH",
                "reason": "差异字段: price",
            }],
        }
        return cell

    code, acc, out = run_fake_acceptance(
        tmp_path, {("weekly_smallcap", "ptrade"): shadow_fail}
    )
    assert code == 1
    assert acc["overall"] == "T1_BLOCKED"
    assert acc["counts"]["fail"] == 1
    cell = next(c for c in acc["cells"] if (c["strategy_id"], c["target"]) == ("weekly_smallcap", "ptrade"))
    assert cell["status"] == "FAIL"
    assert cell["shadow"]["max_abs_pp"] == "1.25"
    blockers = read_csv_rows(out / "tables" / "blockers.csv")[1]
    fail_rows = [r for r in blockers if r["severity"] == "FAIL"]
    assert len(fail_rows) == 1
    assert fail_rows[0]["code"] == "SHADOW_MISMATCH"
    assert fail_rows[0]["strategy_id"] == "weekly_smallcap"
    nav = read_csv_rows(out / "tables" / "nav_diff.csv")[1]
    assert any(r["status"] == "MISMATCH" and r["diff_pp"] == "1.25" for r in nav)
    html = (out / "01_T1_主人可视化验收包.html").read_text(encoding="utf-8")
    assert "1.25" in html
    assert "MISMATCH" in html or "差异" in html
    assert "<svg" in html and "<polyline" in html  # curve rendered from parsed floats


# ---------------------------------------------------------------- T1-C4B-06


def test_t1_c4b_06_no_slice_t1a_unknown_exit2_no_fake_curve(tmp_path):
    clean_ptrade = {
        "strategy_id": "canslim", "target": "ptrade", "checks": [
            {"check_id": "T1-CONV", "status": "PASS", "blocking": True},
            {"check_id": "T1-PT-SYNTAX-DUAL", "status": "PASS", "blocking": True},
        ],
        "blocking_rules": [], "warnings": [],
        "shadow": {}, "attribution": {}, "next_action": "",
    }
    resolved = ACC.resolve_cell_status(clean_ptrade, "ptrade", slice_provided=False)
    assert resolved["status"] == "UNKNOWN"
    assert resolved["shadow"]["status"] == "NOT_PROVIDED"
    assert resolved["shadow"]["reason"] == "SHADOW_SLICE_NOT_PROVIDED"
    shadow_check = next(c for c in resolved["checks"] if c["check_id"] == "T1-PT-SHADOW")
    assert shadow_check["status"] == "UNKNOWN"
    assert "SHADOW_SLICE_NOT_PROVIDED" in shadow_check["rule_ids"]

    def ptrade_unknown(ctx: dict) -> dict:
        cell = fake_pass_cell(ctx)
        return ACC.resolve_cell_status(cell, "ptrade", slice_provided=False)

    code, acc, out = run_fake_acceptance(
        tmp_path,
        {("canslim", "ptrade"): ptrade_unknown,
         ("weekly_smallcap", "ptrade"): ptrade_unknown,
         ("tech_etf", "ptrade"): ptrade_unknown},
    )
    assert code == 2
    assert acc["overall"] == "T1_PARTIAL"
    assert acc["counts"]["unknown"] == 3
    assert acc["counts"]["pass"] == 3
    for c in acc["cells"]:
        if c["target"] == "ptrade":
            assert c["status"] == "UNKNOWN"
            assert c["shadow"]["reason"] == "SHADOW_SLICE_NOT_PROVIDED"
        else:
            assert c["status"] == "PASS"
    html = (out / "01_T1_主人可视化验收包.html").read_text(encoding="utf-8")
    assert "部分完成：影子待切片或待 T2" in html
    assert "未运行（待 T1-B 冻结切片 / T2）" in html
    assert "<polyline" not in html


# ---------------------------------------------------------------- T1-C4B-07


def _slice_cli_args(sdir: Path, out: Path) -> list[str]:
    return ["--suite", str(SUITE_PATH), "--out", str(out), "--shadow-slice", str(sdir)]


@pytest.mark.parametrize("case", [
    "manifest_missing", "manifest_bad_json", "wal_not_closed", "db_sha_mismatch",
    "window_mismatch", "db_file_escape",
])
def test_t1_c4b_07_invalid_slice_exit3_no_output(tmp_path, case):
    suite = base_suite()
    sdir = tmp_path / "slice"
    if case == "manifest_missing":
        sdir.mkdir()
    elif case == "manifest_bad_json":
        sdir.mkdir()
        (sdir / "frozen_slice.json").write_text("{bad", encoding="utf-8")
    elif case == "wal_not_closed":
        sdir = make_slice(tmp_path, suite, mutate=lambda m: m.update({"wal_closed": False}))
    elif case == "db_sha_mismatch":
        sdir = make_slice(tmp_path, suite)
        (sdir / "quantstudio.db").write_bytes(b"changed bytes")
    elif case == "window_mismatch":
        sdir = make_slice(tmp_path, suite, mutate=lambda m: m.update({"window": {"start": "2026-07-01", "end": "2026-06-30"}}))
    elif case == "db_file_escape":
        sdir = make_slice(tmp_path, suite, mutate=lambda m: m.update({"db_file": "../evil.db"}))
    out = tmp_path / "out"
    res = run_cli(_slice_cli_args(sdir, out))
    assert res.returncode == 3, res.stderr
    assert not out.exists()
    assert "Traceback" not in res.stderr


def test_t1_c4b_07_c2_shadow_slice_hard_assertions(tmp_path):
    suite = base_suite()
    # 1) slice inside current isolated worktree data/ -> rejected before existence/manifest
    repo_data_slice = REPO / "data" / "item172_slice_never_create"
    with pytest.raises(ACC.InputError) as exc:
        ACC._assert_shadow_slice_safety(repo_data_slice, REPO, [REPO], {})
    assert "SHADOW_SLICE_IN_WORKTREE" in str(exc.value)
    out = tmp_path / "out_repo_slice"
    res = run_cli(_slice_cli_args(repo_data_slice, out))
    assert res.returncode == 3
    assert not out.exists()
    assert not repo_data_slice.exists()
    # 2) slice equals QUANTSTUDIO_DATA_ROOT raw/resolved -> rejected
    data_root = tmp_path / "fake_data_root"
    data_root.mkdir()
    with pytest.raises(ACC.InputError) as exc:
        ACC._assert_shadow_slice_safety(
            data_root, REPO, [REPO], {"QUANTSTUDIO_DATA_ROOT": str(data_root)}
        )
    assert "SHADOW_SLICE_IN_DATA_ROOT" in str(exc.value) or "SHADOW_SLICE_EQUALS_DATA_ROOT" in str(exc.value)
    out2 = tmp_path / "out_env_slice"
    res2 = run_cli(
        _slice_cli_args(data_root, out2),
        env={"QUANTSTUDIO_DATA_ROOT": str(data_root)},
    )
    assert res2.returncode == 3
    assert not out2.exists()
    # 3) slice inside another worktree path (parsed read-only; fallback fake under tmp_path)
    other_worktree = None
    try:
        wt_proc = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-C", str(REPO), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if wt_proc.returncode == 0:
            for line in wt_proc.stdout.splitlines():
                if line.startswith("worktree "):
                    candidate = Path(line[len("worktree "):].strip())
                    if candidate.exists() and candidate.resolve() != REPO.resolve():
                        other_worktree = candidate
                    break
    except (OSError, subprocess.SubprocessError):
        other_worktree = None
    if other_worktree is None:
        other_worktree = tmp_path / "fake_other_worktree"
        (other_worktree / "data").mkdir(parents=True, exist_ok=True)
    main_slice = other_worktree / "data" / "item172_slice_never_create"
    with pytest.raises(ACC.InputError) as exc:
        ACC._assert_shadow_slice_safety(
            main_slice, REPO, [REPO, other_worktree], {}
        )
    assert "SHADOW_SLICE_IN_WORKTREE" in str(exc.value)
    assert not main_slice.exists()
    # 4) valid tmp slice passes safety
    good = make_slice(tmp_path, suite)
    meta = ACC.validate_shadow_slice(str(good), suite, REPO, [REPO], {})
    assert meta["provided"] is True
    assert meta["db_sha256"] == sha256_bytes((good / "quantstudio.db").read_bytes())


# ---------------------------------------------------------------- T1-C4B-08


@pytest.mark.parametrize("case", [
    "suite_missing", "suite_bad_json", "threshold_changed", "metric_rules_changed",
    "source_hash_mismatch", "out_not_empty", "out_inside_repo", "generated_at_invalid",
    "no_args",
])
def test_t1_c4b_08_input_environment_errors_exit3_no_partial(tmp_path, case):
    suite = base_suite()
    out = tmp_path / "out"
    args: list[str]
    if case == "suite_missing":
        args = ["--suite", str(tmp_path / "missing.json"), "--out", str(out)]
    elif case == "suite_bad_json":
        bad = tmp_path / "bad.json"
        bad.write_text("{", encoding="utf-8")
        args = ["--suite", str(bad), "--out", str(out)]
    elif case == "threshold_changed":
        suite["w5_thresholds"]["curve_max_abs_pp"] = "0.02"
        mutated = tmp_path / "suite.json"
        write_lf(mutated, json.dumps(suite, ensure_ascii=False, indent=2))
        args = ["--suite", str(mutated), "--out", str(out)]
    elif case == "metric_rules_changed":
        suite["metric_rules"]["id"] = "other_rules_v2"
        mutated = tmp_path / "suite.json"
        write_lf(mutated, json.dumps(suite, ensure_ascii=False, indent=2))
        args = ["--suite", str(mutated), "--out", str(out)]
    elif case == "source_hash_mismatch":
        suite["strategies"][0]["sha256"] = "0" * 64
        mutated = tmp_path / "suite.json"
        write_lf(mutated, json.dumps(suite, ensure_ascii=False, indent=2))
        args = ["--suite", str(mutated), "--out", str(out)]
    elif case == "out_not_empty":
        out.mkdir()
        (out / "keep.txt").write_text("keep", encoding="utf-8")
        args = ["--suite", str(SUITE_PATH), "--out", str(out)]
    elif case == "out_inside_repo":
        out = REPO / "tmp_item172_out_should_not_exist"
        assert not out.exists()
        args = ["--suite", str(SUITE_PATH), "--out", str(out)]
    elif case == "generated_at_invalid":
        args = ["--suite", str(SUITE_PATH), "--out", str(out),
                "--generated-at", "2026-12-30T00:00:00"]
    else:
        args = []
    res = run_cli(args)
    assert res.returncode == 3, res.stderr
    assert "Traceback" not in res.stderr
    assert not out.exists() or (out == tmp_path / "out" and out.is_dir() and [p.name for p in out.iterdir()] == ["keep.txt"])


# ---------------------------------------------------------------- T1-C4B-09/10/11/12 (real conversion)


def test_t1_c4b_09_real_conversion_ptrade_synthetic(tmp_path):
    code = (
        "def initialize(context):\n"
        "    g.done = False\n\n"
        "def handle_data(context, data):\n"
        "    order_target_value('510300.SS', 10000)\n"
    )
    ctx, out = build_temp_ctx(tmp_path, "synth_ptrade_ok", code, "ptrade", "out_pt")
    cell = ACC.run_cell(ctx)
    assert cell["conversion_status"] == "PASS"
    assert cell["artifact_path"] and (out / cell["artifact_path"]).is_file()
    assert cell["run_card_path"] and (out / cell["run_card_path"]).is_file()
    run_card = json.loads((out / cell["run_card_path"]).read_text(encoding="utf-8"))
    assert run_card["status"] in ("PARTIAL", "PASS")
    assert run_card["validation"]["api_portability"] == "PASS"
    assert run_card["validation"]["timing"] == "PASS"
    assert run_card["validation"]["source_import"] == "PASS"
    check_ids = {c["check_id"] for c in cell["checks"]}
    assert {"T1-CONV", "T1-PT-LOOKAHEAD", "T1-PT-SYNTAX-DUAL", "T1-PT-STATIC",
            "T1-PT-ENCODING", "T1-PT-SHADOW"} <= check_ids
    assert any(c["check_id"] == "T1-CONV" and c["status"] == "PASS" for c in cell["checks"])
    # sentinel + empty cwd isolation: no production DB / data dir created
    assert not (out / "_work" / "no_production_db" / "quantstudio.db").exists()
    assert not (out / "_work" / "synth_ptrade_ok_ptrade" / "cwd" / "data").exists()
    assert cell["status"] == "UNKNOWN"  # no slice -> shadow NOT_PROVIDED (T1-A)


def test_t1_c4b_10_real_conversion_ptrade_fstring_blocks(tmp_path):
    """C3-FOLLOWUP（e6294）适配：f-string 已被确定性降级为 3.5 合法表达式。

    历史测试名保留以便追溯：C4b 基线曾期望 f-string 触发 PORTABILITY-SYNTAX/BLOCK；
    C3-FOLLOWUP 后转换 PASS、3.5/3.11 双轨语法 PASS、无 PORTABILITY-SYNTAX 阻断，
    仅因无冻结切片 cell status=UNKNOWN（shadow NOT_PROVIDED，归因 DATA_CALIBRATION）。
    """
    code = (
        "def initialize(context):\n"
        "    g.n = 0\n\n"
        "def handle_data(context, data):\n"
        "    log.info(f\"value {g.n}\")\n"
        "    order_target_value('510300.SS', 10000)\n"
    )
    ctx, out = build_temp_ctx(tmp_path, "synth_ptrade_fstr", code, "ptrade", "out_f")
    cell = ACC.run_cell(ctx)
    assert cell["conversion_status"] == "PASS"
    assert cell["status"] == "UNKNOWN"  # no slice -> shadow NOT_PROVIDED (T1-A)
    syntax = next(c for c in cell["checks"] if c["check_id"] == "T1-PT-SYNTAX-DUAL")
    assert syntax["status"] == "PASS"
    assert syntax["rule_ids"] == []
    assert syntax["locations"] == []
    assert "PORTABILITY-SYNTAX" not in syntax["rule_ids"]
    # 不再存在 PORTABILITY-SYNTAX/BLOCK 阻断规则；仅保留零库待切片的 UNKNOWN 归因语义
    assert not [r for r in cell["blocking_rules"] if r["rule_id"] == "PORTABILITY-SYNTAX"]
    assert not [r for r in cell["blocking_rules"] if r["severity"] == "BLOCK"]
    shadow_rule = next(r for r in cell["blocking_rules"]
                       if r["rule_id"] == "SHADOW_SLICE_NOT_PROVIDED")
    assert shadow_rule["attribution"]["primary"] == "DATA_CALIBRATION"
    assert shadow_rule["c3_followup_candidate"] is False
    assert cell["attribution"]["primary"] == "DATA_CALIBRATION"
    assert cell["shadow"]["status"] == "NOT_PROVIDED"
    assert cell["shadow"]["reason"] == "SHADOW_SLICE_NOT_PROVIDED"
    # 回归价值：转换产物 3.5 语法可解析且无未降级 f-string
    artifact = (out / cell["artifact_path"]).read_text(encoding="utf-8")
    ast.parse(artifact, feature_version=(3, 5))
    tree = ast.parse(artifact)
    assert not any(isinstance(n, ast.JoinedStr) for n in ast.walk(tree))
    assert not any(isinstance(n, ast.FormattedValue) for n in ast.walk(tree))


def test_t1_c4b_11_real_conversion_qmt_synthetic(tmp_path):
    code = (
        "def initialize(context):\n"
        "    g.done = False\n\n"
        "def handle_data(context, data):\n"
        "    order_target_value('510300.SS', 10000)\n"
    )
    ctx, out = build_temp_ctx(tmp_path, "synth_qmt_ok", code, "qmt", "out_q")
    cell = ACC.run_cell(ctx)
    assert cell["status"] == "PASS"
    assert cell["qmt_real_status"] == "NOT_RUN_PENDING_T2"
    assert cell["artifact_path"] and "/qmt/" in cell["artifact_path"]
    assert cell["artifact_path"].endswith("_qmt.py")
    raw = (out / cell["artifact_path"]).read_bytes()
    text = raw.decode("gbk")
    assert text.splitlines()[0] == "#coding:gbk"
    assert "_QS_QMT_INSTR_SNAP_PATH = ''" in text
    assert "_QS_QMT_INSTR_SNAP_PAYLOAD = None" in text
    assert "import os" not in text
    assert "open(_QS_QMT_INSTR_SNAP_PATH" not in text
    by_id = {c["check_id"]: c for c in cell["checks"]}
    for cid in ("T1-CONV", "T1-QMT-GBK", "T1-QMT-PY36", "T1-QMT-D30-NOIO", "T1-QMT-API"):
        assert by_id[cid]["status"] == "PASS", cid
    assert by_id["T1-QMT-WARN-T1"]["status"] in ("WARN", "INFO")
    assert by_id["T1-QMT-REAL"]["status"] == "NOT_RUN_PENDING_T2"


def test_t1_c4b_12_qmt_gbk_fail_closed_other_cells_complete(tmp_path):
    code = (
        "def initialize(context):\n"
        "    g.name = '\U0001f600'\n\n"
        "def handle_data(context, data):\n"
        "    order_target_value('510300.SS', 10000)\n"
    )
    ctx, out = build_temp_ctx(tmp_path, "synth_qmt_emoji", code, "qmt", "out_e")
    emoji_cell = ACC.run_cell(ctx)
    assert emoji_cell["status"] == "BLOCK"
    assert emoji_cell["artifact_path"] is None
    assert emoji_cell["attribution"]["primary"] == "CONVERSION_FRAMEWORK"
    conv = next(c for c in emoji_cell["checks"] if c["check_id"] == "T1-CONV")
    assert conv["status"] == "BLOCK"
    assert "GBK_WRITE_BLOCK" in conv["rule_ids"]
    qmt_dir = out / "synth_qmt_emoji" / "qmt" / "qmt"
    assert not list(qmt_dir.glob("*_qmt.py")) if qmt_dir.exists() else True

    def runner(c: dict) -> dict:
        if c["strategy_id"] == "canslim" and c["target"] == "qmt":
            cell = copy.deepcopy(emoji_cell)
            cell["strategy_id"] = "canslim"
            cell["strategy_name"] = c["strategy_name"]
            cell["source_path"] = c["source_display"]
            cell["source_sha256"] = c["source_sha256"]
            cell["tool_strategy_id"] = c["tool_strategy_id"]
            return cell
        return fake_pass_cell(c)

    rec_mod = ACC._load_reconcile_module(REPO)
    code_exit, acc = ACC.run_acceptance(
        suite_path=SUITE_PATH,
        out_dir=tmp_path / "out_full",
        cell_runner=runner,
        repo_root=REPO,
        worktrees=[REPO],
        env={},
        reconcile_module=rec_mod,
    )
    assert code_exit == 1
    assert acc["overall"] == "T1_BLOCKED"
    assert len(acc["cells"]) == 6
    assert acc["counts"]["block"] == 1
    assert acc["counts"]["pass"] == 5
    cell = next(c for c in acc["cells"] if (c["strategy_id"], c["target"]) == ("canslim", "qmt"))
    assert cell["status"] == "BLOCK"
    assert cell["attribution"]["primary"] == "CONVERSION_FRAMEWORK"


# ---------------------------------------------------------------- T1-C4B-13


def test_t1_c4b_13_qmt_static_negative_cases():
    valid = (
        "#coding:gbk\n"
        "def init(C):\n"
        "    pass\n\n"
        "def handlebar(C):\n"
        "    x = 1\n"
    )
    raw_valid = valid.encode("gbk")
    assert ACC.check_qmt_gbk_bytes(raw_valid)["status"] == "PASS"
    assert ACC.check_qmt_py36(valid)["status"] == "PASS"
    assert ACC.check_qmt_d30_noio(valid)["status"] == "PASS"
    assert ACC.check_qmt_api(valid)["status"] == "PASS"
    # missing header
    no_header = "def init(C):\n    pass\n\ndef handlebar(C):\n    x = 1\n"
    g = ACC.check_qmt_gbk_bytes(no_header.encode("gbk"))
    assert g["status"] == "BLOCK" and "QMT-GBK-HEADER" in g["rule_ids"]
    # invalid gbk bytes
    bad_gbk = ACC.check_qmt_gbk_bytes(b"#coding:gbk\n\xff\xff\n")
    assert bad_gbk["status"] == "BLOCK"
    assert any(r.startswith("GBK_WRITE_BLOCK") for r in bad_gbk["rule_ids"])
    # 3.7+ syntax
    walrus = "#coding:gbk\ndef init(C):\n    pass\n\ndef handlebar(C):\n    if (n := 1):\n        pass\n"
    pw = ACC.check_qmt_py36(walrus)
    assert pw["status"] == "BLOCK" and "QMT-PY36-SYNTAX" in pw["rule_ids"]
    match_stmt = "#coding:gbk\ndef init(C):\n    pass\n\ndef handlebar(C):\n    match C:\n        case 1:\n            pass\n"
    pm = ACC.check_qmt_py36(match_stmt)
    assert pm["status"] == "BLOCK" and "QMT-PY36-SYNTAX" in pm["rule_ids"]
    # D-30 / no file IO negatives
    d30_cases = {
        "import_os": "#coding:gbk\nimport os\ndef init(C):\n    pass\ndef handlebar(C):\n    x = 1\n",
        "open_call": "#coding:gbk\ndef init(C):\n    pass\ndef handlebar(C):\n    open('x.txt')\n",
        "read_text": "#coding:gbk\ndef init(C):\n    pass\ndef handlebar(C):\n    p.read_text()\n",
        "snap_path": "#coding:gbk\n_QS_QMT_INSTR_SNAP_PATH = 'D:/data/x.json'\ndef init(C):\n    pass\ndef handlebar(C):\n    x = 1\n",
        "snap_payload": "#coding:gbk\n_QS_QMT_INSTR_SNAP_PAYLOAD = b'x'\ndef init(C):\n    pass\ndef handlebar(C):\n    x = 1\n",
        "prod_string": "#coding:gbk\ndef init(C):\n    pass\ndef handlebar(C):\n    x = 'miniQMT策略实盘/x'\n",
        "snap_open": "#coding:gbk\ndef init(C):\n    pass\ndef handlebar(C):\n    open(_QS_QMT_INSTR_SNAP_PATH)\n",
    }
    expected_rule = {
        "import_os": "QMT-FILE-IO-OS-IMPORT",
        "open_call": "QMT-FILE-IO-OPEN",
        "read_text": "QMT-FILE-IO-PATHLIB",
        "snap_path": "QMT-D30-PATH",
        "snap_payload": "QMT-D30-PAYLOAD",
        "prod_string": "QMT-D30-PROD-PATH",
        "snap_open": "QMT-FILE-IO-SNAP-OPEN",
    }
    for name, code in d30_cases.items():
        res = ACC.check_qmt_d30_noio(code)
        assert res["status"] == "BLOCK", name
        assert expected_rule[name] in res["rule_ids"], (name, res["rule_ids"])
    # non-whitelist API call
    non_wl = "#coding:gbk\ndef init(C):\n    pass\ndef handlebar(C):\n    foo_bar(C)\n"
    api = ACC.check_qmt_api(non_wl)
    assert api["status"] == "BLOCK"
    assert "QMT-API-WHITELIST" in api["rule_ids"]


# ---------------------------------------------------------------- T1-C4B-14


def test_t1_c4b_14_shadow_safe_adapter_env_params_and_restore(tmp_path, monkeypatch):
    suite = base_suite()
    sdir = make_slice(tmp_path, suite)
    slice_meta = ACC.validate_shadow_slice(str(sdir), suite, REPO, [REPO], {})
    suite_mod = copy.deepcopy(suite)
    suite_mod["capital"] = "123456"
    suite_mod["match_price_mode"] = "open"
    suite_mod["engine_profile"] = "custom-profile"
    out_root = tmp_path / "t1"
    entry = next(s for s in suite["strategies"] if s["id"] == "canslim")
    ctx = ACC.build_cell_ctx(
        suite_mod, entry, "ptrade", out_root, REPO, slice_meta,
        worktrees=[REPO], env={},
    )
    cell_dir = out_root / "canslim" / "ptrade"
    cell_dir.mkdir(parents=True, exist_ok=True)
    artifact = cell_dir / "artifact.py"
    artifact.write_text("x = 1\n", encoding="utf-8")

    calls: list[dict] = []

    def fake_exec(input_doc, env, cwd, input_file, timeout):
        calls.append({"doc": dict(input_doc), "env": dict(env), "cwd": Path(cwd), "input_file": Path(input_file), "timeout": timeout})
        out_dir = Path(input_doc["out_root"]) / "output" / "backtest_results"
        out_dir.mkdir(parents=True, exist_ok=True)
        write_csv_sig(
            out_dir / "daily_stats.csv",
            ["date", "total_asset", "cash", "market_value", "benchmark", "daily_return", "positions"],
            [["2026-07-01", "100000", "50000", "50000", "100", "0", "1"]],
        )
        write_csv_sig(
            out_dir / "trades.csv",
            ["datetime", "code", "action", "volume", "price", "commission", "tax", "pnl", "amount"],
            [["2026-07-01 09:35:00", "510300.SH", "buy", "100", "4.000", "5.0", "0", "0", "400"]],
        )
        return {"returncode": 0, "stdout": f"结果导出: {out_dir}\n".encode("utf-8"), "stderr": b""}

    monkeypatch.setattr(ACC, "_execute_shadow_worker", fake_exec)
    from quantstudio.strategy_compiler.validators import compare_roundtrip as cr
    orig_run_engine = cr._run_engine
    result = ACC._run_shadow_cell(ctx, cell_dir, artifact)
    assert cr._run_engine is orig_run_engine
    assert result["status"] == "PASS"
    assert len(calls) == 2
    for call in calls:
        doc = call["doc"]
        assert doc["capital"] == 123456
        assert doc["match_price_mode"] == "open"
        assert doc["engine_profile"] == "custom-profile"
        assert Path(doc["db_path"]).resolve() == Path(slice_meta["db_path"]).resolve()
        assert Path(doc["slice_dir"]).resolve() == sdir.resolve()
        assert Path(doc["out_root"]).resolve().is_relative_to(out_root.resolve())
        env = call["env"]
        assert env["QUANTSTUDIO_DATA_ROOT"] == str(sdir.resolve())
        assert env["PYTHONDONTWRITEBYTECODE"] == "1"
        assert env["PYTHONHASHSEED"] == "0"
        assert str(REPO) in env["PYTHONPATH"]
        assert call["cwd"].is_dir()
        assert not (call["cwd"] / "data").exists()
    assert (cell_dir / "shadow" / "compare_result.json").is_file()
    assert (cell_dir / "shadow" / "original" / "exports" / "daily_stats.csv").is_file()
    tables = result["tables"]
    assert tables["trades_compare"][0]["match_status"] == "MATCH"
    assert tables["nav_diff"][0]["status"] == "MATCH"
    compare_json = (cell_dir / "shadow" / "compare_result.json").read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:[\\/]", compare_json)
    # source sentinels: no default runner / compare_roundtrip.main invocation
    src_text = ACC_PATH.read_text(encoding="utf-8")
    assert "compare_roundtrip.main" not in src_text
    assert '"-m", "quantstudio.backtest.run_ptrade_strategy"' not in src_text

    # slice db path equal to repo default data/quantstudio.db -> hard refuse (no worker call)
    bad_meta = dict(slice_meta)
    bad_meta["db_path"] = REPO / "data" / "quantstudio.db"
    bad_calls = []
    monkeypatch.setattr(ACC, "_execute_shadow_worker", lambda *a, **k: bad_calls.append(1))
    with pytest.raises(ACC.ShadowSafetyError):
        ACC._run_shadow_cell(ctx, cell_dir, artifact, None) if False else ACC._shadow_safety_check(
            bad_meta, bad_meta["db_path"], out_root, out_root, REPO, [REPO], {}
        )
    assert bad_calls == []


def test_t1_c4b_14_shadow_engine_worker_uses_suite_params(tmp_path, monkeypatch, capsys):
    suite = base_suite()
    sdir = make_slice(tmp_path, suite)
    t1_root = tmp_path / "t1_root"
    out_root = t1_root / "_work" / "shadow_runs" / "orig" / "root"
    out_root.mkdir(parents=True, exist_ok=True)
    input_file = tmp_path / "shadow_input.json"
    doc = {
        "strategy_path": str(REPO / "quantstudio/backtest/strategies/CANSLIM突破成长选股策略.py"),
        "start": "2026-07-01", "end": "2026-07-31", "profile": "custom-profile",
        "db_path": str(sdir / "quantstudio.db"), "slice_dir": str(sdir),
        "out_root": str(out_root), "t1_root": str(t1_root),
        "capital": 123456, "match_price_mode": "open", "engine_profile": "custom-profile",
        "costs": copy.deepcopy(suite["costs"]),
        "slippage": suite["slippage"],
        "benchmark": suite["benchmark"],
        "currency": suite["currency"],
        "decision_precision": suite["decision_precision"],
        "metric_rules": copy.deepcopy(suite["metric_rules"]),
        "forbidden_data_paths": [str(REPO / "data"), str(REPO / "data" / "quantstudio.db")],
    }
    write_lf(input_file, json.dumps(doc, ensure_ascii=False, indent=2))
    import quantstudio.backtest.run_ptrade_strategy as rps
    captured = {}
    orig_root = rps.ROOT

    def fake_run_backtest(strategy_path, start, end, **kwargs):
        captured.update({"strategy_path": strategy_path, "start": start, "end": end,
                         "kwargs": kwargs, "root_at_call": rps.ROOT})
        output_dir = out_root / "output" / "backtest_results"
        output_dir.mkdir(parents=True, exist_ok=True)
        engine = types.SimpleNamespace(cost=kwargs["cost"])
        return types.SimpleNamespace(), output_dir, engine

    monkeypatch.setattr(rps, "run_backtest", fake_run_backtest)
    try:
        rc = ACC._shadow_engine_main(input_file)
    finally:
        rps.ROOT = orig_root
    assert rc == 0
    kw = captured["kwargs"]
    assert kw["coexistence"] is False
    assert kw["capital"] == 123456
    assert kw["match_price_mode"] == "open"
    assert kw["engine_profile"] == "custom-profile"
    assert kw["wait_callback"] is None
    assert kw["cost"].commission_rate == 0.00035
    assert kw["cost"].min_commission == 5.0
    assert kw["cost"].stamp_tax_rate == 0.001
    assert kw["cost"].transfer_fee_rate == 0.00001
    assert kw["cost"].slippage_rate == 0.0
    assert Path(kw["db_path"]).resolve() == (sdir / "quantstudio.db").resolve()
    assert Path(captured["root_at_call"]).resolve() == out_root.resolve()
    out = capsys.readouterr().out
    assert "结果导出:" in out


# ---------------------------------------------------------------- T1-C4B-15


def test_t1_c4b_15_shadow_table_derivation_cases(tmp_path):
    header_t = ["datetime", "code", "action", "volume", "price", "commission", "tax", "pnl", "amount"]
    rows_t = [["2026-07-01 09:35:00", "510300.SH", "buy", "100", "4.000", "5.0", "0", "0", "400"]]
    header_d = ["date", "total_asset", "cash", "market_value", "benchmark", "daily_return", "positions"]
    rows_d = [["2026-07-01", "100000", "50000", "50000", "100", "0", "1"]]

    def build(tag, *, trades_conv=None, daily_rows=None, daily_header=None):
        base = tmp_path / tag
        o = base / "orig"
        c = base / "conv"
        write_csv_sig(o / "trades.csv", header_t, rows_t)
        write_csv_sig(c / "trades.csv", header_t, trades_conv if trades_conv is not None else rows_t)
        write_csv_sig(o / "daily_stats.csv", daily_header or header_d, rows_d)
        write_csv_sig(c / "daily_stats.csv", daily_header or header_d,
                      daily_rows if daily_rows is not None else rows_d)
        return ACC.derive_shadow_tables("tech_etf", o, c)

    same = build("same")
    assert all(r["match_status"] == "MATCH" for r in same["trades_compare"])
    assert all(r["status"] == "MATCH" for r in same["nav_diff"])
    assert same["nav_diff"][0]["diff"] == "0"
    assert same["nav_diff"][0]["diff_pp"] == "0"
    assert all(r["status"] == "MATCH" for r in same["position_diff"])
    assert same["position_diff"][0]["positions_summary_match"] == "MATCH"

    price_diff = build("price_diff", trades_conv=[["2026-07-01 09:35:00", "510300.SH", "buy", "100", "4.001", "5.0", "0", "0", "400"]])
    assert price_diff["trades_compare"][0]["match_status"] == "MISMATCH"
    assert "price" in price_diff["trades_compare"][0]["fields_diff"]

    missing_row = build("missing_row", trades_conv=[])
    assert missing_row["trades_compare"][0]["match_status"] == "MISMATCH"
    assert missing_row["trades_compare"][0]["fields_diff"] == "ROW_MISSING"

    missing_positions = build("missing_positions", daily_header=header_d[:-1])
    assert missing_positions["nav_diff"][0]["status"] == "UNKNOWN"
    assert missing_positions["nav_diff"][0]["positions_diff"] == "UNKNOWN"
    assert missing_positions["position_diff"][0]["status"] == "UNKNOWN"
    assert missing_positions["position_diff"][0]["positions_summary_match"] == "UNKNOWN"


# ---------------------------------------------------------------- T1-C4B-16 + E4 extras


def test_t1_c4b_16_c4a_contract_linkage_and_evaluate_w5_not_called(tmp_path):
    rec_mod = ACC._load_reconcile_module(REPO)
    suite = base_suite()
    assert rec_mod._validate_suite(suite) == []
    assert rec_mod._strategy_entry(suite, "tech_etf")["id"] == "tech_etf"
    assert callable(rec_mod.extract_tech_etf_log)
    with pytest.raises(ACC.InputError) as exc:
        ACC._require_reconcile_interface(types.SimpleNamespace())
    assert "C4A_INTERFACE_MISSING" in str(exc.value)
    with pytest.raises(ACC.InputError) as exc2:
        ACC.run_acceptance(
            suite_path=SUITE_PATH, out_dir=tmp_path / "out",
            reconcile_module=types.SimpleNamespace(), repo_root=REPO,
            worktrees=[REPO], env={},
        )
    assert "C4A_INTERFACE_MISSING" in str(exc2.value)
    src = ACC_PATH.read_text(encoding="utf-8")
    assert "evaluate_w5(" not in src
    assert "w5_platform_reconcile.main" not in src


def test_t1_c4b_extra_e4_worker_crash_env_error_exit3_other_five_complete(tmp_path):
    suite = base_suite()
    entry = next(s for s in suite["strategies"] if s["id"] == "canslim")
    out = tmp_path / "out_crash"

    def runner(ctx: dict) -> dict:
        if (ctx["strategy_id"], ctx["target"]) == ("canslim", "ptrade"):
            bad_ctx = dict(ctx)
            bad_ctx["python_executable"] = str(tmp_path / "no_such_python_executable.exe")
            return ACC.run_cell(bad_ctx)
        return fake_pass_cell(ctx)

    rec_mod = ACC._load_reconcile_module(REPO)
    code, acc = ACC.run_acceptance(
        suite_path=SUITE_PATH, out_dir=out, cell_runner=runner,
        repo_root=REPO, worktrees=[REPO], env={}, reconcile_module=rec_mod,
    )
    assert code == 3
    assert acc["overall"] == "T1_PARTIAL"
    assert acc["counts"]["env_error"] == 1
    assert acc["counts"]["pass"] == 5
    assert len(acc["cells"]) == 6
    cell = next(c for c in acc["cells"] if (c["strategy_id"], c["target"]) == ("canslim", "ptrade"))
    assert cell["status"] == "ENV_ERROR"
    env_check = next(c for c in cell["checks"] if c["check_id"] == "T1-ENV")
    assert env_check["status"] == "ENV_ERROR"
    for other in acc["cells"]:
        if other is not cell:
            assert other["status"] == "PASS"


def test_t1_c4b_extra_e4_conversion_block_shadow_status_skipped(tmp_path):
    code, acc, _out = run_fake_acceptance(
        tmp_path, {("canslim", "ptrade"): _blocked_ptrade_cell}
    )
    assert code == 1
    cell = next(c for c in acc["cells"] if (c["strategy_id"], c["target"]) == ("canslim", "ptrade"))
    assert cell["status"] == "BLOCK"
    assert cell["shadow"]["status"] == "SKIPPED_CONVERSION_BLOCK"


# ---------------------------------------------------------------- T1-C4B-17..21 (HTML/JSON report)


def test_t1_c4b_17_html_seven_sections_structure():
    acc, tables = REPORT.build_sample_acceptance(), REPORT.build_sample_tables()
    html, report = REPORT.render_report(acc, tables, rendered_at="2026-12-30T00:00:00Z")
    assert REPORT.detect_issues(html) == []
    assert html.startswith("<!DOCTYPE html>")
    assert '<html lang="zh-CN">' in html
    assert '<meta charset="utf-8">' in html
    assert "<style>" in html and "</style>" in html
    assert 'id="conclusion-card"' in html
    for sec_id in REPORT.SECTION_IDS:
        assert f'id="{sec_id}"' in html
    for title in REPORT.SECTION_TITLES:
        assert html.count(title) == 1, title
    assert "QMT 真平台未运行（待 T2）" in html
    pairs = re.findall(r'data-strategy="([^"]+)"\s+data-target="([^"]+)"\s+data-status="([^"]+)"', html)
    assert [(a, b) for a, b, _ in pairs] == list(REPORT.EXPECTED_CELL_PAIRS)
    for forbidden in DISALLOWED:
        assert forbidden not in html
    assert "default-src 'none'" in html
    assert len(report["sections"]) == 7
    assert len(report["cells"]) == 6


def test_t1_c4b_18_html_and_json_full_field_escaping():
    acc = REPORT.build_sample_acceptance()
    tables = REPORT.build_sample_tables()
    payload = (
        " <script>alert(1)</script> \"><img src=x onerror=alert(1)> "
        "javascript:alert(1) </style><script> ' onmouseover=alert(1) &"
    )
    protected_keys = {
        "schema_version", "overall", "exit_code", "strategy_id", "target",
        "status", "window", "label", "formal_w5_pass", "t1_stages",
    }

    def inject(obj, key=None):
        if isinstance(obj, dict):
            return {k: inject(v, k) for k, v in obj.items()}
        if isinstance(obj, list):
            return [inject(x, key) for x in obj]
        if isinstance(obj, str) and key not in protected_keys:
            return obj + payload
        return obj

    injected = inject(acc)
    html, report = REPORT.render_report(injected, tables, rendered_at="2026-12-30T00:00:00Z")
    for raw in (
        "<script>alert(1)</script>",
        "\"><img src=x onerror=alert(1)>",
        "javascript:alert(1)",
        "</style><script>",
        "' onmouseover=alert(1)",
    ):
        assert raw not in html
    assert "&lt;script&gt;" in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "javascript&#58;alert(1)" in html
    assert "&#x27; onmouseover=alert(1)" in html
    assert "&amp;" in html
    assert REPORT.detect_issues(html) == []
    report_text = json.dumps(report, ensure_ascii=False)
    assert "<script>" not in report_text
    assert "&lt;script&gt;" in report_text


def test_t1_c4b_19_zero_external_links_self_contained_offline(monkeypatch):
    acc, tables = REPORT.build_sample_acceptance(), REPORT.build_sample_tables()

    def _no_socket(*args, **kwargs):
        raise AssertionError("network access attempted during offline render")

    monkeypatch.setattr(socket, "socket", _no_socket)
    html, _report = REPORT.render_report(acc, tables, rendered_at="2026-12-30T00:00:00Z")
    lowered = html.lower()
    for bad in ("<script", "<link", "<iframe", "<object", "<embed", "<form", "@import",
                "url(http", "fetch(", "xmlhttprequest", "http://", "https://"):
        assert bad not in lowered, bad
    assert "default-src 'none'" in html
    assert "Content-Security-Policy" in html
    assert "<style>" in html and "<svg" not in html  # sample nav rows empty -> no fake curve
    assert REPORT.detect_issues(html) == []


def test_t1_c4b_20_sample_check_cli_and_falsifiable_detector(tmp_path):
    html_path = tmp_path / "sample.html"
    json_path = tmp_path / "sample_report.json"
    res = run_report_cli([
        "--sample-check", "--out", str(html_path), "--json-out", str(json_path),
    ])
    assert res.returncode == 0, res.stderr
    html = html_path.read_text(encoding="utf-8")
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert "&lt;script&gt;" in html
    assert "&lt;img" in html
    assert html.count('data-strategy="') == 6
    assert REPORT.detect_issues(html) == []
    for forbidden in DISALLOWED:
        assert forbidden not in html
        assert forbidden not in json.dumps(report, ensure_ascii=False)
    # falsifiability: injecting script/link/external url makes detector fail
    bad_script = html.replace("</h1>", "<script>alert(1)</script></h1>", 1)
    assert REPORT.detect_issues(bad_script)
    bad_link = html.replace("</head>", '<link rel="stylesheet" href="https://x"><style>@import url(https://y);</style></head>', 1)
    assert REPORT.detect_issues(bad_link)
    bad_csp = html.replace("default-src 'none'", "default-src *")
    assert REPORT.detect_issues(bad_csp)
    assert len(REPORT.detect_issues(html.replace('QMT 真平台未运行（待 T2）', ""))) > 0


def test_t1_c4b_21_render_determinism_and_json_schema():
    acc, tables = REPORT.build_sample_acceptance(), REPORT.build_sample_tables()
    html1, report1 = REPORT.render_report(acc, tables, rendered_at="2026-12-30T00:00:00Z")
    html2, report2 = REPORT.render_report(acc, tables, rendered_at="2026-12-30T00:00:00Z")
    assert html1 == html2
    assert json.dumps(report1, ensure_ascii=False, sort_keys=True) == json.dumps(
        report2, ensure_ascii=False, sort_keys=True
    )
    assert report1["schema_version"] == "item172_t1_report_v1"
    assert report1["tool_version"] == "item172-c4b-report-v1"
    assert len(report1["sections"]) == 7
    assert len(report1["cells"]) == 6
    assert report1["counts"] == acc["counts"]
    assert report1["generated_at"] == "2026-12-30T00:00:00Z"
    assert report1["overall"] == acc["overall"]
    assert report1["exit_code"] == acc["exit_code"]
    assert report1.get("source_acceptance_note") == "渲染源为占位版 acceptance.json；最终版哈希见 evidence/MANIFEST-SHA256.txt"
    assert set(report1["disclosures"]) >= {
        "not_formal_w5_advisory", "qmt_real_status", "t1_shadow_scope",
        "t1_a_scope", "t1_b_scope", "errata3_basis",
    }


# ---------------------------------------------------------------- T1-C4B-22/23 (C4a errata regressions)


def test_t1_c4b_22_errata3_metric_rules_identity_fail_closed():
    from quantstudio.strategy_compiler.validators import w5_acceptance as wa
    from tests.item172_c2_p0.test_w5_acceptance_formal import valid_case

    assert getattr(wa, "_FROZEN_METRIC_RULES_IDENTITY", None) == wa._canonical_rule_identity(wa.METRIC_RULES)
    # baseline object + closed_pairs -> still PASS/0
    res = wa.evaluate_w5(valid_case())
    assert res["verdict"] == "PASS" and res["exit_code"] == 0
    # both ends same non-baseline object -> UNKNOWN/2 METRIC_RULE_UNFROZEN
    case = valid_case()
    for side in ("local", "platform"):
        case[side]["metric_rules"] = {"id": "other_rules_v2"}
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN" and res["exit_code"] == 2
    assert "METRIC_RULE_UNFROZEN" in res["blocking_reasons"]
    # both ends exact METRIC_RULES_ID string -> accepted (double form)
    case = valid_case()
    for side in ("local", "platform"):
        case[side]["metric_rules"] = "qs_w5_metric_rules_v1"
        case[side]["closed_pairs"] = 2
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "PASS" and res["exit_code"] == 0
    assert "METRIC_RULE_UNFROZEN" not in res["blocking_reasons"]
    # unknown string -> blocked
    case = valid_case()
    for side in ("local", "platform"):
        case[side]["metric_rules"] = "v1"
        case[side]["closed_pairs"] = 2
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN" and res["exit_code"] == 2
    assert "METRIC_RULE_UNFROZEN" in res["blocking_reasons"]
    # one end non-baseline -> UNKNOWN/2
    case = valid_case()
    case["platform"]["metric_rules"]["id"] = "other_rules_v2"
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN" and res["exit_code"] == 2
    assert "METRIC_RULE_UNFROZEN" in res["blocking_reasons"]


def test_t1_c4b_23_errata4_generated_at_cli_regression(tmp_path):
    from tests.item172_c2_p0.test_w5_platform_reconcile import make_fixture

    suite_text = SUITE_PATH.read_text(encoding="utf-8")

    def setup(root: Path) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        make_fixture(root, "tech_etf")
        write_lf(root / "suite.json", suite_text)
        return root

    def run_w5(root: Path, out_name: str, extra: list[str] | None = None):
        args = [
            sys.executable, "-B", str(W5_CLI_PATH),
            "--suite", "suite.json", "--strategy", "tech_etf",
            "--local", "local", "--platform", "platform",
            "--params", "frozen_params.json", "--out", out_name,
        ] + (extra or [])
        return subprocess.run(
            args, cwd=str(root), env=run_env(), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=120,
        )

    r1 = setup(tmp_path / "r1")
    r2 = setup(tmp_path / "r2")
    ts = "2026-12-30T00:00:00Z"
    p1 = run_w5(r1, "out", ["--generated-at", ts])
    p2 = run_w5(r2, "out", ["--generated-at", ts])
    assert p1.returncode == 0, p1.stderr
    assert p2.returncode == 0, p2.stderr
    v1 = (r1 / "out" / "verdict.json").read_bytes()
    v2 = (r2 / "out" / "verdict.json").read_bytes()
    assert v1 == v2
    assert json.loads(v1.decode("utf-8"))["generated_at"] == ts
    assert (r1 / "out" / "MANIFEST-SHA256.txt").read_bytes() == (r2 / "out" / "MANIFEST-SHA256.txt").read_bytes()
    report = (r1 / "out" / "quality_report.md").read_text(encoding="utf-8")
    assert "generated_at" in report and "审计出处时间戳" in report and "--generated-at" in report
    # default: real UTC timestamp matches regex; verdict otherwise identical
    r3 = setup(tmp_path / "r3")
    p3 = run_w5(r3, "out")
    assert p3.returncode == 0, p3.stderr
    vd = json.loads((r3 / "out" / "verdict.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", vd["generated_at"])
    vi = json.loads(v1.decode("utf-8"))
    vd_cmp = dict(vd)
    vi_cmp = dict(vi)
    vd_cmp.pop("generated_at")
    vi_cmp.pop("generated_at")
    vd_cmp.pop("command", None)
    vi_cmp.pop("command", None)
    assert vd_cmp == vi_cmp
    # judgment fields identical with or without injected timestamp
    for key in ("verdict", "exit_code", "formal_w5", "dimensions", "blocking_reasons"):
        assert vd[key] == vi[key], key
    # invalid values -> exit 3, no half-written output
    for bad in ("2026-12-30T00:00:00", "not-a-date", "2026-02-30T00:00:00Z"):
        rb = setup(tmp_path / ("bad_" + re.sub(r"[^A-Za-z0-9]", "_", bad)))
        pb = run_w5(rb, "out_bad", ["--generated-at", bad])
        assert pb.returncode == 3, (bad, pb.stderr)
        assert not (rb / "out_bad").exists()
        assert "Traceback" not in pb.stderr


# ---------------------------------------------------------------- T1-C4B-24 (E-3 renames + anchors + docs)


def _git_show_head(rel: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-C", str(REPO), "show", f"HEAD:{rel}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.replace("\r\n", "\n")


def test_t1_c4b_24_e3_renames_anchors_and_docs_closure():
    # 1) tests/test_qmt_instrument_snapshot.py: only function rename vs HEAD
    rel_snap = "tests/test_qmt_instrument_snapshot.py"
    current = (REPO / rel_snap).read_text(encoding="utf-8").replace("\r\n", "\n")
    baseline = _git_show_head(rel_snap)
    assert "def test_broken_read_failure_directory_path" not in current
    assert current.count("def test_broken_read_failure_payload_not_bytes") == 1
    assert current == baseline.replace(
        "def test_broken_read_failure_directory_path",
        "def test_broken_read_failure_payload_not_bytes",
    )
    # 2) parity test file: HEAD 65e2e21e 已含 C4b 新函数名；以 HEAD 当前名称做等价比较
    rel_par = "tests/item172_c2_p0/test_three_end_parity_and_drift_meta.py"
    cur_par = (REPO / rel_par).read_text(encoding="utf-8").replace("\r\n", "\n")
    base_par = _git_show_head(rel_par)
    assert "def test_three_end_w5_behavior_parity_gap_xfail" not in cur_par
    assert "def test_three_end_w5_behavior_parity_gap_xfail" not in base_par
    assert cur_par.count("def test_three_end_w5_behavior_parity_gap_closed") == 1
    assert base_par.count("def test_three_end_w5_behavior_parity_gap_closed") == 1

    def fn_dump(src: str, name: str) -> str:
        tree = ast.parse(src)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
        fn.name = "NORMALIZED"
        return ast.dump(fn, include_attributes=False)

    assert fn_dump(cur_par, "test_three_end_w5_behavior_parity_gap_closed") == fn_dump(
        base_par, "test_three_end_w5_behavior_parity_gap_closed"
    )
    # 3) spec.md anchors and final line number 281 (computed from final spec)
    spec_raw = SPEC_DOC.read_bytes()
    assert not spec_raw.startswith(b"\xef\xbb\xbf") and b"\r" not in spec_raw
    spec_lines = spec_raw.decode("utf-8").splitlines()
    assert spec_lines[13] == "### 0.1 强制记录字段"
    assert spec_lines[14] == ""
    idx_02 = spec_lines.index("### 0.2 变更台账")
    assert spec_lines[idx_02 - 1] == ""
    new_stock_line = next(i for i, line in enumerate(spec_lines, 1)
                          if "新股" in line and "上市日缺失" in line)
    assert new_stock_line == 281
    m = re.search(r"_SPEC_V100_TO_V101_LINE\s*=\s*\{271:\s*(\d+)\}", cur_par)
    assert m is not None
    assert int(m.group(1)) == new_stock_line
    assert "新股" in spec_lines[int(m.group(1)) - 1]
    assert "上市日缺失" in spec_lines[int(m.group(1)) - 1]
    # ledger row and §5.11 C4b row enumerate full 9-file write set + audit/e6128
    ledger_row = next(line for line in spec_lines if "`v1.0.2（勘误回填）`" in line)
    assert AUDIT_SHA in ledger_row and "e6128" in ledger_row
    assert "w5_acceptance.py:294-295" in ledger_row
    c4b_row = next(line for line in spec_lines if "`C4b`（T1 编排 + 7 段中文 HTML 报告" in line)
    assert AUDIT_SHA in c4b_row and "e6128" in c4b_row
    for rel in WRITESET_9:
        assert rel in ledger_row, rel
        assert rel in c4b_row, rel
    # 4) inventory doc: U-CONV-19 refreshed, U-CONV-26 appended
    list_raw = LIST_DOC.read_bytes()
    assert not list_raw.startswith(b"\xef\xbb\xbf") and b"\r" not in list_raw
    list_lines = list_raw.decode("utf-8").splitlines()
    u19 = next(line for line in list_lines if line.startswith("| `U-CONV-19` |"))
    assert "IMPLEMENTED（91d2ce49" in u19
    assert "07a795f5" in u19 and "f58f57c9" in u19
    assert "item172-e5974-c4a-impl-20261230" in u19
    u26 = next(line for line in list_lines if line.startswith("| `U-CONV-26` |"))
    assert "e6128" in u26 and AUDIT_SHA in u26 and "91d2ce49" in u26
    assert "D:\\orca\\QuantStudio\\item172-c4b-report" in u26
    for rel in WRITESET_9:
        assert rel in u26, rel
    assert "C1–C4" in u26 and "E1–E5" in u26
    # 5) no active test definition still uses the old names
    for path in sorted((REPO / "tests").rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        assert not re.search(r"^\s*def\s+test_broken_read_failure_directory_path\b", text, re.M), path
        assert not re.search(r"^\s*def\s+test_three_end_w5_behavior_parity_gap_xfail\b", text, re.M), path
    # 6) sample-check display evidence also exercises the synthetic label
    assert P0_LABEL == "P0_SYNTHETIC_SMOKE" and P0_CAVEAT.startswith("仅作工程冒烟")


# ---------------------------------------------------------------- T1-C4B-25 (redline/credentials/read-only)


_RULES = {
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


def scan_rules(paths: list[Path]) -> dict[str, int]:
    counts = {k: 0 for k in _RULES}
    for p in paths:
        text = p.read_bytes().decode("utf-8", "replace")
        for k, rx in _RULES.items():
            counts[k] += len(rx.findall(text))
    return counts


def test_t1_c4b_25_redline_writeset_credentials_readonly(tmp_path):
    proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=false", "-C", str(REPO),
         "status", "--porcelain=v1", "-uall"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0
    changed = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        changed.append(path)
    # e6917 总控裁定回派：彻底删除并集，改为严格互斥分批校验（零放宽）
    # 未提交变更集合必须为空，或严格属于单一合法批次写集的子集，跨批混改必拦
    changed_set = set(changed)
    _assert_exclusive_batch_writeset(changed_set)
    # 红线（不因“干净树 allowed”而削弱）：本批不得改动禁碰路径的已跟踪/未跟踪文件
    forbidden_prefixes = (
        "quantstudio/backtest/strategies/",
        "ptrade/",
    )
    forbidden_exact = {
        "config/item172_test_suite.json",
        "scripts/item172_acceptance_report.py",
        "scripts/w5_platform_reconcile.py",
        "quantstudio/strategy_compiler/render_qmt.py",
        "quantstudio/strategy_compiler/render.py",
        "quantstudio/strategy_compiler/validators/validate_ptrade_portability.py",
        "quantstudio/backtest/backtest_engine.py",
        "quantstudio/backtest/ptrade_metrics.py",
        "tests/test_qmt_instrument_snapshot.py",
        "tests/item172_c2_p0/test_three_end_parity_and_drift_meta.py",
    }
    diff_proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=false", "-C", str(REPO),
         "diff", "--name-only", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert diff_proc.returncode == 0
    changed_vs_head = [p for p in diff_proc.stdout.splitlines() if p.strip()]
    union_set = set(changed) | set(changed_vs_head)
    _assert_exclusive_batch_writeset(union_set)
    t2_set = set(T2_UNIFIED_FIX_WRITESET)
    for path in changed + changed_vs_head:
        assert path not in forbidden_exact, path
        assert not path.startswith(forbidden_prefixes), path
        if path != "scripts/item172_conversion_acceptance.py":
            assert not (path.startswith("scripts/item172_") and path.endswith(".py")), path
        assert not path.endswith(".rs"), path
        if path == "quantstudio/strategy_compiler/source_import_qmt.py":
            assert union_set <= t2_set, path
            assert any(tuple(ws) == tuple(T2_UNIFIED_FIX_WRITESET)
                       for ws in ALLOWED_EXCLUSIVE_BATCHES), path
        else:
            assert "source_import_qmt" not in path, path
        assert "render_qmt" not in path, path
        if path != "quantstudio/backtest/ptrade_api.py":
            assert "backtest_engine" not in path and "ptrade_api" not in path and "ptrade_metrics" not in path, path
    for path in changed:
        assert "__pycache__" not in path and not path.endswith(".pyc") and ".pytest_cache" not in path
    # no pycache under the new/edited code areas
    for area in (REPO / "scripts", REPO / "tests" / "item172_c2_p0",
                 REPO / "quantstudio" / "strategy_compiler",
                 REPO / "quantstudio" / "strategy_compiler" / "validators"):
        for p in area.rglob("*"):
            assert p.name != "__pycache__" and p.suffix != ".pyc", p
    # E2 reference accuracy (errata #3 basis): never the wrong subsection cite
    errata_ref = "w5_acceptance.py:294-295"
    wrong_ref = "\u00a7" + "4.1"
    assert errata_ref in ACC_PATH.read_text(encoding="utf-8")
    assert errata_ref in REPORT_PATH.read_text(encoding="utf-8")
    assert errata_ref in (REPO / "quantstudio/strategy_compiler/validators/w5_acceptance.py").read_text(encoding="utf-8")
    assert wrong_ref not in ACC_PATH.read_text(encoding="utf-8")
    assert wrong_ref not in REPORT_PATH.read_text(encoding="utf-8")
    # E5 QMT validator path accurate
    assert "portability_rules.py" in ACC_PATH.read_text(encoding="utf-8")
    # generated output has no absolute system paths / forbidden claims; inputs untouched
    suite_before = sha256_bytes(SUITE_PATH.read_bytes())
    src_before = {
        s["source_path"]: sha256_bytes((REPO / s["source_path"]).read_bytes())
        for s in base_suite()["strategies"]
    }
    impl_before = {
        rel: sha256_bytes((REPO / rel).read_bytes())
        for rel in ("quantstudio/strategy_compiler/source_import.py",
                    "quantstudio/strategy_compiler/source_import_qmt.py",
                    "quantstudio/strategy_compiler/py35_syntax.py")
    }
    code, acc, out = run_fake_acceptance(tmp_path)
    assert code == 0
    for rel in ("00_summary/acceptance.json", "01_T1_主人可视化验收包.html",
                "00_summary/acceptance_report.json"):
        text = (out / rel).read_text(encoding="utf-8")
        assert not re.search(r"[A-Za-z]:[\\/]", text), rel
        for forbidden in DISALLOWED:
            assert forbidden not in text, (rel, forbidden)
    assert sha256_bytes(SUITE_PATH.read_bytes()) == suite_before
    for rel, sha in src_before.items():
        assert sha256_bytes((REPO / rel).read_bytes()) == sha
    for rel, sha in impl_before.items():
        assert sha256_bytes((REPO / rel).read_bytes()) == sha, rel
    # R1-R15 scan on new files + generated evidence text（含本批新增/改动文件，强化红线）
    scan_paths = [ACC_PATH, REPORT_PATH, Path(__file__),
                  REPO / "tests/item172_c2_p0/test_item172_t1b_hardening.py",
                  REPO / "tests/item172_c2_p0/test_item172_t2_unified_fix.py",
                  REPO / "quantstudio/backtest/ptrade_api.py",
                  REPO / "quantstudio/strategy_compiler/py35_syntax.py",
                  REPO / "quantstudio/strategy_compiler/source_import.py",
                  REPO / "quantstudio/strategy_compiler/source_import_qmt.py",
                  SPEC_DOC, LIST_DOC]
    scan_paths.extend(p for p in out.rglob("*") if p.is_file() and p.suffix in (".json", ".html", ".csv", ".md", ".txt"))
    counts = scan_rules(scan_paths)
    assert sum(counts.values()) == 0, counts
    # synthetic label semantics
    assert P0_LABEL == "P0_SYNTHETIC_SMOKE"
    assert REPORT.build_sample_acceptance()["formal_w5_pass"] is False
    assert acc["formal_w5_pass"] is False


# ---------------------------------------------------------------- T2 统一修复批门禁（E1/E2/E19）
# [SDD-SYNC: v1.0.5 SPEC-CONV-QMT-VIEW-001 SPEC-CONV-FILTER-BATCH-001 SPEC-CONV-FILTER-ONLY-001]


def _t2_pollution_paths():
    return {
        "P1": "quantstudio/backtest/providers/duckdb_data_access.py",
        "P2": "scripts/item172_conversion_acceptance.py",
        "P3": "tests/item172_c2_p0/test_t1b_fidelity_merged.py",
        "P4": "tests/item172_c2_p0/fixtures/t1b_fidelity_merged/dirty_slices.json",
        "P5": "tests/item172_c2_p0/test_t1b_tail_fix.py",
        "P6": "tests/item172_c2_p0/test_item172_t1b_hardening.py",
        "P7": "quantstudio/backtest/ptrade_api.py",
        "P8": "quantstudio/strategy_compiler/render_qmt.py",
        "P9": "quantstudio/strategy_compiler/render.py",
        "P10": "quantstudio/backtest/strategies/sample_quantstudio.py",
        "P11": "ptrade/sample_strategy.py",
        "P12": "docs/item172-unknown-unlisted.md",
    }


def test_t2_matrix_36_mixed_batch_negatives():
    p = _t2_pollution_paths()
    a = "tests/test_ptrade_contract_compliance.py"
    b = "tests/test_m2_s2_three_end_behavior_parity.py"
    assert a in T2_UNIFIED_FIX_WRITESET and b in T2_UNIFIED_FIX_WRITESET
    s1, s2, s3 = [a], [b], [a, b]
    order_first6 = ["P1", "P4", "P2", "P6", "P3", "P5"]
    order_last6 = ["P8", "P9", "P10", "P11", "P7", "P12"]
    all12 = order_first6 + order_last6
    cases = []
    for key in all12:
        cases.append((s1, p[key]))
    for key in order_first6:
        cases.append((s3, p[key]))
    for key in all12:
        cases.append((s2, p[key]))
    for key in order_last6:
        cases.append((s3, p[key]))
    assert len(cases) == 36
    for i, (subset, bad) in enumerate(cases, 1):
        with pytest.raises(AssertionError) as excinfo:
            _assert_exclusive_batch_writeset(list(subset) + [bad])
        assert "mixed-batch" in str(excinfo.value), ("N%02d" % i, bad)


def test_t2_extra_cases_e01_to_e19():
    p = _t2_pollution_paths()
    qmt = "quantstudio/strategy_compiler/source_import_qmt.py"
    t2 = list(T2_UNIFIED_FIX_WRITESET)
    assert len(t2) == 13 and len(set(t2)) == 13
    # E01 / E02 / E03
    assert _assert_exclusive_batch_writeset(t2) is True
    assert _assert_exclusive_batch_writeset([]) is True
    assert _assert_exclusive_batch_writeset([qmt]) is True
    # E04..E09, E17: T2 + old exclusive / forbidden / unknown / ptrade_api
    for key in ("P1", "P2", "P8", "P10", "P11", "P12", "P7"):
        with pytest.raises(AssertionError) as excinfo:
            _assert_exclusive_batch_writeset(t2 + [p[key]])
        assert "mixed-batch" in str(excinfo.value), key
    # E10..E12: old batches must not carry source_import_qmt.py
    for old in (E7158_TAIL_FIX_WRITESET, E6917_FIDELITY_MERGED_WRITESET,
                T1B_HARDENING_WRITESET):
        with pytest.raises(AssertionError) as excinfo:
            _assert_exclusive_batch_writeset(list(old) + [qmt])
        assert "mixed-batch" in str(excinfo.value)
    # E13..E15: QMT mixed with old exclusive / forbidden / unknown
    for key in ("P1", "P8", "P12"):
        with pytest.raises(AssertionError) as excinfo:
            _assert_exclusive_batch_writeset([qmt, p[key]])
        assert "mixed-batch" in str(excinfo.value), key
    # E16: non-exact QMT path still rejected
    with pytest.raises(AssertionError) as excinfo:
        _assert_exclusive_batch_writeset(
            ["quantstudio/strategy_compiler/source_import_qmt_backup.py"])
    assert "mixed-batch" in str(excinfo.value)
    # E18: existing four cross-batch negative tests preserved in their files
    tail_src = (REPO / "tests/item172_c2_p0/test_t1b_tail_fix.py").read_text(encoding="utf-8")
    fid_src = (REPO / "tests/item172_c2_p0/test_t1b_fidelity_merged.py").read_text(encoding="utf-8")
    assert "def test_e7158_exclusive_batch_registration_and_cross_batch_mix_rejected" in tail_src
    assert "def test_exclusive_batch_gate_rejects_cross_batch_mix" in fid_src
    assert tail_src.count("mixed-batch") >= 1 and fid_src.count("mixed-batch") >= 1
    # E19: delivery exact equality gate + union guard
    assert _assert_delivery_exact_t2_writeset(t2) is True
    with pytest.raises(AssertionError):
        _assert_delivery_exact_t2_writeset(t2[:-1])
    with pytest.raises(AssertionError):
        _assert_delivery_exact_t2_writeset(t2 + [p["P12"]])
    with pytest.raises(AssertionError):
        _assert_exclusive_batch_writeset(set(t2) | {p["P7"]})
