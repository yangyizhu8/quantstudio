"""交付校验子进程入口（verify-only）。

**只调 `verify_bundle`**：不做 export、不做 import、不写交付包、不写库。
本进程的写入面仅限 `--job-dir` 之内（报告、日志、锁目录）。

环境由父进程设定：
- `QS_WRITE_LOCK_DIR=<job_dir>/locks`：任何到达锁目录的调用都落在作业目录；
- `PYTHONDONTWRITEBYTECODE=1`：不写 `__pycache__`。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def run(job_dir: Path, package_dir: Path) -> int:
    from quantstudio.delivery.verify import verify_bundle

    report = verify_bundle(import_dir=package_dir)
    # 报告以结构化读数落盘；不写包内容、不写库内数据
    if hasattr(report, "to_dict"):
        payload = report.to_dict()
    elif hasattr(report, "__dict__"):
        payload = {k: v for k, v in vars(report).items() if not k.startswith("_")}
    else:
        payload = {"ok": bool(getattr(report, "ok", False)), "repr": repr(report)}
    _atomic_write(job_dir / "report.json",
                  json.dumps(payload, ensure_ascii=False, indent=2,
                             default=str).encode("utf-8"))
    return 0 if getattr(report, "ok", False) else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="quantstudio.web.jobs.delivery_child")
    ap.add_argument("--job-dir", required=True)
    ap.add_argument("--package-dir", required=True)
    ap.add_argument("--job-id", required=True)
    args = ap.parse_args(argv)

    job_dir = Path(args.job_dir)
    package_dir = Path(args.package_dir)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        rc = run(job_dir, package_dir)
    except Exception as exc:  # noqa: BLE001
        _atomic_write(job_dir / "report.json",
                      json.dumps({"ok": False, "started_at": started,
                                  "error": f"{type(exc).__name__}: {exc}"},
                                 ensure_ascii=False, indent=2,
                                 default=str).encode("utf-8"))
        return 2
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
