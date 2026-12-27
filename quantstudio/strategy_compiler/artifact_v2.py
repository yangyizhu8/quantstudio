"""Path B offline StrategyArtifact v2 packaging and independent validation (W1).

Implements the W1 slice of the frozen SDD ``SPEC-B-PACK-001``:

* off-repository, non-overwriting ``<artifact_id>/<run_id>/`` package assembly;
* a *new-package* strict artifact layer (canonical lowercase UUID, strict
  sub-object whitelists, closed file catalog, staged status);
* a separately callable *original-J* Draft 2020-12 compatibility layer which
  never bundles or forges the original J schema and only runs against an
  explicitly supplied external copy whose SHA-256 matches the frozen SDD;
* independent ``manifest.json`` validation with four hash locks, gate
  provenance / approval evidence, shadow state and state-contradiction checks;
* promotion/deployment policy: BYPASS is limited to separately approved paper
  experiments, live rejects BYPASS forever, and Phase 1 rejects all deployment.

This module is offline-only.  It does not touch services, databases, trading
runtime, Rust, Web/GUI or any external platform.
"""

from __future__ import annotations

import copy
import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

# ---------------------------------------------------------------------------
# Frozen constants (SPEC-B-PACK-001 / SDD v1.0.0)
# ---------------------------------------------------------------------------

SDD_SPEC_ID = "SPEC-B-PACK-001"
CONTRACTS_VERSION = "1.0.0"
FROZEN_J_SCHEMA_SHA256 = (
    "1c9b9202260b1b0ba8fa3858d2be53ef2780ad9d696e683b7c77b186ff232ad2"
)
J_SCHEMA_ENV = "PATH_B_ARTIFACT_V2_SCHEMA"
J_GOLDEN_DIR_ENV = "PATH_B_ARTIFACT_V2_GOLDEN_DIR"
GOLDEN_FILE_GLOB = "strategy_artifact_v2*.json"

ARTIFACT_FILENAME = "strategy_artifact_v2.json"
MANIFEST_FILENAME = "manifest.json"
MANIFEST_VERSION = "b.manifest.v1"

STAGES = ("source", "rust", "built", "evidence", "sealed")
_STAGE_RANK = {name: index for index, name in enumerate(STAGES)}
GATE_STATUSES = ("PASS", "BYPASS", "PENDING")
RUST_STATUSES = ("pending", "built", "parity-passed")
GATE_DECISION_STATUSES = ("PASS", "FAIL", "PENDING", "NOT_RUN")
SHADOW_STATUSES = ("NOT_RUN", "PASS", "FAIL")
PARITY_VERDICTS = ("PASS", "FAIL")
RECEIPT_VERDICTS = ("PASS", "CONDITIONAL_PASS", "FAIL")

# Closed file catalog.  ``inputs/`` is the only dynamic prefix allowed.
FILE_STAGE = {
    "strategy_artifact_v2.json": "source",
    "source/spec.json": "source",
    "source/ir.json": "source",
    "source/config.json": "source",
    "python/strategy.py": "source",
    "rust/Cargo.toml": "rust",
    "rust/Cargo.lock": "rust",
    "rust/src/lib.rs": "rust",
    "build/engine.rlib": "built",
    "evidence/build.json": "built",
    "tick_table.json": "evidence",
    "events.jsonl": "evidence",
    "sell_intents.jsonl": "evidence",
    "evidence/python.jsonl": "evidence",
    "evidence/rust.jsonl": "evidence",
    "evidence/diff.jsonl": "evidence",
    "evidence/parity.json": "evidence",
}
ALLOWED_EXACT_PATHS = frozenset(FILE_STAGE)
ALLOWED_PREFIXES = ("inputs/",)

_PYTHON_REF_PATH = "python/strategy.py"
_RUST_REF_PATH = "build/engine.rlib"
_TICK_TABLE_PATH = "tick_table.json"

_STAGE_REQUIRED_FILES = {
    "source": {
        "strategy_artifact_v2.json",
        "source/spec.json",
        "source/ir.json",
        "source/config.json",
        "python/strategy.py",
    },
    "rust": {
        "strategy_artifact_v2.json",
        "source/spec.json",
        "source/ir.json",
        "source/config.json",
        "python/strategy.py",
        "rust/Cargo.toml",
        "rust/Cargo.lock",
        "rust/src/lib.rs",
    },
    "built": {
        "strategy_artifact_v2.json",
        "source/spec.json",
        "source/ir.json",
        "source/config.json",
        "python/strategy.py",
        "rust/Cargo.toml",
        "rust/Cargo.lock",
        "rust/src/lib.rs",
        "build/engine.rlib",
        "evidence/build.json",
    },
    "evidence": {
        "strategy_artifact_v2.json",
        "source/spec.json",
        "source/ir.json",
        "source/config.json",
        "python/strategy.py",
        "rust/Cargo.toml",
        "rust/Cargo.lock",
        "rust/src/lib.rs",
        "build/engine.rlib",
        "evidence/build.json",
        "tick_table.json",
        "events.jsonl",
        "sell_intents.jsonl",
        "evidence/python.jsonl",
        "evidence/rust.jsonl",
        "evidence/diff.jsonl",
        "evidence/parity.json",
    },
    "sealed": {
        "strategy_artifact_v2.json",
        "source/spec.json",
        "source/ir.json",
        "source/config.json",
        "python/strategy.py",
        "rust/Cargo.toml",
        "rust/Cargo.lock",
        "rust/src/lib.rs",
        "build/engine.rlib",
        "evidence/build.json",
        "tick_table.json",
        "events.jsonl",
        "sell_intents.jsonl",
        "evidence/python.jsonl",
        "evidence/rust.jsonl",
        "evidence/diff.jsonl",
        "evidence/parity.json",
    },
}

_CANONICAL_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?"
    r"(?:Z|[+-]\d{2}:\d{2})$"
)
_WINDOWS_FORBIDDEN_CHARS = set('<>:"|?*')
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ArtifactV2Error(ValueError):
    """Fail-closed packaging/validation error bound to an SDD error code."""

    def __init__(
        self,
        reason: str,
        detail: str = "",
        *,
        code: str = "E09",
        stage: Optional[str] = None,
        path: Optional[str] = None,
    ) -> None:
        self.reason = reason
        self.detail = detail
        self.code = code
        self.stage = stage
        self.path = path
        message = f"{code}:{reason}"
        if stage:
            message += f"@{stage}"
        if path:
            message += f":{path}"
        if detail:
            message += f" ({detail})"
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "reason": self.reason,
            "detail": self.detail,
            "stage": self.stage,
            "path": self.path,
        }


class ExternalInputRequired(ArtifactV2Error):
    """A required original artifact must be supplied explicitly by the caller."""

    def __init__(self, reason: str, detail: str = "", *, code: str = "E01") -> None:
        super().__init__(reason, detail, code=code)


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256_hex(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.match(value))


def _require_sha256(value: Any, field_path: str) -> str:
    if not is_sha256_hex(value):
        raise ArtifactV2Error(
            "INVALID_SHA256",
            f"{field_path} must be lowercase 64-hex sha256",
            path=field_path,
        )
    return value


def validate_canonical_uuid(value: Any, field_path: str = "artifact_id") -> str:
    """Accept only canonical lowercase hyphenated UUID text (new package layer)."""

    if not isinstance(value, str) or not _CANONICAL_UUID_RE.match(value):
        raise ArtifactV2Error(
            "NON_CANONICAL_UUID",
            f"{field_path} must be a canonical lowercase UUID",
            path=field_path,
        )
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ArtifactV2Error(
            "NON_CANONICAL_UUID",
            f"{field_path} is not a valid UUID: {exc}",
            path=field_path,
        ) from exc
    if str(parsed) != value:
        raise ArtifactV2Error(
            "NON_CANONICAL_UUID",
            f"{field_path} is not in canonical form",
            path=field_path,
        )
    return value


def validate_rfc3339(value: Any, field_path: str = "created_at") -> str:
    if not isinstance(value, str) or not _RFC3339_RE.match(value):
        raise ArtifactV2Error(
            "INVALID_RFC3339", f"{field_path} must be RFC3339", path=field_path
        )
    probe = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = _dt.datetime.fromisoformat(probe)
    except ValueError as exc:
        raise ArtifactV2Error(
            "INVALID_RFC3339", f"{field_path} invalid datetime: {exc}", path=field_path
        ) from exc
    if parsed.tzinfo is None:
        raise ArtifactV2Error(
            "INVALID_RFC3339", f"{field_path} must carry a timezone", path=field_path
        )
    return value


def _is_link_or_reparse(path: Path) -> bool:
    """Detect symlinks and Windows reparse points (junctions) without following."""

    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(attrs and reparse_flag and (attrs & reparse_flag))


def validate_relative_path(rel: Any, *, allow_inputs: bool = True) -> str:
    """Validate a strict package-relative POSIX path; reject escape vectors."""

    if not isinstance(rel, str) or not rel:
        raise ArtifactV2Error("INVALID_PATH", "path must be a non-empty string")
    if rel != rel.strip():
        raise ArtifactV2Error(
            "INVALID_PATH", "path must not have leading/trailing whitespace"
        )
    if "\x00" in rel or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in rel):
        raise ArtifactV2Error("INVALID_PATH", "control characters are forbidden")
    if "\\" in rel:
        raise ArtifactV2Error("PATH_ESCAPE", "backslash path separators are forbidden")
    if rel.startswith("//"):
        raise ArtifactV2Error("PATH_ESCAPE", "UNC paths are forbidden")
    if rel.startswith("/"):
        raise ArtifactV2Error("PATH_ABSOLUTE", "absolute paths are forbidden")
    if re.match(r"^[A-Za-z]:", rel):
        raise ArtifactV2Error("PATH_ABSOLUTE", "drive-qualified paths are forbidden")
    if rel.startswith("~"):
        raise ArtifactV2Error("PATH_ESCAPE", "UNC/home paths are forbidden")
    segments = rel.split("/")
    for segment in segments:
        if not segment:
            raise ArtifactV2Error("INVALID_PATH", "empty path segment")
        if segment in (".", ".."):
            raise ArtifactV2Error("PATH_TRAVERSAL", "dot segments are forbidden")
        if segment.endswith(".") or segment.endswith(" "):
            raise ArtifactV2Error(
                "INVALID_PATH", "segments ending in dot/space are forbidden"
            )
        if any(ch in _WINDOWS_FORBIDDEN_CHARS for ch in segment):
            raise ArtifactV2Error(
                "INVALID_PATH", f"forbidden character in segment {segment!r}"
            )
        base = segment.split(".", 1)[0].upper()
        if base in _WINDOWS_RESERVED_NAMES:
            raise ArtifactV2Error(
                "INVALID_PATH", f"reserved device name {segment!r}"
            )
    if not allow_inputs and rel.startswith("inputs/"):
        raise ArtifactV2Error("PATH_NOT_ALLOWED", "inputs are not allowed here")
    return rel


def _path_allowed(rel: str) -> bool:
    if rel in ALLOWED_EXACT_PATHS:
        return True
    if rel.startswith("inputs/") and rel != "inputs/":
        # ``inputs/`` may be nested, but every segment was validated.
        return True
    return False


def _file_stage(rel: str) -> str:
    if rel in FILE_STAGE:
        return FILE_STAGE[rel]
    if rel.startswith("inputs/"):
        return "evidence"
    raise ArtifactV2Error("PATH_NOT_ALLOWED", f"path outside closed package catalog: {rel}")


def _collision_reason(left: str, right: str) -> str:
    if left == right:
        return "DUPLICATE_PATH"
    if left.casefold() == right.casefold():
        return "CASE_COLLISION"
    if unicodedata.normalize("NFC", left) == unicodedata.normalize("NFC", right):
        return "UNICODE_COLLISION"
    return "PATH_COLLISION"


def _collision_key(rel: str) -> str:
    return unicodedata.normalize("NFC", rel).casefold()


def _check_link_free_relative(root: Path, rel: str) -> None:
    """Ensure every existing component below ``root`` is a non-link directory."""

    current = root
    for segment in rel.split("/"):
        current = current / segment
        if _is_link_or_reparse(current):
            raise ArtifactV2Error(
                "SYMLINK_REJECTED",
                "symlink/junction/reparse point is forbidden in package",
                path=rel,
            )


