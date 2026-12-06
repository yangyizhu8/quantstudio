"""M2 回测 / 结果 / K 线 API（仅 coexistence=True；生产只读 403）。"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from ..core import errors
from ..services.backtest_svc import (BacktestServiceError, STRATEGY_ROOTS,
                                     validate_strategy)

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request, *, confirm: bool = False):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止回测/结果操作")
    if confirm and not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403,
                                 "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/backtests/strategies")
async def list_strategies(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    items = []
    for root in STRATEGY_ROOTS:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.py")):
            try:
                p, digest = validate_strategy(path)
            except BacktestServiceError:
                continue
            items.append({"path": str(p), "name": p.name, "sha256": digest})
    return {"strategies": items[:500]}


@router.post("/api/backtests")
async def create_backtest(request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    if body.get("coexistence") is False:
        return errors.json_error(errors.VALIDATION, 422,
                                 "Web 不允许 coexistence=False")
    try:
        job = request.app.state.backtest_manager.create(
            strategy=body.get("strategy", ""), start=body.get("start", ""),
            end=body.get("end", ""), capital=float(body.get("capital", 100000)),
            coexistence=body.get("coexistence"))
        return {"job_id": job["job_id"], "state": job["state"]}
    except BacktestServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
    except (TypeError, ValueError):
        return errors.json_error(errors.VALIDATION, 422, "capital 必须是数字")


@router.get("/api/backtests/{job_id}")
async def backtest_status(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.backtest_manager.status(job_id)
    except BacktestServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/backtests/{job_id}/data")
async def backtest_data(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.backtest_manager.data(job_id)
    except BacktestServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/backtests/{job_id}/kline")
async def backtest_kline(job_id: str, request: Request, start: str | None = None,
                         end: str | None = None, code: str | None = None):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.backtest_manager.kline(job_id, start=start, end=end,
                                                        code=code)
    except BacktestServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/backtests/{job_id}/download/{name:path}")
async def backtest_download(job_id: str, name: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        path, digest = request.app.state.backtest_manager.download(job_id, name)
    except BacktestServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
    return FileResponse(path, filename=path.name,
                        headers={"X-Artifact-Sha256": digest})


@router.post("/api/backtests/{job_id}/cancel")
async def backtest_cancel(job_id: str, request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        return request.app.state.backtest_manager.cancel(job_id)
    except BacktestServiceError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
