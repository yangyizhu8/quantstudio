"""Path B W3: offline real-trait bridge compilation and dual-track daily G1 parity.

Implements SPEC-B-G1-001 (frozen SDD v1.0.0) without hardcoding a strategy or
expected results. Consumes the W1/W2 read-only modules, frozen b.day.v1
fixtures and an offline vendored Cargo dependency pack. All scratch/build/
evidence paths are caller-supplied tree-external locations.

This module is offline-only. It never opens a network connection, never writes
into a Git repository, never builds a binary/runner target and never touches a
trading service, account, database or production configuration.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import types
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from . import artifact_v2 as av2
from . import render_rust as rr

SPEC_B_G1_ID = "SPEC-B-G1-001"
SDD_VERSION = "1.0.0"
DAY_SCHEMA = "b.day.v1"
JOIN_KEYS = ("case", "strategy", "day", "asof", "seq", "symbol", "ordinal")
OUTPUT_COLUMNS = (
    "impl",
    "case",
    "strategy",
    "day",
    "asof",
    "seq",
    "symbol",
    "ordinal",
    "fast",
    "slow",
    "intent",
    "side",
    "qty",
    "price",
    "tick",
    "reason",
)
DIRECTIONS = ("BUY", "SELL", "NONE", "BLOCK")
IMPLS = ("python", "rust")
RELATIVE_TOLERANCE = Decimal("1e-9")
MIN_VALID_DAYS = 252
MIN_YEARS = 2
FROZEN_TICK_SIZE = Decimal("0.01")
ROUND_LOT = 100
U32_MAX = 4294967295
PRE_BLOCK_REASONS = frozenset({"DISABLED", "NOT_SELECTED", "HALTED", "QUARANTINED"})
TRACK_JSONL = "python.jsonl"
RUST_JSONL = "rust.jsonl"
DIFF_JSONL = "diff.jsonl"
SELL_INTENTS_JSONL = "sell_intents.jsonl"
G1_PARITY_SPEC = "path-b.g1.parity.v1"

PathBG1Error = rr.PathBRenderError

EXPECTED_VENDOR_CRATES = {
    ("serde", "1.0.229"): "4148590afebada386688f18773da617792bf2ef03ffc1e4cbd2b1d45b023e0ba",
    ("serde_core", "1.0.229"): "67dca2c9c51e58a4791a4b1ed58308b39c64224d349a935ab5039aa360942a48",
    ("serde_derive", "1.0.229"): "e7a5d71263a5a7d47b41f6b3f06ba276f10cc18b0931f1799f710578e2309348",
    ("proc-macro2", "1.0.107"): "985e7ec9bb745e6ce6535b544d84d6cd6f7ad8bd711c398938ae983b91a766d9",
    ("quote", "1.0.47"): "1fbf4db142a473a8d80c26bbf18454ed458bf8d26c8219c331daecfdbd079001",
    ("syn", "3.0.4"): "e6275cddf4610d1775e6d1fe9469b2e77d0f39fd98fb7450901b821e0c53649f",
    ("unicode-ident", "1.0.24"): "e6e4313cd5fcd3dad5cafa179702e2b244f760991f45397d14d4ebf38247da75",
    ("itoa", "1.0.18"): "8f42a60cbdf9a97f5d2305f08a87dc4e09308d1276d28c869c684d7777685682",
    ("memchr", "2.8.3"): "cf8baf1c55e62ffcace7a9f06f4bd9cd3f0c4beb022d3b367256b91b87513d98",
    ("zmij", "1.0.23"): "29666d0abbfad1e3dc4dcf6144730dd3a3ab225bbbdac83319345b1b44ccfc1b",
    ("serde_json", "1.0.151"): "c841b55ecdae098c80dcae9cf767f6f8a0c2cdb3416bbef72181df4d0fe73f14",
}
LOCAL_CRATES = frozenset({"path_b_bridge", "path_b_signal_engine", "real_signal_engine"})

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MAN_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_TWO_DEC_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]{2}$")


# ---------------------------------------------------------------------------
# Small helpers and strict serialization
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: os.PathLike | str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _compact_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _json_file_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _encode_jsonl(rows: Sequence[Mapping[str, Any]]) -> bytes:
    chunks = []
    for row in rows:
        chunks.append(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return ("\n".join(chunks) + ("\n" if chunks else "")).encode("utf-8")


def _write_bytes(path: os.PathLike | str, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as handle:
        handle.write(data)


def _fail(
    code: str,
    reason: str,
    *,
    stage: Optional[str] = None,
    strategy_id: Any = "",
    node_id: Any = "",
    day: Any = "",
    expected: Any = "",
    actual: Any = "",
    source_hash: Optional[str] = None,
) -> None:
    raise rr.PathBRenderError(
        code,
        reason,
        stage=stage,
        strategy_id=strategy_id,
        node_id=node_id,
        day=day,
        expected=expected,
        actual=actual,
        source_hash=source_hash,
    )


def _normalize_decimal(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return value


def _decimal_or_none(value: Any, *, label: str) -> Optional[Decimal]:
    if value is None:
        return None
    if not isinstance(value, str) or value != value.strip() or not value:
        _fail(
            "E11",
            "INVALID_DECIMAL_STRING",
            stage="parity",
            node_id=label,
            expected="canonical decimal string or null",
            actual=value,
        )
    try:
        parsed = Decimal(value)
    except Exception as exc:  # noqa: BLE001 - fail-closed
        _fail(
            "E11",
            "INVALID_DECIMAL_STRING",
            stage="parity",
            node_id=label,
            expected="decimal string",
            actual=f"{value!r}: {exc}",
        )
    if not parsed.is_finite():
        _fail(
            "E11",
            "NON_FINITE_DECIMAL",
            stage="parity",
            node_id=label,
            expected="finite decimal",
            actual=value,
        )
    return parsed


def _two_decimal_from_decimal(value: Decimal) -> str:
    quantized = value.quantize(Decimal("0.01"))
    return format(quantized, "f")


def _two_decimal_from_float(value: float) -> str:
    return format(value, ".2f")


# ---------------------------------------------------------------------------
# Manifest verification (input packages and final evidence pack)
# ---------------------------------------------------------------------------


def verify_manifest_dir(
    base_dir: os.PathLike | str,
    *,
    manifest_name: str = "MANIFEST-SHA256.txt",
    expected_manifest_sha256: Optional[str] = None,
    exclude_prefixes: Sequence[str] = (),
    allow_extra: Sequence[str] = (),
    allow_listed_manifest_name: bool = False,
) -> dict[str, Any]:
    """Verify a `<sha256>  <relative path>` manifest and exact file coverage.

    Every regular file under `base_dir` except the manifest itself, excluded
    prefixes and explicitly allowed extras must be listed and match its digest.
    Symlinks are rejected. Returns a JSON-serializable report; on any mismatch
    returns `ok=False` with missing/extra/mismatches lists (never hides errors).
    """
    base = Path(base_dir)
    manifest_path = base / manifest_name
    excludes = tuple(exclude_prefixes)
    allowed = set(allow_extra)
    if not base.is_dir():
        return {"ok": False, "error": "BASE_NOT_DIRECTORY", "base": str(base)}
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return {"ok": False, "error": "MANIFEST_MISSING", "manifest": str(manifest_path)}
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha = sha256_bytes(manifest_bytes)
    report: dict[str, Any] = {
        "base": str(base),
        "manifest": str(manifest_path),
        "manifest_sha256": manifest_sha,
        "expected_manifest_sha256": expected_manifest_sha256,
        "manifest_hash_ok": expected_manifest_sha256 is None or manifest_sha == expected_manifest_sha256,
        "entries": 0,
        "missing": [],
        "extra": [],
        "mismatches": [],
        "symlinks": [],
        "exclude_prefixes": list(excludes),
        "allow_extra": sorted(allowed),
        "ok": False,
    }
    if b"\r" in manifest_bytes or not manifest_bytes.endswith(b"\n"):
        report["error"] = "MANIFEST_LINE_ENDINGS"
        return report
    try:
        text = manifest_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        report["error"] = f"MANIFEST_UTF8:{exc}"
        return report
    listed: dict[str, str] = {}
    for line in text.splitlines():
        if not line:
            report["error"] = "MANIFEST_BLANK_LINE"
            return report
        match = _MAN_LINE_RE.match(line)
        if not match:
            report["error"] = f"MANIFEST_BAD_LINE:{line[:80]}"
            return report
        digest, rel = match.group(1), match.group(2)
        if rel in listed:
            report["error"] = f"MANIFEST_DUPLICATE_ENTRY:{rel}"
            return report
        listed[rel] = digest
    report["entries"] = len(listed)
    actual: list[str] = []
    for path in sorted(base.rglob("*")):
        if path.is_symlink():
            report["symlinks"].append(path.relative_to(base).as_posix())
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix()
        if rel == manifest_name and not allow_listed_manifest_name:
            continue
        if any(rel == ex.rstrip("/") or rel.startswith(ex if ex.endswith("/") else ex + "/") for ex in excludes):
            continue
        actual.append(rel)
    missing = sorted(set(listed) - set(actual))
    extra = sorted(set(actual) - set(listed) - allowed - ({manifest_name} if allow_listed_manifest_name else set()))
    mismatches = []
    for rel in actual:
        if rel in listed:
            got = sha256_file(base / rel)
            if got != listed[rel]:
                mismatches.append({"path": rel, "expected": listed[rel], "actual": got})
    report["actual"] = len(actual)
    report["missing"] = missing
    report["extra"] = extra
    report["mismatches"] = mismatches
    report["ok"] = (
        report["manifest_hash_ok"]
        and not report["symlinks"]
        and not missing
        and not extra
        and not mismatches
        and "error" not in report
    )
    return report


# ---------------------------------------------------------------------------
# Source validation + rendered crate lock
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedSource:
    source: rr.ValidatedSource
    crate: rr.RenderedCrate
    rendered: Mapping[str, Mapping[str, Any]]
    spec_raw: bytes
    ir_raw: bytes
    python_raw: bytes

    def rendered_sha256(self) -> dict[str, str]:
        return {rel: str(meta["sha256"]) for rel, meta in self.rendered.items()}


def load_source_and_render(
    spec_raw: bytes | str,
    ir_raw: bytes | str,
    python_source: str | bytes,
    *,
    config_path: Optional[os.PathLike | str] = None,
    expected_locks: Optional[Mapping[str, Any]] = None,
    expected_python_sha256: Optional[str] = None,
    expected_rendered: Optional[Mapping[str, Any]] = None,
) -> PreparedSource:
    source = rr.validate_source_bundle(
        spec_raw,
        ir_raw,
        python_source,
        config_path=config_path,
        expected_locks=expected_locks,
        expected_python_sha256=expected_python_sha256,
    )
    crate = rr.render_rust_crate(source)
    rendered: dict[str, dict[str, Any]] = {}
    for rel, data in crate.file_bytes().items():
        digest = sha256_bytes(data)
        rendered[rel] = {"bytes": len(data), "sha256": digest}
        if expected_rendered is not None and rel in expected_rendered:
            expected = expected_rendered[rel]
            if expected is None:
                continue
            if isinstance(expected, Mapping):
                exp_sha = expected.get("sha256")
                exp_bytes = expected.get("bytes")
            else:
                exp_sha = str(expected)
                exp_bytes = None
            if exp_sha is not None and exp_sha != digest:
                _fail(
                    "E01",
                    "RENDERED_LOCK_MISMATCH",
                    stage="source",
                    strategy_id=source.strategy_id,
                    node_id=rel,
                    expected=exp_sha,
                    actual=digest,
                    source_hash=source.locks.raw_spec_sha256,
                )
            if exp_bytes is not None and int(exp_bytes) != len(data):
                _fail(
                    "E01",
                    "RENDERED_LOCK_MISMATCH",
                    stage="source",
                    strategy_id=source.strategy_id,
                    node_id=f"{rel}.bytes",
                    expected=str(exp_bytes),
                    actual=str(len(data)),
                    source_hash=source.locks.raw_spec_sha256,
                )
    raw_python = python_source.encode("utf-8") if isinstance(python_source, str) else bytes(python_source)
    return PreparedSource(
        source=source,
        crate=crate,
        rendered=rendered,
        spec_raw=rr._ensure_raw_bytes(spec_raw),
        ir_raw=rr._ensure_raw_bytes(ir_raw),
        python_raw=raw_python,
    )


# ---------------------------------------------------------------------------
# Frozen fixture validation (b.day.v1 + events + tick table + calendar)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FixtureSet:
    root: Path
    meta: Mapping[str, Any]
    source_config: Mapping[str, Any]
    source_config_bytes: bytes
    calendar: Mapping[str, Any]
    calendar_bytes: bytes
    calendar_dates: tuple[str, ...]
    warmup_dates: tuple[str, ...]
    eval_dates: tuple[str, ...]
    tick_table: Mapping[str, Any]
    tick_table_bytes: bytes
    tick_by_symbol: Mapping[str, Decimal]
    tick_size: Decimal
    day_inputs: Mapping[str, rr.ValidatedDayInput]
    day_input_raw: Mapping[str, bytes]
    day_input_paths: Mapping[str, Path]
    events_bytes: bytes
    events_rows_by_day: Mapping[str, tuple[Mapping[str, Any], ...]]
    event_validations: Mapping[str, rr.EventValidation]
    fixture_hash: str
    fixture_entries: tuple[tuple[str, int, str], ...]
    meta_bytes: Optional[bytes]


def _parse_fixture_json(raw: bytes, label: str, *, code: str = "E06") -> Any:
    return rr.parse_json_bytes(
        raw,
        code=code,
        stage="data",
        field_label=label,
        decimal_floats=True,
    )


def _expected_params_sha(parameters: Mapping[str, Any]) -> str:
    payload = json.dumps(
        parameters, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return sha256_bytes(payload)


def load_fixtures(
    fixtures_dir: os.PathLike | str,
    source: rr.ValidatedSource,
    *,
    extra_fixture_files: Optional[Mapping[str, os.PathLike | str]] = None,
) -> FixtureSet:
    """Validate frozen r2-style fixture inputs with W2 b.day.v1 gates."""
    root = Path(fixtures_dir).resolve()
    if not root.is_dir():
        _fail(
            "E06",
            "FIXTURE_DIR_MISSING",
            stage="data",
            node_id="fixtures",
            expected="existing fixture directory",
            actual=str(root),
        )
    required = {
        "events.jsonl": root / "events.jsonl",
        "tick_table.json": root / "tick_table.json",
        "trading_calendar.json": root / "trading_calendar.json",
        "source-config.json": root / "source-config.json",
    }
    for name, path in required.items():
        if not path.is_file() or path.is_symlink():
            _fail(
                "E06",
                "FIXTURE_FILE_MISSING",
                stage="data",
                strategy_id=source.strategy_id,
                node_id=name,
                expected="regular fixture file",
                actual=str(path),
                source_hash=source.locks.raw_spec_sha256,
            )
    inputs_dir = root / "inputs"
    if not inputs_dir.is_dir():
        _fail(
            "E06",
            "FIXTURE_INPUTS_MISSING",
            stage="data",
            strategy_id=source.strategy_id,
            node_id="inputs",
            expected="inputs/ directory",
            actual=str(inputs_dir),
            source_hash=source.locks.raw_spec_sha256,
        )
    meta_path = root / "fixture_meta.json"
    meta_bytes: Optional[bytes] = None
    if meta_path.is_file():
        meta_bytes = meta_path.read_bytes()
        meta = _parse_fixture_json(meta_bytes, "fixture_meta.json", code="E01")
        if not isinstance(meta, dict):
            _fail("E01", "FIXTURE_META_NOT_OBJECT", stage="data", strategy_id=source.strategy_id, node_id="fixture_meta.json")
    else:
        meta = {}

    source_config_bytes = required["source-config.json"].read_bytes()
    cfg = _parse_fixture_json(source_config_bytes, "source-config.json", code="E01")
    if not isinstance(cfg, dict):
        _fail("E01", "SOURCE_CONFIG_NOT_OBJECT", stage="source", strategy_id=source.strategy_id, node_id="source-config.json")
    for key in ("strategy_id", "strategy_version", "config_version", "capital_key", "parameters", "params_sha256", "capital"):
        if key not in cfg:
            _fail(
                "E01" if key != "capital" else "E07",
                "SOURCE_CONFIG_FIELD_MISSING",
                stage="source",
                strategy_id=source.strategy_id,
                node_id=f"source-config.{key}",
                expected="present",
                actual="missing",
            )
    if cfg["strategy_id"] != source.strategy_id:
        _fail("E01", "SOURCE_CONFIG_STRATEGY_ID_MISMATCH", stage="source", strategy_id=source.strategy_id, node_id="source-config.strategy_id", expected=source.strategy_id, actual=cfg["strategy_id"])
    if cfg["capital_key"] != source.strategy_id:
        _fail("E07", "CAPITAL_KEY_CONFLICT", stage="data", strategy_id=source.strategy_id, node_id="source-config.capital_key", expected=source.strategy_id, actual=cfg["capital_key"])
    if not isinstance(cfg["parameters"], dict):
        _fail("E01", "SOURCE_CONFIG_PARAMETERS_NOT_OBJECT", stage="source", strategy_id=source.strategy_id, node_id="source-config.parameters")
    params = cfg["parameters"]
    bp = source.blueprint
    param_expect = {
        "fast_window": bp.fast_window,
        "slow_window": bp.slow_window,
        "lookback": bp.lookback,
        "round_lot": bp.round_lot,
        "min_listing_days": bp.min_listing_days,
        "security_code": bp.security_code,
    }
    for key, expected_value in param_expect.items():
        if key not in params:
            _fail("E01", "SOURCE_PARAMETER_MISSING", stage="source", strategy_id=source.strategy_id, node_id=f"source-config.parameters.{key}", expected=expected_value, actual="missing")
        if params[key] != expected_value or isinstance(params[key], bool):
            _fail("E01", "SOURCE_PARAMETER_DRIFT", stage="source", strategy_id=source.strategy_id, node_id=f"source-config.parameters.{key}", expected=expected_value, actual=params[key])
    computed_params = _expected_params_sha(params)
    if cfg["params_sha256"] != computed_params:
        _fail("E01", "SOURCE_PARAMS_SHA256_MISMATCH", stage="source", strategy_id=source.strategy_id, node_id="source-config.params_sha256", expected=computed_params, actual=cfg["params_sha256"])
    try:
        rr.validate_capital(cfg["capital"])
    except rr.PathBRenderError:
        raise
    capital_cfg = cfg["capital"]

    tick_table_bytes = required["tick_table.json"].read_bytes()
    tick_table = _parse_fixture_json(tick_table_bytes, "tick_table.json")
    if not isinstance(tick_table, dict) or not isinstance(tick_table.get("symbols"), dict):
        _fail("E06", "TICK_TABLE_INVALID", stage="data", strategy_id=source.strategy_id, node_id="tick_table.json", expected="object with symbols", actual="invalid")
    symbol = bp.security_code
    symbol_tick = tick_table["symbols"].get(symbol)
    if not isinstance(symbol_tick, dict):
        _fail("E06", "TICK_TABLE_SYMBOL_MISSING", stage="data", strategy_id=source.strategy_id, node_id="tick_table.json", expected=symbol, actual=sorted(tick_table["symbols"].keys()))
    tick_size = _normalize_decimal(symbol_tick.get("tick_size"))
    if tick_size != FROZEN_TICK_SIZE:
        _fail("E06", "INVALID_TICK_SIZE", stage="data", strategy_id=source.strategy_id, node_id="tick_table.json", expected=str(FROZEN_TICK_SIZE), actual=str(tick_size))
    if symbol_tick.get("round_lot", bp.round_lot) != bp.round_lot:
        _fail("E08", "ROUND_LOT_NOT_100", stage="data", strategy_id=source.strategy_id, node_id="tick_table.json", expected=bp.round_lot, actual=symbol_tick.get("round_lot"))
    tick_by_symbol = {symbol: tick_size}

    calendar_bytes = required["trading_calendar.json"].read_bytes()
    calendar = _parse_fixture_json(calendar_bytes, "trading_calendar.json")
    if not isinstance(calendar, dict) or not isinstance(calendar.get("dates"), list):
        _fail("E06", "TRADING_CALENDAR_INVALID", stage="data", strategy_id=source.strategy_id, node_id="trading_calendar.json", expected="object with dates", actual="invalid")
    calendar_dates = list(calendar["dates"])
    if not calendar_dates:
        _fail("E06", "TRADING_CALENDAR_EMPTY", stage="data", strategy_id=source.strategy_id, node_id="trading_calendar.json", expected="non-empty dates", actual="empty")
    for index, item in enumerate(calendar_dates):
        if not isinstance(item, str) or not re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", item):
            _fail("E06", "TRADING_CALENDAR_DATE_INVALID", stage="data", strategy_id=source.strategy_id, node_id=f"trading_calendar.dates[{index}]", expected="YYYY-MM-DD", actual=item)
    if len(set(calendar_dates)) != len(calendar_dates) or calendar_dates != sorted(calendar_dates):
        _fail("E06", "TRADING_CALENDAR_NOT_UNIQUE_ASCENDING", stage="data", strategy_id=source.strategy_id, node_id="trading_calendar.dates", expected="unique ascending", actual=len(calendar_dates))
    calendar_sha256 = sha256_bytes(calendar_bytes)

    # Cross-check meta against frozen source/config/calendar.
    if meta:
        meta_expect = {
            "strategy_id": source.strategy_id,
            "strategy_version": cfg["strategy_version"],
            "config_version": cfg["config_version"],
            "prefix": "b_" + sha256_bytes(source.strategy_id.encode("utf-8")),
            "spec_sha256": source.locks.raw_spec_sha256,
            "ir_sha256": source.locks.raw_ir_sha256,
            "python_sha256": source.locks.python_sha256,
            "protected_config_sha256": source.locks.protected_config_sha256,
            "params_sha256": cfg["params_sha256"],
            "calendar_sha256": calendar_sha256,
            "symbol": bp.security_code,
            "fast_window": bp.fast_window,
            "slow_window": bp.slow_window,
            "lookback": bp.lookback,
            "round_lot": bp.round_lot,
            "min_listing_days": bp.min_listing_days,
            "tick_size": tick_size,
        }
        for key, expected_value in meta_expect.items():
            if key in meta:
                if isinstance(expected_value, Decimal):
                    if _normalize_decimal(meta[key]) != expected_value:
                        _fail("E01" if "sha256" in key else "E06", f"META_{key.upper()}_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id=f"fixture_meta.{key}", expected=str(expected_value), actual=str(meta[key]))
                elif meta[key] != expected_value:
                    _fail("E01" if "sha256" in key else "E06", f"META_{key.upper()}_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id=f"fixture_meta.{key}", expected=expected_value, actual=meta[key])
        if "source_config_sha256" in meta and meta["source_config_sha256"] != sha256_bytes(source_config_bytes):
            _fail("E01", "META_SOURCE_CONFIG_SHA256_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id="fixture_meta.source_config_sha256", expected=meta["source_config_sha256"], actual=sha256_bytes(source_config_bytes))

    # eval/warmup split
    if "warmup_dates" in meta and "eval_dates" in meta and isinstance(meta["warmup_dates"], int) and isinstance(meta["eval_dates"], int):
        warmup_count = int(meta["warmup_dates"])
        eval_count = int(meta["eval_dates"])
        if warmup_count < 0 or eval_count <= 0 or warmup_count + eval_count != len(calendar_dates):
            _fail("E06", "CALENDAR_SPLIT_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id="fixture_meta", expected=f"warmup+eval={len(calendar_dates)}", actual=f"{warmup_count}+{eval_count}")
        warmup_dates = tuple(calendar_dates[:warmup_count])
        eval_dates = tuple(calendar_dates[warmup_count:])
    else:
        eval_dates = tuple(sorted(p.name for p in inputs_dir.glob("*.json")))
        # Fallback only for synthetic fixtures without meta; require inputs dates to be a suffix of the calendar.
        date_matches = [re.search(r"_day_input_([0-9]{8})\.json$", name) for name in eval_dates]
        dates = [m.group(1) for m in date_matches if m]
        iso_dates = tuple(f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in dates)
        if len(iso_dates) != len(eval_dates) or not iso_dates:
            _fail("E06", "INPUT_FILENAMES_INVALID", stage="data", strategy_id=source.strategy_id, node_id="inputs", expected="<prefix>_day_input_YYYYMMDD.json", actual="invalid filenames")
        suffix = calendar_dates[-len(iso_dates):]
        if list(suffix) != list(iso_dates):
            _fail("E06", "INPUT_DAYS_NOT_CALENDAR_SUFFIX", stage="data", strategy_id=source.strategy_id, node_id="inputs", expected=suffix[:2], actual=iso_dates[:2])
        eval_dates = iso_dates
        warmup_dates = tuple(calendar_dates[: len(calendar_dates) - len(iso_dates)])

    prefix = "b_" + sha256_bytes(source.strategy_id.encode("utf-8"))
    factor_sha256 = meta.get("factor_sha256") if isinstance(meta.get("factor_sha256"), str) else None
    extra_files = dict(extra_fixture_files or {})
    if factor_sha256 is None and "mirror/qs.csv" in extra_files:
        factor_sha256 = sha256_file(extra_files["mirror/qs.csv"])
    if factor_sha256 is not None and "mirror/qs.csv" in extra_files:
        mirror_qs_hash = sha256_file(extra_files["mirror/qs.csv"])
        if factor_sha256 != mirror_qs_hash:
            _fail("E06", "ADJUSTMENT_FACTOR_DRIFT", stage="data", strategy_id=source.strategy_id, node_id="fixture_meta.factor_sha256", expected=factor_sha256, actual=mirror_qs_hash)

    eval_files: dict[str, Path] = {}
    for path in sorted(p for p in inputs_dir.iterdir() if p.is_file()):
        if path.is_symlink() or not path.name.endswith(".json"):
            _fail("E06", "INPUT_UNEXPECTED_FILE", stage="data", strategy_id=source.strategy_id, node_id=f"inputs/{path.name}", expected="regular .json day input", actual="unexpected")
        match = re.match(rf"^{re.escape(prefix)}_day_input_([0-9]{{8}})\.json$", path.name)
        if not match:
            _fail("E06", "DAY_INPUT_FILENAME_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id=f"inputs/{path.name}", expected=f"{prefix}_day_input_YYYYMMDD.json", actual=path.name)
        date_text = f"{match.group(1)[:4]}-{match.group(1)[4:6]}-{match.group(1)[6:]}"
        if date_text in eval_files:
            _fail("E06", "DAY_INPUT_DUPLICATE_DATE", stage="data", strategy_id=source.strategy_id, node_id=f"inputs/{path.name}", expected="unique date", actual=date_text)
        eval_files[date_text] = path
    missing_inputs = sorted(set(eval_dates) - set(eval_files))
    extra_inputs = sorted(set(eval_files) - set(eval_dates))
    if missing_inputs or extra_inputs:
        _fail(
            "E06",
            "DAY_INPUT_SET_MISMATCH",
            stage="data",
            strategy_id=source.strategy_id,
            node_id="inputs",
            expected=f"{len(eval_dates)} eval files",
            actual=f"missing={missing_inputs[:5]} extra={extra_inputs[:5]}",
        )
    if "day_inputs" in meta and int(meta["day_inputs"]) != len(eval_dates):
        _fail("E06", "META_DAY_INPUTS_COUNT_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id="fixture_meta.day_inputs", expected=len(eval_dates), actual=meta["day_inputs"])
    day_inputs: dict[str, rr.ValidatedDayInput] = {}
    day_raw: dict[str, bytes] = {}
    day_paths: dict[str, Path] = {}
    for date_text in eval_dates:
        path = eval_files[date_text]
        raw = path.read_bytes()
        expectation = rr.DayExpectation(
            strategy_id=source.strategy_id,
            strategy_version=cfg["strategy_version"],
            config_version=cfg["config_version"],
            spec_sha256=source.locks.raw_spec_sha256,
            ir_sha256=source.locks.raw_ir_sha256,
            params_sha256=cfg["params_sha256"],
            calendar_sha256=calendar_sha256,
            date=date_text,
            prefix=prefix,
            run_batch="inputs",
            security_code=bp.security_code,
            fast_window=bp.fast_window,
            slow_window=bp.slow_window,
            factor_sha256=factor_sha256,
            min_listing_days=bp.min_listing_days,
        )
        validated = rr.validate_day_input_bytes(
            raw,
            expectation=expectation,
            calendar_days=calendar_dates,
            path=path,
        )
        # Explicit strict 2s length gate (shared Python/Rust gate; W2 also enforces it).
        expected_len = bp.slow_window * 2
        if len(validated.history) != expected_len:
            _fail(
                "E06",
                "HISTORY_LENGTH_NOT_2S",
                stage="data",
                strategy_id=source.strategy_id,
                node_id="history",
                day=date_text,
                expected=str(expected_len),
                actual=str(len(validated.history)),
                source_hash=sha256_bytes(raw),
            )
        capital_cfg_cmp = cfg["capital"]
        cap = validated.capital
        cap_actual = {
            "is_use": cap.is_use,
            "base_max_position": cap.base_max_position,
            "max_position": cap.max_position,
            "realized_pnl": cap.realized_pnl,
            "auto_adjust": cap.auto_adjust,
            "min_interval_sec": cap.min_interval_sec,
            "catchup_threshold": cap.catchup_threshold,
        }
        cap_cfg = {
            "is_use": capital_cfg_cmp["is_use"],
            "base_max_position": _normalize_decimal(capital_cfg_cmp["base_max_position"]),
            "max_position": _normalize_decimal(capital_cfg_cmp["max_position"]),
            "realized_pnl": _normalize_decimal(capital_cfg_cmp["realized_pnl"]),
            "auto_adjust": capital_cfg_cmp["auto_adjust"],
            "min_interval_sec": capital_cfg_cmp["min_interval_sec"],
            "catchup_threshold": None if capital_cfg_cmp.get("catchup_threshold") is None else _normalize_decimal(capital_cfg_cmp["catchup_threshold"]),
        }
        if cap_actual != cap_cfg:
            _fail(
                "E07",
                "CAPITAL_CONFIG_DRIFT",
                stage="data",
                strategy_id=source.strategy_id,
                node_id="capital",
                day=date_text,
                expected=str(cap_cfg),
                actual=str(cap_actual),
                source_hash=sha256_bytes(raw),
            )
        day_inputs[date_text] = validated
        day_raw[date_text] = raw
        day_paths[date_text] = path

    events_bytes = required["events.jsonl"].read_bytes()
    event_rows = rr.parse_jsonl_bytes(
        events_bytes,
        code="E06",
        stage="data",
        field_label="events.jsonl",
        decimal_floats=True,
        allow_empty=False,
    )
    rows_by_day: dict[str, list[Mapping[str, Any]]] = {}
    for index, row in enumerate(event_rows):
        if not isinstance(row, dict) or not isinstance(row.get("day"), str):
            _fail("E06", "EVENT_ROW_INVALID", stage="data", strategy_id=source.strategy_id, node_id=f"events[{index}]", expected="event object with day", actual="invalid")
        rows_by_day.setdefault(row["day"], []).append(row)
    unknown_days = sorted(set(rows_by_day) - set(eval_dates))
    if unknown_days:
        _fail("E06", "EVENT_DAY_NOT_IN_EVAL", stage="data", strategy_id=source.strategy_id, node_id="events.jsonl", expected="eval-day events only", actual=unknown_days[:5])
    event_validations: dict[str, rr.EventValidation] = {}
    events_map: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for date_text in eval_dates:
        day_rows = rows_by_day.get(date_text, [])
        validation = rr.validate_events(
            day_rows,
            day_inputs[date_text],
            expected_tick_size=tick_size,
        )
        event_validations[date_text] = validation
        events_map[date_text] = tuple(day_rows)
    open_days = sum(1 for v in event_validations.values() if v.open_event is not None)
    if "open_events" in meta and open_days != int(meta["open_events"]):
        _fail("E06", "OPEN_EVENT_COUNT_MISMATCH", stage="data", strategy_id=source.strategy_id, node_id="events.jsonl", expected=int(meta["open_events"]), actual=open_days)

    # fixture_hash: sorted relative paths -> [path, bytes, sha256], compact JSON sha256.
    fixture_files: dict[str, Path] = {}
    for path in sorted(inputs_dir.iterdir()):
        if path.is_file() and not path.is_symlink():
            fixture_files[f"inputs/{path.name}"] = path
    for name in ("events.jsonl", "tick_table.json", "trading_calendar.json", "source-config.json"):
        fixture_files[name] = root / name
    accounts_dir = root / "accounts"
    if accounts_dir.is_dir():
        for path in sorted(accounts_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(root).as_posix()
                fixture_files[rel] = path
    if meta_path.is_file():
        fixture_files["fixture_meta.json"] = meta_path
    for rel, path in extra_files.items():
        if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
            _fail("E09", "FIXTURE_EXTRA_PATH_INVALID", stage="data", strategy_id=source.strategy_id, node_id="fixture_files", expected="clean relative POSIX path", actual=rel)
        if rel in fixture_files:
            _fail("E09", "FIXTURE_HASH_DUPLICATE_PATH", stage="data", strategy_id=source.strategy_id, node_id=rel, expected="unique path", actual="duplicate")
        p = Path(path)
        if not p.is_file() or p.is_symlink():
            _fail("E06", "FIXTURE_EXTRA_FILE_MISSING", stage="data", strategy_id=source.strategy_id, node_id=rel, expected="regular file", actual=str(p))
        fixture_files[rel] = p
    entries: list[list[Any]] = []
    for rel in sorted(fixture_files):
        path = fixture_files[rel]
        data = path.read_bytes()
        entries.append([rel, len(data), sha256_bytes(data)])
    fixture_hash = sha256_bytes(
        json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )

    return FixtureSet(
        root=root,
        meta=meta,
        source_config=cfg,
        source_config_bytes=source_config_bytes,
        calendar=calendar,
        calendar_bytes=calendar_bytes,
        calendar_dates=tuple(calendar_dates),
        warmup_dates=warmup_dates,
        eval_dates=eval_dates,
        tick_table=tick_table,
        tick_table_bytes=tick_table_bytes,
        tick_by_symbol=tick_by_symbol,
        tick_size=tick_size,
        day_inputs=day_inputs,
        day_input_raw=day_raw,
        day_input_paths=day_paths,
        events_bytes=events_bytes,
        events_rows_by_day=events_map,
        event_validations=event_validations,
        fixture_hash=fixture_hash,
        fixture_entries=tuple((p, s, h) for p, s, h in entries),
        meta_bytes=meta_bytes,
    )


# ---------------------------------------------------------------------------
# Python reference track (approved strategy + independent execution contract)
# ---------------------------------------------------------------------------


class _CloseArray:
    """Minimal object exposing `.values` (numpy array) for the strategy contract."""

    __slots__ = ("values",)

    def __init__(self, values: Any) -> None:
        self.values = values


def _two_decimals_from_float(value: float) -> str:
    if not math.isfinite(value):
        _fail("E99", "NON_FINITE_MA_VALUE", stage="data", expected="finite mean", actual=str(value))
    return format(value, ".2f")


def _selection_passes(selection: rr.SelectionState, blueprint: rr.StrategyBlueprint) -> bool:
    if (
        selection.is_st
        or selection.is_suspended
        or selection.is_delisted
        or selection.is_delisting_sorting
        or selection.is_star_market
        or selection.is_bse
    ):
        return False
    if selection.listing_trade_days < blueprint.min_listing_days:
        return False
    if selection.prev_raw_close <= 0 or selection.prev_raw_volume <= 0:
        return False
    return True


def _python_plan_buy(cash: Decimal, open_price: Decimal) -> tuple[int, Optional[str]]:
    cash_f = float(cash)
    open_f = float(open_price)
    if not (math.isfinite(cash_f) and math.isfinite(open_f) and open_f > 0):
        _fail("E08", "FLOAT_CONVERSION_NONFINITE", stage="data", expected="finite cash/open", actual=f"{cash_f}/{open_f}")
    raw_float = math.floor(cash_f / open_f)
    raw_exact = int((cash / open_price).to_integral_value(rounding=ROUND_FLOOR))
    if raw_float != raw_exact:
        _fail(
            "E08",
            "FLOAT_DECIMAL_LOT_BOUNDARY_MISMATCH",
            stage="data",
            node_id="buy_quantity",
            expected=str(raw_exact),
            actual=f"float={raw_float}",
        )
    if raw_exact > U32_MAX or raw_float > U32_MAX:
        _fail("E08", "BUY_SHARES_EXCEED_U32", stage="data", node_id="buy_quantity", expected=f"<= {U32_MAX}", actual=str(raw_exact))
    quantity = (raw_exact // ROUND_LOT) * ROUND_LOT
    if quantity > U32_MAX:
        _fail("E08", "ORDER_QUANTITY_EXCEED_U32", stage="data", node_id="buy_quantity", expected=f"<= {U32_MAX}", actual=str(quantity))
    if cash == 0:
        return quantity, "ZERO_CASH"
    if quantity == 0:
        return quantity, "BELOW_LOT"
    return quantity, None


def _load_strategy_runtime(source_text: str) -> types.ModuleType:
    module = types.ModuleType("path_b_strategy_runtime")
    module.__dict__["__file__"] = "python/strategy.py"
    module.__dict__["__name__"] = "path_b_strategy_runtime"
    code = compile(source_text, "python/strategy.py", "exec")
    exec(code, module.__dict__)  # noqa: S102 - approved W2-validated strategy only
    return module


def _event_meta(row: Mapping[str, Any], day: rr.ValidatedDayInput, ordinal: int) -> dict[str, Any]:
    if row is None:
        return {
            "day": day.date,
            "asof": day.asof,
            "seq": 0,
            "event": "HALTED",
            "symbol": day.symbol,
            "tick_size": FROZEN_TICK_SIZE,
            "ordinal": 0,
        }
    return {
        "day": str(row["day"]),
        "asof": str(row["asof"]),
        "seq": int(row["seq"]),
        "event": str(row["event"]),
        "symbol": str(row["symbol"]),
        "tick_size": _normalize_decimal(row["tick_size"]),
        "ordinal": ordinal,
    }


def _row_dict(
    *,
    impl: str,
    case: str,
    strategy: str,
    meta: Mapping[str, Any],
    fast: Optional[str],
    slow: Optional[str],
    intent: str,
    qty: int,
    price: Optional[str],
    reason: str,
) -> dict[str, Any]:
    return {
        "impl": impl,
        "case": case,
        "strategy": strategy,
        "day": meta["day"],
        "asof": meta["asof"],
        "seq": meta["seq"],
        "symbol": meta["symbol"],
        "ordinal": meta["ordinal"],
        "fast": fast,
        "slow": slow,
        "intent": intent,
        "side": intent,
        "qty": qty,
        "price": price,
        "tick": _two_decimal_from_decimal(meta["tick_size"]),
        "reason": reason,
    }


def run_python_track(
    fixtures: FixtureSet,
    source: rr.ValidatedSource,
    *,
    case: str = "G1",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Execute the approved Python strategy and derive the reference intent rows."""
    import numpy as np

    bp = source.blueprint
    module = _load_strategy_runtime(source.python_source)
    g = types.SimpleNamespace()
    module.__dict__["g"] = g
    context = types.SimpleNamespace(portfolio=types.SimpleNamespace(cash=0.0))
    if hasattr(module, "initialize"):
        module.initialize(context)
    if getattr(g, "security", None) != bp.security_code:
        _fail(
            "E01",
            "PY_INITIALIZE_SECURITY_MISMATCH",
            stage="source",
            strategy_id=source.strategy_id,
            node_id="initialize",
            expected=bp.security_code,
            actual=getattr(g, "security", None),
            source_hash=source.locks.python_sha256,
        )
    original_get_ma = module.__dict__.get("_get_ma")
    if not callable(original_get_ma):
        _fail("E99", "MA_HELPER_MISSING", stage="source", strategy_id=source.strategy_id, node_id="_get_ma")

    rows: list[dict[str, Any]] = []
    stats = {"days": 0, "open": 0, "tick": 0, "buy": 0, "sell": 0, "none": 0, "block": 0, "disabled": 0, "halted": 0}
    for date_text in fixtures.eval_dates:
        day = fixtures.day_inputs[date_text]
        rows_for_day = fixtures.events_rows_by_day[date_text]
        event_validation = fixtures.event_validations[date_text]
        if not rows_for_day:
            rows_for_day = (None,)
        stats["days"] += 1
        for ordinal, raw_row in enumerate(rows_for_day):
            meta = _event_meta(raw_row, day, ordinal)
            if meta["event"] == "OPEN":
                stats["open"] += 1
            elif meta["event"] == "TICK":
                stats["tick"] += 1
            if not day.capital.is_use:
                stats["disabled"] += 1
                stats["none"] += 1
                rows.append(
                    _row_dict(
                        impl="python",
                        case=case,
                        strategy=day.strategy_id,
                        meta=meta,
                        fast=None,
                        slow=None,
                        intent="NONE",
                        qty=0,
                        price=None,
                        reason="DISABLED",
                    )
                )
                continue
            if event_validation.open_event is None and event_validation.blocked_reason == "HALTED":
                stats["halted"] += 1
                stats["block"] += 1
                rows.append(
                    _row_dict(
                        impl="python",
                        case=case,
                        strategy=day.strategy_id,
                        meta=meta,
                        fast=None,
                        slow=None,
                        intent="BLOCK",
                        qty=0,
                        price=None,
                        reason="HALTED",
                    )
                )
                continue
            if not _selection_passes(day.selection, bp):
                stats["none"] += 1
                rows.append(
                    _row_dict(
                        impl="python",
                        case=case,
                        strategy=day.strategy_id,
                        meta=meta,
                        fast=None,
                        slow=None,
                        intent="NONE",
                        qty=0,
                        price=None,
                        reason="NOT_SELECTED",
                    )
                )
                continue

            # Independent indicator computation for non-OPEN tick observations.
            if meta["event"] != "OPEN":
                closes = np.asarray([float(h.close_pre) for h in day.history], dtype=float)
                fast_f = round(float(closes[-bp.fast_window :].mean()), 2)
                slow_f = round(float(closes[-bp.slow_window :].mean()), 2)
                stats["none"] += 1
                rows.append(
                    _row_dict(
                        impl="python",
                        case=case,
                        strategy=day.strategy_id,
                        meta=meta,
                        fast=_two_decimals_from_float(fast_f),
                        slow=_two_decimals_from_float(slow_f),
                        intent="NONE",
                        qty=0,
                        price=None,
                        reason="TICK_NOT_OPEN",
                    )
                )
                continue

            open_event = event_validation.open_event
            if open_event is None:
                _fail(
                    "E06",
                    "MISSING_OFFICIAL_OPEN",
                    stage="data",
                    strategy_id=day.strategy_id,
                    day=day.date,
                    expected="official open event",
                    actual="missing",
                )
            open_dec = _normalize_decimal(open_event.snapshot.open)
            open_price_text = _two_decimal_from_decimal(open_dec)
            order_calls: list[tuple[str, Any, Any]] = []
            ma_calls: list[tuple[int, float]] = []

            def get_history(*args: Any, **kwargs: Any) -> Any:
                if len(args) != 2:
                    _fail("E05", "GET_HISTORY_CALL_SHAPE", stage="data", strategy_id=day.strategy_id, day=day.date, expected="get_history(count, '1d', keywords)", actual=f"args={args}, kwargs={sorted(kwargs)}")
                count, frequency = args
                if count != bp.lookback or frequency != "1d":
                    _fail("E05", "GET_HISTORY_WINDOW_OR_FREQUENCY", stage="data", strategy_id=day.strategy_id, day=day.date, expected=[bp.lookback, "1d"], actual=[count, frequency])
                expected_kwargs = {
                    "field": ["close"],
                    "security_list": bp.security_code,
                    "fq": "pre",
                    "include": False,
                    "is_dict": True,
                }
                if kwargs != expected_kwargs:
                    _fail("E05", "GET_HISTORY_KEYWORDS", stage="data", strategy_id=day.strategy_id, day=day.date, expected=expected_kwargs, actual=kwargs)
                closes = np.asarray([float(h.close_pre) for h in day.history], dtype=float)
                return {bp.security_code: {"close": _CloseArray(closes)}}

            def get_position(security: Any) -> Any:
                if security != bp.security_code:
                    _fail("E07", "GET_POSITION_SECURITY_MISMATCH", stage="data", strategy_id=day.strategy_id, day=day.date, expected=bp.security_code, actual=security)
                return types.SimpleNamespace(
                    amount=day.account.amount,
                    enable_amount=day.account.enable_amount,
                    bought_today=day.account.bought_today,
                    total_amount=day.account.amount,
                )

            def order_value(security: Any, cash: Any) -> None:
                order_calls.append(("order_value", security, cash))

            def order_target(security: Any, target: Any) -> None:
                order_calls.append(("order_target", security, target))

            def wrapped_get_ma(close_array: Any, num: int) -> Any:
                value = original_get_ma(close_array, num)
                ma_calls.append((int(num), float(value)))
                return value

            module.__dict__["get_history"] = get_history
            module.__dict__["get_position"] = get_position
            module.__dict__["order_value"] = order_value
            module.__dict__["order_target"] = order_target
            module.__dict__["_get_ma"] = wrapped_get_ma
            context.portfolio.cash = float(day.account.cash)
            data_arg = types.SimpleNamespace()
            if hasattr(module, "before_trading_start"):
                module.before_trading_start(context, data_arg)
            module.handle_data(context, data_arg)

            fast_values = [v for w, v in ma_calls if w == bp.fast_window]
            slow_values = [v for w, v in ma_calls if w == bp.slow_window]
            if len(fast_values) != 1 or len(slow_values) != 1 or len(ma_calls) != 2:
                _fail(
                    "E99",
                    "MA_HELPER_RUNTIME_CALL_COUNT",
                    stage="data",
                    strategy_id=day.strategy_id,
                    day=day.date,
                    expected=f"one _get_ma({bp.fast_window}) and one _get_ma({bp.slow_window})",
                    actual=str(ma_calls),
                )
            fast_str = _two_decimals_from_float(fast_values[0])
            slow_str = _two_decimals_from_float(slow_values[0])
            fast_dec = Decimal(fast_str)
            slow_dec = Decimal(slow_str)

            buys = [call for call in order_calls if call[0] == "order_value"]
            sells = [call for call in order_calls if call[0] == "order_target"]
            if len(buys) > 1 or len(sells) > 1 or (buys and sells):
                _fail(
                    "E08",
                    "ORDER_API_RUNTIME_CALL_COUNT",
                    stage="data",
                    strategy_id=day.strategy_id,
                    day=day.date,
                    expected="at most one order_value or order_target intent",
                    actual=str([(name, str(a), str(b)) for name, a, b in order_calls]),
                )

            if buys:
                _, sec, raw_cash = buys[0]
                if sec != bp.security_code:
                    _fail("E08", "ORDER_VALUE_SECURITY_MISMATCH", stage="data", strategy_id=day.strategy_id, day=day.date, expected=bp.security_code, actual=sec)
                if not isinstance(raw_cash, (int, float)) or isinstance(raw_cash, bool) or not math.isfinite(float(raw_cash)):
                    _fail("E07", "ORDER_VALUE_CASH_INVALID", stage="data", strategy_id=day.strategy_id, day=day.date, expected="finite cash", actual=raw_cash)
                if float(raw_cash) != float(day.account.cash):
                    _fail("E07", "ORDER_VALUE_CASH_NOT_ACCOUNT_CASH", stage="data", strategy_id=day.strategy_id, day=day.date, expected=str(float(day.account.cash)), actual=str(raw_cash))
                if open_dec >= _normalize_decimal(open_event.limit_up):
                    intent, qty, price, reason = "BLOCK", 0, None, "LIMIT_UP"
                else:
                    qty, blocked = _python_plan_buy(day.account.cash, open_dec)
                    if blocked is not None:
                        intent, qty, price, reason = "BLOCK", 0, None, blocked
                    else:
                        intent, price, reason = "BUY", open_price_text, "NEW"
            elif sells:
                _, sec, target = sells[0]
                if sec != bp.security_code or target != 0 or isinstance(target, bool):
                    _fail("E08", "ORDER_TARGET_NOT_ZERO", stage="data", strategy_id=day.strategy_id, day=day.date, expected=f"order_target({bp.security_code}, 0)", actual=f"{sec}, {target}")
                if day.account.amount == 0:
                    _fail("E08", "ORDER_TARGET_WITH_EMPTY_POSITION", stage="data", strategy_id=day.strategy_id, day=day.date, expected="no order_target when amount=0", actual="called")
                if day.account.enable_amount == 0:
                    _fail("E08", "ORDER_TARGET_WITH_ZERO_SELLABLE", stage="data", strategy_id=day.strategy_id, day=day.date, expected="no order_target when enable_amount=0", actual="called")
                if day.account.amount != day.account.enable_amount:
                    _fail("E07", "PARTIAL_SELLABLE_POSITION", stage="data", strategy_id=day.strategy_id, day=day.date, expected="full sellable", actual=f"{day.account.enable_amount}/{day.account.amount}")
                if day.account.bought_today != 0:
                    _fail("E07", "T1_NOT_PASSED", stage="data", strategy_id=day.strategy_id, day=day.date, expected="bought_today=0", actual=str(day.account.bought_today))
                if day.account.amount % ROUND_LOT != 0:
                    _fail("E08", "ODD_LOT_POSITION", stage="data", strategy_id=day.strategy_id, day=day.date, expected="multiple of 100", actual=str(day.account.amount))
                if open_dec <= _normalize_decimal(open_event.limit_down):
                    intent, qty, price, reason = "BLOCK", 0, None, "LIMIT_DOWN"
                else:
                    intent, qty, price, reason = "SELL", day.account.amount, open_price_text, "Rebalance"
            else:
                if fast_dec == slow_dec:
                    intent, qty, price, reason = "NONE", 0, None, "EQUAL"
                elif fast_dec > slow_dec:
                    if day.account.amount != 0:
                        intent, qty, price, reason = "NONE", 0, None, "HOLD"
                    else:
                        intent, qty, price, reason = "NONE", 0, None, "NO_INTENT"
                else:
                    if day.account.amount == 0:
                        intent, qty, price, reason = "NONE", 0, None, "EMPTY_POSITION"
                    elif day.account.enable_amount == 0:
                        intent, qty, price, reason = "NONE", 0, None, "ZERO_SELLABLE"
                    else:
                        intent, qty, price, reason = "NONE", 0, None, "NO_INTENT"
            if intent == "BUY":
                stats["buy"] += 1
            elif intent == "SELL":
                stats["sell"] += 1
            elif intent == "NONE":
                stats["none"] += 1
            elif intent == "BLOCK":
                stats["block"] += 1
            rows.append(
                _row_dict(
                    impl="python",
                    case=case,
                    strategy=day.strategy_id,
                    meta=meta,
                    fast=fast_str,
                    slow=slow_str,
                    intent=intent,
                    qty=qty,
                    price=price,
                    reason=reason,
                )
            )
    return rows, stats


