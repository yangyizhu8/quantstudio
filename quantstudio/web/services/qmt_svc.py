"""M2 2A：QMT 转换/部署任务管理（子进程 + 生命周期 + manifest/恢复）。"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import psutil

from .qmt_common import (PTRADE_EXPORT, QMT_IMPORT, REPO, atomic_json,
                         read_json, sha256, validate_product, validate_source)
from quantstudio.core.artifact_manifest import Liveness, probe_liveness
from quantstudio.core.path_policy import PathPolicyError, web_policy

TERMINAL = frozenset({"done", "err", "cancelled", "timeout"})
ACTIVE_STATES = frozenset({"running", "recovery_pending", "unconfirmed"})
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class QmtServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class QmtManager:
    def __init__(self, data_root: Path | str, db_path: Path | str, *,
                 spawn: Callable[[list[str], dict], subprocess.Popen] | None = None,
                 timeout: float = 600.0, confirm_window: float = 10.0,
                 strategy_roots: tuple[Path, ...] = (),
                 product_roots: tuple[Path, ...] = (),
                 allowed_targets: Optional[list[Path]] = None,
                 deploy_manifest: Optional[Path] = None,
                 out_parent: Optional[Path] = None,
                 production_readonly: bool = False):
        self.data_root = Path(data_root)
        self.qmt_dir = self.data_root / "web_agent_qmt"
        self.converts_dir = self.qmt_dir / "converts"
        self.deploys_dir = self.qmt_dir / "deploys"
        self.db_path = Path(db_path) if db_path else None
        self.spawn = spawn or self._default_spawn
        self.timeout = float(timeout)
        self.confirm_window = float(confirm_window)
        self.strategy_roots = strategy_roots or (REPO / "quantstudio" / "backtest" / "strategies",
                                                 REPO / "output" / "ptrade_export")
        self.product_roots = product_roots or (PTRADE_EXPORT, QMT_IMPORT)
        self._allowed_targets = ([Path(x) for x in allowed_targets]
                                 if allowed_targets is not None else None)
        self.deploy_manifest = Path(deploy_manifest) if deploy_manifest else None
        self.out_parent = Path(out_parent) if out_parent else PTRADE_EXPORT
        self.production_readonly = bool(production_readonly)
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._threads: list[threading.Thread] = []
        if not self.production_readonly:
            self.qmt_dir.mkdir(parents=True, exist_ok=True)

    # ---------- paths / validation ----------
    def _job_dir(self, kind: str, job_id: str) -> Path:
        if not _JOB_ID_RE.fullmatch(str(job_id)):
            raise QmtServiceError("NOT_FOUND", "任务不存在", status=404)
        return (self.converts_dir if kind == "qmt_convert" else self.deploys_dir) / job_id

    def _job_path(self, kind: str, job_id: str) -> Path:
        return self._job_dir(kind, job_id) / "job.json"

    def _manifest_path(self, kind: str, job_id: str) -> Path:
        return self._job_dir(kind, job_id) / "manifest.json"

    def _manifest(self, kind: str, job_id: str) -> Optional[dict]:
        return read_json(self._manifest_path(kind, job_id))

    def _is_active_job(self, job: dict, kind: str) -> bool:
        if job.get("state") not in ACTIVE_STATES:
            return False
        if job.get("state") == "running":
            manifest = self._manifest(kind, str(job.get("job_id", "")))
            if manifest and manifest.get("state") in TERMINAL:
                return False
        return True

    def _iter_persisted(self, kind: str) -> list[dict]:
        root = self.converts_dir if kind == "qmt_convert" else self.deploys_dir
        if not root.is_dir():
            return []
        out = []
        for job_dir in sorted(root.iterdir()):
            if not job_dir.is_dir():
                continue
            job = read_json(job_dir / "job.json")
            if isinstance(job, dict) and _JOB_ID_RE.fullmatch(str(job.get("job_id", ""))):
                out.append(job)
        return out

    def _kind_of(self, job_id: str) -> str:
        if not _JOB_ID_RE.fullmatch(str(job_id)):
            return "qmt_convert"
        for kind, root in (("qmt_convert", self.converts_dir),
                           ("qmt_deploy", self.deploys_dir)):
            if (root / job_id).is_dir():
                return kind
        return "qmt_convert"

    def allowed_targets(self) -> list[Path]:
        if self._allowed_targets is not None:
            return [p.expanduser().resolve() for p in self._allowed_targets]
        env = os.environ.get("QS_WEB_QMT_DEPLOY_ROOTS", "")
        if env.strip():
            return [Path(x).expanduser().resolve() for x in env.split(os.pathsep) if x.strip()]
        from quantstudio.strategy_compiler.qmt_deploy import resolve_deploy_dir
        p = resolve_deploy_dir()
        return [p.resolve()] if p else []

    def resolve_target(self, target_dir: str | Path | None = None) -> Path:
        allowed = self.allowed_targets()
        if not allowed:
            raise QmtServiceError("DEPLOY_TARGET_NOT_CONFIGURED",
                                  "QMT 部署目录未配置", status=409)
        if target_dir is None:
            if len(allowed) != 1:
                raise QmtServiceError("DEPLOY_TARGET_AMBIGUOUS",
                                      "存在多个允许的 QMT 部署目录，需显式指定", status=409)
            target = allowed[0]
        else:
            target = Path(target_dir).expanduser().resolve()
        if target not in allowed:
            raise QmtServiceError("DEPLOY_TARGET_FORBIDDEN",
                                  "部署目标不在白名单", status=403,
                                  detail={"target": str(target)})
        if not target.is_dir():
            raise QmtServiceError("DEPLOY_TARGET_NOT_CONFIGURED",
                                  "QMT 部署目录不存在", status=409)
        return target

    def list_strategies(self) -> list[dict]:
        out: list[dict] = []
        for root in self.strategy_roots:
            root = Path(root)
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*.py")):
                try:
                    p, digest = validate_source(path, roots=self.strategy_roots)
                except (ValueError, FileNotFoundError):
                    continue
                out.append({"path": str(p), "name": p.name, "sha256": digest})
        return out[:500]

    # ---------- create ----------
    def create_convert(self, strategy: str) -> dict:
        try:
            policy = web_policy(source_roots=self.strategy_roots)
            source = policy.ensure_source(strategy, suffix=".py")
            digest = sha256(source)
        except PathPolicyError as exc:
            raise QmtServiceError(exc.code, str(exc),
                                  status=403 if exc.code.startswith("PATH_") else 422,
                                  detail=exc.detail)
        except FileNotFoundError as exc:
            raise QmtServiceError("NOT_FOUND", str(exc), status=404)
        with self._lock:
            candidates = list(self._jobs.values()) + self._iter_persisted("qmt_convert")
            for job in candidates:
                if (job.get("kind", "qmt_convert") == "qmt_convert"
                        and self._is_active_job(job, "qmt_convert")
                        and job.get("params", {}).get("source_sha256") == digest):
                    raise QmtServiceError("CONFLICT", "相同策略存在未终态转换任务",
                                          status=409,
                                          detail={"state": job.get("state")})
        job_id = uuid.uuid4().hex[:16]
        job_dir = self._job_dir("qmt_convert", job_id)
        job_dir.mkdir(parents=True, exist_ok=False)
        manifest = self._manifest_path("qmt_convert", job_id)
        progress = job_dir / "progress.json"
        cmd = [sys.executable, "-m", "quantstudio.web.jobs.qmt_convert_child",
               "--job-id", job_id, "--strategy", str(source),
               "--out-parent", str(self.out_parent), "--manifest", str(manifest),
               "--progress", str(progress)]
        if self.db_path:
            cmd += ["--db", str(self.db_path)]
        return self._launch("qmt_convert", job_dir, {
            "strategy": str(source), "source_sha256": digest,
            "strategy_id": source.stem.replace("_quantstudio", "")}, cmd)

    def create_deploy(self, conversion_job_id: str = "", *,
                      target_dir: str | Path | None = None,
                      legacy_product: str | None = None,
                      ack_legacy: bool = False) -> dict:
        legacy = False
        source_time = None
        if legacy_product:
            policy = web_policy(source_roots=(QMT_IMPORT,))
            try:
                product_path = policy.ensure_source(legacy_product, suffix=".py")
                product_sha = sha256(product_path)
                policy.qmt_legacy_provenance(
                    product_path, source_sha256=product_sha,
                    product_sha256=product_sha, ack_legacy=ack_legacy)
            except PathPolicyError as exc:
                raise QmtServiceError(exc.code, str(exc),
                                      status=403 if exc.code.startswith("PATH_") else 422,
                                      detail=exc.detail)
            legacy = True
            source_time = time.strftime("%Y-%m-%dT%H:%M:%S",
                                        time.localtime(product_path.stat().st_mtime))
            strategy_id = product_path.stem
            conversion_job_id = ""
        else:
            if not _JOB_ID_RE.fullmatch(str(conversion_job_id)):
                raise QmtServiceError("PRODUCT_NOT_FOUND", "转换任务不存在", status=404)
            conv = self._manifest("qmt_convert", conversion_job_id)
            if conv is None or conv.get("state") != "done":
                raise QmtServiceError("PRODUCT_NOT_FOUND", "转换任务不存在或未完成", status=404)
            product = conv.get("product") or {}
            try:
                product_path, product_sha = validate_product(product.get("path", ""),
                                                             roots=self.product_roots)
            except ValueError as exc:
                raise QmtServiceError("PRODUCT_STALE", str(exc), status=409)
            except FileNotFoundError as exc:
                raise QmtServiceError("PRODUCT_STALE", str(exc), status=409)
            if product_sha != product.get("sha256"):
                raise QmtServiceError("PRODUCT_STALE", "转换产物 SHA 已变化，请重新转换",
                                      status=409)
            strategy_id = str(conv.get("strategy_id") or product_path.stem)
        target = self.resolve_target(target_dir)
        with self._lock:
            candidates = list(self._jobs.values()) + self._iter_persisted("qmt_deploy")
            for job in candidates:
                if (job.get("kind", "qmt_deploy") == "qmt_deploy"
                        and self._is_active_job(job, "qmt_deploy")
                        and job.get("params", {}).get("source_sha256") == product_sha
                        and job.get("params", {}).get("target") == str(target)):
                    raise QmtServiceError("CONFLICT", "相同产物存在未终态部署任务",
                                          status=409,
                                          detail={"state": job.get("state")})
        job_id = uuid.uuid4().hex[:16]
        job_dir = self._job_dir("qmt_deploy", job_id)
        job_dir.mkdir(parents=True, exist_ok=False)
        manifest = self._manifest_path("qmt_deploy", job_id)
        lock = self.qmt_dir / ".qmt_deploy.lock"
        cmd = [sys.executable, "-m", "quantstudio.web.jobs.qmt_deploy_child",
               "--job-id", job_id, "--source", str(product_path),
               "--strategy-id", strategy_id, "--target", str(target),
               "--manifest", str(manifest), "--job-dir", str(job_dir),
               "--lock", str(lock)]
        if self.deploy_manifest:
            cmd += ["--deploy-manifest", str(self.deploy_manifest)]
        if legacy:
            cmd += ["--legacy"]
            if source_time:
                cmd += ["--source-time", source_time]
        for allowed in self.allowed_targets():
            cmd += ["--allowed-target", str(allowed)]
        for root in self.product_roots:
            cmd += ["--source-root", str(root)]
        target_file = target / _target_filename(strategy_id)
        return self._launch("qmt_deploy", job_dir, {
            "conversion_job_id": conversion_job_id, "source": str(product_path),
            "source_sha256": product_sha, "strategy_id": strategy_id,
            "legacy": legacy, "source_time": source_time,
            "target": str(target), "target_existed": target_file.is_file()}, cmd)

    def _launch(self, kind: str, job_dir: Path, params: dict, cmd: list[str]) -> dict:
        job_id = job_dir.name
        # cmd 已含 job-id/manifest；这里只补 env/进程管理
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        proc = self.spawn(cmd, env)
        try:
            create_time = psutil.Process(proc.pid).create_time()
        except psutil.Error:
            create_time = 0.0
        job = {"job_id": job_id, "kind": kind, "state": "running", "params": params,
               "pid": proc.pid, "create_time": create_time,
               "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "finished_at": None, "exit_code": None, "error": None}
        self._jobs[job_id] = job
        self._procs[job_id] = proc
        self._persist(job)
        t = threading.Thread(target=self._monitor, args=(job, proc), daemon=True)
        self._threads.append(t)
        t.start()
        return job

    # ---------- lifecycle ----------
    def _persist(self, job: dict) -> None:
        if self.production_readonly:
            return
        path = self._job_path(job["kind"], job["job_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._persist_lock:
            atomic_json(path, job)

    def _monitor(self, job: dict, proc: subprocess.Popen) -> None:
        deadline = time.monotonic() + self.timeout
        while True:
            rc = proc.poll()
            if rc is not None:
                self._finish(job, rc)
                return
            if time.monotonic() >= deadline:
                try:
                    proc.terminate()
                    proc.wait(timeout=self.confirm_window)
                    job["state"] = "timeout"
                except subprocess.TimeoutExpired:
                    job["state"] = "unconfirmed"
                job["error"] = "TIMEOUT"
                job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                self._restore_if_needed(job)
                self._persist(job)
                self._procs.pop(job["job_id"], None)
                return
            time.sleep(0.3)

    def _artifact_ok(self, path: Path, sha: str, roots: tuple[Path, ...]) -> bool:
        try:
            p = path.resolve()
        except OSError:
            return False
        if not any(p == r.resolve() or r.resolve() in p.parents for r in roots):
            return False
        return p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == sha

    def _finish(self, job: dict, rc: int) -> None:
        with self._lock:
            if job.get("state") in TERMINAL:
                self._procs.pop(job["job_id"], None)
                return
            manifest = self._manifest(job["kind"], job["job_id"]) or {}
            ok = rc == 0 and manifest.get("state") == "done"
            if ok and job["kind"] == "qmt_convert":
                for art in manifest.get("artifacts", []):
                    if not self._artifact_ok(Path(str(art.get("path"))),
                                             str(art.get("sha256")),
                                             self.product_roots + (self._job_dir("qmt_convert", job["job_id"]),)):
                        ok = False
                        break
            if ok and job["kind"] == "qmt_deploy":
                tgt = manifest.get("target") or {}
                src = manifest.get("source") or {}
                allowed = tuple(self.allowed_targets())
                if not tgt.get("path") or not src.get("sha256"):
                    ok = False
                elif not self._artifact_ok(Path(str(tgt["path"])), str(src["sha256"]), allowed):
                    ok = False
                else:
                    for art in manifest.get("artifacts", []):
                        if not self._artifact_ok(Path(str(art.get("path"))),
                                                 str(art.get("sha256")),
                                                 allowed + (self._job_dir("qmt_deploy", job["job_id"]),)):
                            ok = False
                            break
            job["exit_code"] = rc
            job["state"] = "done" if ok else "err"
            job["error"] = None if ok else (
                manifest.get("error") or
                ("ARTIFACT_INTEGRITY_FAILED" if rc == 0 else "QMT_JOB_FAILED"))
            if not ok and job["kind"] == "qmt_deploy":
                self._restore_if_needed(job)
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._persist(job)
            self._procs.pop(job["job_id"], None)

    def _process_alive(self, job: dict) -> bool:
        """R-2 修复（v2.4 §3.7）：接入统一三态判据。

        原实现用 cmdline 子串兜底 —— PID 复用时会被骗过（老师第 19 轮）。
        现在只有「确认仍运行」返回 True。
        """
        return probe_liveness(job, self._procs.get(job.get("job_id"))) is Liveness.ALIVE

    def _process_liveness(self, job: dict):
        return probe_liveness(job, self._procs.get(job.get("job_id")))

    def _liveness(self, job: dict):
        """与其余三个服务同名，便于统一口径与测试。"""
        return self._process_liveness(job)

    def _exit_confirmed(self, job: dict) -> bool:
        """只有确认退出才为 True；UNCONFIRMED 不放行（同 ptrade_deploy_svc 口径）。"""
        return self._liveness(job) is Liveness.EXITED

    def status(self, job_id: str) -> dict:
        if not _JOB_ID_RE.fullmatch(str(job_id)):
            raise QmtServiceError("NOT_FOUND", "任务不存在", status=404)
        job = self._jobs.get(job_id)
        if job is None:
            kind = self._kind_of(job_id)
            job = read_json(self._job_path(kind, job_id))
        if job is None:
            kind = self._kind_of(job_id)
            manifest = self._manifest(kind, job_id)
            if manifest is None:
                raise QmtServiceError("NOT_FOUND", "任务不存在", status=404)
            terminal = manifest.get("state") in TERMINAL
            job = {"job_id": job_id, "kind": kind,
                   "state": manifest.get("state") if terminal else "recovery_pending",
                   "params": {}, "error": manifest.get("error") if terminal else "PROCESS_UNCONFIRMED",
                   "created_at": manifest.get("created_at"),
                   "finished_at": manifest.get("finished_at")}
        kind = job.get("kind") or self._kind_of(job_id)
        manifest = self._manifest(kind, job_id) or {}
        if job.get("state") == "running":
            if self._process_alive(job):
                pass
            elif manifest.get("state") in TERMINAL:
                job["state"] = manifest["state"]
                job["error"] = manifest.get("error") or job.get("error")
                job["finished_at"] = manifest.get("finished_at") or job.get("finished_at")
            else:
                job["state"] = "recovery_pending"
                job["error"] = job.get("error") or "PROCESS_LOST"
            if not self.production_readonly:
                try:
                    self._persist(job)
                except OSError:
                    pass
        progress = read_json(self._job_dir(kind, job_id) / "progress.json")
        return {**job, "manifest": manifest, "progress": progress,
                "artifacts": manifest.get("artifacts", []),
                "run_card_status": manifest.get("run_card_status"),
                "product": manifest.get("product"),
                "target": manifest.get("target"),
                "backup": manifest.get("backup")}

    def cancel(self, job_id: str) -> dict:
        job = self.status(job_id)
        if job.get("state") in TERMINAL:
            raise QmtServiceError("CONFLICT", "任务已终态", status=409)
        proc = self._procs.get(job_id)
        if proc is None:
            raise QmtServiceError("NOT_FOUND", "任务进程不可达", status=409)
        try:
            proc.terminate()
            rc = proc.wait(timeout=self.confirm_window)
            job["exit_code"] = rc
            job["state"] = "cancelled"
            self._restore_if_needed(job)
        except subprocess.TimeoutExpired:
            job["state"] = "unconfirmed"
            job["error"] = "CANCEL_UNCONFIRMED"
        job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self._persist(job)
        self._procs.pop(job_id, None)
        return job

    def _restore_if_needed(self, job: dict) -> None:
        if job.get("kind") != "qmt_deploy":
            return
        manifest = self._manifest("qmt_deploy", job["job_id"]) or {}
        if manifest.get("state") == "done":
            return
        target = manifest.get("target") or {}
        backup = manifest.get("backup") or {}
        target_file = Path(str(target.get("path") or ""))
        if target.get("existed"):
            bpath = Path(str(backup.get("path") or ""))
            if not bpath.is_file():
                return
            try:
                shutil.copy2(bpath, target_file)
                if sha256(target_file) != target.get("preexisting_sha256"):
                    raise RuntimeError("恢复后 SHA 不一致")
            except BaseException as exc:  # noqa: BLE001
                job["state"] = "err"
                job["error"] = f"ROLLBACK_FAILED: {type(exc).__name__}: {exc}"
        elif target_file.is_file():
            try:
                target_file.unlink()
            except OSError as exc:
                job["state"] = "err"
                job["error"] = f"ROLLBACK_FAILED: {type(exc).__name__}: {exc}"

    def list_products(self) -> list[dict]:
        out: list[dict] = []
        if not self.converts_dir.is_dir():
            return out
        for job_dir in sorted(self.converts_dir.iterdir()):
            if not job_dir.is_dir():
                continue
            manifest = read_json(job_dir / "manifest.json") or {}
            if manifest.get("state") != "done":
                continue
            product = manifest.get("product") or {}
            try:
                p, digest = validate_product(product.get("path", ""), roots=self.product_roots)
            except (ValueError, FileNotFoundError):
                continue
            if digest != product.get("sha256"):
                continue
            out.append({"source_kind": "conversion", "conversion_job_id": job_dir.name,
                        "strategy_id": manifest.get("strategy_id"),
                        "product": p.name, "path": str(p), "sha256": digest,
                        "run_card_status": manifest.get("run_card_status"),
                        "created_at": manifest.get("created_at")})
        return out

    def list_legacy_products(self) -> list[dict]:
        root = QMT_IMPORT
        if not root.is_dir():
            return []
        out = []
        for p in sorted(root.glob("*.py")):
            try:
                digest = sha256(p)
            except OSError:
                continue
            out.append({"source_kind": "legacy", "conversion_job_id": None,
                        "strategy_id": p.stem, "product": p.name, "path": str(p),
                        "sha256": digest, "run_card_status": None, "legacy": True,
                        "source_time": time.strftime(
                            "%Y-%m-%dT%H:%M:%S",
                            time.localtime(p.stat().st_mtime)),
                        "created_at": None})
        return out

    def target_info(self) -> dict:
        allowed = self.allowed_targets()
        return {"configured": bool(allowed), "target": str(allowed[0]) if len(allowed) == 1 else None,
                "count": len(allowed)}

    def shutdown(self) -> None:
        for t in list(self._threads):
            t.join(timeout=3)
        self._threads.clear()
        self._procs.clear()

    def _default_spawn(self, cmd: list[str], env: dict) -> subprocess.Popen:
        return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _target_filename(strategy_id: str) -> str:
    from quantstudio.strategy_compiler.qmt_deploy import target_filename
    return target_filename(strategy_id)
