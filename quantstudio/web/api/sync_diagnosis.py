"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 鉴权后按请求取一次只读视图。"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from quantstudio.delivery.readonly_diagnosis import diagnose, unavailable

router = APIRouter()


@router.get("/api/sync/diagnosis")
def sync_diagnosis(request: Request):
    headers = {"Cache-Control": "no-store"}
    if request.query_params or request.headers.get("content-length", "0") != "0" or "transfer-encoding" in request.headers:
        return JSONResponse(unavailable("INVALID_REQUEST"), status_code=400, headers=headers)
    try:
        factory = getattr(request.app.state, "sync_diagnosis_factory", None)
        view = diagnose(factory() if factory else None)
        return JSONResponse(view, status_code=503 if view["state"] == "UNAVAILABLE" else 200,
                            headers=headers)
    except Exception:
        return JSONResponse(unavailable("INTERNAL_ERROR"), status_code=503, headers=headers)
