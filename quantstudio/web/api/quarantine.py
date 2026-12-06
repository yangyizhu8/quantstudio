"""隔离区 API（批次 3；路径与字段按 v1.7 §5.8 对齐）。

- `GET /api/quarantine/stats`   → `{total, by_status, by_table, by_reason, oldest_ts}`
- `GET /api/quarantine/records` → `{records:[…], total}`；`status` 非法值由 FastAPI 校验返回 **422**
"""
from __future__ import annotations

from enum import Enum

from fastapi import APIRouter, Query, Request

from ..core import errors
from ..core.db import WebDbError
from ..services import quarantine_svc
from ..services.quarantine_write_svc import QuarantineWriteError
from quantstudio.pipeline.quarantine import QuarantineStatusError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _write_guard(request: Request):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止隔离区写")
    if not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403, "危险操作必须提供 X-Confirm")
    return None


class QStatus(str, Enum):
    pending_repair = "pending_repair"
    fixed = "fixed"
    replayed = "replayed"
    dropped = "dropped"
    archived = "archived"


@router.get("/api/quarantine/stats")
async def stats(request: Request):
    try:
        data = quarantine_svc.stats(request.app.state.settings.quarantine_path)
    except WebDbError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
    return data


@router.get("/api/quarantine/records")
async def records(request: Request, table: str | None = None,
                  reason: str | None = None, status: QStatus | None = None,
                  limit: int = Query(200, ge=1, le=1000)):
    try:
        data = quarantine_svc.records(
            request.app.state.settings.quarantine_path,
            table=table, reason=reason,
            status=status.value if status else None, limit=limit)
    except WebDbError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
    return {"records": data, "total": len(data)}


@router.post("/api/quarantine/status")
async def set_status(request: Request):
    denied = _write_guard(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    ids = (body or {}).get("ids")
    status = (body or {}).get("status")
    if not isinstance(ids, list) or not ids:
        return errors.json_error(errors.VALIDATION, 422, "ids 必须是非空数组")
    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        return errors.json_error(errors.VALIDATION, 422, "ids 必须是整数")
    try:
        result = request.app.state.quarantine_write.set_status(ids, str(status or ""))
        return {"ok": True, **result}
    except QuarantineStatusError as exc:
        return errors.json_error(exc.code, exc.http_status, exc.message)
    except QuarantineWriteError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/quarantine/status/rollback")
async def rollback_status(request: Request):
    denied = _write_guard(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    backup = (body or {}).get("backup")
    if not backup:
        return errors.json_error(errors.VALIDATION, 422, "缺少 backup")
    try:
        return {"ok": True, **request.app.state.quarantine_write.rollback(str(backup))}
    except QuarantineWriteError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
