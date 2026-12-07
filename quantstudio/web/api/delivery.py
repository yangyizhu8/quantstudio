"""交付校验（verify-only）Web 只读面路由。

契约正本：`docs/evidence/web-agent/n23-review-fix-20261125/P4-IMPL-PLAN-v1.md`（v2）

**准确表述**：本模块是 verify-only **操作面**，不是「无写操作」——
`POST /verify` 会建作业、`POST /{id}/cancel` 会改控制状态，这些是**授权运行时写入**。
被验证的交付包、数据库文件、既有报告**一律不可变**。

无 export / import 端点（明确延后）。
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import errors
from ..services.delivery_svc import DeliveryError

router = APIRouter()


def _guard(request: Request, *, confirm: bool = False):
    return None


@router.get("/api/deliveries/info")
async def info(request: Request):
    """只读读数。可信根未配置时**不建任何目录**，返回 verify_available=false。"""
    try:
        return request.app.state.delivery_manager.info()
    except DeliveryError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.post("/api/deliveries/verify")
async def verify(request: Request):
    """**接收**校验任务（不是判定）。响应里没有 ok。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是 JSON")
    if not isinstance(body, dict):
        return errors.json_error(errors.VALIDATION, 422, "请求体必须是对象")
    allowed = {"package_dir"}
    unknown = sorted(k for k in body if k not in allowed)
    if unknown:
        return errors.json_error(errors.VALIDATION, 422,
                                 "不支持的字段：" + "、".join(unknown),
                                 extra={"unknown": unknown})
    pkg = body.get("package_dir")
    if not isinstance(pkg, str) or not pkg.strip():
        return errors.json_error(errors.VALIDATION, 422,
                                 "package_dir 不能为空",
                                 extra={"field": "package_dir"})
    try:
        return request.app.state.delivery_manager.start(pkg.strip())
    except DeliveryError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/deliveries/{job_id}")
async def job_status(job_id: str, request: Request):
    try:
        return request.app.state.delivery_manager.status(job_id)
    except DeliveryError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/deliveries/{job_id}/report")
async def job_report(job_id: str, request: Request):
    """**终态**报告。未终态 409 NOT_FINISHED；未知 404。"""
    try:
        return request.app.state.delivery_manager.report(job_id)
    except DeliveryError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/deliveries/{job_id}/report/download")
async def job_report_download(job_id: str, request: Request):
    """报告文件下载。响应头带 `X-Artifact-Sha256`（**不要求客户端回传校验**）。

    摘要针对**实际发送的那份字节**；路径只由受控 job_id 解析，不接受任意路径。
    """
    from fastapi.responses import Response

    try:
        data, sha = request.app.state.delivery_manager.report_bytes(job_id)
    except DeliveryError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
    return Response(content=data, media_type="application/json",
                    headers={"X-Artifact-Sha256": sha,
                             "Content-Disposition":
                                 f'attachment; filename="delivery-report-{job_id}.json"'})


@router.post("/api/deliveries/{job_id}/cancel")
async def job_cancel(job_id: str, request: Request):
    """协作式取消：只改作业控制状态，**不改交付物**；未确认退出不谎报停止。"""
    try:
        return request.app.state.delivery_manager.cancel(job_id)
    except DeliveryError as exc:
        return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)
