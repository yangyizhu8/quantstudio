"""P2 PTrade 转换 API（仅转换；production-readonly 全 403）。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..services.ptrade_convert_svc import PTradeConvertError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request, *, confirm: bool = False):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止 PTrade 转换")
    if confirm and not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403,
                                 "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/converts/ptrade/strategies")
async def strategies(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    return {"strategies": request.app.state.ptrade_convert_manager.list_strategies()}


@router.post("/api/converts/ptrade")
async def create(request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    if not isinstance(body, dict):
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是对象")
    if body.get("coexistence") is False:
        return errors.json_error(errors.VALIDATION, 422, "Web 不允许 coexistence=False")
    ack = body.get("ack") if isinstance(body.get("ack"), dict) else {}
    smoke = body.get("smoke") is True or body.get("run_smoke") is True
    if ack.get("write_output", body.get("ack_write_output")) is not True:
        return errors.json_error(errors.L2_REQUIRED, 422, "必须确认写入转换输出目录")
    if smoke and ack.get("stop_collection", body.get("ack_stop_collection")) is not True:
        return errors.json_error(errors.L2_REQUIRED, 422, "smoke 必须确认停止采集且不自动恢复")
    try:
        job = request.app.state.ptrade_convert_manager.create(
            strategy=str(body.get("strategy", "")),
            start=str(body.get("start", "")), end=str(body.get("end", "")),
            smoke=smoke, db_path=body.get("db_path"),
            exclude_bse=body.get("exclude_bse") is True,
            etf_pool_start_date=body.get("etf_pool_start_date"),
            engine_profile=body.get("engine_profile"))
        return {"job_id": job["job_id"], "kind": job["kind"],
                "state": job["state"], "report_status": None}
    except PTradeConvertError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/converts/ptrade/{job_id}")
async def status(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.ptrade_convert_manager.status(job_id)
    except PTradeConvertError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/converts/ptrade/{job_id}/cancel")
async def cancel(job_id: str, request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        return request.app.state.ptrade_convert_manager.cancel(job_id)
    except PTradeConvertError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
