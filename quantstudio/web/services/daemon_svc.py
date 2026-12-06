"""M1 daemon 服务：统一经既有 DaemonLifecycle 原语 + holder 认领。

- 不实现第二套生命周期；status/stop 复用 ``daemon_lifecycle``；
- start 走既有 ``scripts/launch_daemon.py``（hold 门 + detached Popen 唯一入口）；
- 所有操作前先过 holder：来源不明/身份不符默认避让。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from quantstudio.web.core import errors
from quantstudio.web.core.holder import HolderBusy, HolderManager

REPO = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_DIR = REPO / "config" / "profiles" / "mcp_only"


class DaemonServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class DaemonService:
    def __init__(self, data_root: Path | str, holder: HolderManager, *,
                 config_dir: Path | str | None = None,
                 launcher: Callable[[Path], subprocess.CompletedProcess] | None = None):
        self.data_root = Path(data_root)
        self.holder = holder
        self.config_dir = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
        self.launcher = launcher or self._default_launcher

    # ------------------------------------------------------------------ 读
    def status(self) -> dict:
        from quantstudio.pipeline import daemon_lifecycle as dl
        status = dl.read_daemon_status()
        verdict = dl.verify_daemon_identity(status) if status else "stale"
        return {"daemon": status, "identity": verdict,
                "holder": self.holder.status(),
                "source_path": str(dl.daemon_status_path())}

    def _require_alive(self) -> dict:
        from quantstudio.pipeline import daemon_lifecycle as dl
        status = dl.read_daemon_status()
        verdict = dl.verify_daemon_identity(status) if status else "stale"
        if not status or verdict != "alive":
            raise DaemonServiceError(errors.DAEMON_UNAVAILABLE,
                                     f"daemon 不可确认（identity={verdict}）",
                                     status=409, detail={"identity": verdict})
        return status

    def _claim(self, owner: str) -> dict:
        try:
            return self.holder.claim(owner)
        except HolderBusy as exc:
            raise DaemonServiceError(errors.HOLDER_BUSY, "daemon holder 已被占用",
                                     status=409,
                                     detail={"verdict": exc.verdict,
                                             "holder": exc.state}) from exc

    # ------------------------------------------------------------------ 写
    def start(self) -> dict:
        state = self._claim("web:daemon-start")
        try:
            proc = self.launcher(self.config_dir)
        finally:
            self.holder.release(state["instance_token"])
        if proc.returncode != 0:
            raise DaemonServiceError(errors.DAEMON_UNAVAILABLE,
                                     f"daemon 启动失败（exit={proc.returncode}）",
                                     status=409,
                                     detail={"stdout": (proc.stdout or "")[-2000:]})
        return {"started": True, "holder_token": state["instance_token"],
                "exit": proc.returncode}

    def stop(self) -> dict:
        status = self._require_alive()
        state = self._claim("web:daemon-stop")
        try:
            payload = {
                "instance_token": status.get("instance_token"),
                "reason": "web",
                "requested_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "owner_pid": os.getpid(),
            }
            path = self.data_root / "daemon_stop.request"
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            self.holder.release(state["instance_token"])
        return {"stop_requested": True, "reason": "web"}

    # ------------------------------------------------------------------ 启动器
    def _default_launcher(self, config_dir: Path) -> subprocess.CompletedProcess:
        cmd = [sys.executable, str(REPO / "scripts" / "launch_daemon.py"),
               "--config-dir", str(config_dir), "--wait-sec", "0"]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        return subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True,
                              text=True, timeout=120)
