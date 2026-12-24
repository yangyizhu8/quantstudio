"""P3 PTrade 部署 API（仅 quickmode；production-readonly 全 403）。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..services.ptrade_deploy_svc import PTradeDeployError

router = APIRouter()


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _confirmed(request: Request) -> bool:
    return request.headers.get("x-confirm", "").strip().lower() in ("1", "true", "yes", "confirm")


def _guard(request: Request, *, confirm: bool = False):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403, "生产只读模式禁止 PTrade 部署")
    if confirm and not _confirmed(request):
        return errors.json_error(errors.X_CONFIRM_REQUIRED, 403,
                                 "危险操作必须提供 X-Confirm")
    return None


@router.get("/api/deploys/ptrade/products")
async def products(request: Request):
    denied = _guard(request)
    if denied:
        return denied
    return {"products": request.app.state.ptrade_deploy_manager.list_products()}


@router.post("/api/deploys/ptrade")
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
    if "managed_task" in body:
        from quantstudio.core.job_contract import http_status
        from quantstudio.ptrade_deploy import managed_consumer as managed
        action = body.get("action")
        required = {"inspect": set(), "ack_degraded": {"event_id"}, "deploy": {"ack", "confirm_managed"}}
        if (not isinstance(action, str) or action not in required
                or set(body) != {"managed_task", "action"} | required[action]
                or not isinstance(body["managed_task"], str)
                or (action == "ack_degraded" and not isinstance(body["event_id"], str))):
            return errors.json_error(errors.VALIDATION, 422, "受管请求字段非法")
        if action == "deploy":
            ack = body["ack"]
            if (body["confirm_managed"] is not True or not isinstance(ack, dict)
                    or set(ack) != {"overwrite", "archive", "no_auto_rollback"}
                    or not all(value is True for value in ack.values())):
                return errors.json_error(errors.L2_REQUIRED, 422, "必须明确确认三项风险")
        result = managed.inspect_task(body["managed_task"], "web", body.get("event_id"))
        if isinstance(result, dict):
            return errors.json_error(result["code"], http_status(result["code"]),
                                     result["message"], extra=result["detail"])
        if action == "inspect":
            return result.detail
        try:
            job = request.app.state.ptrade_deploy_manager.create(
                product_path=str(result.source), profile=result.task["profile"],
                keep_versions=result.task["keep_versions"], verified=result)
            return {key: job[key] for key in ("job_id", "kind", "state")}
        except PTradeDeployError as exc:
            return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
        except Exception:
            return errors.json_error(managed.INVALID, http_status(managed.INVALID), "受管复核失败")
    # P3-5 L2：结构可检查性优先——ack 若存在必须是对象
    ack = body.get("ack")
    if ack is not None and not isinstance(ack, dict):
        return errors.json_error(errors.VALIDATION, 422, "ack 必须是对象",
                                 extra={"field": "ack"})
    ack = ack or {}
    # P3-5 L3：三键必须是**真正的布尔 true**；缺失/false ⇒ L2_REQUIRED，类型非法 ⇒ VALIDATION
    for key in ("overwrite", "archive", "no_auto_rollback"):
        val = ack.get(key, body.get(f"ack_{key}"))
        if val is None or val is False:
            return errors.json_error(errors.L2_REQUIRED, 422,
                                     "必须确认覆盖、归档且不自动回滚",
                                     extra={"missing": key})
        if not isinstance(val, bool) or val is not True:
            return errors.json_error(errors.VALIDATION, 422,
                                     f"ack.{key} 必须是布尔 true",
                                     extra={"field": f"ack.{key}"})
    # P3-5 L4：未知字段一律拒绝（等价 extra="forbid"），并点名以便排错
    allowed = {"product_path", "profile", "keep_versions", "ack",
               "ack_overwrite", "ack_archive", "ack_no_auto_rollback"}
    unknown = sorted(k for k in body if k not in allowed)
    if unknown:
        return errors.json_error(errors.VALIDATION, 422,
                                 "不支持的字段：" + "、".join(unknown),
                                 extra={"unknown": unknown})
    raw_path = body.get("product_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return errors.json_error(errors.VALIDATION, 422,
                                 "product_path 必须是非空字符串",
                                 extra={"field": "product_path"})
    if not isinstance(body.get("profile", "daily_eod_1450"), str):
        return errors.json_error(errors.VALIDATION, 422,
                                 "profile 必须是字符串",
                                 extra={"field": "profile"})
    kv = body.get("keep_versions")
    if kv is not None:
        # 布尔是 int 的子类、浮点/字符串不得被 int() 悄悄转换
        if isinstance(kv, bool) or not isinstance(kv, int):
            return errors.json_error(errors.VALIDATION, 422,
                                     "keep_versions 必须是整数或 null",
                                     extra={"field": "keep_versions"})
        if kv not in (5, 10):
            return errors.json_error(errors.VALIDATION, 422,
                                     "keep_versions 仅允许 null/10/5")
    try:
        job = request.app.state.ptrade_deploy_manager.create(
            product_path=raw_path,
            profile=body.get("profile", "daily_eod_1450"),
            keep_versions=kv)
        return {"job_id": job["job_id"], "kind": job["kind"], "state": job["state"]}
    except PTradeDeployError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/deploys/ptrade/{job_id}")
async def status(job_id: str, request: Request):
    denied = _guard(request)
    if denied:
        return denied
    try:
        return request.app.state.ptrade_deploy_manager.status(job_id)
    except PTradeDeployError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/deploys/ptrade/{job_id}/resolve")
async def resolve(job_id: str, request: Request):
    """人工检查解除（丙项）。只接受 job_id；不收路径。"""
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    if not isinstance(body, dict):
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是对象")
    allowed = {"disposition", "by", "basis", "before_snapshot_sha256", "confirm"}
    unknown = sorted(k for k in body if k not in allowed)
    if unknown:
        return errors.json_error(errors.VALIDATION, 422,
                                 "不支持的字段：" + "、".join(unknown),
                                 extra={"unknown": unknown})
    # 结构校验必须先于读记录（否则缺字段会先落到 404，掩盖 422）
    if body.get("confirm") is not True:
        return errors.json_error(errors.VALIDATION, 422,
                                 "必须显式确认（confirm=true）",
                                 extra={"field": "confirm"})
    if body.get("disposition") not in ("keep_and_fix",):
        return errors.json_error(errors.VALIDATION, 422,
                                 "本版仅支持处置方式 keep_and_fix",
                                 extra={"field": "disposition",
                                        "supported": ["keep_and_fix"]})
    try:
        return request.app.state.ptrade_deploy_manager.resolve(
            job_id,
            disposition=body.get("disposition"),
            by=body.get("by"),
            basis=body.get("basis"),
            before_snapshot_sha256=body.get("before_snapshot_sha256"),
            confirm=body.get("confirm"))
    except PTradeDeployError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/deploys/ptrade/{job_id}/cancel")
async def cancel(job_id: str, request: Request):
    denied = _guard(request, confirm=True)
    if denied:
        return denied
    try:
        return request.app.state.ptrade_deploy_manager.cancel(job_id)
    except PTradeDeployError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
