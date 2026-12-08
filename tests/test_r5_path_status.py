"""R-5：`PATH_*` 状态码取 `ERROR_MAP` 权威值。

立项：`P3-FIX-PLAN-v8.md` §14.5（用户 2026-12-06 裁定「另案收敛」）
短方案：`docs/evidence/web-agent/n23-review-fix-20261125/R5-PATH-STATUS-SHORT-PLAN.md`
第②步独立审核：2026-12-08 通过（四点裁定见短方案 §5.1）

修前缺陷：`ptrade_deploy_svc.py:135`
    status=403 if exc.code.startswith("PATH_") else 422
把全部 `PATH_*` 答成 403，而权威 `ERROR_MAP`（job_contract.py:38-61）是：
    PATH_OUTSIDE_ALLOWED = 403
    PATH_SUFFIX          = 422   ← 原答 403（偏差）
    PATH_NOT_FOUND       = 404   ← 原答 403（偏差）

本文件走 **真实建单路由**（`POST /api/deploys/ptrade`，TestClient），
用**真实路径**判定，并同时断言 HTTP 状态与 error 结构五字段。

老师裁定第 4 点：保持历史 103 的节点口径 —— 本文件独立于四文件，
不改变既有 103 的收集数。
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


# --------------------------------------------------------------------------
# 夹具
# --------------------------------------------------------------------------
class HangProc:
    """不真跑的进程替身（R-5 只验建单前置校验，不走到 spawn）。"""

    pid = 999004
    returncode = None

    def poll(self):
        return None

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture()
def api(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from quantstudio import _paths
    from quantstudio.web.app import create_app
    from quantstudio.web.core.config import DEFAULT_PORT, Settings
    from quantstudio.web.services import ptrade_deploy_svc as svc

    export = tmp_path / "products"
    export.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(svc, "PTRADE_EXPORT", export, raising=True)
    monkeypatch.setattr(svc, "DEMO_ROOT", tmp_path / "Demo", raising=True)
    monkeypatch.setenv("QS_WEB_EXPECT_ROOT", str(Path(_paths.DATA_ROOT).resolve()))

    cfg = dataclasses.replace(Settings.from_env(), dist_dir=tmp_path / "dist")
    app = create_app(cfg)
    app.state.ptrade_deploy_manager = svc.PTradeDeployManager(
        tmp_path / "deploys", spawn=lambda c, e: HangProc(),
        timeout=999, confirm_window=0.2)
    token = cfg.token_path.read_text(encoding="utf-8").strip()
    c = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
    c.headers.update({"X-Web-Token": token, "X-Confirm": "true"})
    return c, export, tmp_path


def _body(product_path: str) -> dict:
    return {"product_path": product_path, "profile": "daily_eod_1450",
            "keep_versions": 10,
            "ack": {"overwrite": True, "archive": True,
                    "no_auto_rollback": True}}


def _assert_error(r, *, status: int, code: str) -> dict:
    """同时断言 HTTP 状态与 error 五字段（老师裁定第 4 点）。"""
    assert r.status_code == status, \
        f"HTTP 应为 {status}，实际 {r.status_code}: {r.text[:300]}"
    payload = r.json()
    err = payload.get("error")
    assert isinstance(err, dict), f"响应缺 error 对象: {payload!r}"
    assert err.get("code") == code, f"error.code 应为 {code!r}，实际 {err.get('code')!r}"
    assert err.get("message"), f"error.message 不得为空: {err!r}"
    assert "detail" in err, f"error 缺 detail 字段: {err!r}"
    assert err.get("trace_id"), f"error 缺 trace_id: {err!r}"
    return err


# --------------------------------------------------------------------------
# V1：PATH_SUFFIX → 422（修前答 403）
# --------------------------------------------------------------------------
def test_r5_v1_path_suffix_returns_422(api):
    """允许根内**已存在的错误后缀文件**（非 .py）→ 422 / PATH_SUFFIX。"""
    c, export, _ = api
    bad = export / "wrong_suffix.txt"
    bad.write_text("# not a python file\n", encoding="utf-8")

    r = c.post("/api/deploys/ptrade", json=_body(str(bad)))
    err = _assert_error(r, status=422, code="PATH_SUFFIX")
    assert "后缀" in json.dumps(err, ensure_ascii=False), \
        f"错误消息未说明后缀问题: {err!r}"


# --------------------------------------------------------------------------
# V2：PATH_NOT_FOUND → 404（修前答 403）
# --------------------------------------------------------------------------
def test_r5_v2_path_not_found_returns_404(api):
    """允许根内**缺失的 .py** → 404 / PATH_NOT_FOUND。"""
    c, export, _ = api
    missing = export / "does_not_exist_ptrade.py"     # 刻意不创建

    r = c.post("/api/deploys/ptrade", json=_body(str(missing)))
    _assert_error(r, status=404, code="PATH_NOT_FOUND")


# --------------------------------------------------------------------------
# V3：PATH_OUTSIDE_ALLOWED → 403（**必须保持**，反向对照）
# --------------------------------------------------------------------------
def test_r5_v3_path_outside_allowed_returns_403(api):
    """根外的 .py → 403 / PATH_OUTSIDE_ALLOWED（本次改动不得破坏）。"""
    c, export, tmp = api
    outside = tmp / "outside" / "demo_ptrade.py"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_text("# outside the allowed root\n", encoding="utf-8")

    r = c.post("/api/deploys/ptrade", json=_body(str(outside)))
    _assert_error(r, status=403, code="PATH_OUTSIDE_ALLOWED")


# --------------------------------------------------------------------------
# V4：既有错误响应体形态不变（其余非法入参仍 422）
# --------------------------------------------------------------------------
def test_r5_v4_other_validation_still_422(api):
    """profile 非法仍答 422 / VALIDATION，结构同前。"""
    c, export, _ = api
    good = export / "demo_ptrade.py"
    good.write_text("def initialize(context):\n    pass\n", encoding="utf-8")

    r = c.post("/api/deploys/ptrade",
               json=_body(str(good)) | {"profile": "not_a_profile"})
    _assert_error(r, status=422, code="VALIDATION")


# --------------------------------------------------------------------------
# V5：keep_versions 白名单仍 422（契约未被 R-5 波及）
# --------------------------------------------------------------------------
def test_r5_v5_keep_versions_whitelist_still_422(api):
    c, export, _ = api
    good = export / "demo2_ptrade.py"
    good.write_text("def initialize(context):\n    pass\n", encoding="utf-8")

    r = c.post("/api/deploys/ptrade",
               json=_body(str(good)) | {"keep_versions": 3})
    _assert_error(r, status=422, code="VALIDATION")


# --------------------------------------------------------------------------
# V6：未知 PathPolicyError → 500，且响应体保留**原始错误码**
# --------------------------------------------------------------------------
def test_r5_v6_unknown_path_code_falls_back_to_500(api, monkeypatch):
    """老师裁定第 1 点：未知码按 KERNEL_ERROR 回退 500，但 code 保留原值。"""
    from quantstudio.core.path_policy import PathPolicyError
    from quantstudio.web.services import ptrade_deploy_svc as svc

    c, export, _ = api
    good = export / "demo3_ptrade.py"
    good.write_text("def initialize(context):\n    pass\n", encoding="utf-8")

    class FakePolicy:
        def ensure_source(self, p, *, suffix=None):
            raise PathPolicyError("PATH_WEIRD_UNKNOWN", "未知路径错误", path=p)

    monkeypatch.setattr(svc, "web_policy",
                        lambda **kw: FakePolicy(), raising=True)

    r = c.post("/api/deploys/ptrade", json=_body(str(good)))
    err = _assert_error(r, status=500, code="PATH_WEIRD_UNKNOWN")
    # 关键：保留原始错误码，不得被改写成 KERNEL_ERROR
    assert err.get("code") != "KERNEL_ERROR", \
        "未知码被改写成 KERNEL_ERROR（应保留原始码、只回退状态码）"
