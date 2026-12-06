"""M1 采集任务 API：列表 / 执行（去重） / 取消 / 终态查询与确认。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..services.tasks_svc import TaskServiceError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止任务操作")
    if not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403, "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/tasks")
async def list_tasks(request: Request):
    manager = request.app.state.task_manager
    return {"tasks": manager.list_tasks(), "jobs": manager.list_jobs()}


@router.post("/api/tasks/{name}/run")
async def run_task(name: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        job = request.app.state.task_manager.run(name)
        return {"job_id": job["job_id"], "state": job["state"], "task": name}
    except TaskServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/tasks/jobs/{job_id}")
async def job_status(job_id: str, request: Request):
    try:
        return request.app.state.task_manager.status(job_id)
    except TaskServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/tasks/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.task_manager.cancel(job_id)
    except TaskServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/tasks/jobs/{job_id}/confirm")
async def confirm_job(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.task_manager.confirm(job_id)
    except TaskServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
