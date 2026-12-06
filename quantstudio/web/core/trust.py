"""信任边界原语：本机 token、一次性 ticket、日志脱敏（v1.7 §5.2/§5.6/§5.7）。

Token 文件权限（v1.7 §5.6-5）：**可检查要求**
- 新建：先创建空文件 → 收紧权限 → 复检通过 → 才写入明文；
- 复用：读取前复检；不通过则尝试收紧并复检；仍不通过 ⇒ 抛错拒启；
- 「尽力」不作为验收措辞：无法确认即拒绝启动。
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

TICKET_TTL_SECONDS = 60.0
TICKET_MAX = 64


class TokenPermissionError(RuntimeError):
    """token 文件权限无法确认/收紧——必须拒绝启动。"""


class AclBackend:
    """文件权限后端：`secure` 收紧，`verify` 复检。"""

    def secure(self, path: Path) -> None:  # pragma: no cover - 平台实现
        raise NotImplementedError

    def verify(self, path: Path) -> tuple[bool, str]:  # pragma: no cover
        raise NotImplementedError


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "mbcs", "gbk"):
        try:
            return raw.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return raw.decode("utf-8", "replace")


class WindowsAcl(AclBackend):
    """Windows：去继承 + 仅当前进程账户 (R,W)，按 **SID** 复检。

    复检口径（收紧）：
    - `icacls` 退出码必须为 0；
    - ACL 必须只含 **一条** 显式条目（额外显式授权 ⇒ 失败）；
    - 该条目主体必须是当前进程账户（名称或 SID 任一匹配）；
    - 权限必须为 ``(R,W)``，且不得含继承标记 ``(I)``。
    """

    def __init__(self):
        self.identity_name, self.sid = self._identity()

    @staticmethod
    def _identity() -> tuple[str, str]:
        proc = subprocess.run(["whoami", "/user"], capture_output=True)
        if proc.returncode != 0:
            raise TokenPermissionError(
                f"无法确认当前账户身份（whoami /user 退出码 {proc.returncode}）")
        for line in reversed(_decode(proc.stdout).splitlines()):
            parts = line.split()
            if len(parts) >= 2 and parts[-1].upper().startswith("S-1-"):
                return parts[0], parts[-1]
        raise TokenPermissionError("无法从 whoami /user 解析当前账户 SID")

    def secure(self, path: Path) -> None:
        proc = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r",
             f"{self.identity_name}:(R,W)"],
            capture_output=True)
        if proc.returncode != 0:
            raise TokenPermissionError(
                f"icacls 收紧失败（退出码 {proc.returncode}）：{path}")

    def verify(self, path: Path) -> tuple[bool, str]:
        proc = subprocess.run(["icacls", str(path)], capture_output=True)
        if proc.returncode != 0:
            return False, f"icacls 复检失败（退出码 {proc.returncode}）"
        text = _decode(proc.stdout)
        body = text.replace(str(path), "", 1) if str(path) in text else text
        entries = re.findall(r"([^\s:]+):((?:\([^)]*\))+)", body)
        if len(entries) != 1:
            return False, f"ACL 必须仅含当前账户一条显式授权，实际 {len(entries)} 条：{entries}"
        principal, rights = entries[0]
        if "(I)" in rights:
            return False, f"仍存在继承权限：{principal}:{rights}"
        if rights != "(R,W)":
            return False, f"权限不是当前用户读写：{principal}:{rights}"
        allowed = {self.identity_name.upper(), self.sid.upper()}
        if principal.upper() not in allowed:
            return False, f"授权主体不是当前进程账户：{principal}"
        return True, "ok"


class PosixAcl(AclBackend):
    """POSIX：0600 + 属主校验。"""

    def secure(self, path: Path) -> None:
        os.chmod(path, 0o600)

    def verify(self, path: Path) -> tuple[bool, str]:
        st = path.stat()
        mode = stat.S_IMODE(st.st_mode)
        if mode != 0o600:
            return False, f"权限为 {oct(mode)}，期望 0o600"
        if st.st_uid != os.getuid():
            return False, f"属主 {st.st_uid} 非当前用户 {os.getuid()}"
        return True, "ok"


def default_acl() -> AclBackend:
    return WindowsAcl() if sys.platform.startswith("win") else PosixAcl()


class TokenStore:
    """本机会话 token：创建前先落实保护；复用前复检；无法确认即拒启。"""

    def __init__(self, path: Path | str, acl: AclBackend | None = None):
        self.path = Path(path)
        self.acl = acl or default_acl()
        self.token = self._reuse() if self.path.exists() else self._create()
        self.fingerprint = fingerprint(self.token)

    def _enforce(self, *, creating: bool) -> None:
        ok, detail = self.acl.verify(self.path)
        if ok:
            return
        try:
            self.acl.secure(self.path)
        except Exception as exc:  # noqa: BLE001 - 收紧失败即拒启
            if creating:
                try:
                    self.path.unlink()
                except OSError:
                    pass
            raise TokenPermissionError(
                f"token 文件权限无法收紧（{exc}）；拒绝启动：{self.path}") from exc
        ok, detail = self.acl.verify(self.path)
        if not ok:
            if creating:
                try:
                    self.path.unlink()
                except OSError:
                    pass
            raise TokenPermissionError(
                f"token 文件权限复检失败（{detail}）；拒绝启动：{self.path}")

    def _create(self) -> str:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        self._enforce(creating=True)          # 保护先于明文写入
        token = secrets.token_urlsafe(32)
        self.path.write_text(token + "\n", encoding="utf-8")
        self._enforce(creating=True)          # 写入后再次复检
        return token

    def _reuse(self) -> str:
        self._enforce(creating=False)         # 复用前复检（不通过则拒启）
        token = self.path.read_text(encoding="utf-8").strip()
        if not token:
            raise TokenPermissionError(f"token 文件为空：{self.path}")
        return token

    def rotate(self) -> str:
        """轮换：删除旧文件（仅本机路径）后重建。"""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        self.token = self._create()
        self.fingerprint = fingerprint(self.token)
        return self.token

    def verify(self, presented: str | None) -> bool:
        if not presented:
            return False
        return hmac.compare_digest(str(presented), self.token)


def fingerprint(token: str | None) -> str:
    if not token:
        return "-"
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()[:8]


class TicketStore:
    """一次性 SSE ticket：TTL、单次消费、绑定目标、有界容量。"""

    def __init__(self, ttl: float = TICKET_TTL_SECONDS, max_tickets: int = TICKET_MAX,
                 clock=time.monotonic):
        self.ttl = float(ttl)
        self.max_tickets = int(max_tickets)
        self._clock = clock
        self._lock = threading.Lock()
        self._tickets: dict[str, tuple[str, float]] = {}

    def _purge(self, now: float) -> None:
        for key in [k for k, (_, exp) in self._tickets.items() if exp <= now]:
            self._tickets.pop(key, None)

    def issue(self, target: str) -> str | None:
        with self._lock:
            now = self._clock()
            self._purge(now)
            if len(self._tickets) >= self.max_tickets:
                return None
            ticket = secrets.token_urlsafe(24)
            self._tickets[ticket] = (str(target), now + self.ttl)
            return ticket

    def consume(self, ticket: str | None, target: str) -> bool:
        """不存在/过期/目标不符/已消费均 ``False``；读取即作废。"""
        if not ticket:
            return False
        with self._lock:
            record = self._tickets.pop(str(ticket), None)
            if record is None:
                return False
            bound_target, expires_at = record
            return bound_target == str(target) and self._clock() < expires_at


class RedactingFilter(logging.Filter):
    """把已注册的敏感串从日志消息中替换为 ``***``。"""

    def __init__(self, secrets_: list[str] | tuple[str, ...] | None = None, name: str = ""):
        super().__init__(name)
        self._secrets = [s for s in (secrets_ or []) if s]

    def register(self, secret: str | None) -> None:
        if secret and secret not in self._secrets:
            self._secrets.append(secret)

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - 脱敏失败不得放行原文
            message = str(record.msg)
            record.args = ()
        for secret in self._secrets:
            message = message.replace(secret, "***")
        record.msg = message
        record.args = ()
        return True
