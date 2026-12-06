"""M2 2A：QMT 转换 API（仅 QMT；production-readonly 全 403）。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..services.qmt_svc import QmtServiceError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request, *, confirm: bool = False):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止转换/部署操作")
    if confirm and not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403,
                                 "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/converts/qmt/strategies")
async def list_strategies(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    return {"strategies": request.app.state.qmt_manager.list_strategies()}


@router.post("/api/converts/qmt")
async def create_convert(request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    if not isinstance(body, dict) or (body.get("ack_write_output") is not True
                                      and not (isinstance(body.get("ack"), dict)
                                               and body["ack"].get("write_output") is True)):
        return errors.json_error(errors.L2_REQUIRED, 422,
                                 "必须确认将写入转换输出目录")
    try:
        job = request.app.state.qmt_manager.create_convert(str(body.get("strategy", "")))
        return {"job_id": job["job_id"], "state": job["state"], "kind": job["kind"]}
    except QmtServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/converts/qmt/{job_id}")
async def convert_status(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.qmt_manager.status(job_id)
    except QmtServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/converts/qmt/{job_id}/cancel")
async def convert_cancel(job_id: str, request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        return request.app.state.qmt_manager.cancel(job_id)
    except QmtServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
