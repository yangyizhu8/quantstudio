"""M2 回测子进程：既有 run_backtest（coexistence=True）唯一入口。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
STRATEGY_ROOTS = (REPO / "quantstudio" / "backtest" / "strategies",
                  REPO / "output" / "ptrade_export")


def _atomic(path: Path, doc: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _validate_source(path: Path) -> Path:
    path = path.resolve()
    if path.suffix != ".py":
        raise RuntimeError(f"策略文件后缀必须是 .py：{path}")
    if not any(path == root.resolve() or root.resolve() in path.parents
               for root in STRATEGY_ROOTS):
        raise RuntimeError(f"策略路径不在白名单：{path}")
    if not path.is_file():
        raise RuntimeError(f"策略文件不存在：{path}")
    return path


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--strategy", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--capital", type=float, default=100000)
    p.add_argument("--db", default=None)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--manifest", required=True)
    args = p.parse_args(argv)

    out_dir = Path(args.out_dir).resolve()
    manifest = Path(args.manifest).resolve()
    progress = out_dir / "progress.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    doc = {"job_id": args.job_id, "state": "running",
           "params": {"strategy": args.strategy, "start": args.start,
                      "end": args.end, "capital": args.capital,
                      "coexistence": True},
           "source": {}, "artifacts": [], "metrics": None,
           "created_at": started, "finished_at": None, "error": None}
    _atomic(manifest, doc)
    try:
        source = _validate_source(Path(args.strategy))
        doc["source"] = {"path": str(source), "sha256": _sha(source)}
        _atomic(manifest, doc)

        from quantstudio.backtest.run_ptrade_strategy import run_backtest

        def on_progress(current, total, date_str):
            _atomic(progress, {"current": current, "total": total,
                               "date": date_str,
                               "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")})

        result, result_dir, engine = run_backtest(
            str(source), args.start, args.end, db_path=args.db,
            capital=args.capital, coexistence=True,
            progress_callback=on_progress)
        result_dir = Path(result_dir)
        # 若引擎产物目录与 out_dir 不同，明确登记实际产物目录（绝对路径）
        doc["output_dir"] = str(result_dir.resolve())
        from quantstudio.backtest.metrics import compute_metrics, metrics_to_dict
        metrics = compute_metrics(result, engine)
        doc["metrics"] = metrics_to_dict(metrics)
        artifacts = []
        for path in sorted(result_dir.rglob("*")):
            if path.is_file() and path.name not in ("manifest.json", "progress.json"):
                artifacts.append({"name": path.relative_to(result_dir).as_posix(),
                                  "sha256": _sha(path), "bytes": path.stat().st_size})
        doc.update({"state": "done", "artifacts": artifacts,
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        _atomic(manifest, doc)
        return 0
    except BaseException as exc:  # noqa: BLE001
        doc.update({"state": "err", "error": f"{type(exc).__name__}: {exc}",
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        _atomic(manifest, doc)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