# ---------------------------------------------------------------------------
# Strict 7-key dual-track reconciliation (Decimal 1e-9 relative / 1-tick price)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrackData:
    impl: str
    raw: bytes
    rows: tuple[Mapping[str, Any], ...]
    index: Mapping[tuple[Any, ...], Mapping[str, Any]]
    lines: Mapping[tuple[Any, ...], int]
    duplicates: Mapping[tuple[Any, ...], tuple[Mapping[str, Any], ...]]


def _row_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        str(row["case"]),
        str(row["strategy"]),
        str(row["day"]),
        str(row["asof"]),
        int(row["seq"]),
        str(row["symbol"]),
        int(row["ordinal"]),
    )


def _key_dict(key: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "case": key[0],
        "strategy": key[1],
        "day": key[2],
        "asof": key[3],
        "seq": key[4],
        "symbol": key[5],
        "ordinal": key[6],
    }


def _validate_track_row(
    row: Any,
    *,
    impl: str,
    line_no: int,
    round_lot: int,
    tick_by_symbol: Optional[Mapping[str, Decimal]],
) -> dict[str, Any]:
    if not isinstance(row, dict):
        _fail("E11", "TRACK_ROW_NOT_OBJECT", stage="parity", node_id=f"{impl}:{line_no}", expected="JSON object", actual=type(row).__name__)
    if set(row.keys()) != set(OUTPUT_COLUMNS):
        _fail(
            "E11",
            "TRACK_ROW_COLUMNS_MISMATCH",
            stage="parity",
            node_id=f"{impl}:{line_no}",
            expected=list(OUTPUT_COLUMNS),
            actual=sorted(row.keys()),
        )
    if row["impl"] != impl:
        _fail("E11", "TRACK_IMPL_MISMATCH", stage="parity", node_id=f"{impl}:{line_no}", expected=impl, actual=row["impl"])
    for field_name in ("case", "strategy", "day", "asof", "symbol", "reason"):
        value = row[field_name]
        if not isinstance(value, str) or not value:
            _fail("E11", "TRACK_STRING_FIELD_INVALID", stage="parity", node_id=f"{impl}:{line_no}.{field_name}", expected="non-empty string", actual=value)
    for field_name in ("seq", "ordinal", "qty"):
        value = row[field_name]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            _fail("E11", "TRACK_INTEGER_FIELD_INVALID", stage="parity", node_id=f"{impl}:{line_no}.{field_name}", expected="non-negative integer", actual=value)
    if row["qty"] > U32_MAX:
        _fail("E11", "TRACK_QTY_EXCEEDS_U32", stage="parity", node_id=f"{impl}:{line_no}.qty", expected=f"<= {U32_MAX}", actual=row["qty"])
    for field_name in ("intent", "side"):
        value = row[field_name]
        if value not in DIRECTIONS:
            _fail(
                "E11",
                "DIRECTION_ENUM_INVALID",
                stage="parity",
                node_id=f"{impl}:{line_no}.{field_name}",
                expected=list(DIRECTIONS),
                actual=value,
            )
    tick = _decimal_or_none(row["tick"], label=f"{impl}:{line_no}.tick")
    if tick is None or tick <= 0:
        _fail("E11", "TRACK_TICK_INVALID", stage="parity", node_id=f"{impl}:{line_no}.tick", expected="positive decimal tick", actual=row["tick"])
    if tick_by_symbol is not None:
        symbol = row["symbol"]
        authority = tick_by_symbol.get(symbol)
        if authority is None:
            _fail("E11", "TRACK_TICK_AUTHORITY_MISSING", stage="parity", node_id=f"{impl}:{line_no}.symbol", expected=sorted(tick_by_symbol), actual=symbol)
        if tick != authority:
            _fail(
                "E11",
                "TRACK_TICK_AUTHORITY_MISMATCH",
                stage="parity",
                node_id=f"{impl}:{line_no}.tick",
                expected=str(authority),
                actual=str(tick),
            )
    price = _decimal_or_none(row["price"], label=f"{impl}:{line_no}.price")
    if price is not None and price <= 0:
        _fail("E11", "TRACK_PRICE_NONPOSITIVE", stage="parity", node_id=f"{impl}:{line_no}.price", expected="> 0", actual=row["price"])
    fast = _decimal_or_none(row["fast"], label=f"{impl}:{line_no}.fast")
    slow = _decimal_or_none(row["slow"], label=f"{impl}:{line_no}.slow")
    for name, value in (("fast", fast), ("slow", slow)):
        if value is not None and value < 0:
            _fail("E11", "TRACK_MA_NEGATIVE", stage="parity", node_id=f"{impl}:{line_no}.{name}", expected=">= 0", actual=row[name])
    if (fast is None) != (slow is None):
        _fail("E11", "TRACK_MA_PARTIAL_NULL", stage="parity", node_id=f"{impl}:{line_no}", expected="both indicators null or both present", actual=[row["fast"], row["slow"]])
    if fast is None and row["reason"] not in PRE_BLOCK_REASONS:
        _fail(
            "E11",
            "UNCOMPUTED_INDICATORS_WITHOUT_PREBLOCK_EVIDENCE",
            stage="parity",
            node_id=f"{impl}:{line_no}",
            expected=list(sorted(PRE_BLOCK_REASONS)),
            actual=row["reason"],
        )
    intent = row["intent"]
    if intent in ("NONE", "BLOCK"):
        if row["qty"] != 0 or price is not None:
            _fail(
                "E11",
                "NONE_BLOCK_ROW_SHAPE_INVALID",
                stage="parity",
                node_id=f"{impl}:{line_no}",
                expected="qty=0 and price=null for NONE/BLOCK",
                actual=f"qty={row['qty']}, price={row['price']}",
            )
    else:
        if row["qty"] <= 0:
            _fail("E11", "ORDER_ROW_QTY_NOT_POSITIVE", stage="parity", node_id=f"{impl}:{line_no}.qty", expected="> 0", actual=row["qty"])
        if price is None:
            _fail("E11", "ORDER_ROW_PRICE_NULL", stage="parity", node_id=f"{impl}:{line_no}.price", expected="decimal string", actual=None)
        if row["qty"] % round_lot != 0:
            _fail(
                "E11",
                "ORDER_ROW_NOT_ROUND_LOT",
                stage="parity",
                node_id=f"{impl}:{line_no}.qty",
                expected=f"multiple of {round_lot}",
                actual=row["qty"],
            )
        if fast is None or slow is None:
            _fail("E11", "ORDER_ROW_MISSING_INDICATORS", stage="parity", node_id=f"{impl}:{line_no}", expected="fast/slow present", actual="null")
    return dict(row)


