"""PTrade 真实 Windows Web 部署验证（老师第 29/30 轮 Q1.3 裁定）。

判据（五条必须同时满足）：
  ① 记录 Windows 基线 SHA
  ② 真实 HTTP 建单（走 POST /api/deploys/ptrade，不直接写 job.json）
  ③ 子进程实际退出码
  ④ 权威 job.json 的 state == done
  ⑤ 目标实际文件 SHA 与清单登记一致

老师 Q1.3：「批准用真实可写的隔离目录模拟部署目标，无需启动 QMT 客户端。
PTrade 使用隔离 worktree 内的 Demo 输出根。」

用法：
    python scripts/r23_real_deploy_verify.py [--port 8303]
前置：需先起 fixture 服务（见 --help）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

TOKEN_FILENAME = "web_session.token"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _git_head() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                             capture_output=True, text=True, timeout=30)
        return out.stdout.strip()
    except Exception:  # noqa: BLE001
        return "<unknown>"


def _post(path: str, body: dict, token: str, port: int,
          timeout: float = 120.0) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Confirm", "true")
    req.add_header("X-Web-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:400]}
    except urllib.error.URLError as exc:
        return 0, {"error": {"code": "UNREACHABLE", "message": str(exc.reason)}}


def _get(path: str, token: str, port: int) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{port}{path}"
    req = urllib.request.Request(url, method="GET")
    req.add_header("X-Web-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except urllib.error.URLError:
        return 0, {}


def build_source(data_root: Path) -> Path:
    """在隔离根内造合法第一跳产物 + GEN sidecar（满足严格策略）。"""
    src_root = data_root / "output" / "ptrade_export" / "demo"
    src_root.mkdir(parents=True, exist_ok=True)
    product = src_root / "demo_ptrade.py"
    product.write_text(
        "def initialize(context):\n    pass\n\n\n"
        "def handle_data(context, data):\n    pass\n", encoding="utf-8")
    gen = Path(str(product) + ".gen.json")
    gen_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 60))
    gen.write_text(json.dumps({"gen_ts": gen_ts}), encoding="utf-8")
    return product


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8303)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--token", default=None)
    args = ap.parse_args(argv)

    data_root = Path(args.data_root) if args.data_root else Path(
        tempfile.mkdtemp(prefix="r23-real-"))
    data_root = data_root.resolve()
    token = args.token
    if token is None:
        tf = data_root / TOKEN_FILENAME
        token = tf.read_text(encoding="utf-8").strip() if tf.is_file() else ""

    report = {
        "baseline_head": _git_head(),
        "data_root": str(data_root),
        "port": args.port,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "checks": {},
        "detail": {},
    }

    # 前置：服务活着？
    st, _ = _get("/api/deploys/ptrade", token, args.port)
    if st == 0:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print("\nRESULT: SKIP —— 服务未运行（先起 fixture 服务）")
        return 2
    # 路由只定义 POST，GET 返回 404/405 说明鉴权已通过
    report["detail"]["service_status"] = st

    # 造来源产物
    product = build_source(data_root)
    report["detail"]["source"] = {"path": str(product), "sha256": _sha(product)}

    # 判据①
    report["checks"]["1_baseline_sha_recorded"] = bool(report["baseline_head"])

    # 判据②：真实 HTTP 建单
    # 契约见 api/ptrade_deploy.py:37-99：字段 `product_path`（非 source），
    # 且必须带 ack.{overwrite,archive,no_auto_rollback} 三键为布尔 true（P3-5 L3）。
    # target 由管理器推导，本夹具不传。
    body = {
        "product_path": str(product),
        "profile": "daily_eod_1450",
        "keep_versions": None,
        "ack": {"overwrite": True, "archive": True, "no_auto_rollback": True},
    }
    st, payload = _post("/api/deploys/ptrade", body, token, args.port)
    report["detail"]["create"] = {"status": st, "payload": payload}
    job_id = (payload or {}).get("job_id")
    report["checks"]["2_http_create"] = bool(st == 200 or st == 202) and bool(job_id)

    if not job_id:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print("\nRESULT: FAIL —— 建单失败，无法继续 ③④⑤")
        return 1

    # 轮询作业到终态
    job = {}
    deadline = time.time() + 300
    while time.time() < deadline:
        s, j = _get(f"/api/deploys/ptrade/{job_id}", token, args.port)
        if s == 200:
            job = j
            if j.get("state") in ("done", "err", "cancelled", "timeout",
                                  "unconfirmed", "recovery_pending"):
                break
        time.sleep(1.5)

    report["detail"]["job"] = job
    # 判据③：子进程实际退出码
    report["checks"]["3_exit_code"] = job.get("exit_code") == 0
    # 判据④：权威 job.json 的 state == done
    report["checks"]["4_job_done"] = job.get("state") == "done"

    # 判据⑤：目标文件 SHA 与清单登记一致
    target = Path(str(job.get("target", {}).get("path") or ""))
    ok5 = False
    if target.is_file():
        actual = _sha(target)
        expected = (job.get("target") or {}).get("sha256")
        ok5 = bool(expected) and actual == expected
        report["detail"]["target"] = {"path": str(target), "actual": actual,
                                      "expected": expected}
    report["checks"]["5_target_sha_matches"] = ok5

    print(json.dumps(report, ensure_ascii=False, indent=2))
    allok = all(report["checks"].values())
    print("\nRESULT:", "PASS 5/5" if allok else "FAIL")
    return 0 if allok else 1


if __name__ == "__main__":
    raise SystemExit(main())