def _ensure_contained(root: Path, rel: str) -> Path:
    """Return the contained child path, rejecting any lexical/resolved escape."""

    validate_relative_path(rel)
    _check_link_free_relative(root, rel)
    root_resolved = root.resolve()
    candidate = root.joinpath(*rel.split("/"))
    resolved = candidate.resolve(strict=False)
    try:
        inside = resolved == root_resolved or bool(
            resolved.is_relative_to(root_resolved)
        )
    except AttributeError:  # pragma: no cover - Python < 3.9 fallback
        inside = str(resolved).startswith(str(root_resolved) + os.sep)
    if not inside:
        raise ArtifactV2Error(
            "PATH_ESCAPE", "resolved path escapes package root", path=rel
        )
    return candidate


def _find_git_ancestor(path: Path) -> Optional[Path]:
    current = path.resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _ensure_external_location(package_dir: Path) -> None:
    git_root = _find_git_ancestor(package_dir)
    if git_root is not None:
        raise ArtifactV2Error(
            "PACKAGE_INSIDE_GIT_REPO",
            f"offline packages/evidence must live outside a Git repository ({git_root})",
        )


# ---------------------------------------------------------------------------
# Strict JSON / JSONL parsing (duplicate keys and non-finite numbers rejected)
# ---------------------------------------------------------------------------


def _reject_constant(token: str) -> Any:
    raise ArtifactV2Error("NON_FINITE_JSON", f"non-finite JSON number: {token}")


