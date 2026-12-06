"""P0 统一三层锁协议：L0 全局数据写锁 → L1 域输出锁 → L2 manifest 短锁。

设计约束：
- 固定加锁顺序 L0(0) → L1(1) → L2(2)，反向/乱序直接结构化拒绝；
- L0 复用 quantstudio.pipeline.snapshot_lock 的 CAS/审计/自愈，不裸删锁文件；
- L1/L2 使用 OS 级文件锁（filelock），进程异常退出由 OS 释放，不产生“陈锁需手删”；
- CLI/GUI/Web 共用本模块；Web 子进程同样持锁，父进程只读状态。
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Iterable, Optional

from filelock import FileLock, Timeout

REPO = Path(__file__).resolve().parents[2]
LOCK_ROOT_ENV = "QS_LOCK_SCOPE_ROOT"


class LockLevel(IntEnum):
    L0 = 0
    L1 = 1
    L2 = 2


class LockScopeError(RuntimeError):
    def __init__(self, code: str, message: str, *, level=None, name=None,
                 timeout=None, holder=None, detail=None):
        super().__init__(message)
        self.code = code
        self.level = level
        self.name = name
        self.timeout = timeout
        self.holder = holder
        self.detail = detail or {}


class LockOrderError(LockScopeError):
    pass


class LockTimeoutError(LockScopeError):
    pass


@dataclass
class LockRequest:
    level: LockLevel
    name: str


@dataclass
class _Held:
    level: LockLevel
    name: str
    depth: int
    lock: object = None          # snapshot_lock.WriteLock or filelock.FileLock
    path: Optional[Path] = None


class LockHandle(AbstractContextManager):
    def __init__(self, scope: "LockScope", request: LockRequest):
        self.scope = scope
        self.request = request
        self._released = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False

    def release(self):
        if not self._released:
            self.scope.release(self.request.level, self.request.name)
            self._released = True


class MultiLockHandle(AbstractContextManager):
    def __init__(self, scope: "LockScope", requests: Iterable[LockRequest]):
        self.scope = scope
        self.requests = list(requests)
        self.handles: list[LockHandle] = []

    def __enter__(self):
        for req in self.requests:
            self.handles.append(self.scope.acquire(req.level, req.name))
        return self

    def __exit__(self, exc_type, exc, tb):
        # 逆序释放（L2 → L1 → L0）
        while self.handles:
            self.handles.pop().release()
        return False


class LockScope:
    """线程内可重入、跨进程互斥的三层锁。"""

    def __init__(self, lock_root: Path | str | None = None, *,
                 default_timeout: float = 30.0, l0_task_id: str = "p0_lock_scope"):
        env = os.environ.get(LOCK_ROOT_ENV)
        self.lock_root = Path(lock_root or env or (REPO / "output" / ".locks"))
        self.default_timeout = float(default_timeout)
        self.l0_task_id = l0_task_id
        self._local = threading.local()

    # ---------- internal ----------
    def _state(self):
        if not hasattr(self._local, "stack"):
            self._local.stack = []      # list[(LockLevel, name)]
            self._local.held = {}       # key -> _Held
        return self._local.stack, self._local.held

    @staticmethod
    def _key(level: LockLevel, name: str):
        return (LockLevel(level), str(name))

    @staticmethod
    def _safe_name(name: str) -> str:
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name)).strip("._")[:40] or "lock"
        return f"{slug}-{hashlib.sha1(str(name).encode('utf-8')).hexdigest()[:10]}"

    def lock_path(self, level: LockLevel, name: str) -> Path:
        level = LockLevel(level)
        if level == LockLevel.L0:
            raise ValueError("L0 使用 snapshot_lock，不暴露独立 lock_path")
        return self.lock_root / f"{level.name.lower()}-{self._safe_name(name)}.lock"

    # ---------- acquire / release ----------
    def acquire(self, level: LockLevel | int, name: str,
                timeout: float | None = None) -> LockHandle:
        level = LockLevel(level)
        timeout = self.default_timeout if timeout is None else float(timeout)
        stack, held = self._state()
        key = self._key(level, name)
        if stack and level < stack[-1][0]:
            raise LockOrderError(
                "LOCK_ORDER_VIOLATION",
                f"锁顺序违规：已持有 L{int(stack[-1][0])}，不可再取 L{int(level)}",
                level=level, name=name, detail={"held": [int(x[0]) for x in stack]})
        if key in held:
            held[key].depth += 1
            return LockHandle(self, LockRequest(level, name))

        lock_obj = None
        path = None
        try:
            if level == LockLevel.L0:
                from quantstudio.pipeline.snapshot_lock import (WriteLockHeld,
                                                                acquire_write_lock)
                try:
                    lock_obj = acquire_write_lock(self.l0_task_id, timeout_s=timeout)
                except WriteLockHeld as exc:
                    raise LockScopeError(
                        "LOCK_HELD", "L0 全局数据写锁被持有", level=level, name=name,
                        holder=getattr(exc, "holder", None),
                        detail={"diagnosis": getattr(exc, "diagnosis", {})}) from exc
            else:
                path = self.lock_path(level, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                lock_obj = FileLock(str(path), timeout=timeout, thread_local=True)
                try:
                    lock_obj.acquire()
                except Timeout as exc:
                    raise LockTimeoutError(
                        "LOCK_TIMEOUT", f"L{int(level)} 锁等待超时", level=level,
                        name=name, timeout=timeout,
                        detail={"path": str(path)}) from exc
            held[key] = _Held(level, str(name), 1, lock_obj, path)
            stack.append(key)
            return LockHandle(self, LockRequest(level, name))
        except BaseException:
            if lock_obj is not None and level != LockLevel.L0:
                try:
                    lock_obj.release()
                except Exception:
                    pass
            raise

    def release(self, level: LockLevel | int, name: str) -> None:
        level = LockLevel(level)
        stack, held = self._state()
        key = self._key(level, name)
        if key not in held:
            raise LockOrderError("LOCK_NOT_HELD", f"未持有 L{int(level)} 锁：{name}",
                                 level=level, name=name)
        if not stack or stack[-1] != key:
            raise LockOrderError(
                "LOCK_RELEASE_ORDER_VIOLATION",
                f"释放顺序违规：应先释放 L{int(stack[-1][0]) if stack else '-'}",
                level=level, name=name)
        item = held[key]
        item.depth -= 1
        if item.depth > 0:
            return
        try:
            if level == LockLevel.L0:
                item.lock.release()
            else:
                item.lock.release()
        finally:
            held.pop(key, None)
            stack.pop()

    # ---------- context helpers ----------
    def hold(self, level: LockLevel | int, name: str,
             timeout: float | None = None) -> LockHandle:
        handle = self.acquire(level, name, timeout=timeout)
        return handle

    def hold_many(self, requests: Iterable[LockRequest],
                  timeout: float | None = None) -> MultiLockHandle:
        reqs = list(requests)
        levels = [int(r.level) for r in reqs]
        if levels != sorted(levels):
            raise LockOrderError("LOCK_ORDER_VIOLATION",
                                 "hold_many 请求必须按 L0→L1→L2 排序",
                                 detail={"levels": levels})
        # 逐个 acquire；MultiLockHandle 逆序释放
        class _Ctx(MultiLockHandle):
            def __enter__(self_inner):
                for req in self_inner.requests:
                    self_inner.handles.append(
                        self_inner.scope.acquire(req.level, req.name, timeout=timeout))
                return self_inner
        return _Ctx(self, reqs)

    def current_levels(self) -> list[int]:
        stack, _ = self._state()
        return [int(x[0]) for x in stack]

    def reset_thread(self) -> None:
        """仅测试/异常清理用：逆序释放本线程持有的锁。"""
        stack, held = self._state()
        while stack:
            level, name = stack[-1]
            self.release(level, name)
        held.clear()
