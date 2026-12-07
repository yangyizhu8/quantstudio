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
import urllib.request

DEFAULT_TIMEOUT = 15.0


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
