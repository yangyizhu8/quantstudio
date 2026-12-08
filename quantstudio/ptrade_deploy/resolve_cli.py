"""人工检查解除 · CLI 适配（HTTP 客户端，薄壳）。

主人裁定 D6=甲：CLI **不直接写 job.json**，一律调用 Web API。
因此本模块只做三件事：收集参数 → 发 HTTP 请求 → 打印结果。

离线（Web 服务未运行）时**不可解除**——这是有意接受的限制，不得用离线脚本绕过。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

DEFAULT_TIMEOUT = 15.0

#: 与 web/core/config.py 的 TOKEN_FILENAME 保持一致
TOKEN_FILENAME = "web_session.token"

#: 受信本机实例的 host 白名单（复用服务端当前口径）
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class InstanceBinding:
    """受信配置中的一个 Web 实例与其凭证路径的绑定（老师 Q2.4）。"""

    scheme: str
    host: str
    port: int
    token_path: Path

    def matches(self, base_url: str) -> bool:
        """按 scheme + host + port 精确比对；端口必须相等，不做缺省推断。"""
        parsed = _parse_base(base_url)
        if parsed is None:
            return False
        scheme, host, port = parsed
        return (scheme == self.scheme.lower()
                and host == self.host.lower()
                and port == self.port)


def _parse_base(base_url: str) -> tuple[str, str, int] | None:
    """解析 base_url -> (scheme, host, port)；无法确定端口时返回 None。"""
    try:
        parsed = urllib.parse.urlsplit(str(base_url).strip())
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def default_bindings(base_url: str | None = None) -> list[InstanceBinding]:
    """标准本机实例的绑定表。

    - 默认实例：`resolve_data_root() / TOKEN_FILENAME`
    - 若给出 base_url 且其端口与默认绑定不同，仍返回默认绑定 —— 调用方
      必须自行确认该实例已受信；未命中会 fail-closed 拒绝读取。

    自定义实例由调用方显式构造 InstanceBinding，本函数不臆测路径。
    """
    from quantstudio.web.core.config import resolve_data_root

    token_path = Path(resolve_data_root()) / TOKEN_FILENAME
    out: list[InstanceBinding] = []
    for scheme in ("http", "https"):
        for host in sorted(LOOPBACK_HOSTS):
            for port in (80, 443, 8300, 8303):
                out.append(InstanceBinding(scheme=scheme, host=host,
                                           port=port, token_path=token_path))
    return out


def load_instance_token(bindings: Sequence[InstanceBinding],
                        base_url: str) -> tuple[str | None, str | None]:
    """按【实例绑定】只读加载 token（老师 Q2.4）。

    返回 (token, error_reason)：
      - (token, None)      读取成功
      - (None, "<原因>")   不可读/未绑定 —— 调用方必须【停止提交，不发送任何请求】

    硬约束：
      1. 先核对 scheme + host + port 是否命中受信 binding；
      2. 未命中即拒绝（不因 host 是回环就放行——同机可有多实例）；
      3. 只读命中 binding 的 token_path，不同实例绝不共用；
      4. 不创建、不轮换、不记录 token（不 print、不写日志）。
    """
    parsed = _parse_base(base_url)
    if parsed is None:
        return None, "服务地址无法解析"
    _scheme, host, _port = parsed
    if host not in LOOPBACK_HOSTS:
        return None, "实例非本机，拒绝自动读取凭证"

    binding = next((b for b in bindings if b.matches(base_url)), None)
    if binding is None:
        return None, "该实例未在受信配置中绑定，拒绝自动读取凭证"

    path = Path(binding.token_path)
    if not path.is_file():
        return None, f"凭证文件不存在：{path}"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except PermissionError:
        return None, f"凭证文件不可读（权限）：{path}"
    except OSError as exc:
        return None, f"凭证文件不可读：{path}（{type(exc).__name__}）"
    if not token:
        return None, f"凭证文件为空：{path}"
    return token, None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """拒绝一切重定向：凭证不得被转发到新地址（老师 Q2.4）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def call_bound(bindings: Sequence[InstanceBinding], base_url: str, *,
               job_id: str, disposition: str, by: str, basis: str,
               before_snapshot_sha256: str,
               timeout: float = DEFAULT_TIMEOUT) -> tuple[int, dict]:
    """自动取密专用发送路径：绑定实例 + 拒绝重定向 + 只发绑定 origin。

    与 call() 的差异仅两点：
      1. token 来自 load_instance_token()，不接受外部显式 token；
      2. 使用不跟随重定向的 opener；3xx 一律视为失败。
    `call()` 与 CLI `--token` 行为完全不变。
    """
    token, err = load_instance_token(bindings, base_url)
    if err:
        return 0, {"error": {"code": "CREDENTIAL_UNAVAILABLE", "message": err}}

    path, body = build_request(job_id=job_id, disposition=disposition, by=by,
                               basis=basis,
                               before_snapshot_sha256=before_snapshot_sha256)
    url = base_url.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Confirm", "true")
    req.add_header("X-Web-Token", token)

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        if 300 <= exc.code < 400:
            return 0, {"error": {"code": "REDIRECT_REFUSED",
                                 "message": f"拒绝重定向（HTTP {exc.code}），凭证未转发"}}
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": {"code": "HTTP_ERROR", "message": raw[:500]}}
    except urllib.error.URLError as exc:
        return 0, {"error": {"code": "UNREACHABLE",
                             "message": f"Web 服务不可达（离线不可解除）：{exc.reason}"}}


