"""交付校验（verify-only）Web 服务层。

**副作用边界（设计 v2 §3）**

| 对象 | 可变性 |
|---|---|
| 被验证交付包目录 | **不可变**（验证前后须逐字节一致） |
| 数据库文件 | **不可变**（内核只读连接） |
| 既有报告／历史审计 | **不可变** |
| `jobs_dir/delivery_verify/<id>/` | 可变（授权运行时写入） |

可信根来源：环境变量 `QS_DELIVERY_VERIFY_ROOTS`（`;` 分隔），**默认空 ⇒ fail-closed**。
本模块**不修改** `web/core/config.py`（属条件性写域，须另行报批）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOTS_ENV = "QS_DELIVERY_VERIFY_ROOTS"
NAMESPACE = "delivery_verify"
TERMINAL = ("done", "err", "cancelled")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

#: 敏感字段（落盘前 scrub）
_SENSITIVE_KEYS = ("token", "password", "secret", "api_key", "apikey",
                   "connection_string", "dsn")


class DeliveryError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 409,
                 detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail or {}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def trusted_roots() -> list[Path]:
    raw = os.environ.get(ROOTS_ENV, "").strip()
    if not raw:
        return []
    out: list[Path] = []
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(Path(part).resolve())
        except OSError:
            continue
    return out


def _has_symlink_component(p: Path) -> bool:
    """任一分量是符号链接／junction 即判逃逸。"""
    cur = Path(p.anchor or "/")
    for part in p.parts[1:] if p.anchor else p.parts:
        cur = cur / part
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
    return False


def fence_input(package_dir: str) -> Path:
    """输入围栏：绝对 → 无符号链接 → 在可信根内 → 存在且为目录。

    任一不过即拒绝，**不建作业、不启进程**。
    """
    roots = trusted_roots()
    if not roots:
        raise DeliveryError("PATH_ARBITRARY_TARGET",
                            "未配置可信根（QS_DELIVERY_VERIFY_ROOTS），校验不可用",
                            status=403, detail={"reason_code": "ROOTS_NOT_CONFIGURED"})
    p = Path(package_dir)
    if not p.is_absolute():
        raise DeliveryError("PATH_OUTSIDE_ALLOWED", "必须是绝对路径", status=403)
    if _has_symlink_component(p):
        raise DeliveryError("PATH_SYMLINK_ESCAPE", "路径含符号链接分量", status=403)
    try:
        rp = p.resolve()
    except OSError as exc:
        raise DeliveryError("PATH_NOT_FOUND", f"路径不可解析：{exc}", status=404)
    inside = any(rp == r or rp.is_relative_to(r) for r in roots)
    if not inside:
        raise DeliveryError("PATH_OUTSIDE_ALLOWED", "路径不在可信根内", status=403)
    if not rp.is_dir():
        raise DeliveryError("PATH_NOT_FOUND", "路径不存在或不是目录", status=404)
    return rp


def locate_package(requested: Path) -> Path:
    """复刻内核 `locate_package` 语义（只读）：无 manifest 时取恰一个含 manifest 的子目录。"""
    if (requested / "manifest.json").is_file():
        return requested
    cands = [d for d in requested.iterdir()
             if d.is_dir() and (d / "manifest.json").is_file()]
    if len(cands) == 1:
        return cands[0]
    raise DeliveryError("PATH_NOT_FOUND",
                        "未找到交付包（目录下无 manifest.json，或候选不唯一）",
                        status=404, detail={"candidates": len(cands)})


def scrub_report(obj: Any, *, _root: str | None = None) -> Any:
    """落盘前清洗：遮蔽敏感键；绝对路径中的用户名段脱敏。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and any(s in k.lower() for s in _SENSITIVE_KEYS):
                out[k] = "***"
            else:
                out[k] = scrub_report(v, _root=_root)
        return out
    if isinstance(obj, list):
        return [scrub_report(v, _root=_root) for v in obj]
    if isinstance(obj, str):
        s = obj.replace("\\", "/")
        # 只脱敏用户目录段，不改交付对象身份路径的其余部分
        m = re.search(r"([A-Za-z]:)?/Users/[^/]+/", s)
        if m:
            return s.replace(m.group(0), m.group(0).split("/Users/")[0] + "/Users/***/")
        return obj
    return obj


