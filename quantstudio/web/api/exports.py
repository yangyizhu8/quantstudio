"""M1 第二批：K 线服务端导出 API（固定 data/exports/，仅 kline）。"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from ..core import errors
from ..services.export_svc import ExportServiceError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request, *, confirm: bool):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止导出操作")
    if confirm and not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403, "危险操作必须提供 X-Confirm")
    return None


@router.post("/api/exports")
async def create_export(request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    try:
        job = request.app.state.export_manager.create(body or {})
        return {"job_id": job["job_id"], "state": job["state"], "type": job["type"]}
    except ExportServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/exports/{job_id}")
async def export_status(job_id: str, request: Request):
    denied = _guard(request, confirm=False)
    if denied:
        return denied
    try:
        return request.app.state.export_manager.status(job_id)
    except ExportServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/exports/{job_id}/download/{name:path}")
async def export_download(job_id: str, name: str, request: Request):
    denied = _guard(request, confirm=False)
    if denied:
        return denied
    try:
        path, digest = request.app.state.export_manager.download(job_id, name)
    except ExportServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
    return FileResponse(path, filename=path.name,
                        headers={"X-Artifact-Sha256": digest})


@router.post("/api/exports/{job_id}/cancel")
async def export_cancel(job_id: str, request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        return request.app.state.export_manager.cancel(job_id)
    except ExportServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
