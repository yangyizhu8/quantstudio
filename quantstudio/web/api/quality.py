"""质量审计 Job API（批次 3）：启动与状态查询。

`POST /api/quality/audit` → 启动子进程审计（并发上限 1，超限 409 AUDIT_BUSY）
`GET  /api/quality/audit/{job_id}` → 状态快照（终态含 err(DB_BUSY) 等分类）
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..core import errors
from ..core.jobs import JobBusy, TooManyJobs
from ..services.quality_checks import DEFAULT_CHECK_IDS

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


@router.post("/api/quality/audit")
async def start_audit(request: Request):
    if _production(request):
        # 生产只读模式：禁止 0 号全库审计
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止全库审计")
    cfg = request.app.state.settings
    db_path = Path(cfg.db_path)
    if not db_path.exists():
        return errors.json_error(errors.DB_NOT_FOUND, 404, "数据库不存在",
                                 extra={"path": str(db_path)})
    rules = Path(cfg.rules_path)
    try:
        job = request.app.state.jobs.start_audit(db_path, rules)
    except JobBusy:
        detail = ("恢复待核查：原进程身份存疑，暂不接受新审计"
                  if request.app.state.jobs.has_recovery_pending()
                  else "已有审计任务在运行")
        return errors.json_error("AUDIT_BUSY", 409, detail)
    except TooManyJobs as exc:
        return errors.json_error(errors.TOO_MANY_JOBS, 429, str(exc))
    return {"job_id": job.id, "state": job.state}


@router.get("/api/quality/audit/{job_id}")
async def audit_status(request: Request, job_id: str):
    if _production(request):
        # 生产只读模式：审计 Job 状态端点整体禁用（不提供全库审计语义）
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止审计端点")
    job = request.app.state.jobs.get(job_id)
    if job is None:
        return errors.json_error(errors.NOT_FOUND, 404, "job 不存在")
    return request.app.state.jobs.snapshot(job)


class ChecksRequest(BaseModel):
    check_ids: list[int] | None = None


@router.post("/api/quality/checks")
async def start_checks(request: Request, payload: ChecksRequest):
    """启动 1–9 项检查（Job + SSE）；非法编号 → 422 VALIDATION。"""
    cfg = request.app.state.settings
    db_path = Path(cfg.db_path)
    if not db_path.exists():
        return errors.json_error(errors.DB_NOT_FOUND, 404, "数据库不存在",
                                 extra={"path": str(db_path)})
    if _production(request):
        requested = [str(i) for i in (payload.check_ids or [])]
        if requested != ["9"]:
            return errors.json_error(errors.FORBIDDEN, 403,
                                     "生产只读模式仅允许 check_ids=[9]")
    ids = [str(i) for i in (payload.check_ids or [int(x) for x in DEFAULT_CHECK_IDS])]
    invalid = [i for i in ids if i not in set("123456789")]
    if invalid:
        return errors.json_error("VALIDATION", 422, "check_ids 仅允许 1–9",
                                 extra={"invalid": invalid})
    try:
        job = request.app.state.jobs.start_checks(db_path, ids)
    except JobBusy:
        detail = ("恢复待核查：原进程身份存疑，暂不接受新任务"
                  if request.app.state.jobs.has_recovery_pending()
                  else "已有任务在运行")
        return errors.json_error("AUDIT_BUSY", 409, detail)
    except TooManyJobs as exc:
        return errors.json_error(errors.TOO_MANY_JOBS, 429, str(exc))
    return {"job_id": job.id, "state": job.state}


@router.get("/api/quality/checks/{job_id}")
async def checks_status(request: Request, job_id: str):
    """质量检查 Job 状态（kind 必须为 quality_checks；生产模式仅允许 [9]）。"""
    job = request.app.state.jobs.get(job_id)
    if job is None or job.kind != "quality_checks":
        return errors.json_error(errors.NOT_FOUND, 404, "job 不存在或类型不符")
    if _production(request):
        ids = [str(x) for x in (job.params.get("check_ids") or [])]
        if ids != ["9"]:
            return errors.json_error(
                errors.FORBIDDEN, 403, "生产只读模式仅允许 check_ids=[9] 的 Job")
    return request.app.state.jobs.snapshot(job)
