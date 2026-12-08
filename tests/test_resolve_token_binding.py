"""GUI 自动读 token · 实例绑定与发送边界验收（V1-V7）。

对应 docs/evidence/web-agent/n23-review-fix-20261125/GUI-TOKEN-AUTOLOAD-PLAN.md §7。
不起真实服务时可完成的项用打桩；需要服务的项标记为 skip 并给出原因。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from quantstudio.ptrade_deploy import resolve_cli


# ---------------------------------------------------------------- 夹具


def _binding(port: int, token_path: Path) -> resolve_cli.InstanceBinding:
    return resolve_cli.InstanceBinding(scheme="http", host="127.0.0.1",
                                       port=port, token_path=token_path)


@pytest.fixture()
def token_file(tmp_path: Path) -> Path:
    p = tmp_path / "web_session.token"
    p.write_text("GOOD-TOKEN\n", encoding="utf-8")
    return p


class _Recorder(BaseHTTPRequestHandler):
    """记录收到的请求；可按需返回 200 / 401 / 409 / 302。"""

    received: list[dict] = []
    mode = "200"

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).received.append({
            "path": self.path,
            "token": self.headers.get("X-Web-Token"),
            "body": json.loads(body or b"{}"),
        })
        mode = type(self).mode
        if mode == "302":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/evil")
            self.end_headers()
            return
        code = {"200": 200, "401": 401, "409": 409}.get(mode, 200)
        payload = json.dumps({
            "job_id": "jV", "state": "err", "manual_check": "none",
            "resolution": {"verdict": "released"},
        }).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):  # 静音
        pass


def _serve(mode: str):
    _Recorder.received = []
    _Recorder.mode = mode
    srv = HTTPServer(("127.0.0.1", 0), _Recorder)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


# ---------------------------------------------------------------- V2 / V6：零 POST


def test_V2_missing_token_sends_no_request(tmp_path: Path):
    """V2：凭证文件缺失 ⇒ 明确错误，且【零请求】。"""
    srv, port = _serve("200")
    try:
        bindings = [_binding(port, tmp_path / "nope.token")]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 0
        assert payload["error"]["code"] == "CREDENTIAL_UNAVAILABLE"
        assert _Recorder.received == [], "凭证不可读时不得发送任何请求"
    finally:
        srv.shutdown()


def test_V2b_empty_token_sends_no_request(tmp_path: Path):
    """V2 补充：空文件同样零请求。"""
    srv, port = _serve("200")
    try:
        empty = tmp_path / "empty.token"
        empty.write_text("   \n", encoding="utf-8")
        bindings = [_binding(port, empty)]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 0
        assert "为空" in payload["error"]["message"]
        assert _Recorder.received == []
    finally:
        srv.shutdown()


def test_V6_unbound_local_port_sends_no_request(token_file: Path):
    """V6（老师 Q2.4 追加）：未绑定的本机端口 ⇒ 零 POST。

    监听 8300 但只绑定别的端口，模拟「同机另一个实例」。
    """
    srv, port = _serve("200")
    try:
        # 绑定表故意指向不同端口
        bindings = [_binding(port + 1, token_file)]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 0
        assert payload["error"]["code"] == "CREDENTIAL_UNAVAILABLE"
        assert "未在受信配置中绑定" in payload["error"]["message"]
        assert _Recorder.received == [], "未绑定实例不得收到请求"
    finally:
        srv.shutdown()


def test_V6b_non_loopback_rejected(token_file: Path):
    """V6 补充：非本机地址直接拒绝。"""
    bindings = [_binding(8300, token_file)]
    token, err = resolve_cli.load_instance_token(bindings, "http://example.com:8300")
    assert token is None
    assert "非本机" in err


# ---------------------------------------------------------------- V1 / V3 / V4 / V7


def test_V1_bound_instance_returns_200(token_file: Path):
    """V1：绑定命中且凭证正确 ⇒ 200，并带上 token。"""
    srv, port = _serve("200")
    try:
        bindings = [_binding(port, token_file)]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 200
        assert payload["resolution"]["verdict"] == "released"
        assert payload["manual_check"] == "none"
        assert len(_Recorder.received) == 1
        assert _Recorder.received[0]["token"] == "GOOD-TOKEN"
    finally:
        srv.shutdown()


def test_V3_wrong_token_returns_401(tmp_path: Path):
    """V3：服务端拒绝错误 token ⇒ 401 回显。"""
    srv, port = _serve("401")
    try:
        bad = tmp_path / "bad.token"
        bad.write_text("WRONG\n", encoding="utf-8")
        bindings = [_binding(port, bad)]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 401
    finally:
        srv.shutdown()


def test_V4_snapshot_conflict_returns_409(token_file: Path):
    """V4：快照冲突 ⇒ 409 按原义回显。"""
    srv, port = _serve("409")
    try:
        bindings = [_binding(port, token_file)]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 409
    finally:
        srv.shutdown()


def test_V7_redirect_refused_and_token_not_forwarded(token_file: Path):
    """V7（老师 Q2.4 追加）：遇到重定向 ⇒ 拒绝，凭证不转发。"""
    srv, port = _serve("302")
    try:
        bindings = [_binding(port, token_file)]
        status, payload = resolve_cli.call_bound(
            bindings, f"http://127.0.0.1:{port}", job_id="jV",
            disposition="keep_and_fix", by="t", basis="manual check ok",
            before_snapshot_sha256="0" * 64)
        assert status == 0
        assert payload["error"]["code"] == "REDIRECT_REFUSED"
        # 只应有一次请求（原始目标），不得跟到 Location
        assert len(_Recorder.received) == 1
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- V5：旧 CLI 兼容


def test_V5_legacy_call_signature_unchanged():
    """V5：既有 call() 签名与行为不变（CLI --token 路径）。"""
    import inspect

    sig = inspect.signature(resolve_cli.call)
    params = list(sig.parameters)
    assert params[:2] == ["base_url", "job_id"]
    assert "token" in params
    assert sig.parameters["token"].default == ""
    # call_bound 必须是纯新增，不改变 call
    assert hasattr(resolve_cli, "call_bound")
    assert hasattr(resolve_cli, "load_instance_token")
