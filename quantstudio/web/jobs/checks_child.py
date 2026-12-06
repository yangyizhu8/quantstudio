"""质量检查 1–9 子进程入口（与审计子进程同模型：只读连接、报告落盘、身份核对）。"""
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
    # WebDbError 自带契约错误码（DB_BUSY / DB_NOT_FOUND），优先采用
    code = getattr(exc, "code", None)
    if code in ("DB_BUSY", "DB_NOT_FOUND"):
        return code
    msg = str(exc)
    low = msg.lower()
    if "lock" in low or "already open" in low or "另一个程序" in msg or "占用" in msg:
        return "DB_BUSY"
    if "does not exist" in low or "cannot open database" in low:
        return "DB_NOT_FOUND"
    return "KERNEL_ERR"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="quantstudio.web.jobs.checks_child")
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--checks", default="1,2,3,4,5,6,7,8,9")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    proc = psutil.Process(os.getpid())
    _write_json(out / f"{args.job_id}.manifest.json", {
        "job_id": args.job_id, "pid": os.getpid(),
        "create_time": proc.create_time(), "cmdline": proc.cmdline(),
        "task_type": "quality_checks", "owner": "web",
        "started_at": time.time(), "state": "running", "db": str(args.db),
        "check_ids": [c.strip() for c in str(args.checks).split(",") if c.strip()],
    })

    try:
        from quantstudio.web.core.db import connect_main_db
        from quantstudio.web.services.quality_checks import run_checks

        conn = connect_main_db(args.db)
        try:
            def run(sql):
                return conn.execute(sql).fetchall()

            ids = [c.strip() for c in str(args.checks).split(",") if c.strip()]
            results = run_checks(run, ids)
        finally:
            conn.close()
        _write_json(out / f"{args.job_id}.json", {
            "job_id": args.job_id, "results": results,
            "checks_run": len(results)})
        return 0
    except BaseException as exc:  # noqa: BLE001
        _write_json(out / f"{args.job_id}.error.json", {
            "job_id": args.job_id, "code": _classify(exc),
            "error": type(exc).__name__, "message": str(exc)[:300]})
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
