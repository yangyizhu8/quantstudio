"""Path B offline Rust rendering and closed rejection (W2).

Implements the W2 slice of the frozen SDD ``v1.0.0``:

* SPEC-B-MAP-001: closed Spec/IR/Source validation, 11-node daily dual-MA
  mapping, strict ``b.day.v1`` day input / events / account / capital checks,
  deterministic intent identity and a rendered self-contained Rust crate with
  independent NumPy-ordered mean, exact binary64-to-2-decimal half-even
  rounding, buy-only ``SignalEngine::on_snapshot`` and separate sell intents;
* SPEC-B-REJECT-001: first-error fail-closed rejection with the eight-field
  diagnostic (code/stage/strategy_id/node_id/day/expected/actual/source_hash)
  and the E01-E11/E99 code set.

This module is offline-only.  It does not access services, databases, the
trading repository, external networks, accounts, production, Cargo, Rust
compilation or G1.  It never executes untrusted Python source; Python checks
are static AST checks only.
"""

from __future__ import annotations

import ast
import datetime as _dt
import hashlib
import json
import math
import os
import re
import stat
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from quantstudio.backtest.libs.security_code_rules import (
    classify_security,
    exchange_of,
)

from .build_strategy_ir import build_strategy_ir
from .contracts import (
    ContractValidationError,
    validate_strategy_ir,
    validate_strategy_spec,
)
from .ir_nodes import StrategyIR

# ---------------------------------------------------------------------------
# Frozen constants (SPEC-B-MAP-001 / SPEC-B-REJECT-001)
# ---------------------------------------------------------------------------

SPEC_B_MAP_ID = "SPEC-B-MAP-001"
SPEC_B_REJECT_ID = "SPEC-B-REJECT-001"
SDD_VERSION = "1.0.0"
DAY_SCHEMA = "b.day.v1"
RUST_ENGINE_FILE = "rust/src/lib.rs"
RUST_CARGO_FILE = "rust/Cargo.toml"
RUST_TEMPLATE_LIB = "path_b_lib.rs.j2"
RUST_TEMPLATE_CARGO = "path_b_cargo.toml.j2"

TICK_SIZE = Decimal("0.01")
ROUND_LOT = 100
U32_MAX = 4294967295
STOCK_FILTER_NAMES = (
    "exclude_st",
    "exclude_suspended",
    "exclude_delisted",
    "exclude_delisting_sorting",
    "exclude_star_market",
    "exclude_bse",
    "min_listing_trade_days",
    "exclude_invalid_price",
    "exclude_zero_volume",
    "block_limit_up_buy",
    "block_limit_down_sell",
    "enforce_t1",
    "round_lot",
)
STOCK_FILTER_TRUE_NAMES = (
    "exclude_st",
    "exclude_suspended",
    "exclude_delisted",
    "exclude_delisting_sorting",
    "exclude_star_market",
    "exclude_bse",
    "exclude_invalid_price",
    "exclude_zero_volume",
    "block_limit_up_buy",
    "block_limit_down_sell",
    "enforce_t1",
)
MIN_LISTING_TRADE_DAYS = 252
HARDCODED_PROTECTED_IDS = frozenset(
    {"etf_momentum", "smallcap_guard", "dual_ma_sample"}
)
DEFAULT_PROTECTED_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "strategy_fidelity_gates.json"
)
OFFICIAL_OPEN_SOURCE = "official_open"
AUCTION_FALLBACK_MARKERS = frozenset(
    {
        "auction_last_price_fallback",
        "auction_last_price",
        "auction_last",
        "auction_fallback",
    }
)
MARKET_OPEN_ASOF = "09:30:00"
OPEN_EVENT = "OPEN"
TICK_EVENT = "TICK"
EVENT_NAMES = frozenset({OPEN_EVENT, TICK_EVENT})
TICK_EVENT_SOURCE = "none"

ERROR_CODES = (
    "E01",
    "E02",
    "E03",
    "E04",
    "E05",
    "E06",
    "E07",
    "E08",
    "E09",
    "E10",
    "E11",
    "E99",
)
ERROR_CLASSES = {
    "E01": "SOURCE",
    "E02": "GRAPH",
    "E03": "OP",
    "E04": "PY",
    "E05": "CLOCK",
    "E06": "DATA",
    "E07": "STATE",
    "E08": "ORDER",
    "E09": "PACKAGE",
    "E10": "BUILD",
    "E11": "PARITY",
    "E99": "UNKNOWN",
}
STAGES = ("entry", "source", "data", "generate", "build", "parity")
ERROR_DEFAULT_STAGE = {
    "E01": "source",
    "E02": "generate",
    "E03": "generate",
    "E04": "generate",
    "E05": "generate",
    "E06": "data",
    "E07": "data",
    "E08": "data",
    "E09": "generate",
    "E10": "build",
    "E11": "parity",
    "E99": "entry",
}

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_STRATEGY_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CODE_RE = re.compile(r"^(\d{6})\.(SH|SZ)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_PLUS8_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?\+08:00$"
)
_SAFE_REPORT_TEXT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UNSET_SOURCE_HASH = "0" * 64

# Top-level Spec keys: the frozen Strategy Spec v1 schema requires these; the
# two builder metadata inputs are allowed as optional fields.  Any other key
# is an extra parameter and rejected as E02.
_SPEC_REQUIRED_KEYS = (
    "spec_version",
    "strategy_id",
    "strategy_name",
    "strategy_type",
    "asset_class",
    "target_platforms",
    "contract_versions",
    "time_model",
    "engine_profile",
    "universe",
    "hard_filters",
    "signals",
    "portfolio",
    "execution",
    "risk",
    "costs",
    "data_requirements",
    "capability_requirements",
    "approximations",
    "user_confirmations",
    "validation_policy",
    "output",
)
_SPEC_OPTIONAL_KEYS = ("benchmark", "initial_capital")
_CONTRACT_VERSION_KEYS = (
    "strategy_spec_version",
    "engine_semantics_version",
    "provider_contract_version",
    "security_code_rules_version",
    "ptrade_profile_version",
    "renderer_version",
    "skill_version",
)
_TIME_MODEL_REQUIRED_KEYS = (
    "market_data_frequency",
    "factor_frequency",
    "signal_frequency",
    "decision_clock",
    "execution_clock",
    "portfolio_valuation_frequency",
    "holding_period_unit",
    "signal_data_cutoff",
)
_ENGINE_PROFILE_KEYS = (
    "profile_id",
    "event_type",
    "bar_frequency",
    "market_depth",
    "order_book_levels",
    "schema_supported",
    "execution_status",
)
_PORTFOLIO_PARAM_KEYS = (
    "max_positions",
    "rebalance",
    "target_weight",
)
_RISK_PARAM_KEYS = ("max_single_weight", "cash_buffer")
_EXECUTION_KEYS = ("mode", "match_price_mode", "order_type", "allow_partial_fill")
_COST_KEYS = (
    "commission_rate",
    "minimum_commission",
    "stamp_tax_rate",
    "transfer_fee_rate",
    "slippage_bps",
)
_DATA_REQUIREMENT_KEYS = (
    "dataset",
    "frequency",
    "fields",
    "required",
    "pit_required",
)
_CONFIRMATION_KEYS = (
    "confirmation_id",
    "status",
    "confirmed_at",
    "note",
)
_VALIDATION_POLICY_KEYS = (
    "no_lookahead",
    "hard_filters",
    "strict_public_api",
    "smoke_backtest",
)
_OUTPUT_KEYS = ("root", "overwrite")
_APPROXIMATION_KEYS = (
    "mode",
    "original_execution_clock",
    "approximation",
    "approximation_reason",
    "user_confirmed",
    "risk_disclosure",
)
_ALLOWED_CAPABILITIES = frozenset(
    {
        "stock_daily_backtest",
        "stock_status_filter",
        "ptrade_default_public_api",
    }
)

_IR_TOP_KEYS = (
    "strategy_ir_version",
    "strategy_id",
    "source_spec_sha256",
    "contract_versions",
    "engine_profile",
    "time_model",
    "metadata",
    "nodes",
)
_NODE_KEYS = (
    "node_id",
    "node_type",
    "input",
    "output",
    "parameters",
    "required_capabilities",
    "timing",
    "platform_mapping",
    "validation_rules",
)
_PLATFORM_KEYS = ("quantstudio", "ptrade-default")

_DAY_INPUT_KEYS = (
    "schema",
    "strategy_id",
    "strategy_version",
    "prefix",
    "capital_key",
    "config_version",
    "spec_sha256",
    "ir_sha256",
    "params_sha256",
    "calendar_sha256",
    "date",
    "prev_date",
    "asof",
    "symbol",
    "adjustment_id",
    "factor_sha256",
    "status_asof",
    "selection",
    "history",
    "account",
    "capital",
)
_SELECTION_KEYS = (
    "is_st",
    "is_suspended",
    "is_delisted",
    "is_delisting_sorting",
    "is_star_market",
    "is_bse",
    "listing_trade_days",
    "prev_raw_close",
    "prev_raw_volume",
)
_HISTORY_BAR_KEYS = ("day", "close_pre", "visible_at")
_ACCOUNT_KEYS = ("asof", "cash", "amount", "enable_amount", "bought_today")
_CAPITAL_REQUIRED_KEYS = (
    "is_use",
    "base_max_position",
    "max_position",
    "realized_pnl",
    "auto_adjust",
    "min_interval_sec",
)
_CAPITAL_OPTIONAL_KEYS = ("catchup_threshold",)
_EVENT_KEYS = (
    "day",
    "asof",
    "seq",
    "event",
    "symbol",
    "tick_size",
    "halt",
    "limit_up",
    "limit_down",
    "open_source",
    "snapshot",
)
_SNAPSHOT_KEYS = ("open", "ts", "quotes")
_QUOTE_KEYS = ("last_price", "ts")


# ---------------------------------------------------------------------------
# Error model: eight-field fail-closed diagnostic
# ---------------------------------------------------------------------------


def _brief(value: Any, limit: int = 400) -> str:
    if isinstance(value, str):
        text = value
    elif isinstance(value, bytes):
        text = value.decode("utf-8", errors="replace")
    else:
        try:
            text = json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
        except (TypeError, ValueError):
            text = repr(value)
    text = _SAFE_REPORT_TEXT_RE.sub(" ", text.replace("\r", "\\r").replace("\n", "\\n"))
    if len(text) > limit:
        text = text[:limit] + "..."
    return text


