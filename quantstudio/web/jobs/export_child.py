"""K 线导出子进程（固定目录；.tmp 校验后 os.replace；失败清理本任务 .tmp）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _write_manifest(path: Path, data: dict, *, attempt: int = 0,
                    enforce: bool = False) -> None:
    """写 K 线导出 manifest。

    R-2/R-3 v2.4（老师第 27 轮 Q2=(a)）：running/done/err 三条写入统一接入
    ManifestStore 守卫（同一 L2 锁 + job_id + attempt 校验）。
    保留既有格式（indent=2 人类可读），不改用 canonical JSON。
    """
    path = Path(path)
    if not enforce:
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return

    from quantstudio.core.artifact_manifest import (
        LockLevel, ManifestStore, check_transition, read_json)

    job_json = path.parent / "job.json"
    authority = read_json(job_json) or {}
    have = authority.get("attempt") if isinstance(authority, dict) else None
    want = data.get("attempt", attempt)
    if have is not None and str(have) != str(want):
        from quantstudio.core.artifact_manifest import StateTransitionError
        raise StateTransitionError(
            "STATE_ATTEMPT_MISMATCH", f"attempt 不一致（权威={have} 提交={want}）")

    store = ManifestStore(path)
    with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=10.0):
        prev = authority.get("state") if isinstance(authority, dict) else None
        if isinstance(data.get("state"), str):
            check_transition(prev, data["state"], writer="auto")
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def _clean_tmp(out_dir: Path) -> None:
    for p in out_dir.rglob("*.tmp"):
        try:
            p.unlink()
        except OSError:
            pass


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--db", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--codes", required=True)
    p.add_argument("--freqs", default="daily")
    p.add_argument("--attempt", type=int, default=0)
    args = p.parse_args(argv)

    out_dir = Path(args.out_dir).resolve()
    manifest_path = Path(args.manifest).resolve()
    if out_dir.parent.name != "exports":
        print(f"out-dir must be under data/exports: {out_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    doc = {"job_id": args.job_id, "type": "kline", "state": "running",
           "attempt": args.attempt,
           "params": {"codes": [c for c in args.codes.split(",") if c],
                      "freqs": [f for f in args.freqs.split(",") if f]},
           "created_at": started, "finished_at": None, "error": None,
           "artifacts": []}
    _write_manifest(manifest_path, doc, attempt=args.attempt, enforce=True)
    try:
        from quantstudio.pipeline.exporter import KLineExporter
        exporter = KLineExporter(args.db, out_dir)
        paths = exporter.export_batch(doc["params"]["codes"], doc["params"]["freqs"])
        if not paths:
            raise RuntimeError("no artifacts produced")
        artifacts = []
        for path in paths:
            path = Path(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            artifacts.append({"name": path.relative_to(out_dir).as_posix(),
                              "sha256": digest, "bytes": path.stat().st_size})
        doc.update({"state": "done", "artifacts": artifacts,
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        _write_manifest(manifest_path, doc, attempt=args.attempt, enforce=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        doc.update({"state": "err", "error": f"{type(exc).__name__}: {exc}",
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        _write_manifest(manifest_path, doc, attempt=args.attempt, enforce=True)
        _clean_tmp(out_dir)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