def build_request(*, job_id: str, disposition: str, by: str, basis: str,
                  before_snapshot_sha256: str) -> tuple[str, dict]:
    path = f"/api/deploys/ptrade/{job_id}/resolve"
    body = {
        "disposition": disposition,
        "by": by,
        "basis": basis,
        "before_snapshot_sha256": before_snapshot_sha256,
        "confirm": True,
    }
    return path, body


def call(base_url: str, *, job_id: str, disposition: str, by: str, basis: str,
         before_snapshot_sha256: str, token: str = "",
         timeout: float = DEFAULT_TIMEOUT) -> tuple[int, dict]:
    path, body = build_request(job_id=job_id, disposition=disposition, by=by,
                               basis=basis,
                               before_snapshot_sha256=before_snapshot_sha256)
    url = base_url.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Confirm", "true")
    if token:
        req.add_header("X-Web-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": {"code": "HTTP_ERROR", "message": raw[:500]}}
    except urllib.error.URLError as exc:
        return 0, {"error": {"code": "UNREACHABLE",
                             "message": f"Web 服务不可达（离线不可解除）：{exc.reason}"}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m quantstudio.ptrade_deploy.resolve_cli",
        description="人工检查解除（经 Web API；本机可信环境，不新增认证）")
    ap.add_argument("--base-url", required=True,
                    help="Web 服务地址，如 http://127.0.0.1:8300（必填，不猜端口）")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--disposition", default="keep_and_fix",
                    choices=["keep_and_fix"])
    ap.add_argument("--by", required=True, help="执行人（声明，非认证）")
    ap.add_argument("--basis", required=True, help="处置依据，≥8 字符")
    ap.add_argument("--before-snapshot-sha256", required=True,
                    help="修改前 job.json 的 SHA-256（64 位小写十六进制）")
    ap.add_argument("--token", default="", help="Web 会话 token（如启用）")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = ap.parse_args(argv)

    status, payload = call(
        args.base_url, job_id=args.job_id, disposition=args.disposition,
        by=args.by, basis=args.basis,
        before_snapshot_sha256=args.before_snapshot_sha256,
        token=args.token, timeout=args.timeout)

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if status == 200:
        return 0
    if status == 0:
        return 3          # 不可达：离线不可解除
    return 2              # 被拒绝（4xx）


if __name__ == "__main__":
    sys.exit(main())
