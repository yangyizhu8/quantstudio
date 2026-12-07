"""P1 QMT 部署子进程：统一 P0 lock/manifest/backup/PathPolicy（Web 壳层）。"""
from __future__ import annotations

import argparse
import time
import traceback
from pathlib import Path

from quantstudio.core.artifact_manifest import ManifestStore, make_job_manifest
from quantstudio.core.path_policy import PathPolicyError, operator_policy

REPO = Path(__file__).resolve().parents[3]


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--source-root", action="append", default=[])
    p.add_argument("--strategy-id", required=True)
    p.add_argument("--target", required=True)
    p.add_argument("--allowed-target", action="append", default=[])
    p.add_argument("--manifest", required=True)
    p.add_argument("--attempt", type=int, default=0)
    p.add_argument("--job-dir", required=True)
    p.add_argument("--lock", default=None)          # 兼容旧参数；P0 锁由内核管理
    p.add_argument("--deploy-manifest", default=None)
    p.add_argument("--legacy", action="store_true")
    p.add_argument("--source-time", default=None)
    args = p.parse_args(argv)

    manifest_path = Path(args.manifest).resolve()
    job_dir = Path(args.job_dir).resolve()
    target = Path(args.target).expanduser().resolve()
    source = Path(args.source).expanduser()
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    doc = make_job_manifest(job_id=args.job_id, kind="qmt_deploy", state="running",
                            created_at=started)
    doc["attempt"] = args.attempt
    store = ManifestStore(manifest_path, list_field="entries", key="deploy_id")
    store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
    try:
        source_roots = tuple(Path(x) for x in args.source_root) or (
            REPO / "output" / "ptrade_export", REPO / "output" / "qmt_import")
        policy = operator_policy(source_roots=source_roots, target_roots=(target,),
                                 allow_arbitrary=False)
        source = policy.ensure_source(source, suffix=".py")
        target = policy.ensure_target(target, must_exist=True)
        from quantstudio.strategy_compiler import qmt_deploy as kd
        deploy_manifest = Path(args.deploy_manifest).resolve() if args.deploy_manifest else kd.MANIFEST_PATH
        source_sha = kd._sha256(source)
        legacy = None
        if args.legacy:
            legacy = {"legacy": True, "source_path": str(source),
                      "source_sha256": source_sha, "product_sha256": source_sha,
                      "source_time": args.source_time, "l2_confirmed": True}
        doc["source"] = {"path": str(source), "sha256": source_sha,
                         "legacy": bool(args.legacy),
                         "source_time": args.source_time}
        store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
        entry = kd.deploy_file(source, target, strategy_id=args.strategy_id,
                               origin="web", policy=policy,
                               backup_dir=job_dir / "backup",
                               manifest_path=deploy_manifest, legacy=legacy)
        target_file = Path(entry["dst"])
        doc["target"] = {"root": str(target), "path": str(target_file),
                         "sha256": entry["sha256"],
                         "preexisting_sha256": entry.get("preexisting_sha256")}
        doc["backup"] = ({"path": entry["backup"], "sha256": kd._sha256(Path(entry["backup"]))}
                         if entry.get("backup") else None)
        doc["artifacts"] = [{"name": target_file.name, "path": str(target_file),
                             "sha256": entry["sha256"],
                             "bytes": target_file.stat().st_size}]
        doc["deploy_manifest_entry"] = entry
        doc.update({"state": "done", "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        final = store.finalize_job(doc, base=job_dir, roots=(target,),
                                        enforce=True,
                                        job_path=manifest_path.parent / "job.json")
        return 0 if final.get("state") == "done" else 3
    except (PathPolicyError, FileNotFoundError) as exc:
        doc.update({"state": "err",
                    "error": {"code": getattr(exc, "code", "VALIDATION"),
                              "message": str(exc)},
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
        return 3
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", "ROLLBACK_FAILED" if "ROLLBACK_FAILED" in str(exc)
                       else "DEPLOY_FAILED")
        doc.update({"state": "err",
                    "error": {"code": code, "message": f"{type(exc).__name__}: {exc}"},
                    "restored": code != "ROLLBACK_FAILED",
                    "traceback": traceback.format_exc(limit=8),
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
        return 4 if code == "ROLLBACK_FAILED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
