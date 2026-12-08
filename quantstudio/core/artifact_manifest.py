"""P0 统一 manifest 存储：原子写 / 锁内追加 / key 去重 / 内容指纹 / 完成前复核。

兼容：
- 新 job manifest 使用本模块的 canonical JSON（排序键、紧凑分隔、UTF-8、结尾换行）；
- delivery manifest v1 的字段不改写；本模块可原样读写未知字段，仅在调用方要求时生成新 schema。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Optional

import psutil

from .lock_scope import LockLevel, LockScope, LockScopeError

TIME_KEYS = frozenset({
    "generated_at", "created_at", "finished_at", "started_at", "updated_at",
    "deployed_at", "acquired_at", "duration_sec", "elapsed_sec", "gen_ts",
    "run_id", "trace_id",
})
JOB_STATES = frozenset({"running", "done", "err", "cancelled", "timeout",
                        "unconfirmed", "recovery_pending"})
REPORT_STATES = frozenset({"PASS", "PARTIAL", "BLOCKED", "FAILED"})
MANIFEST_VERSION = 1


class ManifestError(RuntimeError):
    def __init__(self, code: str, message: str, *, path=None, detail=None):
        super().__init__(message)
        self.code = code
        self.path = path
        self.detail = detail or {}


def canonical_dumps(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")) + "\n"


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_json(path: Path | str, doc: dict, *, fsync: bool = True) -> Path:
    """同目录临时文件 + fsync + os.replace；失败不破坏旧文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = canonical_dumps(doc)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(data)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        os.replace(tmp, path)
        if fsync:
            _fsync_dir(path.parent)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


