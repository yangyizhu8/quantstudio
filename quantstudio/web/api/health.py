"""健康检查与最小认证/SSE 端点。

- ``/api/healthz``：就绪 + 运行模式（fixture / production-readonly）；
- ``/api/auth/ticket``：一次性 SSE ticket（可指定白名单目标）；
- ``/api/events?ticket=&job_id=``：**legacy** 兼容入口（保持 ``event: status`` 线格）；
- ``/api/jobs/{job_id}/events?ticket=``：Job 事件流（progress/log/state + 15s 心跳）。

契约来源：v1.7 §5.2（事件三类/心跳/订阅上限/ring）、§7 端点表（291–292 行）。
"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..core import errors
from ..core.jobs import TERMINAL_STATES
from ..core.logbus import EVENTS_PATH, is_ticket_target, job_events_path
from .. import __version__

router = APIRouter()

SSE_PATH = EVENTS_PATH
JOB_EVENTS_ROUTE = "/api/jobs/{job_id}/events"


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _sse(sub, event: str, payload: dict) -> str:
    seq = sub.next_seq()
    body = dict(payload)
    body["seq"] = seq
    return f"id: {seq}\nevent: {event}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


@router.get("/api/healthz")
async def healthz(request: Request):
    settings = request.app.state.settings
    return {
        "status": "ok",
        "version": __version__,
        "build_present": (settings.dist_dir / "index.html").exists(),
        # 运行模式（供前端 fail-closed）：只有 ProductionReadOnlySettings 带该属性
        "mode": ("production-readonly"
                 if getattr(settings, "production_readonly", False) else "fixture"),
    }


@router.post("/api/auth/ticket")
async def issue_ticket(request: Request, target: str | None = None):
    """用 ``X-Web-Token`` 换取一次性 SSE ticket（默认目标为 legacy ``/api/events``）。"""
    resolved = (target or SSE_PATH).strip()
    if not is_ticket_target(resolved):
        return errors.json_error(errors.FORBIDDEN, 403,
                                 "ticket 目标不在白名单（仅 SSE 路径）")
    tickets = request.app.state.tickets
    ticket = tickets.issue(resolved)
    if ticket is None:
        return errors.json_error(errors.TICKET_POOL_FULL, 429,
                                 "ticket 池已满，请等待过期后再试")
    return {"ticket": ticket, "ttl": tickets.ttl, "target": resolved}


async def _job_event_stream(request: Request, job_id: str, sid: int, sub,
                            snapshot: list, log_path, *, legacy: bool = False):
    """Job 事件流：先 ring 快照，再增量；state 变更即发；终态发 state 后关闭。

    ``legacy=True`` 时保持既有线格（``event: status`` + job 快照），不推送日志，
    但同样经过订阅上限、ticket 与断连清理。
    """
    jobs = request.app.state.jobs
    manager = request.app.state.joblogs
    if legacy:
        deadline = time.monotonic() + 10.0
        try:
            while True:
                job = jobs.get(job_id)
                data = jobs.snapshot(job)
                yield ("event: status\ndata: "
                       + json.dumps(data, ensure_ascii=False) + "\n\n")
                if job.state != "running" or time.monotonic() >= deadline:
                    return
                sub.drain()
                if sub.closed:
                    return
                await asyncio.sleep(0.1)
        finally:
            terminal = False
            try:
                job = jobs.get(job_id)
                terminal = job is not None and job.state in TERMINAL_STATES
            except Exception:  # noqa: BLE001
                terminal = False
            manager.release_and_maybe_drop(job_id, sid, terminal=terminal)

    heartbeat = manager.heartbeat
    last_emit = time.monotonic()
    last_state = None
    job = None
    try:
        for payload in snapshot:
            last_emit = time.monotonic()
            yield _sse(sub, "log", payload)
        while True:
            if sub.closed:
                if sub.close_reason == "shutdown" and job is not None:
                    yield _sse(sub, "state", {"job_id": job_id, "state": job.state,
                                              "terminal": True, "reason": "shutdown"})
                break
            job = jobs.get(job_id)
            if job is not None:
                manager.pump(job_id, log_path)
            for event, payload in sub.drain():
                last_emit = time.monotonic()
                yield _sse(sub, event, payload)
            if sub.closed:
                if sub.close_reason == "shutdown" and job is not None:
                    yield _sse(sub, "state", {"job_id": job_id, "state": job.state,
                                              "terminal": True, "reason": "shutdown"})
                break
            if job is not None and job.state != last_state:
                last_state = job.state
                terminal = job.state in TERMINAL_STATES
                yield _sse(sub, "state", {"job_id": job_id, "state": job.state,
                                          "terminal": terminal})
                if terminal:
                    break
            if time.monotonic() - last_emit >= heartbeat:
                last_emit = time.monotonic()
                yield ": ping\n\n"
            await asyncio.sleep(0.05)
    finally:
        terminal = False
        try:
            job = jobs.get(job_id)
            terminal = job is not None and job.state in TERMINAL_STATES
        except Exception:  # noqa: BLE001
            terminal = False
        manager.release_and_maybe_drop(job_id, sid, terminal=terminal)


async def _serve_job_events(request: Request, job_id: str, target: str, *,
                            legacy: bool):
    jobs = request.app.state.jobs
    job = jobs.get(job_id)
    if job is None:
        return errors.json_error(errors.NOT_FOUND, 404, "job 不存在")
    if not legacy and _production(request):
        return errors.json_error(errors.FORBIDDEN, 403,
                                 "生产只读模式不开放该 SSE 端点")

    manager = request.app.state.joblogs
    reserved = manager.reserve(job_id)          # ① 先判订阅上限（不消耗 ticket）
    if reserved is None:
        return errors.json_error(errors.TOO_MANY_SUBSCRIBERS, 429,
                                 f"该 job 订阅者已达上限 {manager.subscriber_limit}")
    sid, sub, snapshot = reserved
    ticket = request.query_params.get("ticket")
    if not request.app.state.tickets.consume(ticket, target):  # ② 再原子消费 ticket
        manager.release(job_id, sid)
        return errors.json_error(errors.UNAUTHORIZED, 401,
                                 "ticket 缺失、过期、已消费或目标不符")
    return StreamingResponse(
        _job_event_stream(request, job_id, sid, sub, snapshot,
                          job.root / f"{job_id}.log", legacy=legacy),
        media_type="text/event-stream")


@router.get(SSE_PATH)
async def events(request: Request, ticket: str | None = None,
                 job_id: str | None = None):
    """legacy SSE：无 ``job_id`` 时单条 ready（批次 0 契约不变）。"""
    if job_id:
        return await _serve_job_events(request, job_id, SSE_PATH, legacy=True)
    tickets = request.app.state.tickets
    if not tickets.consume(ticket, SSE_PATH):
        return errors.json_error(errors.UNAUTHORIZED, 401,
                                 "ticket 缺失、过期、已消费或目标不符")

    async def _stream():
        payload = json.dumps({"status": "ready", "path": SSE_PATH})
        yield f"event: ready\ndata: {payload}\n\n"

    return StreamingResponse(_stream(), media_type="text/event-stream")


@router.get(JOB_EVENTS_ROUTE)
async def job_events(request: Request, job_id: str, ticket: str | None = None):
    return await _serve_job_events(request, job_id, job_events_path(job_id),
                                   legacy=False)
