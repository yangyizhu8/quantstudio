"""P0 统一 L2/L3 确认与 production-readonly 规则。

- L1：只读/列表/状态；无确认。
- L2：转换、部署、导出、覆盖、归档、版本裁剪等写/高影响操作。
- L3：delivery import 等写 DATA_ROOT 的最高危操作。
CLI 默认 TTY 确认，`--yes` 非交互；GUI 传 ask 回调；Web 用 token + X-Confirm + ack。
"""
from __future__ import annotations

from enum import IntEnum
from typing import Callable, Iterable, Mapping


class ConfirmLevel(IntEnum):
    L1 = 1
    L2 = 2
    L3 = 3


class ConfirmError(RuntimeError):
    def __init__(self, code: str, message: str, *, level=None, detail=None):
        super().__init__(message)
        self.code = code
        self.level = int(level) if level is not None else None
        self.detail = detail or {}


_CONFIRM_HEADER_VALUES = frozenset({"1", "true", "yes", "confirm"})


def _confirmed_header(headers: Mapping[str, str] | None) -> bool:
    if not headers:
        return False
    for key, value in headers.items():
        if str(key).lower() == "x-confirm":
            return str(value).strip().lower() in _CONFIRM_HEADER_VALUES
    return False


def require_web(level: ConfirmLevel, headers: Mapping[str, str] | None,
                ack: Mapping[str, object] | None, *,
                required_ack: Iterable[str] = (),
                typed: str | None = None,
                expected_typed: str | None = None) -> None:
    if ConfirmLevel(level) == ConfirmLevel.L1:
        return
    if not _confirmed_header(headers):
        raise ConfirmError("X_CONFIRM_REQUIRED", "危险操作必须提供 X-Confirm", level=level)
    ack = ack or {}
    missing = [k for k in required_ack if ack.get(k) is not True]
    if missing:
        raise ConfirmError("L2_REQUIRED", "L2 确认项未完成", level=level,
                           detail={"missing": missing})
    if ConfirmLevel(level) == ConfirmLevel.L3:
        if not expected_typed or typed != expected_typed:
            raise ConfirmError("L2_REQUIRED", f"L3 需输入 {expected_typed!r}", level=level)


def require_cli(level: ConfirmLevel, message: str, *,
                yes: bool = False, is_tty: bool | None = None,
                input_fn: Callable[[str], str] | None = None,
                expected_typed: str | None = None) -> bool:
    level = ConfirmLevel(level)
    if level == ConfirmLevel.L1:
        return True
    if yes:
        return True
    if is_tty is False:
        raise ConfirmError("L2_REQUIRED", "非交互模式必须显式 --yes", level=level)
    prompt = f"{message}\n确认继续？输入 yes"
    if level == ConfirmLevel.L3:
        prompt = f"{message}\n输入 {expected_typed!r} 以继续"
    answer = (input_fn or input)(prompt + "：").strip()
    if level == ConfirmLevel.L3:
        if expected_typed and answer == expected_typed:
            return True
        raise ConfirmError("L2_REQUIRED", "L3 输入不匹配", level=level)
    if answer.lower() in ("yes", "y", "确认", "1", "true"):
        return True
    raise ConfirmError("L2_REQUIRED", "用户取消确认", level=level)


def require_gui(level: ConfirmLevel, message: str,
                ask: Callable[[str], bool]) -> bool:
    level = ConfirmLevel(level)
    if level == ConfirmLevel.L1:
        return True
    if not ask(message):
        raise ConfirmError("L2_REQUIRED", "用户在确认框取消", level=level)
    return True


def assert_production_writable(production_readonly: bool, *, write: bool = True) -> None:
    if production_readonly and write:
        raise ConfirmError("PRODUCTION_READONLY", "生产只读模式禁止写操作")


def assert_read_allowed(production_readonly: bool) -> None:
    """verify/status 只读操作允许（仍需 token）；保留函数以便未来策略变化。"""
    return None
