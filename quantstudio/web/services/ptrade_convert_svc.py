"""P2 PTrade 转换任务管理（仅转换；不进入 P3 部署）。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import psutil

from quantstudio import _paths
from quantstudio.core.artifact_manifest import (
    Liveness, StateTransitionError, check_transition, probe_liveness)
from quantstudio.core.path_policy import PathPolicyError, web_policy
from .qmt_common import PTRADE_EXPORT, REPO, atomic_json, read_json, sha256

TERMINAL = frozenset({"done", "err", "cancelled", "timeout"})
ACTIVE = frozenset({"running", "recovery_pending", "unconfirmed"})
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class PTradeConvertError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class PTradeConvertManager:
    def __init__(self, data_root: Path | str, db_path: Path | str | None, *,
                 spawn: Callable[[list[str], dict], subprocess.Popen] | None = None,
                 timeout: float = 900.0, confirm_window: float = 10.0,
                 source_roots: tuple[Path, ...] = (),
                 out_parent: Path | str | None = None,
                 production_readonly: bool = False):
        self.data_root = Path(data_root)
        self.ptrade_dir = self.data_root / "web_agent_ptrade"
        self.converts_dir = self.ptrade_dir / "converts"
        self.db_path = Path(db_path) if db_path else Path(_paths.db_path())
        self.spawn = spawn or self._default_spawn
        self.timeout = float(timeout)
        self.confirm_window = float(confirm_window)
        self.source_roots = source_roots or (REPO / "quantstudio" / "backtest" / "strategies",
                                             PTRADE_EXPORT)
        self.out_parent = Path(out_parent) if out_parent else PTRADE_EXPORT
        self.production_readonly = bool(production_readonly)
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._threads: list[threading.Thread] = []
        if not self.production_readonly:
            self.ptrade_dir.mkdir(parents=True, exist_ok=True)

    # ---------- paths ----------
    def _job_dir(self, job_id: str) -> Path:
        if not _JOB_ID_RE.fullmatch(str(job_id)):
            raise PTradeConvertError("NOT_FOUND", "任务不存在", status=404)
        return self.converts_dir / job_id

    def _job_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    def _manifest_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "manifest.json"

    def _manifest(self, job_id: str) -> Optional[dict]:
        return read_json(self._manifest_path(job_id))

    def _persist(self, job: dict) -> None:
        if self.production_readonly:
            return
        path = self._job_path(job["job_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._persist_lock:
            atomic_json(path, job)

    def _iter_persisted(self) -> list[dict]:
        if not self.converts_dir.is_dir():
            return []
        out = []
        for d in sorted(self.converts_dir.iterdir()):
            if d.is_dir():
                job = read_json(d / "job.json")
                if isinstance(job, dict) and _JOB_ID_RE.fullmatch(str(job.get("job_id", ""))):
                    out.append(job)
        return out

    # ---------- validation ----------
    def list_strategies(self) -> list[dict]:
        out = []
        for root in self.source_roots:
            root = Path(root)
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*.py")):
                if p.is_symlink():
                    continue
                out.append({"path": str(p.resolve()), "name": p.name,
                            "sha256": sha256(p)})
        return out[:500]

    def _validate_db_path(self, db_path: str | None) -> Path:
        if not db_path:
            return self.db_path.resolve()
        policy = web_policy(source_roots=(self.data_root.resolve(),
                                          Path(_paths.DATA_ROOT).resolve()))
        try:
            return policy.ensure_source(db_path, suffix=".db")
        except PathPolicyError as exc:
            raise PTradeConvertError(exc.code, str(exc),
                                     status=403 if exc.code.startswith("PATH_") else 422,
                                     detail=exc.detail)

    def create(self, *, strategy: str, start: str, end: str, smoke: bool = False,
               db_path: str | None = None, exclude_bse: bool = False,
               etf_pool_start_date: str | None = None,
               engine_profile: str | None = None) -> dict:
        policy = web_policy(source_roots=self.source_roots)
        try:
            source = policy.ensure_source(strategy, suffix=".py")
        except PathPolicyError as exc:
            raise PTradeConvertError(exc.code, str(exc),
                                     status=403 if exc.code.startswith("PATH_") else 422,
                                     detail=exc.detail)
        if not start or not end or start > end:
            raise PTradeConvertError("VALIDATION", "start/end 非法", status=422)
        requested_db = str(db_path) if db_path else None
        actual_db = self._validate_db_path(db_path)
        digest = sha256(source)
        strategy_id = source.stem.replace("_quantstudio", "")
        with self._lock:
            for job in list(self._jobs.values()) + self._iter_persisted():
                if (job.get("state") in ACTIVE
                        and job.get("params", {}).get("source_sha256") == digest
                        and job.get("params", {}).get("smoke") == bool(smoke)
                        and job.get("params", {}).get("start") == start
                        and job.get("params", {}).get("end") == end):
                    raise PTradeConvertError("CONFLICT", "相同转换任务未终态", status=409,
                                             detail={"state": job.get("state")})
        job_id = uuid.uuid4().hex[:16]
        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=False)
        manifest = self._manifest_path(job_id)
        progress = job_dir / "progress.json"
        attempt = 1
        cmd = [sys.executable, "-m", "quantstudio.web.jobs.ptrade_convert_child",
               "--job-id", job_id, "--strategy", str(source),
               "--start", start, "--end", end,
               "--out-parent", str(self.out_parent),
               "--db-path", str(actual_db),
               "--manifest", str(manifest), "--progress", str(progress),
               "--attempt", str(attempt)]
        if requested_db:
            cmd += ["--db-path-requested", requested_db]
        if smoke:
            cmd += ["--smoke"]
        if exclude_bse:
            cmd += ["--exclude-bse"]
        if etf_pool_start_date:
            cmd += ["--etf-pool-start-date", etf_pool_start_date]
        if engine_profile:
            cmd += ["--engine-profile", engine_profile]

        # R-2/R-3 v2.4 §3.4.2：**父进程先落盘预留作业 + 执行尝试，再起子进程**。
        # 这样迟到子进程写 manifest 时，权威 job.json 已存在，守卫可按 job_id+attempt 判定。
        job = {"job_id": job_id, "kind": "ptrade_convert", "state": "running",
               "attempt": attempt,
               "params": {"strategy": str(source), "strategy_id": strategy_id,
                          "source_sha256": digest, "start": start, "end": end,
                          "smoke": bool(smoke), "db_path": requested_db,
                          "db_path_actual": str(actual_db),
                          "exclude_bse": bool(exclude_bse),
                          "etf_pool_start_date": etf_pool_start_date,
                          "engine_profile": engine_profile},
               "pid": None, "create_time": 0.0,
               "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "finished_at": None, "exit_code": None, "error": None}
        self._jobs[job_id] = job
        self._persist(job)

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
            time.sleep(0.3)

    def _finish(self, job: dict, rc: int) -> None:
        with self._lock:
            # R-2 缺陷 A 修复（v2.4 §3.2/§3.3）：先以【磁盘为权威】重读现状，
            # 终态不可被自动完成路径改写；迟到结果只记审计事件。
            disk = read_json(self._job_path(job["job_id"])) or {}
            prev_state = disk.get("state") if isinstance(disk, dict) else None
            if prev_state is not None:
                job = {**disk, **{k: v for k, v in job.items() if k != "state"}}
            manifest = self._manifest(job["job_id"]) or {}
            ok = rc == 0 and manifest.get("state") == "done"
            if ok:
                base = self._job_dir(job["job_id"])
                for art in manifest.get("artifacts", []):
                    p = Path(str(art.get("path")))
                    if not p.is_absolute():
                        p = base / p
                    try:
                        p = p.resolve()
                    except OSError:
                        ok = False
                        break
                    if not (p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()
                            == art.get("sha256")):
                        ok = False
                        break
            new_state = "done" if ok else "err"
            try:
                check_transition(prev_state, new_state, writer="auto")
            except StateTransitionError as exc:
                if prev_state == "cancelled":
                    self._record_late_completion(job, rc, manifest)
                # 终态不可逆：保留磁盘现状，不回写 state
                self._procs.pop(job["job_id"], None)
                return
            job["exit_code"] = rc
            job["state"] = new_state
            job["error"] = None if ok else (manifest.get("error") or "CONVERT_FAILED")
            job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            # R-2/R-3 v2.4 §3.4.2 第二条（老师第 27 轮纠正）：
            # **published 由父进程在同一把 L2 锁内与 done 一起写入 job.json**，
            # 不是写子进程 manifest。子进程只生成候选结果证据（manifest.published_hint）。
            if ok:
                hint = manifest.get("published_hint") or {}
                job["published"] = {
                    "dir": hint.get("dir") or manifest.get("strategy_dir"),
                    "strategy_id": hint.get("strategy_id")
                    or job.get("params", {}).get("strategy_id"),
                    "attempt": hint.get("attempt", job.get("attempt", 0)),
                    "job_id": job["job_id"],
                    "files": [{"name": a.get("name"), "path": str(a.get("path")),
                               "sha256": a.get("sha256")}
                              for a in manifest.get("artifacts", [])],
                    "published_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
            self._persist(job)
            self._procs.pop(job["job_id"], None)

    def _record_late_completion(self, job: dict, rc: int, manifest: dict) -> None:
        """迟到完成审计事件（R-2/R-3 v2.4 §3.11）。

        老师第 19/20/22 轮裁定：**不写 job.json**（会破坏丙项的 before_snapshot_sha256
        前像契约），改为独立追加型事件；按「作业 + 执行尝试」去重。
        「产物已写盘」只有文件事实核验后才写。
        """
        try:
            path = self._job_dir(job["job_id"]) / "late_completion.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            key = f'{job.get("job_id")}:{job.get("attempt", 0)}'
            existing = set()
            if path.is_file():
                for line in path.read_text(encoding="utf-8").splitlines():
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    existing.add(f'{rec.get("job_id")}:{rec.get("attempt", 0)}')
            if key in existing:
                return
            verified = []
            base = self._job_dir(job["job_id"])
            for art in manifest.get("artifacts", []) or []:
                p = Path(str(art.get("path")))
                if not p.is_absolute():
                    p = base / p
                try:
                    if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == art.get("sha256"):
                        verified.append(art.get("name"))
                except OSError:
                    continue
            rec = {
                "job_id": job.get("job_id"),
                "attempt": job.get("attempt", 0),
                "observed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "exit_code": rc,
                "manifest_state": manifest.get("state"),
                "verified_artifacts": verified,
                "note": ("作业已取消后子进程自然完成；状态保持 cancelled，产物不进入成功路径"
                         if verified else "作业已取消后子进程自然完成；产物未通过核验"),
            }
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass                    # 审计留痕失败不影响状态机

    def _alive(self, job: dict) -> bool:
        """R-2 修复（v2.4 §3.7）：改用统一三态判定，不再用 cmdline 子串。

        「确认仍运行」才返回 True；EXITED 与 UNCONFIRMED 都返回 False，
        但调用方需要区分二者时用 _liveness()。
        """
        return self._liveness(job) is Liveness.ALIVE

    def _liveness(self, job: dict):
        return probe_liveness(job, self._procs.get(job.get("job_id")))

    def _exit_confirmed(self, job: dict) -> bool:
        """只有确认退出才为 True；UNCONFIRMED 不放行（四处服务统一口径）。"""
        return self._liveness(job) is Liveness.EXITED

    def status(self, job_id: str) -> dict:
        if not _JOB_ID_RE.fullmatch(str(job_id)):
            raise PTradeConvertError("NOT_FOUND", "任务不存在", status=404)
        job = self._jobs.get(job_id) or read_json(self._job_path(job_id))
        if job is None:
            manifest = self._manifest(job_id)
            if manifest is None:
                raise PTradeConvertError("NOT_FOUND", "任务不存在", status=404)
            job = {"job_id": job_id, "kind": "ptrade_convert",
                   "state": manifest.get("state") if manifest.get("state") in TERMINAL
                   else "recovery_pending", "params": {}, "error": manifest.get("error"),
                   "created_at": manifest.get("created_at"),
                   "finished_at": manifest.get("finished_at")}
        manifest = self._manifest(job_id) or {}
        if job.get("state") == "running":
            if self._alive(job):
                pass
            elif manifest.get("state") in TERMINAL:
                job["state"] = manifest["state"]
                job["error"] = manifest.get("error") or job.get("error")
                job["finished_at"] = manifest.get("finished_at")
            else:
                job["state"] = "recovery_pending"
                job["error"] = job.get("error") or "PROCESS_LOST"
            if not self.production_readonly:
                try:
                    self._persist(job)
                except OSError:
                    pass
        progress = read_json(self._job_dir(job_id) / "progress.json")
        return {**job, "manifest": manifest, "progress": progress,
                "artifacts": manifest.get("artifacts", []),
                "run_card_status": manifest.get("report_status"),
                "smoke": manifest.get("smoke")}

    def cancel(self, job_id: str) -> dict:
        """R-2 缺陷 C 修复（v2.4 §3.2c）：锁内落意图 -> 锁外发信号与等待 -> 回锁提交。"""
        job = self.status(job_id)
        if job.get("state") in TERMINAL:
            raise PTradeConvertError("CONFLICT", "任务已终态", status=409)
        proc = self._procs.get(job_id)
        if proc is None:
            raise PTradeConvertError("NOT_FOUND", "任务进程不可达", status=409)

        # ① 锁内持久化取消意图（持久化生效点：在此之前取消不算生效）
        with self._lock:
            fresh = read_json(self._job_path(job_id)) or dict(job)
            fresh["intent"] = "cancel"
            fresh["cancel_requested_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            try:
                self._persist(fresh)
            except OSError:
                raise PTradeConvertError("PERSIST_FAILED", "取消意图落盘失败", status=500)

        # ② 锁外发信号并等待（持锁等待会堵住子进程写 manifest）
        rc = None
        unconfirmed = False
        try:
            proc.terminate()
            rc = proc.wait(timeout=self.confirm_window)
        except subprocess.TimeoutExpired:
            unconfirmed = True

        # ③ 回锁重读 -> 确认同一次尝试/意图仍有效/状态允许迁移 -> 提交
        with self._lock:
            disk = read_json(self._job_path(job_id)) or {}
            if disk.get("state") in TERMINAL:
                # 期间已被自动完成路径提交终态：取消不再改写，保留既有决定
                self._procs.pop(job_id, None)
                return self.status(job_id)
            new_state = "unconfirmed" if unconfirmed else "cancelled"
            try:
                check_transition(disk.get("state", "running"), new_state, writer="cancel")
            except StateTransitionError as exc:
                raise PTradeConvertError("CONFLICT", str(exc), status=409)
            out = dict(disk)
            if not unconfirmed:
                out["exit_code"] = rc
            else:
                out["error"] = "CANCEL_UNCONFIRMED"
            out["state"] = new_state
            out["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._persist(out)
            if not unconfirmed:
                self._procs.pop(job_id, None)
            # 超时未确认退出：保留 Popen 句柄，便于后续 poll() 取退出读数（老师第 23 轮通过）
            self._jobs.pop(job_id, None)     # 内存缓存作废，下次读磁盘
        return self.status(job_id)

    def shutdown(self) -> None:
        for t in list(self._threads):
            t.join(timeout=3)
        self._threads.clear()
        self._procs.clear()

    def _default_spawn(self, cmd: list[str], env: dict) -> subprocess.Popen:
        return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
