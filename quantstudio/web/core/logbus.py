"""日志总线：全局 ring buffer + 订阅队列 + SSE 目标路径常量（v1.7 §5.2/§5.3）。

契约数值（唯一来源 v1.7 §5.2 第 188/202/207 行）：
- 全局 ring **2000** 行；日志流订阅者上限 **2**；每订阅者队列 **256** 条；
- 心跳 **15 s** comment ping；**60 s** 无消费清理兜底；队列满 **立即断开**该订阅者（绝不阻塞写方）。

并发纪律：
- 每个订阅者的 push/drain/close/序号全部在同一把锁内（生产线程与事件循环线程并发安全）；
- 空闲清理由独立守护线程按 ``purge_interval`` 周期执行，**不依赖新的 subscribe 请求**；
- 心跳不算消费（不刷新 ``last_active``），只有 ``drain()`` 刷新。
"""
from __future__ import annotations

import collections
import logging
import threading
import time

# ---- SSE 路径与 ticket 目标白名单 ----
EVENTS_PATH = "/api/events"                 # legacy：?job_id=
LOGS_STREAM_PATH = "/api/logs/stream"       # 全局日志流
JOB_EVENTS_PREFIX = "/api/jobs/"
JOB_EVENTS_SUFFIX = "/events"

GLOBAL_RING_SIZE = 2000
QUEUE_CAPACITY = 256
GLOBAL_SUBSCRIBER_LIMIT = 2
HEARTBEAT_SECONDS = 15.0
IDLE_TIMEOUT_SECONDS = 60.0
PURGE_INTERVAL_SECONDS = 1.0


def job_events_path(job_id: str) -> str:
    return f"{JOB_EVENTS_PREFIX}{job_id}{JOB_EVENTS_SUFFIX}"


def is_job_events_path(path: str) -> bool:
    return (path.startswith(JOB_EVENTS_PREFIX) and path.endswith(JOB_EVENTS_SUFFIX)
            and len(path) > len(JOB_EVENTS_PREFIX) + len(JOB_EVENTS_SUFFIX))


def is_ticket_target(path: str) -> bool:
    """ticket 只允许绑定这三个 SSE 目标（不得绑定普通 REST 路径）。"""
    return path in (EVENTS_PATH, LOGS_STREAM_PATH) or is_job_events_path(path)


class Subscriber:
    """单个 SSE 订阅者：有界队列 + 单调序号 + 关闭原因（全部加锁）。"""

    def __init__(self, limit: int = QUEUE_CAPACITY):
        self.limit = int(limit)
        self._items: collections.deque = collections.deque()
        self._seq = 0
        self._closed = False
        self._close_reason: str | None = None
        self._last_active = time.monotonic()
        self._lock = threading.Lock()

    # ---- 状态读取（加锁） ----
    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def close_reason(self) -> str | None:
        with self._lock:
            return self._close_reason

    @property
    def items(self) -> list:
        with self._lock:
            return list(self._items)

    @property
    def last_active(self) -> float:
        with self._lock:
            return self._last_active

    def idle_seconds(self, now: float | None = None) -> float:
        with self._lock:
            return (now if now is not None else time.monotonic()) - self._last_active

    def next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    # ---- 生产/消费 ----
    def push(self, event: str, payload: dict) -> None:
        """入队；满则立即关闭该订阅者（不阻塞写方、不静默丢行后继续）。"""
        with self._lock:
            if self._closed:
                return
            if len(self._items) >= self.limit:
                self._closed = True
                self._close_reason = "queue_overflow"
                self._items.clear()
                return
            self._items.append((event, payload))

    def drain(self) -> list[tuple[str, dict]]:
        """取走全部待发事件；**仅在实际取到事件时**刷新 idle 计时（心跳不算消费）。"""
        with self._lock:
            out = list(self._items)
            self._items.clear()
            if out:
                self._last_active = time.monotonic()
            return out

    def close(self, reason: str) -> None:
        with self._lock:
            if self._closed and self._close_reason is not None:
                return
            self._closed = True
            self._close_reason = reason
            self._items.clear()


