"""每 Job 日志通道：文件 tail → ring（1000 行）+ 订阅队列（v1.7 §5.2）。

契约：每 job 订阅者 ≤8；ring ≤1000 行；每订阅者队列 256（满即断开，不阻塞写方）。
日志来源为 `jobs/<job_id>.log`（父进程 Popen 重定向写入），本模块只读。

并发纪律：
- ``pump()`` 以每通道 ``pump_lock`` 串行化，多个订阅者同时读同一 offset 不会重复发布；
- 空闲清理由守护线程周期执行，**不依赖新的 subscribe 请求**；
- ``release_and_maybe_drop()`` 在"删通道"前持锁复核，避免误删刚建立的新订阅。
"""
from __future__ import annotations

import collections
import threading
import time
from pathlib import Path

from .logbus import PURGE_INTERVAL_SECONDS, QUEUE_CAPACITY, Subscriber

JOB_RING_SIZE = 1000
JOB_SUBSCRIBER_LIMIT = 8


class JobLogChannel:
    """单 job 的 ring + 订阅表。"""

    def __init__(self, job_id: str, ring_size: int = JOB_RING_SIZE,
                 queue_capacity: int = QUEUE_CAPACITY,
                 subscriber_limit: int = JOB_SUBSCRIBER_LIMIT):
        self.job_id = job_id
        self.ring: collections.deque = collections.deque(maxlen=int(ring_size))
        self.subs: dict[int, Subscriber] = {}
        self.next_sid = 0
        self.queue_capacity = int(queue_capacity)
        self.subscriber_limit = int(subscriber_limit)
        self.offset = 0
        self.partial = b""
        self.lock = threading.Lock()
        self.pump_lock = threading.Lock()

    def publish_line(self, line: str) -> None:
        payload = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "job_id": self.job_id,
                   "stream": "stdout", "line": line}
        with self.lock:
            self.ring.append(payload)
            subs = list(self.subs.values())
        for sub in subs:
            sub.push("log", dict(payload))
        with self.lock:
            self._purge_closed_locked()

    def _purge_closed_locked(self) -> None:
        for sid in [k for k, s in self.subs.items() if s.closed]:
            self.subs.pop(sid, None)


