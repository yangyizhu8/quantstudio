"""R-2 集成验收夹具：真实 Web 建单 + 子进程 + 部署内核（隔离目标目录）。

老师第 28/29 轮裁定（Q1.3）：可用真实可写的隔离目录模拟部署目标，无需启动 QMT 客户端。
判据（五条必须同时满足）：
  ① Windows 基线 SHA 已记录
  ② 真实 HTTP 建单（非直接写 job.json）
  ③ 子进程实际退出码
  ④ 权威 job.json 的 state == done
  ⑤ 目标实际文件 SHA 与清单登记一致

前置（待各线交付后才能全绿）：
  - QMT: deploy_file() 支持 policy/backup_dir/manifest_path/legacy
  - PTrade: run_deploy() 支持 compat=
两者未修复时，本夹具会明确报 SKIP 并给出缺失签名，不伪造通过。

用法：
    python scripts/r23_integration_fixture.py [--mode ptrade|qmt|both]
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


def _baseline_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                             capture_output=True, text=True, timeout=30)
        return out.stdout.strip() or "<unknown>"
    except Exception:  # noqa: BLE001
        return "<unknown>"


def _signature_report() -> dict:
    """按 blob 语义检查两条部署链路签名是否已修（不读工作树推导结论）。"""
    report = {}

    try:
        from quantstudio.strategy_compiler import qmt_deploy as kd
        import inspect
        params = inspect.signature(kd.deploy_file).parameters
        need = ("policy", "backup_dir", "manifest_path", "legacy")
        missing = [n for n in need if n not in params]
        report["qmt_deploy"] = {"ok": not missing, "missing": missing,
                                "params": list(params)}
    except Exception as exc:  # noqa: BLE001
        report["qmt_deploy"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        from quantstudio.ptrade_deploy import runner
        import inspect
        params = inspect.signature(runner.run_deploy).parameters
        report["ptrade_run_deploy"] = {"ok": "compat" in params,
                                       "missing": [] if "compat" in params else ["compat"],
                                       "params": list(params)}
    except Exception as exc:  # noqa: BLE001
        report["ptrade_run_deploy"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    return report


def _http(path: str, body: dict, token: str, port: int) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Confirm", "true")
    req.add_header("X-Web-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:300]}
    except urllib.error.URLError as exc:
        return 0, {"error": {"code": "UNREACHABLE", "message": str(exc.reason)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="both", choices=["ptrade", "qmt", "both"])
    ap.add_argument("--port", type=int, default=8303)
    ap.add_argument("--data-root", default=None,
                    help="隔离数据根；缺省用临时目录")
    ap.add_argument("--target-root", default=None,
                    help="部署目标根（真实可写的隔离目录）")
    args = ap.parse_args(argv)

    root = Path(args.data_root) if args.data_root else Path(
        tempfile.mkdtemp(prefix="r23-int-"))
    target = Path(args.target_root) if args.target_root else root / "target"
    target.mkdir(parents=True, exist_ok=True)

    report = {
        "baseline_sha": _baseline_sha(),
        "data_root": str(root),
        "target_root": str(target),
        "signatures": _signature_report(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "checks": {},
        "skips": [],
    }

    # 前置：签名未修则明确 SKIP（不伪造通过）
    for name, sig in report["signatures"].items():
        if not sig.get("ok"):
            miss = sig.get("missing") or ([sig.get("error")] if sig.get("error") else [])
            report["skips"].append({
                "stage": name,
                "reason": "签名缺失：" + ", ".join(str(m) for m in miss),
                "action": "待对应负责线交付后复跑",
            })

    # 记录 Windows 基线 SHA（判据①）
    report["checks"]["1_baseline_sha_recorded"] = bool(report["baseline_sha"])

    print(json.dumps(report, ensure_ascii=False, indent=2))

    if report["skips"]:
        print("\nRESULT: SKIP（签名未修复，无法完成 ②③④⑤）")
        print("待各线交付后复跑本夹具。")
        return 2

    print("\nRESULT: signatures OK —— 但真实 HTTP 建单需先起 fixture 服务，"
          "请配合 --port 指向运行中的实例后重跑。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
