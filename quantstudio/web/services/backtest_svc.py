"""M2 回测服务：来源白名单 + 子进程 + 进度/取消/超时 + 结果产物 containment。"""
from __future__ import annotations

import csv
import hashlib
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

REPO = Path(__file__).resolve().parents[3]
STRATEGY_ROOTS = (REPO / "quantstudio" / "backtest" / "strategies",
                  REPO / "output" / "ptrade_export")
RESULTS_ROOT = REPO / "output" / "backtest_results"
TERMINAL_STATES = frozenset({"done", "err", "cancelled", "timeout"})


class BacktestServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


def validate_strategy(path: str | Path) -> tuple[Path, str]:
    p = Path(path)
    if not p.is_absolute():
        p = REPO / p
    p = p.resolve()
    if p.suffix != ".py":
        raise BacktestServiceError("VALIDATION", "策略文件后缀必须是 .py", status=422)
    if not any(p == root.resolve() or root.resolve() in p.parents
               for root in STRATEGY_ROOTS):
        raise BacktestServiceError("VALIDATION", "策略路径不在白名单", status=422,
                                   detail={"path": str(p)})
    if not p.is_file():
        raise BacktestServiceError("NOT_FOUND", "策略文件不存在", status=404)
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


class BacktestManager:
    def __init__(self, data_root: Path | str, db_path: Path | str, *,
                 spawn: Callable[[list[str], dict], subprocess.Popen] | None = None,
                 timeout: float = 600.0, confirm_window: float = 10.0,
                 results_root: Path | str | None = None):
        self.data_root = Path(data_root)
        self.jobs_dir = self.data_root / "web_agent_backtests"
        self.db_path = Path(db_path)
        self.results_root = Path(results_root).resolve() if results_root else RESULTS_ROOT.resolve()
        self.spawn = spawn or self._default_spawn
        self.timeout = float(timeout)
        self.confirm_window = float(confirm_window)
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._threads: list[threading.Thread] = []

    def _job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def _manifest_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "manifest.json"

    def _job_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    @staticmethod
    def _sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _persist(self, job: dict) -> None:
        path = self._job_path(job["job_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._persist_lock:
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)

    def _manifest(self, job_id: str) -> Optional[dict]:
        try:
            data = json.loads(self._manifest_path(job_id).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def _result_root(self, job_id: str) -> tuple[Path, dict]:
        """以 manifest 登记的 output_dir 作为结果根；越界 fail-closed。"""
        manifest = self._manifest(job_id)
        if manifest is None:
            raise BacktestServiceError("NOT_FOUND", "回测任务不存在", status=404)
        raw = manifest.get("output_dir")
        if not raw:
            raise BacktestServiceError("ARTIFACT_NOT_FOUND",
                                       "manifest 缺少 output_dir", status=404)
        root = Path(str(raw)).resolve()
        allowed = self.results_root
        if root != allowed and allowed not in root.parents:
            raise BacktestServiceError("FORBIDDEN",
                                       "结果目录越界（不在既定结果根目录内）",
                                       status=403, detail={"output_dir": str(root)})
        if not root.is_dir():
            raise BacktestServiceError("ARTIFACT_NOT_FOUND", "结果目录不存在", status=404)
        return root, manifest

    def create(self, *, strategy: str, start: str, end: str,
               capital: float = 100000.0, db_path: str | None = None,
               coexistence: Optional[bool] = None) -> dict:
        if coexistence is False:
            raise BacktestServiceError("VALIDATION", "Web 不允许 coexistence=False",
                                       status=422)
        source, digest = validate_strategy(strategy)
        if not start or not end or start > end:
            raise BacktestServiceError("VALIDATION", "start/end 非法", status=422)
        job_id = uuid.uuid4().hex[:16]
        with self._lock:
            for job in self._jobs.values():
                if (job.get("state") not in TERMINAL_STATES
                        and job.get("source_sha256") == digest
                        and job.get("params", {}).get("start") == start
                        and job.get("params", {}).get("end") == end):
                    raise BacktestServiceError("CONFLICT", "相同回测任务已在运行",
                                               status=409)
            job_dir = self._job_dir(job_id)
            job_dir.mkdir(parents=True, exist_ok=False)
            cmd = [sys.executable, "-m", "quantstudio.web.jobs.backtest_child",
                   "--job-id", job_id, "--strategy", str(source),
                   "--start", start, "--end", end, "--capital", str(capital),
                   "--out-dir", str(job_dir),
                   "--manifest", str(self._manifest_path(job_id))]
            if db_path:
                cmd += ["--db", db_path]
            else:
                cmd += ["--db", str(self.db_path)]
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            proc = self.spawn(cmd, env)
            try:
                create_time = psutil.Process(proc.pid).create_time()
            except psutil.Error:
                create_time = 0.0
            job = {"job_id": job_id, "state": "running", "pid": proc.pid,
                   "create_time": create_time, "source": str(source),
                   "source_sha256": digest,
                   "params": {"start": start, "end": end, "capital": capital,
                              "coexistence": True},
                   "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "finished_at": None, "exit_code": None, "error": None}
            self._jobs[job_id] = job
            self._procs[job_id] = proc
            self._persist(job)
            t = threading.Thread(target=self._monitor, args=(job, proc), daemon=True)
            self._threads.append(t)
            t.start()
            return job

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
                self._persist(job)
                self._procs.pop(job["job_id"], None)
                return
            time.sleep(0.5)

    def _finish(self, job: dict, rc: int) -> None:
        with self._lock:
            if job.get("state") in TERMINAL_STATES:
                self._procs.pop(job["job_id"], None)
                return
            manifest = self._manifest(job["job_id"]) or {}
            ok = rc == 0 and manifest.get("state") == "done"
            if ok:
                try:
                    root, _ = self._result_root(job["job_id"])
                    for art in manifest.get("artifacts", []):
                        name = str(art.get("name", ""))
                        if Path(name).is_absolute() or ".." in Path(name).parts:
                            ok = False
                            break
                        path = (root / name).resolve()
                        if root not in path.parents and path != root:
                            ok = False
                            break
                        if not path.is_file():
                            ok = False
                            break
                        if hashlib.sha256(path.read_bytes()).hexdigest() != art.get("sha256"):
                            ok = False
                            break
                except BacktestServiceError:
                    ok = False
            job["exit_code"] = rc
            job["state"] = "done" if ok else "err"
            job["error"] = None if ok else (
                "ARTIFACT_INTEGRITY_FAILED" if rc == 0 else
                (manifest.get("error") or "BACKTEST_FAILED"))
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._persist(job)
            self._procs.pop(job["job_id"], None)

    def status(self, job_id: str) -> dict:
        job = self._jobs.get(job_id)
        if job is None:
            try:
                job = json.loads(self._job_path(job_id).read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError, OSError):
                manifest = self._manifest(job_id)
                if manifest is None:
                    raise BacktestServiceError("NOT_FOUND", "回测任务不存在", status=404)
                job = {"job_id": job_id, "state": manifest.get("state", "unknown"),
                       "error": manifest.get("error"),
                       "params": manifest.get("params", {}),
                       "source_sha256": (manifest.get("source") or {}).get("sha256"),
                       "created_at": manifest.get("created_at"),
                       "finished_at": manifest.get("finished_at")}
        manifest = self._manifest(job_id) or {}
        progress = None
        try:
            progress = json.loads((self._job_dir(job_id) / "progress.json")
                                  .read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            progress = None
        return {**job, "manifest": manifest, "progress": progress,
                "artifacts": manifest.get("artifacts", []),
                "metrics": manifest.get("metrics")}

    def cancel(self, job_id: str) -> dict:
        job = self.status(job_id)
        if job.get("state") in TERMINAL_STATES:
            raise BacktestServiceError("CONFLICT", "任务已终态", status=409)
        proc = self._procs.get(job_id)
        if proc is None:
            raise BacktestServiceError("NOT_FOUND", "任务进程不可达", status=409)
        try:
            proc.terminate()
            rc = proc.wait(timeout=self.confirm_window)
            job["exit_code"] = rc
            job["state"] = "cancelled"
        except subprocess.TimeoutExpired:
            job["state"] = "unconfirmed"
            job["error"] = "CANCEL_UNCONFIRMED"
        job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self._persist(job)
        self._procs.pop(job_id, None)
        return job

    def download(self, job_id: str, name: str) -> tuple[Path, str]:
        root, manifest = self._result_root(job_id)
        art = {a.get("name"): a for a in manifest.get("artifacts", [])
               if isinstance(a, dict)}
        if name not in art:
            raise BacktestServiceError("ARTIFACT_NOT_FOUND", "产物不在 manifest 中", status=404)
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise BacktestServiceError("ARTIFACT_NOT_FOUND", "非法产物路径", status=404)
        path = (root / name).resolve()
        if root not in path.parents or not path.is_file():
            raise BacktestServiceError("ARTIFACT_NOT_FOUND", "产物不存在", status=404)
        if self._sha(path) != art[name].get("sha256"):
            raise BacktestServiceError("ARTIFACT_NOT_FOUND", "产物 SHA-256 不一致",
                                       status=404)
        return path, art[name].get("sha256", "")

    def data(self, job_id: str) -> dict:
        root, manifest = self._result_root(job_id)
        out: dict = {"summary": manifest.get("metrics", {}).get("summary", {}),
                     "round_trips": manifest.get("metrics", {}).get("round_trips", []),
                     "trades": [], "daily_stats": [], "benchmark": []}
        for key, name in (("trades", "trades.csv"), ("daily_stats", "daily_stats.csv"),
                          ("benchmark", "benchmark.csv")):
            path = root / name
            if path.is_file():
                with path.open("r", encoding="utf-8-sig", newline="") as fh:
                    out[key] = list(csv.DictReader(fh))[:5000]
        return out

    def kline(self, job_id: str, *, start: str | None = None,
              end: str | None = None, code: str | None = None) -> dict:
        data = self.data(job_id)
        series = [r for r in data["benchmark"]
                  if (not start or str(r.get("date", "")) >= start)
                  and (not end or str(r.get("date", "")) <= end)]
        trades = [r for r in data["trades"]
                  if (not start or str(r.get("datetime", ""))[:10] >= start)
                  and (not end or str(r.get("datetime", ""))[:10] <= end)
                  and (not code or str(r.get("code", "")) == code)]
        return {"series": series[:5000], "trades": trades[:5000],
                "start": start, "end": end, "code": code}

    def shutdown(self) -> None:
        for t in list(self._threads):
            t.join(timeout=3)
        self._threads.clear()
        self._procs.clear()

    def _default_spawn(self, cmd: list[str], env: dict) -> subprocess.Popen:
        return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