class DeliveryManager:
    def __init__(self, root: Path, *, spawn=None, timeout: float = 600.0):
        self.root = Path(root) / NAMESPACE
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._jobs: dict[str, dict] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._spawn = spawn or self._default_spawn
        self._timeout = timeout

    # ---------------- 路径 ----------------
    def _job_dir(self, job_id: str) -> Path:
        if not _JOB_ID_RE.match(job_id or ""):
            raise DeliveryError("VALIDATION", "job_id 非法", status=422)
        d = self.root / job_id
        if not d.resolve().is_relative_to(self.root.resolve()):
            raise DeliveryError("NOT_FOUND", "作业不存在", status=404)
        return d

    def _read(self, job_id: str) -> dict:
        p = self._job_dir(job_id) / "job.json"
        if not p.is_file():
            raise DeliveryError("NOT_FOUND", "作业不存在", status=404)
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise DeliveryError("CONFLICT", "作业记录不可解析", status=409)

    def _write(self, job_id: str, doc: dict) -> None:
        _atomic_write(self._job_dir(job_id) / "job.json",
                      json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"))

    # ---------------- info ----------------
    def info(self) -> dict:
        """只读读数。**不建任何目录**（本方法不触发 mkdir）。"""
        roots = trusted_roots()
        available = bool(roots)
        lock_dir = Path(os.environ.get("QS_WRITE_LOCK_DIR", "")).resolve() \
            if os.environ.get("QS_WRITE_LOCK_DIR") else None
        out = {
            "verify_available": available,
            "reason_code": None if available else "ROOTS_NOT_CONFIGURED",
            "trusted_root_count": len(roots),   # 不披露绝对路径
            "jobs_namespace": NAMESPACE,
            "write_lock_dir_present": bool(lock_dir and lock_dir.is_dir()),
            "production_readonly_ok": True,
        }
        return out

    # ---------------- start ----------------
    def start(self, package_dir: str) -> dict:
        requested = fence_input(package_dir)
        package = locate_package(requested)
        # 二次断言：选中的子包仍在可信根内
        roots = trusted_roots()
        if not any(package.resolve() == r or package.resolve().is_relative_to(r)
                   for r in roots):
            raise DeliveryError("PATH_OUTSIDE_ALLOWED",
                                "解析后的包目录不在可信根内", status=403)

        job_id = "dv" + time.strftime("%Y%m%d%H%M%S") + os.urandom(3).hex()
        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        doc = {
            "job_id": job_id, "kind": NAMESPACE, "state": "running",
            "requested_dir": str(requested), "package_dir": str(package),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "finished_at": None, "exit_code": None, "error": None,
        }
        self._write(job_id, doc)
        with self._lock:
            self._jobs[job_id] = doc
            try:
                proc = self._spawn(job_id, package, job_dir)
                if proc is not None:
                    self._procs[job_id] = proc
            except Exception as exc:  # noqa: BLE001
                doc["state"] = "err"
                doc["error"] = {"code": "KERNEL_ERROR", "message": str(exc)}
                doc["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                self._write(job_id, doc)
        return {"job_id": job_id, "kind": NAMESPACE, "state": "running"}

    def _default_spawn(self, job_id: str, package: Path, job_dir: Path):
        env = dict(os.environ)
        env["QS_WRITE_LOCK_DIR"] = str(job_dir / "locks")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        cmd = [sys.executable, "-m", "quantstudio.web.jobs.delivery_child",
               "--job-dir", str(job_dir), "--package-dir", str(package),
               "--job-id", job_id]
        log = open(job_dir / "child.log", "ab")  # noqa: SIM115
        return subprocess.Popen(cmd, cwd=str(Path(__file__).resolve().parents[3]),
                                env=env, stdout=log, stderr=log)

    # ---------------- status ----------------
    def status(self, job_id: str) -> dict:
        doc = self._read(job_id)
        proc = self._procs.get(job_id)
        if doc.get("state") not in TERMINAL and proc is not None:
            rc = proc.poll()
            if rc is not None:
                doc["exit_code"] = rc
                rep = self._job_dir(job_id) / "report.json"
                if rep.is_file():
                    doc["state"] = "done" if rc == 0 else "err"
                else:
                    doc["state"] = "err"
                    doc["error"] = {"code": "KERNEL_ERROR",
                                    "message": f"子进程退出码 {rc}，无报告"}
                doc["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                self._write(job_id, doc)
        doc.pop("requested_dir", None) if False else None
        return doc

    # ---------------- report ----------------
    def report(self, job_id: str) -> dict:
        doc = self.status(job_id)
        if doc.get("state") not in TERMINAL:
            raise DeliveryError("CONFLICT", "作业未终态", status=409,
                                detail={"reason": "NOT_FINISHED",
                                        "state": doc.get("state")})
        rep = self._job_dir(job_id) / "report.json"
        if not rep.is_file():
            raise DeliveryError("CONFLICT", "报告不存在", status=409,
                                detail={"reason": "NO_REPORT"})
        raw = json.loads(rep.read_text(encoding="utf-8"))
        body = scrub_report(raw)
        body["ok"] = bool(doc.get("state") == "done" and raw.get("ok", True))
        return body

    def report_bytes(self, job_id: str) -> tuple[bytes, str]:
        body = self.report(job_id)
        data = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
        return data, _sha(data)

    # ---------------- cancel ----------------
    def cancel(self, job_id: str) -> dict:
        doc = self._read(job_id)
        if doc.get("state") in TERMINAL:
            raise DeliveryError("CONFLICT", "作业已终态", status=409,
                                detail={"reason": "ALREADY_TERMINAL",
                                        "state": doc.get("state")})
        with self._lock:
            doc["state"] = "cancelled"
            doc["intent"] = "cancel"
            proc = self._procs.get(job_id)
            exit_confirmed = True
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                    doc["exit_code"] = proc.returncode
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                        proc.wait(timeout=5.0)
                        doc["exit_code"] = proc.returncode
                    except Exception:  # noqa: BLE001
                        exit_confirmed = False
            # 未确认退出 ⇒ 不得谎报停止
            doc["exit_confirmed"] = exit_confirmed
            doc["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._write(job_id, doc)
            self._jobs[job_id] = doc
            self._procs.pop(job_id, None)
        return doc
