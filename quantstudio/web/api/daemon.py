"""M1 daemon API（status / start / stop / once）。危险端点：token + X-Confirm + 生产只读 403。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..services.daemon_svc import DaemonServiceError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止 daemon 操作")
    if not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403, "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/daemon/status")
async def status(request: Request):
    return request.app.state.daemon_service.status()


@router.post("/api/daemon/start")
async def start(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.daemon_service.start()
    except DaemonServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/daemon/stop")
async def stop(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.daemon_service.stop()
    except DaemonServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/daemon/once")
async def once(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    task = (body or {}).get("task")
    try:
        job = request.app.state.task_manager.run(task)
        return {"job_id": job["job_id"], "state": job["state"], "task": job.get("task")}
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", errors.KERNEL_ERR)
        status = getattr(exc, "status", 500)
        return errors.json_error(code, status, str(exc))
