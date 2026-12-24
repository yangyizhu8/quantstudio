"""P3 PTrade 部署子进程（quickmode 来源；固定 Demo 输出根；P0 job manifest）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
import traceback
from pathlib import Path

from quantstudio.core.artifact_manifest import ManifestStore, make_job_manifest
from quantstudio.core.lock_scope import LockScope
from quantstudio.ptrade_deploy.quickmode import build_quick_config
from quantstudio.ptrade_deploy.deliver import safe_dir_name

REPO = Path(__file__).resolve().parents[3]
DEMO_ROOT = REPO / "Demo_account_Real_account"

#: P3-1 必需产物键（由本契约定义，不由 manifest 自证）；GEN 旁挂件另行判定
REQUIRED_KEYS = ("product", "report", "runbook")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


#: 内核入口（模块级名字，便于测试在同一形态下注入 policy；生产恒用默认严格策略）
def _run_deploy(config_path: str, **kw) -> dict:
    from quantstudio.ptrade_deploy import run_deploy

    return run_deploy(config_path, **kw).to_dict()


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job-id", required=True)
    p.add_argument("--product", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--profile", default="daily_eod_1450")
    p.add_argument("--keep-versions", type=int, default=None)
    p.add_argument("--job-dir", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--attempt", type=int, default=0)
    p.add_argument("--compat", action="store_true",
                   help="迁移期文档性别名：仅登记 params.compat=true，不放宽任何安全闸")
    p.add_argument("--managed-task")
    p.add_argument("--snapshot-sha")
    args = p.parse_args(argv)
    job_dir = Path(args.job_dir).resolve()
    manifest_path = Path(args.manifest).resolve()
    product = Path(args.product).resolve()
    # P3-3：内核按 safe_dir_name 规范化目录名；子进程必须用**同一套**规则，
    # 否则备份/复核会指向一个内核从未写过的目录（原始名可能超长或含非法字符）。
    from quantstudio.ptrade_deploy import managed_consumer as managed
    from quantstudio.ptrade_deploy.runner import default_policy
    import os
    verified = None
    output_root = DEMO_ROOT
    try:
        if args.managed_task is not None:
            verified = managed.verify(args.managed_task)
            job = json.loads((job_dir / "job.json").read_bytes())
            if (args.compat or verified.source != product or verified.config is None
                    or args.snapshot_sha != os.environ["QS_W2_SNAPSHOT_SHA256"]
                    or job["job_id"] != args.job_id or job_dir.name != args.job_id
                    or manifest_path != job_dir / "manifest.json"
                    or job["params"]["snapshot_sha"] != args.snapshot_sha
                    or job["params"]["managed_task"] != args.managed_task
                    or job["source"]["sha256"] != verified.task["source_sha256"]
                    or job["intent"] != "none" or job["state"] != "running"
                    or (args.name, args.profile, args.keep_versions) !=
                    (verified.task["approved_target"], verified.task["profile"], verified.task["keep_versions"])):
                return 9
            output_root = verified.root / "delivery"
        elif managed.mounted():
            managed.guard_history(product, default_policy())
    except Exception:
        return 9
    out_dir = output_root / safe_dir_name(args.name, fallback="strategy")
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    doc = make_job_manifest(job_id=args.job_id, kind="ptrade_deploy", state="running",
                            created_at=started,
                            params={"product_path": str(product), "name": args.name,
                                    "profile": args.profile,
                                    "keep_versions": args.keep_versions,
                                    "output_root": str(output_root)},
                            source={"path": str(product), "sha256": _sha(product)})
    doc["attempt"] = args.attempt
    store = ManifestStore(manifest_path)
    store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
    try:
        backup = job_dir / "backup"
        pre = []
        if out_dir.is_dir():
            backup.mkdir(parents=True, exist_ok=True)
            for f in sorted(p for p in out_dir.iterdir() if p.is_file()):
                shutil.copy2(f, backup / f.name)
                pre.append({"name": f.name, "sha256": _sha(f)})
        if verified:
            verified.recheck()
            def check_job():
                disk = json.loads((job_dir / "job.json").read_bytes())
                if (disk["job_id"] != args.job_id or disk["intent"] != "none"
                        or disk["state"] != "running" or disk["attempt"] != args.attempt
                        or disk["params"]["snapshot_sha"] != args.snapshot_sha
                        or disk["params"]["managed_task"] != args.managed_task):
                    raise ValueError("部署作业已变更")

            binding = managed.job_check.set(check_job)
            try:
                report = _run_deploy(str(verified.config), **managed.deploy_options(verified))
            finally:
                managed.job_check.reset(binding)
        else:
            config_path = job_dir / "deploy.yaml"
            config_path.write_text(
                build_quick_config(args.name, str(product), profile=args.profile,
                                   output_root=str(output_root), dir_name=args.name,
                                   keep_versions=args.keep_versions),
                encoding="utf-8")
            # M3 第一刀：CLI / PyQt / Web 三端壳层统一显式传入 default_policy() 走严格输入闸门。
            # compat 只登记审计字段，继续经过相同闸门。
            from quantstudio.ptrade_deploy.runner import default_policy
            report = _run_deploy(str(config_path), compat=bool(args.compat),
                                 policy=default_policy())
        report_path = job_dir / "deploy-report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                               encoding="utf-8")
        artifacts = [{"name": report_path.name, "path": str(report_path),
                      "sha256": _sha(report_path), "bytes": report_path.stat().st_size}]
        # P3-1：必需集不得由「文件恰好存在」自证，也不得静默跳过缺失项。
        # 判据来源＝本文件既定契约（REQUIRED_KEYS/GEN），manifest 里只做记录。
        declared = {str(k): Path(str(v))
                    for k, v in (report.get("artifacts") or {}).items()}
        problems = []
        for key in REQUIRED_KEYS:
            if key not in declared:
                problems.append(f"缺少必需产物键 {key}")
        prod = declared.get("product")
        gen = Path(str(prod) + ".gen.json") if prod is not None else None
        for key in REQUIRED_KEYS:
            fp = declared.get(key)
            if fp is None:
                continue
            if not fp.is_file():
                problems.append(f"必需产物文件不存在 {key}: {fp}")
            else:
                try:
                    inside = fp.resolve().is_relative_to(out_dir.resolve())
                except (OSError, ValueError):
                    inside = False
                if not inside:
                    problems.append(f"必需产物不在目标目录 {key}: {fp}"
                                    f"（期望位于 {out_dir}）")
        if gen is None:
            problems.append("缺 product 键，无法定位 GEN 旁挂件")
        elif not gen.is_file():
            problems.append(f"缺少 GEN 旁挂件: {gen}")
        for key, fp in declared.items():
            if fp.is_file():
                artifacts.append({"name": fp.name, "path": str(fp),
                                  "sha256": _sha(fp), "bytes": fp.stat().st_size})
        if gen is not None and gen.is_file():
            artifacts.append({"name": gen.name, "path": str(gen),
                              "sha256": _sha(gen), "bytes": gen.stat().st_size})
        doc["required_artifacts"] = {"keys": list(REQUIRED_KEYS), "gen": True}
        archive_root = out_dir / "_archive"
        arch = []
        if archive_root.is_dir():
            for v in sorted(archive_root.iterdir()):
                if v.is_dir():
                    files = [{"name": f.name, "sha256": _sha(f),
                              "bytes": f.stat().st_size}
                             for f in sorted(v.iterdir()) if f.is_file()]
                    arch.append({"version": v.name, "files": files})
        doc["stages"] = report.get("stages", {})
        doc["report"] = {"path": str(report_path), "sha256": _sha(report_path)}
        doc["artifacts"] = artifacts
        # H2：内核 `report["params"]`（compat / policy_mode）合并进 job manifest params，
        #     入口参数优先——内核只补缺，不覆盖 product/name/profile/keep_versions/output_root。
        for key, value in (report.get("params") or {}).items():
            doc["params"].setdefault(key, value)
        doc["backup"] = {"dir": str(backup), "files": pre} if pre or backup.is_dir() else None
        doc["archive"] = {"dir": str(archive_root), "versions": arch} if arch else None
        doc["manual_check_path"] = None
        if problems:
            # 必需集完整性失败优先于业务 PASS：缺件不得报成功
            doc.update({"state": "err",
                        "error": {"code": "ARTIFACT_INTEGRITY_FAILED",
                                  "message": "；".join(problems)}})
        elif report.get("status") == "PASS":
            doc.update({"state": "done", "error": None})
        else:
            doc.update({"state": "err",
                        "error": {"code": "DEPLOY_FAILED",
                                  "message": json.dumps(report.get("stages", {}), ensure_ascii=False)}})
        doc["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        final = store.finalize_job(doc, base=job_dir, roots=(output_root, job_dir),
                                        enforce=True,
                                        job_path=manifest_path.parent / "job.json")
        return 0 if final.get("state") == "done" else 3
    except Exception as exc:
        doc.update({"state": "err",
                    "error": {"code": getattr(exc, "code", "KERNEL_ERROR"),
                              "message": f"{type(exc).__name__}: {exc}"},
                    "traceback": traceback.format_exc(limit=8),
                    "manual_check_path": str(job_dir / "backup"),
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        store.write(doc, writer="auto", enforce=True,
                job_path=manifest_path.parent / "job.json")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
