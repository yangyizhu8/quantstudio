# -*- coding: utf-8 -*-
"""[SDD-SYNC: v2.1 SPEC-W4-BASE-001] W4 framework base regression (M1–M8).

Synthetic-fixture, offline, no production DuckDB/network/service dependency.

Seven independent behaviour assertions (one per M1–M7), each carrying the
cross-stage invariants I1–I6, a shared-entry three-end synthesis (CLI
subprocess / shared orchestrate_source / Web conversion child) and
single-end mutation detection. On the frozen C3 baseline the whole file is
expected to be 7/7 red for business root causes; on the candidate tree 7/7
green.
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROJECT_ROOT / "skills" / "quantstudio-strategy-compiler" / "scripts"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

ALLOWED_CHANGED = frozenset({
    "docs/m3-w4-validation-design.md",
    "tests/test_m3_w4_framework_base.py",
    "quantstudio/backtest/ptrade_metrics.py",
    "quantstudio/backtest/run_ptrade_strategy.py",
    "quantstudio/strategy_compiler/cli.py",
    "quantstudio/strategy_compiler/orchestrator.py",
    "quantstudio/strategy_compiler/validators/run_smoke_backtest.py",
    "quantstudio/strategy_compiler/validators/validate_local_strategy.py",
    "skills/quantstudio-strategy-compiler/scripts/run_optimization_study.py",
    "skills/quantstudio-strategy-compiler/scripts/run_robustness_suite.py",
})

SCHEMA_BASELINE = {
    "skills/quantstudio-strategy-compiler/schemas/robustness_report.schema.json":
        "d6690447d826067352fc922bcba83477e4685c53b58191318120a7061778c580",
    "skills/quantstudio-strategy-compiler/schemas/optimization_study_report.schema.json":
        "9e6dacfd085c17e14c68d57b984f99daa9d9b7abb0968a3dd141bcb7be38e135",
    "config/strategy_fidelity_gates.json":
        "f3fe68646b5a05b8b73a654d2712355794a0c1e5d0f4c378ef25b20d98e6a195",
}


@pytest.fixture(autouse=True)
def _isolated_runtime(monkeypatch, tmp_path):
    """Keep test runs off the production data root / export dirs."""
    data_root = tmp_path / "qs_data_root"
    for key, value in {
        "PYTHONDONTWRITEBYTECODE": "1",
        "QUANTSTUDIO_DATA_ROOT": str(data_root),
        "QS_WEB_EXPECT_ROOT": str(tmp_path / "web_expect_root"),
        "QS_FM_EXPORT_DIR": str(tmp_path / "fm_export"),
        "QS_ONDEMAND_EXPORT_DIR": str(tmp_path / "ondemand_export"),
        "QS_FM_EXPORT": "0",
        "QS_ONDEMAND_EXPORT": "0",
    }.items():
        monkeypatch.setenv(key, value)
    if "quantstudio._paths" in sys.modules:
        monkeypatch.setattr(sys.modules["quantstudio._paths"], "DATA_ROOT", data_root)
    yield


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    return _sha_bytes(Path(path).read_bytes())


def _json_sha(obj) -> str:
    return _sha_bytes(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _check(errors: list[str], cond: bool, message: str) -> None:
    if not cond:
        errors.append(message)


def _call_caught(fn, errors: list[str], label: str):
    try:
        return fn()
    except SystemExit as exc:
        return exc.code
    except Exception as exc:  # noqa: BLE001 - recorded as a test error, not a crash
        errors.append(f"{label}: unexpected {type(exc).__name__}: {exc}")
        return None


def _call_tuple(fn):
    try:
        return fn(), None
    except Exception as exc:  # noqa: BLE001 - recorded per-case by callers
        return None, exc


def _write_minimal_strategy(path: Path, name: str = "probe_strategy.py") -> Path:
    p = Path(path) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "def initialize(context):\n"
        "    pass\n"
        "\n"
        "def handle_data(context, data):\n"
        "    pass\n",
        encoding="utf-8",
    )
    return p


def _dates(n: int) -> list[str]:
    return [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-02", periods=n)]


def _write_primary_run(run_dir: Path, dates: list[str], *,
                       sem: str = "0.4.0-next_open_basket",
                       mpm: str = "next_open",
                       cost_overrides: dict | None = None) -> dict:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "strategy_file": "strategy.py",
        "strategy": "synthetic_strategy",
        "start_time": dates[0],
        "end_time": dates[-1],
        "init_capital": "100000",
        "commission_rate": "0.0003",
        "min_commission": "0.1",
        "stamp_tax_rate": "0.0",
        "transfer_fee_rate": "0.0",
        "slippage_rate": "0.0005",
        "fixed_slippage": "0.01",
        "match_price_mode": mpm,
        "engine_semantics_version": sem,
        "min_rebalance_pct": "0.005",
    }
    if cost_overrides:
        cfg.update(cost_overrides)
    pd.DataFrame([cfg]).to_csv(run_dir / "config.csv", index=False)
    nav = np.linspace(100_000.0, 120_000.0, len(dates))
    bench = np.linspace(100.0, 105.0, len(dates))
    pd.DataFrame({
        "date": dates,
        "total_asset": nav,
        "cash": 1000.0,
        "market_value": nav - 1000.0,
        "benchmark": bench,
        "positions": 5,
        "daily_return": [0.0] + list(nav[1:] / nav[:-1] - 1.0),
    }).to_csv(run_dir / "daily_stats.csv", index=False)
    pd.DataFrame({
        "datetime": [dates[0], dates[-1]],
        "code": ["000001.SZ", "000001.SZ"],
        "action": ["buy", "sell"],
        "volume": [100, 100],
        "price": [10.0, 11.0],
        "commission": [5.0, 5.0],
        "tax": [0.0, 1.0],
        "pnl": [0.0, 95.0],
        "amount": [1000.0, 1100.0],
    }).to_csv(run_dir / "trades.csv", index=False)
    pd.DataFrame({"pnl": [1.0, 2.0] * 6}).to_csv(run_dir / "round_trips.csv", index=False)
    return cfg


def _write_evidence(ws: Path, run_dir: Path, *, db_field="__absent__") -> Path:
    ev = {
        "evidence_version": "2.1",
        "strategy_id": "synthetic_strategy",
        "result_dir": str(run_dir),
        "artifacts": {
            "config_csv": {"path": str(run_dir / "config.csv"),
                           "sha256": _sha_file(run_dir / "config.csv")},
            "daily_stats_csv": {"path": str(run_dir / "daily_stats.csv"),
                                "sha256": _sha_file(run_dir / "daily_stats.csv")},
            "trades_csv": {"path": str(run_dir / "trades.csv"),
                           "sha256": _sha_file(run_dir / "trades.csv")},
        },
    }
    if db_field != "__absent__":
        ev["backtest_db_path"] = db_field
    p = Path(ws) / "user_backtest_evidence.json"
    p.write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    return p


def _make_design(path: Path) -> Path:
    design = {
        "design_version": "2.3",
        "strategy_id": "synthetic_strategy",
        "strategy_name": "synthetic_strategy",
        "confirmation_evidence": {
            "parameter_optimization_contract": {
                "confirmed": True,
                "customer_text": "SYNTHETIC APPROVAL: parameter optimization contract confirmed",
                "source": "customer_reply",
            }
        },
        "parameter_optimization_contract": {
            "enabled": True,
            "engine": "grid",
            "search_space": {"target_holdings": {"type": "int", "low": 10, "high": 11, "step": 1}},
            "inner_folds": 1,
            "n_trials": 1,
            "timeout_seconds": None,
        },
        "strategy_semantics": {"target_holdings": 10},
    }
    Path(path).write_text(json.dumps(design, ensure_ascii=False), encoding="utf-8")
    return Path(path)


def _make_r54_env(root: Path, *, sem="0.4.0-next_open_basket", mpm="next_open",
                  db_field="__absent__", cost_overrides=None) -> dict:
    root = Path(root)
    ws = root / "ws"
    run_dir = ws / "primary_run"
    dates = _dates(100)
    _write_primary_run(run_dir, dates, sem=sem, mpm=mpm, cost_overrides=cost_overrides)
    evidence = _write_evidence(ws, run_dir, db_field=db_field)
    _write_minimal_strategy(ws, "strategy.py")
    proj = root / "proj"
    (proj / "output" / "backtest_results").mkdir(parents=True, exist_ok=True)
    design = _make_design(root / "design.json")
    return {"root": root, "ws": ws, "run_dir": run_dir, "dates": dates,
            "evidence": evidence, "design": design, "proj": proj}


def _write_fake_output(out: Path, dates: list[str], *, include=("config", "daily_stats", "trades"),
                       start: str | None = None, end: str | None = None) -> None:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if "config" in include:
        pd.DataFrame([{
            "strategy_file": "strategy.py", "strategy": "synthetic_strategy",
            "start_time": start or dates[0], "end_time": end or dates[-1],
            "init_capital": "100000", "commission_rate": "0.0003",
            "min_commission": "0.1", "stamp_tax_rate": "0.0",
            "transfer_fee_rate": "0.0", "slippage_rate": "0.0005",
            "fixed_slippage": "0.01", "match_price_mode": "next_open",
            "engine_semantics_version": "0.4.0-next_open_basket",
            "min_rebalance_pct": "0.005",
        }]).to_csv(out / "config.csv", index=False)
    if "daily_stats" in include:
        nav = np.linspace(100_000.0, 120_000.0, len(dates))
        bench = np.linspace(100.0, 105.0, len(dates))
        pd.DataFrame({
            "date": dates, "total_asset": nav, "benchmark": bench,
        }).to_csv(out / "daily_stats.csv", index=False)
    if "trades" in include:
        pd.DataFrame({
            "datetime": [dates[0]], "code": ["000001.SZ"], "action": ["buy"],
            "volume": [100], "price": [10.0], "amount": [1000.0],
            "commission": [5.0], "tax": [0.0], "pnl": [0.0],
        }).to_csv(out / "trades.csv", index=False)


def _install_r54_fake(monkeypatch, tmp_path: Path, proj: Path, dates: list[str], *,
                      mode: str = "complete", out_tag: str = "real_outputs") -> list[dict]:
    import quantstudio.backtest.run_ptrade_strategy as rps

    calls: list[dict] = []
    counter = {"n": 0}
    base = Path(proj) / "output" / "backtest_results"

    def fake_run_backtest(strategy_path, start, end, **kwargs):
        counter["n"] += 1
        out = tmp_path / out_tag / f"out_{counter['n']}"
        pre = sorted(
            p.relative_to(proj).as_posix()
            for p in base.glob("*_r54_*")
        ) if base.exists() else []
        calls.append({
            "strategy_path": str(strategy_path), "start": start, "end": end,
            "kwargs": dict(kwargs), "out": str(out), "pre": pre,
        })
        is_outer = str(start) != str(dates[0])
        if mode == "raise":
            raise RuntimeError("synthetic engine fail-closed")
        if mode == "missing_outer" and is_outer:
            _write_fake_output(out, dates, include=("config", "trades"), start=start, end=end)
        else:
            _write_fake_output(out, dates, include=("config", "daily_stats", "trades"),
                               start=start, end=end)
        return SimpleNamespace(nav_history=[]), out, SimpleNamespace()

    monkeypatch.setattr(rps, "run_backtest", fake_run_backtest)
    return calls


def _read_report(ws: Path) -> tuple[Path, dict | None]:
    p = Path(ws) / "robustness" / "optimization_study_report.json"
    if not p.exists():
        return p, None
    return p, json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# M1: real run_backtest output_dir + missing artifacts fail closed (no crash)
# ---------------------------------------------------------------------------
def test_m1_r54_real_output_dir_and_missing_artifacts(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    import run_optimization_study as r54

    env = _make_r54_env(tmp_path / "valid")
    calls = _install_r54_fake(monkeypatch, tmp_path, env["proj"], env["dates"],
                              mode="complete", out_tag="m1_valid_outputs")
    rc = _call_caught(
        lambda: r54.run_study(env["design"], env["evidence"], env["ws"], env["proj"]),
        errors, "M1 valid run_study",
    )
    _check(errors, rc == 0, f"M1 valid rc expected 0 got {rc}")
    report_path, report = _read_report(env["ws"])
    _check(errors, report is not None, "M1 valid report missing")
    if report is not None:
        _check(errors, not any(c["pre"] for c in calls),
               "M1 pre-created fake *_r54_* dir/config before run_backtest")
        trials = [t for rec in report.get("outer_folds", []) for t in rec.get("trials", [])]
        _check(errors, bool(trials), "M1 no inner trial records")
        real_config_hashes = {
            _sha_file(Path(c["out"]) / "config.csv")
            for c in calls if (Path(c["out"]) / "config.csv").exists()
        }
        _check(errors, all(
            t.get("state") == "COMPLETE"
            and isinstance(t.get("objective"), (int, float))
            and t["objective"] == t["objective"]
            for t in trials
        ), f"M1 inner trials not complete/finite: {[(t.get('state'), t.get('objective')) for t in trials][:4]}")
        _check(errors, all(
            t.get("config_sha256") in real_config_hashes
            for t in trials if "config_sha256" in t
        ), "M1 trial config_sha256 not from real output_dir")
        outer = [r for r in report.get("outer_folds", [])
                 if r.get("role") == "oos" and r.get("inner_best_params")]
        _check(errors, bool(outer), "M1 no OOS fold executed")
        real_outer_dirs = {c["out"] for c in calls if c["start"] != env["dates"][0]}
        for rec in outer:
            out_dir = rec.get("oos_result_dir")
            _check(errors, out_dir in real_outer_dirs,
                   f"M1 oos_result_dir not a real output_dir: {out_dir!r}")
            if out_dir in real_outer_dirs:
                d = Path(out_dir)
                arts = rec.get("oos_artifacts") or {}
                _check(errors, arts.get("config_csv_sha256") == _sha_file(d / "config.csv"),
                       "M1 outer config hash mismatch")
                _check(errors, arts.get("daily_stats_csv_sha256") == _sha_file(d / "daily_stats.csv"),
                       "M1 outer daily_stats hash mismatch")
                _check(errors, arts.get("trades_csv_sha256") == _sha_file(d / "trades.csv"),
                       "M1 outer trades hash mismatch")
                mean = rec.get("oos_excess_mean")
                _check(errors, isinstance(mean, (int, float)) and mean == mean,
                       f"M1 outer oos_excess_mean not finite: {mean!r}")
        try:
            import jsonschema
            schema = json.loads((r54.SKILL_DIR / "schemas" / "optimization_study_report.schema.json")
                                .read_text(encoding="utf-8"))
            jsonschema.validate(report, schema)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"M1 report schema violation: {exc}")

    # Missing outer artifacts: recorded as FAILED (None), no uncaught FileNotFoundError.
    env2 = _make_r54_env(tmp_path / "missing_outer")
    calls2 = _install_r54_fake(monkeypatch, tmp_path, env2["proj"], env2["dates"],
                               mode="missing_outer", out_tag="m1_missing_outputs")
    rc2 = _call_caught(
        lambda: r54.run_study(env2["design"], env2["evidence"], env2["ws"], env2["proj"]),
        errors, "M1 missing-outer run_study",
    )
    _check(errors, rc2 == 0, f"M1 missing-outer rc expected 0 got {rc2}")
    _, report2 = _read_report(env2["ws"])
    _check(errors, report2 is not None, "M1 missing-outer report missing")
    if report2 is not None:
        _check(errors, not any(c["pre"] for c in calls2),
               "M1 missing-outer pre-created fake result dirs")
        outer2 = [r for r in report2.get("outer_folds", [])
                  if r.get("role") == "oos" and r.get("inner_best_params")]
        _check(errors, bool(outer2), "M1 missing-outer did not execute OOS fold")
        _check(errors, any(c["start"] != env2["dates"][0] for c in calls2),
               "M1 missing-outer never called engine for OOS fold")
        for rec in outer2:
            _check(errors, rec.get("oos_excess_mean") is None,
                   f"M1 missing outer should be None, got {rec.get('oos_excess_mean')!r}")
            _check(errors, rec.get("oos_result_dir") is None,
                   f"M1 missing outer oos_result_dir should be None, got {rec.get('oos_result_dir')!r}")
            _check(errors, "oos_artifacts" not in rec,
                   "M1 missing outer fabricated oos_artifacts hashes")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M2: R5.4 reuses R5.5 semantics/cost parsing + CONFIG_ERROR exit 4
# ---------------------------------------------------------------------------
def test_m2_r54_reuses_r55_parse_and_config_error(tmp_path: Path, monkeypatch, capsys):
    errors: list[str] = []
    import run_optimization_study as r54
    import run_robustness_suite as rrs

    env = _make_r54_env(tmp_path / "valid")
    calls = _install_r54_fake(monkeypatch, tmp_path, env["proj"], env["dates"], mode="complete")
    rc = _call_caught(
        lambda: r54.run_study(env["design"], env["evidence"], env["ws"], env["proj"]),
        errors, "M2 valid run_study",
    )
    _check(errors, rc == 0, f"M2 valid rc expected 0 got {rc}")
    _check(errors, bool(calls), "M2 no engine calls captured")
    for c in calls[:1]:
        kw = c["kwargs"]
        _check(errors, kw.get("match_price_mode") == "next_open",
               f"M2 match_price_mode expected next_open got {kw.get('match_price_mode')!r}")
        _check(errors, kw.get("engine_profile") == "daily-bar-v1",
               f"M2 engine_profile expected daily-bar-v1 got {kw.get('engine_profile')!r}")
        _check(errors, kw.get("rebalance_mode") == "callback_basket",
               f"M2 rebalance_mode expected callback_basket got {kw.get('rebalance_mode')!r}")
        _check(errors, kw.get("etf_t0") is False,
               f"M2 etf_t0 expected False got {kw.get('etf_t0')!r}")
        cost = kw.get("cost")
        _check(errors, cost is not None, "M2 cost expected non-None from config.csv")
        if cost is not None:
            for field, expected in (
                ("commission_rate", 0.0003), ("min_commission", 0.1),
                ("stamp_tax_rate", 0.0), ("transfer_fee_rate", 0.0),
                ("slippage_rate", 0.0005), ("fixed_slippage", 0.01),
            ):
                got = getattr(cost, field, None)
                _check(errors, got is not None and abs(float(got) - expected) < 1e-12,
                       f"M2 cost.{field} expected {expected} got {got!r}")

    # Single parse source: R5.4 must import the R5.5 helpers (not duplicate).
    p54 = getattr(r54, "_resolve_fold_engine_params", None)
    b54 = getattr(r54, "_build_trade_cost", None)
    _check(errors, p54 is rrs._resolve_fold_engine_params,
           "M2 R5.4 _resolve_fold_engine_params not reused from R5.5")
    _check(errors, b54 is rrs._build_trade_cost,
           "M2 R5.4 _build_trade_cost not reused from R5.5")
    if p54 is not None and b54 is not None:
        cfg_row = rrs._read_config_row(env["run_dir"] / "config.csv")
        _check(errors, p54(cfg_row) == rrs._resolve_fold_engine_params(cfg_row),
               "M2 resolved semantics/cost differ between R5.4 and R5.5")

    # Unsupported semantics and non-finite cost -> CONFIG_ERROR exit 4, no report.
    bad_cases = [
        ("bad_sem", dict(sem="0.9.9-unknown", mpm="next_open")),
        ("bad_cost", dict(sem="0.4.0-next_open_basket", mpm="next_open",
                          cost_overrides={"commission_rate": "nan"})),
    ]
    for label, overrides in bad_cases:
        benv = _make_r54_env(tmp_path / label, **overrides)
        _install_r54_fake(monkeypatch, tmp_path, benv["proj"], benv["dates"], mode="raise")
        capsys.readouterr()
        brc = _call_caught(
            lambda: r54.main([
                "--design", str(benv["design"]), "--evidence", str(benv["evidence"]),
                "--workspace", str(benv["ws"]), "--project-root", str(benv["proj"]),
            ]),
            errors, f"M2 {label} main",
        )
        out, err = capsys.readouterr()
        _check(errors, brc == 4, f"M2 {label} rc expected 4 got {brc}")
        _check(errors, "[R5.4] CONFIG_ERROR" in (out + err),
               f"M2 {label} missing [R5.4] CONFIG_ERROR output")
        _check(errors, not (benv["ws"] / "robustness" / "optimization_study_report.json").exists(),
               f"M2 {label} CONFIG_ERROR must not write a study report")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M3: evidence backtest_db_path passthrough / default WARN / illegal fail-closed
# ---------------------------------------------------------------------------
def test_m3_evidence_db_path_passthrough_warn_fail_closed(tmp_path: Path, monkeypatch, capsys):
    errors: list[str] = []
    import run_optimization_study as r54
    import run_robustness_suite as rrs
    import quantstudio.backtest.run_ptrade_strategy as rps
    import quantstudio._paths as qs_paths

    orig_run_engine = rrs._run_engine
    monkeypatch.setattr(qs_paths, "DATA_ROOT", tmp_path / "root_data")
    raw_db = str(tmp_path / "sub" / ".." / "evidence_synthetic.db")  # literal with '..'
    dates260 = _dates(260)

    def _make_r55_env(root: Path, db_field="__absent__"):
        ws = root / "ws"
        run_dir = ws / "primary_run"
        _write_primary_run(run_dir, dates260)
        ev = _write_evidence(ws, run_dir, db_field=db_field)
        _write_minimal_strategy(ws, "strategy.py")
        return ws, ev

    # -- R5.5: non-empty evidence path -> _run_engine gets exact literal; log evidence.
    ws, ev = _make_r55_env(tmp_path / "r55_pass", db_field=raw_db)
    r55_calls: list[dict] = []

    def fake_r55_engine(fold_cfg, fold_dir, project_root, workspace=None, **kw):
        r55_calls.append({"kw": dict(kw)})
        return False, None

    monkeypatch.setattr(rrs, "_run_engine", fake_r55_engine)
    capsys.readouterr()
    _call_caught(lambda: rrs.run_suite(ev, ws, PROJECT_ROOT, skip_wf=False, iteration_count=0),
                 errors, "M3 r55 pass")
    out, err = capsys.readouterr()
    _check(errors, bool(r55_calls), "M3 r55 pass: _run_engine never called")
    _check(errors, all(c["kw"].get("db_path") == raw_db for c in r55_calls),
           f"M3 r55 pass: db_path not verbatim: {[c['kw'].get('db_path') for c in r55_calls][:3]}")
    _check(errors, f"db_path_used={raw_db}" in (out + err),
           "M3 r55 pass: missing db_path_used=<literal> log")
    _check(errors, "db_path_source=evidence" in (out + err),
           "M3 r55 pass: missing db_path_source=evidence log")
    _check(errors, "WARN" not in (out + err),
           "M3 r55 pass: non-empty evidence path must not emit default WARN")

    # -- R5.5: missing/empty field -> no db_path kwarg, default warning.
    ws_d, ev_d = _make_r55_env(tmp_path / "r55_default", db_field="__absent__")
    r55_default_calls: list[dict] = []

    def fake_r55_engine_default(fold_cfg, fold_dir, project_root, workspace=None, **kw):
        r55_default_calls.append({"kw": dict(kw)})
        return False, None

    monkeypatch.setattr(rrs, "_run_engine", fake_r55_engine_default)
    capsys.readouterr()
    _call_caught(lambda: rrs.run_suite(ev_d, ws_d, PROJECT_ROOT, skip_wf=False, iteration_count=0),
                 errors, "M3 r55 default")
    out, err = capsys.readouterr()
    combined = out + err
    _check(errors, bool(r55_default_calls), "M3 r55 default: _run_engine never called")
    _check(errors, all("db_path" not in c["kw"] for c in r55_default_calls),
           "M3 r55 default: db_path kwarg must be omitted when field missing")
    for token in ("WARN", "backtest_db_path", "db_path_source=DEFAULT", "db_path_used="):
        _check(errors, token in combined, f"M3 r55 default: missing {token!r} in warning")

    # -- R5.5 real _run_engine: conditional kwarg to run_backtest (None -> omitted).
    monkeypatch.setattr(rrs, "_run_engine", orig_run_engine)
    ws_eng, _ = _make_r55_env(tmp_path / "r55_engine")
    fold_cfg = ws_eng / "primary_run" / "config.csv"
    captured: list[dict] = []

    def fake_rps_record(strategy_path, start, end, **kw):
        captured.append(dict(kw))
        out = tmp_path / f"r55_real_out_{len(captured)}"
        _write_primary_run(out, dates260)
        return SimpleNamespace(), out, SimpleNamespace()

    monkeypatch.setattr(rps, "run_backtest", fake_rps_record)
    if "db_path" in inspect.signature(rrs._run_engine).parameters:
        _call_caught(lambda: rrs._run_engine(fold_cfg, tmp_path / "fold1", PROJECT_ROOT,
                                             workspace=ws_eng, db_path=raw_db),
                     errors, "M3 r55 real _run_engine explicit")
        _check(errors, bool(captured) and captured[-1].get("db_path") == raw_db,
               "M3 r55 real _run_engine did not pass literal db_path to run_backtest")
        _call_caught(lambda: rrs._run_engine(fold_cfg, tmp_path / "fold2", PROJECT_ROOT,
                                             workspace=ws_eng),
                     errors, "M3 r55 real _run_engine default")
        _check(errors, bool(captured) and "db_path" not in captured[-1],
               "M3 r55 real _run_engine must omit db_path kwarg when arg is None")
    else:
        errors.append("M3 r55 real _run_engine: missing db_path keyword parameter")

    # -- R5.5: illegal/nonexistent evidence path -> passed verbatim, engine fail-closed, no fallback.
    monkeypatch.setattr(rrs, "_run_engine", orig_run_engine)
    ws_bad, ev_bad = _make_r55_env(tmp_path / "r55_bad", db_field=raw_db)
    bad_paths: list[dict] = []

    def fake_rps_bad(strategy_path, start, end, **kw):
        bad_paths.append(dict(kw))
        if kw.get("db_path") == raw_db:
            raise RuntimeError("synthetic illegal db fail-closed")
        out = tmp_path / f"r55_bad_out_{len(bad_paths)}"
        _write_primary_run(out, dates260)
        return SimpleNamespace(), out, SimpleNamespace()

    monkeypatch.setattr(rps, "run_backtest", fake_rps_bad)
    rc_bad = _call_caught(lambda: rrs.run_suite(ev_bad, ws_bad, PROJECT_ROOT,
                                                skip_wf=False, iteration_count=0),
                          errors, "M3 r55 illegal")
    _check(errors, rc_bad in (0, 3), f"M3 r55 illegal unexpected rc {rc_bad}")
    _check(errors, bool(bad_paths), "M3 r55 illegal: run_backtest never called")
    _check(errors, all(k.get("db_path") == raw_db for k in bad_paths),
           f"M3 r55 illegal: fell back / lost literal path: {[k.get('db_path') for k in bad_paths][:3]}")
    rep_bad_path = ws_bad / "robustness" / "robustness_report_iter0.json"
    _check(errors, rep_bad_path.exists(), "M3 r55 illegal: report not produced")
    if rep_bad_path.exists():
        rep_bad = json.loads(rep_bad_path.read_text(encoding="utf-8"))
        _check(errors, "backtest_db_path" not in json.dumps(rep_bad.get("input_binding", {})),
               "M3 r55 illegal: report schema gained backtest_db_path key")
        if rep_bad.get("wf", {}).get("folds"):
            _check(errors, all("ENGINE_FAILED" in str(f.get("artifacts", {}).get("result_dir", ""))
                               for f in rep_bad["wf"]["folds"]),
                   "M3 r55 illegal: failed fold not recorded as ENGINE_FAILED")

    # -- R5.4: non-empty literal path + illegal fail-closed (no default fallback).
    env4 = _make_r54_env(tmp_path / "r54_bad", db_field=raw_db)
    calls4 = _install_r54_fake(monkeypatch, tmp_path, env4["proj"], env4["dates"], mode="raise")
    # make fake fail only when db_path equals raw_db; otherwise simulate success+fake output
    # (so a C3 fallback is observably different from fail-closed)
    import quantstudio.backtest.run_ptrade_strategy as rps2

    def fake_r54_bad(strategy_path, start, end, **kw):
        calls4.append({"strategy_path": str(strategy_path), "start": start, "end": end,
                       "kwargs": dict(kw), "out": str(tmp_path / f"r54_bad_out_{len(calls4)}"),
                       "pre": []})
        if kw.get("db_path") == raw_db:
            raise RuntimeError("synthetic illegal db fail-closed")
        out = Path(calls4[-1]["out"])
        _write_fake_output(out, env4["dates"],
                           include=("config", "daily_stats", "trades"),
                           start=start, end=end)
        return SimpleNamespace(nav_history=[]), out, SimpleNamespace()

    monkeypatch.setattr(rps2, "run_backtest", fake_r54_bad)
    calls4.clear()
    capsys.readouterr()
    rc4 = _call_caught(lambda: r54.run_study(env4["design"], env4["evidence"],
                                             env4["ws"], env4["proj"]),
                       errors, "M3 r54 illegal")
    out4, err4 = capsys.readouterr()
    _check(errors, rc4 == 0, f"M3 r54 illegal rc expected 0 got {rc4}")
    _check(errors, bool(calls4), "M3 r54 illegal: run_backtest never called")
    _check(errors, all(c["kwargs"].get("db_path") == raw_db for c in calls4),
           f"M3 r54 illegal: fell back / lost literal path: {[c['kwargs'].get('db_path') for c in calls4][:3]}")
    _check(errors, "db_path_source=evidence" in (out4 + err4),
           "M3 r54 illegal: missing db_path_source=evidence log")
    _check(errors, f"db_path_used={raw_db}" in (out4 + err4),
           "M3 r54 illegal: missing db_path_used literal log")
    _, rep4 = _read_report(env4["ws"])
    _check(errors, rep4 is not None, "M3 r54 illegal: report missing")
    if rep4 is not None:
        trials4 = [t for rec in rep4.get("outer_folds", []) for t in rec.get("trials", [])]
        _check(errors, bool(trials4) and all(t.get("state") == "FAILED" for t in trials4),
               "M3 r54 illegal: failed trials not marked FAILED")
        _check(errors, all("config_sha256" not in t for t in trials4),
               "M3 r54 illegal: fabricated config_sha256 on failed engine runs")

    # -- R5.4: missing field -> no db_path kwarg + default warning.
    env4d = _make_r54_env(tmp_path / "r54_default", db_field="__absent__")
    _install_r54_fake(monkeypatch, tmp_path, env4d["proj"], env4d["dates"], mode="raise")
    capsys.readouterr()
    rc4d = _call_caught(lambda: r54.run_study(env4d["design"], env4d["evidence"],
                                              env4d["ws"], env4d["proj"]),
                        errors, "M3 r54 default")
    out4d, err4d = capsys.readouterr()
    _check(errors, rc4d == 0, f"M3 r54 default rc expected 0 got {rc4d}")
    # Re-read fake calls by installing a recorder instead of relying on previous closure.
    # (The previous calls list is not returned here; assert warning + no default-key via logs.)
    for token in ("WARN", "backtest_db_path", "db_path_source=DEFAULT", "db_path_used="):
        _check(errors, token in (out4d + err4d),
               f"M3 r54 default: missing {token!r} in warning")

    # Dedicated R5.4 missing-field kwarg check (capture kwargs with a fresh env).
    env4k = _make_r54_env(tmp_path / "r54_default_kw", db_field="__absent__")
    calls4k = _install_r54_fake(monkeypatch, tmp_path, env4k["proj"], env4k["dates"], mode="raise")
    _call_caught(lambda: r54.run_study(env4k["design"], env4k["evidence"],
                                       env4k["ws"], env4k["proj"]),
                 errors, "M3 r54 default kw")
    _check(errors, bool(calls4k), "M3 r54 default kw: run_backtest never called")
    _check(errors, all("db_path" not in c["kwargs"] for c in calls4k),
           "M3 r54 default kw: db_path kwarg must be omitted when field missing")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M4: QMT import PARTIAL -> 0, dual unchanged, exception matrix 2/5
# ---------------------------------------------------------------------------
def test_m4_qmt_import_partial_and_exception_matrix(tmp_path: Path, monkeypatch, capsys):
    errors: list[str] = []
    import quantstudio.strategy_compiler.cli as cli_mod
    import quantstudio.strategy_compiler.orchestrator as orch
    from quantstudio.strategy_compiler.contracts import ContractValidationError
    from quantstudio.strategy_compiler.render import GoldenProtectionError
    from quantstudio.strategy_compiler.orchestrator import StrategyPipelineError

    src = _write_minimal_strategy(tmp_path, "probe_strategy.py")

    # Real synthetic QMT/dual import with --no-smoke: QMT PARTIAL -> 0, dual PARTIAL -> 1.
    out_qmt = tmp_path / "out_qmt"
    out_dual = tmp_path / "out_dual"
    capsys.readouterr()
    rc_qmt = _call_caught(
        lambda: cli_mod.main(["import", str(src), "--out", str(out_qmt),
                              "--target", "qmt", "--no-smoke"]),
        errors, "M4 qmt partial",
    )
    rc_dual = _call_caught(
        lambda: cli_mod.main(["import", str(src), "--out", str(out_dual),
                              "--target", "dual", "--no-smoke"]),
        errors, "M4 dual partial",
    )
    _check(errors, rc_qmt == 0, f"M4 real QMT PARTIAL expected exit 0, got {rc_qmt}")
    _check(errors, rc_dual == 1, f"M4 real dual PARTIAL expected exit 1, got {rc_dual}")
    qmt_card = out_qmt / "probe_strategy" / "run_card.json"
    _check(errors, qmt_card.exists(), "M4 real QMT run_card missing")
    if qmt_card.exists():
        _check(errors, json.loads(qmt_card.read_text(encoding="utf-8")).get("status") == "PARTIAL",
               "M4 real QMT run_card status not PARTIAL")

    state = {"status": "PARTIAL"}

    def fake_orch(source_path, **kwargs):
        target = kwargs.get("target", "dual")
        return {
            "strategy_id": f"{target}_stub",
            "stage": "STATIC_VALIDATED",
            "status": state["status"],
            "validation": {},
            "smoke_backtest": None,
        }

    monkeypatch.setattr(orch, "orchestrate_source", fake_orch)
    matrix = [
        ("qmt", "PASS", 0), ("qmt", "PARTIAL", 0),
        ("qmt", "FAILED", 1), ("qmt", "BLOCKED", 1),
        ("dual", "PASS", 0), ("dual", "PARTIAL", 1),
        ("dual", "FAILED", 1), ("dual", "BLOCKED", 1),
    ]
    for target, status, expected in matrix:
        state["status"] = status
        rc = _call_caught(
            lambda t=target, s=status: cli_mod.main([
                "import", str(src), "--out", str(tmp_path / f"m_{t}_{s}"),
                "--target", t, "--no-smoke",
            ]),
            errors, f"M4 matrix {target}/{status}",
        )
        _check(errors, rc == expected,
               f"M4 matrix {target}/{status} expected {expected} got {rc}")

    exception_cases = [
        (StrategyPipelineError("synthetic pipeline failure"), 5, "QMT pipeline failure"),
        (ContractValidationError("synthetic contract failure"), 2, "ERROR:"),
        (ValueError("synthetic value failure"), 2, "ERROR:"),
        (GoldenProtectionError("synthetic golden failure"), 3, "golden protection"),
        (FileNotFoundError("synthetic missing failure"), 2, "ERROR:"),
    ]
    for target in ("qmt", "dual"):
        for exc, expected, token in exception_cases:
            def raising(source_path, **kwargs):
                raise exc

            monkeypatch.setattr(orch, "orchestrate_source", raising)
            capsys.readouterr()
            rc = _call_caught(
                lambda t=target: cli_mod.main([
                    "import", str(src), "--out", str(tmp_path / f"exc_{t}_{type(exc).__name__}"),
                    "--target", t, "--no-smoke",
                ]),
                errors, f"M4 exception {target}/{type(exc).__name__}",
            )
            out, err = capsys.readouterr()
            _check(errors, rc == expected,
                   f"M4 exception {target}/{type(exc).__name__} expected {expected} got {rc}")
            _check(errors, token in (out + err),
                   f"M4 exception {target}/{type(exc).__name__} missing stable message {token!r}")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M5: semantic config repo-root anchored + fail-closed BLOCK
# ---------------------------------------------------------------------------
def test_m5_semantics_config_anchor_and_fail_closed(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    from quantstudio.strategy_compiler.validators.validate_local_strategy import (
        validate_local_strategy,
    )

    code_xshg = (
        "def initialize(context):\n"
        "    g.code = '000001.XSHG'\n"
        "\n"
        "def handle_data(context, data):\n"
        "    pass\n"
    )
    code_ok = (
        "def initialize(context):\n"
        "    pass\n"
        "\n"
        "def handle_data(context, data):\n"
        "    pass\n"
    )

    # Default config must be anchored at repo root even when cwd is outside the repo.
    monkeypatch.chdir(tmp_path)
    ok, viols, _ = validate_local_strategy(None, None, code_xshg, "ptrade-default")
    _check(errors, ok is False and any(v.rule_id == "PORTFOLIO-POSITIONS-EXACT-MATCH"
                                       and v.severity == "BLOCK" for v in viols),
           f"M5 default semantics not loaded from repo root (ok={ok}, rules={[v.rule_id for v in viols]})")

    missing = tmp_path / "missing_config.json"
    bad_json = tmp_path / "bad_config.json"
    bad_json.write_text("{broken", encoding="utf-8")
    non_object = tmp_path / "list_config.json"
    non_object.write_text("[1, 2]", encoding="utf-8")
    non_obj_sem = tmp_path / "sem_list_config.json"
    non_obj_sem.write_text(json.dumps({"semantics": []}), encoding="utf-8")
    valid_min = tmp_path / "valid_config.json"
    valid_min.write_text(json.dumps({
        "semantics": {
            "portfolio_positions_container": "builtins.dict",
            "portfolio_membership": "exact_key_match",
            "alias_aware_apis": ["get_position"],
            "forbidden": [],
        }
    }), encoding="utf-8")

    for label, cfg_path in (
        ("missing", missing), ("bad_json", bad_json),
        ("non_object", non_object), ("non_object_semantics", non_obj_sem),
    ):
        res, exc = _call_tuple(
            lambda cfg=cfg_path: validate_local_strategy(
                None, None, code_ok, "ptrade-default", config_path=cfg))
        if exc is not None:
            errors.append(f"M5 {label} config raised {type(exc).__name__}: {exc} "
                          "(fail-closed Violation required)")
            continue
        ok, viols, _ = res
        _check(errors, ok is False, f"M5 {label} config must fail closed, got ok={ok}")
        _check(errors, any(v.rule_id == "LOCAL-SEMANTICS-CONFIG" and v.severity == "BLOCK"
                           for v in viols),
               f"M5 {label} missing LOCAL-SEMANTICS-CONFIG BLOCK: {[v.rule_id for v in viols]}")

    ok, viols, _ = validate_local_strategy(None, None, code_ok, "ptrade-default",
                                           config_path=valid_min)
    _check(errors, ok is True and not any(v.rule_id == "LOCAL-SEMANTICS-CONFIG" for v in viols),
           f"M5 valid minimal semantics config unexpectedly blocked: {[v.rule_id for v in viols]}")

    # I6 sentinel: protected schema/config hashes + scope whitelist + no caches.
    for rel, expected_sha in SCHEMA_BASELINE.items():
        p = PROJECT_ROOT / rel
        _check(errors, p.is_file() and _sha_file(p) == expected_sha,
               f"I6 protected file hash changed: {rel}")
    rob_schema = json.loads((PROJECT_ROOT / "skills" / "quantstudio-strategy-compiler"
                             / "schemas" / "robustness_report.schema.json").read_text(encoding="utf-8"))
    opt_schema = json.loads((PROJECT_ROOT / "skills" / "quantstudio-strategy-compiler"
                             / "schemas" / "optimization_study_report.schema.json").read_text(encoding="utf-8"))
    _check(errors, rob_schema.get("properties", {}).get("robustness_report_version", {}).get("const") == "1.0"
           and rob_schema.get("properties", {}).get("input_binding", {}).get("additionalProperties") is False,
           "I6 robustness report schema version/additionalProperties changed")
    _check(errors, opt_schema.get("properties", {}).get("optimization_study_report_version", {}).get("const") == "1.1"
           and opt_schema.get("additionalProperties") is False,
           "I6 optimization report schema version/additionalProperties changed")
    git_pr = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.quotepath=false", "-C", str(PROJECT_ROOT),
         "status", "--porcelain=v1", "-uall"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    changed = set()
    for line in git_pr.stdout.splitlines():
        if len(line) >= 4:
            changed.add(line[3:].strip().replace("\\", "/"))
    _check(errors, not (changed - ALLOWED_CHANGED),
           f"I6 changes outside 10-file whitelist: {sorted(changed - ALLOWED_CHANGED)}")
    staged_pr = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(PROJECT_ROOT), "diff", "--cached", "--name-only"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    _check(errors, staged_pr.stdout.strip() == "", "I6 staged must remain empty")
    for rel in changed:
        _check(errors, not (rel.startswith("quantstudio/backtest/strategies/")
                            or rel.startswith("ptrade/") or rel.endswith(".rs")),
               f"I6 forbidden path changed: {rel}")
    _check(errors, not list(PROJECT_ROOT.rglob("__pycache__")), "I6 __pycache__ created in tree")
    _check(errors, not list(PROJECT_ROOT.rglob("*.pyc")), "I6 .pyc created in tree")
    _check(errors, not (PROJECT_ROOT / ".pytest_cache").exists(), "I6 .pytest_cache created in tree")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M8 ([SDD-SYNC: v2.2 SPEC-W4-EMPTY-CSV-001]): empty round_trips.csv export
#     (P1 ptrade_metrics) and consumer (P0 run_robustness_suite) contracts
# ---------------------------------------------------------------------------
# Desensitized real-fault fixture provenance: 5 B bytes EF BB BF 0D 0A
# (SHA-256 F01A374E...6295) observed in stage1b-v21-real-w4-pack CANSLIM
# fold2 and tech_etf fold5 round_trips.csv; reproduced here as literal bytes,
# no production path/credentials involved.
REAL_EMPTY_ROUND_TRIPS_CSV = b"\xef\xbb\xbf\r\n"
REAL_EMPTY_ROUND_TRIPS_SHA256 = (
    "F01A374E9C81E3DB89B3A42940C4D6A5447684986A1296E42BF13F196EED6295"
)
ROUND_TRIPS_HEADER = ["buy_date", "sell_date", "code", "pnl", "hold_days"]
TRADES_HEADER = [
    "datetime", "code", "action", "volume", "price",
    "commission", "tax", "pnl", "amount",
]


def _bom_header_csv(header: list[str]) -> bytes:
    return ("\ufeff" + ",".join(header) + "\r\n").encode("utf-8")


def test_m8_v22_empty_csv_export_and_consumer_contracts(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    import run_robustness_suite as rrs
    from quantstudio.backtest.ptrade_metrics import export_ptrade_like_metrics

    # 1) Real desensitized fault fixture + 0 B + BOM + BOM/ASCII whitespace + 5-col header 0 rows.
    fixture = REAL_EMPTY_ROUND_TRIPS_CSV
    _check(
        errors,
        len(fixture) == 5
        and hashlib.sha256(fixture).hexdigest().upper() == REAL_EMPTY_ROUND_TRIPS_SHA256,
        "M8 real 5B fixture bytes/SHA-256 drifted",
    )
    empty_variants = {
        "real_5b_bom_crlf": fixture,
        "zero_bytes": b"",
        "bom_only": b"\xef\xbb\xbf",
        "bom_ascii_whitespace_lines": b"\xef\xbb\xbf \t\r\n\r\n",
        "header_only_0_rows": _bom_header_csv(ROUND_TRIPS_HEADER),
    }
    for name, data in empty_variants.items():
        p = tmp_path / f"rt_{name}.csv"
        p.write_bytes(data)
        res, exc = _call_tuple(lambda p=p: rrs.round_trips_from_csv(p))
        _check(errors, exc is None, f"M8 round_trips_from_csv({name}) raised {type(exc).__name__}: {exc}")
        if exc is None:
            _check(errors, res == 0 and isinstance(res, int),
                   f"M8 round_trips_from_csv({name}) expected int 0 got {res!r}")
        wr, exc2 = _call_tuple(lambda p=p: rrs._winrate_from_round_trips(p))
        _check(errors, exc2 is None, f"M8 _winrate_from_round_trips({name}) raised {type(exc2).__name__}: {exc2}")
        if exc2 is None:
            _check(errors, wr is None,
                   f"M8 _winrate_from_round_trips({name}) expected None got {wr!r}")
    trades_empty_variants = {
        "real_5b_bom_crlf": fixture,
        "zero_bytes": b"",
        "bom_only": b"\xef\xbb\xbf",
        "header_only_0_rows": _bom_header_csv(TRADES_HEADER),
    }
    for name, data in trades_empty_variants.items():
        p = tmp_path / f"tr_{name}.csv"
        p.write_bytes(data)
        res, exc = _call_tuple(lambda p=p: rrs.g4_winrate_from_trades(p))
        _check(errors, exc is None, f"M8 g4_winrate_from_trades({name}) raised {type(exc).__name__}: {exc}")
        if exc is None:
            _check(errors, res == {"wins": 0, "total": 0},
                   f"M8 g4_winrate_from_trades({name}) expected zero contract got {res!r}")

    # 2) Production export: metrics.round_trips == [] -> 0 rows with full fixed 5-column header.
    out_empty = tmp_path / "export_empty"
    result_empty = SimpleNamespace(metrics_summary={"strategy_name": "synthetic"}, round_trips=[])
    returned, exc = _call_tuple(
        lambda: export_ptrade_like_metrics(result_empty, SimpleNamespace(), out_empty))
    _check(errors, exc is None, f"M8 export_ptrade_like_metrics(empty) raised {type(exc).__name__}: {exc}")
    if exc is None:
        _check(errors, returned == out_empty / "ptrade_metrics.json" and returned.is_file(),
               f"M8 empty export returned unexpected path {returned!r}")
        rt_path = out_empty / "round_trips.csv"
        _check(errors, rt_path.is_file(), "M8 empty export round_trips.csv missing")
        if rt_path.is_file():
            actual = rt_path.read_bytes()
            expected_path = tmp_path / "expected_empty_round_trips.csv"
            pd.DataFrame(columns=ROUND_TRIPS_HEADER).to_csv(
                expected_path, index=False, encoding="utf-8-sig")
            expected = expected_path.read_bytes()
            _check(errors, actual == expected,
                   "M8 empty export bytes differ from 0-row full-header DataFrame contract "
                   f"(actual={actual[:80]!r} expected={expected[:80]!r})")
            text = actual.decode("utf-8-sig")
            lines = [ln for ln in text.splitlines() if ln.strip() != ""]
            _check(errors, len(lines) == 1 and lines[0].split(",") == ROUND_TRIPS_HEADER,
                   f"M8 empty export header/rows invalid: {lines!r}")

    # 3) Non-empty round_trips must remain byte-for-byte compatible with the old writer.
    nonempty_records = [
        {"buy_date": "2024-01-02", "sell_date": "2024-01-05", "code": "510300.SH",
         "pnl": 12.5, "hold_days": 3},
        {"buy_date": "2024-02-01", "sell_date": "2024-02-09", "code": "000001.SZ",
         "pnl": -3.25, "hold_days": 8},
    ]
    out_nonempty = tmp_path / "export_nonempty"
    result_nonempty = SimpleNamespace(
        metrics_summary={"strategy_name": "synthetic"}, round_trips=nonempty_records)
    _, exc = _call_tuple(
        lambda: export_ptrade_like_metrics(result_nonempty, SimpleNamespace(), out_nonempty))
    _check(errors, exc is None,
           f"M8 export_ptrade_like_metrics(non-empty) raised {type(exc).__name__}: {exc}")
    if exc is None:
        expected_ne_path = tmp_path / "expected_nonempty_round_trips.csv"
        pd.DataFrame(nonempty_records).to_csv(
            expected_ne_path, index=False, encoding="utf-8-sig")
        _check(errors,
               (out_nonempty / "round_trips.csv").read_bytes() == expected_ne_path.read_bytes(),
               "M8 non-empty round_trips.csv is not byte-for-byte compatible")

    # 4) Non-empty corrupt / missing-column / bad-encoding / IO failures stay fail-closed.
    missing_pnl = tmp_path / "rt_missing_pnl.csv"
    missing_pnl.write_text(
        "buy_date,sell_date,code,hold_days\n2024-01-02,2024-01-05,510300.SH,3\n",
        encoding="utf-8")
    _, exc = _call_tuple(lambda: rrs._winrate_from_round_trips(missing_pnl))
    _check(errors, isinstance(exc, KeyError),
           f"M8 non-empty missing pnl must raise KeyError, got {type(exc).__name__ if exc else None}")
    missing_col_trades = tmp_path / "tr_missing_col.csv"
    missing_col_trades.write_text(
        "datetime,code,action,volume,price,commission,tax,pnl\n"
        "2024-01-02,000001.SZ,buy,100,10,5,0,0\n",
        encoding="utf-8")
    _, exc = _call_tuple(lambda: rrs.g4_winrate_from_trades(missing_col_trades))
    _check(errors, isinstance(exc, KeyError),
           f"M8 non-empty trades missing required column must raise KeyError, "
           f"got {type(exc).__name__ if exc else None}")
    malformed = tmp_path / "rt_malformed.csv"
    malformed.write_bytes(b'buy_date,sell_date\n"unclosed\n2024-01-02,2024-01-05\n')
    _, exc = _call_tuple(lambda: rrs.round_trips_from_csv(malformed))
    _check(errors, isinstance(exc, pd.errors.ParserError),
           f"M8 malformed non-empty CSV must raise ParserError, "
           f"got {type(exc).__name__ if exc else None}")
    bad_encoding = tmp_path / "rt_bad_encoding.csv"
    bad_encoding.write_bytes(b"\xff\xfe\x81\x82\n")
    _, exc = _call_tuple(lambda: rrs.round_trips_from_csv(bad_encoding))
    _check(errors, isinstance(exc, UnicodeDecodeError),
           f"M8 invalid encoding must raise UnicodeDecodeError, "
           f"got {type(exc).__name__ if exc else None}")
    missing_file = tmp_path / "does_not_exist.csv"
    for label, fn in (
        ("round_trips_from_csv", rrs.round_trips_from_csv),
        ("_winrate_from_round_trips", rrs._winrate_from_round_trips),
        ("g4_winrate_from_trades", rrs.g4_winrate_from_trades),
    ):
        _, exc = _call_tuple(lambda fn=fn: fn(missing_file))
        _check(errors, isinstance(exc, FileNotFoundError),
               f"M8 {label} missing file must raise FileNotFoundError, "
               f"got {type(exc).__name__ if exc else None}")

    # 5) Sentinel: whitelist adds only ptrade_metrics.py (8 modified + 2 new = 10);
    #    schema baseline hashes unchanged.
    _check(errors, len(ALLOWED_CHANGED) == 10
           and "quantstudio/backtest/ptrade_metrics.py" in ALLOWED_CHANGED
           and "docs/m3-w4-validation-design.md" in ALLOWED_CHANGED
           and "tests/test_m3_w4_framework_base.py" in ALLOWED_CHANGED,
           f"M8 ALLOWED_CHANGED whitelist must be 8 modified + 2 new = 10, got {sorted(ALLOWED_CHANGED)}")
    for rel, expected_sha in SCHEMA_BASELINE.items():
        p = PROJECT_ROOT / rel
        _check(errors, p.is_file() and _sha_file(p) == expected_sha,
               f"M8 protected schema/config hash changed: {rel}")

    assert not errors, "\n".join(errors)


def _run_v22_wf_case(tmp_path: Path, monkeypatch, empty_folds: set[int], tag: str):
    """Run R5.5 run_suite with synthetic 5-fold outputs; empty folds get the real 5B fixture."""
    import run_robustness_suite as rrs

    root = tmp_path / tag
    ws = root / "ws"
    proj = root / "proj"
    (proj / "output" / "backtest_results").mkdir(parents=True, exist_ok=True)
    dates = _dates(300)
    _write_primary_run(ws / "primary_run", dates)
    evidence = _write_evidence(
        ws, ws / "primary_run", db_field=str(tmp_path / "synthetic_slice.duckdb"))
    calls = {"n": 0}

    def fake_run_engine(fold_cfg, fold_dir, project_root, workspace=None, db_path=None):
        calls["n"] += 1
        idx = calls["n"]
        real_out = Path(fold_dir) / "real_out"
        real_out.mkdir(parents=True, exist_ok=True)
        (real_out / "config.csv").write_bytes(Path(fold_cfg).read_bytes())
        fold_dates = dates[(idx - 1) * 60: idx * 60]
        pd.DataFrame({
            "date": fold_dates,
            "total_asset": np.linspace(100_000.0, 110_000.0, len(fold_dates)),
            "benchmark": np.linspace(100.0, 101.0, len(fold_dates)),
        }).to_csv(real_out / "daily_stats.csv", index=False)
        pd.DataFrame({
            "datetime": [fold_dates[0]], "code": ["000001.SZ"], "action": ["buy"],
            "volume": [100], "price": [10.0], "amount": [1000.0],
            "commission": [5.0], "tax": [0.0], "pnl": [0.0],
        }).to_csv(real_out / "trades.csv", index=False)
        if idx in empty_folds:
            (real_out / "round_trips.csv").write_bytes(REAL_EMPTY_ROUND_TRIPS_CSV)
        else:
            pd.DataFrame({
                "buy_date": [fold_dates[0], fold_dates[1]],
                "sell_date": [fold_dates[2], fold_dates[3]],
                "code": ["000001.SZ", "000001.SZ"],
                "pnl": [5.0, 7.0],
                "hold_days": [2, 3],
            }).to_csv(real_out / "round_trips.csv", index=False)
        return True, real_out

    monkeypatch.setattr(rrs, "_run_engine", fake_run_engine)
    rc, exc = _call_tuple(lambda: rrs.run_suite(evidence, ws, proj, iteration_count=0))
    report_path = ws / "robustness" / "robustness_report_iter0.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
    return rc, exc, report_path, report, ws


def _validate_robustness_report_schema(errors: list[str], report: dict | None) -> None:
    if report is None:
        errors.append("M8 robustness report missing")
        return
    schema = json.loads(
        (PROJECT_ROOT / "skills" / "quantstudio-strategy-compiler" / "schemas"
         / "robustness_report.schema.json").read_text(encoding="utf-8"))
    try:
        import jsonschema
        jsonschema.validate(report, schema)
    except ImportError:
        _check(errors, report.get("robustness_report_version") == "1.0",
               "M8 schema version fallback check failed")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"M8 robustness report schema validation failed: {type(exc).__name__}: {exc}")


def test_m8_v22_wf_two_empty_folds_no_trade_valid_three(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    empty_folds = {2, 4}
    rc, exc, report_path, report, ws = _run_v22_wf_case(
        tmp_path, monkeypatch, empty_folds, "wf_two_empty")
    _check(errors, exc is None,
           f"M8 WF two-empty-folds run raised {type(exc).__name__}: {exc}")
    _check(errors, report_path.is_file(), "M8 WF report missing after two empty folds")
    _validate_robustness_report_schema(errors, report)
    if report is not None:
        wf = report.get("wf", {})
        folds = wf.get("folds", [])
        _check(errors, len(folds) == 5, f"M8 WF expected 5 folds, got {len(folds)}")
        _check(errors, wf.get("valid_folds") == 3,
               f"M8 WF valid_folds expected 3 (NO_TRADE excluded), got {wf.get('valid_folds')!r}")
        _check(errors, wf.get("positive_folds") == 3,
               f"M8 WF positive_folds expected 3, got {wf.get('positive_folds')!r}")
        for fold in folds:
            fi = fold.get("fold_index")
            if fi in empty_folds:
                _check(errors,
                       fold.get("round_trips") == 0
                       and fold.get("no_trade_flag") is True
                       and fold.get("positive") is None,
                       f"M8 WF fold{fi} must be NO_TRADE with round_trips=0/positive=None, got {fold}")
            else:
                _check(errors,
                       fold.get("round_trips") == 2
                       and fold.get("no_trade_flag") is False
                       and fold.get("positive") is True,
                       f"M8 WF fold{fi} expected valid positive fold, got {fold}")
        g5 = report.get("gates", {}).get("G5", {})
        _check(errors,
               g5.get("result") == "PASS"
               and g5.get("value") == 1.0
               and g5.get("detail") == "3/3 valid folds positive"
               and g5.get("threshold") == 0.6,
               f"M8 WF G5 expected PASS 3/3 >= 0.6, got {g5!r}")
        _check(errors, rc == 0, f"M8 WF expected exit 0 (all gates PASS), got {rc!r}")

    assert not errors, "\n".join(errors)


def test_m8_v22_wf_insufficient_valid_folds_insufficient_samples(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    empty_folds = {1, 2, 3}
    rc, exc, report_path, report, ws = _run_v22_wf_case(
        tmp_path, monkeypatch, empty_folds, "wf_three_empty")
    _check(errors, exc is None,
           f"M8 WF insufficient run raised {type(exc).__name__}: {exc}")
    _check(errors, report_path.is_file(), "M8 WF report missing for insufficient-samples case")
    _validate_robustness_report_schema(errors, report)
    if report is not None:
        wf = report.get("wf", {})
        _check(errors, wf.get("valid_folds") == 2,
               f"M8 WF valid_folds expected 2, got {wf.get('valid_folds')!r}")
        _check(errors, wf.get("positive_folds") == 2,
               f"M8 WF positive_folds expected 2, got {wf.get('positive_folds')!r}")
        g5 = report.get("gates", {}).get("G5", {})
        _check(errors,
               g5.get("result") == "INSUFFICIENT_SAMPLES"
               and g5.get("value") == 1.0
               and g5.get("threshold") == 0.6
               and "valid folds 2<3" in str(g5.get("detail"))
               and "NO_TRADE excluded" in str(g5.get("detail")),
               f"M8 WF G5 expected INSUFFICIENT_SAMPLES for valid<3, got {g5!r}")
        for fold in wf.get("folds", []):
            fi = fold.get("fold_index")
            if fi in empty_folds:
                _check(errors,
                       fold.get("round_trips") == 0 and fold.get("no_trade_flag") is True
                       and fold.get("positive") is None,
                       f"M8 WF fold{fi} must stay NO_TRADE, got {fold}")
        _check(errors, rc == 0, f"M8 WF insufficient-samples case expected exit 0, got {rc!r}")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M6: orchestrate_source capability/smoke profile+db unified; smoke append;
#     three-end key-artifact parity + single-end mutation detection
# ---------------------------------------------------------------------------
def _fake_capability_report(strategy_id: str, profile_id: str) -> dict:
    return {
        "report_version": "1.0",
        "generated_at": "2026-01-01T00:00:00+08:00",
        "strategy_id": strategy_id,
        "requested_profile": profile_id,
        "capabilities": [],
        "overall_execution_status": "READY",
        "blockers": [],
        "repair_actions": [],
    }


def _fake_smoke_result(profile_id, db_path):
    cmd = "SYNTH-SMOKE --profile " + str(profile_id)
    if db_path is not None:
        cmd += " --db-path " + str(db_path)
    return "PASS", {"status": "PASS", "command": cmd, "summary": "synthetic smoke"}, []


def _subprocess_env(tmp_path: Path) -> dict:
    env = os.environ.copy()
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(PROJECT_ROOT),
        "QUANTSTUDIO_DATA_ROOT": str(tmp_path / "sub_data_root"),
        "QS_WEB_EXPECT_ROOT": str(tmp_path / "sub_web_expect"),
        "QS_FM_EXPORT_DIR": str(tmp_path / "sub_fm_export"),
        "QS_ONDEMAND_EXPORT_DIR": str(tmp_path / "sub_on_demand"),
        "QS_FM_EXPORT": "0",
        "QS_ONDEMAND_EXPORT": "0",
    })
    return env


def _run_python_script(code: str, tmp_path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", code],
        cwd=str(PROJECT_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=_subprocess_env(tmp_path), timeout=180,
    )


def _prepare_web_job(root: Path, job_id: str) -> tuple[Path, Path]:
    """Pre-reserve the parent job authority required by ptrade_convert_child."""
    job_dir = Path(root) / f"jobdir_{job_id}"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": job_id, "attempt": 0, "state": "running"}),
        encoding="utf-8",
    )
    return job_dir / "manifest.json", job_dir / "progress.json"


def _three_end_prelude() -> str:
    return (
        "import sys\n"
        "from pathlib import Path\n"
        f"ROOT = Path({str(PROJECT_ROOT)!r})\n"
        "if str(ROOT) not in sys.path:\n"
        "    sys.path.insert(0, str(ROOT))\n"
        "import quantstudio.strategy_compiler.orchestrator as orch\n"
        "def fake_inspect(strategy_id, profile_id, db_path=None):\n"
        "    return {'report_version':'1.0','generated_at':'2026-01-01T00:00:00+08:00',\n"
        "            'strategy_id':strategy_id,'requested_profile':profile_id,\n"
        "            'capabilities':[],'overall_execution_status':'READY',\n"
        "            'blockers':[],'repair_actions':[]}\n"
        "def fake_smoke(qs_path, capability_report, start=None, end=None,\n"
        "               profile_id='daily-bar-v1', *, timeout=600, db_path=None):\n"
        "    cmd = 'SYNTH-SMOKE --profile ' + str(profile_id)\n"
        "    if db_path is not None:\n"
        "        cmd += ' --db-path ' + str(db_path)\n"
        "    return 'PASS', {'status':'PASS','command':cmd,'summary':'synthetic smoke'}, []\n"
        "orch._inspect_capabilities = fake_inspect\n"
        "orch.run_smoke_backtest = fake_smoke\n"
    )


def _find_strategy_dir(root: Path):
    if not Path(root).exists():
        return None
    cards = [p.parent for p in Path(root).rglob("run_card.json") if p.is_file()]
    return cards[0] if len(cards) == 1 else None


def _artifact_signature(sd):
    if sd is None or not Path(sd).exists():
        return None
    sd = Path(sd)
    try:
        rc = json.loads((sd / "run_card.json").read_text(encoding="utf-8"))
        sr = json.loads((sd / "source_import_report.json").read_text(encoding="utf-8"))
        products = [p for p in sd.glob("*_ptrade.py") if p.is_file()]
        if len(products) != 1:
            return None
    except Exception:
        return None
    sr_norm = dict(sr)
    sr_norm["created_at"] = "CREATED"
    sr_sha = _json_sha(sr_norm)
    rc_norm = dict(rc)
    rc_norm["run_id"] = "RUNID"
    rc_norm["created_at"] = "CREATED"
    arts = []
    for art in sorted(rc.get("artifacts", []), key=lambda a: str(a.get("name", ""))):
        name = str(art.get("name", ""))
        if name == "source_import_report.json":
            digest = sr_sha
        else:
            p = sd / name
            digest = _sha_file(p) if p.is_file() else str(art.get("sha256"))
        arts.append({"name": name, "sha256": digest})
    rc_norm["artifacts"] = arts
    return {
        "product": _sha_file(products[0]),
        "run_card": _json_sha(rc_norm),
        "source_import_report": sr_sha,
    }


def test_m6_profile_db_unification_smoke_three_end_and_mutations(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    import quantstudio.strategy_compiler.orchestrator as orch
    import quantstudio.strategy_compiler.validators.run_smoke_backtest as rsb

    real_inspect_cap = orch._inspect_capabilities
    # --- A. run_smoke_backtest keyword-only db_path + conditional --db-path ---
    sig = inspect.signature(rsb.run_smoke_backtest)
    db_param = sig.parameters.get("db_path")
    _check(errors, db_param is not None and db_param.kind == inspect.Parameter.KEYWORD_ONLY
           and db_param.default is None,
           "M6 run_smoke_backtest missing keyword-only db_path=None")
    qs_file = tmp_path / "smoke_strategy.py"
    qs_file.write_text("def initialize(context):\n    pass\n", encoding="utf-8")
    captured_cmds: list[list[str]] = []

    def fake_subproc(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(
        rsb, "subprocess",
        SimpleNamespace(run=fake_subproc, TimeoutExpired=subprocess.TimeoutExpired),
    )
    cap_ready = {"overall_execution_status": "READY", "blockers": []}
    explicit_db = str((tmp_path / "smoke_explicit.db").resolve())
    if db_param is not None:
        _call_caught(
            lambda: rsb.run_smoke_backtest(
                qs_file, cap_ready, start="2024-01-01", end="2024-02-01",
                profile_id="daily-open-close-proxy-v1", db_path=explicit_db),
            errors, "M6 smoke explicit db",
        )
        _check(errors, bool(captured_cmds), "M6 smoke explicit: subprocess not called")
        if captured_cmds:
            cmd = captured_cmds[-1]
            _check(errors, "--profile" in cmd and "daily-open-close-proxy-v1" in cmd,
                   f"M6 smoke explicit profile missing in {cmd}")
            _check(errors, "--db-path" in cmd and explicit_db in cmd
                   and cmd[cmd.index("--db-path") + 1] == explicit_db,
                   f"M6 smoke explicit db_path missing in {cmd}")
        _call_caught(
            lambda: rsb.run_smoke_backtest(
                qs_file, cap_ready, start="2024-01-01", end="2024-02-01",
                profile_id="daily-bar-v1", db_path=None),
            errors, "M6 smoke no db",
        )
        _check(errors, bool(captured_cmds) and "--db-path" not in captured_cmds[-1],
               f"M6 smoke default must omit --db-path: {captured_cmds[-1] if captured_cmds else None}")

    # --- B. orchestrate_source unified profile/db + _inspect_capabilities db priority ---
    src = _write_minimal_strategy(tmp_path / "orch", "probe_strategy.py")
    start, end = "2024-01-02", "2024-02-01"
    explicit = str((tmp_path / "orch_explicit.db").resolve())
    cap_records: list[dict] = []
    smoke_records: list[dict] = []

    def cap_spy(strategy_id, profile_id, *args, **kwargs):
        cap_records.append({
            "strategy_id": strategy_id, "profile_id": profile_id,
            "kwargs": dict(kwargs),
        })
        return _fake_capability_report(strategy_id, profile_id)

    def smoke_spy(qs_path, capability_report, *args, **kwargs):
        smoke_records.append(dict(kwargs))
        profile = kwargs.get("profile_id", "daily-bar-v1")
        db = kwargs.get("db_path")
        return _fake_smoke_result(profile, db)

    monkeypatch.setattr(orch, "_inspect_capabilities", cap_spy)
    monkeypatch.setattr(orch, "run_smoke_backtest", smoke_spy)
    rc_explicit = _call_caught(
        lambda: orch.orchestrate_source(
            src, start=start, end=end, out_dir=tmp_path / "orch_explicit_out",
            run_smoke=True, db_path=explicit, engine_profile="daily-open-close-proxy-v1",
            target="dual"),
        errors, "M6 orchestrate_source explicit",
    )
    _check(errors, bool(cap_records) and bool(smoke_records),
           "M6 explicit: capability/smoke spy not invoked")
    if cap_records:
        _check(errors, cap_records[-1]["profile_id"] == "daily-open-close-proxy-v1",
               f"M6 explicit capability profile wrong: {cap_records[-1]['profile_id']!r}")
        _check(errors, cap_records[-1]["kwargs"].get("db_path") == explicit,
               f"M6 explicit capability db_path wrong: {cap_records[-1]['kwargs']}")
    if smoke_records:
        _check(errors, smoke_records[-1].get("profile_id") == "daily-open-close-proxy-v1",
               f"M6 explicit smoke profile wrong: {smoke_records[-1].get('profile_id')!r}")
        _check(errors, smoke_records[-1].get("db_path") == explicit,
               f"M6 explicit smoke db_path wrong: {smoke_records[-1].get('db_path')!r}")
    if isinstance(rc_explicit, dict):
        _check(errors, rc_explicit.get("profile", {}).get("engine_profile_id") == "daily-bar-v1",
               "M6 run_card.profile_id residual must stay daily-bar-v1 (not changed in this batch)")

    cap_records.clear()
    smoke_records.clear()
    rc_default = _call_caught(
        lambda: orch.orchestrate_source(
            src, start=start, end=end, out_dir=tmp_path / "orch_default_out",
            run_smoke=True, db_path=None, engine_profile=None, target="dual"),
        errors, "M6 orchestrate_source default",
    )
    if cap_records:
        _check(errors, cap_records[-1]["profile_id"] == "daily-bar-v1",
               f"M6 default capability profile wrong: {cap_records[-1]['profile_id']!r}")
        _check(errors, "db_path" in cap_records[-1]["kwargs"]
               and cap_records[-1]["kwargs"].get("db_path") is None,
               "M6 default capability must receive db_path=None explicitly")
    else:
        errors.append("M6 default: capability spy not invoked")
    if smoke_records:
        _check(errors, smoke_records[-1].get("profile_id") == "daily-bar-v1",
               f"M6 default smoke profile wrong: {smoke_records[-1].get('profile_id')!r}")
        _check(errors, "db_path" in smoke_records[-1]
               and smoke_records[-1].get("db_path") is None,
               "M6 default smoke must receive db_path=None explicitly")
    else:
        errors.append("M6 default: smoke spy not invoked")
    if isinstance(rc_default, dict):
        _check(errors, rc_default.get("profile", {}).get("engine_profile_id") == "daily-bar-v1",
               "M6 default run_card.profile_id residual must stay daily-bar-v1")

    # _inspect_capabilities: explicit db wins; None falls back to _paths.db_path()
    orig_inspect_cap = real_inspect_cap
    monkeypatch.setattr(orch, "_inspect_capabilities", orig_inspect_cap)
    import importlib.util
    import quantstudio._paths as qs_paths
    default_db = tmp_path / "default_from_paths.db"
    monkeypatch.setattr(qs_paths, "db_path", lambda: default_db)
    inspect_seen: list[dict] = []

    def fake_inspect_inner(db_path_arg, profile, strategy_id, out_dir=None):
        inspect_seen.append({"db": db_path_arg, "profile": profile, "strategy_id": strategy_id})
        return _fake_capability_report(strategy_id, profile)

    class _FakeLoader:
        def exec_module(self, mod):
            pass

    monkeypatch.setattr(
        importlib.util, "spec_from_file_location",
        lambda *a, **k: SimpleNamespace(loader=_FakeLoader()),
    )
    monkeypatch.setattr(
        importlib.util, "module_from_spec",
        lambda spec: SimpleNamespace(inspect=fake_inspect_inner),
    )
    if "db_path" in inspect.signature(orig_inspect_cap).parameters:
        _call_caught(lambda: orig_inspect_cap("sid", "prof", db_path=explicit),
                     errors, "M6 _inspect_capabilities explicit")
        _check(errors, bool(inspect_seen)
               and Path(str(inspect_seen[-1]["db"])) == Path(explicit)
               and inspect_seen[-1]["profile"] == "prof",
               f"M6 _inspect_capabilities explicit db not prioritized: {inspect_seen[-1:]}")
        _call_caught(lambda: orig_inspect_cap("sid", "prof"),
                     errors, "M6 _inspect_capabilities default")
        _check(errors, bool(inspect_seen)
               and Path(str(inspect_seen[-1]["db"])) == Path(default_db),
               f"M6 _inspect_capabilities default db fallback wrong: {inspect_seen[-1:]}")
    else:
        errors.append("M6 _inspect_capabilities missing db_path parameter")

    # --- C. three-end synthesis + 3 single-end mutation detections ---
    db = str((tmp_path / "three_end.db").resolve())
    other_cli = str((tmp_path / "three_end_other_cli.db").resolve())
    other_web = str((tmp_path / "three_end_other_web.db").resolve())
    src3 = _write_minimal_strategy(tmp_path / "three", "three_probe.py")
    start3, end3 = "2024-01-02", "2024-02-01"
    base = tmp_path / "three"
    prelude = _three_end_prelude()

    def cli_script(out_base: Path, db_value: str) -> str:
        return prelude + (
            "from quantstudio.strategy_compiler.cli import main as cli_main\n"
            f"rc = cli_main(['import', {str(src3)!r}, '--out', {str(out_base)!r},\n"
            f"               '--start', {start3!r}, '--end', {end3!r},\n"
            f"               '--db-path', {db_value!r}, '--target', 'dual'])\n"
            "raise SystemExit(int(rc))\n"
        )

    def web_script(out_parent: Path, manifest: Path, progress: Path,
                   db_value: str, job_id: str) -> str:
        return prelude + (
            "from quantstudio.web.jobs import ptrade_convert_child\n"
            + f"argv = ['--job-id', {job_id!r}, '--strategy', {str(src3)!r},\n"
             f"        '--start', {start3!r}, '--end', {end3!r},\n"
             f"        '--out-parent', {str(out_parent)!r}, '--db-path', {db_value!r},\n"
             f"        '--db-path-requested', {db_value!r},\n"
             f"        '--manifest', {str(manifest)!r}, '--progress', {str(progress)!r},\n"
             f"        '--smoke']\n"
            + "rc = ptrade_convert_child.main(argv)\n"
            + "raise SystemExit(int(rc))\n"
        )

    def direct_run(out_base: Path, db_value: str, profile: str):
        monkeypatch.setattr(orch, "_inspect_capabilities",
                            lambda strategy_id, profile_id, db_path=None: _fake_capability_report(
                                strategy_id, profile_id))
        monkeypatch.setattr(orch, "run_smoke_backtest",
                            lambda qs_path, capability_report, start=None, end=None,
                            profile_id="daily-bar-v1", *, timeout=600, db_path=None:
                            _fake_smoke_result(profile_id, db_path))
        return orch.orchestrate_source(
            src3, start=start3, end=end3, out_dir=out_base, run_smoke=True,
            db_path=db_value, engine_profile=profile, target="dual")

    # baseline CLI
    cli_out = base / "cli_out"
    pr_cli = _run_python_script(cli_script(cli_out, db), tmp_path)
    _check(errors, pr_cli.returncode == 0,
           f"M6 three-end CLI rc={pr_cli.returncode} stderr={pr_cli.stderr[-300:]}")
    cli_sd = _find_strategy_dir(cli_out)

    # baseline shared orchestrate_source (PyQt-side shared kernel)
    direct_out = base / "direct_out"
    rc_direct = _call_caught(lambda: direct_run(direct_out, db, "daily-bar-v1"),
                             errors, "M6 three-end direct")
    _check(errors, isinstance(rc_direct, dict) and rc_direct.get("status") == "PASS",
           f"M6 three-end direct status unexpected: {rc_direct.get('status') if isinstance(rc_direct, dict) else rc_direct!r}")
    direct_sd = _find_strategy_dir(direct_out)

    # baseline Web child
    web_out = base / "web_out"
    web_out.mkdir(parents=True, exist_ok=True)
    manifest, progress = _prepare_web_job(base, "job1")
    pr_web = _run_python_script(web_script(web_out, manifest, progress, db, "job1"), tmp_path)
    _check(errors, pr_web.returncode == 0,
           f"M6 three-end web child rc={pr_web.returncode} stderr={pr_web.stderr[-300:]}")
    web_sd = _find_strategy_dir(web_out)

    sigs = [_artifact_signature(x) for x in (cli_sd, direct_sd, web_sd)]
    _check(errors, all(s is not None for s in sigs),
           f"M6 three-end missing artifact signatures: {sigs}")
    if all(s is not None for s in sigs):
        _check(errors, sigs[0] == sigs[1] == sigs[2],
               f"M6 three-end artifacts differ: cli={sigs[0]} direct={sigs[1]} web={sigs[2]}")

    # Single-end injection detection: mutate one end at a time, compare to baseline signature.
    # 1) CLI: different db path changes the smoke command in run_card.
    inj_cli_out = base / "inj_cli_out"
    pr_inj_cli = _run_python_script(cli_script(inj_cli_out, other_cli), tmp_path)
    inj_cli_sig = _artifact_signature(_find_strategy_dir(inj_cli_out))
    _check(errors, pr_inj_cli.returncode == 0 and inj_cli_sig is not None
           and sigs[0] is not None and inj_cli_sig != sigs[0],
           "M6 single-end injection CLI not detected")

    # 2) shared kernel: different engine_profile changes the smoke profile in run_card.
    inj_direct_out = base / "inj_direct_out"
    rc_inj_direct = _call_caught(
        lambda: direct_run(inj_direct_out, db, "daily-open-close-proxy-v1"),
        errors, "M6 single-end injection direct",
    )
    inj_direct_sig = _artifact_signature(_find_strategy_dir(inj_direct_out))
    _check(errors, isinstance(rc_inj_direct, dict) and inj_direct_sig is not None
           and sigs[1] is not None and inj_direct_sig != sigs[1],
           "M6 single-end injection shared orchestrate_source not detected")

    # 3) Web child: different db path changes the smoke command in run_card.
    inj_web_out = base / "inj_web_out"
    inj_web_out.mkdir(parents=True, exist_ok=True)
    manifest_inj, progress_inj = _prepare_web_job(base, "job2")
    pr_inj_web = _run_python_script(
        web_script(inj_web_out, manifest_inj, progress_inj, other_web, "job2"),
        tmp_path,
    )
    inj_web_sig = _artifact_signature(_find_strategy_dir(inj_web_out))
    _check(errors, pr_inj_web.returncode == 0 and inj_web_sig is not None
           and sigs[2] is not None and inj_web_sig != sigs[2],
           "M6 single-end injection Web child not detected")

    assert not errors, "\n".join(errors)


# ---------------------------------------------------------------------------
# M7: run_ptrade_strategy _VALUE_FLAGS / --db-path parsing / compare engine.config
# ---------------------------------------------------------------------------
def test_m7_run_ptrade_strategy_db_path_and_compare_engine_config(tmp_path: Path, monkeypatch):
    errors: list[str] = []
    import quantstudio.backtest.run_ptrade_strategy as rps

    expected_db = (tmp_path / "synthetic.db").resolve()
    expected_db.parent.mkdir(parents=True, exist_ok=True)
    expected_db.write_bytes(b"")
    raw_db = str(tmp_path / "subdir" / ".." / "synthetic.db")
    raw_src = str(_write_minimal_strategy(tmp_path, "probe_strategy.py"))
    profile = "daily-open-close-proxy-v1"
    start, end = "2024-01-01", "2024-02-01"
    ptrade_dir = tmp_path / "ptrade_sample"
    ptrade_dir.mkdir(parents=True, exist_ok=True)
    default_db = tmp_path / "default.db"
    default_db.write_bytes(b"")
    monkeypatch.setattr(rps, "db_path", lambda: default_db)
    monkeypatch.setattr(rps, "_db_is_locked", lambda db: False)
    monkeypatch.setattr(rps, "_check_data_readiness", lambda db: True)

    _check(errors, "--db-path" in getattr(rps, "_VALUE_FLAGS", set()),
           "M7 _VALUE_FLAGS missing --db-path")
    argv = [
        "--db-path", raw_db, "--profile", profile, "--match-price", "next_open",
        "--slippage", "0.0005", "--ptrade-dir", str(ptrade_dir), "--compare",
        raw_src, start, end,
    ]
    _check(errors, rps._is_flag_value(argv, raw_db),
           "M7 _is_flag_value fails to recognize --db-path value")

    sentinel_config = SimpleNamespace(data_source="duckdb_provider", marker="engine.config")
    bt_calls: list[dict] = []
    cmp_calls: list[dict] = []

    def fake_run_backtest(strategy_path, bstart, bend, **kwargs):
        bt_calls.append({
            "strategy_path": str(strategy_path), "start": bstart, "end": bend,
            "kwargs": dict(kwargs),
        })
        out_dir = tmp_path / "bt_out"
        out_dir.mkdir(parents=True, exist_ok=True)
        result = SimpleNamespace(report=lambda: None, nav_history=[], trade_records=[])
        engine = SimpleNamespace(config=sentinel_config)
        return result, out_dir, engine

    def fake_compare(local_result, pdir, output_report, strategy_name, config):
        cmp_calls.append({
            "ptrade_dir": pdir, "output_report": output_report,
            "strategy_name": strategy_name, "config": config,
        })
        return 0

    monkeypatch.setattr(rps, "run_backtest", fake_run_backtest)
    monkeypatch.setattr(rps, "_run_compare", fake_compare)
    monkeypatch.setattr(sys, "argv", ["run_ptrade_strategy.py"] + argv)
    exit_rc = _call_caught(lambda: rps.main(), errors, "M7 main --compare")
    _check(errors, exit_rc == 0, f"M7 main --compare exit expected 0 got {exit_rc!r}")
    _check(errors, bool(bt_calls), "M7 main: run_backtest never called")
    if bt_calls:
        call = bt_calls[-1]
        _check(errors, call["strategy_path"] == raw_src,
               f"M7 position arg strategy_path corrupted: {call['strategy_path']!r}")
        _check(errors, call["start"] == start and call["end"] == end,
               f"M7 position args corrupted: start={call['start']!r} end={call['end']!r}")
        _check(errors, call["kwargs"].get("db_path") == expected_db,
               f"M7 run_backtest db_path expected {expected_db} got {call['kwargs'].get('db_path')!r}")
        _check(errors, call["kwargs"].get("engine_profile") == profile,
               f"M7 engine_profile wrong: {call['kwargs'].get('engine_profile')!r}")
        cost = call["kwargs"].get("cost")
        _check(errors, cost is not None and abs(float(cost.slippage_rate) - 0.0005) < 1e-12,
               "M7 --slippage cost not propagated")
    _check(errors, bool(cmp_calls), "M7 _run_compare not called")
    if cmp_calls:
        _check(errors, cmp_calls[-1]["config"] is sentinel_config,
               f"M7 _run_compare config expected engine.config, got {cmp_calls[-1]['config']!r}")
        _check(errors, cmp_calls[-1]["ptrade_dir"] == str(ptrade_dir),
               "M7 _run_compare ptrade_dir wrong")

    assert not errors, "\n".join(errors)
