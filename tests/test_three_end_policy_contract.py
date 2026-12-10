# -*- coding: utf-8 -*-
"""M3 第一刀三端（CLI / PyQt / Web）壳层 policy 透传契约测试。

目标：
1. monkeypatch 记录 CLI、PyQt、Web 三端入口实际传入内核 ``run_deploy`` 的 ``policy`` 参数；
2. 独立按契约规格构造 ``expected = operator_policy(source_roots=(repo/"output"/"ptrade_export",),
   output_roots=(repo/"Demo_account_Real_account",), allow_arbitrary=False)``；
3. 断言三端传入值均非空且与 ``expected`` 及 ``runner.default_policy()`` 逐字段相等。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from quantstudio.core.path_policy import PathMode, operator_policy  # noqa: E402
from quantstudio.ptrade_deploy import runner as deploy_runner  # noqa: E402
from quantstudio.ptrade_deploy.runner import DeployReport, StageResult, default_policy  # noqa: E402


def _independent_spec_policy():
    """按契约规格独立构造期望 policy（4.4 防同源：不复用壳层返回对象）。"""
    return operator_policy(
        source_roots=(REPO / "output" / "ptrade_export",),
        output_roots=(REPO / "Demo_account_Real_account",),
        allow_arbitrary=False,
    )


def _assert_matches_default_spec(captured_policy) -> None:
    spec = _independent_spec_policy()
    ref = default_policy()
    assert captured_policy is not None, "壳层必须显式传入 policy，不得依赖 None 兜底"
    assert captured_policy is not spec
    assert captured_policy.mode == PathMode.OPERATOR == spec.mode == ref.mode
    assert captured_policy.source_roots == spec.source_roots == ref.source_roots
    assert captured_policy.target_roots == spec.target_roots == ref.target_roots
    assert captured_policy.output_roots == spec.output_roots == ref.output_roots
    assert captured_policy.allow_arbitrary is False
    assert captured_policy == spec == ref


def test_cli_shell_passes_default_policy(tmp_path, monkeypatch):
    from quantstudio.strategy_compiler.cli import main

    cfg = tmp_path / "deploy.yaml"
    cfg.write_text("strategy_id: s1\n", encoding="utf-8")
    captured: list[dict] = []

    def fake_run_deploy(config_path: str, *, policy=None, compat: bool = False):
        captured.append({"config_path": config_path, "policy": policy, "compat": compat})
        return DeployReport({"P0_preflight": StageResult("P0_preflight", "PASS")}, "PASS")

    monkeypatch.setattr("quantstudio.ptrade_deploy.run_deploy", fake_run_deploy)
    rc = main(["deploy", str(cfg)])
    assert rc == 0
    assert len(captured) == 1
    _assert_matches_default_spec(captured[0]["policy"])


def test_pyqt_shell_passes_default_policy(tmp_path, monkeypatch):
    pytest.importorskip("PyQt6")
    pytest.importorskip("qfluentwidgets")
    from quantstudio.gui.tabs.deploy_tab import run_deploy_kernel

    cfg = tmp_path / "deploy.yaml"
    cfg.write_text("strategy_id: s1\n", encoding="utf-8")
    captured: list[dict] = []

    def fake_run_deploy(config_path: str, *, policy=None, compat: bool = False):
        captured.append({"config_path": config_path, "policy": policy, "compat": compat})
        return DeployReport({"P0_preflight": StageResult("P0_preflight", "PASS")}, "PASS")

    monkeypatch.setattr("quantstudio.ptrade_deploy.run_deploy", fake_run_deploy)
    res = run_deploy_kernel(str(cfg))
    assert res["status"] == "PASS"
    assert len(captured) == 1
    _assert_matches_default_spec(captured[0]["policy"])


def test_web_shell_passes_default_policy(tmp_path, monkeypatch):
    from quantstudio.web.jobs import ptrade_deploy_child as child

    demo_root = tmp_path / "Demo_account_Real_account"
    demo_root.mkdir()
    prod = tmp_path / "demo_ptrade.py"
    prod.write_text("def initialize(context):\n    pass\n", encoding="utf-8")
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    manifest_path = job_dir / "manifest.json"
    captured: list[dict] = []

    class _NoopLock:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _DummyStore:
        def __init__(self, path):
            self.path = Path(path)

        def write(self, doc, **kw):
            self.path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return doc

        def finalize_job(self, doc, **kw):
            self.write(doc)
            return doc

    def fake_child_run_deploy(config_path: str, **kw):
        captured.append({"config_path": config_path, **kw})
        return {
            "status": "FAIL",
            "stages": {"P3_transform": {"status": "FAIL", "reason": "mocked"}},
            "artifacts": {},
            "params": {"strict_gate": True},
        }

    monkeypatch.setattr(child, "DEMO_ROOT", demo_root)
    monkeypatch.setattr(child, "LockScope", _NoopLock)
    monkeypatch.setattr(child, "ManifestStore", _DummyStore)
    monkeypatch.setattr(child, "_run_deploy", fake_child_run_deploy)

    rc = child.main([
        "--job-id", "j_contract_1",
        "--product", str(prod),
        "--name", "demo_strat",
        "--job-dir", str(job_dir),
        "--manifest", str(manifest_path),
    ])
    assert rc == 3  # FAIL mock returns job error exit code 3 after running _run_deploy
    assert len(captured) == 1
    _assert_matches_default_spec(captured[0].get("policy"))


def test_runner_default_policy_is_non_null_strict_operator():
    assert deploy_runner.default_policy() == _independent_spec_policy()
