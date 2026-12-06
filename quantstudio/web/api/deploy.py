"""M2 2A：QMT 部署 API（仅 QMT；目标只读配置；production-readonly 全 403）。"""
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


@router.get("/api/deploys/qmt/target")
async def deploy_target(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    return request.app.state.qmt_manager.target_info()


@router.get("/api/deploys/qmt/products")
async def list_products(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    mgr = request.app.state.qmt_manager
    return {"products": mgr.list_products() + mgr.list_legacy_products()}


@router.post("/api/deploys/qmt")
async def create_deploy(request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    if not isinstance(body, dict):
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是对象")
    ack = body.get("ack") if isinstance(body.get("ack"), dict) else {}
    overwrite = ack.get("overwrite", body.get("ack_overwrite")) is True
    no_rollback = ack.get("no_auto_rollback", body.get("ack_no_auto_rollback")) is True
    legacy_product = str(body.get("legacy_product") or "").strip() or None
    legacy_ack = ack.get("legacy", body.get("ack_legacy")) is True
    if not overwrite or not no_rollback:
        return errors.json_error(errors.L2_REQUIRED, 422,
                                 "必须确认覆盖目标且不自动回滚")
    if legacy_product and not legacy_ack:
        return errors.json_error(errors.L2_REQUIRED, 422,
                                 "legacy qmt_import 来源必须额外确认")
    try:
        job = request.app.state.qmt_manager.create_deploy(
            str(body.get("conversion_job_id", "")),
            legacy_product=legacy_product, ack_legacy=legacy_ack)
        return {"job_id": job["job_id"], "state": job["state"], "kind": job["kind"],
                "legacy": bool(legacy_product)}
    except QmtServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/deploys/qmt/{job_id}")
async def deploy_status(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.qmt_manager.status(job_id)
    except QmtServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/deploys/qmt/{job_id}/cancel")
async def deploy_cancel(job_id: str, request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        return request.app.state.qmt_manager.cancel(job_id)
    except QmtServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