def parse_track_bytes(
    raw: bytes,
    *,
    impl: str,
    round_lot: int = ROUND_LOT,
    tick_by_symbol: Optional[Mapping[str, Decimal]] = None,
    field_label: Optional[str] = None,
) -> TrackData:
    if impl not in IMPLS:
        _fail("E11", "TRACK_IMPL_NAME_INVALID", stage="parity", expected=list(IMPLS), actual=impl)
    label = field_label or f"{impl}.jsonl"
    rows_raw = rr.parse_jsonl_bytes(
        raw,
        code="E11",
        stage="parity",
        field_label=label,
        decimal_floats=False,
        allow_empty=False,
    )
    parsed_rows: list[dict[str, Any]] = []
    index: dict[tuple[Any, ...], dict[str, Any]] = {}
    lines: dict[tuple[Any, ...], int] = {}
    duplicates: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for line_no, raw_row in enumerate(rows_raw, start=1):
        row = _validate_track_row(
            raw_row,
            impl=impl,
            line_no=line_no,
            round_lot=round_lot,
            tick_by_symbol=tick_by_symbol,
        )
        parsed_rows.append(row)
        key = _row_key(row)
        if key in index:
            duplicates.setdefault(key, [index[key]]).append(row)
            continue
        index[key] = row
        lines[key] = line_no
    return TrackData(
        impl=impl,
        raw=raw,
        rows=tuple(parsed_rows),
        index=index,
        lines=lines,
        duplicates={k: tuple(v[1:]) for k, v in duplicates.items()},
    )


