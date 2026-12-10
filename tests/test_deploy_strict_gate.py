"""PTrade 严格输入闸门 · 分支验收（老师第 30 轮裁定 Q2/Q3）。

背景：M2-P1 交付的 `_p3_input_errors` 曾作为**默认**闸门，导致既有
`tests/test_deploy_pipeline.py` 7 例回归。老师裁定走「最小接口修复」：

| 入口 | 是否传 policy | 行为 |
|---|---|---|
| 旧 CLI / PyQt `run_deploy(config_path)` | 不传 | **保持基线**（PASS），`strict_gate=False` |
| Web 子进程 | 传 `default_policy()` | **启用严格闸门**，`strict_gate=True` |
| `compat=True` | 任意 | 只登记 `params.compat`，不放宽任何闸门 |

本文件只测**严格分支**；旧入口的兼容性由 `tests/test_deploy_pipeline.py`
原有 7 条默认调用作为验收门（老师 Q3 明确要求保留）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from quantstudio.core.path_policy import operator_policy
from quantstudio.ptrade_deploy import runner
from quantstudio.strategy_compiler.source_import import convert_source


@pytest.fixture()
def isolated(tmp_path: Path):
    """隔离的来源根 + 输出根 + 第一跳 convert_source 产物 + 合法 GEN sidecar。"""
    raw_root = tmp_path / "raw_input"
    src_root = tmp_path / "src_root"
    out_root = tmp_path / "out_root"
    raw_root.mkdir()
    src_root.mkdir()
    out_root.mkdir()

    raw_strategy = raw_root / "demo_strategy_raw.py"
    raw_strategy.write_text(
        "# demo\ndef initialize(context):\n    pass\n\ndef handle_data(context, bar):\n    pass\n",
        encoding="utf-8",
    )
    # 正向用例走真实两跳（第一跳 convert_source 产物写入受管 src_root，不搭车豁免）
    hop1 = convert_source(str(raw_strategy), strategy_id="demo_strategy", verbose=False)
    assert getattr(hop1, "converted_code", None), f"第一跳转换失败：{hop1}"
    strategy = src_root / "demo_strategy.py"
    strategy.write_text(hop1.converted_code, encoding="utf-8")
    # 合法 GEN sidecar：`<source>.gen.json`，判据字段为 `gen_ts`
    # （preflight.py:319 `payload.get("gen_ts")`，格式 %Y-%m-%dT%H:%M:%S）
    # 必须【晚于】源文件 mtime，否则触发 IMPORT-FRESHNESS（PD-2026-0019 防假重转）
    import time as _time
    _gen = _time.strftime("%Y-%m-%dT%H:%M:%S", _time.localtime(_time.time() + 60))
    (src_root / "demo_strategy.py.gen.json").write_text(
        json.dumps({"gen_ts": _gen}), encoding="utf-8")

    cfg = tmp_path / "deploy.yaml"
    cfg.write_text(yaml.safe_dump({
        "source": str(strategy),
        "output": {"root": str(out_root)},
        "strategy_id": "demo_strategy",
    }, allow_unicode=True), encoding="utf-8")

    policy = operator_policy(source_roots=(src_root,),
                             output_roots=(out_root,),
                             allow_arbitrary=False)
    return {"cfg": cfg, "policy": policy, "src_root": src_root,
            "out_root": out_root, "strategy": strategy, "tmp": tmp_path}


# ---------------------------------------------------------------- 严格分支


def test_strict_gate_enabled_when_policy_passed(isolated):
    """传 policy ⇒ strict_gate=True（闸门启用）。"""
    d = runner.run_deploy(str(isolated["cfg"]),
                          policy=isolated["policy"]).to_dict()
    assert d["params"]["strict_gate"] is True


def test_strict_gate_accepts_isolated_roots(isolated):
    """严格分支在合法隔离根 + 合法 GEN sidecar 下应通过 P0。"""
    d = runner.run_deploy(str(isolated["cfg"]),
                          policy=isolated["policy"]).to_dict()
    p0 = d["stages"].get("P0_preflight", {})
    assert p0.get("status") != "FAIL", f"P0 不应 FAIL：{p0.get('reason')}"


def test_strict_gate_rejects_source_outside_roots(isolated, tmp_path: Path):
    """严格分支拒绝来源不在白名单。"""
    outside = tmp_path / "outside" / "x.py"
    outside.parent.mkdir()
    outside.write_text("# outside\n", encoding="utf-8")
    cfg = tmp_path / "bad.yaml"
    cfg.write_text(yaml.safe_dump({
        "source": str(outside),
        "output": {"root": str(isolated["out_root"])},
    }, allow_unicode=True), encoding="utf-8")

    d = runner.run_deploy(str(cfg), policy=isolated["policy"]).to_dict()
    assert d["status"] == "FAIL"
    reason = d["stages"]["P0_preflight"]["reason"]
    assert "PATH_OUTSIDE_ALLOWED" in reason


def test_strict_gate_rejects_missing_gen_sidecar(isolated):
    """严格分支拒绝无 GEN sidecar 的 legacy 来源。"""
    (isolated["src_root"] / "demo_strategy.py.gen.json").unlink()
    d = runner.run_deploy(str(isolated["cfg"]),
                          policy=isolated["policy"]).to_dict()
    assert d["status"] == "FAIL"
    assert "GEN sidecar" in d["stages"]["P0_preflight"]["reason"]


# ---------------------------------------------------------------- 旧入口基线


def test_legacy_entry_keeps_baseline(isolated):
    """不传 policy ⇒ 保持基线行为（strict_gate=False）。"""
    d = runner.run_deploy(str(isolated["cfg"])).to_dict()
    assert d["params"]["strict_gate"] is False


def test_legacy_entry_not_blocked_by_gate(tmp_path: Path):
    """旧入口不因新增闸门而拒绝原本可用的配置（老师 Q1 的核心要求）。

    用既有 pipeline fixture（source/output 均不在受管根内）验证：
    旧调用必须仍能走完 P0。
    """
    fix = Path(__file__).parent / "deploy_fixtures" / "deploy_daily_eod.yaml"
    d = runner.run_deploy(str(fix)).to_dict()
    assert d["params"]["strict_gate"] is False
    assert d["stages"].get("P0_preflight", {}).get("status") != "FAIL"


# ---------------------------------------------------------------- compat


def test_compat_only_audits_never_relaxes(isolated):
    """compat=True 只登记审计，不放宽闸门。"""
    # ① 严格分支 + 合法输入：compat 不影响通过
    ok = runner.run_deploy(str(isolated["cfg"]), compat=True,
                           policy=isolated["policy"]).to_dict()
    assert ok["params"]["compat"] is True

    # ② 严格分支 + 非法输入：compat 不会救活
    (isolated["src_root"] / "demo_strategy.py.gen.json").unlink()
    bad = runner.run_deploy(str(isolated["cfg"]), compat=True,
                            policy=isolated["policy"]).to_dict()
    assert bad["status"] == "FAIL", "compat=True 不得放宽严格闸门"


def test_compat_recorded_in_params_for_legacy(isolated):
    """旧入口 + compat ⇒ params.compat=True 且仍走基线。"""
    d = runner.run_deploy(str(isolated["cfg"]), compat=True).to_dict()
    assert d["params"]["compat"] is True
    assert d["params"]["strict_gate"] is False
