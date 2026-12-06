"""M1 daemon holder 认领协议（R7）。

- 互斥：``data/.daemon_holder.lock``（filelock）内完成「检查现状 → 临时文件 → os.replace」；
- 声明：``data/daemon_holder.json``（instance_token / pid / create_time / ttl / acquired_at）；
- TTL 过期**不直接失权**：触发 psutil pid + create_time 存活核验，存活或无法确认（unknown）继续避让；
- 来源不明 / 身份不符 / 有效声明：一律 ``HolderBusy``，后到者不得覆盖。
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Optional

import psutil
from filelock import FileLock, Timeout

HOLDER_LOCK_NAME = ".daemon_holder.lock"
HOLDER_STATE_NAME = "daemon_holder.json"
DEFAULT_TTL = 120.0


class HolderError(RuntimeError):
    """holder 基础异常。"""


class HolderBusy(HolderError):
    """已有有效/未知归属的 holder，禁止认领。"""

    def __init__(self, state: Optional[dict], verdict: str):
        super().__init__(f"daemon holder busy ({verdict})")
        self.state = state or {}
        self.verdict = verdict


class HolderManager:
    def __init__(self, data_root: Path | str, ttl: float = DEFAULT_TTL):
        self.data_root = Path(data_root)
        self.lock_path = self.data_root / HOLDER_LOCK_NAME
        self.state_path = self.data_root / HOLDER_STATE_NAME
        self.ttl = float(ttl)
        # 不在构造期落盘（生产只读模式下创建 app 也必须零写入）；首次 claim 时创建。

    # ------------------------------------------------------------------ 读
    def read(self) -> Optional[dict]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def verdict(self, state: Optional[dict] = None) -> str:
        """``valid``（TTL 内）/ ``alive``（TTL 外但进程存活）/ ``stale`` / ``unknown``。"""
        state = self.read() if state is None else state
        if not state:
            return "stale"
        now = time.time()
        expires_at = float(state.get("expires_at", 0) or 0)
        if now < expires_at:
            return "valid"
        pid = int(state.get("pid", 0) or 0)
        create_time = float(state.get("create_time", 0) or 0)
        if pid <= 0:
            return "stale"
        try:
            proc = psutil.Process(pid)
            if abs(proc.create_time() - create_time) > 1.0:
                return "unknown"           # PID 复用存疑
            return "alive"
        except psutil.NoSuchProcess:
            return "stale"
        except psutil.AccessDenied:
            return "unknown"
        except (psutil.Error, OSError):
            return "unknown"

    def status(self) -> dict:
        state = self.read()
        verdict = self.verdict(state)
        return {"holder": state, "verdict": verdict,
                "busy": verdict in ("valid", "alive", "unknown")}

    # ------------------------------------------------------------------ 写
    def _write(self, state: dict) -> None:
        tmp = self.state_path.with_name(
            f".{self.state_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def claim(self, owner: str, *, instance_token: Optional[str] = None,
              ttl: Optional[float] = None) -> dict:
        token = instance_token or secrets.token_urlsafe(16)
        ttl_value = self.ttl if ttl is None else float(ttl)
        self.data_root.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(str(self.lock_path), timeout=0):
                current = self.read()
                verdict = self.verdict(current)
                if verdict != "stale":
                    raise HolderBusy(current, verdict)
                try:
                    proc = psutil.Process(os.getpid())
                    create_time = proc.create_time()
                except psutil.Error:
                    create_time = 0.0
                now = time.time()
                state = {
                    "owner": str(owner),
                    "instance_token": token,
                    "pid": os.getpid(),
                    "create_time": create_time,
                    "ttl": ttl_value,
                    "acquired_at": now,
                    "expires_at": now + ttl_value,
                }
                self._write(state)
                return state
        except Timeout as exc:
            raise HolderBusy(self.read(), "locked") from exc

    def release(self, instance_token: str) -> bool:
        try:
            with FileLock(str(self.lock_path), timeout=1):
                state = self.read()
                if not state or state.get("instance_token") != instance_token:
                    return False
                self.state_path.unlink(missing_ok=True)
                return True
        except Timeout:
            return False


# ---------------------------------------------------------------------------
# runtime manifest（任务重启归属 / 孤儿核验）
# ---------------------------------------------------------------------------
def read_runtime_manifest(path: Path | str) -> Optional[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def verify_runtime_manifest(manifest: Optional[dict]) -> str:
    """``ok``（pid+create_time 匹配）/ ``stale``（进程不存在）/ ``unknown``（无法确认）。"""
    if not manifest:
        return "stale"
    try:
        pid = int(manifest.get("pid", 0) or 0)
        create_time = float(manifest.get("create_time", 0) or 0)
    except (TypeError, ValueError):
        return "unknown"
    if pid <= 0:
        return "stale"
    try:
        proc = psutil.Process(pid)
        return "ok" if abs(proc.create_time() - create_time) <= 1.0 else "unknown"
    except psutil.NoSuchProcess:
        return "stale"
    except psutil.AccessDenied:
        return "unknown"
    except (psutil.Error, OSError):
        return "unknown"