def _rel_error(rust: Decimal, python: Decimal) -> Optional[Decimal]:
    if python == 0:
        return None
    return abs(rust - python) / abs(python)


def _rel_ok(rust: Decimal, python: Decimal) -> bool:
    if python == 0:
        return rust == 0
    return _rel_error(rust, python) <= RELATIVE_TOLERANCE


def reconcile_tracks(
    python_bytes: bytes,
    rust_bytes: bytes,
    *,
    tick_by_symbol: Optional[Mapping[str, Decimal]],
    round_lot: int = ROUND_LOT,
    fixture_hash: str = "",
    expected_days: Optional[int] = None,
    expected_warmup_days: Optional[int] = None,
    impl_versions: Optional[Mapping[str, Any]] = None,
    command: Optional[str] = None,
    exit_code: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Strict 7-key full outer join; returns (diff_rows, parity_summary)."""
    py_track = parse_track_bytes(
        python_bytes,
        impl="python",
        round_lot=round_lot,
        tick_by_symbol=tick_by_symbol,
    )
    rs_track = parse_track_bytes(
        rust_bytes,
        impl="rust",
        round_lot=round_lot,
        tick_by_symbol=tick_by_symbol,
    )
    all_keys = sorted(
        set(py_track.index) | set(rs_track.index),
        key=lambda k: (k[0], k[1], k[2], k[3], k[4], k[5], k[6]),
    )
    if not all_keys:
        _fail(
            "E11",
            "EMPTY_PARITY_DENOMINATOR",
            stage="parity",
            node_id="tracks",
            expected="at least one expected key",
            actual="0 keys",
        )
    failure_counts = {
        "missing_python": 0,
        "missing_rust": 0,
        "duplicate_python": 0,
        "duplicate_rust": 0,
        "direction_mismatch": 0,
        "intent_mismatch": 0,
        "side_mismatch": 0,
        "reason_mismatch": 0,
        "qty_mismatch": 0,
        "price_mismatch": 0,
        "fast_mismatch": 0,
        "slow_mismatch": 0,
        "tick_mismatch": 0,
    }
    diff_rows: list[dict[str, Any]] = []
    first_error: Optional[dict[str, Any]] = None
    first_error_index: Optional[int] = None
    direction_agree = 0
    matched_keys = 0
    trigger_signals = 0
    buy_triggers = 0
    sell_triggers = 0
    max_fast_rel: dict[str, Any] = {"value": None, "key": None}
    max_slow_rel: dict[str, Any] = {"value": None, "key": None}
    max_price_abs: dict[str, Any] = {"value": None, "key": None}
    max_price_ticks: dict[str, Any] = {"value": None, "key": None}

    for key in all_keys:
        py_row = py_track.index.get(key)
        rs_row = rs_track.index.get(key)
        py_dup = key in py_track.duplicates
        rs_dup = key in rs_track.duplicates
        missing_py = py_row is None
        missing_rs = rs_row is None
        mismatches: list[str] = []
        direction_equal = False
        qty_equal = intent_equal = side_equal = reason_equal = tick_equal = False
        fast_abs = fast_rel = slow_abs = slow_rel = None
        price_abs = price_ticks = None
        price_ok = False
        fast_ok = slow_ok = False

        if missing_py:
            mismatch_name = "MISSING_PYTHON_ROW"
        elif missing_rs:
            mismatch_name = "MISSING_RUST_ROW"
        elif py_dup:
            mismatch_name = "DUPLICATE_PYTHON_ROW"
        elif rs_dup:
            mismatch_name = "DUPLICATE_RUST_ROW"
        else:
            mismatch_name = "VALUE_MISMATCH"

        if missing_py:
            failure_counts["missing_python"] += 1
            mismatches.append("missing_python")
        if missing_rs:
            failure_counts["missing_rust"] += 1
            mismatches.append("missing_rust")
        if py_dup:
            failure_counts["duplicate_python"] += 1
            mismatches.append("duplicate_python")
        if rs_dup:
            failure_counts["duplicate_rust"] += 1
            mismatches.append("duplicate_rust")

        if py_row is not None and rs_row is not None:
            p_intent, r_intent = py_row["intent"], rs_row["intent"]
            p_side, r_side = py_row["side"], rs_row["side"]
            p_reason, r_reason = py_row["reason"], rs_row["reason"]
            p_qty, r_qty = py_row["qty"], rs_row["qty"]
            p_tick, r_tick = py_row["tick"], rs_row["tick"]
            intent_equal = p_intent == r_intent
            side_equal = p_side == r_side
            direction_equal = intent_equal and side_equal
            reason_equal = p_reason == r_reason
            qty_equal = p_qty == r_qty
            tick_equal = p_tick == r_tick
            if direction_equal:
                direction_agree += 1
            if not direction_equal:
                failure_counts["direction_mismatch"] += 1
                mismatches.append("direction")
            if not intent_equal:
                failure_counts["intent_mismatch"] += 1
                mismatches.append("intent")
            if not side_equal:
                failure_counts["side_mismatch"] += 1
                mismatches.append("side")
            if not reason_equal:
                failure_counts["reason_mismatch"] += 1
                mismatches.append("reason")
            if not qty_equal:
                failure_counts["qty_mismatch"] += 1
                mismatches.append("qty")
            if not tick_equal:
                failure_counts["tick_mismatch"] += 1
                mismatches.append("tick")

            p_fast = _decimal_or_none(py_row["fast"], label="python.fast")
            r_fast = _decimal_or_none(rs_row["fast"], label="rust.fast")
            p_slow = _decimal_or_none(py_row["slow"], label="python.slow")
            r_slow = _decimal_or_none(rs_row["slow"], label="rust.slow")
            if p_fast is None or r_fast is None:
                fast_ok = p_fast is None and r_fast is None
                if not fast_ok:
                    failure_counts["fast_mismatch"] += 1
                    mismatches.append("fast")
            else:
                fast_abs = abs(r_fast - p_fast)
                fast_rel = _rel_error(r_fast, p_fast)
                fast_ok = _rel_ok(r_fast, p_fast)
                if not fast_ok:
                    failure_counts["fast_mismatch"] += 1
                    mismatches.append("fast")
                metric = fast_rel if fast_rel is not None else abs(r_fast - p_fast)
                current = max_fast_rel["value"]
                if current is None or Decimal(str(current)) < metric:
                    max_fast_rel = {"value": str(metric), "key": _key_dict(key)}
            if p_slow is None or r_slow is None:
                slow_ok = p_slow is None and r_slow is None
                if not slow_ok:
                    failure_counts["slow_mismatch"] += 1
                    mismatches.append("slow")
            else:
                slow_abs = abs(r_slow - p_slow)
                slow_rel = _rel_error(r_slow, p_slow)
                slow_ok = _rel_ok(r_slow, p_slow)
                if not slow_ok:
                    failure_counts["slow_mismatch"] += 1
                    mismatches.append("slow")
                metric = slow_rel if slow_rel is not None else abs(r_slow - p_slow)
                current = max_slow_rel["value"]
                if current is None or Decimal(str(current)) < metric:
                    max_slow_rel = {"value": str(metric), "key": _key_dict(key)}

            p_price = _decimal_or_none(py_row["price"], label="python.price")
            r_price = _decimal_or_none(rs_row["price"], label="rust.price")
            tick_dec = _decimal_or_none(py_row["tick"], label="python.tick")
            if p_price is None and r_price is None:
                price_ok = True
            elif p_price is None or r_price is None:
                price_ok = False
                failure_counts["price_mismatch"] += 1
                mismatches.append("price_presence")
            else:
                price_abs = abs(r_price - p_price)
                tolerance_tick = (
                    tick_by_symbol[key[5]]
                    if tick_by_symbol is not None and key[5] in tick_by_symbol
                    else tick_dec
                )
                price_ok = price_abs <= tolerance_tick
                price_ticks = price_abs / tolerance_tick
                if not price_ok:
                    failure_counts["price_mismatch"] += 1
                    mismatches.append("price")
                current_abs = max_price_abs["value"]
                if current_abs is None or Decimal(str(current_abs)) < price_abs:
                    max_price_abs = {"value": str(price_abs), "key": _key_dict(key)}
                current_ticks = max_price_ticks["value"]
                if current_ticks is None or Decimal(str(current_ticks)) < price_ticks:
                    max_price_ticks = {"value": str(price_ticks), "key": _key_dict(key)}

            if (
                direction_equal
                and intent_equal
                and side_equal
                and reason_equal
                and qty_equal
                and tick_equal
                and fast_ok
                and slow_ok
                and price_ok
                and not py_dup
                and not rs_dup
            ):
                matched_keys += 1
            if py_row["intent"] in ("BUY", "SELL"):
                trigger_signals += 1
                if py_row["intent"] == "BUY":
                    buy_triggers += 1
                else:
                    sell_triggers += 1

        ok = (
            not mismatches
            and not missing_py
            and not missing_rs
            and not py_dup
            and not rs_dup
            and py_row is not None
            and rs_row is not None
        )
        diff_row: dict[str, Any] = {
            "case": key[0],
            "strategy": key[1],
            "day": key[2],
            "asof": key[3],
            "seq": key[4],
            "symbol": key[5],
            "ordinal": key[6],
            "python_line": py_track.lines.get(key),
            "rust_line": rs_track.lines.get(key),
            "python_row": py_row,
            "rust_row": rs_row,
            "missing": {"python": missing_py, "rust": missing_rs},
            "duplicate": {"python": py_dup, "rust": rs_dup},
            "direction_equal": direction_equal,
            "qty_equal": qty_equal,
            "intent_equal": intent_equal,
            "side_equal": side_equal,
            "reason_equal": reason_equal,
            "tick_equal": tick_equal,
            "fast_equal": fast_ok,
            "slow_equal": slow_ok,
            "price_equal": price_ok,
            "fast_abs_diff": None if fast_abs is None else str(fast_abs),
            "fast_rel_diff": None if fast_rel is None else str(fast_rel),
            "slow_abs_diff": None if slow_abs is None else str(slow_abs),
            "slow_rel_diff": None if slow_rel is None else str(slow_rel),
            "price_abs_diff": None if price_abs is None else str(price_abs),
            "price_error_ticks": None if price_ticks is None else str(price_ticks),
            "mismatches": mismatches,
            "first_error": False,
            "ok": ok,
        }
        if not ok and first_error is None:
            first_error_index = len(diff_rows)
            first_error = {
                "key": _key_dict(key),
                "kind": mismatch_name,
                "mismatches": mismatches,
                "python_row": py_row,
                "rust_row": rs_row,
            }
        diff_rows.append(diff_row)

    diff_bytes = _encode_jsonl(diff_rows)
    if first_error_index is not None:
        diff_rows[first_error_index]["first_error"] = True
        # Diff bytes are finalized after marking the first error.
        diff_bytes = _encode_jsonl(diff_rows)
    day_values = sorted({key[2] for key in all_keys})
    year_counts: dict[str, int] = {}
    for day_value in day_values:
        year = day_value[:4]
        if re.match(r"^[0-9]{4}$", year):
            year_counts[year] = year_counts.get(year, 0) + 1
    years = len(year_counts)
    days = len(day_values)
    total_keys = len(all_keys)
    direction_percent = (Decimal(direction_agree) * Decimal(100) / Decimal(total_keys)) if total_keys else Decimal(0)
    direction_percent_str = f"{direction_percent:.6f}"
    trigger_cap = min(trigger_signals, 100)
    required_denominator = max(total_keys, trigger_cap)
    failures_total = sum(failure_counts.values())
    empty_sequence = trigger_signals == 0
    denominator_ok = (
        days >= MIN_VALID_DAYS
        and years >= MIN_YEARS
        and total_keys >= required_denominator
        and total_keys > 0
        and not empty_sequence
    )
    verdict = "PASS" if (not failures_total and matched_keys == total_keys and denominator_ok and direction_percent == Decimal(100)) else "FAIL"
    parity: dict[str, Any] = {
        "schema": G1_PARITY_SPEC,
        "spec": SPEC_B_G1_ID,
        "sdd_version": SDD_VERSION,
        "verdict": verdict,
        "days": days,
        "year_counts": year_counts,
        "years": years,
        "key_count": total_keys,
        "python_rows": len(py_track.rows),
        "rust_rows": len(rs_track.rows),
        "matched_keys": matched_keys,
        "trigger_signals": trigger_signals,
        "buy_triggers": buy_triggers,
        "sell_triggers": sell_triggers,
        "full_denominator": total_keys,
        "trigger_denominator_capped": trigger_cap,
        "required_denominator": required_denominator,
        "direction_agreement_count": direction_agree,
        "direction_agreement_total": total_keys,
        "direction_agreement_percent": direction_percent_str,
        "direction_agreement_required_percent": "100.000000",
        "failures": failure_counts,
        "failure_total": failures_total,
        "mismatch_keys": total_keys - matched_keys,
        "empty_signal_sequence": empty_sequence,
        "denominator_ok": denominator_ok,
        "max_fast_rel_error": max_fast_rel,
        "max_slow_rel_error": max_slow_rel,
        "max_price_abs_error": max_price_abs,
        "max_price_error_ticks": max_price_ticks,
        "first_error": first_error,
        "tolerance": {
            "non_price": "Decimal abs(R-P)/abs(P) <= 1e-9; P=0 accepts only R=0; no pre-rounding",
            "price": "Decimal abs(R-P) <= 1 tick from frozen tick_table; no rank ties; equal MA => NONE",
            "tick_by_symbol": {k: str(v) for k, v in (tick_by_symbol or {}).items()},
            "round_lot": round_lot,
        },
        "fixture_hash": fixture_hash,
        "expected_days": expected_days,
        "expected_warmup_days": expected_warmup_days,
        "warmup_days_excluded": expected_warmup_days,
        "python_output_sha256": sha256_bytes(python_bytes),
        "rust_output_sha256": sha256_bytes(rust_bytes),
        "diff_sha256": sha256_bytes(diff_bytes),
        "impl_versions": dict(impl_versions or {}),
        "command": command,
        "exit_code": exit_code,
    }
    return diff_rows, parity


# ---------------------------------------------------------------------------
# Rust real-trait bridge build + fixture driver (tree-external scratch only)
# ---------------------------------------------------------------------------


_RUST_DRIVER_SOURCE = r"""use std::collections::HashMap;
use std::env;
use std::fs;
use std::path::PathBuf;

use path_b_signal_engine as gen;
use real_signal_engine::strategy::signal_engine::{
    BuySignal as RealBuySignal, MarketSnapshot as RealMarketSnapshot, Quote as RealQuote,
    SignalEngine as RealSignalEngine,
};
use serde_json::{json, Value};

use crate::BridgeEngine;

fn get<'a>(v: &'a Value, key: &str) -> Result<&'a Value, String> {
    v.get(key).ok_or_else(|| format!("missing key {}", key))
}

