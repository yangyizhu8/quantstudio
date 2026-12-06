"""P2 PTrade 转换子进程（dual 目标；仅转换，不部署）。"""
from __future__ import annotations

import argparse
import time
import traceback
from pathlib import Path

from quantstudio.core.artifact_manifest import ManifestStore, make_job_manifest
from quantstudio.core.lock_scope import LockScope

REPO = Path(__file__).resolve().parents[3]


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--strategy", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--out-parent", required=True)
    p.add_argument("--db-path", required=True)
    p.add_argument("--db-path-requested", default=None)
    p.add_argument("--manifest", required=True)
    p.add_argument("--progress", required=True)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--exclude-bse", action="store_true")
    p.add_argument("--etf-pool-start-date", default=None)
    p.add_argument("--engine-profile", default=None)
    args = p.parse_args(argv)

    manifest_path = Path(args.manifest).resolve()
    progress_path = Path(args.progress).resolve()
    out_parent = Path(args.out_parent).resolve()
    actual_db = Path(args.db_path).expanduser().resolve()
    requested_db = args.db_path_requested
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    doc = make_job_manifest(job_id=args.job_id, kind="ptrade_convert", state="running",
                            created_at=started,
                            params={"strategy": args.strategy, "start": args.start,
                                    "end": args.end, "smoke": bool(args.smoke),
                                    "db_path": requested_db,
                                    "db_path_actual": str(actual_db),
                                    "exclude_bse": bool(args.exclude_bse),
                                    "etf_pool_start_date": args.etf_pool_start_date,
                                    "engine_profile": args.engine_profile},
                            source={})
    doc["smoke"] = {"requested": bool(args.smoke), "db_path_used": None,
                    "status": None, "command": None, "stop_collection": False}
    store = ManifestStore(manifest_path)
    store.write(doc)
    try:
        lock_root = out_parent / ".locks"
        scope = LockScope(lock_root=lock_root, default_timeout=120.0,
                          l0_task_id="ptrade_convert")
        with scope.hold(1, f"ptrade_convert:{Path(args.strategy).stem}"):
            from quantstudio.strategy_compiler.orchestrator import orchestrate_source
            run_card = orchestrate_source(
                args.strategy, start=args.start, end=args.end,
                out_dir=out_parent, run_smoke=bool(args.smoke),
                db_path=actual_db, exclude_bse=bool(args.exclude_bse),
                etf_pool_start_date=args.etf_pool_start_date,
                engine_profile=args.engine_profile, target="dual")

        strategy_id = str(run_card.get("strategy_id") or Path(args.strategy).stem)
        strategy_dir = out_parent / strategy_id
        rc_path = strategy_dir / "run_card.json"
        product = None
        for art in run_card.get("artifacts", []):
            if str(art.get("name", "")).endswith("_ptrade.py"):
                product = Path(str(art.get("path"))).resolve()
                break
        if product is None or not product.is_file():
            raise RuntimeError("run_card 未登记 PTrade 产物")
        artifacts = []
        for path in (product, Path(str(product) + ".gen.json"), rc_path,
                     strategy_dir / "source_import_report.json",
                     strategy_dir / "capability_report.json"):
            if path.is_file():
                artifacts.append({"name": path.name, "path": str(path),
                                  "sha256": __import__("hashlib").sha256(
                                      path.read_bytes()).hexdigest(),
                                  "bytes": path.stat().st_size})
        smoke_card = run_card.get("smoke_backtest") or {}
        doc["source"] = {"path": str(Path(args.strategy).resolve()),
                         "sha256": __import__("hashlib").sha256(
                             Path(args.strategy).read_bytes()).hexdigest()}
        doc["run_card"] = {"path": str(rc_path),
                           "sha256": __import__("hashlib").sha256(
                               rc_path.read_bytes()).hexdigest() if rc_path.is_file() else None}
        doc["report_status"] = run_card.get("status")
        doc["smoke"] = {
            "requested": bool(args.smoke),
            "db_path_used": str(actual_db) if args.smoke else None,
            "status": smoke_card.get("status") if args.smoke else None,
            "command": smoke_card.get("command") if args.smoke else None,
            "stop_collection": bool(args.smoke),
        }
        if args.smoke:
            cmd = str(smoke_card.get("command") or "")
            if not cmd or str(actual_db) not in cmd:
                raise RuntimeError("DB_PATH_NOT_PROPAGATED: smoke command 未携带实际 db_path")
            if requested_db and str(actual_db) != str(Path(requested_db).expanduser().resolve()):
                raise RuntimeError("DB_PATH_NOT_PROPAGATED: requested/actual db_path 不一致")
        doc["artifacts"] = artifacts
        if run_card.get("status") not in ("PASS", "PARTIAL"):
            doc.update({"state": "err",
                        "error": {"code": "CONVERT_BLOCKED",
                                  "message": f"run_card status={run_card.get('status')}"},
                        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
            store.write(doc)
            return 3
        doc.update({"state": "done", "error": None,
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        final = store.finalize_job(doc, base=out_parent, roots=(out_parent,))
        return 0 if final.get("state") == "done" else 3
    except Exception as exc:
        doc.update({"state": "err",
                    "error": {"code": getattr(exc, "code", "KERNEL_ERROR"),
                              "message": f"{type(exc).__name__}: {exc}"},
                    "traceback": traceback.format_exc(limit=8),
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        store.write(doc)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