def _no_duplicate_pairs(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ArtifactV2Error("DUPLICATE_JSON_KEY", f"duplicate key {key!r}")
        result[key] = value
    return result


def parse_json_bytes(data: bytes, *, path_label: str) -> Any:
    if not data:
        raise ArtifactV2Error("EMPTY_FILE", "empty file", path=path_label)
    if data.startswith(b"\xef\xbb\xbf"):
        raise ArtifactV2Error(
            "BOM_REJECTED", "UTF-8 BOM is not allowed", path=path_label
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactV2Error(
            "INVALID_UTF8", f"invalid UTF-8: {exc}", path=path_label
        ) from exc
    try:
        value = json.loads(
            text,
            object_pairs_hook=_no_duplicate_pairs,
            parse_constant=_reject_constant,
        )
    except ArtifactV2Error:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise ArtifactV2Error(
            "INVALID_JSON", f"invalid JSON: {exc}", path=path_label
        ) from exc
    return value


def parse_jsonl_bytes(data: bytes, *, path_label: str) -> list[dict[str, Any]]:
    if not data:
        raise ArtifactV2Error("EMPTY_FILE", "empty JSONL file", path=path_label)
    if data.startswith(b"\xef\xbb\xbf"):
        raise ArtifactV2Error("BOM_REJECTED", "UTF-8 BOM is not allowed", path=path_label)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactV2Error(
            "INVALID_UTF8", f"invalid UTF-8: {exc}", path=path_label
        ) from exc
    if "\r" in text:
        raise ArtifactV2Error(
            "INVALID_JSONL", "JSONL must use LF line endings", path=path_label
        )
    if not text.endswith("\n"):
        raise ArtifactV2Error(
            "INVALID_JSONL", "JSONL must end with LF", path=path_label
        )
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.split("\n")[:-1], start=1):
        if not line:
            raise ArtifactV2Error(
                "INVALID_JSONL", f"blank line at {line_no}", path=path_label
            )
        obj = parse_json_bytes(line.encode("utf-8"), path_label=path_label)
        if not isinstance(obj, dict):
            raise ArtifactV2Error(
                "INVALID_JSONL", f"line {line_no} is not a JSON object", path=path_label
            )
        rows.append(obj)
    if not rows:
        raise ArtifactV2Error("EMPTY_FILE", "JSONL contains no rows", path=path_label)
    return rows


def _json_dumps_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Original-J compatibility layer (explicit external input, never bundled)
# ---------------------------------------------------------------------------


def _load_jsonschema_validator(schema: Mapping[str, Any]) -> Any:
    try:
        from jsonschema import Draft202012Validator  # type: ignore
    except ImportError as exc:  # fail closed, no fallback schema engine
        raise ExternalInputRequired(
            "J_SCHEMA_VALIDATOR_UNAVAILABLE",
            "jsonschema Draft202012Validator is required for original-J validation",
        ) from exc
    try:
        Draft202012Validator.check_schema(dict(schema))
    except Exception as exc:  # noqa: BLE001 - bubble as fail-closed error
        raise ArtifactV2Error(
            "J_SCHEMA_INVALID",
            f"external J schema is not valid Draft 2020-12: {exc}",
            code="E01",
        ) from exc
    return Draft202012Validator(dict(schema))


def load_external_j_schema(
    schema_path: Optional[os.PathLike | str] = None,
) -> tuple[dict[str, Any], str, Path]:
    """Load the original J schema only from an explicit external input.

    No copy is bundled in this repository or module.  The file's digest must
    always match the SHA-256 frozen in SDD v1.0.0; there is no override knob.
    """

    raw = schema_path if schema_path is not None else os.environ.get(J_SCHEMA_ENV)
    if not raw:
        raise ExternalInputRequired(
            "J_SCHEMA_EXTERNAL_INPUT_REQUIRED",
            "no legal local copy of J is bundled; pass explicit schema_path or set "
            f"{J_SCHEMA_ENV}",
        )
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = path.resolve()
    if not path.exists():
        raise ExternalInputRequired(
            "J_SCHEMA_EXTERNAL_INPUT_MISSING", f"external J schema not found: {path}"
        )
    if _is_link_or_reparse(path):
        raise ArtifactV2Error(
            "SYMLINK_REJECTED", "external J schema must be a regular file", code="E01"
        )
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ArtifactV2Error(
            "J_SCHEMA_EXTERNAL_INPUT_INVALID",
            "external J schema must be a regular file",
            code="E01",
        )
    data = path.read_bytes()
    if not data:
        raise ArtifactV2Error("EMPTY_FILE", "external J schema is empty", code="E01")
    digest = sha256_bytes(data)
    if digest != FROZEN_J_SCHEMA_SHA256:
        raise ArtifactV2Error(
            "J_SCHEMA_DIGEST_MISMATCH",
            f"external schema sha256 {digest} != frozen {FROZEN_J_SCHEMA_SHA256}",
            code="E01",
            path=str(path),
        )
    schema = parse_json_bytes(data, path_label=str(path))
    if not isinstance(schema, dict):
        raise ArtifactV2Error(
            "J_SCHEMA_INVALID", "J schema root must be a JSON object", code="E01"
        )
    return schema, digest, path


def validate_j_original(
    payload: Any,
    *,
    schema_path: Optional[os.PathLike | str] = None,
) -> dict[str, Any]:
    """Original-J compatibility layer: Draft 2020-12 full validation only.

    Deliberately does **not** apply the new-package canonical-UUID or strict
    sub-object whitelist tightening; existing golden fixtures are validated
    through this function and this function alone.
    """

    schema, digest, path = load_external_j_schema(schema_path)
    validator = _load_jsonschema_validator(schema)
    errors = sorted(
        validator.iter_errors(payload), key=lambda err: list(err.absolute_path)
    )
    if errors:
        details = "; ".join(
            f"{'/'.join(str(part) for part in err.absolute_path) or '$'}: {err.message}"
            for err in errors
        )
        raise ArtifactV2Error(
            "J_SCHEMA_VALIDATION_FAILED",
            details,
            code="E09",
            path=str(path),
        )
    return {
        "schema_sha256": digest,
        "schema_path": str(path),
        "validator": "jsonschema.Draft202012Validator",
    }


def validate_j_golden_fixtures(
    golden_dir: Optional[os.PathLike | str] = None,
    *,
    schema_path: Optional[os.PathLike | str] = None,
) -> dict[str, Any]:
    """Validate existing golden fixtures against the **original J layer only**.

    ``golden_dir`` may be a single ``.json`` file or a directory.  Only names
    matching ``strategy_artifact_v2*.json`` are selected; other JSON fixtures
    in a mixed directory are ignored.  An empty match set is rejected.
    The frozen-fingerprint original J schema and full Draft 2020-12 validation
    are still enforced through :func:`validate_j_original`.
    """

    raw = golden_dir if golden_dir is not None else os.environ.get(J_GOLDEN_DIR_ENV)
    if not raw:
        raise ExternalInputRequired(
            "J_GOLDEN_EXTERNAL_INPUT_REQUIRED",
            "existing golden fixtures are not bundled; pass explicit golden_dir or set "
            f"{J_GOLDEN_DIR_ENV}",
        )
    source = Path(raw).expanduser()
    if not source.is_absolute():
        source = source.resolve()
    if not source.exists():
        raise ExternalInputRequired(
            "J_GOLDEN_EXTERNAL_INPUT_MISSING",
            f"external golden path not found: {source}",
        )
    if _is_link_or_reparse(source):
        raise ArtifactV2Error(
            "SYMLINK_REJECTED",
            "golden input must not be a link",
            code="E01",
        )
    source_is_dir = source.is_dir()
    if source_is_dir:
        candidates = sorted(
            (
                item
                for item in source.iterdir()
                if fnmatch.fnmatchcase(item.name, GOLDEN_FILE_GLOB)
            ),
            key=lambda item: item.name,
        )
    elif source.is_file():
        candidates = [source]
    else:
        raise ArtifactV2Error(
            "GOLDEN_DIR_INVALID",
            "golden input must be a .json file or a real directory",
            code="E01",
        )
    fixture_files: list[Path] = []
    for item in candidates:
        if _is_link_or_reparse(item):
            raise ArtifactV2Error(
                "SYMLINK_REJECTED",
                f"golden fixture must not be a link: {item}",
                code="E01",
            )
        if not item.is_file():
            raise ArtifactV2Error(
                "GOLDEN_DIR_INVALID",
                f"golden match must be a regular file: {item}",
                code="E01",
            )
        if not fnmatch.fnmatchcase(item.name, GOLDEN_FILE_GLOB):
            continue
        fixture_files.append(item)
    if not fixture_files:
        raise ArtifactV2Error(
            "J_GOLDEN_NO_MATCH",
            f"no golden fixture matches {GOLDEN_FILE_GLOB} under {source}",
            code="E01",
            path=str(source),
        )
    results: list[dict[str, Any]] = []
    schema_digest: Optional[str] = None
    for fixture in fixture_files:
        payload = parse_json_bytes(fixture.read_bytes(), path_label=str(fixture))
        result = validate_j_original(
            payload,
            schema_path=schema_path,
        )
        schema_digest = result["schema_sha256"]
        results.append({"fixture": fixture.name, "passed": True})
    return {
        "schema_sha256": schema_digest,
        "golden_source": str(source),
        "golden_dir": str(source if source_is_dir else source.parent),
        "golden_pattern": GOLDEN_FILE_GLOB,
        "layer": "original-j-compatibility-only",
        "results": results,
    }


# ---------------------------------------------------------------------------
# New-package strict J layer (canonical UUID + sub-object whitelists)
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, path_label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ArtifactV2Error(
            "INVALID_TYPE", f"{path_label} must be a JSON object", path=path_label
        )
    return value


def _require_exact_keys(
    obj: Mapping[str, Any],
    *,
    required: Sequence[str],
    optional: Sequence[str] = (),
    path_label: str,
) -> None:
    required_set = set(required)
    allowed = required_set | set(optional)
    missing = sorted(required_set - set(obj))
    if missing:
        raise ArtifactV2Error(
            "MISSING_FIELD",
            f"{path_label} missing fields: {', '.join(missing)}",
            path=f"{path_label}.{missing[0]}",
        )
    extra = sorted(set(obj) - allowed)
    if extra:
        raise ArtifactV2Error(
            "EXTRA_FIELD",
            f"{path_label} contains forbidden fields: {', '.join(extra)}",
            path=f"{path_label}.{extra[0]}",
        )


def _require_nonempty_str(value: Any, path_label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ArtifactV2Error(
            "INVALID_VALUE", f"{path_label} must be a non-empty string", path=path_label
        )
    return value


def _require_bool(value: Any, path_label: str) -> bool:
    if not isinstance(value, bool):
        raise ArtifactV2Error(
            "INVALID_TYPE", f"{path_label} must be boolean", path=path_label
        )
    return value


def _require_int(value: Any, path_label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ArtifactV2Error(
            "INVALID_TYPE",
            f"{path_label} must be an integer >= {minimum}",
            path=path_label,
        )
    return value


def _validate_python_artifact(obj: Any, path_label: str = "python_artifact") -> dict[str, Any]:
    mapping = _require_mapping(obj, path_label)
    _require_exact_keys(
        mapping, required=("path", "sha256"), path_label=path_label
    )
    rel = validate_relative_path(mapping["path"])
    if rel != _PYTHON_REF_PATH:
        raise ArtifactV2Error(
            "ARTIFACT_PATH_NOT_ALLOWED",
            f"{path_label}.path must be {_PYTHON_REF_PATH}",
            path=f"{path_label}.path",
        )
    _require_sha256(mapping["sha256"], f"{path_label}.sha256")
    return dict(mapping)


def _validate_rust_artifact(obj: Any, path_label: str = "rust_artifact") -> dict[str, Any]:
    mapping = _require_mapping(obj, path_label)
    _require_exact_keys(
        mapping,
        required=("path", "sha256", "status"),
        path_label=path_label,
    )
    rel = validate_relative_path(mapping["path"])
    if rel != _RUST_REF_PATH:
        raise ArtifactV2Error(
            "ARTIFACT_PATH_NOT_ALLOWED",
            f"{path_label}.path must be {_RUST_REF_PATH}",
            path=f"{path_label}.path",
        )
    _require_sha256(mapping["sha256"], f"{path_label}.sha256")
    status = mapping["status"]
    if status not in RUST_STATUSES:
        raise ArtifactV2Error(
            "INVALID_RUST_STATUS",
            f"{path_label}.status must be one of {RUST_STATUSES}",
            path=f"{path_label}.status",
        )
    if status == "pending":
        raise ArtifactV2Error(
            "RUST_PENDING_REF_MUST_BE_OMITTED",
            "a pending build must omit the entire rust_artifact reference",
            path=path_label,
        )
    return dict(mapping)


def validate_new_artifact_document(payload: Any) -> dict[str, Any]:
    """Strict new-package layer for ``strategy_artifact_v2.json``.

    This is layered *on top of* (not mixed into) the original-J compatibility
    layer.  It tightens UUID, requires config_version/created_at, rejects extra
    keys in the top level and in both artifact sub-objects, and confirms the
    closed path layout.
    """

    obj = _require_mapping(payload, "strategy_artifact_v2")
    _require_exact_keys(
        obj,
        required=(
            "artifact_id",
            "name",
            "contracts_version",
            "gate_status",
            "python_artifact",
            "config_version",
            "created_at",
        ),
        optional=("rust_artifact",),
        path_label="strategy_artifact_v2",
    )
    validate_canonical_uuid(obj["artifact_id"], "strategy_artifact_v2.artifact_id")
    _require_nonempty_str(obj["name"], "strategy_artifact_v2.name")
    if obj["contracts_version"] != CONTRACTS_VERSION:
        raise ArtifactV2Error(
            "UNSUPPORTED_CONTRACTS_VERSION",
            f"contracts_version must be {CONTRACTS_VERSION}",
            path="strategy_artifact_v2.contracts_version",
        )
    if obj["gate_status"] not in GATE_STATUSES:
        raise ArtifactV2Error(
            "INVALID_GATE_STATUS",
            f"gate_status must be one of {GATE_STATUSES}",
            path="strategy_artifact_v2.gate_status",
        )
    _require_nonempty_str(obj["config_version"], "strategy_artifact_v2.config_version")
    validate_rfc3339(obj["created_at"], "strategy_artifact_v2.created_at")
    _validate_python_artifact(obj["python_artifact"])
    if "rust_artifact" in obj:
        _validate_rust_artifact(obj["rust_artifact"])
    return dict(obj)


# ---------------------------------------------------------------------------
# Manifest document validation (structure, hashes, gate state)
# ---------------------------------------------------------------------------


def _validate_approval_evidence(
    entries: Any, *, path_label: str = "protocol.gate.approval_evidence"
) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        raise ArtifactV2Error(
            "INVALID_TYPE", f"{path_label} must be a list", path=path_label
        )
    validated: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        label = f"{path_label}[{index}]"
        mapping = _require_mapping(entry, label)
        _require_exact_keys(
            mapping,
            required=("kind", "receipt_id", "sha256"),
            optional=("path",),
            path_label=label,
        )
        _require_nonempty_str(mapping["kind"], f"{label}.kind")
        _require_nonempty_str(mapping["receipt_id"], f"{label}.receipt_id")
        _require_sha256(mapping["sha256"], f"{label}.sha256")
        if "path" in mapping:
            rel = validate_relative_path(mapping["path"])
            if not _path_allowed(rel):
                raise ArtifactV2Error(
                    "PATH_NOT_ALLOWED",
                    f"{label}.path outside package catalog: {rel}",
                    path=f"{label}.path",
                )
        validated.append(dict(mapping))
    return validated


def _validate_bypass_approval(obj: Any) -> Optional[dict[str, Any]]:
    if obj is None:
        return None
    mapping = _require_mapping(obj, "protocol.gate.bypass_approval")
    _require_exact_keys(
        mapping,
        required=("approved", "approved_by", "reference", "scope", "approval_sha256"),
        path_label="protocol.gate.bypass_approval",
    )
    if _require_bool(mapping["approved"], "bypass_approval.approved") is not True:
        raise ArtifactV2Error(
            "BYPASS_APPROVAL_REQUIRED",
            "bypass_approval.approved must be true",
            path="bypass_approval.approved",
        )
    _require_nonempty_str(mapping["approved_by"], "bypass_approval.approved_by")
    _require_nonempty_str(mapping["reference"], "bypass_approval.reference")
    if mapping["scope"] != "paper":
        raise ArtifactV2Error(
            "BYPASS_SCOPE_FORBIDDEN",
            "BYPASS may only target a separately approved paper experiment",
            path="bypass_approval.scope",
            code="E09",
        )
    _require_sha256(mapping["approval_sha256"], "bypass_approval.approval_sha256")
    return dict(mapping)


def _validate_gate(manifest: Mapping[str, Any]) -> dict[str, Any]:
    gate = _require_mapping(manifest["gate"], "protocol.gate")
    _require_exact_keys(
        gate,
        required=(
            "source",
            "r5_status",
            "r6_status",
            "conversion_approved",
            "approval_evidence",
            "bypass_approval",
        ),
        path_label="protocol.gate",
    )
    _require_nonempty_str(gate["source"], "protocol.gate.source")
    for field_name in ("r5_status", "r6_status"):
        if gate[field_name] not in GATE_DECISION_STATUSES:
            raise ArtifactV2Error(
                "INVALID_GATE_DECISION",
                f"gate.{field_name} must be one of {GATE_DECISION_STATUSES}",
                path=f"protocol.gate.{field_name}",
            )
    conversion_approved = _require_bool(
        gate["conversion_approved"], "protocol.gate.conversion_approved"
    )
    evidence = _validate_approval_evidence(gate["approval_evidence"])
    bypass_approval = _validate_bypass_approval(gate["bypass_approval"])

    gate_status = manifest["gate_status"]
    gate_bypassed = manifest["gate_bypassed"]
    kinds = {item["kind"] for item in evidence}

    if gate_status == "PASS":
        if gate_bypassed is not False:
            raise ArtifactV2Error(
                "BYPASS_STATE_CONTRADICTION",
                "gate_status=PASS requires gate_bypassed=false",
                path="protocol.gate_bypassed",
            )
        if bypass_approval is not None:
            raise ArtifactV2Error(
                "BYPASS_STATE_CONTRADICTION",
                "gate_status=PASS must not carry bypass_approval",
                path="protocol.gate.bypass_approval",
            )
        if gate["r5_status"] != "PASS" or gate["r6_status"] != "PASS":
            raise ArtifactV2Error(
                "GATE_APPROVAL_INCOMPLETE",
                "gate_status=PASS requires R5 PASS and R6 PASS",
                path="protocol.gate.r5_status",
            )
        if conversion_approved is not True:
            raise ArtifactV2Error(
                "GATE_APPROVAL_INCOMPLETE",
                "gate_status=PASS requires conversion_approved=true",
                path="protocol.gate.conversion_approved",
            )
        missing_kinds = {"r5", "r6", "conversion"} - kinds
        if missing_kinds:
            raise ArtifactV2Error(
                "GATE_APPROVAL_EVIDENCE_MISSING",
                "gate_status=PASS missing approval evidence kinds: "
                + ", ".join(sorted(missing_kinds)),
                path="protocol.gate.approval_evidence",
            )
    elif gate_status == "PENDING":
        if gate_bypassed is not False:
            raise ArtifactV2Error(
                "BYPASS_STATE_CONTRADICTION",
                "gate_status=PENDING requires gate_bypassed=false",
                path="protocol.gate_bypassed",
            )
        if bypass_approval is not None:
            raise ArtifactV2Error(
                "BYPASS_STATE_CONTRADICTION",
                "gate_status=PENDING must not carry bypass_approval",
                path="protocol.gate.bypass_approval",
            )
        if conversion_approved is not False:
            raise ArtifactV2Error(
                "GATE_APPROVAL_INCOMPLETE",
                "gate_status=PENDING must not claim conversion_approved=true",
                path="protocol.gate.conversion_approved",
            )
    else:  # BYPASS
        if gate_bypassed is not True:
            raise ArtifactV2Error(
                "BYPASS_STATE_CONTRADICTION",
                "gate_status=BYPASS requires gate_bypassed=true",
                path="protocol.gate_bypassed",
            )
        if bypass_approval is None:
            raise ArtifactV2Error(
                "BYPASS_APPROVAL_REQUIRED",
                "gate_status=BYPASS requires a separate bypass approval receipt",
                path="protocol.gate.bypass_approval",
            )
        if conversion_approved is not True:
            raise ArtifactV2Error(
                "BYPASS_APPROVAL_REQUIRED",
                "gate_status=BYPASS requires conversion_approved=true",
                path="protocol.gate.conversion_approved",
            )
        bypass_evidence = [
            item
            for item in evidence
            if item["kind"] == "bypass"
            and item["sha256"] == bypass_approval["approval_sha256"]
        ]
        if not bypass_evidence:
            raise ArtifactV2Error(
                "BYPASS_APPROVAL_EVIDENCE_MISSING",
                "gate_status=BYPASS requires approval_evidence kind=bypass matching "
                "bypass_approval.approval_sha256",
                path="protocol.gate.approval_evidence",
            )

    return {
        "source": gate["source"],
        "r5_status": gate["r5_status"],
        "r6_status": gate["r6_status"],
        "conversion_approved": conversion_approved,
        "approval_evidence": evidence,
        "bypass_approval": bypass_approval,
    }


def _validate_strategy_mapping(obj: Any) -> dict[str, Any]:
    mapping = _require_mapping(obj, "protocol.strategy_config_mapping")
    _require_exact_keys(
        mapping,
        required=(
            "artifact_id",
            "strategy_id",
            "strategy_version",
            "config_version",
            "capital_key",
            "prefix",
            "spec_sha256",
            "ir_sha256",
            "config_sha256",
        ),
        path_label="protocol.strategy_config_mapping",
    )
    validate_canonical_uuid(
        mapping["artifact_id"], "strategy_config_mapping.artifact_id"
    )
    strategy_id = _require_nonempty_str(
        mapping["strategy_id"], "strategy_config_mapping.strategy_id"
    )
    _require_nonempty_str(
        mapping["strategy_version"], "strategy_config_mapping.strategy_version"
    )
    _require_nonempty_str(
        mapping["config_version"], "strategy_config_mapping.config_version"
    )
    capital_key = _require_nonempty_str(
        mapping["capital_key"], "strategy_config_mapping.capital_key"
    )
    if capital_key != strategy_id:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "capital_key must equal strategy_id",
            path="strategy_config_mapping.capital_key",
        )
    expected_prefix = "b_" + sha256_bytes(strategy_id.encode("utf-8"))
    if mapping["prefix"] != expected_prefix:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "prefix must be b_ + lowercase sha256(strategy_id UTF-8)",
            path="strategy_config_mapping.prefix",
        )
    for field_name in ("spec_sha256", "ir_sha256", "config_sha256"):
        _require_sha256(
            mapping[field_name], f"strategy_config_mapping.{field_name}"
        )
    return dict(mapping)


def _validate_string_map(
    obj: Any,
    *,
    required_keys: Sequence[str],
    path_label: str,
    enforce_whitelist: bool = False,
) -> dict[str, Any]:
    mapping = _require_mapping(obj, path_label)
    if enforce_whitelist:
        _require_exact_keys(
            mapping,
            required=required_keys,
            optional=(),
            path_label=path_label,
        )
    else:
        missing = [key for key in required_keys if key not in mapping]
        if missing:
            raise ArtifactV2Error(
                "MISSING_FIELD",
                f"{path_label} missing fields: {', '.join(missing)}",
                path=f"{path_label}.{missing[0]}",
            )
    if not mapping:
        raise ArtifactV2Error(
            "MISSING_FIELD", f"{path_label} must not be empty", path=path_label
        )
    for key, value in mapping.items():
        _require_nonempty_str(value, f"{path_label}.{key}")
    return dict(mapping)


def _validate_fixture(
    obj: Any, *, required_now: bool, stage: str
) -> Optional[dict[str, Any]]:
    if obj is None:
        if required_now:
            raise ArtifactV2Error(
                "MISSING_FIELD",
                "fixture is required at evidence/sealed stage",
                path="protocol.fixture",
            )
        return None
    if not required_now:
        raise ArtifactV2Error(
            "STAGE_CONTRADICTION",
            f"fixture must be null at stage {stage!r}",
            path="protocol.fixture",
            stage=stage,
        )
    mapping = _require_mapping(obj, "protocol.fixture")
    _require_exact_keys(
        mapping,
        required=("fixture_hash", "days", "years", "path"),
        optional=("description",),
        path_label="protocol.fixture",
    )
    _require_sha256(mapping["fixture_hash"], "fixture.fixture_hash")
    _require_int(mapping["days"], "fixture.days", minimum=252)
    _require_int(mapping["years"], "fixture.years", minimum=2)
    path_value = validate_relative_path(mapping["path"])
    if path_value != "inputs" and not path_value.startswith("inputs/"):
        raise ArtifactV2Error(
            "FIXTURE_PATH_NOT_ALLOWED",
            "fixture.path must be 'inputs' or a file under inputs/",
            path="protocol.fixture.path",
        )
    if "description" in mapping:
        _require_nonempty_str(mapping["description"], "fixture.description")
    return dict(mapping)


def _validate_calendar(
    obj: Any, *, required_now: bool, stage: str
) -> Optional[dict[str, Any]]:
    if obj is None:
        if required_now:
            raise ArtifactV2Error(
                "MISSING_FIELD",
                "calendar is required at evidence/sealed stage",
                path="protocol.calendar",
            )
        return None
    if not required_now:
        raise ArtifactV2Error(
            "STAGE_CONTRADICTION",
            f"calendar must be null at stage {stage!r}",
            path="protocol.calendar",
            stage=stage,
        )
    mapping = _require_mapping(obj, "protocol.calendar")
    _require_exact_keys(
        mapping,
        required=("calendar_id", "sha256", "source"),
        optional=("path",),
        path_label="protocol.calendar",
    )
    _require_nonempty_str(mapping["calendar_id"], "calendar.calendar_id")
    _require_nonempty_str(mapping["source"], "calendar.source")
    _require_sha256(mapping["sha256"], "calendar.sha256")
    if "path" in mapping:
        rel = validate_relative_path(mapping["path"])
        if not _path_allowed(rel):
            raise ArtifactV2Error(
                "PATH_NOT_ALLOWED", "calendar.path outside package catalog", path="calendar.path"
            )
    return dict(mapping)


def _validate_tick_table(
    obj: Any, *, required_now: bool, stage: str
) -> Optional[dict[str, Any]]:
    if obj is None:
        if required_now:
            raise ArtifactV2Error(
                "MISSING_FIELD",
                "tick_table is required at evidence/sealed stage",
                path="protocol.tick_table",
            )
        return None
    if not required_now:
        raise ArtifactV2Error(
            "STAGE_CONTRADICTION",
            f"tick_table must be null at stage {stage!r}",
            path="protocol.tick_table",
            stage=stage,
        )
    mapping = _require_mapping(obj, "protocol.tick_table")
    _require_exact_keys(
        mapping,
        required=("path", "sha256"),
        path_label="protocol.tick_table",
    )
    if mapping["path"] != _TICK_TABLE_PATH:
        raise ArtifactV2Error(
            "TICK_TABLE_PATH_INVALID",
            f"tick_table.path must be {_TICK_TABLE_PATH}",
            path="protocol.tick_table.path",
        )
    _require_sha256(mapping["sha256"], "tick_table.sha256")
    return dict(mapping)


def _contract_lock_hash(version: str = CONTRACTS_VERSION, schema_sha: str = FROZEN_J_SCHEMA_SHA256) -> str:
    payload = (
        json.dumps(
            {"contracts_version": version, "j_schema_sha256": schema_sha},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")
    return sha256_bytes(payload)


def _validate_hashes(manifest: Mapping[str, Any]) -> dict[str, Any]:
    hashes = _require_mapping(manifest["hashes"], "protocol.hashes")
    _require_exact_keys(
        hashes,
        required=(
            "trading_core_commit",
            "strategy_artifact",
            "contracts_version",
            "execution_binary",
        ),
        optional=("environments",),
        path_label="protocol.hashes",
    )
    commit = hashes["trading_core_commit"]
    if not isinstance(commit, str) or not _COMMIT_RE.match(commit):
        raise ArtifactV2Error(
            "INVALID_COMMIT_LOCK",
            "trading_core_commit must be a 7..64 hex commit identifier",
            path="protocol.hashes.trading_core_commit",
        )
    _require_sha256(hashes["strategy_artifact"], "hashes.strategy_artifact")
    contract = _require_mapping(hashes["contracts_version"], "protocol.hashes.contracts_version")
    _require_exact_keys(
        contract,
        required=("version", "j_schema_sha256"),
        path_label="protocol.hashes.contracts_version",
    )
    if contract["version"] != CONTRACTS_VERSION:
        raise ArtifactV2Error(
            "CONTRACT_LOCK_MISMATCH",
            f"contracts_version lock must be {CONTRACTS_VERSION}",
            path="protocol.hashes.contracts_version.version",
        )
    if contract["j_schema_sha256"] != FROZEN_J_SCHEMA_SHA256:
        raise ArtifactV2Error(
            "CONTRACT_LOCK_MISMATCH",
            "j_schema_sha256 lock must equal the frozen J original SHA-256",
            path="protocol.hashes.contracts_version.j_schema_sha256",
        )
    execution_binary = hashes["execution_binary"]
    if execution_binary is not None:
        _require_sha256(execution_binary, "hashes.execution_binary")

    if manifest["shadow_status"] == "NOT_RUN" and execution_binary is not None:
        pass  # binary locked but shadow not run yet is allowed, promotion still blocked
    if execution_binary is None and manifest["shadow_status"] != "NOT_RUN":
        raise ArtifactV2Error(
            "SHADOW_CONTRADICTION",
            "execution_binary=null requires shadow_status=NOT_RUN",
            path="protocol.shadow_status",
        )
    if execution_binary is not None and manifest["shadow_status"] == "PASS":
        # explicit invariant: PASS shadow must be backed by a binary lock
        pass

    environments = hashes.get("environments")
    if environments is not None:
        env_map = _require_mapping(environments, "protocol.hashes.environments")
        if not env_map:
            raise ArtifactV2Error(
                "MISSING_FIELD",
                "hashes.environments must not be an empty object",
                path="protocol.hashes.environments",
            )
        expected_contract = {
            "contracts_version": CONTRACTS_VERSION,
            "j_schema_sha256": FROZEN_J_SCHEMA_SHA256,
        }
        for env_name, env_value in env_map.items():
            _require_nonempty_str(env_name, "hashes.environments.<name>")
            env_obj = _require_mapping(
                env_value, f"protocol.hashes.environments.{env_name}"
            )
            _require_exact_keys(
                env_obj,
                required=("contracts_version", "j_schema_sha256"),
                path_label=f"protocol.hashes.environments.{env_name}",
            )
            if env_obj != expected_contract:
                raise ArtifactV2Error(
                    "CONTRACT_LOCK_MISMATCH",
                    f"environment {env_name} does not lock the same contract hash",
                    path=f"protocol.hashes.environments.{env_name}",
                )
    return {
        "trading_core_commit": commit,
        "strategy_artifact": hashes["strategy_artifact"],
        "contracts_version": dict(contract),
        "execution_binary": execution_binary,
        "environments": copy.deepcopy(environments) if environments is not None else None,
    }


def _validate_file_entries(entries: Any) -> list[dict[str, Any]]:
    if not isinstance(entries, list) or not entries:
        raise ArtifactV2Error(
            "MISSING_FIELD", "files must be a non-empty list", path="protocol.files"
        )
    seen_keys: dict[str, str] = {}
    validated: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        label = f"protocol.files[{index}]"
        mapping = _require_mapping(entry, label)
        _require_exact_keys(
            mapping, required=("path", "size", "sha256"), path_label=label
        )
        rel = validate_relative_path(mapping["path"])
        if rel == MANIFEST_FILENAME:
            raise ArtifactV2Error(
                "MANIFEST_SELF_LISTED",
                "manifest.json must not list itself; outer receipt locks its digest",
                path=label,
            )
        if not _path_allowed(rel):
            raise ArtifactV2Error(
                "PATH_NOT_ALLOWED", f"path outside closed package catalog: {rel}", path=rel
            )
        size = _require_int(mapping["size"], f"{label}.size", minimum=0)
        if size == 0:
            raise ArtifactV2Error(
                "EMPTY_FILE", "empty files are forbidden", path=rel
            )
        _require_sha256(mapping["sha256"], f"{label}.sha256")
        key = _collision_key(rel)
        if key in seen_keys:
            existing = seen_keys[key]
            raise ArtifactV2Error(
                _collision_reason(existing, rel),
                f"manifest path collides with {existing!r}",
                path=rel,
            )
        seen_keys[key] = rel
        validated.append({"path": rel, "size": size, "sha256": mapping["sha256"]})
    return validated


def validate_manifest_document(manifest: Any) -> dict[str, Any]:
    """Validate manifest structure, gate provenance, four locks and state rules."""

    obj = _require_mapping(manifest, "manifest")
    _require_exact_keys(
        obj,
        required=(
            "manifest_version",
            "phase",
            "usage",
            "stage",
            "artifact_id",
            "run_id",
            "gate_bypassed",
            "gate_status",
            "gate",
            "shadow_status",
            "strategy_config_mapping",
            "source_versions",
            "toolchain",
            "algorithm",
            "fixture",
            "calendar",
            "tick_table",
            "files",
            "hashes",
        ),
        path_label="manifest",
    )
    if obj["manifest_version"] != MANIFEST_VERSION:
        raise ArtifactV2Error(
            "UNSUPPORTED_MANIFEST_VERSION",
            f"manifest_version must be {MANIFEST_VERSION}",
            path="manifest.manifest_version",
        )
    if obj["phase"] != "phase1":
        raise ArtifactV2Error(
            "UNSUPPORTED_PHASE",
            "this validator only accepts phase1 offline packages",
            path="manifest.phase",
        )
    if obj["usage"] != "offline-only":
        raise ArtifactV2Error(
            "USAGE_NOT_OFFLINE_ONLY",
            "usage must be offline-only",
            path="manifest.usage",
        )
    stage = obj["stage"]
    if stage not in STAGES:
        raise ArtifactV2Error(
            "INVALID_STAGE",
            f"stage must be one of {STAGES}",
            path="manifest.stage",
        )
    validate_canonical_uuid(obj["artifact_id"], "manifest.artifact_id")
    run_id = obj["run_id"]
    if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
        raise ArtifactV2Error(
            "INVALID_RUN_ID",
            "run_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
            path="manifest.run_id",
        )
    gate_bypassed = _require_bool(obj["gate_bypassed"], "manifest.gate_bypassed")
    gate_status = obj["gate_status"]
    if gate_status not in GATE_STATUSES:
        raise ArtifactV2Error(
            "INVALID_GATE_STATUS",
            f"gate_status must be one of {GATE_STATUSES}",
            path="manifest.gate_status",
        )
    if gate_status == "BYPASS" and gate_bypassed is not True:
        raise ArtifactV2Error(
            "BYPASS_STATE_CONTRADICTION",
            "gate_status=BYPASS requires gate_bypassed=true",
            path="manifest.gate_bypassed",
        )
    if gate_status != "BYPASS" and gate_bypassed is not False:
        raise ArtifactV2Error(
            "BYPASS_STATE_CONTRADICTION",
            "gate_bypassed must be false unless gate_status=BYPASS",
            path="manifest.gate_bypassed",
        )
    if obj["shadow_status"] not in SHADOW_STATUSES:
        raise ArtifactV2Error(
            "INVALID_SHADOW_STATUS",
            f"shadow_status must be one of {SHADOW_STATUSES}",
            path="manifest.shadow_status",
        )
    gate = _validate_gate(obj)
    mapping = _validate_strategy_mapping(obj["strategy_config_mapping"])
    if mapping["artifact_id"] != obj["artifact_id"]:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "strategy_config_mapping.artifact_id differs from manifest artifact_id",
            path="manifest.strategy_config_mapping.artifact_id",
        )
    source_versions = _validate_string_map(
        obj["source_versions"],
        required_keys=("quantstudio_commit", "strategy_spec_version", "strategy_ir_version"),
        path_label="protocol.source_versions",
    )
    if not _COMMIT_RE.match(source_versions["quantstudio_commit"]):
        raise ArtifactV2Error(
            "INVALID_COMMIT_LOCK",
            "source_versions.quantstudio_commit must be a hex commit identifier",
            path="protocol.source_versions.quantstudio_commit",
        )
    toolchain = _validate_string_map(
        obj["toolchain"],
        required_keys=("python", "packaging"),
        path_label="protocol.toolchain",
    )
    algorithm = _validate_string_map(
        obj["algorithm"],
        required_keys=("adjustment", "signal_clock", "rounding"),
        path_label="protocol.algorithm",
    )
    if algorithm["adjustment"] != "same-source-pre":
        raise ArtifactV2Error(
            "ALGORITHM_MISMATCH",
            "algorithm.adjustment must be same-source-pre",
            path="protocol.algorithm.adjustment",
        )
    required_now = stage in ("evidence", "sealed")
    fixture = _validate_fixture(
        obj["fixture"], required_now=required_now, stage=stage
    )
    calendar = _validate_calendar(
        obj["calendar"], required_now=required_now, stage=stage
    )
    tick_table = _validate_tick_table(
        obj["tick_table"], required_now=required_now, stage=stage
    )
    files = _validate_file_entries(obj["files"])
    hashes = _validate_hashes(obj)
    return {
        "manifest_version": MANIFEST_VERSION,
        "phase": obj["phase"],
        "usage": obj["usage"],
        "stage": stage,
        "artifact_id": obj["artifact_id"],
        "run_id": run_id,
        "gate_bypassed": gate_bypassed,
        "gate_status": gate_status,
        "gate": gate,
        "shadow_status": obj["shadow_status"],
        "strategy_config_mapping": mapping,
        "source_versions": source_versions,
        "toolchain": toolchain,
        "algorithm": algorithm,
        "fixture": fixture,
        "calendar": calendar,
        "tick_table": tick_table,
        "files": files,
        "hashes": hashes,
    }


# ---------------------------------------------------------------------------
# Package validation report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PackageValidationReport:
    package_dir: str
    artifact_id: str
    run_id: str
    stage: str
    gate_status: str
    gate_bypassed: bool
    shadow_status: str
    rust_status: Optional[str]
    manifest_sha256: str
    file_count: int
    file_digests: dict[str, str] = field(default_factory=dict)
    j_schema_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_dir": self.package_dir,
            "artifact_id": self.artifact_id,
            "run_id": self.run_id,
            "stage": self.stage,
            "gate_status": self.gate_status,
            "gate_bypassed": self.gate_bypassed,
            "shadow_status": self.shadow_status,
            "rust_status": self.rust_status,
            "manifest_sha256": self.manifest_sha256,
            "file_count": self.file_count,
            "file_digests": dict(self.file_digests),
            "j_schema_sha256": self.j_schema_sha256,
        }


def _scan_tree(package_dir: Path) -> dict[str, int]:
    """Walk a package without following links; reject links, links in dirs, collisions."""

    if _is_link_or_reparse(package_dir):
        raise ArtifactV2Error("SYMLINK_REJECTED", "package directory is a link")
    try:
        dir_stat = os.lstat(package_dir)
    except FileNotFoundError as exc:
        raise ArtifactV2Error(
            "PACKAGE_NOT_FOUND", f"package directory not found: {package_dir}"
        ) from exc
    if not stat.S_ISDIR(dir_stat.st_mode):
        raise ArtifactV2Error("PACKAGE_NOT_DIRECTORY", "package path is not a directory")

    files: dict[str, int] = {}
    keys: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(package_dir, topdown=True, followlinks=False):
        current = Path(dirpath)
        for dirname in list(dirnames):
            candidate = current / dirname
            rel_dir = candidate.relative_to(package_dir).as_posix()
            validate_relative_path(rel_dir)
            if _is_link_or_reparse(candidate):
                raise ArtifactV2Error(
                    "SYMLINK_REJECTED",
                    "symlink/junction directory is forbidden in package",
                    path=rel_dir,
                )
            try:
                dstat = os.lstat(candidate)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(dstat.st_mode):
                raise ArtifactV2Error(
                    "NON_REGULAR_FILE",
                    "unexpected non-directory in package tree",
                    path=rel_dir,
                )
        for filename in filenames:
            path = current / filename
            rel = path.relative_to(package_dir).as_posix()
            validate_relative_path(rel)
            if _is_link_or_reparse(path):
                raise ArtifactV2Error(
                    "SYMLINK_REJECTED",
                    "symlink/junction/reparse file is forbidden in package",
                    path=rel,
                )
            try:
                fstat = os.lstat(path)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(fstat.st_mode):
                raise ArtifactV2Error(
                    "NON_REGULAR_FILE",
                    "non-regular file is forbidden in package",
                    path=rel,
                )
            key = _collision_key(rel)
            if key in keys:
                raise ArtifactV2Error(
                    _collision_reason(keys[key], rel),
                    f"filesystem path collides with {keys[key]!r}",
                    path=rel,
                )
            keys[key] = rel
            files[rel] = fstat.st_size
    return files


def _read_regular_file(package_dir: Path, rel: str) -> tuple[Path, bytes]:
    path = _ensure_contained(package_dir, rel)
    if not path.exists():
        raise ArtifactV2Error("MISSING_FILE", "listed file is missing", path=rel)
    if _is_link_or_reparse(path):
        raise ArtifactV2Error("SYMLINK_REJECTED", "file is a link", path=rel)
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ArtifactV2Error("NON_REGULAR_FILE", "path is not a regular file", path=rel)
    data = path.read_bytes()
    if not data:
        raise ArtifactV2Error("EMPTY_FILE", "empty files are forbidden", path=rel)
    return path, data


# ---------------------------------------------------------------------------
# Main independent package validator
# ---------------------------------------------------------------------------


def validate_package(
    package_dir: os.PathLike | str,
    *,
    j_schema_path: Optional[os.PathLike | str] = None,
    expected_stage: Optional[str] = None,
    enforce_layout: bool = True,
) -> PackageValidationReport:
    """Re-verify every byte, dual reference, manifest lock and state stage.

    Raises :class:`ArtifactV2Error` on the first failure in the SDD order
    (entry/manifest -> files/paths -> artifact -> build/parity state -> gate).
    The frozen-digest original J schema and full Draft 2020-12 validation are
    unconditionally required; missing input, digest mismatch or missing
    validator all fail closed.  There is no gap/skip/override path.
    """

    root = Path(package_dir)
    if not root.is_absolute():
        root = root.resolve()
    _ensure_external_location(root)
    if _is_link_or_reparse(root):
        raise ArtifactV2Error("SYMLINK_REJECTED", "package root is a link")
    if not root.exists():
        raise ArtifactV2Error("PACKAGE_NOT_FOUND", f"package not found: {root}")
    if not root.is_dir():
        raise ArtifactV2Error("PACKAGE_NOT_DIRECTORY", "package path is not a directory")

    # 1) Manifest first, strict JSON and strict whitelist.
    manifest_path = root / MANIFEST_FILENAME
    if _is_link_or_reparse(manifest_path):
        raise ArtifactV2Error("SYMLINK_REJECTED", "manifest.json is a link", path=MANIFEST_FILENAME)
    if not manifest_path.exists():
        raise ArtifactV2Error("MANIFEST_MISSING", "manifest.json is missing", path=MANIFEST_FILENAME)
    manifest_bytes = manifest_path.read_bytes()
    if not manifest_bytes:
        raise ArtifactV2Error("EMPTY_FILE", "manifest.json is empty", path=MANIFEST_FILENAME)
    manifest_sha = sha256_bytes(manifest_bytes)
    manifest = validate_manifest_document(
        parse_json_bytes(manifest_bytes, path_label=MANIFEST_FILENAME)
    )

    # 2) Layout binding: <artifact_id>/<run_id>/.
    if enforce_layout:
        if root.name != manifest["run_id"]:
            raise ArtifactV2Error(
                "LAYOUT_MISMATCH",
                f"package directory name must equal run_id {manifest['run_id']!r}",
            )
        if root.parent.name != manifest["artifact_id"]:
            raise ArtifactV2Error(
                "LAYOUT_MISMATCH",
                f"package parent name must equal artifact_id {manifest['artifact_id']!r}",
            )
    if expected_stage is not None:
        if expected_stage not in STAGES:
            raise ArtifactV2Error("INVALID_STAGE", f"unknown expected_stage {expected_stage!r}")
        if manifest["stage"] != expected_stage:
            raise ArtifactV2Error(
                "STAGE_MISMATCH",
                f"manifest stage is {manifest['stage']!r}, expected {expected_stage!r}",
                path="manifest.stage",
            )

    # 3) Actual tree scan: reject links, collisions, unsafe names.
    actual_files = _scan_tree(root)
    if MANIFEST_FILENAME not in actual_files:
        raise ArtifactV2Error("MANIFEST_MISSING", "manifest.json is missing", path=MANIFEST_FILENAME)
    actual_without_manifest = {k: v for k, v in actual_files.items() if k != MANIFEST_FILENAME}

    listed = {entry["path"]: entry for entry in manifest["files"]}
    if MANIFEST_FILENAME in listed:
        raise ArtifactV2Error(
            "MANIFEST_SELF_LISTED",
            "manifest.json must not list itself",
            path=MANIFEST_FILENAME,
        )

    # 4) File catalog + stage ordering + omission + byte verification.
    stage_rank = _STAGE_RANK[manifest["stage"]]
    for rel in listed:
        if not _path_allowed(rel):
            raise ArtifactV2Error(
                "PATH_NOT_ALLOWED", f"listed path outside context catalog: {rel}", path=rel
            )
        file_stage = _file_stage(rel)
        if _STAGE_RANK[file_stage] > stage_rank:
            raise ArtifactV2Error(
                "STAGE_CONTRADICTION",
                f"file {rel} belongs to later stage {file_stage!r} than declared {manifest['stage']!r}",
                path=rel,
            )
    for rel, entry in listed.items():
        if rel not in actual_without_manifest:
            raise ArtifactV2Error(
                "MISSING_FILE",
                f"listed file is absent from package: {rel}",
                path=rel,
            )
        actual_size = actual_without_manifest[rel]
        if actual_size == 0:
            raise ArtifactV2Error("EMPTY_FILE", "empty files are forbidden", path=rel)
        if actual_size != entry["size"]:
            raise ArtifactV2Error(
                "SIZE_MISMATCH",
                f"size {actual_size} != manifest {entry['size']}",
                path=rel,
            )
        _, data = _read_regular_file(root, rel)
        digest = sha256_bytes(data)
        if digest != entry["sha256"]:
            raise ArtifactV2Error(
                "HASH_MISMATCH",
                f"sha256 {digest} != manifest {entry['sha256']}",
                path=rel,
            )
        if len(data) != entry["size"]:
            raise ArtifactV2Error(
                "SIZE_MISMATCH",
                f"size {len(data)} != manifest {entry['size']}",
                path=rel,
            )
    for rel in sorted(set(actual_without_manifest) - set(listed)):
        raise ArtifactV2Error(
            "UNLISTED_FILE",
            f"file present but not listed in manifest.json: {rel}",
            path=rel,
        )
    missing_required = sorted(
        _STAGE_REQUIRED_FILES[manifest["stage"]] - set(listed)
    )
    if missing_required:
        raise ArtifactV2Error(
            "STAGE_REQUIRED_FILE_MISSING",
            f"stage {manifest['stage']!r} requires files: {', '.join(missing_required)}",
            path=missing_required[0],
        )
    input_files = sorted(rel for rel in listed if rel.startswith("inputs/"))
    if manifest["stage"] in ("evidence", "sealed") and not input_files:
        raise ArtifactV2Error(
            "STAGE_REQUIRED_FILE_MISSING",
            "evidence/sealed stage requires at least one inputs/ file",
            path="inputs/",
        )
    if manifest["stage"] not in ("evidence", "sealed") and input_files:
        raise ArtifactV2Error(
            "STAGE_CONTRADICTION",
            "inputs/ files may only appear at evidence/sealed stage",
            path=input_files[0],
        )

    file_digests = {rel: entry["sha256"] for rel, entry in listed.items()}
    read_cache: dict[str, bytes] = {}

    def read_verified(rel: str) -> bytes:
        if rel in read_cache:
            return read_cache[rel]
        _, data = _read_regular_file(root, rel)
        expected = listed.get(rel)
        if expected is not None:
            if len(data) != expected["size"] or sha256_bytes(data) != expected["sha256"]:
                raise ArtifactV2Error(
                    "HASH_MISMATCH", "file changed during validation", path=rel
                )
        read_cache[rel] = data
        return data

    # 5) Artifact document: new strict layer + mandatory original-J layer.
    if ARTIFACT_FILENAME not in listed:
        raise ArtifactV2Error(
            "ARTIFACT_NOT_LISTED",
            "strategy_artifact_v2.json must be listed in manifest files",
            path=ARTIFACT_FILENAME,
        )
    artifact_bytes = read_verified(ARTIFACT_FILENAME)
    artifact_doc = validate_new_artifact_document(
        parse_json_bytes(artifact_bytes, path_label=ARTIFACT_FILENAME)
    )
    artifact_sha = sha256_bytes(artifact_bytes)

    # Formal validation unconditionally requires the real frozen-digest J and a
    # full Draft 2020-12 pass.  Missing input, forged digest, unavailable
    # validator and schema violations all raise; no gap record or bypass knob.
    result = validate_j_original(
        parse_json_bytes(artifact_bytes, path_label=ARTIFACT_FILENAME),
        schema_path=j_schema_path,
    )
    j_schema_sha_loaded = result["schema_sha256"]
    if j_schema_sha_loaded != FROZEN_J_SCHEMA_SHA256:
        raise ArtifactV2Error(
            "CONTRACT_LOCK_MISMATCH",
            "loaded J schema sha256 differs from frozen J fingerprint",
            path="hashes.contracts_version.j_schema_sha256",
        )
    if j_schema_sha_loaded != manifest["hashes"]["contracts_version"]["j_schema_sha256"]:
        raise ArtifactV2Error(
            "CONTRACT_LOCK_MISMATCH",
            "loaded J schema sha256 differs from manifest contracts_version lock",
            path="hashes.contracts_version.j_schema_sha256",
        )

    # Verify J cross-fields with manifest.
    if artifact_doc["artifact_id"] != manifest["artifact_id"]:
        raise ArtifactV2Error(
            "ARTIFACT_ID_MISMATCH",
            "artifact_id differs between J and manifest",
            path=ARTIFACT_FILENAME,
        )
    if artifact_doc["gate_status"] != manifest["gate_status"]:
        raise ArtifactV2Error(
            "GATE_STATE_CONTRADICTION",
            "gate_status differs between J and manifest",
            path=ARTIFACT_FILENAME,
        )
    if artifact_doc["gate_status"] == "BYPASS" and manifest["gate_bypassed"] is not True:
        raise ArtifactV2Error(
            "BYPASS_STATE_CONTRADICTION",
            "J gate_status=BYPASS requires manifest.gate_bypassed=true",
        )
    if artifact_doc["gate_status"] != "BYPASS" and manifest["gate_bypassed"] is not False:
        raise ArtifactV2Error(
            "BYPASS_STATE_CONTRADICTION",
            "J non-BYPASS forbids manifest.gate_bypassed=true",
        )
    if artifact_doc["config_version"] != manifest["strategy_config_mapping"]["config_version"]:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "config_version differs between J and manifest mapping",
        )
    if manifest["hashes"]["contracts_version"]["version"] != artifact_doc["contracts_version"]:
        raise ArtifactV2Error(
            "CONTRACT_LOCK_MISMATCH",
            "contracts_version lock differs from J",
        )

    # 6) Manifest four hash locks.
    if manifest["hashes"]["strategy_artifact"] != artifact_sha:
        raise ArtifactV2Error(
            "LOCK_MISMATCH",
            "hashes.strategy_artifact does not match strategy_artifact_v2.json bytes",
            path="hashes.strategy_artifact",
        )
    # sanity: every manifest file entry is already verified; J bytes match listing.

    # 7) Source files and mapping.
    for rel in ("source/spec.json", "source/ir.json", "source/config.json"):
        raw = read_verified(rel)
        parsed = parse_json_bytes(raw, path_label=rel)
        if not isinstance(parsed, dict):
            raise ArtifactV2Error(
                "INVALID_SOURCE_FILE", f"{rel} must contain a JSON object", path=rel
            )
        if rel == "source/config.json":
            for key in ("strategy_id", "strategy_version", "config_version", "capital_key"):
                _require_nonempty_str(parsed.get(key), f"{rel}.{key}")
            mapping = manifest["strategy_config_mapping"]
            for key, target in (
                ("strategy_id", mapping["strategy_id"]),
                ("strategy_version", mapping["strategy_version"]),
                ("config_version", mapping["config_version"]),
                ("capital_key", mapping["capital_key"]),
            ):
                if parsed.get(key) != target:
                    raise ArtifactV2Error(
                        "MAPPING_CONTRADICTION",
                        f"source/config.json {key}={parsed.get(key)!r} != manifest {target!r}",
                        path=f"source/config.json.{key}",
                    )
    mapping = manifest["strategy_config_mapping"]
    if mapping["spec_sha256"] != file_digests["source/spec.json"]:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "mapping.spec_sha256 does not match source/spec.json",
            path="strategy_config_mapping.spec_sha256",
        )
    if mapping["ir_sha256"] != file_digests["source/ir.json"]:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "mapping.ir_sha256 does not match source/ir.json",
            path="strategy_config_mapping.ir_sha256",
        )
    if mapping["config_sha256"] != file_digests["source/config.json"]:
        raise ArtifactV2Error(
            "MAPPING_CONTRADICTION",
            "mapping.config_sha256 does not match source/config.json",
            path="strategy_config_mapping.config_sha256",
        )

    # 8) Dual references (Python and Rust) verified against actual bytes.
    python_ref = artifact_doc["python_artifact"]
    if python_ref["path"] not in listed:
        raise ArtifactV2Error(
            "DUAL_REFERENCE_MISSING",
            "python_artifact path is not listed in manifest",
            path=python_ref["path"],
        )
    python_bytes = read_verified(python_ref["path"])
    if sha256_bytes(python_bytes) != python_ref["sha256"]:
        raise ArtifactV2Error(
            "DUAL_REF_HASH_MISMATCH",
            "python_artifact.sha256 does not match python/strategy.py bytes",
            path=python_ref["path"],
        )

    stage = manifest["stage"]
    rust_artifact = artifact_doc.get("rust_artifact")
    if stage in ("source", "rust"):
        if rust_artifact is not None:
            raise ArtifactV2Error(
                "STATE_CONTRADICTION",
                f"stage {stage!r} must omit the Rust reference until built",
                path=ARTIFACT_FILENAME,
            )
    else:
        if rust_artifact is None:
            raise ArtifactV2Error(
                "RUST_REFERRED_MISSING",
                f"stage {stage!r} requires rust_artifact",
                path=ARTIFACT_FILENAME,
            )

    rust_lib_bytes: Optional[bytes] = None
    parity_doc: Optional[dict[str, Any]] = None
    rust_status: Optional[str] = None
    if rust_artifact is not None:
        rust_status = rust_artifact["status"]
        if rust_artifact["path"] not in listed:
            raise ArtifactV2Error(
                "DUAL_REFERENCE_MISSING",
                "rust_artifact path is not listed in manifest",
                path=rust_artifact["path"],
            )
        rust_lib_bytes = read_verified(rust_artifact["path"])
        if sha256_bytes(rust_lib_bytes) != rust_artifact["sha256"]:
            raise ArtifactV2Error(
                "DUAL_REF_HASH_MISMATCH",
                "rust_artifact.sha256 does not match build/engine.rlib bytes",
                path=rust_artifact["path"],
            )
        if stage == "built" and rust_status != "built":
            raise ArtifactV2Error(
                "STATE_CONTRADICTION",
                "built stage requires rust_artifact.status=built",
                path=ARTIFACT_FILENAME,
            )

    # 9) Build evidence and parity evidence state machine.
    if stage in ("built", "evidence", "sealed"):
        build_raw = read_verified("evidence/build.json")
        build_doc = parse_json_bytes(build_raw, path_label="evidence/build.json")
        if not isinstance(build_doc, dict):
            raise ArtifactV2Error(
                "INVALID_BUILD_EVIDENCE",
                "evidence/build.json must be a JSON object",
                path="evidence/build.json",
            )
        if build_doc.get("status") != "built":
            raise ArtifactV2Error(
                "BUILD_STATE_CONTRADICTION",
                "evidence/build.json status must be 'built'",
                path="evidence/build.json.status",
            )
        if build_doc.get("rust_artifact_sha256") != file_digests["build/engine.rlib"]:
            raise ArtifactV2Error(
                "BUILD_STATE_CONTRADICTION",
                "build evidence is not bound to current engine.rlib bytes",
                path="evidence/build.json.rust_artifact_sha256",
            )
        if build_doc.get("trading_core_commit") != manifest["hashes"]["trading_core_commit"]:
            raise ArtifactV2Error(
                "BUILD_STATE_CONTRADICTION",
                "build evidence trading_core_commit differs from manifest lock",
                path="evidence/build.json.trading_core_commit",
            )

    if stage in ("evidence", "sealed"):
        parity_raw = read_verified("evidence/parity.json")
        parity_doc = parse_json_bytes(parity_raw, path_label="evidence/parity.json")
        if not isinstance(parity_doc, dict):
            raise ArtifactV2Error(
                "INVALID_PARITY_EVIDENCE",
                "evidence/parity.json must be a JSON object",
                path="evidence/parity.json",
            )
        _require_exact_keys(
            parity_doc,
            required=(
                "verdict",
                "days",
                "years",
                "fixture_hash",
                "rust_artifact_sha256",
                "strategy_artifact_sha256",
                "python_output_sha256",
                "rust_output_sha256",
                "key_count",
            ),
            path_label="evidence/parity.json",
        )
        if parity_doc["verdict"] not in PARITY_VERDICTS:
            raise ArtifactV2Error(
                "INVALID_PARITY_VERDICT",
                f"verdict must be one of {PARITY_VERDICTS}",
                path="evidence/parity.json.verdict",
            )
        _require_int(parity_doc["days"], "parity.days", minimum=252)
        _require_int(parity_doc["years"], "parity.years", minimum=2)
        _require_int(parity_doc["key_count"], "parity.key_count", minimum=1)
        _require_sha256(parity_doc["fixture_hash"], "parity.fixture_hash")
        if parity_doc["fixture_hash"] != manifest["fixture"]["fixture_hash"]:
            raise ArtifactV2Error(
                "PARITY_BINDING_MISMATCH",
                "parity fixture_hash differs from manifest fixture_hash",
                path="evidence/parity.json.fixture_hash",
            )
        if parity_doc["rust_artifact_sha256"] != file_digests["build/engine.rlib"]:
            raise ArtifactV2Error(
                "PARITY_BINDING_MISMATCH",
                "parity evidence is not bound to the current build bytes",
                path="evidence/parity.json.rust_artifact_sha256",
            )
        if parity_doc["strategy_artifact_sha256"] != artifact_sha:
            raise ArtifactV2Error(
                "PARITY_BINDING_MISMATCH",
                "parity evidence is not bound to the current artifact document",
                path="evidence/parity.json.strategy_artifact_sha256",
            )
        _require_sha256(parity_doc["python_output_sha256"], "parity.python_output_sha256")
        _require_sha256(parity_doc["rust_output_sha256"], "parity.rust_output_sha256")
        verdict = parity_doc["verdict"]
        if verdict == "PASS":
            if rust_status != "parity-passed":
                raise ArtifactV2Error(
                    "STATE_CONTRADICTION",
                    "PASS parity evidence requires rust_artifact.status=parity-passed",
                    path=ARTIFACT_FILENAME,
                )
        else:
            if stage == "sealed":
                raise ArtifactV2Error(
                    "SEALED_PARITY_REQUIRED",
                    "a failed parity round cannot be sealed/published",
                    path="evidence/parity.json.verdict",
                )
            if rust_status != "built":
                raise ArtifactV2Error(
                    "STATE_CONTRADICTION",
                    "FAIL parity evidence keeps rust_artifact.status=built",
                    path=ARTIFACT_FILENAME,
                )

    # 10) Evidence JSONL integrity.
    for rel in ("evidence/python.jsonl", "evidence/rust.jsonl", "evidence/diff.jsonl"):
        if rel in listed:
            parse_jsonl_bytes(read_verified(rel), path_label=rel)

    # 11) Tick table, fixture/calendar paths, approval evidence binding.
    if manifest["tick_table"] is not None:
        if _TICK_TABLE_PATH not in listed:
            raise ArtifactV2Error(
                "TICK_TABLE_MISMATCH",
                "tick_table.json is not listed in manifest",
                path=_TICK_TABLE_PATH,
            )
        tick_bytes = read_verified(_TICK_TABLE_PATH)
        parse_json_bytes(tick_bytes, path_label=_TICK_TABLE_PATH)
        if manifest["tick_table"]["sha256"] != file_digests[_TICK_TABLE_PATH]:
            raise ArtifactV2Error(
                "TICK_TABLE_MISMATCH",
                "manifest tick_table.sha256 does not match tick_table.json bytes",
                path="protocol.tick_table.sha256",
            )
    if manifest["fixture"] is not None:
        fixture_path = manifest["fixture"]["path"]
        if fixture_path != "inputs":
            if fixture_path not in listed:
                raise ArtifactV2Error(
                    "FIXTURE_PATH_MISSING",
                    "fixture.path file is not listed in manifest",
                    path=fixture_path,
                )
    if manifest["calendar"] is not None and manifest["calendar"].get("path"):
        cal_path = manifest["calendar"]["path"]
        if cal_path not in listed:
            raise ArtifactV2Error(
                "CALENDAR_PATH_MISSING",
                "calendar.path is not listed in manifest",
                path=cal_path,
            )
    for entry in manifest["gate"]["approval_evidence"]:
        if entry.get("path"):
            rel = entry["path"]
            if rel not in listed:
                raise ArtifactV2Error(
                    "APPROVAL_EVIDENCE_MISSING",
                    "approval evidence path is not listed in manifest",
                    path=rel,
                )
            _, data = _read_regular_file(root, rel)
            if sha256_bytes(data) != entry["sha256"]:
                raise ArtifactV2Error(
                    "APPROVAL_EVIDENCE_MISMATCH",
                    "approval evidence digest does not match packaged file",
                    path=rel,
                )

    return PackageValidationReport(
        package_dir=str(root),
        artifact_id=manifest["artifact_id"],
        run_id=manifest["run_id"],
        stage=manifest["stage"],
        gate_status=manifest["gate_status"],
        gate_bypassed=manifest["gate_bypassed"],
        shadow_status=manifest["shadow_status"],
        rust_status=rust_status,
        manifest_sha256=manifest_sha,
        file_count=len(listed),
        file_digests=file_digests,
        j_schema_sha256=j_schema_sha_loaded,
    )