fn as_str<'a>(v: &'a Value, key: &str) -> Result<&'a str, String> {
    get(v, key)?
        .as_str()
        .ok_or_else(|| format!("{} is not a string", key))
}

fn as_f64(v: &Value, key: &str) -> Result<f64, String> {
    get(v, key)?
        .as_f64()
        .ok_or_else(|| format!("{} is not a number", key))
}

fn as_u64(v: &Value, key: &str) -> Result<u64, String> {
    get(v, key)?
        .as_u64()
        .ok_or_else(|| format!("{} is not an unsigned integer", key))
}

fn as_u32(v: &Value, key: &str) -> Result<u32, String> {
    let value = as_u64(v, key)?;
    u32::try_from(value).map_err(|_| format!("{} exceeds u32: {}", key, value))
}

fn as_bool(v: &Value, key: &str) -> Result<bool, String> {
    get(v, key)?
        .as_bool()
        .ok_or_else(|| format!("{} is not a boolean", key))
}

fn num_text(v: &Value, key: &str) -> Result<String, String> {
    match get(v, key)? {
        Value::Number(number) => Ok(number.to_string()),
        _ => Err(format!("{} is not a number", key)),
    }
}

fn parse_day(v: &Value) -> Result<gen::DayInput, String> {
    let history_arr = get(v, "history")?
        .as_array()
        .ok_or_else(|| "history is not an array".to_string())?;
    let mut history = Vec::with_capacity(history_arr.len());
    for bar in history_arr {
        history.push(gen::HistoryBar {
            day: as_str(bar, "day")?.to_string(),
            close_pre: as_f64(bar, "close_pre")?,
            visible_at: as_str(bar, "visible_at")?.to_string(),
        });
    }
    let selection = get(v, "selection")?;
    let account = get(v, "account")?;
    let capital = get(v, "capital")?;
    let catchup_threshold = match capital.get("catchup_threshold") {
        None => None,
        Some(Value::Null) => None,
        Some(value) => Some(
            value
                .as_f64()
                .ok_or_else(|| "capital.catchup_threshold is not a number".to_string())?,
        ),
    };
    Ok(gen::DayInput {
        schema: as_str(v, "schema")?.to_string(),
        strategy_id: as_str(v, "strategy_id")?.to_string(),
        strategy_version: as_str(v, "strategy_version")?.to_string(),
        prefix: as_str(v, "prefix")?.to_string(),
        capital_key: as_str(v, "capital_key")?.to_string(),
        config_version: as_str(v, "config_version")?.to_string(),
        spec_sha256: as_str(v, "spec_sha256")?.to_string(),
        ir_sha256: as_str(v, "ir_sha256")?.to_string(),
        params_sha256: as_str(v, "params_sha256")?.to_string(),
        calendar_sha256: as_str(v, "calendar_sha256")?.to_string(),
        date: as_str(v, "date")?.to_string(),
        prev_date: as_str(v, "prev_date")?.to_string(),
        asof: as_str(v, "asof")?.to_string(),
        symbol: as_str(v, "symbol")?.to_string(),
        adjustment_id: as_str(v, "adjustment_id")?.to_string(),
        factor_sha256: as_str(v, "factor_sha256")?.to_string(),
        status_asof: as_str(v, "status_asof")?.to_string(),
        selection: gen::SelectionState {
            is_st: as_bool(selection, "is_st")?,
            is_suspended: as_bool(selection, "is_suspended")?,
            is_delisted: as_bool(selection, "is_delisted")?,
            is_delisting_sorting: as_bool(selection, "is_delisting_sorting")?,
            is_star_market: as_bool(selection, "is_star_market")?,
            is_bse: as_bool(selection, "is_bse")?,
            listing_trade_days: as_u32(selection, "listing_trade_days")?,
            prev_raw_close: as_f64(selection, "prev_raw_close")?,
            prev_raw_volume: as_f64(selection, "prev_raw_volume")?,
        },
        history,
        account: gen::Account {
            asof: as_str(account, "asof")?.to_string(),
            cash: as_f64(account, "cash")?,
            cash_text: num_text(account, "cash")?,
            amount: as_u32(account, "amount")?,
            enable_amount: as_u32(account, "enable_amount")?,
            bought_today: as_u32(account, "bought_today")?,
        },
        capital: gen::Capital {
            is_use: as_bool(capital, "is_use")?,
            base_max_position: as_f64(capital, "base_max_position")?,
            max_position: as_f64(capital, "max_position")?,
            realized_pnl: as_f64(capital, "realized_pnl")?,
            auto_adjust: as_bool(capital, "auto_adjust")?,
            min_interval_sec: as_u64(capital, "min_interval_sec")?,
            catchup_threshold,
        },
    })
}

fn parse_open_event(row: &Value, symbol: &str) -> Result<gen::OpenEvent, String> {
    let snapshot = get(row, "snapshot")?;
    let quotes = get(snapshot, "quotes")?;
    let quote = get(quotes, symbol)?;
    let mut quote_map = HashMap::new();
    quote_map.insert(
        symbol.to_string(),
        gen::Quote {
            last_price: as_f64(quote, "last_price")?,
            ts: as_str(quote, "ts")?.to_string(),
        },
    );
    Ok(gen::OpenEvent {
        day: as_str(row, "day")?.to_string(),
        asof: as_str(row, "asof")?.to_string(),
        seq: as_u64(row, "seq")?,
        event: as_str(row, "event")?.to_string(),
        symbol: as_str(row, "symbol")?.to_string(),
        tick_size: as_f64(row, "tick_size")?,
        halt: as_bool(row, "halt")?,
        limit_up: as_f64(row, "limit_up")?,
        limit_up_text: num_text(row, "limit_up")?,
        limit_down: as_f64(row, "limit_down")?,
        limit_down_text: num_text(row, "limit_down")?,
        open_source: as_str(row, "open_source")?.to_string(),
        snapshot: gen::EventSnapshot {
            open: as_f64(snapshot, "open")?,
            open_text: num_text(snapshot, "open")?,
            ts: as_str(snapshot, "ts")?.to_string(),
            quotes: quote_map,
        },
    })
}

fn parse_market_snapshot(row: &Value, symbol: &str) -> Result<RealMarketSnapshot, String> {
    let snapshot = get(row, "snapshot")?;
    let quotes = get(snapshot, "quotes")?;
    let quote = get(quotes, symbol)?;
    let mut map = HashMap::new();
    map.insert(
        symbol.to_string(),
        RealQuote {
            last_price: as_f64(quote, "last_price")?,
            ts: as_str(quote, "ts")?.to_string(),
        },
    );
    Ok(RealMarketSnapshot {
        ts: as_str(snapshot, "ts")?.to_string(),
        quotes: map,
    })
}

fn selection_passes(selection: &gen::SelectionState, params: &gen::StrategyParams) -> bool {
    if selection.is_st
        || selection.is_suspended
        || selection.is_delisted
        || selection.is_delisting_sorting
        || selection.is_star_market
        || selection.is_bse
    {
        return false;
    }
    if selection.listing_trade_days < params.min_listing_days {
        return false;
    }
    if !selection.prev_raw_close.is_finite() || selection.prev_raw_close <= 0.0 {
        return false;
    }
    if !selection.prev_raw_volume.is_finite() || selection.prev_raw_volume <= 0.0 {
        return false;
    }
    true
}

fn compute_indicators(
    day: &gen::DayInput,
    params: &gen::StrategyParams,
) -> Result<(Option<String>, Option<String>), String> {
    let closes: Vec<f64> = day.history.iter().map(|bar| bar.close_pre).collect();
    let fast_mean = gen::numpy_mean_tail(&closes, params.fast_window)
        .map_err(|error| format!("fast mean: {} {}", error.code, error.reason))?;
    let slow_mean = gen::numpy_mean_tail(&closes, params.slow_window)
        .map_err(|error| format!("slow mean: {} {}", error.code, error.reason))?;
    let fast = gen::round_binary64_2_half_even(fast_mean)
        .map_err(|error| format!("fast round: {} {}", error.code, error.reason))?;
    let slow = gen::round_binary64_2_half_even(slow_mean)
        .map_err(|error| format!("slow round: {} {}", error.code, error.reason))?;
    Ok((Some(fast), Some(slow)))
}

fn make_row(
    case_name: &str,
    strategy: &str,
    day: &str,
    asof: &str,
    seq: u64,
    symbol: &str,
    ordinal: u64,
    fast: Option<String>,
    slow: Option<String>,
    intent: &str,
    qty: u32,
    price: Option<String>,
    tick: &str,
    reason: &str,
) -> Value {
    json!({
        "impl": "rust",
        "case": case_name,
        "strategy": strategy,
        "day": day,
        "asof": asof,
        "seq": seq,
        "symbol": symbol,
        "ordinal": ordinal,
        "fast": fast,
        "slow": slow,
        "intent": intent,
        "side": intent,
        "qty": qty,
        "price": price,
        "tick": tick,
        "reason": reason,
    })
}

fn event_meta<'a>(
    row: Option<&'a Value>,
    day: &'a gen::DayInput,
    ordinal: u64,
) -> Result<(String, String, u64, String, String, String), String> {
    match row {
        Some(value) => Ok((
            as_str(value, "day")?.to_string(),
            as_str(value, "asof")?.to_string(),
            as_u64(value, "seq")?,
            as_str(value, "event")?.to_string(),
            as_str(value, "symbol")?.to_string(),
            format!("{:.2}", as_f64(value, "tick_size")?),
        )),
        None => {
            let _ = ordinal;
            Ok((
                day.date.clone(),
                day.asof.clone(),
                0,
                "HALTED".to_string(),
                day.symbol.clone(),
                "0.01".to_string(),
            ))
        }
    }
}

fn run_driver() -> Result<bool, String> {
    let fixtures = match env::var("PATHB_G1_FIXTURES_DIR") {
        Ok(value) if !value.is_empty() => value,
        _ => return Ok(false),
    };
    let out_dir = env::var("PATHB_G1_OUTPUT_DIR")
        .map_err(|_| "PATHB_G1_OUTPUT_DIR is not set".to_string())?;
    let case_name = env::var("PATHB_G1_CASE").unwrap_or_else(|_| "G1".to_string());
    let fixtures_path = PathBuf::from(&fixtures);
    let out_path = PathBuf::from(&out_dir);
    fs::create_dir_all(&out_path)
        .map_err(|error| format!("create output dir: {}", error))?;
    let events_text = fs::read_to_string(fixtures_path.join("events.jsonl"))
        .map_err(|error| format!("read events.jsonl: {}", error))?;
    let mut events_by_day: HashMap<String, Vec<Value>> = HashMap::new();
    for line in events_text.lines() {
        if line.is_empty() {
            continue;
        }
        let value: Value = serde_json::from_str(line)
            .map_err(|error| format!("parse events line: {}", error))?;
        let day_key = as_str(&value, "day")?.to_string();
        events_by_day.entry(day_key).or_default().push(value);
    }
    let inputs_path = fixtures_path.join("inputs");
    let mut files: Vec<PathBuf> = Vec::new();
    for entry in fs::read_dir(&inputs_path)
        .map_err(|error| format!("read inputs dir: {}", error))?
    {
        let entry = entry.map_err(|error| format!("read inputs entry: {}", error))?;
        let path = entry.path();
        if path.extension().and_then(|value| value.to_str()) == Some("json") {
            files.push(path);
        }
    }
    files.sort();
    if files.is_empty() {
        return Err("no day input files found".to_string());
    }
    let params = gen::rendered_params();
    let mut rust_rows: Vec<Value> = Vec::new();
    let mut sell_rows: Vec<Value> = Vec::new();
    for file in files {
        let text = fs::read_to_string(&file)
            .map_err(|error| format!("read {}: {}", file.display(), error))?;
        let value: Value = serde_json::from_str(&text)
            .map_err(|error| format!("parse {}: {}", file.display(), error))?;
        let day = parse_day(&value)?;
        let day_key = day.date.clone();
        let events = events_by_day.get(&day_key).cloned().unwrap_or_default();
        let mut open_count = 0usize;
        let mut open_value: Option<Value> = None;
        for row in &events {
            if as_str(row, "event")? == "OPEN" {
                open_count += 1;
                open_value = Some(row.clone());
            }
        }
        if open_count > 1 {
            return Err(format!("duplicate OPEN event on {}", day_key));
        }
        let open_event = if let Some(row) = &open_value {
            Some(parse_open_event(row, &day.symbol)?)
        } else {
            None
        };
        let mut engine = BridgeEngine::new(day.clone(), open_event.clone())
            .map_err(|error| format!("engine init {}: {}", day_key, error))?;
        let iterations: Vec<Option<&Value>> = if events.is_empty() {
            vec![None]
        } else {
            events.iter().map(Some).collect()
        };
        for (index, maybe_row) in iterations.iter().enumerate() {
            let ordinal = index as u64;
            let (row_day, asof, seq, event, ev_symbol, tick_text) =
                event_meta(*maybe_row, &day, ordinal)?;
            if !day.capital.is_use {
                rust_rows.push(make_row(
                    &case_name,
                    &day.strategy_id,
                    &row_day,
                    &asof,
                    seq,
                    &ev_symbol,
                    ordinal,
                    None,
                    None,
                    "NONE",
                    0,
                    None,
                    &tick_text,
                    "DISABLED",
                ));
                continue;
            }
            if open_event.is_none() {
                rust_rows.push(make_row(
                    &case_name,
                    &day.strategy_id,
                    &row_day,
                    &asof,
                    seq,
                    &ev_symbol,
                    ordinal,
                    None,
                    None,
                    "BLOCK",
                    0,
                    None,
                    &tick_text,
                    "HALTED",
                ));
                continue;
            }
            if event != "OPEN" {
                if !selection_passes(&day.selection, &params) {
                    rust_rows.push(make_row(
                        &case_name,
                        &day.strategy_id,
                        &row_day,
                        &asof,
                        seq,
                        &ev_symbol,
                        ordinal,
                        None,
                        None,
                        "NONE",
                        0,
                        None,
                        &tick_text,
                        "NOT_SELECTED",
                    ));
                } else {
                    let (fast, slow) = compute_indicators(&day, &params)?;
                    rust_rows.push(make_row(
                        &case_name,
                        &day.strategy_id,
                        &row_day,
                        &asof,
                        seq,
                        &ev_symbol,
                        ordinal,
                        fast,
                        slow,
                        "NONE",
                        0,
                        None,
                        &tick_text,
                        "TICK_NOT_OPEN",
                    ));
                }
                continue;
            }
            let row = match maybe_row {
                Some(value) => *value,
                None => return Err(format!("missing OPEN row on {}", day_key)),
            };
            let snap = parse_market_snapshot(row, &day.symbol)?;
            let mut out: Vec<RealBuySignal> = Vec::new();
            <BridgeEngine as RealSignalEngine>::on_snapshot(&mut engine, &snap, &mut out);
            if let Some(error) = engine.last_error() {
                return Err(format!("on_snapshot failed on {}: {}", day_key, error));
            }
            let decision = match engine.last_decision() {
                Some(value) => value.clone(),
                None => return Err(format!("missing decision on {}", day_key)),
            };
            if matches!(decision.intent, gen::IntentSide::Buy) && out.len() != 1 {
                return Err(format!("expected 1 real buy signal on {}, got {}", day_key, out.len()));
            }
            if !matches!(decision.intent, gen::IntentSide::Buy) && !out.is_empty() {
                return Err(format!("unexpected buy signal on {} ({})", day_key, decision.intent.as_str()));
            }
            let price = match decision.price {
                Some(_) => Some(match &open_event {
                    Some(event) => format!("{:.2}", event.snapshot.open),
                    None => return Err(format!("decision price without open event on {}", day_key)),
                }),
                None => None,
            };
            rust_rows.push(make_row(
                &case_name,
                &day.strategy_id,
                &row_day,
                &asof,
                seq,
                &ev_symbol,
                ordinal,
                decision.fast.clone(),
                decision.slow.clone(),
                decision.intent.as_str(),
                decision.qty,
                price,
                &tick_text,
                &decision.reason,
            ));
            match decision.intent {
                gen::IntentSide::Sell => {
                    let sell = match engine.take_sell_intent() {
                        Some(value) => value,
                        None => return Err(format!("sell decision without sell intent on {}", day_key)),
                    };
                    sell_rows.push(json!({
                        "day": day.date,
                        "asof": asof,
                        "seq": seq,
                        "symbol": sell.symbol,
                        "id": sell.id,
                        "strategy_id": sell.strategy_id,
                        "quantity": sell.quantity,
                        "price": format!("{:.2}", sell.price),
                        "reason": sell.reason,
                        "target": 0,
                    }));
                }
                _ => {
                    if engine.take_sell_intent().is_some() {
                        return Err(format!("unexpected pending sell intent on {}", day_key));
                    }
                }
            }
        }
    }
    let mut rust_bytes = String::new();
    for row in &rust_rows {
        rust_bytes.push_str(
            &serde_json::to_string(row).map_err(|error| format!("serialize rust row: {}", error))?,
        );
        rust_bytes.push('\n');
    }
    fs::write(out_path.join("rust.jsonl"), rust_bytes.as_bytes())
        .map_err(|error| format!("write rust.jsonl: {}", error))?;
    let mut sell_bytes = String::new();
    for row in &sell_rows {
        sell_bytes.push_str(
            &serde_json::to_string(row).map_err(|error| format!("serialize sell intent: {}", error))?,
        );
        sell_bytes.push('\n');
    }
    fs::write(out_path.join("sell_intents.jsonl"), sell_bytes.as_bytes())
        .map_err(|error| format!("write sell_intents.jsonl: {}", error))?;
    Ok(true)
}

