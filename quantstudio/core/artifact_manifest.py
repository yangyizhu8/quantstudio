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
from pathlib import Path
from typing import Any, Iterable, Optional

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

    def write(self, doc: dict) -> Path:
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

    def finalize_job(self, doc: dict, *, base: Path, roots: Iterable[Path] = ()) -> dict:
        """产物全部存在且 SHA 一致才写 done；否则降级 err，绝不标记 done。"""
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
                self.write(doc)
                return doc
        self.write(doc)
        return doc
