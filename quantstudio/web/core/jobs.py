"""Job 状态机与子进程管理（M0-8 收口版）。

新格式（新任务唯一写入形态，原子落盘）::

    jobs/<job_id>.manifest.json   # job_id/pid/create_time/cmdline/task_type/owner/started_at/state
    jobs/<job_id>.json            # 报告
    jobs/<job_id>.log             # 子进程 stdout/stderr
    jobs/<job_id>.error.json      # 业务错误（可选）

兼容：旧 `jobs/<job_id>/manifest.json|report.json|error.json` **只读**，不删不改写；
旧格式字段不全导致无法完成三验 → 记录「恢复待核查」，不杀、不放行。

身份三验（重启恢复）：pid + create_time + cmdline（psutil）。分支：
- 三验通过 → 统一终止流程回收 → `recovered_killed`；
- 明确已退出 → `found_dead`（旧格式记 `interrupted_by_restart`）；
- 无法判断 / 权限失败 / PID 复用存疑 → `recovery_pending`（占槽、拒新审计、不杀进程）；
- 无 manifest 残留 → 仅登记，不删不杀不放行。
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from .config import repo_root

TERMINAL_STATES = frozenset({"done", "err"})
SLOT_STATES = frozenset({"running", "unconfirmed", "recovery_pending"})
_SAFE_MESSAGES = {
    "DB_BUSY": "数据库正被占用（采集/写入中）",
    "DB_NOT_FOUND": "数据库不存在",
    "KERNEL_ERR": "内核错误",
    "AUDIT_TIMEOUT": "任务超时（退出已确认）",
    "AUDIT_TIMEOUT_UNCONFIRMED": "任务超时（终止未确认）",
    "AUDIT_UNCONFIRMED": "终止未确认，槽位保持占用",
    "IDENTITY_MISMATCH": "任务身份不符，报告已丢弃",
    "REPORT_DROPPED": "报告缺失或身份不符",
    "FOUND_DEAD": "重启时确认原进程已退出",
    "RECOVERED_KILLED": "重启时回收孤儿进程（退出已确认）",
    "INTERRUPTED_BY_RESTART": "服务重启时任务未完成（旧格式，身份字段不全）",
    "RECOVERY_PENDING": "恢复待核查：原进程身份存疑，拒绝新审计",
    "INTERRUPTED_BY_SHUTDOWN": "服务关闭时任务被终止",
}


class JobBusy(RuntimeError):
    """并发已满（409 AUDIT_BUSY）。"""


class TooManyJobs(RuntimeError):
    """活跃/注册表配额已满（429 TOO_MANY_JOBS）。

    仅阻断新任务；**不做任何淘汰或文件删除**（256 的 LRU 淘汰语义按 R-B2=A 延期）。
    """


logger = logging.getLogger("quantstudio.web.jobs")


@dataclass
class Job:
    id: str
    kind: str
    root: Path                       # jobs 根目录（新格式）或旧作业子目录
    state: str = "running"           # running|unconfirmed|recovery_pending|done|err
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    pid: int | None = None
    result: dict | None = None
    error: dict | None = None
    recovered: bool = False
    legacy: bool = False
    params: dict = field(default_factory=dict)

    def manifest_path(self) -> Path:
        return self.root / f"{self.id}.manifest.json" if not self.legacy \
            else self.root / "manifest.json"

    def report_path(self) -> Path:
        return self.root / f"{self.id}.json" if not self.legacy \
            else self.root / "report.json"

    def error_path(self) -> Path:
        return self.root / f"{self.id}.error.json" if not self.legacy \
            else self.root / "error.json"


def _norm_cmd(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [str(x) for x in (value or [])]


def probe_identity(pid: int | None) -> dict:
    """返回 {status, process?, create_time?, cmdline?, detail}；status ∈ ok/dead/unknown。"""
    if not pid:
        return {"status": "dead", "detail": "manifest 无 pid"}
    try:
        proc = psutil.Process(int(pid))
    except psutil.NoSuchProcess:
        return {"status": "dead", "process": None}
    except psutil.AccessDenied as exc:
        return {"status": "unknown", "detail": f"AccessDenied: {exc}"}
    try:
        if proc.status() == psutil.STATUS_ZOMBIE:
            return {"status": "dead", "process": None}
        return {"status": "ok", "process": proc,
                "create_time": proc.create_time(), "cmdline": proc.cmdline()}
    except psutil.NoSuchProcess:
        return {"status": "dead", "process": None}
    except (psutil.AccessDenied, psutil.ZombieProcess) as exc:
        return {"status": "unknown", "detail": f"{type(exc).__name__}: {exc}"}


def verify_three(manifest: dict) -> dict:
    """pid + create_time + cmdline 三验。返回 {verdict, process?, detail?}。"""
    pid = manifest.get("pid")
    expected_ct = manifest.get("create_time")
    expected_cmd = manifest.get("cmdline")
    probe = probe_identity(pid)
    if probe["status"] == "dead":
        return {"verdict": "dead", "detail": probe.get("detail")}
    if probe["status"] == "unknown":
        return {"verdict": "unknown", "detail": probe.get("detail")}
    if expected_ct is None or expected_cmd is None:
        return {"verdict": "unknown", "detail": "manifest 缺 create_time/cmdline（旧格式）"}
    if abs(float(probe["create_time"]) - float(expected_ct)) > 1.0:
        return {"verdict": "mismatch", "detail": "PID 复用存疑（create_time 不符）"}
    if _norm_cmd(probe["cmdline"]) != _norm_cmd(expected_cmd):
        return {"verdict": "mismatch", "detail": "cmdline 不符（PID 复用存疑）"}
    return {"verdict": "ok", "process": probe["process"]}


class JobManager:
    def __init__(self, root: Path, max_audit: int = 1, timeout: float = 600.0,
                 confirm_window: float = 10.0, spawn=None, recover: bool = True,
                 max_active: int = 32, max_registry: int = 256):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_audit = int(max_audit)
        self.max_active = int(max_active)
        self.max_registry = int(max_registry)
        self.timeout = float(timeout)
        self.confirm_window = float(confirm_window)
        self._spawn = spawn or subprocess.Popen
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._procs: dict[str, object] = {}
        self._shutdown_ids: set[str] = set()
        self.orphans: list[dict] = []
        if recover:
            self._recover()

    # ------------------------------------------------------------ 查询
    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _slots_in_use(self) -> int:
        return sum(1 for j in self._jobs.values() if j.state in SLOT_STATES)

    def _active_count(self) -> int:
        """活跃 job 数（非终态：running/unconfirmed/recovery_pending）。"""
        return sum(1 for j in self._jobs.values() if j.state not in TERMINAL_STATES)

    def has_recovery_pending(self) -> bool:
        return any(j.state == "recovery_pending" for j in self._jobs.values())

    def snapshot(self, job: Job) -> dict:
        return {
            "job_id": job.id, "kind": job.kind, "state": job.state,
            "params": dict(job.params or {}),
            "terminal": job.state in TERMINAL_STATES, "recovered": job.recovered,
            "created": job.created, "updated": job.updated,
            "result": job.result,
            "error": (None if job.error is None else {
                "code": job.error.get("code"),
                "message": _SAFE_MESSAGES.get(job.error.get("code"), "任务失败")}),
        }

    # ------------------------------------------------------------ 原子写入
    @staticmethod
    def atomic_write_json(path: Path, data: dict) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def _update_manifest(self, job: Job, **fields) -> None:
        if job.legacy:
            return                          # 旧目录不改写
        path = job.manifest_path()
        data = self._read(path) or {"job_id": job.id, "pid": job.pid,
                                    "task_type": job.kind, "owner": "web"}
        data.update(fields)
        try:
            self.atomic_write_json(path, data)
        except OSError:
            pass

    # ------------------------------------------------------------ 启动
    def _start(self, *, kind: str, module: str, extra: list[str],
               params: dict | None = None) -> Job:
        job_id = uuid.uuid4().hex[:12]
        with self._lock:
            if self._slots_in_use() >= self.max_audit:
                raise JobBusy("已有任务占用槽位（含未确认/恢复待核查）")
            active = self._active_count()
            if active >= self.max_active:
                logger.warning(
                    "job_quota_blocked kind=%s reason=active_limit active=%d "
                    "max_active=%d registry=%d max_registry=%d",
                    kind, active, self.max_active, len(self._jobs), self.max_registry)
                raise TooManyJobs(
                    f"活跃任务已达上限 {self.max_active}（当前 {active}）")
            if len(self._jobs) >= self.max_registry:
                logger.warning(
                    "job_quota_blocked kind=%s reason=registry_limit active=%d "
                    "max_active=%d registry=%d max_registry=%d",
                    kind, active, self.max_active, len(self._jobs), self.max_registry)
                raise TooManyJobs(
                    f"任务注册表已达上限 {self.max_registry}"
                    "（终态淘汰语义按 R-B2=A 延期，未实施）")
            job = Job(id=job_id, kind=kind, root=self.root,
                      params=dict(params or {}))
            self._jobs[job_id] = job
        log_path = self.root / f"{job_id}.log"
        cmd = [sys.executable, "-I", "-m", module,
               "--job-id", job_id, "--out", str(self.root), *extra]
        try:
            with log_path.open("w", encoding="utf-8") as log_file:
                proc = self._spawn(cmd, cwd=str(repo_root()), env=os.environ.copy(),
                                   stdout=log_file, stderr=subprocess.STDOUT,
                                   text=True)
        except Exception:
            # 启动失败回滚：不得残留 running job（否则会永久占用活跃配额）
            with self._lock:
                self._jobs.pop(job_id, None)
                self._procs.pop(job_id, None)
            logger.exception("job_spawn_failed job_id=%s kind=%s", job_id, kind)
            raise
        job.pid = proc.pid
        self._procs[job.id] = proc
        threading.Thread(target=self._watch, args=(job, proc), daemon=True).start()
        return job

    def start_audit(self, db_path: str | Path, rules_path: str | Path) -> Job:
        return self._start(kind="quality_audit",
                           module="quantstudio.web.jobs.audit_child",
                           extra=["--db", str(db_path), "--rules", str(rules_path)])

    def start_checks(self, db_path: str | Path, ids: list[str]) -> Job:
        return self._start(kind="quality_checks",
                           module="quantstudio.web.jobs.checks_child",
                           extra=["--db", str(db_path), "--checks", ",".join(ids)],
                           params={"check_ids": list(ids)})

    # ------------------------------------------------------------ 终态
    def _finish(self, job: Job, *, state: str, result: dict | None = None,
                error: dict | None = None) -> bool:
        with self._lock:
            if job.state in TERMINAL_STATES:
                return False
            # 先原子写 manifest，再发布内存终态：观察者看到 done/err 时文件已一致
            extra = {"state": state, "finished_at": time.time(),
                     "error_code": (error or {}).get("code")}
            if job.params:
                extra["check_ids"] = list(job.params.get("check_ids") or [])
            self._update_manifest(job, **extra)
            job.state = state
            job.result = result
            job.error = error
            job.updated = time.time()
        return True

    def _watch(self, job: Job, proc) -> None:
        try:
            rc = proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            rc = self._terminate_and_confirm(proc)
            if rc is None:
                with self._lock:
                    if job.state not in TERMINAL_STATES:
                        job.state = "unconfirmed"
                        job.updated = time.time()
                        job.error = {"code": "AUDIT_UNCONFIRMED"}
                self._update_manifest(job, state="unconfirmed")
                threading.Thread(target=self._monitor_process,
                                 args=(job, proc), daemon=True).start()
                return
            self._finish(job, state="err", error={"code": "AUDIT_TIMEOUT"})
            return
        self._finalize(job, proc, rc)

    def _terminate_and_confirm(self, proc):
        for action in (proc.terminate, proc.kill):
            try:
                action()
            except Exception:  # noqa: BLE001
                pass
            try:
                return proc.wait(timeout=self.confirm_window)
            except subprocess.TimeoutExpired:
                continue
        return None

    def _monitor_process(self, job: Job, proc) -> None:
        proc.wait()
        self._finish(job, state="err",
                     error={"code": "AUDIT_TIMEOUT_UNCONFIRMED"})

    def _finalize(self, job: Job, proc, rc: int) -> None:
        if job.id in self._shutdown_ids:
            self._finish(job, state="err", error={"code": "INTERRUPTED_BY_SHUTDOWN"})
            return
        manifest = self._read(job.manifest_path())
        if manifest is not None and manifest.get("pid") not in (None, proc.pid):
            self._finish(job, state="err", error={"code": "IDENTITY_MISMATCH"})
            return
        if rc == 0:
            report = self._read(job.report_path())
            if report is None or report.get("job_id") != job.id:
                self._finish(job, state="err", error={"code": "REPORT_DROPPED"})
                return
            self._finish(job, state="done", result=report)
            return
        error = self._read(job.error_path()) or {}
        self._finish(job, state="err", error={"code": error.get("code") or "KERNEL_ERR",
                                              "returncode": rc})

    # ------------------------------------------------------------ 服务关闭
    def shutdown(self, window: float | None = None) -> None:
        window = self.confirm_window if window is None else float(window)
        for job_id, proc in list(self._procs.items()):
            job = self.get(job_id)
            if job is None or job.state not in SLOT_STATES:
                continue
            self._shutdown_ids.add(job.id)
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
            try:
                proc.wait(timeout=window)
                self._finish(job, state="err",
                             error={"code": "INTERRUPTED_BY_SHUTDOWN"})
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=window)
                except Exception:  # noqa: BLE001
                    with self._lock:
                        if job.state not in TERMINAL_STATES:
                            job.state = "unconfirmed"
                            job.updated = time.time()
                            job.error = {"code": "AUDIT_UNCONFIRMED"}
                    self._update_manifest(job, state="unconfirmed")

    # ------------------------------------------------------------ 重启恢复
    def _recover(self) -> None:
        seen: set[str] = set()
        for manifest_path in sorted(self.root.glob("*.manifest.json")):
            manifest = self._read(manifest_path) or {}
            job_id = str(manifest.get("job_id")
                         or manifest_path.name[:-len(".manifest.json")])
            job = Job(id=job_id,
                      kind=str(manifest.get("task_type") or manifest.get("kind") or "unknown"),
                      root=self.root, pid=manifest.get("pid"),
                      created=float(manifest.get("started_at") or time.time()),
                      recovered=True,
                      params={"check_ids": list(manifest.get("check_ids") or [])}
                      if manifest.get("check_ids") else {})
            seen.add(job_id)
            self._recover_job(job, manifest, legacy=False)
        for child in sorted(self.root.iterdir()):
            if not child.is_dir() or child.name in seen:
                continue
            manifest = self._read(child / "manifest.json")
            if manifest is None:
                self.orphans.append({"dir": child.name, "reason": "no_manifest"})
                continue
            job = Job(id=str(manifest.get("job_id") or child.name),
                      kind=str(manifest.get("kind") or "unknown"),
                      root=child, pid=manifest.get("pid"),
                      created=float(manifest.get("started_at") or time.time()),
                      recovered=True, legacy=True,
                      params={"check_ids": list(manifest.get("check_ids") or [])}
                      if manifest.get("check_ids") else {})
            seen.add(job.id)
            self._recover_job(job, manifest, legacy=True)

    def _recover_job(self, job: Job, manifest: dict, *, legacy: bool) -> None:
        report = self._read(job.report_path())
        error = self._read(job.error_path())
        if report is not None and report.get("job_id") == job.id:
            job.state, job.result = "done", report
        elif error is not None:
            job.state = "err"
            job.error = {"code": error.get("code") or "KERNEL_ERR"}
        elif manifest.get("state") in TERMINAL_STATES:
            job.state, job.error = "err", {"code": "INTERRUPTED_BY_RESTART"}
        else:
            verdict = verify_three(manifest)
            if verdict["verdict"] == "dead":
                job.state = "err"
                job.error = {"code": "INTERRUPTED_BY_RESTART" if legacy else "FOUND_DEAD"}
            elif verdict["verdict"] == "ok":
                proc = verdict["process"]
                rc = self._terminate_and_confirm(proc)
                if rc is not None:
                    job.state, job.error = "err", {"code": "RECOVERED_KILLED"}
                else:
                    job.state = "unconfirmed"
                    job.error = {"code": "AUDIT_UNCONFIRMED"}
                    threading.Thread(target=self._monitor_pid, args=(job,),
                                     daemon=True).start()
            else:
                with self._lock:
                    job.state = "recovery_pending"
                    job.error = {"code": "RECOVERY_PENDING"}
                threading.Thread(target=self._monitor_pid, args=(job,),
                                 daemon=True).start()
                self._update_manifest(job, state="recovery_pending")
        with self._lock:
            self._jobs[job.id] = job
        if job.state in TERMINAL_STATES and not job.legacy:
            # 恢复时落的终态同步回 manifest（原子写）
            self._update_manifest(job, state=job.state, finished_at=time.time(),
                                  error_code=(job.error or {}).get("code"))

    def _monitor_pid(self, job: Job) -> None:
        """等待 pid 消失；随后按"已退出"落终态（待核查/未确认分支共用）。

        候选 C：轮询期间若检测到受控 CLI 写的 ``<id>.verify.json``，按核实结论收敛
        （``confirm-alive`` 仅记录、不释放槽位；``confirm-dead`` 在进程确实存活时拒绝）。
        """
        while True:
            if probe_identity(job.pid)["status"] == "dead":
                break
            decision = self._read_verify_decision(job)
            if decision is not None and self._apply_verify_decision(job, decision):
                return
            time.sleep(0.5)
        report = self._read(job.report_path())
        if report is not None and report.get("job_id") == job.id:
            self._finish(job, state="done", result=report)
        elif job.state == "recovery_pending":
            self._finish(job, state="err", error={"code": "FOUND_DEAD"})
        else:
            self._finish(job, state="err",
                         error={"code": "AUDIT_TIMEOUT_UNCONFIRMED"})

    # ------------------------------------------------ 受控人工核实（候选 C）
    def _verify_evidence_path(self, job: Job) -> Path:
        return job.root / f"{job.id}.verify.json"

    def _read_verify_decision(self, job: Job) -> dict | None:
        """读取人工核实证据：只接受当前 job_id 且动作合法的记录；不删不改。"""
        if job.legacy:
            return None
        data = self._read(self._verify_evidence_path(job))
        if not isinstance(data, dict) or data.get("job_id") != job.id:
            return None
        if data.get("action") not in ("confirm-dead", "confirm-alive"):
            return None
        return data

    def _apply_verify_decision(self, job: Job, decision: dict) -> bool:
        """应用核实结论；返回 True 表示已落终态（槽位/配额随之释放）。"""
        if decision.get("action") == "confirm-alive":
            return False                      # 继续监视，不动槽位
        manifest = self._read(job.manifest_path()) or {}
        verdict = verify_three(manifest)
        if verdict["verdict"] == "ok":
            # 进程确实存活且身份一致 ⇒ 拒绝释放槽位（不杀进程）
            logger.warning("verify_refused_process_alive job_id=%s", job.id)
            return False
        report = self._read(job.report_path())
        if report is not None and report.get("job_id") == job.id:
            self._finish(job, state="done", result=report)   # 合法报告优先
            return True
        code = "FOUND_DEAD" if verdict["verdict"] == "dead" else "RECOVERY_VERIFIED_DEAD"
        self._finish(job, state="err", error={"code": code})
        return True

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
