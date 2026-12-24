"""P3 PTrade 部署任务管理（quickmode 单一来源；固定 Demo 输出根）。"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

import psutil

from quantstudio.core.artifact_manifest import (
    Liveness, StateTransitionError, check_transition, probe_liveness)
from quantstudio.core.job_contract import http_status
from quantstudio.core.lock_scope import (
    LockLevel, LockScope, LockScopeError, LockTimeoutError)
from quantstudio.core.path_policy import PathPolicyError, web_policy
from .qmt_common import REPO, read_json, atomic_json, sha256

logger = logging.getLogger(__name__)

PTRADE_EXPORT = REPO / "output" / "ptrade_export"
DEMO_ROOT = REPO / "Demo_account_Real_account"
TERMINAL = frozenset({"done", "err", "cancelled", "timeout"})
ACTIVE = frozenset({"running", "unconfirmed", "recovery_pending"})
#: P3-2 阶段分档：早期阶段（尚未进内核）可在退出确认后判为安全终止
EARLY_PHASES = frozenset({"started", "backup_started", "backup_done"})
#: P3-2 阶段分档：已进内核，取消/超时必须要求人工检查，不得静默释放
KERNEL_PHASES = frozenset({"kernel_started", "kernel_finished", "finalized"})
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class PTradeDeployError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class PTradeDeployManager:
    def __init__(self, data_root: Path | str, *,
                 spawn: Callable[[list[str], dict], subprocess.Popen] | None = None,
                 timeout: float = 600.0, confirm_window: float = 10.0,
                 production_readonly: bool = False,
                 lock_timeout: float = 10.0):
        self.data_root = Path(data_root)
        self.deploy_dir = self.data_root / "web_agent_ptrade_deploy"
        self.deploys_dir = self.deploy_dir / "deploys"
        self.spawn = spawn or self._default_spawn
        self.timeout = float(timeout)
        self.confirm_window = float(confirm_window)
        self.production_readonly = bool(production_readonly)
        self.lock_timeout = float(lock_timeout)
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._scopes_lock = threading.Lock()
        self._audit_lock = threading.Lock()
        self._lock_scopes: dict[str, LockScope] = {}
        self._jobs: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._threads: list[threading.Thread] = []
        if not self.production_readonly:
            self.deploy_dir.mkdir(parents=True, exist_ok=True)
        # P3-2：恢复索引必须先完成，才允许开放创建入口
        self._recover()

    # ---------- 作业级跨进程 L2 锁与统一仲裁 ----------
    def _lock_scope_for(self, job_id: str) -> LockScope:
        if self.production_readonly:
            raise PTradeDeployError("FORBIDDEN", "生产只读模式禁止创建作业锁", status=403)
        with self._scopes_lock:
            scope = self._lock_scopes.get(job_id)
            if scope is None:
                manifest_path = self._manifest_path(job_id)
                lock_root = manifest_path.parent / ".manifest_locks"
                lock_root.mkdir(parents=True, exist_ok=True)
                scope = LockScope(lock_root=lock_root, default_timeout=self.lock_timeout,
                                  l0_task_id=f"manifest:{manifest_path.name}")
                self._lock_scopes[job_id] = scope
            return scope

    def _job_lock_name(self, job_id: str) -> str:
        # 与 ManifestStore._lock_name() 完全同源，保证父子锁键一致
        return f"manifest:{self._manifest_path(job_id).resolve()}"

    def _job_lock(self, job_id: str, timeout: float | None = None):
        wait_s = self.lock_timeout if timeout is None else float(timeout)
        return self._lock_scope_for(job_id).hold(
            LockLevel.L2, self._job_lock_name(job_id), timeout=wait_s)

    @contextmanager
    def _acquire_job_lock_or_raise(self, job_id: str, timeout: float | None = None):
        try:
            with self._job_lock(job_id, timeout=timeout) as handle:
                yield handle
        except LockScopeError as exc:
            raise PTradeDeployError(
                exc.code, str(exc), status=http_status(exc.code), detail=exc.detail
            ) from exc

    def _arbitrate(self, job_id: str, *, attempt) -> tuple[str, dict]:
        """必须在已持有 _job_lock(job_id) 时调用，以磁盘 job.json 为唯一权威。

        判据顺序固定：① job_id 一致 → ② attempt 一致（含 legacy 兼容）→
        ③ 非终态 → ④ 无取消/超时意图及人工检查阻塞。
        """
        disk = read_json(self._job_path(job_id))
        if not isinstance(disk, dict) or not disk:
            return "reject_identity", {}
        if str(disk.get("job_id")) != str(job_id):
            return "reject_identity", disk
        have = disk.get("attempt")
        if have is not None:
            if str(have) != str(attempt):
                return "reject_attempt", disk
        else:
            # C3：兼容 legacy 无 attempt 磁盘记录（仅 attempt in (None, 0) 放行第 2 步，第 3/4 步仍拦截）
            if attempt not in (None, 0):
                return "reject_attempt", disk
        if disk.get("state") in TERMINAL:
            return "reject_terminal", disk
        if disk.get("intent") in ("cancel", "timeout") or disk.get("manual_check") == "required":
            return "reject_intent", disk
        return "commit", disk

    def _job_dir(self, job_id: str) -> Path:
        if not _JOB_ID_RE.fullmatch(str(job_id)):
            raise PTradeDeployError("NOT_FOUND", "任务不存在", status=404)
        return self.deploys_dir / job_id

    def _job_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    def _manifest_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "manifest.json"

    def _manifest(self, job_id: str) -> Optional[dict]:
        return read_json(self._manifest_path(job_id))

    def _persist(self, job: dict, *, _locked: bool = False) -> None:
        if self.production_readonly:
            return
        path = self._job_path(job["job_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        if _locked:
            with self._persist_lock:
                atomic_json(path, job)
            return
        with self._job_lock(job["job_id"]):
            with self._persist_lock:
                atomic_json(path, job)

    def _iter_persisted(self) -> list[dict]:
        if not self.deploys_dir.is_dir():
            return []
        out = []
        for d in sorted(self.deploys_dir.iterdir()):
            if d.is_dir():
                job = read_json(d / "job.json")
                if isinstance(job, dict) and _JOB_ID_RE.fullmatch(str(job.get("job_id", ""))):
                    out.append(job)
        return out

    def list_products(self) -> list[dict]:
        from quantstudio.ptrade_deploy.quickmode import discover_strategies
        out = []
        for item in discover_strategies(str(PTRADE_EXPORT)):
            p = Path(item["product_path"])
            try:
                digest = sha256(p)
            except OSError:
                continue
            out.append({"name": item["name"], "strategy_id": item["strategy_id"],
                        "path": str(p), "sha256": digest, "mtime": item["mtime"],
                        "gen_sidecar": Path(str(p) + ".gen.json").is_file()})
        # P3-5：列表与创建同源判定——可选性与原因必须与实际能否建单一致
        from quantstudio.ptrade_deploy.preflight import check_import_freshness
        for row in out:
            reason = None
            if not row.get("gen_sidecar"):
                reason = "LEGACY_ACK_REQUIRED"
            else:
                try:
                    if check_import_freshness(Path(str(row["path"]))):
                        reason = "IMPORT_STALE"
                except Exception:  # noqa: BLE001 — 判定失败按不可判定处理，不放行也不臆断
                    reason = "IMPORT_STALE"
            row["eligible"] = reason is None
            row["reason_code"] = reason
        return out

    def create(self, *, product_path: str, profile: str = "daily_eod_1450",
               keep_versions: int | None = None, verified=None) -> dict:
        from quantstudio.ptrade_deploy.config import PROFILES
        from quantstudio.ptrade_deploy.deliver import safe_dir_name
        if self.production_readonly:
            raise PTradeDeployError("FORBIDDEN", "生产只读模式禁止创建 PTrade 部署任务", status=403)
        from quantstudio.ptrade_deploy import managed_consumer as managed
        policy = (verified.policy() if verified else
                  web_policy(source_roots=(PTRADE_EXPORT,), output_roots=(DEMO_ROOT,)))
        output_root = verified.root / "delivery" if verified else DEMO_ROOT
        try:
            if verified:
                verified.recheck()
                if (str(verified.source), verified.task["profile"], verified.task["keep_versions"]) != (
                        product_path, profile, keep_versions):
                    raise ValueError
            else:
                managed.guard_history(product_path, policy)
        except Exception:
            raise PTradeDeployError(managed.INVALID, "登记来源异常", status=http_status(managed.INVALID))
        try:
            product = policy.ensure_source(product_path, suffix=".py")
        except PathPolicyError as exc:
            # R-5（老师第 36 轮裁定）：状态码一律取 ERROR_MAP 权威值，
            # 不再硬编码 `403 if code.startswith("PATH_")`。
            # 修正两处偏差：PATH_SUFFIX 应 422、PATH_NOT_FOUND 应 404（原均答 403）。
            # 未知码经 http_status 回退到 KERNEL_ERROR=500，响应体保留原始错误码。
            raise PTradeDeployError(exc.code, str(exc),
                                    status=http_status(exc.code),
                                    detail=exc.detail)
        if profile not in PROFILES:
            raise PTradeDeployError("VALIDATION", "profile 非法", status=422)
        if keep_versions is not None and keep_versions not in (5, 10):
            raise PTradeDeployError("VALIDATION", "keep_versions 仅允许 null/10/5", status=422)
        if not Path(str(product) + ".gen.json").is_file():
            raise PTradeDeployError("LEGACY_ACK_REQUIRED",
                                    "无 GEN sidecar 的 PTrade 产物默认拒绝", status=422)
        # P3-5：建单准入必须查新鲜度（原先只在核内 P0 查，建单时完全不查）
        from quantstudio.ptrade_deploy.preflight import check_import_freshness
        try:
            stale = check_import_freshness(product)
        except Exception:  # noqa: BLE001 — 判定不可得按陈旧处理（fail-closed）
            stale = ["新鲜度判定不可用"]
        if stale:
            raise PTradeDeployError("IMPORT_STALE", "产物不新鲜：" + "；".join(stale),
                                    status=409, detail={"reasons": list(stale)})
        name = product.parent.name if product.parent != PTRADE_EXPORT else product.stem.replace("_ptrade", "")
        digest = sha256(product)
        # P3-3：目标目录必须与内核使用**同一套**规范化规则（safe_dir_name），
        # 否则子进程备份/复核会指向一个内核从未写过的目录。
        name_safe = safe_dir_name(name, fallback="strategy")
        if verified:
            name = name_safe = verified.task["approved_target"]
            if safe_dir_name(name, fallback="strategy") != name:
                raise PTradeDeployError(managed.INVALID, "目标非法", status=http_status(managed.INVALID))
        target_dir = output_root / name_safe
        try:
            target_key = str(target_dir.resolve())
        except OSError:
            target_key = str(target_dir)

        with self._lock:
            for job in list(self._jobs.values()) + self._iter_persisted():
                if job.get("state") not in ACTIVE:
                    continue
                # 两条独立拒绝条件（缺一不可，保留既有 SHA 行为）
                if job.get("target_key") == target_key:
                    raise PTradeDeployError("CONFLICT", "目标目录存在未终态部署任务", status=409)
                if job.get("params", {}).get("source_sha256") == digest:
                    raise PTradeDeployError("CONFLICT", "相同产物存在未终态部署任务", status=409)
            if verified:
                verified.recheck()
            job_id = uuid.uuid4().hex[:16]
            job_dir = self._job_dir(job_id)
            job_dir.mkdir(parents=True, exist_ok=False)
            manifest = self._manifest_path(job_id)
            cmd = [sys.executable, "-m", "quantstudio.web.jobs.ptrade_deploy_child",
                   "--job-id", job_id, "--product", str(product), "--name", name,
                   "--profile", profile, "--job-dir", str(job_dir),
                   "--manifest", str(manifest)]
            if verified:
                cmd += ["--managed-task", verified.task["task_id"], "--snapshot-sha",
                        os.environ["QS_W2_SNAPSHOT_SHA256"]]
            if keep_versions is not None:
                cmd += ["--keep-versions", str(keep_versions)]
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

            # ---- Q7：**先预留再 spawn**（同一 self._lock + L2 锁内落盘）----
            job = {"job_id": job_id, "kind": "ptrade_deploy", "state": "running",
                   "intent": "none", "attempt": 0, "manual_check": "none",
                   "target": {"dir": str(target_dir), "name_safe": name_safe,
                              "output_root": str(output_root)},
                   "target_key": target_key,
                   "source": {"path": str(product), "sha256": digest},
                   "params": {"product_path": str(product), "name": name,
                              "name_safe": name_safe,
                              "source_sha256": digest, "profile": profile,
                              "keep_versions": keep_versions, "output_root": str(output_root)},
                   "pid": None, "create_time": None,
                   "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "finished_at": None, "exit_code": None, "error": None}
            with self._acquire_job_lock_or_raise(job_id):
                if verified:
                    verified.recheck()
                    job["params"].update(managed_task=verified.task["task_id"],
                                         snapshot_sha=os.environ["QS_W2_SNAPSHOT_SHA256"])
                self._jobs[job_id] = job
                self._persist(job, _locked=True)

        try:
            proc = self.spawn(cmd, env)
        except Exception:
            try:
                with self._job_lock(job_id):
                    disk = read_json(self._job_path(job_id))
                    base = dict(disk) if isinstance(disk, dict) and disk else dict(job)
                    base.update({"state": "err", "error": "SPAWN_FAILED",
                                 "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
                    self._persist(base, _locked=True)
            except LockScopeError as exc:
                logger.warning("create spawn-failed cleanup lock error for %s: %s", job_id, exc)
            self._jobs.pop(job_id, None)
            raise

        try:
            create_time = psutil.Process(proc.pid).create_time()
        except psutil.Error:
            create_time = 0.0

        # 回锁重读磁盘：只补登同次尝试的 pid/create_time，绝不覆写并发落盘的 intent/state
        with self._acquire_job_lock_or_raise(job_id):
            disk = read_json(self._job_path(job_id))
            if not isinstance(disk, dict) or not disk:
                raise PTradeDeployError("CONFLICT", "建单回锁时作业记录缺失", status=409)
            merged = dict(disk)
            merged["pid"] = proc.pid
            merged["create_time"] = create_time
            self._persist(merged, _locked=True)
            self._jobs[job_id] = merged
            self._procs[job_id] = proc
        t = threading.Thread(target=self._monitor, args=(dict(merged), proc), daemon=True)
        self._threads.append(t)
        t.start()
        return dict(merged)

    def _monitor(self, job: dict, proc: subprocess.Popen) -> None:
        job_id = str(job["job_id"])
        deadline = time.monotonic() + self.timeout
        while True:
            rc = proc.poll()
            if rc is not None:
                self._finish(job, rc)
                return
            if time.monotonic() >= deadline:
                # 阶段 ①：锁内查磁盘是否已终态或已 cancel；否则先落 intent="timeout" 再锁外发信号
                try:
                    with self._job_lock(job_id):
                        disk = read_json(self._job_path(job_id))
                        if not isinstance(disk, dict) or not disk:
                            return
                        if disk.get("state") in TERMINAL or disk.get("intent") == "cancel":
                            self._jobs[job_id] = dict(disk)
                            return
                        staged = dict(disk)
                        staged["intent"] = "timeout"
                        staged.setdefault("timeout_requested_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
                        self._persist(staged, _locked=True)
                        self._jobs[job_id] = staged
                except LockTimeoutError as exc:
                    logger.warning("monitor timeout stage1 lock timeout for %s: %s", job_id, exc)
                    return

                # 阶段 ②：锁外 terminate -> wait -> kill -> wait（绝不持锁阻塞等待子进程）
                exit_code = None
                try:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    exit_code = proc.wait(timeout=self.confirm_window)
                except subprocess.TimeoutExpired:
                    kill = getattr(proc, "kill", None)
                    if callable(kill):
                        try:
                            kill()
                        except OSError:
                            pass
                        try:
                            exit_code = proc.wait(timeout=self.confirm_window)
                        except subprocess.TimeoutExpired:
                            exit_code = None

                # 阶段 ③：回锁重读磁盘权威；已入终态让位，否则执行 _phase_guard 并落盘
                try:
                    with self._job_lock(job_id):
                        if exit_code is not None:
                            self._procs.pop(job_id, None)
                        disk = read_json(self._job_path(job_id))
                        if not isinstance(disk, dict) or not disk:
                            logger.warning("monitor timeout stage3 missing job.json for %s", job_id)
                            return
                        if disk.get("state") in TERMINAL:
                            self._jobs[job_id] = dict(disk)
                            return
                        out = dict(disk)
                        if out.get("intent") != "cancel":
                            out["intent"] = "timeout"
                        self._phase_guard(out, default_reason="TIMEOUT",
                                          exit_code=exit_code,
                                          exit_confirmed=exit_code is not None)
                        out["manual_check_path"] = self._manual_path(out)
                        self._persist(out, _locked=True)
                        self._jobs[job_id] = out
                except LockTimeoutError as exc:
                    logger.warning("monitor timeout stage3 lock timeout for %s: %s", job_id, exc)
                return
            time.sleep(0.3)

    def _manual_path(self, job: dict) -> str:
        return str(self._job_dir(job["job_id"]) / "backup")

    def _read_phase(self, job_id: str) -> Optional[str]:
        """读取阶段文件；缺失/损坏/身份不符一律返回 None（按未知处理）。"""
        try:
            doc = read_json(self._job_dir(job_id) / "phase.json")
        except (OSError, ValueError):
            return None
        if not isinstance(doc, dict):
            return None
        if str(doc.get("job_id") or job_id) != str(job_id):
            return None
        phase = doc.get("phase")
        return str(phase) if phase else None

    def _phase_guard(self, job: dict, *, default_reason: str,
                     exit_code: object = "__keep__",
                     exit_confirmed: Optional[bool] = None) -> None:
        """P3-2 阶段分档：早期 + 退出确认 ⇒ 安全终止；否则一律要求人工检查。

        阶段未知**不得**当作安全终止（fail-closed）。
        """
        phase = self._read_phase(job["job_id"])
        if phase is not None:
            job["phase"] = phase
        else:
            job["phase"] = "unknown"
        if exit_confirmed is not None:
            job["exit_confirmed"] = bool(exit_confirmed)
        if exit_code != "__keep__":
            job["exit_code"] = exit_code
        if phase in EARLY_PHASES and job.get("exit_confirmed"):
            job["state"] = "cancelled"
            job["manual_check"] = "none"
            job["error"] = None
        else:
            job["state"] = "unconfirmed"
            job["manual_check"] = "required"
            job["error"] = job.get("error") or default_reason

    def _finish(self, job: dict, rc: int) -> None:
        job_id = str(job["job_id"])
        attempt = job.get("attempt", 0)
        try:
            with self._job_lock(job_id):
                decision, disk = self._arbitrate(job_id, attempt=attempt)
                if decision != "commit":
                    # 迟到/被取消/尝试不匹配：绝不改写 job.json，只记审计事件
                    self._record_late_completion(disk or job, rc, None, rejected_by=decision)
                    if isinstance(disk, dict) and disk:
                        self._jobs[job_id] = dict(disk)
                    self._procs.pop(job_id, None)
                    return

                manifest = self._manifest(job_id) or {}
                ok = rc == 0 and manifest.get("state") == "done"
                if ok:
                    for art in manifest.get("artifacts", []):
                        p = Path(str(art.get("path")))
                        if not p.is_absolute():
                            p = self._job_dir(job_id) / p
                        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != art.get("sha256"):
                            ok = False
                            break
                err = manifest.get("error")
                if isinstance(err, dict) and err.get("code") == "ARTIFACT_INTEGRITY_FAILED":
                    ok = False

                if (disk.get("params", {}).get("managed_task") and not ok and
                        (manifest.get("params", {}).get("deployment") == "unconfirmed"
                         or not manifest or manifest.get("state") == "running"
                         or manifest.get("stages", {}).get("P6_deliver", {}).get("status") == "PASS")):
                    disk.update(state="unconfirmed", manual_check="required", exit_code=rc,
                                error="ARTIFACT_INTEGRITY_FAILED", manual_check_path=self._manual_path(disk))
                    self._persist(disk, _locked=True)
                    self._jobs[job_id] = dict(disk)
                    self._procs.pop(job_id, None)
                    return
                prev_state = disk.get("state")
                new_state = "done" if ok else "err"
                try:
                    check_transition(prev_state, new_state, writer="auto")
                except StateTransitionError:
                    if prev_state in ("cancelled", "timeout"):
                        self._record_late_completion(disk, rc, err, rejected_by="reject_terminal")
                    self._procs.pop(job_id, None)
                    return
                merged = dict(disk)
                merged["exit_code"] = rc
                merged["state"] = new_state
                merged["manual_check"] = "none"
                merged["error"] = None if ok else (err or "DEPLOY_FAILED")
                merged["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                self._persist(merged, _locked=True)
                self._jobs[job_id] = merged
                self._procs.pop(job_id, None)
        except LockTimeoutError as exc:
            logger.warning("_finish lock timeout for %s: %s", job_id, exc)
            self._record_late_completion(job, rc, None, rejected_by="lock_timeout")

    def _alive(self, job: dict) -> bool:
        """R-2 修复（v2.4 §3.7）：改用统一三态判定。

        注意：调用方若把「非 ALIVE」当作「已退出」会越过人工检查——
        须改用 _liveness() 并区分 EXITED / UNCONFIRMED（老师第 19/23 轮）。
        """
        return self._liveness(job) is Liveness.ALIVE

    def _liveness(self, job: dict):
        return probe_liveness(job, self._procs.get(job.get("job_id")))

    def _exit_confirmed(self, job: dict) -> bool:
        """解除/恢复闸门专用：**只有确认退出**才返回 True。

        UNCONFIRMED（身份未知）必须不放行，否则「没有记录就认定已退出」。
        """
        return self._liveness(job) is Liveness.EXITED

    def _record_late_completion(self, job: dict, rc, err, *,
                                rejected_by: str | None = None) -> None:
        """迟到完成审计事件（v2.4 §3.11）：不写 job.json，独立 jsonl，按尝试去重。"""
        try:
            path = self._job_dir(job["job_id"]) / "late_completion.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            key = f'{job.get("job_id")}:{job.get("attempt", 0)}'
            with self._audit_lock:
                if path.is_file():
                    for line in path.read_text(encoding="utf-8").splitlines():
                        try:
                            rec = json.loads(line)
                        except ValueError:
                            continue
                        if f'{rec.get("job_id")}:{rec.get("attempt", 0)}' == key:
                            return
                rec = {
                    "job_id": job.get("job_id"),
                    "attempt": job.get("attempt", 0),
                    "observed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "exit_code": rc,
                    "error": err if isinstance(err, str) else None,
                    "note": "作业已取消/超时后子进程自然完成；状态保持原终态，产物不进入成功路径",
                }
                if rejected_by is not None:
                    rec["rejected_by"] = rejected_by
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _recover(self) -> None:
        """P3-2 启动恢复索引：必须先完成本步骤，才视为可以开放创建入口。"""
        if self.production_readonly:
            return
        for job in self._iter_persisted():
            jid = str(job.get("job_id"))
            if not jid:
                continue
            self._jobs[jid] = job
            if job.get("state") in ("done", "err"):
                job.setdefault("manual_check", "none")
                continue
            if job.get("state") in ("cancelled", "timeout"):
                # 已落终态的取消/超时仍需复核阶段：阶段未知或已进内核不得静默释放
                phase = self._read_phase(jid)
                if job.get("intent") in ("cancel", "timeout") and (
                        phase is None or phase in KERNEL_PHASES):
                    try:
                        with self._job_lock(jid):
                            disk = read_json(self._job_path(jid))
                            target = dict(disk) if isinstance(disk, dict) and disk else dict(job)
                            self._phase_guard(
                                target,
                                default_reason=str(target.get("error") or "CANCELLED_UNCONFIRMED"),
                                exit_confirmed=self._exit_confirmed(target))
                            self._persist(target, _locked=True)
                            self._jobs[jid] = target
                    except LockTimeoutError as exc:
                        logger.warning("_recover terminal-recheck lock timeout for %s, skipping: %s", jid, exc)
                else:
                    job.setdefault("manual_check", "none")
                continue
            try:
                with self._job_lock(jid):
                    disk = read_json(self._job_path(jid))
                    target = dict(disk) if isinstance(disk, dict) and disk else dict(job)
                    self._reconcile(target, _locked=True)
                    self._jobs[jid] = target
            except LockTimeoutError as exc:
                logger.warning("_recover reconcile lock timeout for %s, skipping: %s", jid, exc)

    def _reconcile(self, job: dict, *, _locked: bool = False) -> None:
        jid = str(job["job_id"])
        manifest = self._manifest(jid) or {}
        intent = job.get("intent") or "none"
        phase = self._read_phase(jid)
        alive = self._alive(job)
        mstate = manifest.get("state")
        merr = manifest.get("error")
        mcode = merr.get("code") if isinstance(merr, dict) else merr

        if mcode == "ARTIFACT_INTEGRITY_FAILED":
            job["state"] = "err"
            job["error"] = merr
            job["manual_check"] = "required"
            self._persist(job, _locked=_locked)
            return

        if intent in ("cancel", "timeout"):
            # 老师第 38 轮：本调用点原用 `not alive` 推定退出——
            # `_alive()` 返回 bool，把「无法确认」压成「已退出」，
            # 与 probe_liveness() 的 UNCONFIRMED 语义脱节（单测覆盖不到此处）。
            # 改为三态判定：只有判明确 EXITED 才算 exit_confirmed。
            confirmed = self._exit_confirmed(job)
            self._phase_guard(
                job,
                default_reason="CANCELLED_UNCONFIRMED" if intent == "cancel" else "TIMEOUT",
                exit_confirmed=confirmed)
            job.setdefault("manual_check_path", self._manual_path(job))
            self._persist(job, _locked=_locked)
            return

        if alive:
            if job.get("state") == "unconfirmed":
                job["manual_check"] = "required"
            else:
                job["state"] = "running"
                job.setdefault("manual_check", "none")
            self._persist(job, _locked=_locked)
            return

        if phase in KERNEL_PHASES:
            job["state"] = "unconfirmed"
            job["manual_check"] = "required"
            job["error"] = job.get("error") or "PROCESS_LOST"
            job.setdefault("manual_check_path", self._manual_path(job))
            self._persist(job, _locked=_locked)
            return

        if mstate == "done":
            job["state"] = "done"
            job["error"] = None
            job.setdefault("manual_check", "none")
        elif mstate in TERMINAL:
            job["state"] = str(mstate)
            job["error"] = merr
            job.setdefault("manual_check", "none")
        else:
            job["state"] = "recovery_pending"
            job["manual_check"] = "required"
        if phase is not None:
            job["phase"] = phase
        self._persist(job, _locked=_locked)

    def status(self, job_id: str) -> dict:
        raw_job = self._jobs.get(job_id) or read_json(self._job_path(job_id))
        if raw_job is None:
            manifest = self._manifest(job_id)
            if manifest is None:
                raise PTradeDeployError("NOT_FOUND", "任务不存在", status=404)
            job = {"job_id": job_id, "kind": "ptrade_deploy",
                   "state": "recovery_pending", "intent": "unknown",
                   "manual_check": "required",
                   "params": {}, "error": manifest.get("error"),
                   "manual_check_path": manifest.get("manual_check_path")}
        else:
            # R1：绝不原地污染内存 self._jobs[job_id] 引用
            job = dict(raw_job)
        manifest = self._manifest(job_id) or {}
        if job.get("state") == "running":
            if self._alive(job):
                pass
            elif manifest.get("state") in TERMINAL:
                job["state"] = manifest["state"]
                job["error"] = manifest.get("error") or job.get("error")
            else:
                job["state"] = "recovery_pending"
                job["error"] = job.get("error") or "PROCESS_LOST"
        job.setdefault("intent", "none")
        job.setdefault("manual_check", "none")
        view = {**job, "manifest": manifest, "artifacts": manifest.get("artifacts", []),
                "stages": manifest.get("stages", {}), "backup": manifest.get("backup"),
                "archive": manifest.get("archive"),
                # P3-6：展示契约要求顶层可得，不得只在 manifest 内层
                "source": manifest.get("source") or job.get("source"),
                "report": manifest.get("report") or job.get("report"),
                "target": job.get("target"),
                "target_key": job.get("target_key"),
                "manual_check_path": manifest.get("manual_check_path") or job.get("manual_check_path")}
        # 丙项：供解除入口回传「修改前 job.json 原始字节」的哈希（只读，无副作用）
        try:
            _jp = self._job_path(job_id)
            if _jp.is_file():
                import hashlib as _hl
                view["snapshot_sha256"] = _hl.sha256(_jp.read_bytes()).hexdigest()
        except OSError:
            pass
        return self._with_integrity_view(view, manifest)

    def _with_integrity_view(self, view: dict, manifest: dict) -> dict:
        """P3-1 读侧完整性视图：**只读**，不改写任何控制文件。

        完整性失败是可从文件事实判定的确定性否定，因此允许在 GET 响应上浮；
        其它错误（如 DEPLOY_FAILED）受进程状态与意图约束，不在此处改判。
        """
        err = manifest.get("error")
        if isinstance(err, dict) and err.get("code") == "ARTIFACT_INTEGRITY_FAILED":
            view["state"] = "err"
            view["error"] = err
            return view
        if str(manifest.get("state")) != "done":
            return view
        problems = []
        # 必需集计数规则**仅对声明了契约的清单生效**。
        # 旧作业无 required_artifacts 字段 ⇒ 不臆断缺失（否则会把既有 1 件登记
        # 的历史作业全判为失败，属行为回退）；旧作业仍受下方 SHA/存在性复核约束。
        req = manifest.get("required_artifacts")
        if isinstance(req, dict) and req.get("keys"):
            keys = list(req["keys"])
            need = len(keys) + (1 if req.get("gen", True) else 0)
            registered = [a for a in (manifest.get("artifacts") or []) if isinstance(a, dict)]
            if len(registered) < need:
                problems.append(f"必需产物登记不足：需 {need} 件，实际 {len(registered)} 件")
        for item in manifest.get("artifacts") or []:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            expect = item.get("sha256")
            if not path or not expect:
                continue
            fp = Path(str(path))
            if not fp.is_file():
                problems.append(f"已登记产物已不存在: {item.get('name') or path}")
                continue
            try:
                if sha256(fp) != expect:
                    problems.append(f"已登记产物内容已变化: {item.get('name') or path}")
            except OSError as exc:
                problems.append(f"已登记产物无法读取: {item.get('name') or path}（{exc}）")
        if problems:
            view["state"] = "err"
            view["error"] = {"code": "ARTIFACT_INTEGRITY_FAILED",
                             "message": "；".join(problems)}
        return view

    def resolve(self, job_id: str, *, disposition: str, by: str, basis: str,
                before_snapshot_sha256: str, confirm: bool) -> dict:
        """人工检查解除（丙项）。唯一写入者；CLI/PyQt 经 HTTP 调用本方法。

        领域判据全部在 `quantstudio.ptrade_deploy.manual_resolve`，
        本方法只做：路径围栏 → 退出确认 → 调内核 → 回填内存 → 返回视图。
        """
        from quantstudio.ptrade_deploy import manual_resolve as mr

        if self.production_readonly:
            raise PTradeDeployError("FORBIDDEN", "生产只读模式禁止解除人工检查", status=403)
        if not _JOB_ID_RE.match(job_id or ""):
            raise PTradeDeployError("VALIDATION", "job_id 非法", status=422)

        job_dir = self._job_dir(job_id)
        try:
            root = self.deploy_dir.resolve()
            if not job_dir.resolve().is_relative_to(root):
                raise PTradeDeployError("NOT_FOUND", "作业不存在", status=404)
        except (OSError, ValueError):
            raise PTradeDeployError("NOT_FOUND", "作业不存在", status=404)
        if not job_dir.is_dir():
            raise PTradeDeployError("NOT_FOUND", "作业不存在", status=404)

        with self._lock:
            with self._acquire_job_lock_or_raise(job_id):
                job = read_json(self._job_path(job_id)) or self._jobs.get(job_id) or {}
                if job:
                    self._jobs[job_id] = job
                exit_confirmed = self._exit_confirmed(job) if job else False
                # ↑ 老师第 19/23 轮：job 为 None（记录缺失）= 身份未确认，
                #   原写 `else True` 等于「没有记录就认定已退出」，会越过人工检查。
                try:
                    mr.resolve(
                        job_dir, job_id=job_id, disposition=disposition, by=by,
                        basis=basis, before_snapshot_sha256=before_snapshot_sha256,
                        confirm=confirm, exit_confirmed=exit_confirmed)
                except mr.ResolveError as exc:
                    raise PTradeDeployError(exc.code, exc.message,
                                            status=exc.status, detail=exc.detail)
                # 内核已原子落盘；回填内存副本并清进程句柄
                fresh = read_json(self._job_path(job_id)) or {}
                self._jobs[job_id] = fresh
                self._procs.pop(job_id, None)
        return self.status(job_id)

    def cancel(self, job_id: str) -> dict:
        # C2/C4：取锁前校验只读、格式/越界与目录文件存在性（绝不为不存在 job_id 建目录）
        if self.production_readonly:
            raise PTradeDeployError("FORBIDDEN", "生产只读模式禁止取消 PTrade 部署", status=403)
        job_dir = self._job_dir(job_id)
        try:
            root = self.deploy_dir.resolve()
            if not job_dir.resolve().is_relative_to(root):
                raise PTradeDeployError("NOT_FOUND", "任务不存在", status=404)
        except (OSError, ValueError):
            raise PTradeDeployError("NOT_FOUND", "任务不存在", status=404)
        job_path = self._job_path(job_id)
        manifest_path = self._manifest_path(job_id)
        if not job_dir.is_dir() or (not job_path.is_file() and not manifest_path.is_file()):
            raise PTradeDeployError("NOT_FOUND", "任务不存在", status=404)

        # 阶段 ①：持 L2 锁以磁盘权威判终态、校验真实进程句柄并立即落取消意图
        with self._acquire_job_lock_or_raise(job_id):
            disk = read_json(job_path)
            if isinstance(disk, dict) and disk.get("state") in TERMINAL:
                raise PTradeDeployError("CONFLICT", "任务已终态", status=409)
            if not isinstance(disk, dict) or not disk:
                # C2：仅 manifest.json 存在的孤儿记录（无权威 job.json），统一 fail-closed 抛 409
                raise PTradeDeployError("NOT_FOUND", "任务进程不可达", status=409)
            proc = self._procs.get(job_id)
            if proc is None:
                raise PTradeDeployError("NOT_FOUND", "任务进程不可达", status=409)
            merged = dict(disk)
            merged.setdefault("job_id", job_id)
            merged["intent"] = "cancel"
            merged.setdefault("cancel_requested_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
            self._persist(merged, _locked=True)
            self._jobs[job_id] = merged

        # 阶段 ②：锁外 terminate -> wait -> kill -> wait（绝不持 L2 锁阻塞等待子进程）
        exit_code = None
        try:
            try:
                proc.terminate()
            except OSError:
                pass
            exit_code = proc.wait(timeout=self.confirm_window)
        except subprocess.TimeoutExpired:
            # terminate 无效必须升级 kill；不得据此声称已终止
            kill = getattr(proc, "kill", None)
            if callable(kill):
                try:
                    kill()
                except OSError:
                    pass
                try:
                    exit_code = proc.wait(timeout=self.confirm_window)
                except subprocess.TimeoutExpired:
                    exit_code = None

        # 阶段 ③：回锁重读磁盘权威；不凭内存重建缺失记录，保留 P3-2 阶段分档
        with self._acquire_job_lock_or_raise(job_id):
            if exit_code is not None:
                # C6 细则 ②：仅确认退出时弹出；exit_code is None 时保留 _procs 句柄供后续探测
                self._procs.pop(job_id, None)
            disk = read_json(job_path)
            if not isinstance(disk, dict) or not disk:
                raise PTradeDeployError("CONFLICT", "取消回锁时作业记录缺失，拒绝重建", status=409)
            if disk.get("state") in TERMINAL:
                self._jobs[job_id] = dict(disk)
                return dict(disk)
            out = dict(disk)
            out["intent"] = "cancel"
            out.setdefault("cancel_requested_at", merged["cancel_requested_at"])
            self._phase_guard(out, default_reason="CANCELLED_UNCONFIRMED",
                              exit_code=exit_code,
                              exit_confirmed=exit_code is not None)
            out["manual_check_path"] = self._manual_path(out)
            self._persist(out, _locked=True)
            self._jobs[job_id] = out
            return dict(out)

    def shutdown(self) -> None:
        for t in list(self._threads):
            t.join(timeout=3)
        self._threads.clear()
        self._procs.clear()
        with self._scopes_lock:
            self._lock_scopes.clear()

    def _default_spawn(self, cmd: list[str], env: dict) -> subprocess.Popen:
        return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
