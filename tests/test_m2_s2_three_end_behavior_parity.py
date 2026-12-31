# -*- coding: utf-8 -*-
"""RFP-M2-003 (M2-S2 / OI-07 / T2): CLI / PyQt / Web 三端防同源行为级 Parity 测试套件。

覆盖 spec §6.2 要求（4 个零碰撞共享能力域，每域 >=3 条，合计 14 条）：
1. deploy_and_handoff（4 条 >= 3）：W2 PTrade 部署与 17 字段交接安全门三端行为 Parity；
2. manual_resolve（3 条 >= 3）：W2 人工检查解除三端行为 Parity；
3. delivery_verify（3 条 >= 3）：交付包只读校验三端行为 Parity（守住 R1-2 / verify-only）；
4. shared_gates_and_inventory_guard（4 条 >= 3）：共享错误码/确认门映射及清单机检自证与反证必红。

防同源硬约束（spec §6.2）：
- 本文件内所有预期规格值（档位、错误码三元组、L1/L2/L3 确认规则、预期产物哈希口径等）
  均按《spec v1.0 / 契约规格》独立构造字面量，严禁从被测模块导入同源常量用于自我断言。
- 全程在 tmp_path + monkeypatch 纯沙盒运行，零写入主仓/真实库，不触发常驻进程。
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


# ---------------------------------------------------------------------------
# 独立规格字面量（防同源：不从被测模块导入同类常量）
# ---------------------------------------------------------------------------

_SPEC_PROFILES = ("daily_eod_1450", "daily_open_0931", "minute_keep")
_SPEC_KEEP_VERSIONS_ALLOWED = (None, 10, 5)
_SPEC_HANDOFF_REF = "spec §5.1 v1.0"
_SPEC_CREATED_AT = "2026-12-15T12:00:00+08:00"
_SPEC_ALIGNMENT_BASIS = "window=2024-01-01..2025-12-31;universe=CSI300;bench=000300.SH"

#: 独立规格表：code -> (HTTP, CLI exit, GUI label)
_SPEC_ERROR_MATRIX: dict[str, tuple[int, int, str]] = {
    "VALIDATION": (422, 2, "参数错误"),
    "NOT_FOUND": (404, 2, "未找到"),
    "CONFLICT": (409, 3, "冲突"),
    "FORBIDDEN": (403, 3, "无权限"),
    "PRODUCTION_READONLY": (403, 3, "生产只读"),
    "X_CONFIRM_REQUIRED": (403, 2, "缺少确认头"),
    "L2_REQUIRED": (422, 2, "缺少 L2 确认"),
    "PATH_OUTSIDE_ALLOWED": (403, 3, "路径越界"),
    "PATH_ARBITRARY_TARGET": (403, 3, "任意目标拒绝"),
    "ARTIFACT_INTEGRITY_FAILED": (409, 9, "产物完整性失败"),
    "KERNEL_ERROR": (500, 8, "内核错误"),
}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _repo_head_sha() -> str:
    return subprocess.check_output(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        text=True,
    ).strip()


def _seed_child_authority(job_id: str, job_dir: Path) -> None:
    """父进程预留写入模拟（仅供 ptrade_deploy_child ManifestStore(enforce=True) 校验）。"""
    job_dir.mkdir(parents=True, exist_ok=True)
    job_path = job_dir / "job.json"
    if not job_path.is_file():
        job_path.write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "kind": "ptrade_deploy",
                    "state": "running",
                    "intent": "none",
                    "attempt": 0,
                    "manual_check": "none",
                    "params": {},
                    "pid": None,
                    "create_time": None,
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "finished_at": None,
                    "exit_code": None,
                    "error": None,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )


def _build_sandbox_ptrade_deploy_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    strategy_id: str = "parity_demo",
    verdict: str = "PASS",
    outside_source: bool = False,
):
    from quantstudio.core.path_policy import operator_policy
    from quantstudio.ptrade_deploy import handoff_manifest as hm
    from quantstudio.ptrade_deploy import runner as deploy_runner
    from quantstudio.ptrade_deploy.quickmode import build_quick_config
    from quantstudio.strategy_compiler.source_import import convert_source
    from quantstudio.web.jobs import ptrade_deploy_child as deploy_child

    raw_root = tmp_path / "raw_src"
    src_root = tmp_path / "output" / "ptrade_export"
    out_root = tmp_path / "Demo_account_Real_account"
    outside_root = tmp_path / "outside_dir"
    for d in (raw_root, src_root, out_root, outside_root):
        d.mkdir(parents=True, exist_ok=True)

    raw_py = raw_root / f"{strategy_id}_local.py"
    raw_py.write_text(
        "# local strategy\n"
        "def initialize(context):\n"
        "    g.max_hold = 5\n\n"
        "def handle_data(context, data):\n"
        "    pass\n",
        encoding="utf-8",
    )
    hop1 = convert_source(str(raw_py), strategy_id=strategy_id, verbose=False)
    assert getattr(hop1, "converted_code", None), f"hop1 convert_source failed: {hop1}"

    target_dir = (outside_root / strategy_id) if outside_source else (src_root / strategy_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    product_py = target_dir / f"{strategy_id}_ptrade.py"
    product_py.write_text(hop1.converted_code, encoding="utf-8")

    gen_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 180))
    Path(str(product_py) + ".gen.json").write_text(
        json.dumps({"strategy_id": strategy_id, "product": product_py.name, "gen_ts": gen_ts}),
        encoding="utf-8",
    )

    align_report = target_dir / "alignment_report.json"
    align_report.write_text(
        json.dumps(
            {
                "artifact_id": strategy_id,
                "alignment_basis": _SPEC_ALIGNMENT_BASIS,
                "alignment_verdict": verdict,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    equiv_report = target_dir / "equiv_report.json"
    equiv_report.write_text(
        json.dumps({"artifact_id": strategy_id, "nav_diff_max": 0.0, "passed": verdict == "PASS"}),
        encoding="utf-8",
    )

    head_sha = _repo_head_sha()
    hm_payload = hm.build_handoff_manifest(
        artifact_id=strategy_id,
        ptrade_backtest_path=str(product_py),
        alignment_report_path=str(align_report),
        alignment_verdict=verdict,
        spec_ref=_SPEC_HANDOFF_REF,
        source_commit_sha=head_sha,
        alignment_basis=_SPEC_ALIGNMENT_BASIS,
        equiv_report_path=str(equiv_report),
        transform_policy="ptrade-default/daily-bar-v1",
        source_strategy_sha256=_sha256_file(raw_py),
        source_strategy_path=str(raw_py),
        db_path_requested="D:/sandbox/quantstudio.db",
        db_path_used="D:/sandbox/quantstudio.db",
        producer_commit=head_sha,
        created_at=_SPEC_CREATED_AT,
    )
    handoff_sidecar = Path(str(product_py) + ".handoff.json")
    handoff_sidecar.write_text(json.dumps(hm_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cfg_path = tmp_path / "deploy.yaml"
    cfg_path.write_text(
        build_quick_config(
            strategy_id,
            str(product_py),
            profile=_SPEC_PROFILES[0],
            output_root=str(out_root),
            dir_name=strategy_id,
            keep_versions=_SPEC_KEEP_VERSIONS_ALLOWED[1],
        ),
        encoding="utf-8",
    )

    captured_policies: list[object] = []
    orig_run_deploy = deploy_runner.run_deploy

    def _sandbox_default_policy():
        p = operator_policy(
            source_roots=(src_root,),
            output_roots=(out_root,),
            allow_arbitrary=False,
        )
        captured_policies.append(p)
        return p

    monkeypatch.setattr(deploy_runner, "default_policy", _sandbox_default_policy)
    monkeypatch.setattr(deploy_child, "DEMO_ROOT", out_root)

    return {
        "strategy_id": strategy_id,
        "src_root": src_root,
        "out_root": out_root,
        "product_py": product_py,
        "cfg_path": cfg_path,
        "captured_policies": captured_policies,
        "orig_run_deploy": orig_run_deploy,
    }


def _collect_output_hashes(out_dir: Path, strategy_id: str) -> dict[str, str]:
    return {
        "product": _sha256_file(out_dir / f"{strategy_id}_trade.py"),
        "report": _sha256_file(out_dir / "report.md"),
        "runbook": _sha256_file(out_dir / "runbook.md"),
    }


def _make_isolated_web_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, token_text: str = "PARITY-TOKEN-01"):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from quantstudio.web.app import create_app
    from quantstudio.web.core import config as web_cfg

    data_root = tmp_path / "web_data"
    data_root.mkdir(parents=True, exist_ok=True)
    token_path = data_root / "web_session.token"
    token_path.write_text(token_text, encoding="utf-8")

    monkeypatch.setenv("QUANTSTUDIO_DATA_ROOT", str(data_root))
    monkeypatch.setattr(web_cfg, "kernel_data_root", lambda: data_root.resolve())
    monkeypatch.setattr(
        web_cfg,
        "gui_aux_paths",
        lambda: {
            "kernel_db": data_root / "quantstudio.db",
            "kernel_quarantine": data_root / "quarantine.db",
        },
    )

    settings = web_cfg.Settings(
        host="127.0.0.1",
        port=8300,
        data_root=data_root,
        token_path=token_path,
        dist_dir=REPO / "webapp" / "dist",
        expect_root=tmp_path,
        db_path=data_root / "quantstudio.db",
        quarantine_path=data_root / "quarantine.db",
        jobs_dir=data_root / "web_agent_audit",
    )
    app = create_app(settings)
    monkeypatch.setattr(app.state.ptrade_deploy_manager, "_exit_confirmed", lambda _job: True)
    client = TestClient(app, base_url="http://127.0.0.1:8300")
    return app, client, data_root, token_path, token_text


def _seed_unconfirmed_deploy_job(data_root: Path, *, job_id: str = "job_parity_01") -> tuple[Path, str]:
    target_dir = data_root / "demo_target"
    target_dir.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for fname, body in (
        ("demo_trade.py", b"# trade product\n"),
        ("report.md", b"# deploy report\n"),
        ("runbook.md", b"# deploy runbook\n"),
    ):
        fp = target_dir / fname
        fp.write_bytes(body)
        artifacts.append(
            {
                "name": fname,
                "path": str(fp),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
        )
    Path(str(target_dir / "demo_trade.py") + ".gen.json").write_text('{"gen_ts": "2026-12-15T00:00:00"}', encoding="utf-8")

    job_dir = data_root / "web_agent_ptrade_deploy" / "deploys" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    job_doc = {
        "job_id": job_id,
        "kind": "ptrade_deploy",
        "state": "unconfirmed",
        "intent": "timeout",
        "attempt": 0,
        "manual_check": "required",
        "target": {"dir": str(target_dir), "name_safe": "demo_target"},
        "target_key": str(target_dir),
        "source": {"path": str(target_dir / "demo_trade.py"), "sha256": "a" * 64},
        "report": {"path": str(target_dir / "report.md"), "sha256": "b" * 64},
        "artifacts": artifacts,
        "error": {"code": "TIMEOUT", "message": "等待退出超时"},
        "exit_code": None,
        "pid": 99999999,
        "create_time": 1.0,
        "created_at": "2026-12-15T10:00:00",
        "finished_at": None,
    }
    job_file = job_dir / "job.json"
    job_file.write_text(json.dumps(job_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    snap_sha = hashlib.sha256(job_file.read_bytes()).hexdigest()
    return job_dir, snap_sha


def _install_testclient_urllib_bridge(monkeypatch: pytest.MonkeyPatch, client) -> None:
    """将 resolve_cli 的 urllib 请求路由至内存 FastAPI TestClient（零端口占用）。"""

    def _fake_urlopen(req, timeout=15.0):
        full_url = req.full_url if hasattr(req, "full_url") else str(req)
        marker = "127.0.0.1:8300"
        path = "/" + full_url.split(marker, 1)[1].lstrip("/") if marker in full_url else full_url
        headers = {k: v for k, v in req.header_items()}
        resp = client.request(req.get_method(), path, content=req.data, headers=headers)
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(
                full_url,
                resp.status_code,
                resp.reason_phrase,
                resp.headers,
                io.BytesIO(resp.content),
            )

        class _Resp:
            def __init__(self, r):
                self.status = r.status_code
                self._content = r.content

            def read(self):
                return self._content

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return _Resp(resp)

    class _Opener:
        def open(self, req, timeout=15.0):
            return _fake_urlopen(req, timeout=timeout)

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: _Opener())


# ===========================================================================
# 域 1 · deploy_and_handoff（4 条 >= 3）
# ===========================================================================


def test_d1_deploy_valid_artifact_three_end_sha_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[deploy_and_handoff 1/4] 合法第一跳产物+17字段manifest经 CLI / PyQt / Web 产出 SHA-256 逐位一致。"""
    from quantstudio.gui.tabs.deploy_tab import run_deploy_kernel
    from quantstudio.strategy_compiler.cli import main as cli_main
    from quantstudio.web.jobs import ptrade_deploy_child as deploy_child

    env = _build_sandbox_ptrade_deploy_env(tmp_path, monkeypatch, verdict="PASS")
    strat_out = env["out_root"] / env["strategy_id"]

    # 1. CLI
    rc_cli = cli_main(["deploy", str(env["cfg_path"])])
    assert rc_cli == 0
    sha_cli = _collect_output_hashes(strat_out, env["strategy_id"])

    # 2. PyQt
    shutil.rmtree(strat_out)
    res_gui = run_deploy_kernel(str(env["cfg_path"]))
    assert res_gui["status"] == "PASS"
    sha_gui = _collect_output_hashes(strat_out, env["strategy_id"])

    # 3. Web child
    shutil.rmtree(strat_out)
    job_dir = tmp_path / "web_child_job"
    _seed_child_authority("j_parity_ok", job_dir)
    rc_web = deploy_child.main([
        "--job-id", "j_parity_ok",
        "--product", str(env["product_py"]),
        "--name", env["strategy_id"],
        "--profile", _SPEC_PROFILES[0],
        "--keep-versions", str(_SPEC_KEEP_VERSIONS_ALLOWED[1]),
        "--job-dir", str(job_dir),
        "--manifest", str(job_dir / "manifest.json"),
    ])
    assert rc_web == 0
    sha_web = _collect_output_hashes(strat_out, env["strategy_id"])

    assert sha_cli == sha_gui == sha_web
    assert len(env["captured_policies"]) == 3
    for pol in env["captured_policies"]:
        assert pol.mode.value == "operator"
        assert pol.allow_arbitrary is False
        assert pol.source_roots == (env["src_root"],)
        assert pol.output_roots == (env["out_root"],)