class LogBus:
    """全局日志总线：ring buffer + 订阅表（线程安全 + 周期清理）。"""

    def __init__(self, ring_size: int = GLOBAL_RING_SIZE,
                 queue_capacity: int = QUEUE_CAPACITY,
                 subscriber_limit: int = GLOBAL_SUBSCRIBER_LIMIT,
                 heartbeat: float = HEARTBEAT_SECONDS,
                 idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 purge_interval: float = PURGE_INTERVAL_SECONDS):
        self.ring_size = int(ring_size)
        self.queue_capacity = int(queue_capacity)
        self.subscriber_limit = int(subscriber_limit)
        self.heartbeat = float(heartbeat)
        self.idle_timeout = float(idle_timeout)
        self.purge_interval = float(purge_interval)
        self._ring: collections.deque = collections.deque(maxlen=self.ring_size)
        self._subs: dict[int, Subscriber] = {}
        self._next_id = 0
        self._lock = threading.Lock()
        self._closed = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- 写入方 ----
    def publish(self, record: dict) -> None:
        with self._lock:
            if self._closed:
                return
            self._ring.append(record)
            subs = list(self._subs.values())
        for sub in subs:
            sub.push("log", dict(record))
        with self._lock:
            self._purge_closed_locked()

    # ---- 订阅方 ----
    def reserve(self) -> tuple[int, Subscriber, list[dict]] | None:
        """占位 + 取 ring 快照（原子）；超限返回 None（不消耗任何 ticket）。"""
        self._ensure_maintenance()
        with self._lock:
            self.purge_idle_locked()
            if len(self._subs) >= self.subscriber_limit:
                return None
            sub = Subscriber(self.queue_capacity)
            sid = self._next_id
            self._next_id += 1
            self._subs[sid] = sub
            return sid, sub, list(self._ring)

    def release(self, sid: int) -> None:
        with self._lock:
            self._subs.pop(sid, None)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def purge_idle(self) -> int:
        """清理已关闭 / 超时未消费的订阅者；返回清理数量（可由任一线程调用）。"""
        with self._lock:
            return self.purge_idle_locked()

    def close(self, reason: str = "shutdown") -> None:
        self._stop.set()
        with self._lock:
            self._closed = True
            subs = list(self._subs.values())
            self._subs.clear()
        for sub in subs:
            sub.close(reason)

    # ---- 内部 ----
    def purge_idle_locked(self) -> int:
        now = time.monotonic()
        doomed = [sid for sid, s in self._subs.items()
                  if s.closed or s.idle_seconds(now) > self.idle_timeout]
        for sid in doomed:
            sub = self._subs.pop(sid, None)
            if sub is not None and not sub.closed:
                sub.close("idle_timeout")     # 让生成器观察到关闭并结束
        return len(doomed)

    def _purge_closed_locked(self) -> None:
        for sid in [k for k, s in self._subs.items() if s.closed]:
            self._subs.pop(sid, None)

    def _ensure_maintenance(self) -> None:
        if self._thread is not None or self._closed:
            return
        with self._lock:
            if self._thread is not None or self._closed:
                return
            t = threading.Thread(target=self._maintenance_loop,
                                 name="qs-logbus-purge", daemon=True)
            self._thread = t
            t.start()

    def _maintenance_loop(self) -> None:
        while not self._stop.wait(self.purge_interval):
            try:
                self.purge_idle()
            except Exception:  # noqa: BLE001 - 兜底清理绝不影响业务
                pass


class LogBusHandler(logging.Handler):
    """把应用 logger 的记录投递到 LogBus（ring + 订阅队列）。

    handler 级别取 **DEBUG**：否则 ``?level=DEBUG`` 永远拿不到真实 logger 的 DEBUG 记录。
    是否产出 DEBUG 仍由各 logger 自身级别决定（本类不改任何 logger 级别）。
    """

    def __init__(self, bus: LogBus, level: int = logging.DEBUG):
        super().__init__(level=level)
        self.bus = bus
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D102
        try:
            self.bus.publish({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
                "level": record.levelname,
                "logger": record.name,
                "line": self.format(record),
            })
        except Exception:  # noqa: BLE001 - 日志路径绝不影响业务
            pass