class JobLogManager:
    """job → 通道的管理器；顺带负责文件增量读取、空闲清理与通道回收。"""

    def __init__(self, ring_size: int = JOB_RING_SIZE,
                 queue_capacity: int = QUEUE_CAPACITY,
                 subscriber_limit: int = JOB_SUBSCRIBER_LIMIT,
                 idle_timeout: float = 60.0,
                 heartbeat: float = 15.0,
                 purge_interval: float = PURGE_INTERVAL_SECONDS):
        self.ring_size = int(ring_size)
        self.queue_capacity = int(queue_capacity)
        self.subscriber_limit = int(subscriber_limit)
        self.idle_timeout = float(idle_timeout)
        self.heartbeat = float(heartbeat)
        self.purge_interval = float(purge_interval)
        self._channels: dict[str, JobLogChannel] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- 通道 ----
    def channel(self, job_id: str) -> JobLogChannel:
        with self._lock:
            ch = self._channels.get(job_id)
            if ch is None:
                ch = JobLogChannel(job_id, self.ring_size, self.queue_capacity,
                                   self.subscriber_limit)
                self._channels[job_id] = ch
            return ch

    def reserve(self, job_id: str) -> tuple[int, Subscriber, list[dict]] | None:
        """占位 + ring 快照（原子）；达订阅上限返回 None（不消耗 ticket）。"""
        self._ensure_maintenance()
        ch = self.channel(job_id)
        with ch.lock:
            self._purge_idle_locked(ch)
            if len(ch.subs) >= ch.subscriber_limit:
                return None
            sub = Subscriber(ch.queue_capacity)
            sid = ch.next_sid
            ch.next_sid += 1
            ch.subs[sid] = sub
            return sid, sub, list(ch.ring)

    def release(self, job_id: str, sid: int) -> None:
        with self._lock:
            ch = self._channels.get(job_id)
        if ch is None:
            return
        with ch.lock:
            ch.subs.pop(sid, None)

    def subscriber_count(self, job_id: str) -> int:
        with self._lock:
            ch = self._channels.get(job_id)
        if ch is None:
            return 0
        with ch.lock:
            return len(ch.subs)

    def publish(self, job_id: str, event: str, payload: dict) -> None:
        ch = self.channel(job_id)
        with ch.lock:
            if event == "log":
                ch.ring.append(payload)
            subs = list(ch.subs.values())
        for sub in subs:
            sub.push(event, dict(payload))
        with ch.lock:
            ch._purge_closed_locked()

    # ---- 文件 tail（每通道串行）----
    def pump(self, job_id: str, log_path: Path) -> None:
        """读取 `log_path` 的新增内容并按行发布。只读，不创建文件。"""
        ch = self.channel(job_id)
        with ch.pump_lock:                      # 并发订阅者共享同一 offset，串行化
            with ch.lock:
                offset, partial = ch.offset, ch.partial
            try:
                with open(log_path, "rb") as fh:
                    fh.seek(offset)
                    data = fh.read()
            except (FileNotFoundError, PermissionError, OSError):
                return
            if not data:
                return
            buf = partial + data
            lines = buf.split(b"\n")
            tail = lines.pop()
            with ch.lock:
                ch.offset = offset + len(data)
                ch.partial = tail
            for raw in lines:
                line = raw.decode("utf-8", "replace")
                if line.endswith("\r"):
                    line = line[:-1]
                self.publish_line(job_id, line)

    def publish_line(self, job_id: str, line: str) -> None:
        self.channel(job_id).publish_line(line)

    # ---- 清理 ----
    def purge_idle(self) -> int:
        """清理全部通道中已关闭 / 超时未消费的订阅者；返回清理数量。"""
        with self._lock:
            channels = list(self._channels.values())
        removed = 0
        for ch in channels:
            with ch.lock:
                removed += self._purge_idle_locked(ch)
        return removed

    def release_and_maybe_drop(self, job_id: str, sid: int, *, terminal: bool) -> None:
        """释放订阅；仅在"终态 + 确实无订阅者"时回收通道（删除前持锁复核）。"""
        with self._lock:
            ch = self._channels.get(job_id)
        if ch is None:
            return
        with ch.lock:                            # 与 reserve() 的 ch.lock 互斥
            ch.subs.pop(sid, None)
            empty = not ch.subs
        if not (terminal and empty):
            return
        with self._lock:
            with ch.lock:                        # 复核：期间可能有新订阅者建立
                if ch.subs or self._channels.get(job_id) is not ch:
                    return
                self._channels.pop(job_id, None)

    def close_all(self, reason: str = "shutdown") -> None:
        self._stop.set()
        with self._lock:
            channels = list(self._channels.values())
        for ch in channels:
            with ch.lock:
                subs = list(ch.subs.values())
            for sub in subs:
                sub.close(reason)
        with self._lock:
            self._channels.clear()

    def channel_count(self) -> int:
        with self._lock:
            return len(self._channels)

    # ---- 内部 ----
    def _purge_idle_locked(self, ch: JobLogChannel) -> int:
        now = time.monotonic()
        doomed = [sid for sid, s in ch.subs.items()
                  if s.closed or s.idle_seconds(now) > self.idle_timeout]
        for sid in doomed:
            sub = ch.subs.pop(sid, None)
            if sub is not None and not sub.closed:
                sub.close("idle_timeout")     # 让生成器观察到关闭并结束
        return len(doomed)

    def _ensure_maintenance(self) -> None:
        if self._thread is not None:
            return
        with self._lock:
            if self._thread is not None or self._stop.is_set():
                return
            t = threading.Thread(target=self._maintenance_loop,
                                 name="qs-joblog-purge", daemon=True)
            self._thread = t
            t.start()

    def _maintenance_loop(self) -> None:
        while not self._stop.wait(self.purge_interval):
            try:
                self.purge_idle()
            except Exception:  # noqa: BLE001
                pass