def test_d1_deploy_outside_source_root_blocked_three_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[deploy_and_handoff 2/4] 越界来源路径在 CLI / PyQt / Web 三端一致阻断（PATH_OUTSIDE_ALLOWED）。"""
    from quantstudio.gui.tabs.deploy_tab import run_deploy_kernel
    from quantstudio.strategy_compiler.cli import main as cli_main
    from quantstudio.web.jobs import ptrade_deploy_child as deploy_child

    env = _build_sandbox_ptrade_deploy_env(tmp_path, monkeypatch, outside_source=True)

    rc_cli = cli_main(["deploy", str(env["cfg_path"])])
    assert rc_cli == 1

    res_gui = run_deploy_kernel(str(env["cfg_path"]))
    assert res_gui["status"] == "FAIL"
    assert "PATH_OUTSIDE_ALLOWED" in (res_gui["stages"]["P0_preflight"]["reason"] or "")

    job_dir = tmp_path / "web_child_outside"
    _seed_child_authority("j_parity_outside", job_dir)
    rc_web = deploy_child.main([
        "--job-id", "j_parity_outside",
        "--product", str(env["product_py"]),
        "--name", env["strategy_id"],
        "--profile", _SPEC_PROFILES[0],
        "--job-dir", str(job_dir),
        "--manifest", str(job_dir / "manifest.json"),
    ])
    assert rc_web == 3
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["state"] == "err"
    assert "PATH_OUTSIDE_ALLOWED" in (manifest["stages"]["P0_preflight"]["reason"] or "")


def test_d1_deploy_invalid_keep_versions_blocked_three_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[deploy_and_handoff 3/4] 非法 keep_versions=0 在 CLI / PyQt / Web 子进程与 Web API 一致拒绝。"""
    import yaml
    from quantstudio.gui.tabs.deploy_tab import run_deploy_kernel
    from quantstudio.strategy_compiler.cli import main as cli_main
    from quantstudio.web.jobs import ptrade_deploy_child as deploy_child

    env = _build_sandbox_ptrade_deploy_env(tmp_path, monkeypatch, verdict="PASS")
    cfg = yaml.safe_load(env["cfg_path"].read_text(encoding="utf-8"))
    cfg["output"]["keep_versions"] = 0
    env["cfg_path"].write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    assert cli_main(["deploy", str(env["cfg_path"])]) == 1

    res_gui = run_deploy_kernel(str(env["cfg_path"]))
    assert res_gui["status"] == "FAIL"
    assert "keep_versions" in (res_gui["stages"]["P0_preflight"]["reason"] or "")

    job_dir = tmp_path / "web_child_kv0"
    _seed_child_authority("j_parity_kv0", job_dir)
    rc_web = deploy_child.main([
        "--job-id", "j_parity_kv0",
        "--product", str(env["product_py"]),
        "--name", env["strategy_id"],
        "--profile", _SPEC_PROFILES[0],
        "--keep-versions", "0",
        "--job-dir", str(job_dir),
        "--manifest", str(job_dir / "manifest.json"),
    ])
    assert rc_web == 3

    _app, client, _dr, _tp, token = _make_isolated_web_app(tmp_path, monkeypatch)
    headers = {"X-Web-Token": token, "X-Confirm": "true"}
    for bad_kv in (0, True, 1.5):
        resp = client.post(
            "/api/deploys/ptrade",
            headers=headers,
            json={
                "product_path": str(env["product_py"]),
                "profile": _SPEC_PROFILES[0],
                "keep_versions": bad_kv,
                "ack": {"overwrite": True, "archive": True, "no_auto_rollback": True},
            },
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "VALIDATION"


def test_d1_deploy_handoff_unknown_verdict_blocked_three_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[deploy_and_handoff 4/4] 交接 manifest alignment_verdict=UNKNOWN 在三端均阻断。"""
    from quantstudio.gui.tabs.deploy_tab import run_deploy_kernel
    from quantstudio.strategy_compiler.cli import main as cli_main
    from quantstudio.web.jobs import ptrade_deploy_child as deploy_child

    env = _build_sandbox_ptrade_deploy_env(tmp_path, monkeypatch, verdict="UNKNOWN")

    assert cli_main(["deploy", str(env["cfg_path"])]) == 1

    res_gui = run_deploy_kernel(str(env["cfg_path"]))
    assert res_gui["status"] == "FAIL"
    assert "HANDOFF_VERDICT_BLOCKED" in (res_gui["stages"]["P0_preflight"]["reason"] or "")

    job_dir = tmp_path / "web_child_unknown"
    _seed_child_authority("j_parity_unk", job_dir)
    rc_web = deploy_child.main([
        "--job-id", "j_parity_unk",
        "--product", str(env["product_py"]),
        "--name", env["strategy_id"],
        "--profile", _SPEC_PROFILES[0],
        "--job-dir", str(job_dir),
        "--manifest", str(job_dir / "manifest.json"),
    ])
    assert rc_web == 3
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["state"] == "err"
    assert "HANDOFF_VERDICT_BLOCKED" in (manifest["stages"]["P0_preflight"]["reason"] or "")


# ===========================================================================
# 域 2 · manual_resolve（3 条 >= 3）
# ===========================================================================


def test_d2_manual_resolve_valid_snapshot_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[manual_resolve 1/3] 合法快照+确认+basis 经 Web API / CLI resolve_cli / PyQt call_bound 结果态一致且幂等。"""
    from quantstudio.ptrade_deploy import resolve_cli

    _app, client, data_root, token_path, token = _make_isolated_web_app(tmp_path, monkeypatch)
    _install_testclient_urllib_bridge(monkeypatch, client)

    job_dir, snap_sha = _seed_unconfirmed_deploy_job(data_root, job_id="job_res_ok")
    basis_text = "已人工核对三件产物与前像完整，确认解除挂起"

    # 1. CLI resolve_cli 首次提交 -> HTTP 200 / rc=0
    rc_cli = resolve_cli.main([
        "--base-url", "http://127.0.0.1:8300",
        "--job-id", "job_res_ok",
        "--disposition", "keep_and_fix",
        "--by", "parity_tester",
        "--basis", basis_text,
        "--before-snapshot-sha256", snap_sha,
        "--token", token,
    ])
    assert rc_cli == 0
    assert (job_dir / "pre_resolve_snapshot.json").is_file()

    # 2. PyQt 自动取密绑定路径以同指纹提交（幂等重放）-> HTTP 200 且结果态一致
    bindings = [resolve_cli.InstanceBinding(scheme="http", host="127.0.0.1", port=8300, token_path=token_path)]
    st_gui, body_gui = resolve_cli.call_bound(
        bindings,
        "http://127.0.0.1:8300",
        job_id="job_res_ok",
        disposition="keep_and_fix",
        by="parity_tester",
        basis=basis_text,
        before_snapshot_sha256=snap_sha,
    )
    assert st_gui == 200
    assert body_gui["state"] == "err"
    assert body_gui["manual_check"] == "none"

    # 3. Web 路由再读状态 -> 与前两者完全一致
    r_web = client.get("/api/deploys/ptrade/job_res_ok", headers={"X-Web-Token": token})
    assert r_web.status_code == 200
    web_doc = r_web.json()
    assert web_doc["state"] == "err"
    assert web_doc["manual_check"] == "none"
    job_disk = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    assert job_disk["resolution"]["verdict"] == "released"


def test_d2_manual_resolve_snapshot_mismatch_conflict_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[manual_resolve 2/3] 错误 before_snapshot_sha256 在 Web / CLI / PyQt 均返回 409 CONFLICT。"""
    from quantstudio.ptrade_deploy import resolve_cli

    _app, client, data_root, token_path, token = _make_isolated_web_app(tmp_path, monkeypatch)
    _install_testclient_urllib_bridge(monkeypatch, client)

    _seed_unconfirmed_deploy_job(data_root, job_id="job_res_bad_sha")
    wrong_sha = "f" * 64
    basis_text = "已核对快照但故意传入错误哈希以验证冲突"

    # 1. Web API
    r_web = client.post(
        "/api/deploys/ptrade/job_res_bad_sha/resolve",
        headers={"X-Web-Token": token, "X-Confirm": "true"},
        json={
            "disposition": "keep_and_fix",
            "by": "parity_tester",
            "basis": basis_text,
            "before_snapshot_sha256": wrong_sha,
            "confirm": True,
        },
    )
    assert r_web.status_code == 409
    assert r_web.json()["error"]["code"] == "CONFLICT"

    # 2. CLI
    rc_cli = resolve_cli.main([
        "--base-url", "http://127.0.0.1:8300",
        "--job-id", "job_res_bad_sha",
        "--disposition", "keep_and_fix",
        "--by", "parity_tester",
        "--basis", basis_text,
        "--before-snapshot-sha256", wrong_sha,
        "--token", token,
    ])
    assert rc_cli == 2

    # 3. PyQt call_bound
    bindings = [resolve_cli.InstanceBinding(scheme="http", host="127.0.0.1", port=8300, token_path=token_path)]
    st_gui, body_gui = resolve_cli.call_bound(
        bindings,
        "http://127.0.0.1:8300",
        job_id="job_res_bad_sha",
        disposition="keep_and_fix",
        by="parity_tester",
        basis=basis_text,
        before_snapshot_sha256=wrong_sha,
    )
    assert st_gui == 409
    assert body_gui["error"]["code"] == "CONFLICT"


def test_d2_manual_resolve_missing_confirm_or_basis_rejected_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[manual_resolve 3/3] 缺 X-Confirm 返 403 X_CONFIRM_REQUIRED；confirm=False 或空 basis 三端均返 422 VALIDATION。"""
    from quantstudio.ptrade_deploy import resolve_cli

    _app, client, data_root, token_path, token = _make_isolated_web_app(tmp_path, monkeypatch)
    _install_testclient_urllib_bridge(monkeypatch, client)

    _job_dir, snap_sha = _seed_unconfirmed_deploy_job(data_root, job_id="job_res_val")

    # Web 缺 X-Confirm 头 -> 403 X_CONFIRM_REQUIRED
    r_no_hdr = client.post(
        "/api/deploys/ptrade/job_res_val/resolve",
        headers={"X-Web-Token": token},
        json={
            "disposition": "keep_and_fix",
            "by": "parity_tester",
            "basis": "长度足够的处置依据说明",
            "before_snapshot_sha256": snap_sha,
            "confirm": True,
        },
    )
    assert r_no_hdr.status_code == 403
    assert r_no_hdr.json()["error"]["code"] == "X_CONFIRM_REQUIRED"

    # Web confirm=False -> 422 VALIDATION
    r_no_confirm = client.post(
        "/api/deploys/ptrade/job_res_val/resolve",
        headers={"X-Web-Token": token, "X-Confirm": "true"},
        json={
            "disposition": "keep_and_fix",
            "by": "parity_tester",
            "basis": "长度足够的处置依据说明",
            "before_snapshot_sha256": snap_sha,
            "confirm": False,
        },
    )
    assert r_no_confirm.status_code == 422
    assert r_no_confirm.json()["error"]["code"] == "VALIDATION"

    # CLI 空 basis -> exit 2 (422 VALIDATION)
    rc_cli = resolve_cli.main([
        "--base-url", "http://127.0.0.1:8300",
        "--job-id", "job_res_val",
        "--disposition", "keep_and_fix",
        "--by", "parity_tester",
        "--basis", "",
        "--before-snapshot-sha256", snap_sha,
        "--token", token,
    ])
    assert rc_cli == 2

    # PyQt 空 basis -> 422 VALIDATION
    bindings = [resolve_cli.InstanceBinding(scheme="http", host="127.0.0.1", port=8300, token_path=token_path)]
    st_gui, body_gui = resolve_cli.call_bound(
        bindings,
        "http://127.0.0.1:8300",
        job_id="job_res_val",
        disposition="keep_and_fix",
        by="parity_tester",
        basis="",
        before_snapshot_sha256=snap_sha,
    )
    assert st_gui == 422
    assert body_gui["error"]["code"] == "VALIDATION"


# ===========================================================================
# 域 3 · delivery_verify（3 条 >= 3，防 R1-2 混淆）
# ===========================================================================


def _make_sandbox_delivery_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """构造沙盒交付包并绑定三端 resolve_config_root 到沙盒 config_root（不回落主仓 config/）。"""
    from tests.fixtures.delivery import Env

    env = Env(tmp_path, monkeypatch)
    monkeypatch.setattr("quantstudio.delivery.verify.resolve_config_root", lambda _c=None: env.config_root)
    monkeypatch.setattr("quantstudio.delivery.config.resolve_config_root", lambda _c=None: env.config_root)
    return env.make_package()


def test_d3_delivery_verify_valid_bundle_three_end_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    """[delivery_verify 1/3] 沙盒合法交付包经 CLI qs-deliver verify / PyQt verify_bundle / Web delivery_child 均 PASS。"""
    from quantstudio.delivery.cli import main as deliver_cli_main
    from quantstudio.delivery.verify import verify_bundle
    from quantstudio.web.jobs import delivery_child

    bundle = _make_sandbox_delivery_bundle(tmp_path, monkeypatch)

    # 1. CLI
    rc_cli = deliver_cli_main(["verify", "--import-dir", str(bundle.parent), "--json"])
    cli_doc = json.loads(capsys.readouterr().out)
    assert rc_cli == 0
    assert cli_doc["ok"] is True
    assert cli_doc["result"]["files_checked"] == 3

    # 2. PyQt DeliveryVerifyWorker 同源调用
    rep_gui = verify_bundle(import_dir=bundle.parent, config_dir=None, data_root=None)
    assert rep_gui.ok is True
    assert rep_gui.exit_code == 0
    assert rep_gui.files_checked == 3

    # 3. Web delivery_child
    web_job_dir = tmp_path / "web_delivery_pass"
    web_job_dir.mkdir(parents=True, exist_ok=True)
    rc_web = delivery_child.run(web_job_dir, bundle.parent)
    web_rep = json.loads((web_job_dir / "report.json").read_text(encoding="utf-8"))
    assert rc_web == 0
    assert web_rep["ok"] is True
    assert web_rep["files_checked"] == 3


def test_d3_delivery_verify_tampered_hash_three_end_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    """[delivery_verify 2/3] 篡改交付包文件哈希后 CLI / PyQt / Web 三端一致检出完整性失败。"""
    from quantstudio.delivery.cli import main as deliver_cli_main
    from quantstudio.delivery.verify import verify_bundle
    from quantstudio.web.jobs import delivery_child

    bundle = _make_sandbox_delivery_bundle(tmp_path, monkeypatch)
    aux = bundle / "qfq_aux.db"
    aux.write_bytes(aux.read_bytes() + b"\x00")

    rc_cli = deliver_cli_main(["verify", "--import-dir", str(bundle.parent), "--json"])
    cli_doc = json.loads(capsys.readouterr().out)
    assert rc_cli != 0
    assert cli_doc["ok"] is False

    rep_gui = verify_bundle(import_dir=bundle.parent, config_dir=None, data_root=None)
    assert rep_gui.ok is False
    assert rep_gui.exit_code != 0

    web_job_dir = tmp_path / "web_delivery_fail"
    web_job_dir.mkdir(parents=True, exist_ok=True)
    rc_web = delivery_child.run(web_job_dir, bundle.parent)
    web_rep = json.loads((web_job_dir / "report.json").read_text(encoding="utf-8"))
    assert rc_web == 3
    assert web_rep["ok"] is False


def test_d3_delivery_web_verify_only_no_side_effect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[delivery_verify 3/3] 守住 R1-2 与 verify-only：Web 校验不改包字节且不存在 export/import 端点。"""
    from quantstudio.web.jobs import delivery_child

    bundle = _make_sandbox_delivery_bundle(tmp_path, monkeypatch)
    before_hashes = {
        p.relative_to(bundle).as_posix(): _sha256_file(p)
        for p in sorted(bundle.rglob("*"))
        if p.is_file()
    }

    web_job_dir = tmp_path / "web_delivery_ro"
    web_job_dir.mkdir(parents=True, exist_ok=True)
    assert delivery_child.run(web_job_dir, bundle.parent) == 0

    after_hashes = {
        p.relative_to(bundle).as_posix(): _sha256_file(p)
        for p in sorted(bundle.rglob("*"))
        if p.is_file()
    }
    assert before_hashes == after_hashes

    app, client, _dr, _tp, token = _make_isolated_web_app(tmp_path, monkeypatch)
    registered_paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/deliveries/export" not in registered_paths
    assert "/api/deliveries/import" not in registered_paths

    headers = {"X-Web-Token": token}
    r_info = client.get("/api/deliveries/info", headers=headers)
    assert r_info.status_code == 200
    assert r_info.json()["verify_available"] is False

    for forbidden_ep in ("/api/deliveries/export", "/api/deliveries/import"):
        r_post = client.post(forbidden_ep, headers=headers, json={})
        assert r_post.status_code == 405
        r_get = client.get(forbidden_ep, headers=headers)
        assert r_get.status_code == 404
        assert r_get.json()["error"]["code"] == "NOT_FOUND"


# ===========================================================================
# 域 4 · shared_gates_and_inventory_guard（4 条 >= 3）
# ===========================================================================


def test_d4_error_map_three_end_status_consistency():
    """[shared_gates_and_inventory_guard 1/4] 用独立规格表比对 core.job_contract 三端错误映射一致性。"""
    from quantstudio.core.job_contract import cli_exit, gui_label, http_status

    for code, (exp_http, exp_cli, exp_label) in _SPEC_ERROR_MATRIX.items():
        assert http_status(code) == exp_http, f"HTTP mismatch for {code}"
        assert cli_exit(code) == exp_cli, f"CLI exit mismatch for {code}"
        assert gui_label(code) == exp_label, f"GUI label mismatch for {code}"


def test_d4_confirm_gate_require_web_and_cli_parity():
    """[shared_gates_and_inventory_guard 2/4] 独立 L1/L2/L3 规格矩阵下 require_web 与 require_cli 一致阻断/放行。"""
    from quantstudio.core.confirm import ConfirmError, ConfirmLevel, require_cli, require_web

    # L1：双端无确认放行
    require_web(ConfirmLevel.L1, None, None)
    assert require_cli(ConfirmLevel.L1, "readonly", is_tty=False) is True

    # L2：Web 缺 X-Confirm -> X_CONFIRM_REQUIRED；缺 ack -> L2_REQUIRED；CLI 非 TTY 缺 --yes -> L2_REQUIRED
    with pytest.raises(ConfirmError) as exc_hdr:
        require_web(ConfirmLevel.L2, {}, {"overwrite": True}, required_ack=("overwrite",))
    assert exc_hdr.value.code == "X_CONFIRM_REQUIRED"

    with pytest.raises(ConfirmError) as exc_ack:
        require_web(ConfirmLevel.L2, {"X-Confirm": "true"}, {"overwrite": False}, required_ack=("overwrite",))
    assert exc_ack.value.code == "L2_REQUIRED"

    with pytest.raises(ConfirmError) as exc_cli_l2:
        require_cli(ConfirmLevel.L2, "deploy", yes=False, is_tty=False)
    assert exc_cli_l2.value.code == "L2_REQUIRED"

    # L3：Web typed 不匹配 -> L2_REQUIRED；CLI typed 不匹配 -> L2_REQUIRED
    with pytest.raises(ConfirmError) as exc_web_l3:
        require_web(
            ConfirmLevel.L3,
            {"X-Confirm": "true"},
            {"import": True},
            required_ack=("import",),
            typed="wrong",
            expected_typed="CONFIRM_IMPORT",
        )
    assert exc_web_l3.value.code == "L2_REQUIRED"

    with pytest.raises(ConfirmError) as exc_cli_l3:
        require_cli(
            ConfirmLevel.L3,
            "import",
            yes=False,
            is_tty=True,
            input_fn=lambda _p: "wrong",
            expected_typed="CONFIRM_IMPORT",
        )
    assert exc_cli_l3.value.code == "L2_REQUIRED"


def test_d4_inventory_checker_real_repo_zero_diff_and_uncovered_zero():
    """[shared_gates_and_inventory_guard 3/4] 机检脚本 worktree 模式 exit 0 且 uncovered=0；HEAD 视图在已提交同步时同样通过。"""
    def _run_inventory(source_mode: str):
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO / "scripts" / "check_three_end_parity_inventory.py"),
                "--repo",
                str(REPO),
                "--source",
                source_mode,
                "--strict",
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        return proc, json.loads(proc.stdout)

    proc_w, data = _run_inventory("worktree")
    assert proc_w.returncode == 0, f"mode=worktree stderr={proc_w.stderr}\nstdout={proc_w.stdout}"
    assert data["all_passed"] is True
    assert data["coverage"]["uncovered_count"] == 0
    assert data["coverage"]["total_discovered"] == data["coverage"]["covered_count"]

    # HEAD mode reads HEAD blobs. While step-2 implementation changes are
    # intentionally left unstaged/uncommitted for independent review, HEAD is
    # the previous baseline and must not adopt the new W5 denominator yet.
    # Once committed, HEAD and worktree agree and head mode must also pass.
    head_inv = subprocess.check_output(
        ["git", "-C", str(REPO), "show", "HEAD:config/three_end_parity_inventory.json"],
        text=True, encoding="utf-8",
    )
    wt_inv = (REPO / "config" / "three_end_parity_inventory.json").read_text(encoding="utf-8")
    head_tests = subprocess.check_output(
        ["git", "-C", str(REPO), "show", "HEAD:tests/test_m2_s2_three_end_behavior_parity.py"],
        text=True, encoding="utf-8",
    )
    wt_tests = (REPO / "tests" / "test_m2_s2_three_end_behavior_parity.py").read_text(encoding="utf-8")
    proc_h, data_h = _run_inventory("head")
    if head_inv == wt_inv and head_tests == wt_tests:
        assert proc_h.returncode == 0, f"mode=head stderr={proc_h.stderr}\nstdout={proc_h.stdout}"
        data = data_h
        assert data["all_passed"] is True
        assert data["coverage"]["uncovered_count"] == 0
        assert data["coverage"]["total_discovered"] == data["coverage"]["covered_count"]
    else:
        assert proc_h.returncode != 0
        assert data_h["inventory_source"] == "head"


def test_d4_inventory_checker_counter_proof_red_on_missing_or_tbd(tmp_path: Path):
    """[shared_gates_and_inventory_guard 4/4] 反证必红：删去 db_helper、删去 *_child.py、或注入 TBD 均非 0 退出。"""
    src_inv = json.loads((REPO / "config" / "three_end_parity_inventory.json").read_text(encoding="utf-8"))
    checker = REPO / "scripts" / "check_three_end_parity_inventory.py"

    def _run_mutated(tag: str, mutator):
        mutated = json.loads(json.dumps(src_inv))
        mutator(mutated)
        p = tmp_path / f"inv_{tag}.json"
        p.write_text(json.dumps(mutated, ensure_ascii=False, indent=2), encoding="utf-8")
        return subprocess.run(
            [
                sys.executable,
                str(checker),
                "--repo",
                str(REPO),
                "--inventory",
                str(p),
                "--source",
                "worktree",
                "--strict",
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    # 1. 删去 quantstudio/gui/db_helper.py
    def _drop_db_helper(doc: dict):
        for d in doc["domains"]:
            if "quantstudio/gui/db_helper.py" in d.get("gui_helpers", []):
                d["gui_helpers"].remove("quantstudio/gui/db_helper.py")

    r1 = _run_mutated("drop_db_helper", _drop_db_helper)
    assert r1.returncode != 0
    assert json.loads(r1.stdout)["coverage"]["uncovered_count"] >= 1

    # 2. 删去一个 web/jobs/*_child.py
    def _drop_child(doc: dict):
        for d in doc["domains"]:
            if "quantstudio/web/jobs/delivery_child.py" in d.get("web_job_modules", []):
                d["web_job_modules"].remove("quantstudio/web/jobs/delivery_child.py")

    r2 = _run_mutated("drop_child", _drop_child)
    assert r2.returncode != 0
    assert json.loads(r2.stdout)["coverage"]["uncovered_count"] >= 1

    # 3. 注入 "TBD" 占位
    def _inject_tbd(doc: dict):
        doc["known_gaps"][0]["reason"] = "TBD"

    r3 = _run_mutated("inject_tbd", _inject_tbd)
    assert r3.returncode != 0
    assert json.loads(r3.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 4. C2 反证：清空 behavior_parity_targets.domains 必须阻断
    def _empty_targets(doc: dict):
        doc["behavior_parity_targets"]["domains"] = {}

    r4 = _run_mutated("empty_targets", _empty_targets)
    assert r4.returncode != 0
    assert json.loads(r4.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 5. C2 反证：删去必需 4 域之一（delivery_verify）必须阻断
    def _drop_required_domain(doc: dict):
        doc["behavior_parity_targets"]["domains"].pop("delivery_verify", None)

    r5 = _run_mutated("drop_required_domain", _drop_required_domain)
    assert r5.returncode != 0
    assert json.loads(r5.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 6. W5 反证：空 behavior_test_refs 列表必须阻断
    def _empty_w5_refs(doc: dict):
        for d in doc["domains"]:
            if d.get("domain_id") == "w5_ptrade_convert":
                d["behavior_test_refs"] = []

    r6 = _run_mutated("empty_w5_refs", _empty_w5_refs)
    assert r6.returncode != 0
    assert json.loads(r6.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 7. W5 反证：旧四域目标集合（缺 w5_ptrade_convert）必须阻断
    def _old_target_domain_set(doc: dict):
        doc["behavior_parity_targets"]["domains"].pop("w5_ptrade_convert", None)

    r7 = _run_mutated("old_target_domain_set", _old_target_domain_set)
    assert r7.returncode != 0
    assert json.loads(r7.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 8. W5 反证：伪引用（不存在的函数）必须阻断
    def _fake_w5_ref(doc: dict):
        for d in doc["domains"]:
            if d.get("domain_id") == "w5_ptrade_convert":
                d["behavior_test_refs"][0] = (
                    "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_not_real"
                )

    r8 = _run_mutated("fake_w5_ref", _fake_w5_ref)
    assert r8.returncode != 0
    assert json.loads(r8.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 9. W5 反证：重复引用必须阻断
    def _duplicate_w5_ref(doc: dict):
        for d in doc["domains"]:
            if d.get("domain_id") == "w5_ptrade_convert":
                d["behavior_test_refs"][1] = d["behavior_test_refs"][0]

    r9 = _run_mutated("duplicate_w5_ref", _duplicate_w5_ref)
    assert r9.returncode != 0
    assert json.loads(r9.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 10. W5 反证：少一条引用（2 < 3 且与目标计数不一致）必须阻断
    def _one_short_w5_ref(doc: dict):
        for d in doc["domains"]:
            if d.get("domain_id") == "w5_ptrade_convert":
                d["behavior_test_refs"] = d["behavior_test_refs"][:2]

    r10 = _run_mutated("one_short_w5_ref", _one_short_w5_ref)
    assert r10.returncode != 0
    assert json.loads(r10.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 11. W5 反证：恢复 W5_CONVERT_BEHAVIOR_EXEMPT 豁免（域 known_gaps）必须阻断
    def _backfill_w5_exempt_domain(doc: dict):
        for d in doc["domains"]:
            if d.get("domain_id") == "w5_ptrade_convert":
                d["known_gaps"] = ["W5_CONVERT_BEHAVIOR_EXEMPT"]

    r11 = _run_mutated("backfill_w5_exempt_domain", _backfill_w5_exempt_domain)
    assert r11.returncode != 0
    assert json.loads(r11.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False

    # 12. W5 反证：恢复顶层 W5_CONVERT_BEHAVIOR_EXEMPT 登记必须阻断
    def _backfill_w5_exempt_top(doc: dict):
        doc["known_gaps"].append({
            "gap_id": "W5_CONVERT_BEHAVIOR_EXEMPT",
            "title": "legacy W5 exemption",
            "current_coverage": "legacy",
            "reason": "legacy",
            "owner": "legacy",
            "trigger_condition": "legacy",
            "target_milestone": "M3",
        })

    r12 = _run_mutated("backfill_w5_exempt_top", _backfill_w5_exempt_top)
    assert r12.returncode != 0
    assert json.loads(r12.stdout)["checks"]["check4_ops_2026_0003_hygiene"]["passed"] is False


# ===========================================================================
# 域 5 · W5 PTrade 转换行为 parity（3 条 >= 3，真实入口实测）
# ===========================================================================

_W5_START = "2024-01-02"
_W5_END = "2024-02-01"
_W5_PROFILE = "daily-bar-v1"

_W5_CLEAN_SOURCE = (
    "# coding: utf-8\n"
    "def initialize(context):\n"
    "    g.ready = True\n\n"
    "def handle_data(context, data):\n"
    "    if g.ready:\n"
    "        order_target_value('510300.SS', 10000)\n"
)

_W5_FUTURE_BLOCK_SOURCE = (
    "# coding: utf-8\n"
    "def initialize(context):\n"
    "    g.done = False\n\n"
    "def before_trading_start(context, data):\n"
    "    g.done = True\n"
    "    x = data['510300.SH'].close\n"
    "    return x\n\n"
    "def handle_data(context, data):\n"
    "    if g.done:\n"
    "        order_target_value('510300.SH', 10000)\n"
)

_W5_PY35_BLOCK_SOURCE = (
    "# coding: utf-8\n"
    "def initialize(context):\n"
    "    n: int = 1\n"
    "    g.msg = str(n)\n\n"
    "def handle_data(context, data):\n"
    "    pass\n"
)


def _w5_run_three_ends(tmp_path: Path, case_name: str, source_text: str) -> dict:
    """Run CLI cmd_import, PyQt PtradeExportWorker.run and Web ptrade_convert_child.main.

    Same synthetic input, same dates/profile, smoke off, offline temp root.
    Only external boundaries (output roots / thread direct run / job manifest) are
    arranged; the main orchestrator is not mocked.
    """
    from quantstudio.gui.tabs.ptrade_export_tab import PtradeExportWorker
    from quantstudio.strategy_compiler import cli as cli_module
    from quantstudio.web.jobs import ptrade_convert_child

    src = tmp_path / f"{case_name}_strategy.py"
    src.write_text(source_text, encoding="utf-8")
    sid = src.stem.replace("_quantstudio", "")
    db = tmp_path / "synthetic.db"
    db.write_bytes(b"")

    # 1) CLI cmd_import (cli.py:134)
    cli_out = tmp_path / "cli_out"
    cli_out.mkdir(parents=True, exist_ok=True)
    cli_buf_out, cli_buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(cli_buf_out), contextlib.redirect_stderr(cli_buf_err):
        rc_cli = cli_module.main([
            "import", str(src),
            "--out", str(cli_out),
            "--start", _W5_START,
            "--end", _W5_END,
            "--db-path", str(db),
            "--engine-profile", _W5_PROFILE,
            "--no-smoke",
            "--target", "dual",
        ])
    cli_dir = cli_out / sid
    cli_card = json.loads((cli_dir / "run_card.json").read_text(encoding="utf-8"))
    cli_product = cli_dir / f"{sid}_ptrade.py"

    # 2) PyQt PtradeExportWorker.run (ptrade_export_tab.py:67), no GUI event loop
    gui_cwd = tmp_path / "gui_cwd"
    gui_cwd.mkdir(parents=True, exist_ok=True)
    worker = PtradeExportWorker(
        src,
        _W5_START,
        _W5_END,
        False,
        None,
        db_path=str(db),
        engine_profile=_W5_PROFILE,
    )
    gui_ok: list = []
    gui_err: list = []
    gui_progress: list = []
    worker.finished_ok.connect(lambda card, report, out: gui_ok.append((card, report, out)))
    worker.finished_err.connect(lambda msg: gui_err.append(msg))
    worker.progress.connect(lambda pct, msg: gui_progress.append((pct, msg)))
    old_cwd = os.getcwd()
    os.chdir(gui_cwd)
    try:
        worker.run()
    finally:
        os.chdir(old_cwd)
    gui_dir = gui_cwd / "output" / "ptrade_export" / sid
    gui_card_file = json.loads((gui_dir / "run_card.json").read_text(encoding="utf-8"))
    gui_product = gui_dir / f"{sid}_ptrade.py"

    # 3) Web ptrade_convert_child.main (ptrade_convert_child.py:15)
    web_out = tmp_path / "web_out"
    web_out.mkdir(parents=True, exist_ok=True)
    job_id = f"w5_{case_name}"
    job_dir = tmp_path / "web_job"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": job_id, "attempt": 0, "state": "running"}),
        encoding="utf-8",
    )
    manifest = job_dir / "manifest.json"
    progress = job_dir / "progress.json"
    web_buf_out, web_buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(web_buf_out), contextlib.redirect_stderr(web_buf_err):
        rc_web = ptrade_convert_child.main([
            "--job-id", job_id,
            "--strategy", str(src),
            "--start", _W5_START,
            "--end", _W5_END,
            "--out-parent", str(web_out),
            "--db-path", str(db),
            "--db-path-requested", str(db),
            "--manifest", str(manifest),
            "--progress", str(progress),
            "--engine-profile", _W5_PROFILE,
        ])
    web_manifest = json.loads(manifest.read_text(encoding="utf-8"))
    web_dir = web_out / sid / "v" / job_id / "0" / sid
    web_card = json.loads((web_dir / "run_card.json").read_text(encoding="utf-8"))
    web_product = web_dir / f"{sid}_ptrade.py"

    return {
        "sid": sid,
        "src": src,
        "cli": {
            "rc": rc_cli,
            "dir": cli_dir,
            "card": cli_card,
            "product": cli_product,
            "stdout": cli_buf_out.getvalue(),
            "stderr": cli_buf_err.getvalue(),
        },
        "gui": {
            "cwd": gui_cwd,
            "dir": gui_dir,
            "card_file": gui_card_file,
            "ok": gui_ok,
            "err": gui_err,
            "progress": gui_progress,
            "product": gui_product,
        },
        "web": {
            "rc": rc_web,
            "dir": web_dir,
            "card": web_card,
            "manifest": web_manifest,
            "product": web_product,
            "stdout": web_buf_out.getvalue(),
            "stderr": web_buf_err.getvalue(),
        },
    }


def _assert_artifact_shas_match(card: dict, base_dir: Path, *, relative_paths: bool) -> dict:
    by_name = {}
    for art in card.get("artifacts", []):
        raw_path = Path(art["path"])
        actual_path = raw_path if raw_path.is_absolute() else (base_dir / raw_path)
        assert actual_path.is_file(), art
        actual_sha = _sha256_file(actual_path)
        assert actual_sha == art["sha256"], (art["name"], actual_sha, art["sha256"])
        by_name[art["name"]] = actual_sha
    return by_name


def test_w5_clean_dual(tmp_path: Path):
    """[w5_ptrade_convert 1/3] 正常双轨：三端同输入同参 PARTIAL，产物摘要可核。"""
    r = _w5_run_three_ends(tmp_path, "w5_clean", _W5_CLEAN_SOURCE)
    sid = r["sid"]

    # CLI dual PARTIAL returns 1 (cli.py:182-184), persisted card is PARTIAL.
    assert r["cli"]["rc"] == 1
    cli_card = r["cli"]["card"]
    assert cli_card["status"] == "PARTIAL"
    assert cli_card["stage"] == "STATIC_VALIDATED"
    assert cli_card["validation"]["timing"] == "PASS"
    assert cli_card["validation"]["source_import"] == "PASS"
    assert cli_card["validation"]["api_portability"] == "PASS"
    assert [a["name"] for a in cli_card["artifacts"]] == [
        f"{sid}_ptrade.py",
        "source_import_report.json",
    ]
    assert "status=PARTIAL" in r["cli"]["stdout"]
    assert r["cli"]["product"].is_file()

    # PyQt worker finishes via finished_ok with the same PARTIAL card.
    assert r["gui"]["err"] == []
    assert len(r["gui"]["ok"]) == 1
    gui_card, gui_report, gui_out = r["gui"]["ok"][0]
    assert gui_card == r["gui"]["card_file"]
    assert gui_card["status"] == "PARTIAL"
    assert gui_card["validation"]["timing"] == "PASS"
    assert [a["name"] for a in gui_card["artifacts"]] == [
        f"{sid}_ptrade.py",
        "source_import_report.json",
    ]
    assert Path(gui_report).name == "source_import_report.json"
    assert (r["gui"]["cwd"] / gui_report).is_file()
    assert Path(gui_out).name == sid
    assert r["gui"]["product"].is_file()
    assert r["gui"]["progress"][-1] == (100, "完成（PARTIAL：冒烟未跑或被门禁拦）")

    # Web child allows PARTIAL: returns 0, manifest state done, product present.
    assert r["web"]["rc"] == 0
    web_manifest = r["web"]["manifest"]
    assert web_manifest["state"] == "done"
    assert web_manifest["error"] is None
    assert web_manifest["report_status"] == "PARTIAL"
    assert [a["name"] for a in web_manifest["artifacts"]] == [
        f"{sid}_ptrade.py",
        f"{sid}_ptrade.py.gen.json",
        "run_card.json",
        "source_import_report.json",
    ]
    assert r["web"]["card"]["status"] == "PARTIAL"
    assert r["web"]["product"].is_file()
    assert "published_hint" in web_manifest

    # Positive product digest: every artifact sha matches its bytes and the
    # three ends produce the same deterministic PTrade product sha.
    cli_shas = _assert_artifact_shas_match(
        cli_card, r["cli"]["dir"].parent, relative_paths=False
    )
    gui_shas = _assert_artifact_shas_match(
        gui_card, r["gui"]["cwd"], relative_paths=True
    )
    web_shas = _assert_artifact_shas_match(
        r["web"]["card"], r["web"]["dir"].parent, relative_paths=False
    )
    assert cli_shas[f"{sid}_ptrade.py"] == gui_shas[f"{sid}_ptrade.py"]
    assert cli_shas[f"{sid}_ptrade.py"] == web_shas[f"{sid}_ptrade.py"]
    assert cli_shas[f"{sid}_ptrade.py"] == _sha256_file(r["web"]["product"])


def test_w5_future_block(tmp_path: Path):
    """[w5_ptrade_convert 2/3] 前视阻断：timing/status/execution BLOCKED，无产物。"""
    r = _w5_run_three_ends(tmp_path, "w5_future", _W5_FUTURE_BLOCK_SOURCE)
    sid = r["sid"]

    # CLI: persisted blocked minimal card, returns 1, no product written.
    assert r["cli"]["rc"] == 1
    cli_card = r["cli"]["card"]
    assert cli_card["status"] == "BLOCKED"
    assert cli_card["stage"] == "SOURCE_IMPORTED"
    assert cli_card["validation"]["timing"] == "BLOCKED"
    assert cli_card["profile"]["execution_status"] == "BLOCKED"
    assert cli_card["artifacts"] == []
    assert any("DATALOAD-PIT-PREVIOUS-DATE" in k for k in cli_card["known_limitations"])
    assert not any("PORTABILITY-SYNTAX" in k for k in cli_card["known_limitations"])
    assert "status=BLOCKED" in r["cli"]["stdout"]
    assert not r["cli"]["product"].exists()
    assert not list(r["cli"]["dir"].glob("*_ptrade.py"))

    # GUI: finished_ok can carry a blocked card; no success signal/status.
    assert r["gui"]["err"] == []
    assert len(r["gui"]["ok"]) == 1
    gui_card, gui_report, gui_out = r["gui"]["ok"][0]
    assert gui_card == r["gui"]["card_file"]
    assert gui_card["status"] == "BLOCKED"
    assert gui_card["validation"]["timing"] == "BLOCKED"
    assert gui_card["profile"]["execution_status"] == "BLOCKED"
    assert gui_card["artifacts"] == []
    assert any("DATALOAD-PIT-PREVIOUS-DATE" in k for k in gui_card["known_limitations"])
    assert gui_report == ""
    assert gui_out == ""
    assert r["gui"]["progress"][-1] == (100, "完成（BLOCKED）")
    assert not r["gui"]["product"].exists()

    # Web: missing product raises first (ptrade_convert_child.py:81-86),
    # manifest records state=err (native KERNEL_ERROR loses lookahead rule id;
    # recorded as known endpoint difference, endpoint fix is another batch).
    assert r["web"]["rc"] == 3
    web_manifest = r["web"]["manifest"]
    assert web_manifest["state"] == "err"
    assert web_manifest["error"]["code"] == "KERNEL_ERROR"
    assert "run_card 未登记 PTrade 产物" in web_manifest["error"]["message"]
    assert web_manifest.get("report_status") is None
    assert web_manifest.get("artifacts", []) == []
    assert "published_hint" not in web_manifest
    web_card = r["web"]["card"]
    assert web_card["status"] == "BLOCKED"
    assert web_card["validation"]["timing"] == "BLOCKED"
    assert any("DATALOAD-PIT-PREVIOUS-DATE" in k for k in web_card["known_limitations"])
    assert not r["web"]["product"].exists()
    assert not list(r["web"]["dir"].parent.rglob("*_ptrade.py"))


def test_w5_py35_block(tmp_path: Path):
    """[w5_ptrade_convert 3/3] 3.5 语法阻断：api_portability BLOCKED，无可发布成功。 [SDD-SYNC: v1.0.5 SPEC-CONV-QMT-VIEW-001 SPEC-CONV-FILTER-BATCH-001 SPEC-CONV-FILTER-ONLY-001]"""
    r = _w5_run_three_ends(tmp_path, "w5_py35", _W5_PY35_BLOCK_SOURCE)
    sid = r["sid"]

    # CLI: stage STATIC_VALIDATED, blocked by PTrade 3.5 syntax gate, rc=1.
    assert r["cli"]["rc"] == 1
    cli_card = r["cli"]["card"]
    assert cli_card["status"] == "BLOCKED"
    assert cli_card["stage"] == "STATIC_VALIDATED"
    assert cli_card["validation"]["timing"] == "PASS"
    assert cli_card["validation"]["source_import"] == "PASS"
    assert cli_card["validation"]["api_portability"] == "BLOCKED"
    assert any("PORTABILITY-SYNTAX" in k for k in cli_card["known_limitations"])
    assert [a["name"] for a in cli_card["artifacts"]] == [
        f"{sid}_ptrade.py",
        "source_import_report.json",
    ]
    assert "status=BLOCKED" in r["cli"]["stdout"]
    assert r["cli"]["product"].is_file()  # isolated stage artifact, never a PASS

    # GUI: finished_ok emits the blocked card; report/out paths are native.
    assert r["gui"]["err"] == []
    assert len(r["gui"]["ok"]) == 1
    gui_card, gui_report, gui_out = r["gui"]["ok"][0]
    assert gui_card == r["gui"]["card_file"]
    assert gui_card["status"] == "BLOCKED"
    assert gui_card["validation"]["api_portability"] == "BLOCKED"
    assert any("PORTABILITY-SYNTAX" in k for k in gui_card["known_limitations"])
    assert Path(gui_report).name == "source_import_report.json"
    assert (r["gui"]["cwd"] / gui_report).is_file()
    assert Path(gui_out).name == sid
    assert r["gui"]["progress"][-1] == (100, "完成（BLOCKED）")
    assert r["gui"]["product"].is_file()

    # Web child: product is present so it reaches the status check and records
    # CONVERT_BLOCKED (state=err, never done/published).
    assert r["web"]["rc"] == 3
    web_manifest = r["web"]["manifest"]
    assert web_manifest["state"] == "err"
    assert web_manifest["error"]["code"] == "CONVERT_BLOCKED"
    assert web_manifest["error"]["message"] == "run_card status=BLOCKED"
    assert web_manifest["report_status"] == "BLOCKED"
    assert [a["name"] for a in web_manifest["artifacts"]] == [
        f"{sid}_ptrade.py",
        f"{sid}_ptrade.py.gen.json",
        "run_card.json",
        "source_import_report.json",
    ]
    assert "published_hint" not in web_manifest
    assert r["web"]["card"]["status"] == "BLOCKED"
    assert r["web"]["card"]["validation"]["api_portability"] == "BLOCKED"
    assert any("PORTABILITY-SYNTAX" in k for k in r["web"]["card"]["known_limitations"])

    # Artifact shas still match bytes; no publishable success state anywhere.
    cli_shas = _assert_artifact_shas_match(
        cli_card, r["cli"]["dir"].parent, relative_paths=False
    )
    gui_shas = _assert_artifact_shas_match(
        gui_card, r["gui"]["cwd"], relative_paths=True
    )
    web_shas = _assert_artifact_shas_match(
        r["web"]["card"], r["web"]["dir"].parent, relative_paths=False
    )
    assert cli_shas[f"{sid}_ptrade.py"] == gui_shas[f"{sid}_ptrade.py"]
    assert cli_shas[f"{sid}_ptrade.py"] == web_shas[f"{sid}_ptrade.py"]
    assert web_manifest["state"] != "done"
