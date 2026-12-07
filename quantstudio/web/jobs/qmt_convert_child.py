"""M2 2A：QMT 转换子进程（唯一内核 orchestrate_source(target='qmt')）。"""
from __future__ import annotations

import argparse
import time
import traceback
from pathlib import Path

from quantstudio.core.artifact_manifest import ManifestStore, make_job_manifest
from ..services.qmt_common import (PTRADE_EXPORT, atomic_json, sha256,
                                   validate_source)

REPO = Path(__file__).resolve().parents[3]


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--strategy", required=True)
    p.add_argument("--out-parent", default=str(PTRADE_EXPORT))
    p.add_argument("--db", default=None)
    p.add_argument("--manifest", required=True)
    p.add_argument("--attempt", type=int, default=0)
    p.add_argument("--progress", required=True)
    args = p.parse_args(argv)

    manifest_path = Path(args.manifest).resolve()
    progress_path = Path(args.progress).resolve()
    doc = make_job_manifest(job_id=args.job_id, kind="qmt_convert", state="running",
                            created_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    doc.update({"strategy_dir": None, "product": None, "run_card": None,
                "run_card_status": None, "stage": None, "warnings": []})
    doc["attempt"] = args.attempt
    store = ManifestStore(manifest_path)
    store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
    atomic_json(progress_path, {"stage": "validate", "percent": 5,
                                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    try:
        source, source_sha = validate_source(args.strategy)
        doc["source"] = {"path": str(source), "sha256": source_sha}
        # R-2 写域收口（v2.4 §2.2）：原来用 atomic_json 直写，完全绕过 ManifestStore，
        # 会让状态迁移守卫失去覆盖面。改为统一走 store.write()。
        store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
        atomic_json(progress_path, {"stage": "convert", "percent": 20,
                                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")})

        from quantstudio.strategy_compiler.orchestrator import orchestrate_source

        out_parent = Path(args.out_parent).resolve()
        run_card = orchestrate_source(
            source, out_dir=out_parent, run_smoke=False, strict=True,
            db_path=Path(args.db) if args.db else None,
            target="qmt", deploy_qmt=False)
        strategy_id = str(run_card.get("strategy_id") or source.stem.replace("_quantstudio", ""))
        strategy_dir = out_parent / strategy_id
        rc_path = strategy_dir / "run_card.json"
        report_path = strategy_dir / "source_import_report.json"
        doc.update({
            "strategy_id": strategy_id,
            "strategy_dir": str(strategy_dir),
            "run_card": {"path": str(rc_path),
                         "sha256": sha256(rc_path) if rc_path.is_file() else None},
            "run_card_status": run_card.get("status"),
            "report_status": run_card.get("status"),
            "stage": run_card.get("stage"),
            "warnings": list(run_card.get("warnings") or []),
        })
        if run_card.get("status") not in ("PASS", "PARTIAL"):
            doc["artifacts"] = [
                {"name": p.name, "path": str(p), "sha256": sha256(p),
                 "bytes": p.stat().st_size}
                for p in (rc_path, report_path) if p.is_file()
            ]
            doc.update({"state": "err",
                        "error": {"code": "CONVERT_BLOCKED",
                                  "message": f"run_card status={run_card.get('status')}"},
                        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
            store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
            return 3

        product = None
        for art in run_card.get("artifacts", []):
            name = str(art.get("name") or "")
            if name.endswith("_qmt.py"):
                product = Path(str(art.get("path"))).resolve()
                break
        if product is None or not product.is_file():
            raise RuntimeError("run_card 未登记 QMT 产物")
        product_sha = sha256(product)
        if product_sha != next((a.get("sha256") for a in run_card.get("artifacts", [])
                                if str(a.get("name", "")).endswith("_qmt.py")), None):
            raise RuntimeError("QMT 产物 SHA 与 run_card 不一致")

        artifacts = []
        for label, path in (("run_card", rc_path), ("source_import_report", report_path),
                            ("product", product)):
            if path.is_file():
                artifacts.append({"name": path.name, "path": str(path),
                                  "sha256": sha256(path), "bytes": path.stat().st_size})
        doc.update({
            "product": {"name": product.name, "path": str(product),
                        "sha256": product_sha, "bytes": product.stat().st_size},
            "artifacts": artifacts,
        })
        doc["state"] = "done"
        doc["report_status"] = run_card.get("status")
        doc["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        final = store.finalize_job(doc, base=out_parent, roots=(out_parent,),
                                        enforce=True,
                                        job_path=manifest_path.parent / "job.json")
        atomic_json(progress_path, {"stage": "done", "percent": 100,
                                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return 0 if final.get("state") == "done" else 3
    except BaseException as exc:  # noqa: BLE001
        doc.update({"state": "err",
                    "error": {"code": "KERNEL_ERROR",
                              "message": f"{type(exc).__name__}: {exc}"},
                    "traceback": traceback.format_exc(limit=8),
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
