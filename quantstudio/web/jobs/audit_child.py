"""质量审计子进程入口（v1.7 §5.4 E4c：审计必须子进程化）。

职责：
- 落 manifest（job_id / pid / db / 起始时间），供父进程核对身份；
- 以 `sqlite_ro=True` 运行 `DataQualityAuditor.from_config(...).run()`；
- 写 `report.json`（成功）或 `error.json`（错误码 DB_BUSY / DB_NOT_FOUND / KERNEL_ERR）；
- 退出码：0 成功；3 业务错误；2 参数/环境错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import psutil


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _classify(exc: BaseException) -> str:
    msg = str(exc)
    low = msg.lower()
    if ("lock" in low or "already open" in low or "另一个程序" in msg
            or "正在使用" in msg):
        return "DB_BUSY"
    if ("does not exist" in low or "cannot open database" in low
            or "no such file" in low):
        return "DB_NOT_FOUND"
    return "KERNEL_ERR"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="quantstudio.web.jobs.audit_child")
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--rules", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    proc = psutil.Process(os.getpid())
    _write_json(out / f"{args.job_id}.manifest.json", {
        "job_id": args.job_id,
        "pid": os.getpid(),
        "create_time": proc.create_time(),
        "cmdline": proc.cmdline(),
        "task_type": "quality_audit",
        "owner": "web",
        "started_at": time.time(),
        "state": "running",
        "db": str(args.db),
        "rules": str(args.rules),
    })

    try:
        from quantstudio.pipeline.quality_audit import DataQualityAuditor

        report = DataQualityAuditor.from_config(
            args.db, args.rules, sqlite_ro=True).run()
        payload = {
            "job_id": args.job_id,
            "checks_run": int(report.checks_run),
            "passed": bool(report.passed),
            "table_ok": bool(report.table_ok),
            "global_ok": bool(report.global_ok),
            "interrupted": bool(report.interrupted),
            "issues": [
                {"check": i.check, "table": i.table, "count": int(i.count),
                 "severity": i.severity, "detail": i.detail}
                for i in report.issues
            ],
        }
        _write_json(out / f"{args.job_id}.json", payload)
        return 0
    except BaseException as exc:  # noqa: BLE001 - 统一转业务错误码
        _write_json(out / f"{args.job_id}.error.json", {
            "job_id": args.job_id,
            "code": _classify(exc),
            "error": type(exc).__name__,
            "message": str(exc)[:300],
        })
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
