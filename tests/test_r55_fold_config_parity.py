from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROJECT_ROOT / "skills" / "quantstudio-strategy-compiler" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_robustness_suite as rrs  # noqa: E402
from quantstudio.backtest.backtest_engine import BacktestEngine, EngineConfig  # noqa: E402


def _write_bom_crlf_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    lines = [",".join(header)] + [",".join(r) for r in rows]
    payload = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    path.write_bytes(b"\xef\xbb\xbf" + payload)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_workspace(
    tmp_path: Path,
    *,
    semantics_version: str = "0.4.0-next_open_basket",
    match_price_mode: str = "next_open",
) -> tuple[Path, Path]:
    ws = tmp_path / "ws"
    run_dir = ws / "primary_run"
    run_dir.mkdir(parents=True, exist_ok=True)
    dates = pd.bdate_range("2024-01-02", periods=300)
    nav = np.linspace(100000.0, 120000.0, len(dates))
    bench = np.linspace(100.0, 105.0, len(dates))

    ds = pd.DataFrame(
        {
            "date": dates.strftime("%Y-%m-%d"),
            "total_asset": nav,
            "cash": 1000.0,
            "market_value": nav - 1000.0,
            "benchmark": bench,
            "positions": 5,
            "daily_return": [0.0] + list(nav[1:] / nav[:-1] - 1.0),
        }
    )
    ds.to_csv(run_dir / "daily_stats.csv", index=False)

    _write_bom_crlf_csv(
        run_dir / "config.csv",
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
            "fixed_slippage",
            "match_price_mode",
            "engine_semantics_version",
            "min_rebalance_pct",
        ],
        [
            [
                "dummy_strategy.py",
                "dummy_strategy",
                dates[0].strftime("%Y-%m-%d"),
                dates[-1].strftime("%Y-%m-%d"),
                "100000",
                "0.0003",
                "0.1",
                "0.0",
                "0.0",
                "0.0005",
                "0.01",
                match_price_mode,
                semantics_version,
                "0.005",
            ]
        ],
    )

    tr = pd.DataFrame(
        {
            "datetime": ["2024-01-05", "2024-02-05"] * 6,
            "code": ["510300.SH", "510300.SH"] * 6,
            "action": ["buy", "sell"] * 6,
            "volume": [100, 100] * 6,
            "price": [4.0, 4.2] * 6,
            "commission": [0.1, 0.1] * 6,
            "tax": [0.0, 0.0] * 6,
            "pnl": [0.0, 19.8] * 6,
            "amount": [400.0, 420.0] * 6,
        }
    )
    tr.to_csv(run_dir / "trades.csv", index=False)

    rt = pd.DataFrame({"pnl": [19.8] * 12})
    rt.to_csv(run_dir / "round_trips.csv", index=False)

    ev_path = ws / "user_backtest_evidence.json"
    ev_path.write_text(
        json.dumps(
            {
                "evidence_version": "2.1",
                "strategy_id": "test_parity_strategy",
                "result_dir": str(run_dir),
                "artifacts": {
                    "config_csv": {
                        "path": str(run_dir / "config.csv"),
                        "sha256": _sha256(run_dir / "config.csv"),
                    },
                    "daily_stats_csv": {
                        "path": str(run_dir / "daily_stats.csv"),
                        "sha256": _sha256(run_dir / "daily_stats.csv"),
                    },
                    "trades_csv": {
                        "path": str(run_dir / "trades.csv"),
                        "sha256": _sha256(run_dir / "trades.csv"),
                    },
                    "log_file": {
                        "path": "primary.log",
                        "sha256": hashlib.sha256(b"ok").hexdigest(),
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return ev_path, ws


def test_bom_crlf_config_csv_and_callback_basket_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    strat = tmp_path / "dummy_strategy.py"
    strat.write_text("def initialize(context):\n    pass\n", encoding="utf-8")
    fold_cfg = tmp_path / "fold_config.csv"
    _write_bom_crlf_csv(
        fold_cfg,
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
            "fixed_slippage",
            "match_price_mode",
            "engine_semantics_version",
            "min_rebalance_pct",
        ],
        [
            [
                str(strat),
                "dummy_strategy",
                "2024-01-02",
                "2024-06-01",
                "100000",
                "0.0003",
                "0.1",
                "0.0",
                "0.0",
                "0.0005",
                "0.01",
                "next_open",
                "0.4.0-next_open_basket",
                "0.005",
            ]
        ],
    )

    captured: dict = {}

    def fake_run_backtest(strategy_path, start, end, **kwargs):
        captured["strategy_path"] = strategy_path
        captured["start"] = start
        captured["end"] = end
        captured.update(kwargs)
        out = tmp_path / "fold_out"
        out.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(), out, SimpleNamespace()

    import quantstudio.backtest.run_ptrade_strategy as rps

    monkeypatch.setattr(rps, "run_backtest", fake_run_backtest)
    ok, real_out = rrs._run_engine(fold_cfg, tmp_path / "fold_dir", PROJECT_ROOT, workspace=tmp_path)
    assert ok is True
    assert real_out == tmp_path / "fold_out"
    assert captured["match_price_mode"] == "next_open"
    assert captured["engine_profile"] == "daily-bar-v1"
    assert captured["rebalance_mode"] == "callback_basket"
    assert captured["etf_t0"] is False
    cost = captured["cost"]
    assert cost is not None
    assert cost.commission_rate == pytest.approx(0.0003)
    assert cost.min_commission == pytest.approx(0.1)
    assert cost.stamp_tax_rate == pytest.approx(0.0)
    assert cost.transfer_fee_rate == pytest.approx(0.0)
    assert cost.slippage_rate == pytest.approx(0.0005)
    assert cost.fixed_slippage == pytest.approx(0.01)


@pytest.mark.parametrize(
    ("semantics_version", "match_price_mode", "expected_profile", "expected_rebalance"),
    [
        ("0.1.0-legacy", "close", "daily-bar-v1", "legacy"),
        ("0.1.0-legacy", "open", "daily-bar-v1", "legacy"),
        ("0.2.0-next_open_pending", "next_open", "daily-bar-v1", "legacy"),
        ("0.4.0-next_open_basket", "next_open", "daily-bar-v1", "callback_basket"),
        ("0.5.0-daily-open-close-proxy", "close", "daily-open-close-proxy-v1", "legacy"),
    ],
)
def test_all_engine_semantics_mappings_match_backtest_engine(
    tmp_path: Path,
    semantics_version: str,
    match_price_mode: str,
    expected_profile: str,
    expected_rebalance: str,
) -> None:
    resolved = rrs._resolve_fold_engine_params(
        {
            "engine_semantics_version": semantics_version,
            "match_price_mode": match_price_mode,
        }
    )
    assert resolved["engine_profile"] == expected_profile
    assert resolved["rebalance_mode"] == expected_rebalance
    assert resolved["etf_t0"] is False

    # Verify parity directly against BacktestEngine.engine_semantics_version
    cfg = EngineConfig(
        db_path=tmp_path / "dummy.db",
        output_dir=tmp_path / "out",
        research_dir=tmp_path / "res",
        rebalance_mode=resolved["rebalance_mode"],
    )
    eng = BacktestEngine(
        db_path=str(tmp_path / "dummy.db"),
        config=cfg,
        strategy={},
        start="2024-01-02",
        end="2024-01-10",
        match_price_mode=match_price_mode,
        engine_profile=resolved["engine_profile"],
        etf_t0=resolved["etf_t0"],
    )
    assert eng.engine_semantics_version == semantics_version


@pytest.mark.parametrize(
    ("semantics_version", "match_price_mode"),
    [
        ("0.3.0-minute-bar", "close"),
        ("0.9.9-unknown", "close"),
        ("", "next_open"),
        ("0.4.0-next_open_basket", "close"),
        ("0.1.0-legacy", "next_open"),
        ("0.2.0-next_open_pending", "open"),
    ],
)
def test_unknown_and_minute_bar_fail_closed(
    tmp_path: Path,
    semantics_version: str,
    match_price_mode: str,
) -> None:
    with pytest.raises(ValueError):
        rrs._resolve_fold_engine_params(
            {
                "engine_semantics_version": semantics_version,
                "match_price_mode": match_price_mode,
            }
        )

    if semantics_version in ("0.3.0-minute-bar", "0.9.9-unknown"):
        ev_path, ws = _make_workspace(
            tmp_path / "ws_case",
            semantics_version=semantics_version,
            match_price_mode=match_price_mode,
        )
        rc = rrs.main(
            [
                "--evidence",
                str(ev_path),
                "--workspace",
                str(ws),
                "--project-root",
                str(PROJECT_ROOT),
            ]
        )
        assert rc == 4
        assert not (ws / "robustness" / "robustness_report_iter0.json").exists()


def test_config_drift_blocks_g5_and_passes_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ev_path, ws = _make_workspace(
        tmp_path,
        semantics_version="0.4.0-next_open_basket",
        match_price_mode="next_open",
    )

    fold_counter = {"n": 0}

    def fake_run_engine(fold_cfg: Path, fold_dir: Path, project_root: Path, workspace: Path | None = None):
        fold_counter["n"] += 1
        out_dir = tmp_path / f"fake_fold_{fold_counter['n']}"
        out_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.bdate_range("2024-01-02", periods=60)
        ds = pd.DataFrame(
            {
                "date": dates.strftime("%Y-%m-%d"),
                "total_asset": np.linspace(100000.0, 120000.0, len(dates)),
                "benchmark": np.linspace(100.0, 102.0, len(dates)),
            }
        )
        ds.to_csv(out_dir / "daily_stats.csv", index=False)
        pd.DataFrame({"pnl": [10.0, 12.0]}).to_csv(out_dir / "round_trips.csv", index=False)
        # Inject drift: primary is 0.4.0-next_open_basket, fold output pretends 0.2.0-next_open_pending
        _write_bom_crlf_csv(
            out_dir / "config.csv",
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
                "fixed_slippage",
                "match_price_mode",
                "engine_semantics_version",
                "min_rebalance_pct",
            ],
            [
                [
                    "dummy_strategy.py",
                    "dummy_strategy",
                    dates[0].strftime("%Y-%m-%d"),
                    dates[-1].strftime("%Y-%m-%d"),
                    "100000",
                    "0.0003",
                    "0.1",
                    "0.0",
                    "0.0",
                    "0.0005",
                    "0.01",
                    "next_open",
                    "0.2.0-next_open_pending",
                    "0.005",
                ]
            ],
        )
        return True, out_dir

    monkeypatch.setattr(rrs, "_run_engine", fake_run_engine)
    rc = rrs.run_suite(ev_path, ws, PROJECT_ROOT, skip_wf=False, iteration_count=0)
    assert rc == 3
    rep_path = ws / "robustness" / "robustness_report_iter0.json"
    assert rep_path.exists()
    assert rrs._validate_against_schema(rep_path) is True
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    assert rep["gates"]["G5"]["result"] == "FAIL"
    assert "CONFIG_DRIFT" in rep["gates"]["G5"]["detail"]
    assert rep["overall"] == "FAILED"
    assert rep["wf"]["config_parity_ok"] is False
    assert rep["wf"]["resolved_engine_params"]["engine_semantics_version"] == "0.4.0-next_open_basket"
    assert rep["wf"]["resolved_engine_params"]["rebalance_mode"] == "callback_basket"
    assert rep["wf"]["resolved_engine_params"]["cost_source"] == "config_csv"
    assert rep["wf"]["resolved_engine_params"]["cost_defaulted_fields"] == []


def test_derive_fold_config_tolerates_bom_crlf(tmp_path: Path) -> None:
    primary_cfg = tmp_path / "config.csv"
    _write_bom_crlf_csv(
        primary_cfg,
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
            "fixed_slippage",
            "match_price_mode",
            "engine_semantics_version",
            "min_rebalance_pct",
        ],
        [
            [
                "etf_theme_rotation_quantstudio.py",
                "etf_theme_rotation_quantstudio",
                "2024-01-02",
                "2025-12-31",
                "100000",
                "0.0003",
                "0.1",
                "0.0",
                "0.0",
                "0.0",
                "0.0",
                "next_open",
                "0.4.0-next_open_basket",
                "0.005",
            ]
        ],
    )
    out = rrs.derive_fold_config(
        primary_cfg,
        {"fold_index": 1, "start": "2024-01-02", "end": "2024-05-31", "trade_days": 97},
        tmp_path / "fold_1",
    )
    raw = out.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    row = pd.read_csv(out, dtype=str).iloc[0]
    assert row["start_time"] == "2024-01-02"
    assert row["end_time"] == "2024-05-31"
    assert row["engine_semantics_version"] == "0.4.0-next_open_basket"
    assert row["min_rebalance_pct"] == "0.005"


@pytest.mark.parametrize(
    ("raw_val", "should_raise"),
    [
        ("true", True),
        ("True", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("maybe", True),
        ("2", True),
        ("false", False),
        ("0", False),
        ("no", False),
        ("off", False),
        ("", False),
    ],
)
def test_etf_t0_bool_parsing_fail_closed(raw_val: str, should_raise: bool) -> None:
    cfg = {
        "engine_semantics_version": "0.1.0-legacy",
        "match_price_mode": "close",
        "etf_t0": raw_val,
    }
    if should_raise:
        with pytest.raises(ValueError):
            rrs._resolve_fold_engine_params(cfg)
    else:
        resolved = rrs._resolve_fold_engine_params(cfg)
        assert resolved["etf_t0"] is False


def test_cost_defaulted_fields_annotated_as_default_trade_cost() -> None:
    partial = rrs._resolve_fold_engine_params(
        {
            "engine_semantics_version": "0.4.0-next_open_basket",
            "match_price_mode": "next_open",
            "commission_rate": "0.0003",
            "slippage_rate": "0.0",
        }
    )
    assert partial["cost_source"] == "config_csv_plus_DEFAULT_TRADE_COST"
    assert partial["cost_defaulted_fields"] == [
        "min_commission",
        "stamp_tax_rate",
        "transfer_fee_rate",
        "fixed_slippage",
    ]
    assert partial["cost_kwargs"] == {"commission_rate": 0.0003, "slippage_rate": 0.0}

    none_cfg = rrs._resolve_fold_engine_params(
        {
            "engine_semantics_version": "0.1.0-legacy",
            "match_price_mode": "close",
        }
    )
    assert none_cfg["cost_source"] == "DEFAULT_TRADE_COST"
    assert len(none_cfg["cost_defaulted_fields"]) == 6
    assert none_cfg["cost_kwargs"] == {}


def test_wf_resolved_params_and_parity_ok_true_passes_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jsonschema

    ev_path, ws = _make_workspace(
        tmp_path / "run_ok",
        semantics_version="0.4.0-next_open_basket",
        match_price_mode="next_open",
    )
    fold_counter = {"n": 0}

    def fake_run_engine_ok(fold_cfg: Path, fold_dir: Path, project_root: Path, workspace: Path | None = None):
        fold_counter["n"] += 1
        out_dir = tmp_path / "run_ok" / f"out_{fold_counter['n']}"
        out_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.bdate_range("2024-01-02", periods=60)
        pd.DataFrame(
            {
                "date": dates.strftime("%Y-%m-%d"),
                "total_asset": np.linspace(100000.0, 120000.0, len(dates)),
                "benchmark": np.linspace(100.0, 102.0, len(dates)),
            }
        ).to_csv(out_dir / "daily_stats.csv", index=False)
        pd.DataFrame({"pnl": [10.0, 12.0]}).to_csv(out_dir / "round_trips.csv", index=False)
        _write_bom_crlf_csv(
            out_dir / "config.csv",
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
                "fixed_slippage",
                "match_price_mode",
                "engine_semantics_version",
                "min_rebalance_pct",
            ],
            [
                [
                    "dummy_strategy.py",
                    "dummy_strategy",
                    dates[0].strftime("%Y-%m-%d"),
                    dates[-1].strftime("%Y-%m-%d"),
                    "100000",
                    "0.0003",
                    "0.1",
                    "0.0",
                    "0.0",
                    "0.0005",
                    "0.01",
                    "next_open",
                    "0.4.0-next_open_basket",
                    "0.005",
                ]
            ],
        )
        return True, out_dir

    monkeypatch.setattr(rrs, "_run_engine", fake_run_engine_ok)
    rc = rrs.run_suite(ev_path, ws, PROJECT_ROOT, skip_wf=False, iteration_count=0)
    assert rc == 0
    rep_path = ws / "robustness" / "robustness_report_iter0.json"
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    schema = json.loads((rrs.SKILL_DIR / "schemas" / "robustness_report.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(rep, schema)
    assert rrs._validate_against_schema(rep_path) is True
    assert rep["wf"]["config_parity_ok"] is True
    assert rep["wf"]["resolved_engine_params"]["cost_source"] == "config_csv"
    assert rep["wf"]["resolved_engine_params"]["etf_t0"] is False

    # Also validate --skip-wf path passes schema with null fields
    ev_skip, ws_skip = _make_workspace(
        tmp_path / "run_skip",
        semantics_version="0.4.0-next_open_basket",
        match_price_mode="next_open",
    )
    rrs.run_suite(ev_skip, ws_skip, PROJECT_ROOT, skip_wf=True, iteration_count=0)
    rep_skip_path = ws_skip / "robustness" / "robustness_report_iter0.json"
    rep_skip = json.loads(rep_skip_path.read_text(encoding="utf-8"))
    jsonschema.validate(rep_skip, schema)
    assert rep_skip["wf"]["resolved_engine_params"] is None
    assert rep_skip["wf"]["config_parity_ok"] is None
