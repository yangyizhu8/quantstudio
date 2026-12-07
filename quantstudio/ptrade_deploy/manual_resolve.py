"""PTrade 人工检查解除领域服务（丙项，独立立项）。

设计正本：`docs/evidence/web-agent/n23-review-fix-20261125/PTRADE-MANUAL-RESOLVE-DESIGN-v1.md`（v2）

本模块是**唯一判据实现**。Web API／CLI／PyQt／Web 页面都是薄壳：
- CLI 与 PyQt 是 **HTTP 客户端**，不直接写 `job.json`（主人裁定 D6=甲）；
- 唯一写入者是 Web 服务进程，故不存在跨进程锁问题。

硬约束（不得放宽）：
1. `before_snapshot_sha256` 是**修改前 job.json 原始字节**的 SHA-256，
   **不是**目标目录哈希；不得用重新序列化后的 JSON 计算。
2. 前像必须**真存**（`pre_resolve_snapshot.json`），先存后提交；存失败即拒绝。
3. 幂等判定在快照校验**之前**（否则第二次相同请求会被误判快照冲突）。
4. 本版只受理 `disposition="keep_and_fix"`；`cancelled`/`timeout` 明确不支持。
5. 解除**不追认成功**：结果状态为 `err`，原 `error` 保留。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

DISPOSITION_KEEP_AND_FIX = "keep_and_fix"
SUPPORTED_DISPOSITIONS = (DISPOSITION_KEEP_AND_FIX,)

#: 本版受理解除的起始状态（其余一律拒绝）
RESOLVE_STATES = ("unconfirmed", "recovery_pending")

#: 明确「第一版不支持」的迁移（不是待实现分支）
UNDEFINED_TRANSITION_STATES = ("cancelled", "timeout")

REQUIRED_KEYS = ("product", "report", "runbook")

SNAPSHOT_NAME = "pre_resolve_snapshot.json"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MIN_BASIS = 8

VERDICTS = ("rebuilt", "released")


class ResolveError(Exception):
    """解除拒绝。`code` 复用既有错误码，不新增共享码。"""

    def __init__(self, code: str, message: str, *, status: int = 409,
                 detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail or {}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def job_path(job_dir: Path) -> Path:
    return Path(job_dir) / "job.json"


def read_job_raw(job_dir: Path) -> bytes:
    p = job_path(job_dir)
    if not p.is_file():
        raise ResolveError("NOT_FOUND", "作业记录不存在", status=404)
    return p.read_bytes()


def read_job(job_dir: Path) -> dict:
    raw = read_job_raw(job_dir)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResolveError("CONFLICT", f"作业记录不可解析：{exc}", status=409)
    if not isinstance(doc, dict):
        raise ResolveError("CONFLICT", "作业记录不是对象", status=409)
    return doc


def snapshot_sha256(job_dir: Path) -> str:
    """修改前 job.json 的**原始字节**哈希。"""
    return sha256_bytes(read_job_raw(job_dir))


def request_fingerprint(*, job_id: str, disposition: str,
                        before_snapshot_sha256: str, by: str, basis: str) -> str:
    """稳定请求指纹。

    只含**人工提交**的业务字段：排除服务端生成的 at／观测时间／target_check，
    也排除服务端核验结果——否则同一请求两次指纹不同，幂等失效。
    """
    payload = {
        "job_id": job_id,
        "operation": "release",
        "disposition": disposition,
        "before_snapshot_sha256": before_snapshot_sha256,
        "by": by,
        "basis": basis,
    }
    canon = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"))
    return sha256_bytes(canon.encode("utf-8"))


def _atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# 结构判据：exists_valid_resolution（7 条）
# ---------------------------------------------------------------------------

def _nonempty_str(v: Any) -> bool:
    return isinstance(v, str) and v.strip() != ""


def exists_valid_resolution(resolution: Any, manual_check: Any) -> bool:
    """判断 resolution 是否构成「已处置」。任一不满足即视为未处置。"""
    if not isinstance(resolution, dict) or not resolution:
        return False

    # 1 verdict
    verdict = resolution.get("verdict")
    if verdict not in VERDICTS:
        return False

    # 2 必填非空 + at 可解析
    for key in ("by", "basis", "at", "before_snapshot_sha256",
                "request_fingerprint"):
        if not _nonempty_str(resolution.get(key)):
            return False
    try:
        time.strptime(str(resolution["at"])[:19], "%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError):
        return False

    # 3 哈希形态
    for key in ("before_snapshot_sha256", "request_fingerprint"):
        if not _HEX64.match(str(resolution.get(key))):
            return False

    # 4 退出已确认
    if resolution.get("exit_confirmed") is not True:
        return False

    # 5 目标核验已执行
    tc = resolution.get("target_check")
    if not isinstance(tc, dict) or tc.get("checked") is not True:
        return False

    # 6 状态一致
    if verdict == "released" and manual_check != "none":
        return False
    if verdict == "rebuilt" and manual_check != "required":
        return False

    # 7 交接完成
    if verdict == "rebuilt":
        handoff = resolution.get("handoff")
        if not isinstance(handoff, dict) or handoff.get("target_protection") is not True:
            return False
    if verdict == "released":
        if resolution.get("released") is not True:
            return False

    return True


# ---------------------------------------------------------------------------
# 请求校验（422）
# ---------------------------------------------------------------------------

def validate_request(*, job_id: str, disposition: Any, by: Any, basis: Any,
                     before_snapshot_sha256: Any, confirm: Any) -> dict:
    if not _nonempty_str(job_id):
        raise ResolveError("VALIDATION", "job_id 非法", status=422,
                           detail={"field": "job_id"})
    if disposition not in SUPPORTED_DISPOSITIONS:
        raise ResolveError(
            "VALIDATION",
            "本版仅支持处置方式 " + "／".join(SUPPORTED_DISPOSITIONS),
            status=422, detail={"field": "disposition",
                                "supported": list(SUPPORTED_DISPOSITIONS)})
    if not _nonempty_str(by):
        raise ResolveError("VALIDATION", "by 不能为空", status=422,
                           detail={"field": "by"})
    if not _nonempty_str(basis) or len(basis.strip()) < _MIN_BASIS:
        raise ResolveError("VALIDATION", f"basis 至少 {_MIN_BASIS} 个字符",
                           status=422, detail={"field": "basis"})
    if not _nonempty_str(before_snapshot_sha256) or \
            not _HEX64.match(before_snapshot_sha256):
        raise ResolveError("VALIDATION", "before_snapshot_sha256 须为 64 位小写十六进制",
                           status=422, detail={"field": "before_snapshot_sha256"})
    if confirm is not True:
        raise ResolveError("VALIDATION", "必须显式确认（confirm=true）",
                           status=422, detail={"field": "confirm"})
    return {"by": by.strip(), "basis": basis.strip()}


# ---------------------------------------------------------------------------
# 目标证据核验（keep_and_fix 分支的硬闸：必要非充分）
# ---------------------------------------------------------------------------

def verify_target(job: dict) -> dict:
    problems: list[str] = []
    target = job.get("target") if isinstance(job.get("target"), dict) else {}
    target_dir = target.get("dir")
    if not _nonempty_str(target_dir):
        problems.append("目标目录未记录")
        return {"checked": True, "artifacts": [], "problems": problems}

    root = Path(target_dir)
    if not root.is_dir():
        problems.append(f"目标目录不存在：{root}")
        return {"checked": True, "artifacts": [], "problems": problems}

    artifacts = job.get("artifacts")
    artifacts = artifacts if isinstance(artifacts, list) else []
    registered = [a for a in artifacts if isinstance(a, dict)]

    # 必需集：product／report／runbook 三类均须有登记（GEN 由内核另记）
    names = [str(a.get("name") or "") for a in registered]
    if not any(n.endswith(".py") for n in names):
        problems.append("必需集缺 product")
    if "report.md" not in names:
        problems.append("必需集缺 report")
    if "runbook.md" not in names:
        problems.append("必需集缺 runbook")

    # 目录身份 + 内容一致
    for a in registered:
        p = a.get("path")
        if not _nonempty_str(p):
            problems.append(f"产物 {a.get('name')!r} 未记录路径")
            continue
        ap = Path(p)
        try:
            if not ap.resolve().is_relative_to(root.resolve()):
                problems.append(f"产物不在目标目录内：{a.get('name')!r}")
                continue
        except (OSError, ValueError):
            problems.append(f"产物路径不可解析：{a.get('name')!r}")
            continue
        if not ap.is_file():
            problems.append(f"产物缺失：{a.get('name')!r}")
            continue
        try:
            actual = sha256_bytes(ap.read_bytes())
        except OSError as exc:
            problems.append(f"产物不可读：{a.get('name')!r}（{exc}）")
            continue
        if a.get("sha256") and actual != a.get("sha256"):
            problems.append(f"产物内容与登记不符：{a.get('name')!r}")

    return {"checked": True,
            "artifacts": [{"name": a.get("name"), "sha256": a.get("sha256")}
                          for a in registered],
            "problems": problems}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def _existing_resolution(job: dict) -> dict | None:
    res = job.get("resolution")
    if isinstance(res, dict) and res.get("verdict") in VERDICTS:
        return res
    return None


def resolve(job_dir: Path, *, job_id: str, disposition: str, by: str,
            basis: str, before_snapshot_sha256: str, confirm: bool,
            exit_confirmed: bool, now: str | None = None) -> dict:
    """执行一次人工检查解除。成功返回更新后的作业记录。

    顺序严格按设计 v2 §4.3：结构校验 → 读记录 → **幂等判定** → 快照校验 →
    状态/退出/证据核验 → 存前像 → 原子提交。
    """
    job_dir = Path(job_dir)
    fields = validate_request(job_id=job_id, disposition=disposition, by=by,
                              basis=basis,
                              before_snapshot_sha256=before_snapshot_sha256,
                              confirm=confirm)

    job = read_job(job_dir)
    recorded_id = job.get("job_id")
    if recorded_id is not None and recorded_id != job_id:
        raise ResolveError("NOT_FOUND", "作业记录与请求不匹配", status=404)

    fp = request_fingerprint(job_id=job_id, disposition=disposition,
                             before_snapshot_sha256=before_snapshot_sha256,
                             by=fields["by"], basis=fields["basis"])

    # ---- 幂等：必须早于快照校验 ----
    existing = _existing_resolution(job)
    if existing is not None:
        if existing.get("request_fingerprint") == fp:
            return job                      # 同一请求重复提交：不重写、不覆盖审计
        raise ResolveError("CONFLICT", "已有处置记录，不得以不同内容覆盖",
                           status=409,
                           detail={"reason": "RESOLUTION_EXISTS"})

    # ---- 快照校验（修改前原始字节）----
    current = snapshot_sha256(job_dir)
    if current != before_snapshot_sha256:
        raise ResolveError("CONFLICT", "作业记录已变化，请重新读取后再提交",
                           status=409,
                           detail={"reason": "SNAPSHOT_MISMATCH",
                                   "expected": before_snapshot_sha256,
                                   "actual": current})

    # ---- 状态与人工检查要求 ----
    state = job.get("state")
    manual = job.get("manual_check")
    if manual != "required":
        raise ResolveError("CONFLICT", "无人工检查要求可解除", status=409,
                           detail={"reason": "NOT_REQUIRED", "manual_check": manual})
    if state in UNDEFINED_TRANSITION_STATES:
        raise ResolveError("CONFLICT",
                           f"本版不支持 {state} 的解除迁移（明确不支持，非待实现）",
                           status=409,
                           detail={"reason": "TRANSITION_UNDEFINED", "state": state})
    if state not in RESOLVE_STATES:
        raise ResolveError("CONFLICT", f"当前状态 {state!r} 不受理解除", status=409,
                           detail={"reason": "STATE_NOT_RESOLVABLE", "state": state})

    # ---- 退出确认 ----
    if exit_confirmed is not True:
        raise ResolveError("CONFLICT", "进程尚未确认退出，不得解除", status=409,
                           detail={"reason": "PROCESS_ALIVE"})

    # ---- 目标证据（keep_and_fix 硬闸）----
    target_check = verify_target(job)
    if target_check["problems"]:
        raise ResolveError("CONFLICT",
                           "目标证据不足，不得解除：" + "；".join(target_check["problems"]),
                           status=409,
                           detail={"reason": "EVIDENCE_INSUFFICIENT",
                                   "problems": target_check["problems"]})

    # ---- 前像：先存后提交（失败即拒绝）----
    snapshot = {"captured_at": now or time.strftime("%Y-%m-%dT%H:%M:%S"),
                "job_id": job_id,
                "before_snapshot_sha256": current,
                "job": job}
    snap_path = job_dir / SNAPSHOT_NAME
    snap_bytes = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        _atomic_write(snap_path, snap_bytes)
        if sha256_bytes(snap_path.read_bytes()) != sha256_bytes(snap_bytes):
            raise OSError("前像回读校验失败")
    except OSError as exc:
        raise ResolveError("CONFLICT", f"前像保存失败，已拒绝解除：{exc}",
                           status=409, detail={"reason": "SNAPSHOT_WRITE_FAILED"})

    # ---- 原子提交控制记录（resolution 内嵌，避免双写事务问题）----
    resolution = {
        "verdict": "released",
        "disposition": disposition,
        "by": fields["by"],
        "at": now or time.strftime("%Y-%m-%dT%H:%M:%S"),
        "basis": fields["basis"],
        "before_snapshot_sha256": current,
        "request_fingerprint": fp,
        "exit_confirmed": True,
        "target_check": target_check,
        "released": True,
        "before_snapshot_path": str(snap_path),
    }
    updated = dict(job)
    updated["resolution"] = resolution
    updated["manual_check"] = "none"
    # 不追认成功：落 err，保留原 error
    updated["state"] = "err"
    updated["finished_at"] = updated.get("finished_at") or resolution["at"]
    if not updated.get("error"):
        updated["error"] = {"code": "MANUAL_RESOLVED",
                            "message": "人工检查已解除（不追认成功）"}

    payload = json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8")
    _atomic_write(job_path(job_dir), payload)
    return updated