def read_json(path: Path | str) -> Optional[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def _strip_time(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_time(v) for k, v in value.items() if k not in TIME_KEYS}
    if isinstance(value, list):
        return [_strip_time(v) for v in value]
    return value


def content_fingerprint(doc: dict) -> str:
    """剔除时间/派生字段后的稳定 SHA-256（同内容导出不因时间漂移，DB-2026-0008）。"""
    clean = _strip_time(doc)
    return hashlib.sha256(canonical_dumps(clean).encode("utf-8")).hexdigest()


def _within(path: Path, roots: Iterable[Path]) -> bool:
    p = path.resolve()
    for root in roots:
        r = Path(root).resolve()
        if p == r or r in p.parents:
            return True
    return False


def verify_artifacts(doc: dict, base: Path, *,
                     roots: Iterable[Path] = ()) -> list[str]:
    """逐 artifact 校验存在性/SHA/containment；返回错误列表（空=通过）。"""
    errors: list[str] = []
    root_list = tuple(Path(r) for r in roots) or (Path(base),)
    for idx, art in enumerate(doc.get("artifacts") or []):
        if not isinstance(art, dict):
            errors.append(f"artifacts[{idx}] 不是对象")
            continue
        raw = art.get("path") or art.get("name")
        if not raw:
            errors.append(f"artifacts[{idx}] 缺 path/name")
            continue
        p = Path(str(raw))
        if not p.is_absolute():
            p = Path(base) / p
        p = p.resolve()
        if not _within(p, root_list):
            errors.append(f"artifacts[{idx}] 越界：{p}")
            continue
        if not p.is_file():
            errors.append(f"artifacts[{idx}] 不存在：{p}")
            continue
        sha = art.get("sha256")
        if not sha:
            errors.append(f"artifacts[{idx}] 缺 sha256")
            continue
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        if actual != sha:
            errors.append(f"artifacts[{idx}] SHA 不一致：{p}")
    return errors


def validate_job_doc(doc: dict) -> list[str]:
    errors: list[str] = []
    for key in ("manifest_version", "job_id", "kind", "state"):
        if key not in doc:
            errors.append(f"缺字段 {key}")
    if doc.get("state") not in JOB_STATES:
        errors.append(f"state 非法：{doc.get('state')!r}")
    if doc.get("report_status") is not None and doc.get("report_status") not in REPORT_STATES:
        errors.append(f"report_status 非法：{doc.get('report_status')!r}")
    if doc.get("state") == "done" and doc.get("report_status") in ("BLOCKED", "FAILED"):
        errors.append("job done 不得携带报告状态 BLOCKED/FAILED")
    if doc.get("state") in ("err", "unconfirmed", "recovery_pending") and not doc.get("error"):
        errors.append(f"{doc.get('state')} 必须有 error")
    return errors


def make_job_manifest(*, job_id: str, kind: str, state: str = "running",
                      report_status: str | None = None, params: dict | None = None,
                      source: dict | None = None, target: dict | None = None,
                      backup: dict | None = None, archive: dict | None = None,
                      artifacts: list[dict] | None = None, report: dict | None = None,
                      error: dict | None = None, created_at: str | None = None,
                      finished_at: str | None = None) -> dict:
    return {
        "manifest_version": MANIFEST_VERSION,
        "job_id": job_id,
        "kind": kind,
        "state": state,
        "report_status": report_status,
        "params": params or {},
        "source": source or {},
        "target": target or {},
        "backup": backup,
        "archive": archive,
        "artifacts": artifacts or [],
        "report": report,
        "error": error,
        "created_at": created_at,
        "finished_at": finished_at,
    }


#: 不可逆终态：一旦落盘，自动完成路径不得再改写（R-2/R-3 v2.4 §3.2）。
#: 老师第 25 轮追加：**timeout 也属终态**（用户看到 timeout 即最终结果），
#: 自动完成须拒绝 timeout -> done；P3 启动复核的 timeout -> unconfirmed 是显式例外。
TERMINAL_STATES = frozenset({"done", "err", "cancelled", "timeout"})

#: 允许把「已终态」迁移到「未确认」的显式授权通道（P3 启动安全复核）。
#: 只对 cancelled/timeout 开放；done/err 不在此列（老师第 22 轮：cancelled→任何 一律拒绝会挡死既有安全路径）。
REVIEW_CHANNELS = frozenset({"p3_startup_review"})

#: 允许把「未确认」推进到 err 的显式授权通道（丙项人工处置）。
MANUAL_CHANNELS = frozenset({"manual_resolve"})


class StateTransitionError(ManifestError):
    """状态迁移被守卫拒绝（终态不可逆）。"""


def check_transition(prev: str | None, new: str, *, writer: str = "auto") -> None:
    """校验 prev -> new 是否合法；非法抛 StateTransitionError。

    writer 取值：
      auto            自动完成路径（子进程回调）——只能 running -> done/err
      p3_startup_review  P3 启动安全复核——允许 cancelled/timeout -> unconfirmed
      manual_resolve     丙项人工处置——允许 unconfirmed/recovery_pending -> err
      recovery           恢复提交——允许 recovery_pending -> done/err
      cancel             用户取消——允许 running -> cancelled/unconfirmed

    老师第 24 轮 Q2：「接口上首选保留原有位置参数，新增有兼容默认值的仅关键字参数。」
    writer 默认为 "auto"，即既有调用方行为不变（见下方 None/同态放行规则）。
    """
    if prev is None:
        return                      # 首写，无迁移可校验
    if prev == new:
        return                      # 同态幂等
    if prev not in JOB_STATES or new not in JOB_STATES:
        return                      # 非作业态文档（如追加型清单）不受作业守卫约束

    # ---- 自动完成路径：只允许 running -> done/err/recovery_pending ----
    if writer == "auto":
        if prev == "running" and new in ("done", "err", "recovery_pending"):
            return
        if prev == "running" and new in ("cancelled", "timeout", "unconfirmed"):
            # 取消/超时由服务层显式声明 writer，不经 auto
            raise StateTransitionError(
                "STATE_NOT_TERMINAL_CHANNEL",
                f"自动完成路径不得把 {prev} 改为 {new}（须由服务层显式声明 writer）")
        if prev in TERMINAL_STATES:
            raise StateTransitionError(
                "STATE_TERMINAL_IMMUTABLE",
                f"终态 {prev} 不可被自动完成路径改写为 {new}"
                + ("（迟到结果应记 late_completion 审计事件）"
                   if prev in ("cancelled", "timeout") else ""))
        if prev == "unconfirmed":
            raise StateTransitionError(
                "STATE_UNCONFIRMED_NO_AUTO",
                f"未确认态 {prev} 不得由自动完成路径推进为 {new}（须人工处置或恢复流程）")
        raise StateTransitionError(
            "STATE_TRANSITION_DENIED", f"自动完成路径不允许 {prev} -> {new}")

    # ---- 显式授权通道 ----
    if writer in REVIEW_CHANNELS:
        if prev in ("cancelled", "timeout") and new == "unconfirmed":
            return                  # P3 启动安全复核（既有安全路径，必须保留）
        raise StateTransitionError(
            "STATE_TRANSITION_DENIED", f"{writer} 不允许 {prev} -> {new}")

    if writer in MANUAL_CHANNELS:
        if prev in ("unconfirmed", "recovery_pending") and new == "err":
            return                  # 丙项人工处置
        raise StateTransitionError(
            "STATE_TRANSITION_DENIED", f"{writer} 不允许 {prev} -> {new}")

    if writer == "recovery":
        if prev == "recovery_pending" and new in ("done", "err"):
            return                  # 恢复提交（成功资格另行校验，见服务层）
        raise StateTransitionError(
            "STATE_TRANSITION_DENIED", f"recovery 不允许 {prev} -> {new}")

    if writer == "cancel":
        if prev == "running" and new in ("cancelled", "unconfirmed", "timeout"):
            return
        raise StateTransitionError(
            "STATE_TRANSITION_DENIED", f"cancel 不允许 {prev} -> {new}")

    # 未知 writer：fail-closed
    raise StateTransitionError(
        "STATE_WRITER_UNKNOWN", f"未知 writer={writer!r}，拒绝 {prev} -> {new}")


class Liveness(str, Enum):
    """进程身份三态（R-2/R-3 v2.4 §3.7）。

    ALIVE       确认仍在运行
    EXITED      确认已退出
    UNCONFIRMED 身份或退出未确认（fail-closed：不得当作已退出）
    """

    ALIVE = "alive"
    EXITED = "exited"
    UNCONFIRMED = "unconfirmed"


#: 子进程命令行特征 -> 用于「PID 复用」兜底识别（仅在 create_time 缺失时参考，
#: 不作为身份判据；老师第 19/23 轮：cmdline 子串匹配会被 PID 复用骗过）。
def probe_liveness(job: dict, proc=None, *, expect_cmd: str | None = None) -> Liveness:
    """统一进程身份判定（四处服务共用）。

    判据顺序（严格按 v2.4 §3.7）：
      1. 持有绑定本次尝试的 Popen  -> poll() 有值 = EXITED / None = ALIVE
      2. create_time 缺失/为 0/非法 -> UNCONFIRMED（**不是 EXITED**）
      3. create_time 有效 + pid 不存在 -> EXITED
      4. create_time 有效 + pid 存在但时刻不符（PID 复用）-> EXITED（旧进程确已死）
      5. create_time 有效 + pid 存在且时刻匹配 -> ALIVE
      6. 探测失败（psutil 缺失/权限拒绝）-> UNCONFIRMED
    """
    # 1) 进程句柄是直接证据
    if proc is not None:
        try:
            return Liveness.ALIVE if proc.poll() is None else Liveness.EXITED
        except (OSError, ValueError):
            return Liveness.UNCONFIRMED

    pid = job.get("pid")
    if not pid:
        # 无 pid 记录 = 身份证据缺失
        return Liveness.UNCONFIRMED

    recorded_ct = job.get("create_time")
    if recorded_ct is None:
        return Liveness.UNCONFIRMED
    try:
        recorded_ct = float(recorded_ct)
    except (TypeError, ValueError):
        return Liveness.UNCONFIRMED
    if recorded_ct <= 0.0:
        return Liveness.UNCONFIRMED

    try:
        p = psutil.Process(int(pid))
        actual_ct = p.create_time()
    except psutil.NoSuchProcess:
        return Liveness.EXITED
    except (psutil.Error, OSError, ValueError):
        return Liveness.UNCONFIRMED

    if abs(actual_ct - recorded_ct) > 1.0:
        return Liveness.EXITED        # PID 已被复用 -> 原进程确已死
    return Liveness.ALIVE


class ManifestStore:
    """单 manifest 的读写/追加；L2 短锁由 LockScope 提供。"""

    def __init__(self, path: Path | str, *, lock_scope: LockScope | None = None,
                 list_field: str = "entries", key: str = "id"):
        self.path = Path(path)
        self.list_field = list_field
        self.key = key
        self.lock_scope = lock_scope or LockScope(
            lock_root=self.path.parent / ".manifest_locks",
            default_timeout=10.0, l0_task_id=f"manifest:{self.path.name}")

    def _lock_name(self) -> str:
        return f"manifest:{self.path.resolve()}"

    def read(self) -> dict | None:
        return read_json(self.path)

    def write(self, doc: dict, *, writer: str = "auto",
              enforce: bool = False, job_path: Path | str | None = None) -> Path:
        """写 manifest。

        enforce=False（默认）保持既有行为：直接原子写，不做迁移校验。

        enforce=True（老师第 25 轮要求）：**在【同一作业 L2 锁】内**按 job_id + attempt
        重读权威 job.json，核验迁移后再原子写。锁键与作业锁一致（不是 manifest 自己的锁），
        否则迟到写入仍可绕过守卫。

        job_path：权威 job.json 路径。为 None 时退化为「以本 manifest 的磁盘现状为权威」
        （仅适用于作业状态就存在 manifest 里的调用方，如 QMT 部署的 deploy-manifest）。
        """
        if not enforce:
            return atomic_write_json(self.path, doc)

        new = doc.get("state")
        with self.lock_scope.hold(LockLevel.L2, self._lock_name(), timeout=10.0):
            if isinstance(job_path, (str, Path)):
                authority_path = Path(job_path)
                authority = read_json(authority_path) or {}
                # R-3 / Q7：子进程启用守卫时，权威记录**必须存在且可解析**。
                # 否则 prev=None 会走 check_transition 的首写放行（保留给通用
                # 首次写入），子进程即可在父进程未预留的情况下抢先落盘。
                # 老师裁定：权威记录缺失、无法解析、缺少身份字段或身份不匹配，
                # 都拒绝写入 manifest。
                if not isinstance(authority, dict) or not authority:
                    raise StateTransitionError(
                        "STATE_AUTHORITY_MISSING",
                        f"权威记录缺失或不可解析：{authority_path}；"
                        "启用守卫的写入要求父进程已预留作业身份",
                        path=self.path)
                for field_name in ("job_id",):
                    have = authority.get(field_name)
                    if have is None or str(have) == "":
                        raise StateTransitionError(
                            "STATE_AUTHORITY_NO_IDENTITY",
                            f"权威记录缺少身份字段 {field_name}：{authority_path}",
                            path=self.path)
                # 补证三（老师第 35 轮）：**严格区分缺失身份与合法 attempt=0**。
                # 显式 attempt=0 且身份一致必须放行；但权威记录**缺 attempt
                # 字段**属身份不完整，不得当作"默认 0"放过。
                if "attempt" not in authority:
                    raise StateTransitionError(
                        "STATE_AUTHORITY_NO_IDENTITY",
                        f"权威记录缺少身份字段 attempt：{authority_path}；"
                        "缺失身份与合法 attempt=0 必须区分，不得默认放行",
                        path=self.path)
            else:
                authority = self.read() or {}
            prev = authority.get("state") if isinstance(authority, dict) else None

            # 按 job_id + attempt 校验同一性：权威记录存在时必须一致
            if isinstance(authority, dict) and authority:
                for field_name in ("job_id", "attempt"):
                    want = doc.get(field_name)
                    have = authority.get(field_name)
                    if want is not None and have is not None and str(want) != str(have):
                        raise StateTransitionError(
                            "STATE_ATTEMPT_MISMATCH",
                            f"{field_name} 不一致（权威={have} 提交={want}）：拒绝跨尝试写入",
                            path=self.path)

            if isinstance(new, str):
                check_transition(prev, new, writer=writer)
            return atomic_write_json(self.path, doc)

    def append(self, entry: dict, *, timeout: float = 10.0) -> dict:
        """锁内 read-modify-write；按 key 去重；返回 {appended,duplicate,doc}。"""
        if not isinstance(entry, dict):
            raise ManifestError("VALIDATION", "manifest entry 必须是对象", path=self.path)
        if not entry.get(self.key):
            raise ManifestError("VALIDATION", f"manifest entry 缺 {self.key}", path=self.path)
        try:
            with self.lock_scope.hold(LockLevel.L2, self._lock_name(), timeout=timeout):
                doc = self.read() or {"manifest_version": MANIFEST_VERSION,
                                      self.list_field: []}
                if not isinstance(doc.get(self.list_field), list):
                    raise ManifestError("INVALID", f"{self.list_field} 必须是数组",
                                        path=self.path)
                for existing in doc[self.list_field]:
                    if isinstance(existing, dict) and existing.get(self.key) == entry.get(self.key):
                        return {"appended": False, "duplicate": True, "doc": doc}
                doc[self.list_field].append(entry)
                atomic_write_json(self.path, doc)
                return {"appended": True, "duplicate": False, "doc": doc}
        except LockScopeError as exc:
            raise ManifestError(exc.code, str(exc), path=self.path,
                                detail=exc.detail) from exc

    def finalize_job(self, doc: dict, *, base: Path, roots: Iterable[Path] = (),
                     job_path: Path | str | None = None,
                     enforce: bool = False) -> dict:
        """产物全部存在且 SHA 一致才写 done；否则降级 err，绝不标记 done。

        老师第 26 轮：**正常写入与完整性降级写入两条路径都要传递作业上下文**，
        否则降级写可以绕过守卫。job_path 与 enforce 会同时传给 self.write()。
        """
        errors = validate_job_doc(doc)
        if errors:
            raise ManifestError("INVALID_JOB", "; ".join(errors), path=self.path,
                                detail={"errors": errors})
        if doc.get("state") == "done":
            art_errors = verify_artifacts(doc, base, roots=roots)
            if art_errors:
                doc = {**doc, "state": "err",
                       "error": {"code": "ARTIFACT_INTEGRITY_FAILED",
                                 "message": "; ".join(art_errors)},
                       "finished_at": doc.get("finished_at")}
                self.write(doc, writer="auto", enforce=enforce, job_path=job_path)
                return doc
        self.write(doc, writer="auto", enforce=enforce, job_path=job_path)
        return doc
