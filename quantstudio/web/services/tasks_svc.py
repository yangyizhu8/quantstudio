"""M1 采集任务服务：列表 / 去重执行 / 取消 / 终态确认 / 重启归属。

- 执行走既有 daemon once 入口（不复制采集逻辑）；
- 终态以 runtime manifest verdict 为准，缺失/异常不得静默判成功；
- 重启后由 manifest 回读 + psutil 核验；死亡进程只登记，不判成功。
"""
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

from quantstudio.web.core import errors
from quantstudio.web.core.holder import verify_runtime_manifest

REPO = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_DIR = REPO / "config" / "profiles" / "mcp_only"
TERMINAL_STATES = frozenset({"done", "err", "cancelled", "recovered_dead"})


class TaskServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class TaskManager:
    def __init__(self, data_root: Path | str, *, config_dir: Path | str | None = None,
                 spawn: Callable[[list[str], dict], subprocess.Popen] | None = None,
                 confirm_window: float = 10.0, persist_recovery: bool = True):
        self.data_root = Path(data_root)
        self.config_dir = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
        self.manifest_dir = self.data_root / "web_agent_tasks"
        self.spawn = spawn or self._default_spawn
        self.confirm_window = float(confirm_window)
        # 生产只读：恢复状态只进内存，绝不回写 manifest
        self.persist_recovery = bool(persist_recovery)
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen] = {}
        self._jobs: dict[str, dict] = {}
        self._recover()

    # ------------------------------------------------------------------ 读
    def list_tasks(self) -> list[dict]:
        path = self.config_dir / "collector_tasks.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        out = []
        for task in data.get("tasks", []):
            out.append({"name": task.get("name"), "enabled": task.get("enabled"),
                        "source": task.get("source"), "table": task.get("table"),
                        "freq": task.get("freq")})
        return out

    def list_jobs(self) -> list[dict]:
        return sorted(self._jobs.values(), key=lambda j: j.get("started_at") or "",
                      reverse=True)

    def _manifest_path(self, job_id: str) -> Path:
        return self.manifest_dir / f"{job_id}.json"

    def _persist(self, job: dict) -> None:
        self.manifest_dir.mkdir(parents=True, exist_ok=True)
        path = self._manifest_path(job["job_id"])
        with self._persist_lock:
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)

    def _read_job(self, job_id: str) -> Optional[dict]:
        path = self._manifest_path(job_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def _recover(self) -> None:
        if not self.manifest_dir.is_dir():
            return
        for path in self.manifest_dir.glob("*.json"):
            job = self._read_job(path.stem)
            if not job or job.get("state") not in ("running", "unconfirmed"):
                continue
            runtime = None
            if job.get("runtime_manifest"):
                try:
                    runtime = json.loads(Path(job["runtime_manifest"]).read_text(encoding="utf-8"))
                except (FileNotFoundError, json.JSONDecodeError, OSError):
                    runtime = None
            verdict = verify_runtime_manifest(runtime) if runtime else "stale"
            if verdict == "ok":
                job["state"] = "running"
            elif verdict == "unknown":
                job["state"] = "unconfirmed"
                job["error_code"] = "TASK_IDENTITY_UNKNOWN"
            else:
                job["state"] = "recovered_dead"       # 不判成功
                job["error_code"] = "TASK_RECOVERED_DEAD"
                job.setdefault("finished_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
            if self.persist_recovery:
                self._persist(job)
            self._jobs[job["job_id"]] = job

    def status(self, job_id: str) -> dict:
        job = self._jobs.get(job_id) or self._read_job(job_id)
        if job is None:
            raise TaskServiceError(errors.TASK_NOT_FOUND, "任务不存在", status=404)
        return job

    def _active_for_task(self, task_name: Optional[str]) -> Optional[dict]:
        for job in self._jobs.values():
            if job.get("task") == task_name and job.get("state") not in TERMINAL_STATES:
                return job
        return None

    # ------------------------------------------------------------------ 写
    def run(self, task_name: Optional[str] = None) -> dict:
        with self._lock:
            if self._active_for_task(task_name):
                raise TaskServiceError(errors.TASK_BUSY,
                                       f"任务已在运行：{task_name or 'ALL'}", status=409)
            job_id = uuid.uuid4().hex[:16]
            runtime_manifest = self.manifest_dir / f"{job_id}.runtime.json"
            cmd = [sys.executable, "-m", "quantstudio.pipeline.daemon",
                   "--mode", "once",
                   "--config-dir", str(self.config_dir),
                   "--runtime-manifest", str(runtime_manifest),
                   "--runtime-nonce", job_id,
                   "--quality-audit", "task"]
            if task_name:
                cmd += ["--task", task_name]
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            proc = self.spawn(cmd, env)
            try:
                create_time = psutil.Process(proc.pid).create_time()
            except psutil.Error:
                create_time = 0.0
            job = {"job_id": job_id, "task": task_name, "state": "running",
                   "pid": proc.pid, "create_time": create_time,
                   "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "finished_at": None, "exit_code": None, "error_code": None,
                   "runtime_manifest": str(runtime_manifest), "confirmed": False}
            self._jobs[job_id] = job
            self._procs[job_id] = proc
            self._persist(job)
            threading.Thread(target=self._monitor, args=(job, proc),
                             daemon=True).start()
            return job

    def _monitor(self, job: dict, proc: subprocess.Popen) -> None:
        try:
            rc = proc.wait()
        except Exception:  # noqa: BLE001
            rc = None
        self._finish(job, rc)

    def _finish(self, job: dict, rc: Optional[int]) -> None:
        with self._lock:
            if job.get("state") in TERMINAL_STATES:
                self._procs.pop(job["job_id"], None)
                return
            runtime = None
            try:
                runtime = json.loads(
                    Path(job["runtime_manifest"]).read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError, OSError):
                runtime = None
            verdict = (runtime or {}).get("verdict") or {}
            job["exit_code"] = rc
            if (rc == 0 and verdict.get("task_ok") is True
                    and verdict.get("exit_code") == 0):
                job["state"] = "done"
            else:
                job["state"] = "err"
                job["error_code"] = ("TASK_FAILED" if rc not in (0, None)
                                     else "TASK_VERDICT_MISSING")
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._persist(job)
            self._procs.pop(job["job_id"], None)

    def cancel(self, job_id: str) -> dict:
        job = self.status(job_id)
        if job.get("state") in TERMINAL_STATES:
            raise TaskServiceError(errors.CONFLICT, "任务已终态", status=409)
        proc = self._procs.get(job_id)
        if proc is None:
            raise TaskServiceError(errors.TASK_NOT_FOUND,
                                   "任务进程不可达（可能已重启）", status=409)
        try:
            proc.terminate()
            rc = proc.wait(timeout=self.confirm_window)
            job["exit_code"] = rc
            job["state"] = "cancelled"
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        except subprocess.TimeoutExpired:
            job["state"] = "unconfirmed"
            job["error_code"] = "CANCEL_UNCONFIRMED"
        self._procs.pop(job_id, None)
        self._persist(job)
        return job

    def confirm(self, job_id: str) -> dict:
        job = self.status(job_id)
        if job.get("state") not in TERMINAL_STATES:
            raise TaskServiceError(errors.CONFLICT, "任务尚未终态", status=409)
        job["confirmed"] = True
        self._persist(job)
        return job

    def shutdown(self) -> None:
        """仅释放本进程持有的句柄；不杀进程。"""
        self._procs.clear()

    def _default_spawn(self, cmd: list[str], env: dict) -> subprocess.Popen:
        return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
