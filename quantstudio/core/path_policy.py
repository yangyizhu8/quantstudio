"""P0 统一 PathPolicy：来源/目标/输出 containment 与 QMT legacy 登记。

模式：
- operator（CLI/GUI）：必须显式提供来源根/目标根/输出根；默认拒绝任意目录，
  只有调用方显式 allow_arbitrary=True 才放行（仍 resolve + symlink 检查）。
- web：只允许白名单根；绝不接受用户提交的外部目录。

所有拒绝均抛 PathPolicyError（含 code/path/detail），供三端统一映射。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterable

REPO = Path(__file__).resolve().parents[2]
QMT_IMPORT_DIR = REPO / "output" / "qmt_import"


class PathMode(str, Enum):
    OPERATOR = "operator"
    WEB = "web"


class PathPolicyError(RuntimeError):
    def __init__(self, code: str, message: str, *, path=None, detail=None):
        super().__init__(message)
        self.code = code
        self.path = str(path) if path is not None else None
        self.detail = detail or {}


def _norm(value: Path) -> str:
    return os.path.normcase(str(Path(value).resolve()))


def is_within(path: Path | str, roots: Iterable[Path | str]) -> bool:
    p = _norm(Path(path))
    for root in roots:
        r = _norm(Path(root))
        if p == r or p.startswith(r.rstrip("\\/") + os.sep):
            return True
    return False


def _symlink_component(path: Path) -> Path | None:
    """返回路径上第一个 symlink 组件（含自身）；无则 None。"""
    p = Path(path)
    if p.is_symlink():
        return p
    for parent in p.parents:
        if parent.is_symlink():
            return parent
    return None


@dataclass
class PathPolicy:
    mode: PathMode = PathMode.WEB
    source_roots: tuple[Path, ...] = ()
    target_roots: tuple[Path, ...] = ()
    output_roots: tuple[Path, ...] = ()
    allow_symlinks: bool = False
    allow_arbitrary: bool = False

    def __post_init__(self):
        self.mode = PathMode(self.mode)
        self.source_roots = tuple(Path(p) for p in self.source_roots)
        self.target_roots = tuple(Path(p) for p in self.target_roots)
        self.output_roots = tuple(Path(p) for p in self.output_roots)
        if self.mode == PathMode.WEB:
            # Web 永不放行任意目录；显式拒绝配置错误
            self.allow_arbitrary = False

    # ---------- core ----------
    def resolve(self, path: Path | str) -> Path:
        p = Path(path).expanduser()
        if not p.is_absolute():
            raise PathPolicyError("PATH_OUTSIDE_ALLOWED", "必须使用绝对路径", path=p)
        symlink = _symlink_component(p)
        if symlink is not None and not self.allow_symlinks:
            raise PathPolicyError("PATH_SYMLINK_ESCAPE", "路径包含符号链接", path=p,
                                  detail={"symlink": str(symlink)})
        try:
            return p.resolve(strict=False)
        except OSError as exc:
            raise PathPolicyError("PATH_OUTSIDE_ALLOWED", f"路径解析失败：{exc}", path=p) from exc

    def _ensure_roots(self, roots: tuple[Path, ...], what: str):
        if not roots and not self.allow_arbitrary:
            raise PathPolicyError("PATH_ARBITRARY_TARGET", f"未配置{what}根，拒绝任意路径")

    def ensure_source(self, path: Path | str, *, suffix: str | None = None) -> Path:
        p = self.resolve(path)
        if suffix and p.suffix != suffix:
            raise PathPolicyError("PATH_SUFFIX", f"后缀必须为 {suffix}", path=p)
        if self.source_roots:
            if not is_within(p, self.source_roots):
                raise PathPolicyError("PATH_OUTSIDE_ALLOWED", "来源不在白名单", path=p,
                                      detail={"roots": [str(x) for x in self.source_roots]})
        else:
            self._ensure_roots(self.source_roots, "来源")
        if not p.is_file():
            raise PathPolicyError("PATH_NOT_FOUND", "来源文件不存在", path=p)
        return p

    def ensure_target(self, path: Path | str, *, must_exist: bool = True) -> Path:
        p = self.resolve(path)
        if self.target_roots:
            if not is_within(p, self.target_roots):
                raise PathPolicyError("PATH_OUTSIDE_ALLOWED", "目标不在白名单", path=p,
                                      detail={"roots": [str(x) for x in self.target_roots]})
        else:
            self._ensure_roots(self.target_roots, "目标")
        if must_exist and not p.is_dir():
            raise PathPolicyError("PATH_NOT_FOUND", "目标目录不存在", path=p)
        return p

    def ensure_output(self, path: Path | str, *, must_exist: bool = False) -> Path:
        p = self.resolve(path)
        if self.output_roots:
            if not is_within(p, self.output_roots):
                raise PathPolicyError("PATH_OUTSIDE_ALLOWED", "输出不在白名单", path=p,
                                      detail={"roots": [str(x) for x in self.output_roots]})
        else:
            self._ensure_roots(self.output_roots, "输出")
        if must_exist and not p.is_dir():
            raise PathPolicyError("PATH_NOT_FOUND", "输出目录不存在", path=p)
        return p

    # ---------- QMT legacy ----------
    def qmt_legacy_provenance(self, path: Path | str, *, source_sha256: str | None = None,
                              product_sha256: str | None = None,
                              ack_legacy: bool = False) -> dict:
        """output/qmt_import 来源必须 legacy=true + 额外 SHA/路径 + L2 确认。"""
        p = self.ensure_source(path, suffix=".py")
        legacy = is_within(p, (QMT_IMPORT_DIR,))
        if not legacy:
            return {"path": str(p), "legacy": False, "source_sha256": source_sha256,
                    "product_sha256": product_sha256}
        if not ack_legacy:
            raise PathPolicyError("LEGACY_ACK_REQUIRED", "qmt_import legacy 来源必须显式确认",
                                  path=p, detail={"legacy": True})
        if not source_sha256 or not product_sha256:
            raise PathPolicyError("VALIDATION", "legacy 来源必须记录源 SHA 与产物 SHA",
                                  path=p, detail={"legacy": True})
        return {"path": str(p), "legacy": True,
                "source_sha256": source_sha256, "product_sha256": product_sha256,
                "l2_confirmed": True}


def web_policy(*, source_roots: Iterable[Path] = (), target_roots: Iterable[Path] = (),
               output_roots: Iterable[Path] = ()) -> PathPolicy:
    return PathPolicy(mode=PathMode.WEB, source_roots=tuple(source_roots),
                      target_roots=tuple(target_roots),
                      output_roots=tuple(output_roots), allow_arbitrary=False)


def operator_policy(*, source_roots: Iterable[Path] = (), target_roots: Iterable[Path] = (),
                    output_roots: Iterable[Path] = (), allow_arbitrary: bool = False) -> PathPolicy:
    return PathPolicy(mode=PathMode.OPERATOR, source_roots=tuple(source_roots),
                      target_roots=tuple(target_roots),
                      output_roots=tuple(output_roots),
                      allow_arbitrary=bool(allow_arbitrary))
