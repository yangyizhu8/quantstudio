"""M1 配置编辑 API（白名单 collector_tasks.json / sources_config.json）。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..core.config_write import ConfigWriteError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止配置写")
    if not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403, "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/config/{name}")
async def get_config(name: str, request: Request):
    try:
        data = request.app.state.config_store.load_redacted(name)
        return {"name": name, "data": data}
    except ConfigWriteError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/config/{name}")
async def save_config(name: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 400, "请求体必须是 JSON")
    data = (body or {}).get("data")
    if data is None:
        return errors.json_error(errors.VALIDATION, 400, "缺少 data")
    try:
        result = request.app.state.config_store.save(name, data)
        return {"ok": True, **result}
    except ConfigWriteError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/config/{name}/rollback")
async def rollback_config(name: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return {"ok": True, **request.app.state.config_store.rollback(name)}
    except ConfigWriteError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