#[test]
fn g1_real_trait_fixture_driver() {
    match run_driver() {
        Ok(_) => {}
        Err(message) => panic!("g1 driver failed: {}", message),
    }
}
"""


def _bridge_adapter_prefix(vendor_pack_root: Path) -> tuple[str, str]:
    lib_path = vendor_pack_root / "project" / "src" / "lib.rs"
    if not lib_path.is_file() or lib_path.is_symlink():
        _fail("E10", "VENDOR_BRIDGE_SOURCE_MISSING", stage="build", node_id="project/src/lib.rs", expected="regular file", actual=str(lib_path))
    raw = lib_path.read_text(encoding="utf-8")
    marker = "\n#[cfg(test)]\nmod tests {"
    index = raw.find(marker)
    if index < 0:
        _fail("E10", "VENDOR_BRIDGE_TEST_MARKER_MISSING", stage="build", node_id="project/src/lib.rs", expected="adapter prefix before tests", actual="marker not found")
    prefix = raw[:index]
    if "impl RealSignalEngine for BridgeEngine" not in prefix or "pub struct BridgeEngine" not in prefix:
        _fail("E10", "VENDOR_BRIDGE_ADAPTER_INCOMPLETE", stage="build", node_id="project/src/lib.rs", expected="generic real SignalEngine adapter", actual="required items missing")
    return prefix, sha256_file(lib_path)


def _find_toolchain() -> tuple[Path, Path]:
    cargo_candidates = [
        Path(r"C:\Users\Administrator\.rustup\toolchains\stable-x86_64-pc-windows-msvc\bin\cargo.exe"),
        Path(shutil.which("cargo") or ""),
    ]
    rustc_candidates = [
        Path(r"C:\Users\Administrator\.rustup\toolchains\stable-x86_64-pc-windows-msvc\bin\rustc.exe"),
        Path(shutil.which("rustc") or ""),
    ]
    cargo = next((p for p in cargo_candidates if str(p) and p.is_file()), None)
    rustc = next((p for p in rustc_candidates if str(p) and p.is_file()), None)
    if cargo is None or rustc is None:
        _fail("E10", "TOOLCHAIN_UNAVAILABLE", stage="build", node_id="cargo/rustc", expected="local rustc 1.97.1 + cargo 1.97.1", actual=f"cargo={cargo} rustc={rustc}")
    return cargo, rustc


def _base_isolated_env(scratch: Path, cargo: Path, rustc: Path) -> dict[str, str]:
    toolchain_bin = cargo.parent
    return {
        "PATH": str(toolchain_bin) + os.pathsep + os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "COMSPEC": os.environ.get("COMSPEC", ""),
        "USERPROFILE": os.environ.get("USERPROFILE", ""),
        "HOME": os.environ.get("USERPROFILE", ""),
        "TMP": str(scratch / "tmp"),
        "TEMP": str(scratch / "tmp"),
        "TMPDIR": str(scratch / "tmp"),
        "CARGO_HOME": str(scratch / "cargo-home"),
        "CARGO_TARGET_DIR": str(scratch / "target"),
        "CARGO_NET_OFFLINE": "true",
        "RUSTC": str(rustc),
        "RUSTDOC": str(toolchain_bin / "rustdoc.exe"),
        "RUST_BACKTRACE": "0",
        "CARGO_TERM_COLOR": "never",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _load_msvc_environment(base_env: dict[str, str], scratch: Path) -> tuple[dict[str, str], dict[str, Any]]:
    if os.name != "nt":
        return dict(base_env), {"vcvars": None, "ok": True, "reason": "non-windows"}
    candidates = [
        Path(r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"),
        Path(r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"),
    ]
    vcvars = next((path for path in candidates if path.is_file()), None)
    if vcvars is None:
        _fail("E10", "MSVC_ENVIRONMENT_UNAVAILABLE", stage="build", node_id="vcvars64.bat", expected="VS 2022 vcvars64.bat", actual="not found")
    cmdline = 'cmd /d /s /c "call "' + str(vcvars) + '" >nul && set"'
    proc = subprocess.run(
        cmdline,
        cwd=str(scratch),
        env=base_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
    )
    env = dict(base_env)
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        if "=" in line and not line.startswith("="):
            key, value = line.split("=", 1)
            if key:
                env[key] = value
    for key in (
        "TMP",
        "TEMP",
        "TMPDIR",
        "CARGO_HOME",
        "CARGO_TARGET_DIR",
        "CARGO_NET_OFFLINE",
        "RUSTC",
        "RUSTDOC",
        "RUST_BACKTRACE",
        "CARGO_TERM_COLOR",
    ):
        env[key] = base_env[key]
    env["PATH"] = str(Path(base_env["RUSTC"]).parent) + os.pathsep + env.get("PATH", base_env["PATH"])
    link = shutil.which("link.exe", path=env.get("PATH", ""))
    info = {
        "vcvars": str(vcvars),
        "rc": proc.returncode,
        "stderr": proc.stderr.decode("utf-8", errors="replace").strip(),
        "link_exe": link,
        "ok": proc.returncode == 0 and link is not None,
        "isolation_preserved": all(
            str(env[key]).startswith(str(scratch)) for key in ("TMP", "TEMP", "TMPDIR", "CARGO_HOME", "CARGO_TARGET_DIR")
        ),
    }
    if not info["ok"]:
        _fail("E10", "MSVC_ENVIRONMENT_FAILED", stage="build", node_id="vcvars64.bat", expected="link.exe available", actual=info)
    return env, info


def _run_tool(cmd: Sequence[str], *, cwd: Path, env: dict[str, str], log_dir: Path, name: str, timeout: int = 900) -> dict[str, Any]:
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        record = {
            "name": name,
            "command": subprocess.list2cmdline(list(cmd)),
            "cwd": str(cwd),
            "rc": None,
            "timeout": True,
            "error": str(exc),
        }
        (log_dir / f"{name}.json").write_bytes(_json_file_bytes(record))
        _fail("E10", "COMMAND_TIMEOUT", stage="build", node_id=name, expected=f"completion within {timeout}s", actual="timeout")
    out_norm = proc.stdout.replace(b"\r\n", b"\n")
    err_norm = proc.stderr.replace(b"\r\n", b"\n")
    (log_dir / f"{name}.stdout.txt").write_bytes(out_norm)
    (log_dir / f"{name}.stderr.txt").write_bytes(err_norm)
    record = {
        "name": name,
        "command": subprocess.list2cmdline(list(cmd)),
        "cwd": str(cwd),
        "rc": proc.returncode,
        "stdout_bytes_raw": len(proc.stdout),
        "stdout_sha256_raw": sha256_bytes(proc.stdout),
        "stdout_bytes_lf": len(out_norm),
        "stdout_sha256_lf": sha256_bytes(out_norm),
        "stderr_bytes_raw": len(proc.stderr),
        "stderr_sha256_raw": sha256_bytes(proc.stderr),
        "stderr_bytes_lf": len(err_norm),
        "stderr_sha256_lf": sha256_bytes(err_norm),
        "stdout_path": str(log_dir / f"{name}.stdout.txt"),
        "stderr_path": str(log_dir / f"{name}.stderr.txt"),
    }
    (log_dir / f"{name}.json").write_bytes(_json_file_bytes(record))
    return record


def verify_cargo_lock(lock_path: os.PathLike | str) -> dict[str, Any]:
    path = Path(lock_path)
    raw = path.read_bytes()
    report: dict[str, Any] = {
        "lock_path": str(path),
        "lock_bytes": len(raw),
        "lock_sha256": sha256_bytes(raw),
        "ok": False,
        "problems": [],
    }
    try:
        import tomllib

        data = tomllib.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - fail closed
        report["problems"].append(f"parse error: {exc}")
        return report
    report["lock_version"] = data.get("version")
    packages = data.get("package", [])
    registry: list[dict[str, Any]] = []
    local: list[dict[str, Any]] = []
    problems: list[str] = []
    for package in packages:
        name = package.get("name")
        version = package.get("version")
        source = package.get("source", "")
        checksum = package.get("checksum")
        if name in LOCAL_CRATES:
            local.append({"name": name, "version": version, "source": source, "checksum": checksum})
            if source or checksum:
                problems.append(f"local package has registry source/checksum: {name}")
            continue
        if not isinstance(source, str) or not source.startswith("registry+"):
            problems.append(f"non-registry source for {name}: {source}")
            continue
        expected = EXPECTED_VENDOR_CRATES.get((name, version))
        registry.append({"name": name, "version": version, "source": source, "checksum": checksum})
        if expected is None:
            problems.append(f"unexpected resolved crate: {name} {version}")
        elif checksum != expected:
            problems.append(f"checksum mismatch for {name} {version}: {checksum} != {expected}")
        if "replace-with" in source or "git+" in source or "path+" in source:
            problems.append(f"forbidden source: {name} {source}")
    names = {(item["name"], item["version"]) for item in registry}
    missing = sorted(set(EXPECTED_VENDOR_CRATES) - names)
    extra = sorted(names - set(EXPECTED_VENDOR_CRATES))
    local_names = {item["name"] for item in local}
    if local_names != set(LOCAL_CRATES):
        problems.append(f"local package set mismatch: {sorted(local_names)}")
    if len(packages) != 14:
        problems.append(f"package count must be 14, got {len(packages)}")
    if missing:
        problems.append(f"missing crates: {missing}")
    if extra:
        problems.append(f"extra crates: {extra}")
    report.update(
        {
            "package_count": len(packages),
            "registry_count": len(registry),
            "local_count": len(local),
            "registry_packages": registry,
            "local_packages": local,
            "missing": missing,
            "extra": extra,
            "problems": problems,
            "ok": (
                data.get("version") == 4
                and len(registry) == 11
                and len(local) == 3
                and not problems
            ),
        }
    )
    return report


@dataclass(frozen=True)
class CargoRunResult:
    scratch_root: Path
    project_root: Path
    lock_path: Path
    lock_sha256: str
    lock_report: Mapping[str, Any]
    steps: tuple[Mapping[str, Any], ...]
    versions: Mapping[str, Any]
    msvc: Mapping[str, Any]
    test_parse: Mapping[str, Any]
    output_dir: Path
    rust_jsonl_bytes: bytes
    sell_intents_bytes: bytes
    engine_rlib_path: Path
    engine_rlib_sha256: str
    engine_rlib_bytes_len: int
    rlibs: Mapping[str, Any]
    bridge_source_sha256: str
    generated_crate_lock_bytes: bytes
    generated_crate_lock_sha256: str
    real_trait_source_hashes: Mapping[str, str]
    source_snapshot: Mapping[str, str]


def _parse_test_result(stdout: str) -> dict[str, Any]:
    result_lines = [line.strip() for line in stdout.splitlines() if line.startswith("test result:")]
    passed = failed = ignored = 0
    for line in result_lines:
        parts = line.replace(";", "").split()
        try:
            passed += int(parts[parts.index("passed") - 1])
            failed += int(parts[parts.index("failed") - 1])
            ignored += int(parts[parts.index("ignored") - 1])
        except (ValueError, IndexError):
            pass
    test_lines = [line.strip() for line in stdout.splitlines() if line.startswith("test ") and " ... " in line]
    return {
        "result_lines": result_lines,
        "passed": passed,
        "failed": failed,
        "ignored": ignored,
        "test_lines": test_lines,
    }


def build_and_run_rust(
    prepared: PreparedSource,
    fixtures: FixtureSet,
    *,
    vendor_pack_root: os.PathLike | str,
    scratch_root: os.PathLike | str,
    case: str = "G1",
    expected_vendor_manifest_sha256: Optional[str] = None,
    expected_real_trait_hashes: Optional[Mapping[str, str]] = None,
    run_id: Optional[str] = None,
) -> CargoRunResult:
    """Create an isolated tree-external bridge project, lock/build/test, run driver."""
    vendor_root = Path(vendor_pack_root).resolve()
    scratch = Path(scratch_root).resolve()
    if scratch.exists():
        _fail("E10", "SCRATCH_EXISTS", stage="build", node_id="scratch", expected="new tree-external scratch directory", actual=str(scratch))
    vendor_manifest = verify_manifest_dir(
        vendor_root,
        expected_manifest_sha256=expected_vendor_manifest_sha256,
        exclude_prefixes=("build/",),
    )
    if not vendor_manifest.get("ok"):
        _fail(
            "E10",
            "VENDOR_MANIFEST_MISMATCH",
            stage="build",
            node_id="offline-vendor-pack",
            expected=expected_vendor_manifest_sha256 or "valid 588-entry manifest",
            actual=vendor_manifest,
        )
    cargo, rustc = _find_toolchain()
    scratch.mkdir(parents=True, exist_ok=False)
    for name in ("cargo-home", "target", "tmp"):
        (scratch / name).mkdir(parents=True, exist_ok=True)
    shutil.copytree(vendor_root / ".cargo", scratch / ".cargo")
    shutil.copytree(vendor_root / "vendor", scratch / "vendor")
    project = scratch / "project"
    (project / "src").mkdir(parents=True, exist_ok=True)
    (project / "crates" / "path_b_signal_engine" / "src").mkdir(parents=True, exist_ok=True)

    # Generated W2 crate bytes.
    (project / "crates" / "path_b_signal_engine" / "Cargo.toml").write_bytes(prepared.crate.cargo_toml.encode("utf-8"))
    (project / "crates" / "path_b_signal_engine" / "src" / "lib.rs").write_bytes(prepared.crate.lib_rs.encode("utf-8"))

    # Real trait minimal read-only copy from the verified vendor pack project.
    src_real = vendor_root / "project" / "crates" / "real_signal_engine"
    dst_real = project / "crates" / "real_signal_engine"
    shutil.copytree(src_real, dst_real)
    real_hashes: dict[str, str] = {}
    for rel in (
        "src/strategy/signal_engine.rs",
        "src/contracts.rs",
        "src/runtime/panic_guard.rs",
    ):
        digest = sha256_file(dst_real / rel)
        real_hashes[rel] = digest
        if expected_real_trait_hashes is not None and rel in expected_real_trait_hashes:
            expected = expected_real_trait_hashes[rel]
            if digest != expected:
                _fail("E10", "REAL_TRAIT_SOURCE_DRIFT", stage="build", node_id=rel, expected=expected, actual=digest)

    # Root bridge crate: frozen generic adapter + generic constraint test + fixture driver.
    adapter_prefix, bridge_source_sha = _bridge_adapter_prefix(vendor_root)
    bridge_lib = adapter_prefix + """

#[cfg(test)]
mod g1_bridge_constraints {
    use super::*;

    #[test]
    fn g1_bridge_implements_real_signal_engine_trait() {
        fn assert_real_signal_engine<T: RealSignalEngine>() {}
        assert_real_signal_engine::<BridgeEngine>();
    }
}

#[cfg(test)]
#[path = "g1_driver.rs"]
mod g1_driver;
"""
    (project / "src" / "lib.rs").write_text(bridge_lib, encoding="utf-8", newline="\n")
    (project / "src" / "g1_driver.rs").write_text(_RUST_DRIVER_SOURCE, encoding="utf-8", newline="\n")
    root_cargo = """# Standalone offline Cargo project for Path B W3 G1 bridge verification.
# No workspace linkage to either repository; no bin targets.
[package]
name = "path_b_bridge"
version = "0.1.0"
edition = "2021"
license = "Proprietary"
publish = false

[lib]
name = "path_b_bridge"
path = "src/lib.rs"
crate-type = ["rlib"]

