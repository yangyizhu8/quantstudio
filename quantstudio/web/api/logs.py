"""全局日志流：``GET /api/logs/stream``（v1.7 §5.2/§5.3）。

- 仅发送 ``log`` 事件（不发送 ``state`` / ``progress``）；
- 订阅者上限 2、ring 2000 行、每订阅者队列 256（满即断开）、15s 心跳、60s 无消费清理；
- 生产只读模式默认 **403**（不扩大已复核窗口的暴露面）。
"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..core import errors
from ..core.logbus import LOGS_STREAM_PATH

router = APIRouter()

LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
DEFAULT_LEVEL = "INFO"
DEFAULT_TAIL = 0          # 0 = 不带历史快照；显式 ?tail=N 才回放最近 N 行


def _production(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "production_readonly", False))


def _sse(sub, event: str, payload: dict) -> str:
    seq = sub.next_seq()
    body = dict(payload)
    body["seq"] = seq
    return f"id: {seq}\nevent: {event}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


def build_log_stream(bus, sid: int, sub, snapshot: list, threshold: int):
    """构造全局日志流生成器（仅 ``log`` 事件 + 心跳；退出时释放订阅）。"""

    async def _stream():
        heartbeat = bus.heartbeat
        last_emit = time.monotonic()
        try:
            for record in snapshot:
                if LEVELS.get(record.get("level", "INFO"), 20) >= threshold:
                    last_emit = time.monotonic()
                    yield _sse(sub, "log", record)
            while True:
                for event, payload in sub.drain():
                    if LEVELS.get(payload.get("level", "INFO"), 20) >= threshold:
                        last_emit = time.monotonic()
                        yield _sse(sub, event, payload)
                if sub.closed:
                    break
                if time.monotonic() - last_emit >= heartbeat:
                    last_emit = time.monotonic()
                    yield ": ping\n\n"
                await asyncio.sleep(0.05)
        finally:
            bus.release(sid)

    return _stream()


@router.get(LOGS_STREAM_PATH)
async def logs_stream(request: Request, ticket: str | None = None,
                      level: str = DEFAULT_LEVEL, tail: int = DEFAULT_TAIL):
    if _production(request):
        return errors.json_error(errors.FORBIDDEN, 403,
                                 "生产只读模式不开放日志流")
    lvl = (level or DEFAULT_LEVEL).upper()
    if lvl not in LEVELS:
        return errors.json_error(errors.VALIDATION, 422,
                                 "level 仅允许 DEBUG/INFO/WARNING/ERROR")
    threshold = LEVELS[lvl]

    bus = request.app.state.logbus
    reserved = bus.reserve()                 # ① 先判订阅上限（不消耗 ticket）
    if reserved is None:
        return errors.json_error(errors.TOO_MANY_SUBSCRIBERS, 429,
                                 f"日志流订阅者已达上限 {bus.subscriber_limit}")
    sid, sub, ring = reserved
    if not request.app.state.tickets.consume(ticket, LOGS_STREAM_PATH):  # ② 再消费
        bus.release(sid)
        return errors.json_error(errors.UNAUTHORIZED, 401,
                                 "ticket 缺失、过期、已消费或目标不符")

    try:
        want = int(tail)
    except (TypeError, ValueError):
        want = DEFAULT_TAIL
    want = max(0, min(want, bus.ring_size))
    snapshot = ring[-want:] if want else []

    return StreamingResponse(build_log_stream(bus, sid, sub, snapshot, threshold),
                             media_type="text/event-stream")
