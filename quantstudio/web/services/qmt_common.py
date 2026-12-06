"""M2 批次 2A：QMT 转换/部署共享路径与校验（Web 壳层，不改 QMT 内核）。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
STRATEGY_ROOTS = (REPO / "quantstudio" / "backtest" / "strategies",
                  REPO / "output" / "ptrade_export")
PTRADE_EXPORT = REPO / "output" / "ptrade_export"
QMT_IMPORT = REPO / "output" / "qmt_import"


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _within(path: Path, roots: tuple[Path, ...]) -> bool:
    p = Path(path).resolve()
    for root in roots:
        r = Path(root).resolve()
        if p == r or r in p.parents:
            return True
    return False


def validate_source(path: str | Path, *, roots: tuple[Path, ...] = STRATEGY_ROOTS) -> tuple[Path, str]:
    p = Path(path)
    if not p.is_absolute():
        p = REPO / p
    p = p.resolve()
    if p.suffix != ".py":
        raise ValueError("策略文件后缀必须是 .py")
    if not _within(p, roots):
        raise ValueError("策略路径不在白名单")
    if not p.is_file():
        raise FileNotFoundError(f"策略文件不存在：{p}")
    return p, sha256(p)


def validate_product(path: str | Path, *, roots: tuple[Path, ...] = (PTRADE_EXPORT, QMT_IMPORT)) -> tuple[Path, str]:
    p = Path(path)
    if not p.is_absolute():
        p = REPO / p
    p = p.resolve()
    if p.suffix != ".py":
        raise ValueError("QMT 产物后缀必须是 .py")
    if not _within(p, roots):
        raise ValueError("QMT 产物路径不在白名单")
    if not p.is_file():
        raise FileNotFoundError(f"QMT 产物不存在：{p}")
    return p, sha256(p)


def atomic_json(path: Path, doc: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None