class PathBRenderError(ValueError):
    """Fail-closed Path B W2 rejection with exactly eight diagnostic fields."""

    __slots__ = (
        "code",
        "stage",
        "strategy_id",
        "node_id",
        "day",
        "expected",
        "actual",
        "source_hash",
        "_reason",
    )

    def __init__(
        self,
        code: str,
        reason: str = "",
        *,
        stage: Optional[str] = None,
        strategy_id: Any = "",
        node_id: Any = "",
        day: Any = "",
        expected: Any = "",
        actual: Any = "",
        source_hash: Optional[str] = None,
    ) -> None:
        if code not in ERROR_CODES:
            code = "E99"
            reason = reason or "UNKNOWN_ERROR_CODE"
        stage_value = stage or ERROR_DEFAULT_STAGE[code]
        if stage_value not in STAGES:
            stage_value = ERROR_DEFAULT_STAGE[code]
        self.code = code
        self.stage = stage_value
        self.strategy_id = "" if strategy_id is None else _brief(strategy_id, 160)
        self.node_id = "" if node_id is None else _brief(node_id, 240)
        self.day = "" if day is None else _brief(day, 32)
        self.expected = _brief(expected)
        self.actual = _brief(actual)
        self.source_hash = (
            source_hash if isinstance(source_hash, str) and source_hash else _UNSET_SOURCE_HASH
        )
        self._reason = reason or ERROR_CLASSES.get(self.code, "UNKNOWN")
        message = (
            f"{self.code}[{self.stage}]:{self._reason} "
            f"strategy_id={self.strategy_id or '-'} node_id={self.node_id or '-'} "
            f"day={self.day or '-'} expected={self.expected or '-'} "
            f"actual={self.actual or '-'} source_hash={self.source_hash}"
        )
        super().__init__(message)

    def to_dict(self) -> dict[str, str]:
        """Return exactly the frozen eight diagnostic fields."""
        return {
            "code": self.code,
            "stage": self.stage,
            "strategy_id": self.strategy_id,
            "node_id": self.node_id,
            "day": self.day,
            "expected": self.expected,
            "actual": self.actual,
            "source_hash": self.source_hash,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


@dataclass
class _Ctx:
    strategy_id: str = ""
    node_id: str = ""
    day: str = ""
    source_hash: str = _UNSET_SOURCE_HASH

    def fail(
        self,
        code: str,
        reason: str,
        *,
        stage: Optional[str] = None,
        node_id: Optional[str] = None,
        day: Optional[str] = None,
        expected: Any = "",
        actual: Any = "",
        source_hash: Optional[str] = None,
        strategy_id: Optional[str] = None,
    ) -> None:
        raise PathBRenderError(
            code,
            reason,
            stage=stage,
            strategy_id=self.strategy_id if strategy_id is None else strategy_id,
            node_id=self.node_id if node_id is None else node_id,
            day=self.day if day is None else day,
            expected=expected,
            actual=actual,
            source_hash=self.source_hash if source_hash is None else source_hash,
        )

    def derive(self, **updates: Any) -> "_Ctx":
        data = {
            "strategy_id": self.strategy_id,
            "node_id": self.node_id,
            "day": self.day,
            "source_hash": self.source_hash,
        }
        data.update(updates)
        return _Ctx(**data)


# ---------------------------------------------------------------------------
# Strict JSON/JSONL parsing and digest locks
# ---------------------------------------------------------------------------


class _DuplicateKey(Exception):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(key)


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON number: {token}")


def _pairs_hook(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(key)
        result[key] = value
    return result


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def canonical_json_text(value: Any, *, compact: bool = False) -> str:
    """Default-separator canonical JSON for source hashes.

    ``compact=False`` deliberately uses Python's default ``(', ', ': ')``
    separators: this is the frozen SPEC-B-MAP-001 source digest rule.
    """
    if compact:
        return json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_spec_sha256(spec: Mapping[str, Any]) -> str:
    return sha256_text(canonical_json_text(spec))


def canonical_json_sha256(value: Any) -> str:
    return sha256_text(canonical_json_text(value))


def _safe_payload_hash(value: Any) -> str:
    try:
        return canonical_json_sha256(value)
    except (TypeError, ValueError):
        return sha256_text(repr(value))


def _ensure_raw_bytes(raw: bytes | str, source_hash: Optional[str] = None) -> bytes:
    if isinstance(raw, bytes):
        data = raw
    elif isinstance(raw, str):
        data = raw.encode("utf-8")
    else:
        raise PathBRenderError(
            "E01",
            "RAW_NOT_BYTES_OR_TEXT",
            source_hash=source_hash,
            expected="raw UTF-8 JSON bytes or text",
            actual=type(raw).__name__,
        )
    return data


def parse_json_bytes(
    data: bytes | str,
    *,
    code: str = "E01",
    stage: Optional[str] = None,
    field_label: str = "$",
    ctx: Optional[_Ctx] = None,
    decimal_floats: bool = False,
    allow_empty: bool = False,
) -> Any:
    """Parse raw JSON, rejecting BOM, invalid UTF-8, duplicate keys and non-finite."""
    raw = _ensure_raw_bytes(data)
    source_hash = sha256_bytes(raw)
    base = ctx.derive(source_hash=source_hash) if ctx else _Ctx(source_hash=source_hash)
    label = field_label or "$"
    if not raw:
        if allow_empty:
            return None
        base.fail(code, "EMPTY_JSON", stage=stage, node_id=label, expected="non-empty JSON", actual="empty input")
    if raw.startswith(b"\xef\xbb\xbf"):
        base.fail(code, "BOM_REJECTED", stage=stage, node_id=label, expected="UTF-8 without BOM", actual="UTF-8 BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        base.fail(code, "INVALID_UTF8", stage=stage, node_id=label, expected="valid UTF-8", actual=str(exc))
    try:
        return json.loads(
            text,
            object_pairs_hook=_pairs_hook,
            parse_constant=_reject_constant,
            parse_float=Decimal if decimal_floats else float,
        )
    except _DuplicateKey as exc:
        base.fail(
            code,
            "DUPLICATE_JSON_KEY",
            stage=stage,
            node_id=f"{label}.{exc.key}",
            expected="unique JSON object keys",
            actual=f"duplicate key {exc.key!r}",
        )
    except (json.JSONDecodeError, ValueError) as exc:
        base.fail(code, "INVALID_JSON", stage=stage, node_id=label, expected="valid JSON", actual=str(exc))
    return None  # pragma: no cover - fail() raises


def parse_jsonl_bytes(
    data: bytes | str,
    *,
    code: str = "E06",
    stage: Optional[str] = None,
    field_label: str = "events.jsonl",
    ctx: Optional[_Ctx] = None,
    decimal_floats: bool = True,
    allow_empty: bool = False,
) -> list[dict[str, Any]]:
    raw = _ensure_raw_bytes(data)
    source_hash = sha256_bytes(raw)
    base = ctx.derive(source_hash=source_hash) if ctx else _Ctx(source_hash=source_hash)
    if not raw:
        if allow_empty:
            return []
        base.fail(code, "EMPTY_JSONL", stage=stage, node_id=field_label, expected="non-empty JSONL", actual="empty input")
    if raw.startswith(b"\xef\xbb\xbf"):
        base.fail(code, "BOM_REJECTED", stage=stage, node_id=field_label, expected="UTF-8 without BOM", actual="UTF-8 BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        base.fail(code, "INVALID_UTF8", stage=stage, node_id=field_label, expected="valid UTF-8", actual=str(exc))
    if "\r" in text:
        base.fail(code, "JSONL_CRLF", stage=stage, node_id=field_label, expected="LF line endings", actual="CR present")
    if text and not text.endswith("\n"):
        base.fail(code, "JSONL_NO_FINAL_LF", stage=stage, node_id=field_label, expected="final LF", actual="missing final LF")
    rows: list[dict[str, Any]] = []
    for index, line in enumerate(text.split("\n")[:-1], start=1):
        if line == "":
            base.fail(code, "JSONL_BLANK_LINE", stage=stage, node_id=f"{field_label}:{index}", expected="non-empty JSON line", actual="blank line")
        try:
            obj = parse_json_bytes(
                line.encode("utf-8"),
                code=code,
                stage=stage,
                field_label=f"{field_label}:{index}",
                ctx=base,
                decimal_floats=decimal_floats,
            )
        except PathBRenderError as exc:
            line_reason = "INVALID_JSONL_LINE"
            if exc._reason == "DUPLICATE_JSON_KEY":
                line_reason = "JSONL_DUPLICATE_JSON_KEY"
            raise PathBRenderError(
                exc.code,
                line_reason,
                stage=stage or exc.stage,
                strategy_id=base.strategy_id,
                node_id=f"{field_label}:{index}",
                day=base.day,
                expected="valid JSON object line",
                actual=exc.actual,
                source_hash=source_hash,
            ) from exc
        if not isinstance(obj, dict):
            base.fail(code, "JSONL_NOT_OBJECT", stage=stage, node_id=f"{field_label}:{index}", expected="JSON object", actual=type(obj).__name__)
        rows.append(obj)
    if not rows and not allow_empty:
        base.fail(code, "EMPTY_JSONL", stage=stage, node_id=field_label, expected="at least one row", actual="0 rows")
    return rows


# ---------------------------------------------------------------------------
# Basic typed helpers
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _dec(value: Any, label: str, ctx: _Ctx, code: str = "E06") -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        ctx.fail(code, "NOT_A_NUMBER", node_id=label, expected="finite JSON number", actual=_brief(value))
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    else:
        if not math.isfinite(float(value)):
            ctx.fail(code, "NON_FINITE_NUMBER", node_id=label, expected="finite number", actual=repr(value))
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            ctx.fail(code, "INVALID_NUMBER", node_id=label, expected="finite decimal number", actual=repr(value))
    if not result.is_finite():
        ctx.fail(code, "NON_FINITE_NUMBER", node_id=label, expected="finite number", actual=str(result))
    return result


def _positive(value: Any, label: str, ctx: _Ctx, code: str = "E06") -> Decimal:
    result = _dec(value, label, ctx, code)
    if result <= 0:
        ctx.fail(code, "NON_POSITIVE_NUMBER", node_id=label, expected="> 0", actual=str(result))
    return result


def _nonnegative(value: Any, label: str, ctx: _Ctx, code: str = "E06") -> Decimal:
    result = _dec(value, label, ctx, code)
    if result < 0:
        ctx.fail(code, "NEGATIVE_NUMBER", node_id=label, expected=">= 0", actual=str(result))
    return result


def _require_int(
    value: Any,
    label: str,
    ctx: _Ctx,
    *,
    code: str = "E06",
    minimum: Optional[int] = None,
    maximum: Optional[int] = None,
) -> int:
    if not _is_int(value):
        ctx.fail(code, "NOT_INTEGER", node_id=label, expected="integer", actual=_brief(value))
    if minimum is not None and value < minimum:
        ctx.fail(code, "INTEGER_TOO_SMALL", node_id=label, expected=f">= {minimum}", actual=str(value))
    if maximum is not None and value > maximum:
        ctx.fail(code, "INTEGER_TOO_LARGE", node_id=label, expected=f"<= {maximum}", actual=str(value))
    return int(value)


def _require_bool(value: Any, label: str, ctx: _Ctx, *, code: str = "E06") -> bool:
    if not isinstance(value, bool):
        ctx.fail(code, "NOT_BOOLEAN", node_id=label, expected="boolean", actual=_brief(value))
    return value


def _require_str(
    value: Any,
    label: str,
    ctx: _Ctx,
    *,
    code: str = "E06",
    nonempty: bool = True,
) -> str:
    if not isinstance(value, str):
        ctx.fail(code, "NOT_STRING", node_id=label, expected="string", actual=_brief(value))
    if nonempty and not value:
        ctx.fail(code, "EMPTY_STRING", node_id=label, expected="non-empty string", actual="''")
    return value


def _require_sha(
    value: Any,
    label: str,
    ctx: _Ctx,
    *,
    code: str = "E06",
) -> str:
    if not isinstance(value, str) or not _SHA256_RE.match(value):
        ctx.fail(code, "INVALID_SHA256", node_id=label, expected="lowercase 64-hex sha256", actual=_brief(value))
    return value


def _require_exact_keys(
    obj: Any,
    expected: Iterable[str],
    label: str,
    ctx: _Ctx,
    *,
    required: Optional[Iterable[str]] = None,
    code: str = "E02",
    extra_code: Optional[str] = None,
    missing_code: Optional[str] = None,
) -> dict[str, Any]:
    if not isinstance(obj, dict):
        ctx.fail(code, "NOT_OBJECT", node_id=label, expected="JSON object", actual=_brief(obj))
    expected_set = set(expected)
    required_set = set(expected if required is None else required)
    actual_set = set(obj.keys())
    missing = sorted(required_set - actual_set)
    extra = sorted(actual_set - expected_set)
    if extra:
        ctx.fail(
            extra_code or code,
            "EXTRA_FIELD",
            node_id=f"{label}.{extra[0]}",
            expected=f"allowed fields {sorted(expected_set)}",
            actual=f"extra field(s) {extra}",
        )
    if missing:
        ctx.fail(
            missing_code or code,
            "MISSING_FIELD",
            node_id=f"{label}.{missing[0]}",
            expected=f"required fields include {sorted(required_set)}",
            actual=f"missing field(s) {missing}",
        )
    return obj


def _typed_equal(left: Any, right: Any) -> bool:
    """Strict JSON type-aware equality (bool is not int, 1 is not 1.0)."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if set(left.keys()) != set(right.keys()):
            return False
        return all(_typed_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(_typed_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, float):
        if not (math.isfinite(left) and math.isfinite(right)):
            return False
        return left == right
    return left == right


def _parse_date(value: Any, label: str, ctx: _Ctx, *, code: str = "E06") -> _dt.date:
    text = _require_str(value, label, ctx, code=code)
    if not _DATE_RE.match(text):
        ctx.fail(code, "INVALID_DATE", node_id=label, expected="YYYY-MM-DD", actual=text)
    try:
        return _dt.date.fromisoformat(text)
    except ValueError as exc:
        ctx.fail(code, "INVALID_DATE", node_id=label, expected="valid calendar YYYY-MM-DD", actual=str(exc))
    raise AssertionError("unreachable")  # pragma: no cover


def _parse_iso_plus8(value: Any, label: str, ctx: _Ctx, *, code: str = "E06") -> _dt.datetime:
    text = _require_str(value, label, ctx, code=code)
    if not _ISO_PLUS8_RE.match(text):
        ctx.fail(code, "INVALID_TIMESTAMP", node_id=label, expected="ISO timestamp with +08:00", actual=text)
    try:
        parsed = _dt.datetime.fromisoformat(text)
    except ValueError as exc:
        ctx.fail(code, "INVALID_TIMESTAMP", node_id=label, expected="valid ISO timestamp", actual=str(exc))
    if parsed.utcoffset() != _dt.timedelta(hours=8):
        ctx.fail(code, "INVALID_TIMEZONE", node_id=label, expected="+08:00", actual=text)
    return parsed


def _is_ordinary_ashare_symbol(code: Any, label: str, ctx: _Ctx, *, code_for_error: str = "E03") -> str:
    symbol = _require_str(code, label, ctx, code=code_for_error)
    match = _CODE_RE.match(symbol)
    if not match:
        ctx.fail(
            code_for_error,
            "SYMBOL_OUT_OF_WHITELIST",
            node_id=label,
            expected="six digits with .SH or .SZ",
            actual=symbol,
        )
    bare, suffix = match.group(1), match.group(2)
    classification = classify_security(symbol)
    exch = exchange_of(symbol)
    if suffix == "SH" and exch != "SH":
        ctx.fail(code_for_error, "EXCHANGE_MISMATCH", node_id=label, expected="SH security master", actual=f"{symbol} classified as {exch}")
    if suffix == "SZ" and exch != "SZ":
        ctx.fail(code_for_error, "EXCHANGE_MISMATCH", node_id=label, expected="SZ security master", actual=f"{symbol} classified as {exch}")
    if classification in {"star_market", "bse"}:
        ctx.fail(
            code_for_error,
            "STAR_OR_BSE_EXCLUDED",
            node_id=label,
            expected="ordinary Shanghai/Shenzhen A-share (no STAR/BSE)",
            actual=f"{symbol} classified as {classification}",
        )
    if classification not in {"main_board", "chinext"}:
        ctx.fail(
            code_for_error,
            "SECURITY_MASTER_NOT_ORDINARY_A_SHARE",
            node_id=label,
            expected="main_board or chinext ordinary A-share",
            actual=f"{symbol}:{bare} classified as {classification}",
        )
    return symbol


def _ensure_file_outside_git(path: Path, label: str, ctx: _Ctx, *, code: str = "E09") -> None:
    resolved = path.resolve()
    for ancestor in (resolved, *resolved.parents):
        if (ancestor / ".git").exists():
            ctx.fail(
                code,
                "PACKAGE_INSIDE_GIT_REPO",
                node_id=label,
                expected="out-of-tree evidence/output path",
                actual=str(ancestor),
            )


# ---------------------------------------------------------------------------
# Protected strategy config (E01 fail-closed; never fall back to hardcoded only)
# ---------------------------------------------------------------------------


def load_protected_ids(
    config_path: str | Path | None = None,
    *,
    ctx: Optional[_Ctx] = None,
) -> set[str]:
    """Load the frozen protection list union without silently ignoring bad config."""
    base = ctx or _Ctx()
    path = Path(config_path) if config_path is not None else DEFAULT_PROTECTED_CONFIG
    try:
        if not path.is_absolute():
            path = path.resolve()
        if not path.exists():
            base.fail(
                "E01",
                "PROTECTED_CONFIG_MISSING",
                node_id="protected_config",
                expected="readable config/strategy_fidelity_gates.json",
                actual=str(path),
            )
        try:
            st = os.lstat(path)
        except OSError as exc:
            base.fail("E01", "PROTECTED_CONFIG_STAT_FAILED", node_id="protected_config", expected="regular file", actual=str(exc))
        if stat.S_ISLNK(st.st_mode):
            base.fail("E01", "PROTECTED_CONFIG_SYMLINK", node_id="protected_config", expected="regular non-link file", actual=str(path))
        if not stat.S_ISREG(st.st_mode):
            base.fail("E01", "PROTECTED_CONFIG_NOT_FILE", node_id="protected_config", expected="regular file", actual=str(path))
        raw = path.read_bytes()
        parse_raw = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
        payload = parse_json_bytes(
            parse_raw,
            code="E01",
            field_label="protected_config",
            ctx=base,
        )
    except PathBRenderError:
        raise
    except OSError as exc:
        base.fail("E01", "PROTECTED_CONFIG_UNREADABLE", node_id="protected_config", expected="readable regular file", actual=str(exc))
    if not isinstance(payload, dict) or not isinstance(payload.get("gates"), dict):
        base.fail(
            "E01",
            "PROTECTED_CONFIG_INVALID",
            node_id="protected_config.gates",
            expected="object with gates map",
            actual=_brief(payload),
        )
    gates = payload["gates"]
    if any(not isinstance(key, str) or not key for key in gates.keys()):
        base.fail(
            "E01",
            "PROTECTED_CONFIG_INVALID_GATE_KEY",
            node_id="protected_config.gates",
            expected="non-empty string gate keys",
            actual=_brief(list(gates.keys())),
        )
    return set(HARDCODED_PROTECTED_IDS) | set(gates.keys())


def _assert_not_protected(strategy_id: str, protected: set[str], ctx: _Ctx) -> None:
    if strategy_id in protected:
        ctx.fail(
            "E01",
            "PROTECTED_STRATEGY_ID",
            node_id="strategy_id",
            expected="non-protected strategy_id",
            actual=strategy_id,
        )


# ---------------------------------------------------------------------------
# Validated data models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceLocks:
    raw_spec_sha256: str
    canonical_spec_sha256: str
    raw_ir_sha256: str
    canonical_ir_sha256: str
    python_sha256: str
    protected_config_sha256: str

    def to_dict(self) -> dict[str, str]:
        return {
            "raw_spec_sha256": self.raw_spec_sha256,
            "canonical_spec_sha256": self.canonical_spec_sha256,
            "raw_ir_sha256": self.raw_ir_sha256,
            "canonical_ir_sha256": self.canonical_ir_sha256,
            "python_sha256": self.python_sha256,
            "protected_config_sha256": self.protected_config_sha256,
        }


@dataclass(frozen=True)
class StrategyBlueprint:
    strategy_id: str
    strategy_name: str
    security_code: str
    fast_id: str
    slow_id: str
    cross_id: str
    fast_window: int
    slow_window: int
    lookback: int
    round_lot: int
    min_listing_days: int
    spec_filters: Mapping[str, Any]
    contract_versions: Mapping[str, Any]
    engine_profile: Mapping[str, Any]
    time_model: Mapping[str, Any]
    metadata: Mapping[str, Any]


@dataclass(frozen=True)
class ValidatedSource:
    strategy_id: str
    spec: Mapping[str, Any]
    ir: Mapping[str, Any]
    locks: SourceLocks
    blueprint: StrategyBlueprint
    python_source: str
    python_sha256: str
    protected_ids: frozenset[str]
    protected_config_path: str


@dataclass(frozen=True)
class SelectionState:
    is_st: bool
    is_suspended: bool
    is_delisted: bool
    is_delisting_sorting: bool
    is_star_market: bool
    is_bse: bool
    listing_trade_days: int
    prev_raw_close: Decimal
    prev_raw_volume: Decimal


@dataclass(frozen=True)
class HistoryBarData:
    day: str
    close_pre: Decimal
    visible_at: str


@dataclass(frozen=True)
class AccountState:
    asof: str
    cash: Decimal
    amount: int
    enable_amount: int
    bought_today: int


@dataclass(frozen=True)
class CapitalState:
    is_use: bool
    base_max_position: Decimal
    max_position: Decimal
    realized_pnl: Decimal
    auto_adjust: bool
    min_interval_sec: int
    catchup_threshold: Optional[Decimal]


@dataclass(frozen=True)
class DayExpectation:
    strategy_id: str
    strategy_version: str
    config_version: str
    spec_sha256: str
    ir_sha256: str
    params_sha256: str
    calendar_sha256: str
    date: str
    prefix: Optional[str] = None
    run_batch: Optional[str] = None
    security_code: Optional[str] = None
    fast_window: Optional[int] = None
    slow_window: Optional[int] = None
    factor_sha256: Optional[str] = None
    min_listing_days: Optional[int] = None


@dataclass(frozen=True)
class ValidatedDayInput:
    payload: Mapping[str, Any]
    strategy_id: str
    strategy_version: str
    prefix: str
    capital_key: str
    config_version: str
    spec_sha256: str
    ir_sha256: str
    params_sha256: str
    calendar_sha256: str
    date: str
    prev_date: str
    asof: str
    symbol: str
    adjustment_id: str
    factor_sha256: str
    status_asof: str
    selection: SelectionState
    history: tuple[HistoryBarData, ...]
    account: AccountState
    capital: CapitalState
    raw_sha256: str
    expectation: DayExpectation

    @property
    def disabled(self) -> bool:
        return not self.capital.is_use

    @property
    def selection_passed(self) -> bool:
        if self.selection.is_st or self.selection.is_suspended:
            return False
        if self.selection.is_delisted or self.selection.is_delisting_sorting:
            return False
        if self.selection.is_star_market or self.selection.is_bse:
            return False
        minimum_listing = self.expectation.min_listing_days or MIN_LISTING_TRADE_DAYS
        if self.selection.listing_trade_days < minimum_listing:
            return False
        if self.selection.prev_raw_close <= 0:
            return False
        if self.selection.prev_raw_volume <= 0:
            return False
        return True


@dataclass(frozen=True)
class QuoteData:
    last_price: Decimal
    ts: str


@dataclass(frozen=True)
class SnapshotData:
    open: Decimal
    ts: str
    quotes: Mapping[str, QuoteData]


@dataclass(frozen=True)
class OpenEventData:
    day: str
    asof: str
    seq: int
    event: str
    symbol: str
    tick_size: Decimal
    halt: bool
    limit_up: Decimal
    limit_down: Decimal
    open_source: str
    snapshot: SnapshotData


@dataclass(frozen=True)
class EventValidation:
    open_event: Optional[OpenEventData]
    blocked_reason: Optional[str]
    events_count: int
    rows: tuple[Mapping[str, Any], ...]
    raw_sha256: str


@dataclass(frozen=True)
class BuyPlan:
    raw_shares: int
    quantity: int
    blocked_reason: Optional[str]
    cash: Decimal
    open_price: Decimal


@dataclass(frozen=True)
class RenderedCrate:
    source: ValidatedSource
    lib_rs: str
    cargo_toml: str
    context: Mapping[str, Any]

    def files(self) -> dict[str, str]:
        return {
            RUST_CARGO_FILE: self.cargo_toml,
            RUST_ENGINE_FILE: self.lib_rs,
        }

    def file_bytes(self) -> dict[str, bytes]:
        return {
            RUST_CARGO_FILE: self.cargo_toml.encode("utf-8"),
            RUST_ENGINE_FILE: self.lib_rs.encode("utf-8"),
        }


def _expectation_to_dict(expectation: DayExpectation) -> dict[str, Any]:
    return {
        "strategy_id": expectation.strategy_id,
        "strategy_version": expectation.strategy_version,
        "config_version": expectation.config_version,
        "spec_sha256": expectation.spec_sha256,
        "ir_sha256": expectation.ir_sha256,
        "params_sha256": expectation.params_sha256,
        "calendar_sha256": expectation.calendar_sha256,
        "date": expectation.date,
        "prefix": expectation.prefix,
        "run_batch": expectation.run_batch,
        "security_code": expectation.security_code,
        "fast_window": expectation.fast_window,
        "slow_window": expectation.slow_window,
        "factor_sha256": expectation.factor_sha256,
        "min_listing_days": expectation.min_listing_days,
    }


# ---------------------------------------------------------------------------
# Spec / IR / Python source validation (SPEC-B-MAP-001 + E01-E05)
# ---------------------------------------------------------------------------


def _contract_message(exc: BaseException) -> str:
    return _brief(str(exc), 600)


def _validate_spec_schema(spec: Mapping[str, Any], ctx: _Ctx) -> None:
    try:
        validate_strategy_spec(spec)
    except ContractValidationError as exc:
        message = _contract_message(exc)
        if "must not contain" in message:
            code, reason = "E02", "SPEC_EXTRA_FIELD"
        elif "must contain" in message:
            code, reason = "E02", "SPEC_MISSING_FIELD"
        elif any(
            token in message
            for token in (
                "execution_clock",
                "decision_clock",
                "signal_data_cutoff",
                "market_data_frequency",
                "factor_frequency",
                "signal_frequency",
                "portfolio_valuation_frequency",
                "bar_frequency",
                "scheduled entry/exit",
                "overnight timed exit",
                "time model",
            )
        ):
            code, reason = "E05", "CLOCK_CONTRACT_VIOLATION"
        elif "asset_class" in message or "universe" in message or "operation" in message:
            code, reason = "E03", "UNSUPPORTED_OPERATION"
        else:
            code, reason = "E01", "SPEC_SCHEMA_INVALID"
        ctx.fail(
            code,
            reason,
            node_id="spec",
            expected="valid frozen Strategy Spec v1",
            actual=message,
        )
    except (TypeError, ValueError) as exc:
        ctx.fail(
            "E01",
            "SPEC_SCHEMA_INVALID",
            node_id="spec",
            expected="valid frozen Strategy Spec v1",
            actual=_brief(str(exc)),
        )


def _validate_ir_schema(ir: Mapping[str, Any], ctx: _Ctx) -> None:
    try:
        validate_strategy_ir(ir)
    except ContractValidationError as exc:
        message = _contract_message(exc)
        if "strategy_ir_version" in message:
            ctx.fail(
                "E01",
                "IR_VERSION_NOT_STRING_1_0",
                node_id="strategy_ir_version",
                expected="\"1.0\"",
                actual=message,
            )
        if "must not contain" in message:
            reason = "IR_EXTRA_FIELD"
        elif "must contain" in message:
            reason = "IR_MISSING_FIELD"
        elif "last node" in message or "first node" in message or "IR-ORDER" in message:
            reason = "IR_NODE_ORDER_OR_COUNT"
        else:
            reason = "IR_GRAPH_INVALID"
        ctx.fail(
            "E02",
            reason,
            node_id="ir",
            expected="valid frozen Strategy IR v1 graph",
            actual=message,
        )
    except (TypeError, ValueError) as exc:
        ctx.fail(
            "E02",
            "IR_GRAPH_INVALID",
            node_id="ir",
            expected="valid frozen Strategy IR v1 graph",
            actual=_brief(str(exc)),
        )


def _require_mapping_obj(value: Any, label: str, ctx: _Ctx, *, code: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        ctx.fail(code, "NOT_OBJECT", node_id=label, expected="JSON object", actual=_brief(value))
    return value


def _require_list(value: Any, label: str, ctx: _Ctx, *, code: str) -> list[Any]:
    if not isinstance(value, list):
        ctx.fail(code, "NOT_ARRAY", node_id=label, expected="JSON array", actual=_brief(value))
    return value


def _spec_whitelist(spec: Mapping[str, Any], ctx: _Ctx) -> StrategyBlueprint:
    strategy_id = spec.get("strategy_id")
    if not isinstance(strategy_id, str) or not _STRATEGY_ID_RE.match(strategy_id):
        ctx.fail(
            "E01",
            "INVALID_STRATEGY_ID",
            node_id="strategy_id",
            expected="lowercase identifier matching frozen schema",
            actual=_brief(strategy_id),
        )
    subctx = ctx.derive(strategy_id=strategy_id)
    _require_mapping_obj(spec, "spec", subctx, code="E01")
    _require_exact_keys(
        spec,
        _SPEC_REQUIRED_KEYS + _SPEC_OPTIONAL_KEYS,
        "spec",
        subctx,
        required=_SPEC_REQUIRED_KEYS,
        code="E02",
    )
    if spec["spec_version"] != "1.0":
        subctx.fail("E01", "SPEC_VERSION_OUT_OF_WHITELIST", node_id="spec_version", expected="1.0", actual=_brief(spec["spec_version"]))
    _require_str(spec["strategy_name"], "strategy_name", subctx, code="E01")
    strategy_type = spec["strategy_type"]
    if strategy_type != "timing":
        if strategy_type in {"stock_selection", "rotation", "allocation"}:
            subctx.fail("E03", "STRATEGY_TYPE_OUT_OF_WHITELIST", node_id="strategy_type", expected="timing", actual=_brief(strategy_type))
        subctx.fail("E99", "UNKNOWN_STRATEGY_TYPE", node_id="strategy_type", expected="timing", actual=_brief(strategy_type))
    if spec["asset_class"] != "stock":
        subctx.fail("E03", "ASSET_CLASS_OUT_OF_WHITELIST", node_id="asset_class", expected="stock", actual=_brief(spec["asset_class"]))
    platforms = _require_list(spec["target_platforms"], "target_platforms", subctx, code="E02")
    if len(platforms) != 2 or set(platforms) != {"quantstudio", "ptrade-default"} or not all(isinstance(item, str) for item in platforms):
        subctx.fail(
            "E02",
            "TARGET_PLATFORMS_DRIFT",
            node_id="target_platforms",
            expected=["quantstudio", "ptrade-default"],
            actual=platforms,
        )

    cv = _require_exact_keys(
        _require_mapping_obj(spec["contract_versions"], "contract_versions", subctx, code="E01"),
        _CONTRACT_VERSION_KEYS,
        "contract_versions",
        subctx,
        code="E01",
    )
    for key in _CONTRACT_VERSION_KEYS:
        _require_str(cv[key], f"contract_versions.{key}", subctx, code="E01")

    tm = _require_mapping_obj(spec["time_model"], "time_model", subctx, code="E05")
    tm_extra = sorted(set(tm.keys()) - set(_TIME_MODEL_REQUIRED_KEYS))
    tm_missing = sorted(set(_TIME_MODEL_REQUIRED_KEYS) - set(tm.keys()))
    if tm_missing:
        subctx.fail("E02", "MISSING_FIELD", node_id=f"time_model.{tm_missing[0]}", expected=f"required fields {list(_TIME_MODEL_REQUIRED_KEYS)}", actual=f"missing {tm_missing}")
    if tm_extra:
        if set(tm_extra) & {"entry_clock", "exit_clock", "exit_day_offset", "overlap_policy", "max_concurrent_positions", "new_buy_cash_policy"}:
            subctx.fail("E05", "SCHEDULED_INTRADAY_CLOCK_UNSUPPORTED", node_id=f"time_model.{tm_extra[0]}", expected="no scheduled intraday clock fields", actual=f"extra {tm_extra}")
        subctx.fail("E02", "EXTRA_FIELD", node_id=f"time_model.{tm_extra[0]}", expected="exact time_model whitelist", actual=f"extra {tm_extra}")
    for key in ("market_data_frequency", "factor_frequency", "signal_frequency", "portfolio_valuation_frequency"):
        if tm[key] != "1d":
            subctx.fail("E05", "FREQUENCY_NOT_DAILY", node_id=f"time_model.{key}", expected="1d", actual=_brief(tm[key]))
    if tm["decision_clock"] != "before_trading_start":
        subctx.fail("E05", "DECISION_CLOCK_NOT_PREOPEN", node_id="time_model.decision_clock", expected="before_trading_start", actual=_brief(tm["decision_clock"]))
    if tm["execution_clock"] != "market_open":
        subctx.fail("E05", "EXECUTION_CLOCK_NOT_DAY_OPEN", node_id="time_model.execution_clock", expected="market_open", actual=_brief(tm["execution_clock"]))
    if tm["holding_period_unit"] != "trading_day":
        subctx.fail("E05", "HOLDING_UNIT_NOT_TRADING_DAY", node_id="time_model.holding_period_unit", expected="trading_day", actual=_brief(tm["holding_period_unit"]))
    if tm["signal_data_cutoff"] != "T-1-close":
        subctx.fail("E05", "SIGNAL_CUTOFF_NOT_D_MINUS_1", node_id="time_model.signal_data_cutoff", expected="T-1-close", actual=_brief(tm["signal_data_cutoff"]))

    ep = _require_exact_keys(
        _require_mapping_obj(spec["engine_profile"], "engine_profile", subctx, code="E05"),
        _ENGINE_PROFILE_KEYS,
        "engine_profile",
        subctx,
        code="E03",
    )
    if ep["profile_id"] != "daily-bar-v1":
        subctx.fail("E03", "ENGINE_PROFILE_OUT_OF_WHITELIST", node_id="engine_profile.profile_id", expected="daily-bar-v1", actual=_brief(ep["profile_id"]))
    if ep["event_type"] != "bar":
        code = "E05" if ep["event_type"] == "tick" else "E03"
        subctx.fail(code, "ENGINE_EVENT_TYPE_OUT_OF_WHITELIST", node_id="engine_profile.event_type", expected="bar", actual=_brief(ep["event_type"]))
    if ep["bar_frequency"] != "1d":
        code = "E05"
        subctx.fail(code, "ENGINE_BAR_FREQUENCY_NOT_DAILY", node_id="engine_profile.bar_frequency", expected="1d", actual=_brief(ep["bar_frequency"]))
    if ep["market_depth"] != "L1":
        subctx.fail("E03", "MARKET_DEPTH_OUT_OF_WHITELIST", node_id="engine_profile.market_depth", expected="L1", actual=_brief(ep["market_depth"]))
    if ep["order_book_levels"] != 0 or not _is_int(ep["order_book_levels"]):
        subctx.fail("E03", "ORDER_BOOK_DEPTH_OUT_OF_WHITELIST", node_id="engine_profile.order_book_levels", expected=0, actual=_brief(ep["order_book_levels"]))
    if ep["schema_supported"] is not True:
        subctx.fail("E03", "SCHEMA_SUPPORTED_MUST_BE_TRUE", node_id="engine_profile.schema_supported", expected=True, actual=_brief(ep["schema_supported"]))
    if ep["execution_status"] != "READY":
        subctx.fail("E03", "EXECUTION_STATUS_NOT_READY", node_id="engine_profile.execution_status", expected="READY", actual=_brief(ep["execution_status"]))

    universe = _require_exact_keys(
        _require_mapping_obj(spec["universe"], "universe", subctx, code="E03"),
        ("kind", "parameters"),
        "universe",
        subctx,
        code="E03",
    )
    if universe["kind"] != "single_stock":
        subctx.fail("E03", "UNIVERSE_NOT_SINGLE_STOCK", node_id="universe.kind", expected="single_stock", actual=_brief(universe["kind"]))
    uparams = _require_exact_keys(
        _require_mapping_obj(universe["parameters"], "universe.parameters", subctx, code="E03"),
        ("code",),
        "universe.parameters",
        subctx,
        code="E03",
    )
    security_code = _is_ordinary_ashare_symbol(uparams["code"], "universe.parameters.code", subctx, code_for_error="E03")

    hf = _require_exact_keys(
        _require_mapping_obj(spec["hard_filters"], "hard_filters", subctx, code="E02"),
        STOCK_FILTER_NAMES,
        "hard_filters",
        subctx,
        code="E02",
    )
    for key in STOCK_FILTER_TRUE_NAMES:
        if hf[key] is not True:
            subctx.fail("E03", "STOCK_FILTER_MUST_BE_TRUE", node_id=f"hard_filters.{key}", expected=True, actual=_brief(hf[key]))
    listing_days = _require_int(hf["min_listing_trade_days"], "hard_filters.min_listing_trade_days", subctx, code="E03", minimum=0)
    if listing_days < MIN_LISTING_TRADE_DAYS:
        subctx.fail("E03", "MIN_LISTING_DAYS_TOO_LOW", node_id="hard_filters.min_listing_trade_days", expected=f">= {MIN_LISTING_TRADE_DAYS}", actual=str(listing_days))
    round_lot = _require_int(hf["round_lot"], "hard_filters.round_lot", subctx, code="E08", minimum=1)
    if round_lot != ROUND_LOT:
        subctx.fail("E08", "ROUND_LOT_NOT_100", node_id="hard_filters.round_lot", expected=ROUND_LOT, actual=str(round_lot))

    signals = _require_exact_keys(
        _require_mapping_obj(spec["signals"], "signals", subctx, code="E03"),
        ("steps",),
        "signals",
        subctx,
        code="E03",
    )
    steps = _require_list(signals["steps"], "signals.steps", subctx, code="E03")
    if len(steps) != 3:
        subctx.fail("E03", "SIGNAL_STEPS_NOT_DUAL_MA_CROSS", node_id="signals.steps", expected="exactly 3 steps: ma, ma, cross", actual=f"{len(steps)} steps")
    parsed_steps: list[tuple[str, str, dict[str, Any]]] = []
    for index, step in enumerate(steps):
        label = f"signals.steps[{index}]"
        step_obj = _require_exact_keys(
            _require_mapping_obj(step, label, subctx, code="E03"),
            ("id", "operation", "parameters"),
            label,
            subctx,
            code="E03",
        )
        step_id = _require_str(step_obj["id"], f"{label}.id", subctx, code="E03")
        if not _IDENTIFIER_RE.match(step_id):
            subctx.fail("E03", "INVALID_STEP_ID", node_id=f"{label}.id", expected="lowercase IR identifier", actual=step_id)
        operation = _require_str(step_obj["operation"], f"{label}.operation", subctx, code="E03")
        params = _require_mapping_obj(step_obj["parameters"], f"{label}.parameters", subctx, code="E03")
        parsed_steps.append((step_id, operation, params))
        if operation not in {"ma", "cross"}:
            subctx.fail("E03", "OPERATION_OUT_OF_WHITELIST", node_id=f"{label}.operation", expected="ma, ma, cross only", actual=operation)
        if index < 2:
            if operation != "ma":
                subctx.fail("E03", "OPERATION_OUT_OF_WHITELIST", node_id=f"{label}.operation", expected="ma", actual=operation)
            _require_exact_keys(
                params,
                ("field", "lookback"),
                f"{label}.parameters",
                subctx,
                code="E02",
            )
            if params["field"] != "close":
                subctx.fail("E03", "INDICATOR_FIELD_OUT_OF_WHITELIST", node_id=f"{label}.parameters.field", expected="close", actual=_brief(params["field"]))
            _require_int(params["lookback"], f"{label}.parameters.lookback", subctx, code="E03", minimum=1)
        else:
            if operation != "cross":
                subctx.fail("E03", "OPERATION_OUT_OF_WHITELIST", node_id=f"{label}.operation", expected="cross", actual=operation)
            _require_exact_keys(
                params,
                ("sources", "direction"),
                f"{label}.parameters",
                subctx,
                code="E02",
            )
            sources = _require_list(params["sources"], f"{label}.parameters.sources", subctx, code="E03")
            expected_sources = [parsed_steps[0][0], parsed_steps[1][0]]
            if len(sources) != 2 or sources != expected_sources:
                subctx.fail(
                    "E03",
                    "CROSS_SOURCES_NOT_STRICT_FAST_SLOW",
                    node_id=f"{label}.parameters.sources",
                    expected=expected_sources,
                    actual=sources,
                )
            if params["direction"] != "golden":
                subctx.fail("E03", "CROSS_DIRECTION_OUT_OF_WHITELIST", node_id=f"{label}.parameters.direction", expected="golden", actual=_brief(params["direction"]))
    fast_id, fast_op, fast_params = parsed_steps[0]
    slow_id, slow_op, slow_params = parsed_steps[1]
    cross_id = parsed_steps[2][0]
    if fast_id == slow_id or len({fast_id, slow_id, cross_id}) != 3:
        subctx.fail("E02", "DUPLICATE_NODE_ID", node_id="signals.steps.id", expected="unique step ids", actual=[fast_id, slow_id, cross_id])
    fast_window = int(fast_params["lookback"])
    slow_window = int(slow_params["lookback"])
    if not (1 <= fast_window < slow_window):
        subctx.fail("E03", "MA_WINDOWS_NOT_INTEGER_1_LE_F_LT_S", node_id="signals.steps.parameters.lookback", expected="integers 1 <= f < s", actual=f"f={fast_window}, s={slow_window}")

    portfolio = _require_exact_keys(
        _require_mapping_obj(spec["portfolio"], "portfolio", subctx, code="E03"),
        ("kind", "parameters"),
        "portfolio",
        subctx,
        code="E03",
    )
    if portfolio["kind"] != "single_position":
        subctx.fail("E03", "PORTFOLIO_NOT_SINGLE_POSITION", node_id="portfolio.kind", expected="single_position", actual=_brief(portfolio["kind"]))
    port_params = _require_exact_keys(
        _require_mapping_obj(portfolio["parameters"], "portfolio.parameters", subctx, code="E02"),
        _PORTFOLIO_PARAM_KEYS,
        "portfolio.parameters",
        subctx,
        code="E02",
    )
    if not _is_int(port_params["max_positions"]) or port_params["max_positions"] != 1:
        subctx.fail("E03", "MAX_POSITIONS_NOT_ONE", node_id="portfolio.parameters.max_positions", expected=1, actual=_brief(port_params["max_positions"]))
    if port_params["rebalance"] != "signal_triggered":
        subctx.fail("E03", "REBALANCE_NOT_SIGNAL_TRIGGERED", node_id="portfolio.parameters.rebalance", expected="signal_triggered", actual=_brief(port_params["rebalance"]))
    target_weight = _dec(port_params["target_weight"], "portfolio.parameters.target_weight", subctx, "E03")
    if target_weight != Decimal("1"):
        subctx.fail("E03", "TARGET_WEIGHT_NOT_ONE", node_id="portfolio.parameters.target_weight", expected=1, actual=str(target_weight))

    risk = _require_exact_keys(
        _require_mapping_obj(spec["risk"], "risk", subctx, code="E07"),
        ("kind", "parameters"),
        "risk",
        subctx,
        code="E07",
    )
    if risk["kind"] != "position_limits":
        subctx.fail("E07", "RISK_NOT_POSITION_LIMITS", node_id="risk.kind", expected="position_limits", actual=_brief(risk["kind"]))
    risk_params = _require_exact_keys(
        _require_mapping_obj(risk["parameters"], "risk.parameters", subctx, code="E07"),
        _RISK_PARAM_KEYS,
        "risk.parameters",
        subctx,
        code="E07",
    )
    max_single_weight = _dec(risk_params["max_single_weight"], "risk.parameters.max_single_weight", subctx, "E07")
    cash_buffer = _dec(risk_params["cash_buffer"], "risk.parameters.cash_buffer", subctx, "E07")
    if max_single_weight != Decimal("1") or cash_buffer != Decimal("0"):
        subctx.fail("E07", "RISK_PARAMETERS_OUT_OF_WHITELIST", node_id="risk.parameters", expected="max_single_weight=1, cash_buffer=0", actual=f"{max_single_weight}/{cash_buffer}")

    execution = _require_exact_keys(
        _require_mapping_obj(spec["execution"], "execution", subctx, code="E05"),
        _EXECUTION_KEYS,
        "execution",
        subctx,
        code="E05",
    )
    if execution["mode"] != "native":
        subctx.fail("E05", "EXECUTION_MODE_NOT_NATIVE", node_id="execution.mode", expected="native", actual=_brief(execution["mode"]))
    if execution["match_price_mode"] != "open":
        subctx.fail("E05", "MATCH_PRICE_NOT_DAY_OPEN", node_id="execution.match_price_mode", expected="open", actual=_brief(execution["match_price_mode"]))
    if execution["order_type"] != "market":
        subctx.fail("E08", "ORDER_TYPE_NOT_MARKET", node_id="execution.order_type", expected="market", actual=_brief(execution["order_type"]))
    if execution["allow_partial_fill"] is not False:
        subctx.fail("E08", "ALLOW_PARTIAL_FILL_NOT_FALSE", node_id="execution.allow_partial_fill", expected=False, actual=_brief(execution["allow_partial_fill"]))

    costs = _require_exact_keys(
        _require_mapping_obj(spec["costs"], "costs", subctx, code="E02"),
        _COST_KEYS,
        "costs",
        subctx,
        code="E02",
    )
    for key in _COST_KEYS:
        _nonnegative(costs[key], f"costs.{key}", subctx, "E02")

    data_req = _require_exact_keys(
        _require_mapping_obj(spec["data_requirements"], "data_requirements", subctx, code="E03"),
        ("datasets",),
        "data_requirements",
        subctx,
        code="E03",
    )
    datasets = _require_list(data_req["datasets"], "data_requirements.datasets", subctx, code="E03")
    if len(datasets) != 1:
        subctx.fail("E03", "MULTIPLE_DATASETS_NOT_SUPPORTED", node_id="data_requirements.datasets", expected="one stock_daily dataset", actual=f"{len(datasets)} datasets")
    ds = _require_exact_keys(
        _require_mapping_obj(datasets[0], "data_requirements.datasets[0]", subctx, code="E03"),
        _DATA_REQUIREMENT_KEYS,
        "data_requirements.datasets[0]",
        subctx,
        code="E03",
    )
    if ds["dataset"] != "stock_daily":
        subctx.fail("E03", "DATASET_OUT_OF_WHITELIST", node_id="data_requirements.datasets[0].dataset", expected="stock_daily", actual=_brief(ds["dataset"]))
    if ds["frequency"] != "1d":
        subctx.fail("E05", "DATASET_FREQUENCY_NOT_DAILY", node_id="data_requirements.datasets[0].frequency", expected="1d", actual=_brief(ds["frequency"]))
    fields = _require_list(ds["fields"], "data_requirements.datasets[0].fields", subctx, code="E03")
    if fields != ["close"]:
        subctx.fail("E03", "DATASET_FIELDS_NOT_CLOSE_ONLY", node_id="data_requirements.datasets[0].fields", expected=["close"], actual=fields)
    if ds["required"] is not True:
        subctx.fail("E03", "DATASET_REQUIRED_NOT_TRUE", node_id="data_requirements.datasets[0].required", expected=True, actual=_brief(ds["required"]))
    if ds["pit_required"] is not True:
        subctx.fail("E05", "DATASET_PIT_NOT_REQUIRED", node_id="data_requirements.datasets[0].pit_required", expected=True, actual=_brief(ds["pit_required"]))

    capabilities = _require_list(spec["capability_requirements"], "capability_requirements", subctx, code="E03")
    if not capabilities:
        subctx.fail("E03", "CAPABILITY_REQUIREMENTS_EMPTY", node_id="capability_requirements", expected="non-empty capability list", actual="[]")
    for index, cap in enumerate(capabilities):
        if not isinstance(cap, str) or cap not in _ALLOWED_CAPABILITIES:
            subctx.fail("E03", "CAPABILITY_OUT_OF_WHITELIST", node_id=f"capability_requirements[{index}]", expected=sorted(_ALLOWED_CAPABILITIES), actual=_brief(cap))
    if len(set(capabilities)) != len(capabilities):
        subctx.fail("E02", "DUPLICATE_CAPABILITY", node_id="capability_requirements", expected="unique items", actual=capabilities)

    approximations = _require_list(spec["approximations"], "approximations", subctx, code="E05")
    if approximations:
        subctx.fail("E05", "APPROXIMATION_CLOCK_UNSUPPORTED", node_id="approximations", expected="[]", actual=f"{len(approximations)} approximation(s)")

    confirmations = _require_list(spec["user_confirmations"], "user_confirmations", subctx, code="E02")
    for index, item in enumerate(confirmations):
        c_obj = _require_mapping_obj(item, f"user_confirmations[{index}]", subctx, code="E02")
        _require_exact_keys(
            c_obj,
            _CONFIRMATION_KEYS,
            f"user_confirmations[{index}]",
            subctx,
            required=("confirmation_id", "status"),
            code="E02",
        )
        _require_str(c_obj["confirmation_id"], f"user_confirmations[{index}].confirmation_id", subctx, code="E02")
        if c_obj["status"] not in {"PENDING", "CONFIRMED", "REJECTED"}:
            subctx.fail("E02", "CONFIRMATION_STATUS_INVALID", node_id=f"user_confirmations[{index}].status", expected="PENDING/CONFIRMED/REJECTED", actual=_brief(c_obj["status"]))
        if c_obj.get("confirmed_at") is not None:
            _require_str(c_obj["confirmed_at"], f"user_confirmations[{index}].confirmed_at", subctx, code="E02")
        if "note" in c_obj:
            _require_str(c_obj["note"], f"user_confirmations[{index}].note", subctx, code="E02", nonempty=False)

    vp = _require_exact_keys(
        _require_mapping_obj(spec["validation_policy"], "validation_policy", subctx, code="E02"),
        _VALIDATION_POLICY_KEYS,
        "validation_policy",
        subctx,
        code="E02",
    )
    if vp["no_lookahead"] != "BLOCK" or vp["hard_filters"] != "BLOCK":
        subctx.fail("E05", "VALIDATION_POLICY_NOT_BLOCK", node_id="validation_policy", expected="no_lookahead=BLOCK and hard_filters=BLOCK", actual=f"{vp['no_lookahead']}/{vp['hard_filters']}")
    _require_bool(vp["strict_public_api"], "validation_policy.strict_public_api", subctx, code="E02")
    if vp["smoke_backtest"] not in {"WHEN_READY", "REQUIRED", "DISABLED"}:
        subctx.fail("E02", "SMOKE_POLICY_INVALID", node_id="validation_policy.smoke_backtest", expected="WHEN_READY/REQUIRED/DISABLED", actual=_brief(vp["smoke_backtest"]))

    output = _require_exact_keys(
        _require_mapping_obj(spec["output"], "output", subctx, code="E02"),
        _OUTPUT_KEYS,
        "output",
        subctx,
        code="E02",
    )
    _require_str(output["root"], "output.root", subctx, code="E02")
    _require_bool(output["overwrite"], "output.overwrite", subctx, code="E02")
    if "benchmark" in spec:
        _require_str(spec["benchmark"], "benchmark", subctx, code="E02")
    if "initial_capital" in spec:
        _positive(spec["initial_capital"], "initial_capital", subctx, "E02")

    return StrategyBlueprint(
        strategy_id=strategy_id,
        strategy_name=str(spec["strategy_name"]),
        security_code=security_code,
        fast_id=fast_id,
        slow_id=slow_id,
        cross_id=cross_id,
        fast_window=fast_window,
        slow_window=slow_window,
        lookback=slow_window * 2,
        round_lot=ROUND_LOT,
        min_listing_days=listing_days,
        spec_filters=dict(hf),
        contract_versions=dict(cv),
        engine_profile=dict(ep),
        time_model=dict(tm),
        metadata={
            "benchmark": spec.get("benchmark"),
            "initial_capital": spec.get("initial_capital"),
        },
    )


def _ir_against_rebuilt(
    ir: Mapping[str, Any],
    spec: Mapping[str, Any],
    rebuilt: Mapping[str, Any],
    canonical_spec_hash: str,
    ctx: _Ctx,
) -> None:
    _require_mapping_obj(ir, "ir", ctx, code="E02")
    _require_exact_keys(ir, _IR_TOP_KEYS, "ir", ctx, code="E02")
    if not isinstance(ir["strategy_ir_version"], str) or ir["strategy_ir_version"] != "1.0":
        ctx.fail(
            "E01",
            "STRATEGY_IR_VERSION_NOT_STRING_1_0",
            node_id="strategy_ir_version",
            expected="\"1.0\"",
            actual=_brief(ir["strategy_ir_version"]),
        )
    if ir["strategy_id"] != spec["strategy_id"]:
        ctx.fail(
            "E01",
            "SPEC_IR_STRATEGY_ID_MISMATCH",
            node_id="strategy_id",
            expected=spec["strategy_id"],
            actual=_brief(ir["strategy_id"]),
        )
    if not _typed_equal(ir["source_spec_sha256"], canonical_spec_hash):
        ctx.fail(
            "E01",
            "SOURCE_SPEC_SHA256_MISMATCH",
            node_id="source_spec_sha256",
            expected=canonical_spec_hash,
            actual=_brief(ir["source_spec_sha256"]),
        )
    for field_name in ("contract_versions", "engine_profile", "time_model", "metadata"):
        if not _typed_equal(ir.get(field_name), rebuilt[field_name]):
            ctx.fail(
                "E01",
                "SPEC_IR_TOP_LEVEL_DRIFT",
                node_id=field_name,
                expected=_brief(rebuilt[field_name]),
                actual=_brief(ir.get(field_name)),
            )
    nodes = ir.get("nodes")
    expected_nodes = rebuilt["nodes"]
    if not isinstance(nodes, list):
        ctx.fail("E02", "IR_NODES_NOT_ARRAY", node_id="nodes", expected="11-node array", actual=_brief(nodes))
    if len(nodes) != len(expected_nodes) or len(nodes) != 11:
        ctx.fail(
            "E02",
            "IR_NODE_COUNT_NOT_11",
            node_id="nodes",
            expected="exactly 11 nodes in frozen pipeline order",
            actual=f"{len(nodes)} nodes",
        )
    seen_node_ids: set[str] = set()
    seen_outputs: set[str] = set()
    prior_outputs: set[str] = set()
    for index, (node, expected) in enumerate(zip(nodes, expected_nodes)):
        label = f"nodes[{index}]"
        node_obj = _require_mapping_obj(node, label, ctx, code="E02")
        _require_exact_keys(node_obj, _NODE_KEYS, label, ctx, code="E02")
        node_id = _require_str(node_obj["node_id"], f"{label}.node_id", ctx, code="E02")
        if node_id in seen_node_ids:
            ctx.fail("E02", "DUPLICATE_NODE_ID", node_id=node_id, expected="unique node_id", actual=node_id)
        seen_node_ids.add(node_id)
        output = _require_str(node_obj["output"], f"{label}.output", ctx, code="E02")
        if output in seen_outputs:
            ctx.fail("E02", "DUPLICATE_OUTPUT", node_id=node_id, expected="unique output", actual=output)
        seen_outputs.add(output)
        inputs = node_obj["input"]
        if not isinstance(inputs, list) or any(not isinstance(item, str) for item in inputs):
            ctx.fail("E02", "INVALID_INPUT_LIST", node_id=node_id, expected="list of upstream output names", actual=_brief(inputs))
        for ref in inputs:
            if ref not in prior_outputs:
                ctx.fail(
                    "E02",
                    "INPUT_NOT_PRIOR_OUTPUT",
                    node_id=node_id,
                    expected="input references only earlier node outputs",
                    actual=ref,
                )
        prior_outputs.add(output)
        for field_name in _NODE_KEYS:
            if field_name in {"node_id", "output", "input"}:
                continue
            if not _typed_equal(node_obj[field_name], expected[field_name]):
                ctx.fail(
                    "E02",
                    "IR_NODE_FIELD_DRIFT",
                    node_id=node_id,
                    expected=_brief(expected[field_name]),
                    actual=_brief(node_obj[field_name]),
                )
        mapping = node_obj["platform_mapping"]
        if (
            not isinstance(mapping, dict)
            or set(mapping.keys()) != set(_PLATFORM_KEYS)
            or any(not isinstance(mapping[key], str) for key in _PLATFORM_KEYS)
        ):
            ctx.fail(
                "E02",
                "PLATFORM_MAPPING_DRIFT",
                node_id=node_id,
                expected=sorted(_PLATFORM_KEYS),
                actual=_brief(mapping),
            )
        if not _typed_equal(node_obj["node_id"], expected["node_id"]):
            ctx.fail(
                "E02",
                "NODE_ORDER_OR_ID_DRIFT",
                node_id=node_id,
                expected=expected["node_id"],
                actual=node_id,
            )
        if not _typed_equal(node_obj["output"], expected["output"]):
            ctx.fail(
                "E02",
                "OUTPUT_NAME_DRIFT",
                node_id=node_id,
                expected=expected["output"],
                actual=output,
            )
        if not _typed_equal(inputs, expected["input"]):
            ctx.fail(
                "E02",
                "INPUT_REFERENCE_DRIFT",
                node_id=node_id,
                expected=_brief(expected["input"]),
                actual=_brief(inputs),
            )


_PY_BANNED_CALLS = frozenset(
    {
        "__import__",
        "eval",
        "exec",
        "compile",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "open",
        "input",
        "breakpoint",
        "type",
        "object",
        "super",
        "classmethod",
        "staticmethod",
        "property",
        "memoryview",
        "print",
    }
)
_PY_BANNED_ROOTS = frozenset(
    {
        "os",
        "sys",
        "importlib",
        "subprocess",
        "socket",
        "requests",
        "urllib",
        "http",
        "random",
        "time",
        "datetime",
        "pathlib",
        "io",
        "shutil",
        "pickle",
        "marshal",
        "builtins",
        "threading",
        "multiprocessing",
        "asyncio",
        "sched",
    }
)
_PY_ALLOWED_BASE_CALLS = frozenset(
    {
        "get_history",
        "get_position",
        "order_value",
        "order_target",
        "_get_ma",
        "len",
        "round",
        "float",
        "int",
        "min",
        "max",
        "abs",
        "log.info",
    }
)
_PY_ALLOWED_NP_METHODS = frozenset({"asarray", "all", "isfinite", "isnan", "mean"})
_PY_TOP_FUNCTIONS = frozenset({"initialize", "before_trading_start", "handle_data", "_get_ma"})
_PY_ALLOWED_BANNED_NODES = (
    ast.Lambda,
    ast.ClassDef,
    ast.AsyncFunctionDef,
    ast.AsyncFor,
    ast.AsyncWith,
    ast.Await,
    ast.Yield,
    ast.YieldFrom,
    ast.Global,
    ast.Nonlocal,
    ast.While,
    ast.For,
    ast.Try,
    ast.With,
    ast.Raise,
    ast.Delete,
    getattr(ast, "Match", ast.Pass),
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
    ast.GeneratorExp,
)
_PY_MINUTE_OR_TICK = {
    "tick",
    "1m",
    "5m",
    "15m",
    "30m",
    "60m",
    "minute",
}


def _dotted(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        if base is not None:
            return f"{base}.{node.attr}"
    return None


def _is_attr_security(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "security"
        and isinstance(node.value, ast.Name)
        and node.value.id == "g"
    )


def _keyword_map(call: ast.Call) -> dict[str, ast.AST]:
    result: dict[str, ast.AST] = {}
    for kw in call.keywords:
        if kw.arg is None:
            return {}
        result[kw.arg] = kw.value
    return result


def _literal(node: ast.AST, expected_type: type | tuple[type, ...]) -> bool:
    if not isinstance(node, ast.Constant):
        return False
    return isinstance(node.value, expected_type) and not (
        isinstance(node.value, bool) and expected_type is int
    )


def validate_python_source(
    python_source: str | bytes,
    blueprint: StrategyBlueprint,
    *,
    source_hash: Optional[str] = None,
    strategy_id: Optional[str] = None,
    ctx: Optional[_Ctx] = None,
) -> str:
    """Static AST whitelist. Never compiles/executes untrusted Python."""
    if isinstance(python_source, bytes):
        try:
            source = python_source.decode("utf-8")
        except UnicodeDecodeError as exc:
            base = ctx.derive(source_hash=sha256_bytes(python_source)) if ctx else _Ctx(
                strategy_id=strategy_id or blueprint.strategy_id,
                source_hash=sha256_bytes(python_source),
            )
            base.fail("E01", "INVALID_UTF8", node_id="python/strategy.py", expected="UTF-8 Python source", actual=str(exc))
    elif isinstance(python_source, str):
        source = python_source
    else:
        base = ctx or _Ctx(strategy_id=strategy_id or blueprint.strategy_id)
        base.fail("E01", "PYTHON_SOURCE_NOT_TEXT", node_id="python/strategy.py", expected="Python source text or bytes", actual=type(python_source).__name__)
    digest = sha256_text(source)
    base = ctx.derive(strategy_id=strategy_id or blueprint.strategy_id, source_hash=source_hash or digest) if ctx else _Ctx(
        strategy_id=strategy_id or blueprint.strategy_id,
        node_id="python/strategy.py",
        source_hash=source_hash or digest,
    )
    if not source.strip():
        base.fail("E01", "EMPTY_PYTHON_SOURCE", node_id="python/strategy.py", expected="non-empty approved Python source", actual="empty source")
    try:
        tree = ast.parse(source, filename="python/strategy.py", mode="exec")
    except SyntaxError as exc:
        base.fail("E01", "INVALID_PYTHON_SYNTAX", node_id="python/strategy.py", expected="valid Python syntax", actual=str(exc))
    except (TypeError, ValueError) as exc:
        base.fail("E01", "INVALID_PYTHON_SOURCE", node_id="python/strategy.py", expected="valid Python source", actual=_brief(str(exc)))

    # 1) Old/current-bar get_history(include=True) is always E05 CLOCK first.
    get_history_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _dotted(node.func) == "get_history"
    ]
    for call in get_history_calls:
        keyword_nodes = _keyword_map(call)
        if not keyword_nodes:
            base.fail("E05", "GET_HISTORY_NONLITERAL_KEYWORDS", node_id="python/handle_data/get_history", expected="literal include=False, fq='pre', field=['close'], security_list=g.security, is_dict=True", actual="nonliteral keyword arguments")
        include_node = keyword_nodes.get("include")
        if include_node is None:
            base.fail("E05", "GET_HISTORY_INCLUDE_MISSING", node_id="python/handle_data/get_history.include", expected="include=False", actual="missing")
        if isinstance(include_node, ast.Constant) and include_node.value is True:
            base.fail("E05", "LEGACY_INCLUDE_TRUE_REJECTED", node_id="python/handle_data/get_history.include", expected="include=False (D-1 only)", actual="include=True")
        if not (isinstance(include_node, ast.Constant) and include_node.value is False):
            base.fail("E05", "GET_HISTORY_INCLUDE_NOT_FALSE", node_id="python/handle_data/get_history.include", expected="literal include=False", actual=ast.dump(include_node))

    # 2) Imports / reflection / unsafe nodes / arbitrary callbacks.
    numpy_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, _PY_ALLOWED_BANNED_NODES):
            base.fail("E04", "UNPROVEN_PYTHON_CONSTRUCT", node_id=type(node).__name__, expected="straight-line dual-MA Python only", actual=type(node).__name__)
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root != "numpy":
                    base.fail("E04", "PYTHON_IMPORT_FORBIDDEN", node_id=f"import {alias.name}", expected="numpy only", actual=alias.name)
                numpy_aliases.add(alias.asname or root)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            root = module.split(".", 1)[0]
            if root != "numpy" or any(alias.name == "*" for alias in node.names):
                base.fail("E04", "PYTHON_IMPORT_FORBIDDEN", node_id=f"from {module} import ...", expected="numpy only", actual=module)
            base.fail("E04", "PYTHON_FROM_IMPORT_FORBIDDEN", node_id=f"from {module} import ...", expected="import numpy as np", actual=module)
        elif isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                base.fail("E04", "PYTHON_DECORATOR_FORBIDDEN", node_id=node.name, expected="no decorators/callbacks", actual=ast.unparse(node.decorator_list[0]))
        elif isinstance(node, ast.Call):
            fname = _dotted(node.func)
            if fname in _PY_BANNED_CALLS or (fname and fname.split(".", 1)[0] in _PY_BANNED_ROOTS):
                base.fail("E04", "PYTHON_REFLECTION_OR_SIDE_EFFECT", node_id=fname or "call", expected="no dynamic import/reflection/network/file/timer calls", actual=fname or "call")
            if fname == "get_history_batch":
                base.fail("E03", "MULTI_DATASET_PYTHON_CALL", node_id="get_history_batch", expected="single stock_daily get_history only", actual="get_history_batch")
            allowed_np = {f"{alias}.{method}" for alias in numpy_aliases for method in _PY_ALLOWED_NP_METHODS}
            allowed = fname in _PY_ALLOWED_BASE_CALLS or fname in allowed_np
            if isinstance(node.func, ast.Attribute) and node.func.attr == "mean":
                allowed = True
            if fname is None and not allowed:
                base.fail("E04", "PYTHON_ARBITRARY_CALLABLE", node_id="call", expected="named whitelisted API only", actual=ast.dump(node.func))
            if fname is not None and fname.startswith("order") and fname not in {"order_value", "order_target"}:
                base.fail("E08", "ORDER_API_OUT_OF_WHITELIST", node_id=fname, expected="order_value or order_target only", actual=fname)
            if fname in {"get_price", "get_snapshot", "get_fundamentals", "get_fundamentals_batch"}:
                base.fail("E05", "D_DAY_OR_OTHER_DATA_CALL", node_id=fname, expected="D-1 get_history only", actual=fname)
            if not allowed:
                base.fail("E99", "UNKNOWN_PYTHON_CALLABLE", node_id=fname, expected="frozen Python whitelist", actual=fname)

    # 3) Module-level shape: only lifecycle defs + immutable constants.
    function_defs: dict[str, ast.FunctionDef] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(stmt, ast.FunctionDef):
            if stmt.name not in _PY_TOP_FUNCTIONS:
                base.fail("E99", "TOP_LEVEL_FUNCTION_OUT_OF_WHITELIST", node_id=stmt.name, expected=sorted(_PY_TOP_FUNCTIONS), actual=stmt.name)
            if stmt.name in function_defs:
                base.fail("E02", "DUPLICATE_FUNCTION", node_id=stmt.name, expected="unique function", actual=stmt.name)
            function_defs[stmt.name] = stmt
            continue
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id.isupper():
                if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, (str, int, float, bool, type(None))) and not isinstance(stmt.value.value, bool):
                    continue
            base.fail("E04", "PYTHON_MODULE_MUTABLE_STATE", node_id="module_assign", expected="no mutable module/closure state", actual=ast.unparse(stmt))
        base.fail("E99", "TOP_LEVEL_STATEMENT_OUT_OF_WHITELIST", node_id=type(stmt).__name__, expected="imports, constants and lifecycle functions only", actual=type(stmt).__name__)
    if "initialize" not in function_defs:
        base.fail("E01", "PYTHON_INITIALIZE_MISSING", node_id="initialize", expected="initialize function setting g.security", actual="missing")
    if "handle_data" not in function_defs:
        base.fail("E01", "PYTHON_HANDLE_DATA_MISSING", node_id="handle_data", expected="handle_data decision function", actual="missing")
    top_level_defs = set(function_defs.values())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node not in top_level_defs:
            base.fail(
                "E04",
                "PYTHON_NESTED_OR_CALLBACK_FUNCTION",
                node_id=node.name,
                expected="no nested functions/closures/callbacks",
                actual=node.name,
            )

    # 4) initialize sets the exact Spec symbol.
    security_assignments: list[ast.AST] = []
    for node in ast.walk(function_defs["initialize"]):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if _is_attr_security(target):
                    security_assignments.append(node.value)
    if len(security_assignments) != 1:
        base.fail("E01", "INITIALIZE_SECURITY_ASSIGNMENT_MISSING", node_id="initialize.g.security", expected="one g.security assignment", actual=f"{len(security_assignments)} assignments")
    sec_value = security_assignments[0]
    if not (isinstance(sec_value, ast.Constant) and isinstance(sec_value.value, str) and sec_value.value == blueprint.security_code):
        base.fail("E01", "INITIALIZE_SECURITY_CODE_MISMATCH", node_id="initialize.g.security", expected=blueprint.security_code, actual=_brief(ast.unparse(sec_value)))

    handle = function_defs["handle_data"]
    handle_nodes = list(ast.walk(handle))

    # 5) get_history contract (D-1 only, exact 2s window, pre-adjusted close).
    if len(get_history_calls) != 1:
        base.fail("E05", "GET_HISTORY_CALL_COUNT_NOT_ONE", node_id="python/strategy.py", expected="exactly one get_history call", actual=f"{len(get_history_calls)} calls")
    gh = get_history_calls[0]
    if gh not in handle_nodes:
        base.fail("E05", "GET_HISTORY_OUTSIDE_HANDLE_DATA", node_id="get_history", expected="get_history inside handle_data", actual="outside handle_data")
    kwargs = _keyword_map(gh)
    expected_kwargs = {"field", "security_list", "fq", "include", "is_dict"}
    missing_kwargs = sorted(expected_kwargs - set(kwargs))
    extra_kwargs = sorted(set(kwargs) - expected_kwargs)
    if missing_kwargs:
        code = "E05" if "include" in missing_kwargs or "fq" in missing_kwargs else "E02"
        base.fail(code, "GET_HISTORY_KEYWORD_MISSING", node_id=f"get_history.{missing_kwargs[0]}", expected=sorted(expected_kwargs), actual=f"missing {missing_kwargs}")
    if extra_kwargs:
        base.fail("E02", "GET_HISTORY_EXTRA_KEYWORD", node_id=f"get_history.{extra_kwargs[0]}", expected=sorted(expected_kwargs), actual=f"extra {extra_kwargs}")
    if len(gh.args) != 2:
        base.fail("E05", "GET_HISTORY_POSITIONAL_ARGS", node_id="get_history.args", expected="(lookback_count, '1d')", actual=f"{len(gh.args)} positional args")
    count_arg, freq_arg = gh.args
    if not (isinstance(count_arg, ast.Constant) and isinstance(count_arg.value, int) and not isinstance(count_arg.value, bool)):
        base.fail("E05", "GET_HISTORY_DYNAMIC_WINDOW", node_id="get_history.count", expected=str(blueprint.lookback), actual=_brief(ast.unparse(count_arg)))
    if count_arg.value > blueprint.lookback:
        base.fail("E05", "GET_HISTORY_CURRENT_BAR_OR_WINDOW_TOO_LONG", node_id="get_history.count", expected=str(blueprint.lookback), actual=str(count_arg.value))
    if count_arg.value < blueprint.lookback:
        base.fail("E06", "GET_HISTORY_WINDOW_TOO_SHORT", node_id="get_history.count", expected=str(blueprint.lookback), actual=str(count_arg.value))
    if not (isinstance(freq_arg, ast.Constant) and isinstance(freq_arg.value, str)):
        base.fail("E05", "GET_HISTORY_DYNAMIC_FREQUENCY", node_id="get_history.frequency", expected="'1d'", actual=_brief(ast.unparse(freq_arg)))
    if freq_arg.value != "1d":
        code = "E05" if freq_arg.value in _PY_MINUTE_OR_TICK else "E03"
        base.fail(code, "GET_HISTORY_FREQUENCY_NOT_DAILY", node_id="get_history.frequency", expected="'1d'", actual=freq_arg.value)
    field_node = kwargs["field"]
    field_values: Optional[list[Any]] = None
    if isinstance(field_node, (ast.List, ast.Tuple)):
        if all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in field_node.elts):
            field_values = [item.value for item in field_node.elts]
    elif isinstance(field_node, ast.Constant) and isinstance(field_node.value, (list, tuple)):
        field_values = list(field_node.value)
    if field_values != ["close"]:
        base.fail("E03", "GET_HISTORY_FIELD_NOT_CLOSE", node_id="get_history.field", expected=["close"], actual=_brief(ast.unparse(field_node)))
    if not _is_attr_security(kwargs["security_list"]):
        base.fail("E06", "GET_HISTORY_SECURITY_LIST_NOT_G_SECURITY", node_id="get_history.security_list", expected="g.security", actual=_brief(ast.unparse(kwargs["security_list"])))
    fq_node = kwargs["fq"]
    if not (isinstance(fq_node, ast.Constant) and fq_node.value == "pre"):
        base.fail("E06", "GET_HISTORY_ADJUSTMENT_NOT_PRE", node_id="get_history.fq", expected="'pre'", actual=_brief(ast.unparse(fq_node)))
    if not (isinstance(kwargs["include"], ast.Constant) and kwargs["include"].value is False):
        base.fail("E05", "GET_HISTORY_INCLUDE_NOT_FALSE", node_id="get_history.include", expected="False", actual=_brief(ast.unparse(kwargs["include"])))
    if not (isinstance(kwargs["is_dict"], ast.Constant) and kwargs["is_dict"].value is True):
        base.fail("E03", "GET_HISTORY_IS_DICT_NOT_TRUE", node_id="get_history.is_dict", expected=True, actual=_brief(ast.unparse(kwargs["is_dict"])))

    # 6) Position state and order API contract.
    get_position_calls = [n for n in handle_nodes if isinstance(n, ast.Call) and _dotted(n.func) == "get_position"]
    if len(get_position_calls) != 1 or len(get_position_calls[0].args) != 1 or not _is_attr_security(get_position_calls[0].args[0]) or get_position_calls[0].keywords:
        base.fail("E07", "ACCOUNT_POSITION_ACCESS_NOT_PROVEN", node_id="get_position", expected="get_position(g.security) exactly once", actual=f"{len(get_position_calls)} call(s)")
    order_value_calls = [n for n in handle_nodes if isinstance(n, ast.Call) and _dotted(n.func) == "order_value"]
    order_target_calls = [n for n in handle_nodes if isinstance(n, ast.Call) and _dotted(n.func) == "order_target"]
    if len(order_value_calls) != 1 or len(order_target_calls) != 1:
        base.fail("E08", "ORDER_API_CALL_COUNT", node_id="order_api", expected="one order_value and one order_target", actual=f"{len(order_value_calls)}/{len(order_target_calls)}")
    ov = order_value_calls[0]
    if ov.keywords or len(ov.args) != 2 or not _is_attr_security(ov.args[0]) or not (isinstance(ov.args[1], ast.Name) and ov.args[1].id == "cash"):
        base.fail("E08", "ORDER_VALUE_NOT_CASH_ALL_IN", node_id="order_value", expected="order_value(g.security, cash)", actual=_brief(ast.unparse(ov)))
    ot = order_target_calls[0]
    if (
        ot.keywords
        or len(ot.args) != 2
        or not _is_attr_security(ot.args[0])
        or not (isinstance(ot.args[1], ast.Constant) and ot.args[1].value == 0 and not isinstance(ot.args[1].value, bool))
    ):
        base.fail("E08", "ORDER_TARGET_NOT_ZERO", node_id="order_target", expected="order_target(g.security, 0)", actual=_brief(ast.unparse(ot)))
    if ov not in handle_nodes or ot not in handle_nodes:
        base.fail("E08", "ORDER_API_OUTSIDE_HANDLE_DATA", node_id="order_api", expected="orders inside handle_data", actual="outside")

    # 7) MA helper and exact rounded mean (no short/decimal approximation).
    ma_calls = [n for n in handle_nodes if isinstance(n, ast.Call) and _dotted(n.func) == "_get_ma"]
    if len(ma_calls) != 2:
        base.fail("E03", "MA_HELPER_CALL_COUNT", node_id="_get_ma", expected="two _get_ma calls for f and s", actual=f"{len(ma_calls)} calls")
    ma_windows: list[int] = []
    for call in ma_calls:
        if len(call.args) != 2 or call.keywords or not (isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, int) and not isinstance(call.args[1].value, bool)):
            base.fail("E05", "MA_HELPER_WINDOW_NOT_LITERAL", node_id="_get_ma", expected="literal integer windows f and s", actual=_brief(ast.unparse(call)))
        ma_windows.append(call.args[1].value)
    if sorted(ma_windows) != [blueprint.fast_window, blueprint.slow_window]:
        base.fail(
            "E03",
            "MA_HELPER_WINDOWS_NOT_F_S",
            node_id="_get_ma.window",
            expected=[blueprint.fast_window, blueprint.slow_window],
            actual=ma_windows,
        )
    ma_helper = function_defs.get("_get_ma")
    if ma_helper is None:
        base.fail("E99", "MA_HELPER_MISSING", node_id="_get_ma", expected="helper using mean + round(...,2)", actual="missing")
    helper_calls = [n for n in ast.walk(ma_helper) if isinstance(n, ast.Call)]
    mean_calls = [c for c in helper_calls if isinstance(c.func, ast.Attribute) and c.func.attr == "mean"]
    round_calls = [c for c in helper_calls if _dotted(c.func) == "round"]
    np_mean_calls = [
        c
        for c in helper_calls
        if _dotted(c.func) in {f"{alias}.mean" for alias in numpy_aliases}
    ]
    if len(mean_calls) + len(np_mean_calls) != 1 or len(round_calls) != 1:
        base.fail("E99", "MA_HELPER_NOT_MEAN_ROUND2", node_id="_get_ma", expected="exactly one mean and one round call", actual=f"mean={len(mean_calls)+len(np_mean_calls)}, round={len(round_calls)}")
    round_call = round_calls[0]
    if len(round_call.args) != 2 or round_call.keywords or not (isinstance(round_call.args[1], ast.Constant) and round_call.args[1].value == 2 and not isinstance(round_call.args[1].value, bool)):
        base.fail("E05", "MA_HELPER_ROUND_NOT_TWO_DECIMALS", node_id="_get_ma.round", expected="round(x, 2)", actual=_brief(ast.unparse(round_call)))
    if not isinstance(round_call.args[0], ast.Call):
        base.fail("E99", "MA_HELPER_ROUNDS_NON_MEAN", node_id="_get_ma.round", expected="round(mean(...), 2)", actual=_brief(ast.unparse(round_call.args[0])))

    return source


def validate_source_bundle(
    spec_raw: bytes | str,
    ir_raw: bytes | str,
    python_source: str | bytes,
    *,
    config_path: str | Path | None = None,
    expected_locks: Optional[Mapping[str, Any]] = None,
    expected_python_sha256: Optional[str] = None,
    ctx: Optional[_Ctx] = None,
) -> ValidatedSource:
    """Validate raw Spec + IR + approved Python source; fail closed on first error."""
    base = ctx or _Ctx()
    raw_spec = _ensure_raw_bytes(spec_raw, base.source_hash)
    raw_ir = _ensure_raw_bytes(ir_raw, base.source_hash)
    if not raw_spec or not raw_ir:
        base.fail(
            "E01",
            "BARE_PYTHON_OR_MISSING_SOURCE",
            node_id="source",
            expected="both frozen Spec JSON and Strategy IR JSON plus Python source",
            actual=f"spec_bytes={len(raw_spec)}, ir_bytes={len(raw_ir)}",
        )
    spec = parse_json_bytes(
        raw_spec,
        code="E01",
        field_label="source/spec.json",
        ctx=base,
        decimal_floats=False,
    )
    spec_ctx = base.derive(source_hash=sha256_bytes(raw_spec))
    if not isinstance(spec, dict):
        spec_ctx.fail("E01", "SPEC_NOT_OBJECT", node_id="source/spec.json", expected="JSON object", actual=type(spec).__name__)
    strategy_id = spec.get("strategy_id") if isinstance(spec.get("strategy_id"), str) else ""
    spec_ctx = spec_ctx.derive(strategy_id=strategy_id)
    protected_config = Path(config_path) if config_path is not None else DEFAULT_PROTECTED_CONFIG
    if not protected_config.is_absolute():
        protected_config = protected_config.resolve()
    protected_ids = load_protected_ids(protected_config, ctx=spec_ctx)
    try:
        protected_config_hash = sha256_bytes(protected_config.read_bytes())
    except OSError as exc:
        spec_ctx.fail("E01", "PROTECTED_CONFIG_UNREADABLE", node_id="protected_config", expected="readable regular file", actual=str(exc))
    if strategy_id:
        _assert_not_protected(strategy_id, protected_ids, spec_ctx)

    _validate_spec_schema(spec, spec_ctx)
    blueprint = _spec_whitelist(spec, spec_ctx)
    canonical_spec_hash = canonical_spec_sha256(spec)

    ir = parse_json_bytes(
        raw_ir,
        code="E01",
        field_label="source/ir.json",
        ctx=spec_ctx,
        decimal_floats=False,
    )
    ir_ctx = spec_ctx.derive(source_hash=sha256_bytes(raw_ir))
    if not isinstance(ir, dict):
        ir_ctx.fail("E02", "IR_NOT_OBJECT", node_id="source/ir.json", expected="JSON object", actual=type(ir).__name__)
    canonical_ir_hash = canonical_json_sha256(ir)
    raw_spec_hash = sha256_bytes(raw_spec)
    raw_ir_hash = sha256_bytes(raw_ir)
    raw_python = python_source.encode("utf-8") if isinstance(python_source, str) else python_source
    if not isinstance(raw_python, (bytes, bytearray)):
        ir_ctx.fail("E01", "PYTHON_SOURCE_NOT_TEXT", node_id="python/strategy.py", expected="Python source text/bytes", actual=type(python_source).__name__)
    raw_python = bytes(raw_python)
    python_hash = sha256_bytes(raw_python)
    compares = {
        "raw_spec_sha256": raw_spec_hash,
        "canonical_spec_sha256": canonical_spec_hash,
        "raw_ir_sha256": raw_ir_hash,
        "canonical_ir_sha256": canonical_ir_hash,
        "python_sha256": python_hash,
    }
    if expected_python_sha256 is not None and expected_python_sha256 != python_hash:
        ir_ctx.fail(
            "E01",
            "HAND_EDITED_OR_SOURCE_DRIFT",
            node_id="python/strategy.py",
            expected=expected_python_sha256,
            actual=python_hash,
        )
    if expected_locks is not None:
        if not isinstance(expected_locks, Mapping):
            ir_ctx.fail("E01", "EXPECTED_LOCKS_NOT_OBJECT", node_id="expected_locks", expected="mapping", actual=type(expected_locks).__name__)
        for key, actual_value in compares.items():
            if key in expected_locks and expected_locks[key] != actual_value:
                ir_ctx.fail(
                    "E01",
                    "SOURCE_LOCK_MISMATCH",
                    node_id=key,
                    expected=_brief(expected_locks[key]),
                    actual=actual_value,
                )
        if (
            "protected_config_sha256" in expected_locks
            and expected_locks["protected_config_sha256"] != protected_config_hash
        ):
            ir_ctx.fail(
                "E01",
                "PROTECTED_CONFIG_DRIFT",
                node_id="protected_config_sha256",
                expected=_brief(expected_locks["protected_config_sha256"]),
                actual=protected_config_hash,
            )

    _validate_ir_schema(ir, ir_ctx)
    try:
        rebuilt_base = build_strategy_ir(spec)
        rebuilt = rebuilt_base.to_dict()
    except ContractValidationError as exc:
        ir_ctx.fail(
            "E99",
            "BUILD_STRATEGY_IR_FAILED",
            node_id="nodes",
            expected="rebuildable supported Spec",
            actual=_contract_message(exc),
        )
    except (TypeError, ValueError, KeyError) as exc:
        ir_ctx.fail("E99", "BUILD_STRATEGY_IR_FAILED", node_id="nodes", expected="rebuildable supported Spec", actual=_brief(str(exc)))
    _ir_against_rebuilt(ir, spec, rebuilt, canonical_spec_hash, ir_ctx)
    python_ctx = ir_ctx.derive(node_id="python/strategy.py", source_hash=python_hash)
    validate_python_source(
        raw_python,
        blueprint,
        source_hash=python_hash,
        strategy_id=strategy_id,
        ctx=python_ctx,
    )
    locks = SourceLocks(
        raw_spec_sha256=raw_spec_hash,
        canonical_spec_sha256=canonical_spec_hash,
        raw_ir_sha256=raw_ir_hash,
        canonical_ir_sha256=canonical_ir_hash,
        python_sha256=python_hash,
        protected_config_sha256=protected_config_hash,
    )
    return ValidatedSource(
        strategy_id=strategy_id,
        spec=spec,
        ir=ir,
        locks=locks,
        blueprint=blueprint,
        python_source=raw_python.decode("utf-8"),
        python_sha256=python_hash,
        protected_ids=frozenset(protected_ids),
        protected_config_path=str(protected_config),
    )


# ---------------------------------------------------------------------------
# b.day.v1, events, account, capital, price/tick, quantization validation
# ---------------------------------------------------------------------------


def _require_price_on_tick(
    value: Any,
    label: str,
    ctx: _Ctx,
    *,
    code: str = "E06",
    tick_size: Decimal = TICK_SIZE,
) -> Decimal:
    price = _positive(value, label, ctx, code)
    if tick_size <= 0:
        ctx.fail("E99", "INVALID_TICK_SIZE", node_id=label, expected="> 0 tick", actual=str(tick_size))
    if price % tick_size != 0:
        ctx.fail(
            code,
            "PRICE_NOT_ON_TICK_GRID",
            node_id=label,
            expected=f"multiple of {tick_size}",
            actual=str(price),
        )
    return price


def _validate_iso_same_day(
    value: Any,
    date_text: str,
    label: str,
    ctx: _Ctx,
    *,
    code: str = "E06",
) -> _dt.datetime:
    parsed = _parse_iso_plus8(value, label, ctx, code=code)
    if parsed.date().isoformat() != date_text:
        ctx.fail(
            code if code != "E06" else "E05",
            "TIMESTAMP_DAY_MISMATCH",
            node_id=label,
            expected=date_text,
            actual=parsed.date().isoformat(),
        )
    return parsed


def validate_account(
    payload: Any,
    *,
    day_date: str,
    day_asof: str,
    ctx: Optional[_Ctx] = None,
) -> AccountState:
    base = ctx or _Ctx(day=day_date)
    obj = _require_exact_keys(
        _require_mapping_obj(payload, "account", base, code="E07"),
        _ACCOUNT_KEYS,
        "account",
        base,
        code="E07",
    )
    asof = _require_str(obj["asof"], "account.asof", base, code="E07")
    asof_dt = _validate_iso_same_day(asof, day_date, "account.asof", base, code="E07")
    day_asof_dt = _parse_iso_plus8(day_asof, "asof", base, code="E05")
    if asof_dt != day_asof_dt:
        base.fail(
            "E07",
            "ACCOUNT_ASOF_MISMATCH",
            node_id="account.asof",
            expected=day_asof,
            actual=asof,
        )
    cash = _nonnegative(obj["cash"], "account.cash", base, "E07")
    amount = _require_int(obj["amount"], "account.amount", base, code="E07", minimum=0, maximum=U32_MAX)
    enable_amount = _require_int(
        obj["enable_amount"], "account.enable_amount", base, code="E07", minimum=0, maximum=U32_MAX
    )
    bought_today = _require_int(
        obj["bought_today"], "account.bought_today", base, code="E07", minimum=0, maximum=U32_MAX
    )
    if enable_amount > amount:
        base.fail(
            "E07",
            "ENABLE_AMOUNT_EXCEEDS_AMOUNT",
            node_id="account.enable_amount",
            expected="0 <= enable_amount <= amount",
            actual=f"{enable_amount} > {amount}",
        )
    if bought_today > amount:
        base.fail(
            "E07",
            "BOUGHT_TODAY_EXCEEDS_AMOUNT",
            node_id="account.bought_today",
            expected="0 <= bought_today <= amount",
            actual=f"{bought_today} > {amount}",
        )
    if amount == 0:
        if enable_amount != 0 or bought_today != 0:
            base.fail(
                "E07",
                "EMPTY_POSITION_NONZERO_STATE",
                node_id="account",
                expected="amount=enable_amount=bought_today=0 for empty position",
                actual=f"{amount}/{enable_amount}/{bought_today}",
            )
    else:
        if enable_amount > amount - bought_today:
            base.fail(
                "E07",
                "T1_OR_PARTIAL_AVAILABILITY_CONTRADICTION",
                node_id="account.enable_amount",
                expected="enable_amount <= amount - bought_today (T+1)",
                actual=f"enable={enable_amount}, amount={amount}, bought_today={bought_today}",
            )
        if 0 < enable_amount < amount:
            base.fail(
                "E07",
                "PARTIAL_SELLABLE_POSITION",
                node_id="account.enable_amount",
                expected="either 0 sellable or fully sellable",
                actual=f"{enable_amount}/{amount}",
            )
        if enable_amount == amount and amount > 0 and bought_today > 0:
            base.fail(
                "E07",
                "T1_NOT_PASSED",
                node_id="account.bought_today",
                expected="bought_today=0 for full sellable position",
                actual=str(bought_today),
            )
        if amount % ROUND_LOT != 0:
            base.fail(
                "E08",
                "ODD_LOT_POSITION",
                node_id="account.amount",
                expected=f"multiple of {ROUND_LOT} shares",
                actual=str(amount),
            )
    return AccountState(
        asof=asof,
        cash=cash,
        amount=amount,
        enable_amount=enable_amount,
        bought_today=bought_today,
    )


def validate_capital(payload: Any, *, ctx: Optional[_Ctx] = None) -> CapitalState:
    base = ctx or _Ctx()
    obj = _require_exact_keys(
        _require_mapping_obj(payload, "capital", base, code="E07"),
        _CAPITAL_REQUIRED_KEYS + _CAPITAL_OPTIONAL_KEYS,
        "capital",
        base,
        required=_CAPITAL_REQUIRED_KEYS,
        code="E07",
    )
    is_use = _require_bool(obj["is_use"], "capital.is_use", base, code="E07")
    base_max = _positive(obj["base_max_position"], "capital.base_max_position", base, "E07")
    max_position = _positive(obj["max_position"], "capital.max_position", base, "E07")
    realized = _dec(obj["realized_pnl"], "capital.realized_pnl", base, "E07")
    auto_adjust = _require_bool(obj["auto_adjust"], "capital.auto_adjust", base, code="E07")
    if auto_adjust:
        base.fail(
            "E07",
            "AUTO_ADJUST_FORBIDDEN",
            node_id="capital.auto_adjust",
            expected=False,
            actual=True,
        )
    min_interval = _require_int(
        obj["min_interval_sec"],
        "capital.min_interval_sec",
        base,
        code="E07",
        minimum=0,
        maximum=18446744073709551615,
    )
    catchup_raw = obj.get("catchup_threshold")
    catchup: Optional[Decimal] = None
    if catchup_raw is not None:
        catchup = _positive(catchup_raw, "capital.catchup_threshold", base, "E07")
        if catchup > Decimal("1"):
            base.fail(
                "E07",
                "CATCHUP_THRESHOLD_OUT_OF_RANGE",
                node_id="capital.catchup_threshold",
                expected="(0, 1] or omitted",
                actual=str(catchup),
            )
    return CapitalState(
        is_use=is_use,
        base_max_position=base_max,
        max_position=max_position,
        realized_pnl=realized,
        auto_adjust=auto_adjust,
        min_interval_sec=min_interval,
        catchup_threshold=catchup,
    )


def validate_day_input(
    payload: Mapping[str, Any],
    *,
    expectation: DayExpectation,
    calendar_days: Sequence[str],
    path: str | Path | None = None,
    raw_sha256: Optional[str] = None,
    ctx: Optional[_Ctx] = None,
) -> ValidatedDayInput:
    if not isinstance(expectation, DayExpectation):
        base = ctx or _Ctx()
        base.fail(
            "E06",
            "DAY_EXPECTATION_REQUIRED",
            node_id="expectation",
            expected="DayExpectation",
            actual=type(expectation).__name__,
        )
    base = ctx or _Ctx(
        strategy_id=expectation.strategy_id,
        day=expectation.date,
        source_hash=raw_sha256 or _safe_payload_hash(payload),
    )
    base = base.derive(strategy_id=expectation.strategy_id, day=expectation.date, source_hash=raw_sha256 or base.source_hash)
    obj = _require_exact_keys(
        _require_mapping_obj(payload, "day_input", base, code="E06"),
        _DAY_INPUT_KEYS,
        "day_input",
        base,
        code="E06",
    )
    if obj["schema"] != DAY_SCHEMA:
        base.fail("E06", "DAY_SCHEMA_NOT_B_DAY_V1", node_id="schema", expected=DAY_SCHEMA, actual=_brief(obj["schema"]))
    strategy_id = _require_str(obj["strategy_id"], "strategy_id", base, code="E06")
    if strategy_id != expectation.strategy_id:
        base.fail("E06", "STRATEGY_ID_MISMATCH", node_id="strategy_id", expected=expectation.strategy_id, actual=strategy_id)
    prefix_expected = "b_" + sha256_text(strategy_id)
    prefix = _require_str(obj["prefix"], "prefix", base, code="E06")
    if prefix != prefix_expected or (expectation.prefix is not None and prefix != expectation.prefix):
        base.fail(
            "E06",
            "PREFIX_MISMATCH",
            node_id="prefix",
            expected=expectation.prefix or prefix_expected,
            actual=prefix,
        )
    capital_key = _require_str(obj["capital_key"], "capital_key", base, code="E07")
    if capital_key != strategy_id:
        base.fail("E07", "CAPITAL_KEY_CONFLICT", node_id="capital_key", expected=strategy_id, actual=capital_key)
    version = _require_str(obj["strategy_version"], "strategy_version", base, code="E06")
    config_version = _require_str(obj["config_version"], "config_version", base, code="E07")
    if version != expectation.strategy_version:
        base.fail("E06", "STRATEGY_VERSION_MISMATCH", node_id="strategy_version", expected=expectation.strategy_version, actual=version)
    if config_version != expectation.config_version:
        base.fail("E07", "CONFIG_VERSION_MISMATCH", node_id="config_version", expected=expectation.config_version, actual=config_version)
    spec_sha = _require_sha(obj["spec_sha256"], "spec_sha256", base)
    ir_sha = _require_sha(obj["ir_sha256"], "ir_sha256", base)
    params_sha = _require_sha(obj["params_sha256"], "params_sha256", base)
    calendar_sha = _require_sha(obj["calendar_sha256"], "calendar_sha256", base)
    for field_name, expected_value, actual_value, code in (
        ("spec_sha256", expectation.spec_sha256, spec_sha, "E01"),
        ("ir_sha256", expectation.ir_sha256, ir_sha, "E01"),
        ("params_sha256", expectation.params_sha256, params_sha, "E07"),
        ("calendar_sha256", expectation.calendar_sha256, calendar_sha, "E06"),
    ):
        if actual_value != expected_value:
            base.fail(code, f"{field_name.upper()}_MISMATCH", node_id=field_name, expected=expected_value, actual=actual_value)

    date_text = _require_str(obj["date"], "date", base, code="E06")
    prev_date_text = _require_str(obj["prev_date"], "prev_date", base, code="E06")
    date_value = _parse_date(date_text, "date", base)
    prev_date_value = _parse_date(prev_date_text, "prev_date", base)
    if date_text != expectation.date:
        base.fail("E06", "FILE_OR_EXPECTED_DAY_MISMATCH", node_id="date", expected=expectation.date, actual=date_text)
    if prev_date_value >= date_value:
        base.fail("E06", "PREV_DATE_NOT_BEFORE_DATE", node_id="prev_date", expected="< date", actual=prev_date_text)
    if path is not None:
        filename = Path(path).name
        expected_filename = f"{prefix}_day_input_{date_text.replace('-', '')}.json"
        if filename != expected_filename:
            base.fail("E06", "DAY_INPUT_FILENAME_MISMATCH", node_id="path", expected=expected_filename, actual=filename)
        if expectation.run_batch is not None:
            parent_name = Path(path).parent.name
            if parent_name and parent_name != expectation.run_batch:
                base.fail("E06", "RUN_BATCH_MISMATCH", node_id="path", expected=expectation.run_batch, actual=parent_name)
    if not isinstance(calendar_days, (list, tuple)) or not calendar_days:
        base.fail("E06", "TRADING_CALENDAR_REQUIRED", node_id="calendar_days", expected="non-empty trading-day sequence", actual=_brief(calendar_days))
    calendar_strings = []
    for index, item in enumerate(calendar_days):
        _parse_date(item, f"calendar_days[{index}]", base)
        calendar_strings.append(item)
    if len(set(calendar_strings)) != len(calendar_strings) or calendar_strings != sorted(calendar_strings):
        base.fail("E06", "TRADING_CALENDAR_NOT_UNIQUE_ASCENDING", node_id="calendar_days", expected="unique ascending dates", actual=f"{len(calendar_strings)} entries")
    if date_text not in calendar_strings:
        base.fail("E06", "DATE_NOT_IN_TRADING_CALENDAR", node_id="date", expected="date present in trading calendar", actual=date_text)
    day_idx = calendar_strings.index(date_text)
    if day_idx < 1 or calendar_strings[day_idx - 1] != prev_date_text:
        base.fail(
            "E06",
            "PREV_DATE_NOT_PRIOR_TRADING_DAY",
            node_id="prev_date",
            expected=calendar_strings[day_idx - 1] if day_idx >= 1 else "prior trading day",
            actual=prev_date_text,
        )
    slow_window = expectation.slow_window
    if slow_window is None or slow_window < 2:
        base.fail("E99", "SLOW_WINDOW_REQUIRED_FOR_DAY_INPUT", node_id="expectation.slow_window", expected="integer >= 2", actual=_brief(slow_window))
    if day_idx < slow_window * 2:
        base.fail("E06", "TRADING_CALENDAR_TOO_SHORT_FOR_HISTORY", node_id="calendar_days", expected=f">= {slow_window * 2} trading days before D", actual=f"index={day_idx}")
    expected_history_days = calendar_strings[day_idx - slow_window * 2 : day_idx]

    asof = _require_str(obj["asof"], "asof", base, code="E05")
    asof_dt = _validate_iso_same_day(asof, date_text, "asof", base, code="E05")
    if (asof_dt.hour, asof_dt.minute, asof_dt.second, asof_dt.microsecond) >= (9, 30, 0, 0):
        base.fail("E05", "DAY_ASOF_NOT_PREOPEN", node_id="asof", expected="pre-open time before 09:30:00+08:00", actual=asof)

    symbol = _is_ordinary_ashare_symbol(obj["symbol"], "symbol", base, code_for_error="E06")
    if expectation.security_code is not None and symbol != expectation.security_code:
        base.fail("E06", "SYMBOL_NOT_SPEC_UNIVERSE", node_id="symbol", expected=expectation.security_code, actual=symbol)
    adjustment_id = _require_str(obj["adjustment_id"], "adjustment_id", base, code="E06")
    factor_sha = _require_sha(obj["factor_sha256"], "factor_sha256", base)
    if expectation.factor_sha256 is not None and factor_sha != expectation.factor_sha256:
        base.fail("E06", "ADJUSTMENT_FACTOR_DRIFT", node_id="factor_sha256", expected=expectation.factor_sha256, actual=factor_sha)
    status_asof = _require_str(obj["status_asof"], "status_asof", base, code="E06")
    status_dt = _parse_iso_plus8(status_asof, "status_asof", base)
    if status_dt > asof_dt:
        base.fail("E06", "STATUS_ASOF_AFTER_DECISION_ASOF", node_id="status_asof", expected=f"<= {asof}", actual=status_asof)
    if status_dt.date() > date_value:
        base.fail("E06", "STATUS_ASOF_FUTURE_DAY", node_id="status_asof", expected=f"<= {date_text}", actual=status_asof)
    if adjustment_id.strip() == "":
        base.fail("E06", "ADJUSTMENT_ID_EMPTY", node_id="adjustment_id", expected="non-empty adjustment anchor/version", actual="''")

    selection_obj = _require_exact_keys(
        _require_mapping_obj(obj["selection"], "selection", base, code="E06"),
        _SELECTION_KEYS,
        "selection",
        base,
        code="E06",
    )
    selection = SelectionState(
        is_st=_require_bool(selection_obj["is_st"], "selection.is_st", base),
        is_suspended=_require_bool(selection_obj["is_suspended"], "selection.is_suspended", base),
        is_delisted=_require_bool(selection_obj["is_delisted"], "selection.is_delisted", base),
        is_delisting_sorting=_require_bool(selection_obj["is_delisting_sorting"], "selection.is_delisting_sorting", base),
        is_star_market=_require_bool(selection_obj["is_star_market"], "selection.is_star_market", base),
        is_bse=_require_bool(selection_obj["is_bse"], "selection.is_bse", base),
        listing_trade_days=_require_int(selection_obj["listing_trade_days"], "selection.listing_trade_days", base, minimum=0),
        prev_raw_close=_positive(selection_obj["prev_raw_close"], "selection.prev_raw_close", base),
        prev_raw_volume=_nonnegative(selection_obj["prev_raw_volume"], "selection.prev_raw_volume", base),
    )

    history_raw = _require_list(obj["history"], "history", base, code="E06")
    if len(history_raw) != slow_window * 2:
        base.fail(
            "E06",
            "HISTORY_LENGTH_NOT_2S",
            node_id="history",
            expected=slow_window * 2,
            actual=len(history_raw),
        )
    history: list[HistoryBarData] = []
    for index, raw_bar in enumerate(history_raw):
        label = f"history[{index}]"
        bar = _require_exact_keys(
            _require_mapping_obj(raw_bar, label, base, code="E06"),
            _HISTORY_BAR_KEYS,
            label,
            base,
            code="E06",
        )
        day_text = _require_str(bar["day"], f"{label}.day", base, code="E06")
        _parse_date(day_text, f"{label}.day", base)
        if day_text != expected_history_days[index]:
            base.fail(
                "E06",
                "HISTORY_DAY_NOT_CONTIGUOUS_CALENDAR",
                node_id=f"{label}.day",
                expected=expected_history_days[index],
                actual=day_text,
            )
        close_pre = _positive(bar["close_pre"], f"{label}.close_pre", base)
        visible_at = _require_str(bar["visible_at"], f"{label}.visible_at", base, code="E06")
        visible_dt = _parse_iso_plus8(visible_at, f"{label}.visible_at", base)
        if visible_dt > asof_dt:
            base.fail("E05", "HISTORY_VISIBLE_AFTER_ASOF", node_id=f"{label}.visible_at", expected=f"<= {asof}", actual=visible_at)
        if visible_dt.date() > prev_date_value:
            base.fail("E06", "HISTORY_VISIBLE_FUTURE_DAY", node_id=f"{label}.visible_at", expected=f"<= {prev_date_text}", actual=visible_at)
        history.append(HistoryBarData(day=day_text, close_pre=close_pre, visible_at=visible_at))
    if history[-1].day != prev_date_text:
        base.fail("E06", "HISTORY_LAST_DAY_NOT_PREV_DATE", node_id="history[-1].day", expected=prev_date_text, actual=history[-1].day)

    account = validate_account(obj["account"], day_date=date_text, day_asof=asof, ctx=base)
    capital = validate_capital(obj["capital"], ctx=base)
    if account.cash > capital.max_position:
        base.fail(
            "E07",
            "CASH_EXCEEDS_STRATEGY_LIMIT",
            node_id="account.cash",
            expected=f"<= max_position {capital.max_position}",
            actual=str(account.cash),
        )
    return ValidatedDayInput(
        payload=obj,
        strategy_id=strategy_id,
        strategy_version=version,
        prefix=prefix,
        capital_key=capital_key,
        config_version=config_version,
        spec_sha256=spec_sha,
        ir_sha256=ir_sha,
        params_sha256=params_sha,
        calendar_sha256=calendar_sha,
        date=date_text,
        prev_date=prev_date_text,
        asof=asof,
        symbol=symbol,
        adjustment_id=adjustment_id,
        factor_sha256=factor_sha,
        status_asof=status_asof,
        selection=selection,
        history=tuple(history),
        account=account,
        capital=capital,
        raw_sha256=raw_sha256 or _safe_payload_hash(payload),
        expectation=expectation,
    )


def validate_day_input_bytes(
    raw: bytes | str,
    *,
    expectation: DayExpectation,
    calendar_days: Sequence[str],
    path: str | Path | None = None,
    ctx: Optional[_Ctx] = None,
) -> ValidatedDayInput:
    payload = parse_json_bytes(
        raw,
        code="E06",
        field_label="day_input",
        ctx=(ctx or _Ctx(strategy_id=expectation.strategy_id, day=expectation.date)),
        decimal_floats=True,
    )
    return validate_day_input(
        payload,
        expectation=expectation,
        calendar_days=calendar_days,
        path=path,
        raw_sha256=sha256_bytes(_ensure_raw_bytes(raw)),
        ctx=ctx,
    )


def plan_buy_quantity(
    cash: Any,
    open_price: Any,
    *,
    lot: int = ROUND_LOT,
    ctx: Optional[_Ctx] = None,
) -> BuyPlan:
    """Validate Python order_value(raw) lot conversion and float/decimal equality."""
    base = ctx or _Ctx()
    if not _is_int(lot) or lot <= 0:
        base.fail("E08", "INVALID_LOT_SIZE", node_id="lot", expected="positive integer", actual=_brief(lot))
    cash_d = _nonnegative(cash, "cash", base, "E07")
    open_d = _require_price_on_tick(open_price, "open", base)
    cash_f = float(cash_d)
    open_f = float(open_d)
    if not (math.isfinite(cash_f) and math.isfinite(open_f) and open_f > 0):
        base.fail("E08", "FLOAT_CONVERSION_NONFINITE", node_id="buy_quantity", expected="finite positive price/cash", actual=f"cash={cash_f}, open={open_f}")
    ratio = cash_f / open_f
    if not math.isfinite(ratio):
        base.fail("E08", "FLOAT_QUOTIENT_NONFINITE", node_id="buy_quantity", expected="finite cash/open", actual=str(ratio))
    raw_float = math.floor(ratio)
    exact_quotient = (cash_d / open_d).to_integral_value(rounding=ROUND_FLOOR)
    raw_exact = int(exact_quotient)
    if raw_exact > U32_MAX:
        base.fail("E08", "BUY_SHARES_EXCEED_U32", node_id="buy_quantity", expected=f"<= {U32_MAX}", actual=str(raw_exact))
    if raw_float > U32_MAX:
        base.fail("E08", "BUY_SHARES_EXCEED_U32", node_id="buy_quantity", expected=f"<= {U32_MAX}", actual=str(raw_float))
    if raw_float != raw_exact:
        base.fail(
            "E08",
            "FLOAT_DECIMAL_LOT_BOUNDARY_MISMATCH",
            node_id="buy_quantity",
            expected=f"float floor == decimal floor ({raw_exact})",
            actual=f"float floor={raw_float}, decimal floor={raw_exact}",
        )
    quantity = (raw_exact // lot) * lot
    if quantity > U32_MAX:
        base.fail("E08", "ORDER_QUANTITY_EXCEED_U32", node_id="buy_quantity", expected=f"<= {U32_MAX}", actual=str(quantity))
    blocked: Optional[str] = None
    if cash_d == 0:
        blocked = "ZERO_CASH"
    elif quantity == 0:
        blocked = "BELOW_LOT"
    return BuyPlan(
        raw_shares=raw_exact,
        quantity=quantity,
        blocked_reason=blocked,
        cash=cash_d,
        open_price=open_d,
    )


def validate_events(
    rows_or_raw: Sequence[Mapping[str, Any]] | bytes | str,
    day_input: ValidatedDayInput,
    *,
    expected_tick_size: Decimal = TICK_SIZE,
    raw_sha256: Optional[str] = None,
    ctx: Optional[_Ctx] = None,
) -> EventValidation:
    if isinstance(rows_or_raw, (bytes, str)):
        raw_sha = sha256_bytes(_ensure_raw_bytes(rows_or_raw))
        rows = parse_jsonl_bytes(
            rows_or_raw,
            code="E06",
            field_label="events.jsonl",
            ctx=ctx or _Ctx(strategy_id=day_input.strategy_id, day=day_input.date),
            decimal_floats=True,
            allow_empty=True,
        )
    elif isinstance(rows_or_raw, Sequence):
        rows = list(rows_or_raw)
        raw_sha = raw_sha256 or _safe_payload_hash(rows)
    else:
        base = ctx or _Ctx(strategy_id=day_input.strategy_id, day=day_input.date)
        base.fail("E06", "EVENTS_NOT_SEQUENCE", node_id="events.jsonl", expected="sequence or JSONL bytes", actual=type(rows_or_raw).__name__)
    base = ctx or _Ctx(
        strategy_id=day_input.strategy_id,
        day=day_input.date,
        source_hash=raw_sha or raw_sha256 or day_input.raw_sha256,
    )
    base = base.derive(strategy_id=day_input.strategy_id, day=day_input.date, source_hash=raw_sha or base.source_hash)
    open_event: Optional[OpenEventData] = None
    previous_seq: Optional[int] = None
    previous_asof: Optional[_dt.datetime] = None
    confirmed_halt = bool(day_input.selection.is_suspended)
    for index, raw_row in enumerate(rows):
        label = f"events[{index}]"
        row = _require_exact_keys(
            _require_mapping_obj(raw_row, label, base, code="E06"),
            _EVENT_KEYS,
            label,
            base,
            code="E06",
        )
        event_day = _require_str(row["day"], f"{label}.day", base, code="E06")
        if event_day != day_input.date:
            base.fail("E06", "EVENT_WRONG_DAY", node_id=f"{label}.day", expected=day_input.date, actual=event_day)
        asof = _require_str(row["asof"], f"{label}.asof", base, code="E06")
        asof_dt = _validate_iso_same_day(asof, day_input.date, f"{label}.asof", base, code="E06")
        seq = _require_int(row["seq"], f"{label}.seq", base, code="E06", minimum=0)
        if previous_seq is not None and seq <= previous_seq:
            base.fail("E06", "EVENT_OUT_OF_ORDER_SEQ", node_id=f"{label}.seq", expected=f"> {previous_seq}", actual=str(seq))
        if previous_asof is not None and asof_dt < previous_asof:
            base.fail("E06", "EVENT_OUT_OF_ORDER_TIME", node_id=f"{label}.asof", expected=f">= {previous_asof.isoformat()}", actual=asof)
        event_name = _require_str(row["event"], f"{label}.event", base, code="E06")
        if event_name not in EVENT_NAMES:
            base.fail("E06", "EVENT_NAME_OUT_OF_WHITELIST", node_id=f"{label}.event", expected=sorted(EVENT_NAMES), actual=event_name)
        symbol = _require_str(row["symbol"], f"{label}.symbol", base, code="E06")
        if symbol != day_input.symbol:
            base.fail("E06", "EVENT_SYMBOL_MISMATCH", node_id=f"{label}.symbol", expected=day_input.symbol, actual=symbol)
        tick_size = _positive(row["tick_size"], f"{label}.tick_size", base)
        if tick_size != expected_tick_size:
            base.fail(
                "E06",
                "INVALID_TICK_SIZE",
                node_id=f"{label}.tick_size",
                expected=str(expected_tick_size),
                actual=str(tick_size),
            )
        halt = _require_bool(row["halt"], f"{label}.halt", base)
        confirmed_halt = confirmed_halt or halt
        limit_up = _require_price_on_tick(row["limit_up"], f"{label}.limit_up", base, tick_size=tick_size)
        limit_down = _require_price_on_tick(row["limit_down"], f"{label}.limit_down", base, tick_size=tick_size)
        if limit_up <= limit_down:
            base.fail("E06", "LIMIT_PRICES_NOT_ORDERED", node_id=f"{label}.limit_up", expected="limit_up > limit_down", actual=f"{limit_up} <= {limit_down}")
        open_source = _require_str(row["open_source"], f"{label}.open_source", base, code="E06")
        snapshot = _require_exact_keys(
            _require_mapping_obj(row["snapshot"], f"{label}.snapshot", base, code="E06"),
            _SNAPSHOT_KEYS,
            f"{label}.snapshot",
            base,
            code="E06",
        )
        snapshot_open = _require_price_on_tick(snapshot["open"], f"{label}.snapshot.open", base, tick_size=tick_size)
        _require_str(snapshot["ts"], f"{label}.snapshot.ts", base, code="E06")
        quotes = _require_mapping_obj(snapshot["quotes"], f"{label}.snapshot.quotes", base, code="E06")
        if set(quotes.keys()) != {day_input.symbol}:
            base.fail(
                "E06",
                "SNAPSHOT_QUOTES_NOT_SINGLE_SYMBOL",
                node_id=f"{label}.snapshot.quotes",
                expected=[day_input.symbol],
                actual=sorted(str(key) for key in quotes.keys()),
            )
        quote_obj = _require_exact_keys(
            _require_mapping_obj(quotes[day_input.symbol], f"{label}.snapshot.quotes[{day_input.symbol}]", base, code="E06"),
            _QUOTE_KEYS,
            f"{label}.snapshot.quotes[{day_input.symbol}]",
            base,
            code="E06",
        )
        quote_price = _require_price_on_tick(
            quote_obj["last_price"], f"{label}.snapshot.quotes.last_price", base, tick_size=tick_size
        )
        if quote_price != snapshot_open:
            base.fail(
                "E06",
                "RAW_OPEN_MISMATCH_QUOTE_LAST_PRICE",
                node_id=f"{label}.snapshot.open",
                expected=str(snapshot_open),
                actual=str(quote_price),
            )
        quote_ts = _require_str(quote_obj["ts"], f"{label}.snapshot.quotes.ts", base, code="E06")
        quote_dt = _validate_iso_same_day(quote_ts, day_input.date, f"{label}.snapshot.quotes.ts", base, code="E06")
        if quote_dt != asof_dt:
            base.fail(
                "E06",
                "STALE_OR_UNALIGNED_QUOTE_TS",
                node_id=f"{label}.snapshot.quotes.ts",
                expected=asof,
                actual=quote_ts,
            )
        if snapshot_open > limit_up or snapshot_open < limit_down:
            base.fail(
                "E06",
                "OPEN_OUTSIDE_LIMIT_BAND",
                node_id=f"{label}.snapshot.open",
                expected=f"[{limit_down}, {limit_up}]",
                actual=str(snapshot_open),
            )
        if open_source in AUCTION_FALLBACK_MARKERS:
            base.fail(
                "E05",
                "AUCTION_FALLBACK_NOT_OFFICIAL_OPEN",
                node_id=f"{label}.open_source",
                expected=OFFICIAL_OPEN_SOURCE,
                actual=open_source,
            )
        snapshot_data = SnapshotData(
            open=snapshot_open,
            ts=str(snapshot["ts"]),
            quotes={day_input.symbol: QuoteData(last_price=quote_price, ts=quote_ts)},
        )
        if event_name == OPEN_EVENT:
            if open_source != OFFICIAL_OPEN_SOURCE:
                base.fail(
                    "E06",
                    "OPEN_SOURCE_NOT_OFFICIAL",
                    node_id=f"{label}.open_source",
                    expected=OFFICIAL_OPEN_SOURCE,
                    actual=open_source,
                )
            if halt:
                base.fail("E06", "OPEN_EVENT_MARKED_HALT", node_id=f"{label}.halt", expected=False, actual=True)
            if day_input.selection.is_suspended:
                base.fail("E06", "SUSPENDED_STOCK_HAS_OFFICIAL_OPEN", node_id=f"{label}.event", expected="no official open for suspended stock", actual=OPEN_EVENT)
            if open_event is not None:
                base.fail("E06", "DUPLICATE_OFFICIAL_OPEN_EVENT", node_id=f"{label}.event", expected="exactly one open event", actual=f"open at seq {open_event.seq} and duplicate")
            local = asof_dt.timetz().replace(tzinfo=None)
            if (local.hour, local.minute, local.second, local.microsecond) != (9, 30, 0, 0):
                base.fail(
                    "E05",
                    "OFFICIAL_OPEN_CLOCK_NOT_093000",
                    node_id=f"{label}.asof",
                    expected=f"{day_input.date}T{MARKET_OPEN_ASOF}+08:00",
                    actual=asof,
                )
            if previous_asof is not None and previous_asof >= asof_dt:
                base.fail("E06", "OFFICIAL_OPEN_LATE_OR_OUT_OF_ORDER", node_id=f"{label}.asof", expected="strictly before/after ordered events", actual=asof)
            open_event = OpenEventData(
                day=event_day,
                asof=asof,
                seq=seq,
                event=event_name,
                symbol=symbol,
                tick_size=tick_size,
                halt=False,
                limit_up=limit_up,
                limit_down=limit_down,
                open_source=open_source,
                snapshot=snapshot_data,
            )
        else:
            if open_source != TICK_EVENT_SOURCE:
                base.fail(
                    "E06",
                    "TICK_OPEN_SOURCE_NOT_NONE",
                    node_id=f"{label}.open_source",
                    expected=TICK_EVENT_SOURCE,
                    actual=open_source,
                )
        previous_seq = seq
        previous_asof = asof_dt
    if open_event is None:
        if confirmed_halt:
            return EventValidation(
                open_event=None,
                blocked_reason="HALTED",
                events_count=len(rows),
                rows=tuple(rows),
                raw_sha256=raw_sha or raw_sha256 or day_input.raw_sha256,
            )
        base.fail(
            "E06",
            "MISSING_OFFICIAL_OPEN_WITHOUT_HALT_EVIDENCE",
            node_id="events.jsonl",
            expected="unique official D open event or confirmed halt evidence",
            actual=f"{len(rows)} events, no OPEN",
        )
    return EventValidation(
        open_event=open_event,
        blocked_reason=None,
        events_count=len(rows),
        rows=tuple(rows),
        raw_sha256=raw_sha or raw_sha256 or day_input.raw_sha256,
    )


# ---------------------------------------------------------------------------
# E09 package-adjacent guards (render output location / refs / state)
# ---------------------------------------------------------------------------


def verify_digest_ref(
    label: str,
    expected: Any,
    actual: Any,
    *,
    ctx: Optional[_Ctx] = None,
) -> None:
    base = ctx or _Ctx(node_id=label)
    if not isinstance(expected, str) or not _SHA256_RE.match(expected):
        base.fail("E09", "EXPECTED_DIGEST_INVALID", node_id=label, expected="64-hex sha256", actual=_brief(expected))
    if not isinstance(actual, str) or not _SHA256_RE.match(actual):
        base.fail("E09", "ACTUAL_DIGEST_INVALID", node_id=label, expected="64-hex sha256", actual=_brief(actual))
    if expected != actual:
        base.fail(
            "E09",
            "DIGEST_CONFLICT",
            node_id=label,
            expected=expected,
            actual=actual,
        )


def verify_unique_refs(
    refs: Iterable[Any],
    *,
    label: str = "refs",
    ctx: Optional[_Ctx] = None,
) -> None:
    base = ctx or _Ctx(node_id=label)
    seen: set[Any] = set()
    for ref in refs:
        if ref in seen:
            base.fail(
                "E09",
                "DUPLICATE_REFERENCE",
                node_id=label,
                expected="unique references",
                actual=_brief(ref),
            )
        seen.add(ref)


def validate_relative_output_path(rel: Any, *, label: str = "path", ctx: Optional[_Ctx] = None) -> str:
    base = ctx or _Ctx(node_id=label)
    if not isinstance(rel, str) or not rel:
        base.fail("E09", "INVALID_OUTPUT_PATH", node_id=label, expected="non-empty relative path", actual=_brief(rel))
    if rel != rel.strip() or "\x00" in rel or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in rel):
        base.fail("E09", "INVALID_OUTPUT_PATH", node_id=label, expected="clean POSIX relative path", actual=_brief(rel))
    if "\\" in rel or rel.startswith("/") or rel.startswith("~") or re.match(r"^[A-Za-z]:", rel):
        base.fail("E09", "PATH_ESCAPE", node_id=label, expected="POSIX relative path inside destination", actual=rel)
    for segment in rel.split("/"):
        if segment in {"", ".", ".."}:
            base.fail("E09", "PATH_ESCAPE", node_id=label, expected="no empty/dot segments", actual=rel)
        if segment.endswith(".") or segment.endswith(" "):
            base.fail("E09", "INVALID_OUTPUT_PATH", node_id=label, expected="no trailing dot/space", actual=segment)
    return rel


def validate_output_location(
    destination: str | Path,
    *,
    label: str = "destination",
    ctx: Optional[_Ctx] = None,
) -> Path:
    base = ctx or _Ctx(node_id=label)
    path = Path(destination)
    if not path.is_absolute():
        path = path.resolve()
    _ensure_file_outside_git(path, label, base, code="E09")
    return path


def validate_render_state(
    state: Any,
    *,
    ctx: Optional[_Ctx] = None,
) -> Mapping[str, Any]:
    base = ctx or _Ctx(node_id="render_state")
    obj = _require_mapping_obj(state, "render_state", base, code="E09")
    allowed = {
        "gate_status",
        "gate_bypassed",
        "bypass_scope",
        "bypass_approved",
        "rust_status",
        "parity_verdict",
    }
    extra = sorted(set(obj.keys()) - allowed)
    if extra:
        base.fail("E09", "RENDER_STATE_EXTRA_FIELD", node_id=f"render_state.{extra[0]}", expected=sorted(allowed), actual=f"extra {extra}")
    gate_status = obj.get("gate_status")
    gate_bypassed = obj.get("gate_bypassed")
    rust_status = obj.get("rust_status")
    parity_verdict = obj.get("parity_verdict")
    if gate_status is not None and gate_status not in {"PASS", "BYPASS", "PENDING"}:
        base.fail("E09", "GATE_STATUS_INVALID", node_id="gate_status", expected="PASS/BYPASS/PENDING", actual=_brief(gate_status))
    if gate_bypassed is not None and not isinstance(gate_bypassed, bool):
        base.fail("E09", "GATE_BYPASSED_NOT_BOOL", node_id="gate_bypassed", expected="boolean", actual=_brief(gate_bypassed))
    if gate_bypassed is True and gate_status != "BYPASS":
        base.fail("E09", "BYPASS_PRETENDS_PASS", node_id="gate_status", expected="BYPASS when gate_bypassed=true", actual=_brief(gate_status))
    if gate_status == "BYPASS" and gate_bypassed is not True:
        base.fail("E09", "BYPASS_FLAG_MISSING", node_id="gate_bypassed", expected=True, actual=_brief(gate_bypassed))
    if gate_status == "BYPASS" and obj.get("bypass_scope") not in {None, "paper"}:
        base.fail("E09", "BYPASS_SCOPE_FORBIDDEN", node_id="bypass_scope", expected="paper", actual=_brief(obj.get("bypass_scope")))
    if gate_status == "BYPASS" and obj.get("bypass_approved") is False:
        base.fail("E09", "BYPASS_APPROVAL_MISSING", node_id="bypass_approved", expected=True, actual=False)
    if rust_status is not None and rust_status not in {"pending", "built", "parity-passed"}:
        base.fail("E09", "RUST_STATUS_INVALID", node_id="rust_status", expected="pending/built/parity-passed", actual=_brief(rust_status))
    if parity_verdict is not None and parity_verdict not in {"PASS", "FAIL"}:
        base.fail("E09", "PARITY_VERDICT_INVALID", node_id="parity_verdict", expected="PASS/FAIL", actual=_brief(parity_verdict))
    if parity_verdict == "PASS" and rust_status == "pending":
        base.fail("E09", "STATE_CONTRADICTION", node_id="parity_verdict", expected="built/parity-passed before parity PASS", actual="rust_status=pending with parity PASS")
    if gate_status == "PASS" and parity_verdict == "FAIL":
        base.fail("E09", "STATE_CONTRADICTION", node_id="parity_verdict", expected="consistent gate/parity state", actual="gate PASS with parity FAIL")
    return obj


# ---------------------------------------------------------------------------
# Template rendering
# ---------------------------------------------------------------------------


def _templates_dir() -> Path:
    return Path(__file__).resolve().parent / "templates"


def _get_template_env():
    import jinja2

    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(_templates_dir())),
        autoescape=False,
        keep_trailing_newline=True,
        trim_blocks=False,
        lstrip_blocks=False,
    )


def _render_context(source: ValidatedSource) -> dict[str, Any]:
    bp = source.blueprint
    return {
        "strategy_id": bp.strategy_id,
        "strategy_name": bp.strategy_name,
        "security_code": bp.security_code,
        "strategy_version": "1.0.0",
        "fast_id": bp.fast_id,
        "slow_id": bp.slow_id,
        "cross_id": bp.cross_id,
        "fast_window": bp.fast_window,
        "slow_window": bp.slow_window,
        "lookback": bp.lookback,
        "round_lot": bp.round_lot,
        "min_listing_days": bp.min_listing_days,
        "spec_raw_sha256": source.locks.raw_spec_sha256,
        "spec_canonical_sha256": source.locks.canonical_spec_sha256,
        "ir_raw_sha256": source.locks.raw_ir_sha256,
        "ir_canonical_sha256": source.locks.canonical_ir_sha256,
        "python_sha256": source.locks.python_sha256,
        "prefix": "b_" + sha256_text(bp.strategy_id),
        "spec_id": SPEC_B_MAP_ID,
        "sdd_version": SDD_VERSION,
    }


def _forbidden_rust_tokens(text: str) -> list[str]:
    tokens = []
    for token in (".unwrap(", ".expect(", "unwrap(", "expect(", "panic!"):
        if token in text:
            tokens.append(token)
    return tokens


def render_rust_crate(
    source: ValidatedSource,
    *,
    ctx: Optional[_Ctx] = None,
) -> RenderedCrate:
    base = ctx or _Ctx(strategy_id=source.strategy_id, source_hash=source.locks.raw_spec_sha256)
    env = _get_template_env()
    context = _render_context(source)
    try:
        lib_rs = env.get_template(RUST_TEMPLATE_LIB).render(**context)
        cargo_toml = env.get_template(RUST_TEMPLATE_CARGO).render(**context)
    except Exception as exc:  # noqa: BLE001 - template failure is fail-closed
        base.fail("E99", "TEMPLATE_RENDER_FAILED", node_id="templates", expected="deterministic template render", actual=_brief(str(exc)))
    if not isinstance(lib_rs, str) or not isinstance(cargo_toml, str):
        base.fail("E99", "TEMPLATE_OUTPUT_NOT_TEXT", node_id="templates", expected="UTF-8 Rust/Cargo source", actual="non-text")
    if "{{" in lib_rs or "{%" in lib_rs or "{{" in cargo_toml or "{%" in cargo_toml:
        base.fail("E99", "TEMPLATE_UNRESOLVED_JINJA", node_id="templates", expected="no residual Jinja syntax", actual="residual template marker")
    forbidden = _forbidden_rust_tokens(lib_rs)
    if forbidden:
        base.fail(
            "E99",
            "RUST_FORBIDDEN_PANIC_API",
            node_id="rust/src/lib.rs",
            expected="zero unwrap()/expect()/panic! in generated Rust",
            actual=", ".join(sorted(set(forbidden))),
        )
    if "pub mod pathb_core" not in lib_rs:
        base.fail("E99", "RUST_CORE_MODULE_MISSING", node_id="rust/src/lib.rs", expected="pub mod pathb_core", actual="missing")
    if "SignalEngine" not in lib_rs or "on_snapshot" not in lib_rs:
        base.fail("E99", "RUST_SIGNAL_ENGINE_MISSING", node_id="rust/src/lib.rs", expected="SignalEngine::on_snapshot", actual="missing")
    return RenderedCrate(source=source, lib_rs=lib_rs, cargo_toml=cargo_toml, context=context)


def render_rust_from_raw(
    spec_raw: bytes | str,
    ir_raw: bytes | str,
    python_source: str | bytes,
    *,
    config_path: str | Path | None = None,
    expected_locks: Optional[Mapping[str, Any]] = None,
    expected_python_sha256: Optional[str] = None,
    ctx: Optional[_Ctx] = None,
) -> RenderedCrate:
    source = validate_source_bundle(
        spec_raw,
        ir_raw,
        python_source,
        config_path=config_path,
        expected_locks=expected_locks,
        expected_python_sha256=expected_python_sha256,
        ctx=ctx,
    )
    return render_rust_crate(source, ctx=ctx)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Offline CLI: validate/render or emit a nonzero eight-field diagnostic.

    It writes nothing to disk; stdout carries a JSON summary on success and
    stderr carries the eight-field rejection JSON with nonzero exit on failure.
    """
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="Path B W2 offline Rust render/reject (no Cargo/G1/package write)"
    )
    parser.add_argument("--spec", required=True)
    parser.add_argument("--ir", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--protect-config", default=None)
    parser.add_argument("--expected-python-sha256", default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        spec_raw = Path(args.spec).read_bytes()
        ir_raw = Path(args.ir).read_bytes()
        python_raw = Path(args.python).read_bytes()
        crate = render_rust_from_raw(
            spec_raw,
            ir_raw,
            python_raw,
            config_path=args.protect_config,
            expected_python_sha256=args.expected_python_sha256,
        )
    except PathBRenderError as exc:
        print(exc.to_json(), file=sys.stderr)
        return 2
    except OSError as exc:
        err = PathBRenderError(
            "E01",
            "INPUT_READ_FAILED",
            stage="entry",
            node_id="cli",
            expected="readable explicit input files",
            actual=str(exc),
        )
        print(err.to_json(), file=sys.stderr)
        return 2
    summary = {
        "status": "RENDERED",
        "strategy_id": crate.source.strategy_id,
        "locks": crate.source.locks.to_dict(),
        "files": {
            path: {
                "bytes": len(data),
                "sha256": sha256_bytes(data),
            }
            for path, data in crate.file_bytes().items()
        },
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess tests
    raise SystemExit(main())