# ---------------------------------------------------------------------------
# Non-overwriting staged package builder
# ---------------------------------------------------------------------------


class ArtifactPackageBuilder:
    """Build a package in a tree-external staging dir then atomically publish.

    Guarantees:
    * only new ``<artifact_id>/<run_id>/`` directories, never overwriting;
    * every write is exclusive-create (``xb``), rejects links/empty/traversal;
    * a failed seal removes staging and never publishes the package;
    * only files actually added are registered in ``manifest.json``.
    """

    def __init__(
        self,
        root: os.PathLike | str,
        artifact_id: str,
        run_id: str,
        *,
        enforce_external: bool = True,
    ) -> None:
        validate_canonical_uuid(artifact_id, "artifact_id")
        if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
            raise ArtifactV2Error(
                "INVALID_RUN_ID",
                "run_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
            )
        root_path = Path(root)
        if not root_path.is_absolute():
            root_path = root_path.resolve()
        if enforce_external:
            _ensure_external_location(root_path)
        if _is_link_or_reparse(root_path):
            raise ArtifactV2Error("SYMLINK_REJECTED", "package root is a link")
        if root_path.exists() and not root_path.is_dir():
            raise ArtifactV2Error("PACKAGE_ROOT_INVALID", "package root is not a directory")
        root_path.mkdir(parents=True, exist_ok=True)
        artifact_dir = root_path / artifact_id
        if artifact_dir.exists() and _is_link_or_reparse(artifact_dir):
            raise ArtifactV2Error("SYMLINK_REJECTED", "artifact directory is a link")
        if artifact_dir.exists() and not artifact_dir.is_dir():
            raise ArtifactV2Error("OVERWRITE_REFUSED", "artifact_id path is not a directory")
        artifact_dir.mkdir(exist_ok=False) if not artifact_dir.exists() else None
        final_dir = artifact_dir / run_id
        if os.path.lexists(final_dir):
            raise ArtifactV2Error(
                "OVERWRITE_REFUSED",
                f"run directory already exists and will not be overwritten: {final_dir}",
            )
        staging = artifact_dir / f".{run_id}.staging-{uuid.uuid4().hex}"
        try:
            staging.mkdir(exist_ok=False)
        except FileExistsError as exc:  # practically impossible
            raise ArtifactV2Error("OVERWRITE_REFUSED", "staging collision") from exc
        self.root = root_path
        self.artifact_id = artifact_id
        self.run_id = run_id
        self.artifact_dir = artifact_dir
        self.final_dir = final_dir
        self.staging_dir = staging
        self._files: dict[str, tuple[int, str]] = {}
        self._collision_keys: dict[str, str] = {}
        self._closed = False

    def add_bytes(self, relpath: str, data: bytes) -> None:
        if self._closed:
            raise ArtifactV2Error("BUILDER_CLOSED", "package builder is already sealed")
        if not isinstance(data, (bytes, bytearray)):
            raise ArtifactV2Error("INVALID_TYPE", "data must be bytes")
        data = bytes(data)
        rel = validate_relative_path(relpath)
        if rel == MANIFEST_FILENAME:
            raise ArtifactV2Error("MANIFEST_SELF_WRITE", "builder writes manifest at seal", path=rel)
        if not _path_allowed(rel):
            raise ArtifactV2Error(
                "PATH_NOT_ALLOWED", f"path outside closed package catalog: {rel}", path=rel
            )
        if not data:
            raise ArtifactV2Error("EMPTY_FILE", "empty files are forbidden", path=rel)
        if rel in self._files:
            raise ArtifactV2Error("DUPLICATE_PATH", "file already added", path=rel)
        key = _collision_key(rel)
        if key in self._collision_keys:
            raise ArtifactV2Error(
                _collision_reason(self._collision_keys[key], rel),
                f"path collides with {self._collision_keys[key]!r}",
                path=rel,
            )
        target = _ensure_contained(self.staging_dir, rel)
        if os.path.lexists(target):
            raise ArtifactV2Error("OVERWRITE_REFUSED", "target already exists", path=rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check every parent after mkdir in case of pre-existing links.
        _check_link_free_relative(self.staging_dir, rel)
        if not target.parent.resolve().is_relative_to(self.staging_dir.resolve()):
            raise ArtifactV2Error("PATH_ESCAPE", "parent escapes staging root", path=rel)
        try:
            with target.open("xb") as handle:
                handle.write(data)
        except FileExistsError as exc:
            raise ArtifactV2Error("OVERWRITE_REFUSED", "target already exists", path=rel) from exc
        self._files[rel] = (len(data), sha256_bytes(data))
        self._collision_keys[key] = rel

    def add_text(self, relpath: str, text: str, *, encoding: str = "utf-8") -> None:
        if not isinstance(text, str):
            raise ArtifactV2Error("INVALID_TYPE", "text must be str")
        self.add_bytes(relpath, text.encode(encoding))

    def add_json(self, relpath: str, payload: Any) -> None:
        self.add_bytes(relpath, _json_dumps_bytes(payload))

    def _cleanup_staging(self) -> None:
        if self.staging_dir.exists():
            shutil.rmtree(self.staging_dir)

    def abort(self) -> None:
        if not self._closed:
            self._closed = True
            self._cleanup_staging()

    def seal(
        self,
        manifest_data: Mapping[str, Any],
        *,
        j_schema_path: Optional[os.PathLike | str] = None,
    ) -> PackageValidationReport:
        if self._closed:
            raise ArtifactV2Error("BUILDER_CLOSED", "package builder is already sealed")
        try:
            if not isinstance(manifest_data, Mapping):
                raise ArtifactV2Error("INVALID_TYPE", "manifest_data must be a mapping")
            manifest = copy.deepcopy(dict(manifest_data))
            if "artifact_id" in manifest and manifest["artifact_id"] != self.artifact_id:
                raise ArtifactV2Error(
                    "BUILDER_MANIFEST_MISMATCH", "artifact_id differs from builder"
                )
            if "run_id" in manifest and manifest["run_id"] != self.run_id:
                raise ArtifactV2Error(
                    "BUILDER_MANIFEST_MISMATCH", "run_id differs from builder"
                )
            manifest["artifact_id"] = self.artifact_id
            manifest["run_id"] = self.run_id
            computed_files = [
                {"path": path, "size": size, "sha256": digest}
                for path, (size, digest) in sorted(self._files.items())
            ]
            if "files" in manifest and manifest["files"] != computed_files:
                raise ArtifactV2Error(
                    "MANIFEST_FILES_MISMATCH",
                    "supplied files list differs from actually added files",
                    path="manifest.files",
                )
            manifest["files"] = computed_files

            # Formal packaging unconditionally requires the frozen-digest J and
            # full Draft 2020-12 validation BEFORE writing manifest or rename.
            if ARTIFACT_FILENAME not in self._files:
                raise ArtifactV2Error(
                    "ARTIFACT_NOT_LISTED",
                    "strategy_artifact_v2.json must be added before seal",
                    path=ARTIFACT_FILENAME,
                )
            artifact_path = self.staging_dir / ARTIFACT_FILENAME
            if not artifact_path.is_file() or _is_link_or_reparse(artifact_path):
                raise ArtifactV2Error(
                    "ARTIFACT_NOT_LISTED",
                    "strategy_artifact_v2.json is missing from staging",
                    path=ARTIFACT_FILENAME,
                )
            validate_j_original(
                parse_json_bytes(artifact_path.read_bytes(), path_label=ARTIFACT_FILENAME),
                schema_path=j_schema_path,
            )

            manifest_bytes = _json_dumps_bytes(manifest)
            manifest_target = self.staging_dir / MANIFEST_FILENAME
            if os.path.lexists(manifest_target):
                raise ArtifactV2Error("OVERWRITE_REFUSED", "manifest already exists")
            with manifest_target.open("xb") as handle:
                handle.write(manifest_bytes)
            # Validate the staging copy first (layout check disabled until publish).
            validate_package(
                self.staging_dir,
                j_schema_path=j_schema_path,
                enforce_layout=False,
            )
            if os.path.lexists(self.final_dir):
                raise ArtifactV2Error(
                    "OVERWRITE_REFUSED",
                    f"run directory appeared before publish: {self.final_dir}",
                )
            os.rename(self.staging_dir, self.final_dir)
        except Exception:
            self._closed = True
            self._cleanup_staging()
            raise
        self._closed = True
        # Re-verify published bytes and layout binding; if this fails, remove the
        # just-created directory so no unverified final package remains.
        try:
            return validate_package(
                self.final_dir,
                j_schema_path=j_schema_path,
                enforce_layout=True,
            )
        except Exception:
            shutil.rmtree(self.final_dir, ignore_errors=True)
            raise


# ---------------------------------------------------------------------------
# Outer review receipt (manifest is not self-hashed)
# ---------------------------------------------------------------------------


def compute_manifest_sha256(package_dir: os.PathLike | str) -> str:
    path = Path(package_dir) / MANIFEST_FILENAME
    if _is_link_or_reparse(path) or not path.is_file():
        raise ArtifactV2Error(
            "MANIFEST_MISSING", "manifest.json is missing or not a regular file"
        )
    data = path.read_bytes()
    if not data:
        raise ArtifactV2Error("EMPTY_FILE", "manifest.json is empty")
    return sha256_bytes(data)


def build_outer_review_receipt(
    package_dir: os.PathLike | str,
    *,
    reviewer: str,
    verdict: str,
    reference: str,
    j_schema_path: Optional[os.PathLike | str] = None,
) -> dict[str, Any]:
    """Build (but do not write) the outer receipt that locks manifest digest.

    Sign-out/receipt creation unconditionally re-validates the package with the
    frozen-digest original J and full Draft 2020-12 validation first.
    """

    _require_nonempty_str(reviewer, "reviewer")
    _require_nonempty_str(reference, "reference")
    if verdict not in RECEIPT_VERDICTS:
        raise ArtifactV2Error(
            "INVALID_RECEIPT_VERDICT",
            f"verdict must be one of {RECEIPT_VERDICTS}",
            path="verdict",
        )
    validate_package(package_dir, j_schema_path=j_schema_path)
    return {
        "manifest_sha256": compute_manifest_sha256(package_dir),
        "reviewer": reviewer,
        "verdict": verdict,
        "reference": reference,
    }


def validate_outer_review_receipt(
    receipt: Mapping[str, Any],
    package_dir: os.PathLike | str,
    *,
    j_schema_path: Optional[os.PathLike | str] = None,
) -> dict[str, Any]:
    """Validate sign-out receipt; package/J/bytes must re-verify first."""

    validate_package(package_dir, j_schema_path=j_schema_path)
    obj = _require_mapping(receipt, "receipt")
    _require_exact_keys(
        obj,
        required=("manifest_sha256", "reviewer", "verdict", "reference"),
        path_label="receipt",
    )
    _require_sha256(obj["manifest_sha256"], "receipt.manifest_sha256")
    _require_nonempty_str(obj["reviewer"], "receipt.reviewer")
    _require_nonempty_str(obj["reference"], "receipt.reference")
    if obj["verdict"] not in RECEIPT_VERDICTS:
        raise ArtifactV2Error(
            "INVALID_RECEIPT_VERDICT", "unknown receipt verdict", path="receipt.verdict"
        )
    actual = compute_manifest_sha256(package_dir)
    if obj["manifest_sha256"] != actual:
        raise ArtifactV2Error(
            "MANIFEST_DIGEST_MISMATCH",
            "outer receipt does not lock current manifest.json bytes",
            path="receipt.manifest_sha256",
        )
    return dict(obj)


# ---------------------------------------------------------------------------
# Promotion / deployment policy
# ---------------------------------------------------------------------------


def check_promotion_eligibility(
    manifest: Mapping[str, Any], *, target: str
) -> tuple[bool, list[str]]:
    """Pure policy over an already-validated manifest (Phase 1 deployment gate separate).

    Rules:
    * BYPASS is allowed only for a separately approved **paper** experiment;
    * live rejects BYPASS forever, and requires PASS + parity-passed + shadow PASS
      + non-null execution_binary lock;
    * PENDING is never eligible for promotion;
    * Phase 1 rejects all deployment in ``validate_deployment``/``validate_promotion``.
    """

    if target not in ("paper", "live"):
        return False, ["UNKNOWN_PROMOTION_TARGET"]
    m = _require_mapping(dict(manifest), "manifest")
    gate_status = m.get("gate_status")
    gate_bypassed = m.get("gate_bypassed")
    shadow_status = m.get("shadow_status")
    gate = m.get("gate") or {}
    hashes = m.get("hashes") or {}
    execution_binary = hashes.get("execution_binary")
    rust_artifact = dict(m).get("rust_artifact")
    if rust_artifact is None:
        # The J document holds rust_artifact; manifest validation derives status
        # from stage/evidence.  Caller may supply ``rust_status`` explicitly.
        rust_status = m.get("rust_status")
    else:
        rust_status = rust_artifact.get("status")
    reasons: list[str] = []

    if target == "live":
        if gate_bypassed is True or gate_status == "BYPASS":
            reasons.append("BYPASS_LIVE_FORBIDDEN")
        if gate_status != "PASS":
            reasons.append("LIVE_REQUIRES_GATE_PASS")
        if rust_status != "parity-passed":
            reasons.append("LIVE_REQUIRES_PARITY_PASSED")
        if shadow_status != "PASS":
            reasons.append("LIVE_REQUIRES_SHADOW_PASS")
        if execution_binary is None:
            reasons.append("LIVE_REQUIRES_EXECUTION_BINARY_LOCK")
        return (not reasons), reasons

    # paper
    if gate_bypassed is True or gate_status == "BYPASS":
        if not (gate_bypassed is True and gate_status == "BYPASS"):
            reasons.append("BYPASS_STATE_CONTRADICTION")
        bypass = gate.get("bypass_approval")
        if not isinstance(bypass, dict):
            reasons.append("BYPASS_APPROVAL_REQUIRED")
        else:
            if bypass.get("approved") is not True:
                reasons.append("BYPASS_APPROVAL_REQUIRED")
            if bypass.get("scope") != "paper":
                reasons.append("BYPASS_SCOPE_NOT_PAPER")
            evidence_kinds = {
                entry.get("kind")
                for entry in (gate.get("approval_evidence") or [])
                if isinstance(entry, dict)
            }
            if "bypass" not in evidence_kinds:
                reasons.append("BYPASS_APPROVAL_EVIDENCE_MISSING")
        if gate.get("r5_status") != "PASS" or gate.get("r6_status") != "PASS":
            reasons.append("BYPASS_REQUIRES_GATE_PASS")
        if rust_status != "parity-passed":
            reasons.append("BYPASS_REQUIRES_PARITY_PASSED")
        if shadow_status != "PASS":
            reasons.append("BYPASS_REQUIRES_SHADOW_PASS")
        if execution_binary is None:
            reasons.append("BYPASS_REQUIRES_EXECUTION_BINARY_LOCK")
    else:
        if gate_status != "PASS":
            reasons.append("PAPER_REQUIRES_GATE_PASS")
        if rust_status != "parity-passed":
            reasons.append("PAPER_REQUIRES_PARITY_PASSED")
        if shadow_status != "PASS":
            reasons.append("PAPER_REQUIRES_SHADOW_PASS")
        if execution_binary is None:
            reasons.append("PAPER_REQUIRES_EXECUTION_BINARY_LOCK")
    return (not reasons), reasons


def _load_package_manifest(package_dir: os.PathLike | str) -> dict[str, Any]:
    root = Path(package_dir)
    path = root / MANIFEST_FILENAME
    data = path.read_bytes()
    manifest = validate_manifest_document(
        parse_json_bytes(data, path_label=MANIFEST_FILENAME)
    )
    return manifest


def _rust_status_from_package(package_dir: Path, manifest: dict[str, Any]) -> Optional[str]:
    artifact_path = package_dir / ARTIFACT_FILENAME
    if not artifact_path.is_file():
        return None
    doc = validate_new_artifact_document(
        parse_json_bytes(artifact_path.read_bytes(), path_label=ARTIFACT_FILENAME)
    )
    rust_ref = doc.get("rust_artifact")
    return rust_ref["status"] if rust_ref else None


def validate_promotion(
    package_dir: os.PathLike | str,
    *,
    target: str,
    j_schema_path: Optional[os.PathLike | str] = None,
) -> PackageValidationReport:
    """Validate package (mandatory frozen J) then policy; Phase 1 blocks deployment."""

    report = validate_package(
        package_dir,
        j_schema_path=j_schema_path,
    )
    root = Path(package_dir)
    manifest = _load_package_manifest(root)
    if target == "live" and (
        manifest["gate_bypassed"] is True or manifest["gate_status"] == "BYPASS"
    ):
        raise ArtifactV2Error(
            "BYPASS_LIVE_FORBIDDEN",
            "live always rejects BYPASS, independent of phase",
            code="E09",
        )
    if target not in ("paper", "live"):
        raise ArtifactV2Error(
            "UNKNOWN_PROMOTION_TARGET", f"unknown promotion target {target!r}"
        )
    manifest_for_policy = dict(manifest)
    manifest_for_policy["rust_status"] = report.rust_status
    eligible, reasons = check_promotion_eligibility(
        manifest_for_policy, target=target
    )
    if not eligible:
        raise ArtifactV2Error(
            "PROMOTION_BLOCKED",
            "; ".join(reasons),
            code="E09",
        )
    if manifest["phase"] == "phase1":
        raise ArtifactV2Error(
            "PHASE1_DEPLOYMENT_FORBIDDEN",
            "Phase 1 forbids deployment in every state (PENDING/PASS/BYPASS, "
            "any build stage)",
            code="E09",
        )
    # Unreachable while only phase1 manifests are accepted; kept for future SDD.
    return report


def validate_deployment(
    package_dir: os.PathLike | str,
    *,
    target: str = "paper",
    j_schema_path: Optional[os.PathLike | str] = None,
) -> PackageValidationReport:
    """Phase 1 deployment gate: validate package, then reject every deployment."""

    if target == "live":
        # Live rejection is phase-independent when BYPASS is involved.
        pass
    validate_package(
        package_dir,
        j_schema_path=j_schema_path,
    )
    raise ArtifactV2Error(
        "PHASE1_DEPLOYMENT_FORBIDDEN",
        f"Phase 1 forbids any deployment target ({target}) in every gate/build state",
        code="E09",
    )


__all__ = [
    "ArtifactPackageBuilder",
    "ArtifactV2Error",
    "ExternalInputRequired",
    "FROZEN_J_SCHEMA_SHA256",
    "J_GOLDEN_DIR_ENV",
    "J_SCHEMA_ENV",
    "PackageValidationReport",
    "build_outer_review_receipt",
    "check_promotion_eligibility",
    "compute_manifest_sha256",
    "load_external_j_schema",
    "parse_json_bytes",
    "parse_jsonl_bytes",
    "sha256_bytes",
    "sha256_file",
    "validate_canonical_uuid",
    "validate_deployment",
    "validate_j_golden_fixtures",
    "validate_j_original",
    "validate_manifest_document",
    "validate_new_artifact_document",
    "validate_outer_review_receipt",
    "validate_package",
    "validate_promotion",
    "validate_relative_path",
    "validate_rfc3339",
]
