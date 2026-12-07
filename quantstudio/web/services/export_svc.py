"""M1 第二批：K 线导出任务（固定 data/exports/<job_id>/；子进程；manifest + 哈希）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import psutil

from quantstudio.core.artifact_manifest import Liveness, probe_liveness

REPO = Path(__file__).resolve().parents[3]


class ExportServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class ExportManager:
    def __init__(self, data_root: Path | str, db_path: Path | str, *,
                 spawn: Callable[[list[str], dict], subprocess.Popen] | None = None,
                 confirm_window: float = 10.0):
        self.data_root = Path(data_root)
        self.exports_dir = self.data_root / "exports"
        self.db_path = Path(db_path)
        self.spawn = spawn or self._default_spawn
        self.confirm_window = float(confirm_window)
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._threads: list[threading.Thread] = []

    def _job_dir(self, job_id: str) -> Path:
        return self.exports_dir / job_id

    def _manifest_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "manifest.json"

    def _job_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    def _persist(self, job: dict) -> None:
        path = self._job_path(job["job_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._persist_lock:
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)

    def _read_job(self, job_id: str) -> Optional[dict]:
        try:
            data = json.loads(self._job_path(job_id).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def _manifest(self, job_id: str) -> Optional[dict]:
        try:
            data = json.loads(self._manifest_path(job_id).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def create(self, params: dict) -> dict:
        job_type = str((params or {}).get("type") or "")
        if job_type != "kline":
            raise ExportServiceError("VALIDATION", f"仅支持 kline 导出（收到 {job_type}）",
                                     status=422)
        codes = [str(c) for c in ((params or {}).get("codes") or []) if str(c).strip()]
        freqs = [str(f) for f in ((params or {}).get("freqs") or ["daily"]) if str(f).strip()]
        if not codes:
            raise ExportServiceError("VALIDATION", "codes 不能为空", status=422)
        job_id = uuid.uuid4().hex[:16]
        with self._lock:
            job_dir = self._job_dir(job_id)
            job_dir.mkdir(parents=True, exist_ok=False)
            manifest_path = self._manifest_path(job_id)
            attempt = 1
            cmd = [sys.executable, "-m", "quantstudio.web.jobs.export_child",
                   "--job-id", job_id, "--db", str(self.db_path),
                   "--out-dir", str(job_dir), "--manifest", str(manifest_path),
                   "--codes", ",".join(codes), "--freqs", ",".join(freqs),
                   "--attempt", str(attempt)]
            # R-2/R-3 v2.4 §3.4.2（老师第 27 轮）：**父进程先预留 job.json 再起子进程**，
            # 子进程提交结果证据，父进程按实际退出码与最新权威状态提交终态。
            job = {"job_id": job_id, "type": "kline", "state": "running",
                   "attempt": attempt,
                   "params": {"codes": codes, "freqs": freqs},
                   "pid": None, "create_time": 0.0,
                   "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "finished_at": None, "exit_code": None, "error": None}
            self._jobs[job_id] = job
            self._persist(job)          # ① 先预留（job.json 落盘后子进程才可能写 manifest）

            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            proc = self.spawn(cmd, env)
            try:
                create_time = psutil.Process(proc.pid).create_time()
            except psutil.Error:
                create_time = 0.0
            job["pid"] = proc.pid
            job["create_time"] = create_time
            self._procs[job_id] = proc
            self._persist(job)
            t = threading.Thread(target=self._monitor, args=(job, proc), daemon=True)
            self._threads.append(t)
            t.start()
            return job

    def _monitor(self, job: dict, proc: subprocess.Popen) -> None:
        try:
            rc = proc.wait()
        except Exception:  # noqa: BLE001
            rc = None
        self._finish(job, rc)

    def _alive(self, job: dict) -> bool:
        """R-2 补充（v2.4 §3.10）：基线 export_svc **没有** _alive，此处补齐。

        供重启恢复/状态查询判定「进程是否仍在」，口径与其余四个服务一致。
        """
        return self._liveness(job) is Liveness.ALIVE

    def _liveness(self, job: dict):
        return probe_liveness(job, self._procs.get(job.get("job_id")))

    def _exit_confirmed(self, job: dict) -> bool:
        """只有确认退出才为 True；UNCONFIRMED 不放行（同 ptrade_deploy_svc 口径）。"""
        return self._liveness(job) is Liveness.EXITED

    def _finish(self, job: dict, rc: Optional[int]) -> None:
        with self._lock:
            if job.get("state") in ("done", "err", "cancelled", "unconfirmed"):
                self._procs.pop(job["job_id"], None)
                return
            manifest = self._manifest(job["job_id"]) or {}
            job["exit_code"] = rc
            ok = (rc == 0 and manifest.get("state") == "done"
                  and isinstance(manifest.get("artifacts"), list))
            if ok:
                # 产物哈希复核
                base = self._job_dir(job["job_id"])
                for art in manifest["artifacts"]:
                    path = (base / art.get("name", "")).resolve()
                    if base.resolve() not in path.parents or not path.is_file():
                        ok = False
                        break
                    import hashlib
                    if hashlib.sha256(path.read_bytes()).hexdigest() != art.get("sha256"):
                        ok = False
                        break
            job["state"] = "done" if ok else "err"
            job["error"] = None if ok else (manifest.get("error") or "EXPORT_FAILED")
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._persist(job)
            self._procs.pop(job["job_id"], None)

    def status(self, job_id: str) -> dict:
        job = self._jobs.get(job_id) or self._read_job(job_id)
        if job is None:
            raise ExportServiceError("EXPORT_NOT_FOUND", "导出任务不存在", status=404)
        manifest = self._manifest(job_id) or {}
        return {**job, "artifacts": manifest.get("artifacts", [])}

    def cancel(self, job_id: str) -> dict:
        job = self.status(job_id)
        if job.get("state") not in ("running", "unconfirmed"):
            raise ExportServiceError("CONFLICT", "任务已终态", status=409)
        proc = self._procs.get(job_id)
        if proc is None:
            raise ExportServiceError("EXPORT_NOT_FOUND", "任务进程不可达", status=409)
        try:
            proc.terminate()
            rc = proc.wait(timeout=self.confirm_window)
            job["exit_code"] = rc
            job["state"] = "cancelled"
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        except subprocess.TimeoutExpired:
            job["state"] = "unconfirmed"
            job["error"] = "CANCEL_UNCONFIRMED"
        self._procs.pop(job_id, None)
        self._persist(job)
        return job

    def download(self, job_id: str, name: str) -> tuple[Path, str]:
        manifest = self._manifest(job_id)
        if manifest is None:
            raise ExportServiceError("EXPORT_NOT_FOUND", "导出任务不存在", status=404)
        artifacts = {a.get("name"): a for a in manifest.get("artifacts", [])
                     if isinstance(a, dict)}
        if name not in artifacts:
            raise ExportServiceError("ARTIFACT_NOT_FOUND", "产物不在 manifest 中", status=404)
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ExportServiceError("ARTIFACT_NOT_FOUND", "非法产物路径", status=404)
        base = self._job_dir(job_id).resolve()
        path = (base / name).resolve()
        if base not in path.parents or not path.is_file():
            raise ExportServiceError("ARTIFACT_NOT_FOUND", "产物不存在", status=404)
        return path, artifacts[name].get("sha256", "")

    def shutdown(self) -> None:
        for t in list(self._threads):
            t.join(timeout=3)
        self._threads.clear()
        self._procs.clear()

    def _default_spawn(self, cmd: list[str], env: dict) -> subprocess.Popen:
        return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