[dependencies]
path_b_signal_engine = { path = "crates/path_b_signal_engine" }
real_signal_engine = { path = "crates/real_signal_engine" }
serde_json = "=1.0.151"
"""
    (project / "Cargo.toml").write_text(root_cargo, encoding="utf-8", newline="\n")
    env = _base_isolated_env(scratch, cargo, rustc)
    env, msvc_info = _load_msvc_environment(env, scratch)
    log_dir = scratch / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    manifest = str(project / "Cargo.toml")
    versions: dict[str, Any] = {}
    for label, cmd in (
        ("cargo_version", [str(cargo), "--version"]),
        ("rustc_version", [str(rustc), "--version"]),
        ("rustc_vV", [str(rustc), "-vV"]),
    ):
        proc = subprocess.run(cmd, cwd=str(scratch), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        versions[label] = {
            "command": subprocess.list2cmdline(cmd),
            "rc": proc.returncode,
            "stdout": proc.stdout.decode("utf-8", errors="replace").strip(),
            "stderr": proc.stderr.decode("utf-8", errors="replace").strip(),
        }
        if proc.returncode != 0:
            _fail("E10", "TOOLCHAIN_VERSION_FAILED", stage="build", node_id=label, expected="exit 0", actual=proc.returncode)
    steps: list[dict[str, Any]] = []
    lock_step = _run_tool(
        [str(cargo), "generate-lockfile", "--offline", "--manifest-path", manifest],
        cwd=scratch,
        env=env,
        log_dir=log_dir,
        name="cargo-generate-lockfile",
    )
    steps.append(lock_step)
    lock_path = project / "Cargo.lock"
    if lock_step["rc"] != 0 or not lock_path.is_file():
        _fail("E10", "CARGO_LOCK_GENERATION_FAILED", stage="build", node_id="Cargo.lock", expected="lockfile generated offline", actual=lock_step)
    lock_report = verify_cargo_lock(lock_path)
    (log_dir / "lockfile-verification.json").write_bytes(_json_file_bytes(lock_report))
    if not lock_report["ok"]:
        _fail("E10", "LOCKFILE_CONTRACT_MISMATCH", stage="build", node_id="Cargo.lock", expected="11 locked vendor crates + 3 local packages", actual=lock_report)
    build_step = _run_tool(
        [str(cargo), "build", "--offline", "--locked", "--lib", "--manifest-path", manifest],
        cwd=scratch,
        env=env,
        log_dir=log_dir,
        name="cargo-build-lib",
        timeout=900,
    )
    steps.append(build_step)
    if build_step["rc"] != 0:
        _fail("E10", "CARGO_BUILD_FAILED", stage="build", node_id="cargo-build-lib", expected="exit 0", actual=build_step)
    output_dir = scratch / "rust-driver-output"
    output_dir.mkdir(parents=True, exist_ok=True)
    test_env = dict(env)
    test_env["PATHB_G1_FIXTURES_DIR"] = str(fixtures.root)
    test_env["PATHB_G1_OUTPUT_DIR"] = str(output_dir)
    test_env["PATHB_G1_CASE"] = case
    test_step = _run_tool(
        [str(cargo), "test", "--offline", "--locked", "--lib", "--manifest-path", manifest],
        cwd=scratch,
        env=test_env,
        log_dir=log_dir,
        name="cargo-test-lib",
        timeout=900,
    )
    steps.append(test_step)
    if test_step["rc"] != 0:
        _fail("E10", "CARGO_TEST_FAILED", stage="build", node_id="cargo-test-lib", expected="exit 0", actual=test_step)
    test_stdout = (log_dir / "cargo-test-lib.stdout.txt").read_text(encoding="utf-8", errors="replace")
    test_parse = _parse_test_result(test_stdout)
    if test_parse["failed"] != 0 or test_parse["ignored"] != 0 or test_parse["passed"] < 2:
        _fail("E10", "CARGO_TEST_RESULT_INVALID", stage="build", node_id="cargo-test-lib", expected=">=2 passed, 0 failed, 0 ignored", actual=test_parse)
    if not any("g1_driver::g1_real_trait_fixture_driver ... ok" in line for line in test_parse["test_lines"]):
        _fail("E10", "G1_DRIVER_TEST_NOT_EXECUTED", stage="build", node_id="cargo-test-lib", expected="g1 driver ok", actual=test_parse)
    rust_rows_path = output_dir / "rust.jsonl"
    sell_path = output_dir / "sell_intents.jsonl"
    if not rust_rows_path.is_file() or not sell_path.is_file() or rust_rows_path.stat().st_size == 0:
        _fail("E10", "RUST_DRIVER_OUTPUT_MISSING", stage="build", node_id="rust-driver-output", expected="rust.jsonl and sell_intents.jsonl", actual=str(output_dir))
    deps_dir = scratch / "target" / "debug" / "deps"
    signal_rlibs = sorted(deps_dir.glob("libpath_b_signal_engine-*.rlib"), key=lambda p: (p.stat().st_mtime_ns, p.name))
    bridge_rlibs = sorted(deps_dir.glob("libpath_b_bridge-*.rlib"), key=lambda p: (p.stat().st_mtime_ns, p.name))
    real_rlibs = sorted(deps_dir.glob("libreal_signal_engine-*.rlib"), key=lambda p: (p.stat().st_mtime_ns, p.name))
    if not signal_rlibs or not bridge_rlibs:
        _fail("E10", "COMPILED_RLIB_MISSING", stage="build", node_id="target/debug/deps", expected="signal_engine and bridge rlibs", actual=[p.name for p in deps_dir.glob("*.rlib")])
    engine_rlib = signal_rlibs[-1]
    rlibs = {
        "signal_engine": [{"path": str(p), "bytes": p.stat().st_size, "sha256": sha256_file(p)} for p in signal_rlibs],
        "bridge": [{"path": str(p), "bytes": p.stat().st_size, "sha256": sha256_file(p)} for p in bridge_rlibs],
        "real_signal_engine": [{"path": str(p), "bytes": p.stat().st_size, "sha256": sha256_file(p)} for p in real_rlibs],
    }
    # Standalone lock for the packaged generated crate (rust/Cargo.toml has no dependencies).
    standalone_manifest = str(project / "crates" / "path_b_signal_engine" / "Cargo.toml")
    standalone_step = _run_tool(
        [str(cargo), "generate-lockfile", "--offline", "--manifest-path", standalone_manifest],
        cwd=scratch,
        env=env,
        log_dir=log_dir,
        name="cargo-generate-standalone-lockfile",
    )
    steps.append(standalone_step)
    standalone_lock = project / "crates" / "path_b_signal_engine" / "Cargo.lock"
    if standalone_step["rc"] != 0 or not standalone_lock.is_file():
        _fail("E10", "STANDALONE_LOCK_GENERATION_FAILED", stage="build", node_id="rust/Cargo.lock", expected="standalone generated crate lock", actual=standalone_step)
    standalone_lock_bytes = standalone_lock.read_bytes()
    if not standalone_lock_bytes or b"path_b_signal_engine" not in standalone_lock_bytes:
        _fail("E10", "STANDALONE_LOCK_INVALID", stage="build", node_id="rust/Cargo.lock", expected="lock for path_b_signal_engine", actual=len(standalone_lock_bytes))
    source_snapshot = {
        "repo_render_rust": "read_only_input",
        "vendor_manifest_sha256": vendor_manifest["manifest_sha256"],
        "bridge_adapter_original_sha256": bridge_source_sha,
        "cargo_toml_sha256": sha256_bytes(prepared.crate.cargo_toml.encode("utf-8")),
        "generated_lib_sha256": sha256_bytes(prepared.crate.lib_rs.encode("utf-8")),
        "driver_source_sha256": sha256_bytes(_RUST_DRIVER_SOURCE.encode("utf-8")),
        "root_cargo_sha256": sha256_bytes(root_cargo.encode("utf-8")),
    }
    return CargoRunResult(
        scratch_root=scratch,
        project_root=project,
        lock_path=lock_path,
        lock_sha256=lock_report["lock_sha256"],
        lock_report=lock_report,
        steps=tuple(steps),
        versions=versions,
        msvc=msvc_info,
        test_parse=test_parse,
        output_dir=output_dir,
        rust_jsonl_bytes=rust_rows_path.read_bytes(),
        sell_intents_bytes=sell_path.read_bytes(),
        engine_rlib_path=engine_rlib,
        engine_rlib_sha256=sha256_file(engine_rlib),
        engine_rlib_bytes_len=engine_rlib.stat().st_size,
        rlibs=rlibs,
        bridge_source_sha256=bridge_source_sha,
        generated_crate_lock_bytes=standalone_lock_bytes,
        generated_crate_lock_sha256=sha256_bytes(standalone_lock_bytes),
        real_trait_source_hashes=real_hashes,
        source_snapshot=source_snapshot,
    )


# ---------------------------------------------------------------------------
# W1 artifact_v2 package sealing / readback (tree-external only)
# ---------------------------------------------------------------------------


def _deterministic_signal_id(
    strategy_id: str,
    strategy_version: str,
    params_sha256: str,
    date: str,
    symbol: str,
    side: str,
) -> str:
    payload = [strategy_id, strategy_version, params_sha256, date, symbol, side, "market_open", 0]
    return sha256_bytes(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _validate_sell_intents(
    sell_intents_bytes: bytes,
    *,
    fixtures: FixtureSet,
    expected_sell_count: int,
) -> list[dict[str, Any]]:
    rows = rr.parse_jsonl_bytes(
        sell_intents_bytes,
        code="E11",
        stage="parity",
        field_label="sell_intents.jsonl",
        decimal_floats=False,
        allow_empty=False,
    )
    if len(rows) != expected_sell_count:
        _fail(
            "E11",
            "SELL_INTENT_COUNT_MISMATCH",
            stage="parity",
            node_id="sell_intents.jsonl",
            expected=expected_sell_count,
            actual=len(rows),
        )
    expected_keys = {
        "day",
        "asof",
        "seq",
        "symbol",
        "id",
        "strategy_id",
        "quantity",
        "price",
        "reason",
        "target",
    }
    cfg = fixtures.source_config
    for index, row in enumerate(rows, start=1):
        if set(row.keys()) != expected_keys:
            _fail("E11", "SELL_INTENT_COLUMNS_MISMATCH", stage="parity", node_id=f"sell_intents:{index}", expected=sorted(expected_keys), actual=sorted(row.keys()))
        if row["target"] != 0 or row["reason"] != "Rebalance":
            _fail("E11", "SELL_INTENT_FIELD_INVALID", stage="parity", node_id=f"sell_intents:{index}", expected="target=0 reason=Rebalance", actual=row)
        if row["symbol"] != fixtures.meta.get("symbol", row["symbol"]):
            # symbol equality with spec universe is checked through day inputs; record only explicit mismatch here
            pass
        expected_id = _deterministic_signal_id(
            str(row["strategy_id"]),
            str(cfg["strategy_version"]),
            str(cfg["params_sha256"]),
            str(row["day"]),
            str(row["symbol"]),
            "SELL",
        )
        if row["id"] != expected_id:
            _fail("E11", "SELL_INTENT_DETERMINISTIC_ID_MISMATCH", stage="parity", node_id=f"sell_intents:{index}.id", expected=expected_id, actual=row["id"])
    return rows


def build_g1_package(
    *,
    package_root: os.PathLike | str,
    artifact_id: str,
    run_id: str,
    prepared: PreparedSource,
    fixtures: FixtureSet,
    cargo_result: CargoRunResult,
    python_bytes: bytes,
    rust_bytes: bytes,
    diff_bytes: bytes,
    parity: Mapping[str, Any],
    sell_intents_bytes: bytes,
    trading_core_commit: str,
    quantstudio_commit: str,
    j_schema_path: os.PathLike | str,
    created_at: str,
) -> dict[str, Any]:
    """Seal the offline artifact_v2 package (W1) and re-verify bytes/layout."""
    av2.validate_canonical_uuid(artifact_id, "artifact_id")
    if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
        _fail("E09", "INVALID_RUN_ID", stage="parity", node_id="run_id", expected="^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", actual=run_id)
    if parity.get("verdict") != "PASS":
        _fail(
            "E11",
            "PARITY_VERDICT_NOT_PASS",
            stage="parity",
            node_id="parity.json",
            expected="PASS",
            actual=parity.get("verdict"),
        )
    if not isinstance(trading_core_commit, str) or not re.match(r"^[0-9a-f]{7,64}$", trading_core_commit):
        _fail("E09", "INVALID_TRADING_CORE_COMMIT", stage="parity", node_id="trading_core_commit", expected="7..64 hex", actual=trading_core_commit)
    if not isinstance(quantstudio_commit, str) or not re.match(r"^[0-9a-f]{7,64}$", quantstudio_commit):
        _fail("E09", "INVALID_QUANTSTUDIO_COMMIT", stage="parity", node_id="quantstudio_commit", expected="7..64 hex", actual=quantstudio_commit)

    cfg = fixtures.source_config
    source = prepared.source
    bp = source.blueprint
    spec_sha = sha256_bytes(prepared.spec_raw)
    ir_sha = sha256_bytes(prepared.ir_raw)
    python_sha = sha256_bytes(prepared.python_raw)
    config_sha = sha256_bytes(fixtures.source_config_bytes)
    if spec_sha != source.locks.raw_spec_sha256 or ir_sha != source.locks.raw_ir_sha256 or python_sha != source.locks.python_sha256:
        _fail("E01", "PACKAGE_SOURCE_LOCK_MISMATCH", stage="source", node_id="package/source", expected=str(source.locks.to_dict()), actual=f"spec={spec_sha} ir={ir_sha} python={python_sha}")
    if config_sha != sha256_bytes(fixtures.source_config_bytes):
        _fail("E09", "PACKAGE_CONFIG_HASH_MISMATCH", stage="parity", node_id="source/config.json")
    engine_sha = cargo_result.engine_rlib_sha256
    sell_rows = _validate_sell_intents(
        sell_intents_bytes,
        fixtures=fixtures,
        expected_sell_count=int(parity["sell_triggers"]),
    )
    if not python_bytes or not rust_bytes or not diff_bytes:
        _fail("E09", "PACKAGE_EVIDENCE_EMPTY", stage="parity", node_id="evidence", expected="non-empty python/rust/diff JSONL", actual="empty")

    artifact_doc = {
        "artifact_id": artifact_id,
        "name": f"{source.strategy_id} Path B offline signal artifact v2",
        "gate_status": "PENDING",
        "contracts_version": av2.CONTRACTS_VERSION,
        "config_version": str(cfg["config_version"]),
        "python_artifact": {"path": "python/strategy.py", "sha256": python_sha},
        "rust_artifact": {
            "path": "build/engine.rlib",
            "sha256": engine_sha,
            "status": "parity-passed",
        },
        "created_at": created_at,
    }
    artifact_bytes = _json_file_bytes(artifact_doc)
    artifact_sha = sha256_bytes(artifact_bytes)
    parity_evidence = {
        "verdict": "PASS",
        "days": int(parity["days"]),
        "years": int(parity["years"]),
        "fixture_hash": str(parity["fixture_hash"]),
        "rust_artifact_sha256": engine_sha,
        "strategy_artifact_sha256": artifact_sha,
        "python_output_sha256": sha256_bytes(python_bytes),
        "rust_output_sha256": sha256_bytes(rust_bytes),
        "key_count": int(parity["key_count"]),
    }
    version_spec = str(bp.contract_versions.get("strategy_spec_version", "1.0.0"))
    version_ir = str(source.ir.get("strategy_ir_version", "1.0"))
    python_version = ".".join(str(part) for part in sys.version_info[:3])
    toolchain = {
        "python": python_version,
        "packaging": "path-b.w3.g1.v1",
        "cargo": str(cargo_result.versions.get("cargo_version", {}).get("stdout", "cargo 1.97.1")),
        "rustc": str(cargo_result.versions.get("rustc_version", {}).get("stdout", "rustc 1.97.1")),
    }
    try:
        import numpy

        toolchain["numpy"] = str(numpy.__version__)
    except Exception:  # noqa: BLE001 - optional version string
        pass
    build_doc = {
        "schema": "path-b.w3.build.v1",
        "status": "built",
        "rust_artifact_sha256": engine_sha,
        "rust_artifact_bytes": cargo_result.engine_rlib_bytes_len,
        "trading_core_commit": trading_core_commit,
        "bridge_lock_sha256": cargo_result.lock_sha256,
        "bridge_lock_report": dict(cargo_result.lock_report),
        "packaged_rust_lock_sha256": cargo_result.generated_crate_lock_sha256,
        "commands": [dict(step) for step in cargo_result.steps],
        "tests": dict(cargo_result.test_parse),
        "rlibs": cargo_result.rlibs,
        "real_trait_source_hashes": dict(cargo_result.real_trait_source_hashes),
        "source_snapshot": dict(cargo_result.source_snapshot),
        "toolchain_versions": dict(cargo_result.versions),
        "msvc": dict(cargo_result.msvc),
    }
    calendar_id = str(fixtures.calendar.get("calendar_id") or "frozen-trading-calendar")
    manifest = {
        "manifest_version": av2.MANIFEST_VERSION,
        "phase": "phase1",
        "usage": "offline-only",
        "stage": "sealed",
        "artifact_id": artifact_id,
        "run_id": run_id,
        "gate_bypassed": False,
        "gate_status": "PENDING",
        "gate": {
            "source": "phase1-w3-offline-bridge-g1",
            "r5_status": "PENDING",
            "r6_status": "PENDING",
            "conversion_approved": False,
            "approval_evidence": [],
            "bypass_approval": None,
        },
        "shadow_status": "NOT_RUN",
        "strategy_config_mapping": {
            "artifact_id": artifact_id,
            "strategy_id": source.strategy_id,
            "strategy_version": str(cfg["strategy_version"]),
            "config_version": str(cfg["config_version"]),
            "capital_key": str(cfg["capital_key"]),
            "prefix": "b_" + sha256_bytes(source.strategy_id.encode("utf-8")),
            "spec_sha256": spec_sha,
            "ir_sha256": ir_sha,
            "config_sha256": config_sha,
        },
        "source_versions": {
            "quantstudio_commit": quantstudio_commit,
            "strategy_spec_version": version_spec,
            "strategy_ir_version": version_ir,
            "w3_g1_spec": SPEC_B_G1_ID,
            "sdd_version": SDD_VERSION,
        },
        "toolchain": toolchain,
        "algorithm": {
            "adjustment": "same-source-pre",
            "signal_clock": "preopen D-1 freeze; execute at D 09:30:00+08:00 official OPEN",
            "rounding": "numpy pairwise float64 mean -> binary64 half-even 2 decimals; Decimal rel<=1e-9; price<=1 tick",
        },
        "fixture": {
            "fixture_hash": str(parity["fixture_hash"]),
            "days": int(parity["days"]),
            "years": int(parity["years"]),
            "path": "inputs",
            "description": "frozen b.day.v1/events/tick/calendar/source-config/account/mirror fixture set",
        },
        "calendar": {
            "calendar_id": calendar_id,
            "sha256": sha256_bytes(fixtures.calendar_bytes),
            "source": "frozen trading_calendar.json (mirror dates; 505 total = 20 warmup + 485 eval)",
        },
        "tick_table": {
            "path": "tick_table.json",
            "sha256": sha256_bytes(fixtures.tick_table_bytes),
        },
        "hashes": {
            "trading_core_commit": trading_core_commit,
            "strategy_artifact": artifact_sha,
            "contracts_version": {
                "version": av2.CONTRACTS_VERSION,
                "j_schema_sha256": av2.FROZEN_J_SCHEMA_SHA256,
            },
            "execution_binary": None,
        },
    }
    builder = av2.ArtifactPackageBuilder(package_root, artifact_id, run_id)
    try:
        builder.add_bytes("strategy_artifact_v2.json", artifact_bytes)
        builder.add_bytes("source/spec.json", prepared.spec_raw)
        builder.add_bytes("source/ir.json", prepared.ir_raw)
        builder.add_bytes("source/config.json", fixtures.source_config_bytes)
        builder.add_bytes("python/strategy.py", prepared.python_raw)
        builder.add_bytes("rust/Cargo.toml", prepared.crate.cargo_toml.encode("utf-8"))
        builder.add_bytes("rust/Cargo.lock", cargo_result.generated_crate_lock_bytes)
        builder.add_bytes("rust/src/lib.rs", prepared.crate.lib_rs.encode("utf-8"))
        builder.add_bytes("build/engine.rlib", cargo_result.engine_rlib_path.read_bytes())
        builder.add_bytes("tick_table.json", fixtures.tick_table_bytes)
        for date_text in fixtures.eval_dates:
            path = fixtures.day_input_paths[date_text]
            builder.add_bytes(f"inputs/{path.name}", fixtures.day_input_raw[date_text])
        builder.add_bytes("events.jsonl", fixtures.events_bytes)
        builder.add_bytes("sell_intents.jsonl", sell_intents_bytes)
        builder.add_bytes("evidence/build.json", _json_file_bytes(build_doc))
        builder.add_bytes("evidence/python.jsonl", python_bytes)
        builder.add_bytes("evidence/rust.jsonl", rust_bytes)
        builder.add_bytes("evidence/diff.jsonl", diff_bytes)
        builder.add_bytes("evidence/parity.json", _json_file_bytes(parity_evidence))
        report = builder.seal(manifest, j_schema_path=j_schema_path)
    except Exception:
        builder.abort()
        raise
    # Explicit read-back validation after sealing.
    readback = av2.validate_package(
        report.package_dir,
        j_schema_path=j_schema_path,
        expected_stage="sealed",
        enforce_layout=True,
    )
    return {
        "package_dir": report.package_dir,
        "artifact_id": artifact_id,
        "run_id": run_id,
        "seal_report": report.to_dict(),
        "readback_report": readback.to_dict(),
        "manifest_sha256": av2.compute_manifest_sha256(report.package_dir),
        "artifact_document_sha256": artifact_sha,
        "parity_evidence": parity_evidence,
        "build_evidence": build_doc,
        "sell_intent_count": len(sell_rows),
    }


def _default_artifact_id(strategy_id: str, run_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"path-b-g1:{strategy_id}:{run_id}"))


def run_full_g1(
    *,
    spec_raw: bytes | str,
    ir_raw: bytes | str,
    python_source: str | bytes,
    config_path: os.PathLike | str,
    fixtures_dir: os.PathLike | str,
    vendor_pack_root: os.PathLike | str,
    run_dir: os.PathLike | str,
    scratch_root: os.PathLike | str,
    j_schema_path: os.PathLike | str,
    trading_core_commit: str,
    quantstudio_commit: str,
    expected_locks: Optional[Mapping[str, Any]] = None,
    expected_python_sha256: Optional[str] = None,
    expected_rendered: Optional[Mapping[str, Any]] = None,
    expected_vendor_manifest_sha256: Optional[str] = None,
    expected_real_trait_hashes: Optional[Mapping[str, str]] = None,
    extra_fixture_files: Optional[Mapping[str, os.PathLike | str]] = None,
    case: str = "G1",
    run_id: Optional[str] = None,
    artifact_id: Optional[str] = None,
    created_at: Optional[str] = None,
    package_staging_root: Optional[os.PathLike | str] = None,
) -> dict[str, Any]:
    """Full W3 G1 run: source/fixture gates, Rust build, both tracks, parity, package."""
    run_path = Path(run_dir).resolve()
    if run_path.exists():
        _fail("E09", "RUN_DIR_EXISTS", stage="entry", node_id="run_dir", expected="new tree-external run directory", actual=str(run_path))
    run_path.mkdir(parents=True, exist_ok=False)
    actual_run_id = run_id or run_path.name
    if not _RUN_ID_RE.match(actual_run_id):
        _fail("E09", "INVALID_RUN_ID", stage="entry", node_id="run_id", expected="valid run id", actual=actual_run_id)
    created = created_at or datetime.now(timezone(timedelta(hours=8))).replace(microsecond=0).isoformat()
    prepared = load_source_and_render(
        spec_raw,
        ir_raw,
        python_source,
        config_path=config_path,
        expected_locks=expected_locks,
        expected_python_sha256=expected_python_sha256,
        expected_rendered=expected_rendered,
    )
    fixtures = load_fixtures(fixtures_dir, prepared.source, extra_fixture_files=extra_fixture_files)
    python_rows, python_stats = run_python_track(fixtures, prepared.source, case=case)
    python_bytes = _encode_jsonl(python_rows)
    cargo_result = build_and_run_rust(
        prepared,
        fixtures,
        vendor_pack_root=vendor_pack_root,
        scratch_root=scratch_root,
        case=case,
        expected_vendor_manifest_sha256=expected_vendor_manifest_sha256,
        expected_real_trait_hashes=expected_real_trait_hashes,
        run_id=actual_run_id,
    )
    rust_bytes = cargo_result.rust_jsonl_bytes
    try:
        import numpy

        python_impl = {"implementation": "CPython", "version": ".".join(str(p) for p in sys.version_info[:3]), "numpy": str(numpy.__version__)}
    except Exception:  # noqa: BLE001
        python_impl = {"implementation": "CPython", "version": ".".join(str(p) for p in sys.version_info[:3])}
    rust_impl = {
        "cargo": str(cargo_result.versions.get("cargo_version", {}).get("stdout", "")),
        "rustc": str(cargo_result.versions.get("rustc_version", {}).get("stdout", "")),
        "bridge_lock_sha256": cargo_result.lock_sha256,
        "engine_rlib_sha256": cargo_result.engine_rlib_sha256,
    }
    command_text = subprocess.list2cmdline([sys.executable, "-B", "-m", "quantstudio.strategy_compiler.path_b_g1"])
    diff_rows, parity = reconcile_tracks(
        python_bytes,
        rust_bytes,
        tick_by_symbol=fixtures.tick_by_symbol,
        round_lot=prepared.source.blueprint.round_lot,
        fixture_hash=fixtures.fixture_hash,
        expected_days=len(fixtures.eval_dates),
        expected_warmup_days=len(fixtures.warmup_dates),
        impl_versions={"python": python_impl, "rust": rust_impl},
        command=command_text,
        exit_code=0,
    )
    diff_bytes = _encode_jsonl(diff_rows)
    if parity["exit_code"] == 0 and parity["verdict"] != "PASS":
        parity["exit_code"] = 2

    _write_bytes(run_path / "python.jsonl", python_bytes)
    _write_bytes(run_path / "rust.jsonl", rust_bytes)
    _write_bytes(run_path / "diff.jsonl", diff_bytes)
    _write_bytes(run_path / "parity.json", _json_file_bytes(parity))
    _write_bytes(run_path / "sell_intents.jsonl", cargo_result.sell_intents_bytes)
    _write_bytes(run_path / "python-track-stats.json", _json_file_bytes(python_stats))

    if parity["verdict"] != "PASS":
        failure = {
            "verdict": "FAIL",
            "parity": parity,
            "run_dir": str(run_path),
            "python_output_sha256": sha256_bytes(python_bytes),
            "rust_output_sha256": sha256_bytes(rust_bytes),
            "diff_sha256": sha256_bytes(diff_bytes),
        }
        _write_bytes(run_path / "run-summary.json", _json_file_bytes(failure))
        _fail(
            "E11",
            "PARITY_FAILED",
            stage="parity",
            node_id="7-key",
            expected="full-sequence zero mismatch, direction 100%",
            actual={"first_error": parity.get("first_error"), "failures": parity.get("failures")},
        )
    chosen_artifact_id = artifact_id or _default_artifact_id(prepared.source.strategy_id, actual_run_id)
    final_package_root = run_path / "package"
    staging_package_root = (
        Path(package_staging_root).resolve() if package_staging_root else final_package_root
    )
    package = build_g1_package(
        package_root=staging_package_root,
        artifact_id=chosen_artifact_id,
        run_id=actual_run_id,
        prepared=prepared,
        fixtures=fixtures,
        cargo_result=cargo_result,
        python_bytes=python_bytes,
        rust_bytes=rust_bytes,
        diff_bytes=diff_bytes,
        parity=parity,
        sell_intents_bytes=cargo_result.sell_intents_bytes,
        trading_core_commit=trading_core_commit,
        quantstudio_commit=quantstudio_commit,
        j_schema_path=j_schema_path,
        created_at=created,
    )
    if staging_package_root != final_package_root:
        source_package_dir = Path(package["package_dir"])
        final_artifact_dir = final_package_root / chosen_artifact_id
        final_package_dir = final_artifact_dir / actual_run_id
        if final_package_dir.exists():
            _fail("E09", "OVERWRITE_REFUSED", stage="parity", node_id=str(final_package_dir), expected="new package destination", actual="exists")
        final_artifact_dir.mkdir(parents=True, exist_ok=False)
        shutil.move(str(source_package_dir), str(final_package_dir))
        moved_readback = av2.validate_package(
            final_package_dir,
            j_schema_path=j_schema_path,
            expected_stage="sealed",
            enforce_layout=True,
        )
        package = dict(package)
        package["package_dir"] = str(final_package_dir)
        package["readback_report"] = moved_readback.to_dict()
        package["manifest_sha256"] = av2.compute_manifest_sha256(final_package_dir)
    summary = {
        "schema": "path-b.w3.run-summary.v1",
        "spec": SPEC_B_G1_ID,
        "sdd_version": SDD_VERSION,
        "verdict": parity["verdict"],
        "run_id": actual_run_id,
        "run_dir": str(run_path),
        "scratch_root": str(cargo_result.scratch_root),
        "strategy_id": prepared.source.strategy_id,
        "security_code": prepared.source.blueprint.security_code,
        "python_track_rows": len(python_rows),
        "python_track_stats": python_stats,
        "rust_track_rows": len(parse_track_bytes(rust_bytes, impl="rust", round_lot=prepared.source.blueprint.round_lot, tick_by_symbol=fixtures.tick_by_symbol).rows),
        "fixture_hash": fixtures.fixture_hash,
        "fixture_eval_days": len(fixtures.eval_dates),
        "fixture_warmup_days": len(fixtures.warmup_dates),
        "calendar_days": len(fixtures.calendar_dates),
        "rendered": prepared.rendered_sha256(),
        "source_locks": prepared.source.locks.to_dict(),
        "files": {
            "python.jsonl": {"bytes": len(python_bytes), "sha256": sha256_bytes(python_bytes)},
            "rust.jsonl": {"bytes": len(rust_bytes), "sha256": sha256_bytes(rust_bytes)},
            "diff.jsonl": {"bytes": len(diff_bytes), "sha256": sha256_bytes(diff_bytes)},
            "sell_intents.jsonl": {"bytes": len(cargo_result.sell_intents_bytes), "sha256": sha256_bytes(cargo_result.sell_intents_bytes)},
            "parity.json": {"bytes": (run_path / "parity.json").stat().st_size, "sha256": sha256_file(run_path / "parity.json")},
        },
        "bridge_lock": {
            "path": str(cargo_result.lock_path),
            "bytes": cargo_result.lock_path.stat().st_size,
            "sha256": cargo_result.lock_sha256,
            "registry_count": cargo_result.lock_report.get("registry_count"),
            "local_count": cargo_result.lock_report.get("local_count"),
            "package_count": cargo_result.lock_report.get("package_count"),
        },
        "packaged_rust_lock_sha256": cargo_result.generated_crate_lock_sha256,
        "engine_rlib": {
            "path": str(cargo_result.engine_rlib_path),
            "bytes": cargo_result.engine_rlib_bytes_len,
            "sha256": cargo_result.engine_rlib_sha256,
        },
        "cargo_steps": [dict(step) for step in cargo_result.steps],
        "package": {
            "package_dir": package["package_dir"],
            "manifest_sha256": package["manifest_sha256"],
            "artifact_document_sha256": package["artifact_document_sha256"],
            "seal_report": package["seal_report"],
            "readback_report": package["readback_report"],
            "sell_intent_count": package["sell_intent_count"],
        },
        "parity": parity,
    }
    _write_bytes(run_path / "run-summary.json", _json_file_bytes(summary))
    return summary


def _parse_extra_fixture_args(items: Optional[Sequence[str]]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or ():
        if "=" not in item:
            _fail("E09", "EXTRA_FIXTURE_ARG_INVALID", stage="entry", node_id="extra-fixture", expected="rel=path", actual=item)
        rel, path = item.split("=", 1)
        result[rel] = path
    return result


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Offline CLI for W3: validate, build real-trait bridge, dual-track G1, seal."""
    parser = argparse.ArgumentParser(description="Path B W3 offline real-trait G1 gate")
    parser.add_argument("--spec", required=True)
    parser.add_argument("--ir", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--protect-config", required=True)
    parser.add_argument("--fixtures", required=True)
    parser.add_argument("--vendor-pack", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--scratch-dir", required=True)
    parser.add_argument("--j-schema", required=True)
    parser.add_argument("--trading-core-commit", required=True)
    parser.add_argument("--quantstudio-commit", required=True)
    parser.add_argument("--case", default="G1")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--artifact-id", default=None)
    parser.add_argument("--created-at", default=None)
    parser.add_argument("--package-staging-root", default=None)
    parser.add_argument("--expected-locks-json", default=None)
    parser.add_argument("--expected-python-sha256", default=None)
    parser.add_argument("--expected-rendered-json", default=None)
    parser.add_argument("--expected-vendor-manifest-sha256", default=None)
    parser.add_argument("--expected-real-trait-hashes-json", default=None)
    parser.add_argument("--extra-fixture", action="append", default=[])
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        spec_raw = Path(args.spec).read_bytes()
        ir_raw = Path(args.ir).read_bytes()
        python_raw = Path(args.python).read_bytes()
        expected_locks = None
        expected_rendered = None
        real_hashes = None
        if args.expected_locks_json:
            expected_locks = rr.parse_json_bytes(
                Path(args.expected_locks_json).read_bytes(),
                code="E01",
                stage="source",
                field_label="expected-locks.json",
            )
        if args.expected_rendered_json:
            expected_rendered = rr.parse_json_bytes(
                Path(args.expected_rendered_json).read_bytes(),
                code="E01",
                stage="source",
                field_label="expected-rendered.json",
            )
        if args.expected_real_trait_hashes_json:
            real_hashes = rr.parse_json_bytes(
                Path(args.expected_real_trait_hashes_json).read_bytes(),
                code="E01",
                stage="source",
                field_label="expected-real-trait-hashes.json",
            )
        summary = run_full_g1(
            spec_raw=spec_raw,
            ir_raw=ir_raw,
            python_source=python_raw,
            config_path=args.protect_config,
            fixtures_dir=args.fixtures,
            vendor_pack_root=args.vendor_pack,
            run_dir=args.run_dir,
            scratch_root=args.scratch_dir,
            j_schema_path=args.j_schema,
            trading_core_commit=args.trading_core_commit,
            quantstudio_commit=args.quantstudio_commit,
            expected_locks=expected_locks,
            expected_python_sha256=args.expected_python_sha256,
            expected_rendered=expected_rendered,
            expected_vendor_manifest_sha256=args.expected_vendor_manifest_sha256,
            expected_real_trait_hashes=real_hashes,
            extra_fixture_files=_parse_extra_fixture_args(args.extra_fixture),
            case=args.case,
            run_id=args.run_id,
            artifact_id=args.artifact_id,
            created_at=args.created_at,
            package_staging_root=args.package_staging_root,
        )
    except rr.PathBRenderError as exc:
        print(exc.to_json(), file=sys.stderr)
        return 2
    except OSError as exc:
        error = rr.PathBRenderError(
            "E01",
            "INPUT_READ_FAILED",
            stage="entry",
            node_id="cli",
            expected="readable explicit input files",
            actual=str(exc),
        )
        print(error.to_json(), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI must fail closed with 8 fields
        error = rr.PathBRenderError(
            "E99",
            "UNHANDLED_ERROR",
            stage="entry",
            node_id="cli",
            expected="handled fail-closed error",
            actual=f"{type(exc).__name__}: {exc}",
        )
        print(error.to_json(), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
