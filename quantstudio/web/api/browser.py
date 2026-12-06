"""数据浏览 API（M0 批次 2）。

- ``GET  /api/browser/tables`` → 表清单
- ``POST /api/browser/query``  → 只读查询（统一钳制 5000 行）
两者均经 token 中间件；错误按 §5.4/§5.5 分类。
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..core import errors
from ..core.db import WebDbError
from ..services import browser_svc

router = APIRouter()


class QueryRequest(BaseModel):
    sql: str


def _handle(exc: WebDbError):
    return errors.json_error(exc.code, exc.status, exc.message, extra=exc.detail)


@router.get("/api/browser/tables")
async def tables(request: Request):
    executor = request.app.state.executor
    try:
        tables = browser_svc.table_catalog(executor)
    except WebDbError as exc:
        return _handle(exc)
    return {"tables": tables}


@router.post("/api/browser/query")
async def query(request: Request, payload: QueryRequest):
    executor = request.app.state.executor
    try:
        result = browser_svc.run_query(executor, payload.sql)
    except WebDbError as exc:
        return _handle(exc)
    return result
