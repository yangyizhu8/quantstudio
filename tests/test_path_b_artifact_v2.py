"""W1 Path B offline artifact v2 packaging/validation tests.

All fixtures here are synthetic, clearly-labelled test data.  No copy of the
original trading-repository J schema or its golden fixtures exists in this
repository, and none is fabricated here.  Layering mechanics are exercised
against an explicitly supplied synthetic Draft 2020-12 schema; real original-J
and golden validation tests only run when the caller supplies external paths
through the documented environment variables.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

import pytest

from quantstudio.strategy_compiler import artifact_v2 as av2


@pytest.fixture
def tmp_path():
    """Short external temp dir: package+staging paths must stay under MAX_PATH."""

    path = Path(tempfile.mkdtemp(prefix="w"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


ARTIFACT_ID = "8f14a4c2-1c2b-4d5e-9f00-123456789abc"
RUN_ID = "r1"
STRATEGY_ID = "ma_cross_demo"
STRATEGY_VERSION = "1.0.0"
CONFIG_VERSION = "cfg-20261227"
CORE_COMMIT = "a" * 40
STUDIO_COMMIT = "b" * 40
FIXTURE_HASH = hashlib.sha256(b"synthetic-fixture-v1").hexdigest()
EXEC_BINARY_SHA = "c" * 64
BYPASS_APPROVAL_SHA = "d" * 64
CAL_SHA = "e" * 64
REAL_FROZEN_J_SCHEMA_SHA256 = (
    "1c9b9202260b1b0ba8fa3858d2be53ef2780ad9d696e683b7c77b186ff232ad2"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )


def _default_gate(gate_status: str):
    if gate_status == "PENDING":
        return {
            "source": "r5-r6-pending-review",
            "r5_status": "PENDING",
            "r6_status": "PENDING",
            "conversion_approved": False,
            "approval_evidence": [],
            "bypass_approval": None,
        }
    if gate_status == "PASS":
        return {
            "source": "r5-r6-gate-approved",
            "r5_status": "PASS",
            "r6_status": "PASS",
            "conversion_approved": True,
            "approval_evidence": [
                {"kind": "r5", "receipt_id": "r5-receipt", "sha256": "1" * 64},
                {"kind": "r6", "receipt_id": "r6-receipt", "sha256": "2" * 64},
                {
                    "kind": "conversion",
                    "receipt_id": "conversion-receipt",
                    "sha256": "3" * 64,
                },
            ],
            "bypass_approval": None,
        }
    if gate_status == "BYPASS":
        return {
            "source": "paper-experiment-bypass",
            "r5_status": "PASS",
            "r6_status": "PASS",
            "conversion_approved": True,
            "approval_evidence": [
                {
                    "kind": "bypass",
                    "receipt_id": "bypass-receipt",
                    "sha256": BYPASS_APPROVAL_SHA,
                }
            ],
            "bypass_approval": {
                "approved": True,
                "approved_by": "owner",
                "reference": "separate-paper-approval",
                "scope": "paper",
                "approval_sha256": BYPASS_APPROVAL_SHA,
            },
        }
    raise AssertionError(gate_status)


def _base_files(stage: str, *, parity_verdict: str):
    spec = {"strategy_id": STRATEGY_ID, "spec_version": STRATEGY_VERSION}
    ir = {"strategy_ir_version": "1.0", "nodes": []}
    config = {
        "strategy_id": STRATEGY_ID,
        "strategy_version": STRATEGY_VERSION,
        "config_version": CONFIG_VERSION,
        "capital_key": STRATEGY_ID,
        "is_use": True,
        "base_max_position": 100000.0,
        "max_position": 100000.0,
    }
    files: dict[str, bytes] = {
        "source/spec.json": _json_bytes(spec),
        "source/ir.json": _json_bytes(ir),
        "source/config.json": _json_bytes(config),
        "python/strategy.py": (
            "def on_bar():\n    return None\n"
        ).encode("utf-8"),
    }
    if stage == "source":
        return files
    files["rust/Cargo.toml"] = b'[package]\nname = "synthetic"\nversion = "0.1.0"\n'
    files["rust/Cargo.lock"] = b"# synthetic lock\nversion = 1\n"
    files["rust/src/lib.rs"] = b"pub fn placeholder() {}\n"
    if stage == "rust":
        return files
    rlib = b"SYNTHETIC-RLIB-BYTES-NOT-A-REAL-BUILD"
    files["build/engine.rlib"] = rlib
    files["evidence/build.json"] = _json_bytes(
        {
            "status": "built",
            "rust_artifact_sha256": _sha(rlib),
            "trading_core_commit": CORE_COMMIT,
        }
    )
    if stage == "built":
        return files
    tick = _json_bytes({"tick_size": "0.01"})
    files["tick_table.json"] = tick
    files["inputs/day_input_20250102.json"] = _json_bytes(
        {"day": "2025-01-02", "fixture": "synthetic"}
    )
    files["events.jsonl"] = b'{"day":"2025-01-02","event":"market_open"}\n'
    files["sell_intents.jsonl"] = b'{"day":"2025-01-02","reason":"Rebalance"}\n'
    files["evidence/python.jsonl"] = b'{"impl":"python","case":"F1"}\n'
    files["evidence/rust.jsonl"] = b'{"impl":"rust","case":"F1"}\n'
    files["evidence/diff.jsonl"] = b'{"case":"F1","result":"equal"}\n'
    return files


def _base_artifact(
    stage: str,
    *,
    gate_status: str,
    parity_verdict: str,
    rust_status,
    python_sha: str,
    rlib: bytes | None,
):
    doc = {
        "artifact_id": ARTIFACT_ID,
        "name": "Synthetic W1 package fixture",
        "contracts_version": "1.0.0",
        "gate_status": gate_status,
        "config_version": CONFIG_VERSION,
        "created_at": "2026-12-27T12:00:00+08:00",
        "python_artifact": {
            "path": "python/strategy.py",
            "sha256": python_sha,
        },
    }
    if stage in ("built", "evidence", "sealed"):
        if rust_status is None:
            rust_status = (
                "parity-passed"
                if stage in ("evidence", "sealed") and parity_verdict == "PASS"
                else "built"
            )
        doc["rust_artifact"] = {
            "path": "build/engine.rlib",
            "sha256": _sha(rlib),
            "status": rust_status,
        }
    return doc


def build_package(
    tmp_path: Path,
    *,
    stage: str = "sealed",
    gate_status: str = "PENDING",
    gate: dict | None = None,
    parity_verdict: str = "PASS",
    rust_status=None,
    shadow_status: str = "NOT_RUN",
    execution_binary: str | None = None,
    j_mutator=None,
    manifest_mutator=None,
    config_overrides: dict | None = None,
    build_overrides: dict | None = None,
    parity_overrides: dict | None = None,
    hashes_mutator=None,
    mapping_mutator=None,
    fixture_overrides: dict | None = None,
    calendar_overrides: dict | None = None,
    tick_table_overrides: dict | None = None,
    approval_evidence_path: str | None = None,
    j_schema_path: str | Path | None = None,
    root_name: str = "e",
):
    """Build a package through the public builder.

    Returns (root, package_dir, manifest_written_dict, report_or_None).  On a
    validation error the builder raises and cleans staging; callers asserting
    errors do not get a published package.
    """

    files = _base_files(stage, parity_verdict=parity_verdict)
    if config_overrides:
        config = json.loads(files["source/config.json"].decode("utf-8"))
        config.update(config_overrides)
        files["source/config.json"] = _json_bytes(config)

    python_sha = _sha(files["python/strategy.py"]) if "python/strategy.py" in files else None
    rlib = files.get("build/engine.rlib")
    if build_overrides:
        build_doc = json.loads(files["evidence/build.json"].decode("utf-8"))
        build_doc.update(build_overrides)
        files["evidence/build.json"] = _json_bytes(build_doc)

    artifact_doc = _base_artifact(
        stage,
        gate_status=gate_status,
        parity_verdict=parity_verdict,
        rust_status=rust_status,
        python_sha=python_sha or "0" * 64,
        rlib=rlib,
    )
    if j_mutator:
        j_mutator(artifact_doc)
    artifact_bytes = _json_bytes(artifact_doc)
    artifact_sha = _sha(artifact_bytes)

    if stage in ("evidence", "sealed"):
        parity_doc = {
            "verdict": parity_verdict,
            "days": 252,
            "years": 2,
            "fixture_hash": FIXTURE_HASH,
            "rust_artifact_sha256": _sha(rlib),
            "strategy_artifact_sha256": artifact_sha,
            "python_output_sha256": "4" * 64,
            "rust_output_sha256": "5" * 64,
            "key_count": 252,
        }
        if parity_overrides:
            parity_doc.update(parity_overrides)
        files["evidence/parity.json"] = _json_bytes(parity_doc)

    gate_doc = _default_gate(gate_status)
    if gate:
        gate_doc.update(gate)
    if approval_evidence_path is not None:
        rel = approval_evidence_path
        if rel in files:
            digest = _sha(files[rel])
        else:
            digest = "6" * 64
        gate_doc["approval_evidence"] = [
            {
                "kind": "conversion",
                "receipt_id": "conversion-receipt",
                "sha256": digest,
                "path": rel,
            }
        ]

    mapping = {
        "artifact_id": ARTIFACT_ID,
        "strategy_id": STRATEGY_ID,
        "strategy_version": STRATEGY_VERSION,
        "config_version": CONFIG_VERSION,
        "capital_key": STRATEGY_ID,
        "prefix": "b_" + _sha(STRATEGY_ID.encode("utf-8")),
        "spec_sha256": _sha(files["source/spec.json"]),
        "ir_sha256": _sha(files["source/ir.json"]),
        "config_sha256": _sha(files["source/config.json"]),
    }
    if mapping_mutator:
        mapping_mutator(mapping)

    hashes = {
        "trading_core_commit": CORE_COMMIT,
        "strategy_artifact": artifact_sha,
        "contracts_version": {
            "version": "1.0.0",
            "j_schema_sha256": av2.FROZEN_J_SCHEMA_SHA256,
        },
        "execution_binary": execution_binary,
    }
    if hashes_mutator:
        hashes_mutator(hashes)

    fixture = None
    calendar = None
    tick_table = None
    if stage in ("evidence", "sealed"):
        fixture = {
            "fixture_hash": FIXTURE_HASH,
            "days": 252,
            "years": 2,
            "path": "inputs",
        }
        calendar = {
            "calendar_id": "ashare-2025-synthetic",
            "sha256": CAL_SHA,
            "source": "synthetic-calendar",
        }
        tick_table = {
            "path": "tick_table.json",
            "sha256": _sha(files["tick_table.json"]),
        }
        if fixture_overrides:
            fixture.update(fixture_overrides)
        if calendar_overrides:
            calendar.update(calendar_overrides)
        if tick_table_overrides:
            tick_table.update(tick_table_overrides)

    manifest = {
        "manifest_version": "b.manifest.v1",
        "phase": "phase1",
        "usage": "offline-only",
        "stage": stage,
        "artifact_id": ARTIFACT_ID,
        "run_id": RUN_ID,
        "gate_bypassed": gate_status == "BYPASS",
        "gate_status": gate_status,
        "gate": gate_doc,
        "shadow_status": shadow_status,
        "strategy_config_mapping": mapping,
        "source_versions": {
            "quantstudio_commit": STUDIO_COMMIT,
            "strategy_spec_version": STRATEGY_VERSION,
            "strategy_ir_version": "1.0",
        },
        "toolchain": {
            "python": "3.11.9",
            "packaging": "path-b-offline-w1",
            "rustc": "synthetic-offline",
        },
        "algorithm": {
            "adjustment": "same-source-pre",
            "signal_clock": "market_open",
            "rounding": "half-to-even-2dp",
        },
        "fixture": fixture,
        "calendar": calendar,
        "tick_table": tick_table,
        "hashes": hashes,
    }
    if manifest_mutator:
        manifest_mutator(manifest)

    # Add all files to the builder (closed file catalog is enforced there).
    builder = av2.ArtifactPackageBuilder(tmp_path / root_name, ARTIFACT_ID, RUN_ID)
    builder.add_bytes("strategy_artifact_v2.json", artifact_bytes)
    for rel, data in sorted(files.items()):
        builder.add_bytes(rel, data)
    report = builder.seal(
        manifest,
        j_schema_path=j_schema_path,
    )
    root = tmp_path / root_name
    package_dir = root / ARTIFACT_ID / RUN_ID
    written_manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
    return root, package_dir, written_manifest, report


def build_valid(tmp_path: Path, **kwargs):
    return build_package(tmp_path, **kwargs)


def _write_manifest(package_dir: Path, manifest: dict) -> None:
    (package_dir / "manifest.json").write_bytes(
        (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
            "utf-8"
        )
    )


def _read_manifest(package_dir: Path) -> dict:
    return json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Small validators
# ---------------------------------------------------------------------------


def test_canonical_uuid_accepts_canonical_and_rejects_variants():
    assert av2.validate_canonical_uuid(ARTIFACT_ID) == ARTIFACT_ID
    bad = [
        ARTIFACT_ID.upper(),
        "{" + ARTIFACT_ID + "}",
        ARTIFACT_ID.replace("-", ""),
        "1234",
        "g" * 8 + ARTIFACT_ID[8:],
        "1" * 36,
        "",
        None,
        123,
    ]
    for value in bad:
        with pytest.raises(av2.ArtifactV2Error) as exc:
            av2.validate_canonical_uuid(value)
        assert exc.value.reason == "NON_CANONICAL_UUID"


def test_rfc3339_accepts_and_rejects():
    for good in (
        "2026-12-27T12:00:00+08:00",
        "2026-12-27T04:00:00Z",
        "2026-12-27T12:00:00.123Z",
    ):
        assert av2.validate_rfc3339(good) == good
    for bad in (
        "2026-12-27 12:00:00",
        "2026-12-27T12:00:00",
        "2026-13-01T00:00:00Z",
        "2026-12-27T12:00:00+0800",
        "",
        None,
    ):
        with pytest.raises(av2.ArtifactV2Error) as exc:
            av2.validate_rfc3339(bad)
        assert exc.value.reason == "INVALID_RFC3339"


@pytest.mark.parametrize(
    "path,reason",
    [
        ("../escape.txt", "PATH_TRAVERSAL"),
        ("a/../../b", "PATH_TRAVERSAL"),
        ("./a", "PATH_TRAVERSAL"),
        ("/etc/passwd", "PATH_ABSOLUTE"),
        ("C:/Windows/x", "PATH_ABSOLUTE"),
        ("C:x", "PATH_ABSOLUTE"),
        ("//server/share", "PATH_ESCAPE"),
        ("~/x", "PATH_ESCAPE"),
        ("a\\b", "PATH_ESCAPE"),
        ("a//b", "INVALID_PATH"),
        ("", "INVALID_PATH"),
        (" a", "INVALID_PATH"),
        ("a/ ", "INVALID_PATH"),
        ("a/..", "PATH_TRAVERSAL"),
        ("CON/x", "INVALID_PATH"),
        ("AUX.txt", "INVALID_PATH"),
        ("a/b:c", "INVALID_PATH"),
        ("a/b*", "INVALID_PATH"),
        ("a/b?\u0000", "INVALID_PATH"),
        ("a/\x01b", "INVALID_PATH"),
    ],
)
def test_relative_path_rejects_escape_and_invalid_vectors(path, reason):
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_relative_path(path)
    assert exc.value.reason == reason


def test_relative_path_accepts_catalog_paths():
    for good in (
        "source/spec.json",
        "inputs/day_input_20250102.json",
        "inputs/nested/file.json",
    ):
        assert av2.validate_relative_path(good) == good


# ---------------------------------------------------------------------------
# Original-J compatibility layer vs new package strict layer
# ---------------------------------------------------------------------------


def _synthetic_draft2020_schema() -> dict:
    """Clearly labelled synthetic schema for layering mechanics tests.

    This is NOT the original trading-repository J schema and is never bundled
    into production code or claimed as original evidence.
    """

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "SYNTHETIC TEST-ONLY schema mirroring the documented loose J shape",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "artifact_id",
            "name",
            "gate_status",
            "contracts_version",
            "python_artifact",
        ],
        "properties": {
            "artifact_id": {
                "type": "string",
                "pattern": "^[0-9a-f-]{36}$",
            },
            "name": {"type": "string", "minLength": 1},
            "contracts_version": {"const": "1.0.0"},
            "gate_status": {"enum": ["PASS", "BYPASS", "PENDING"]},
            "config_version": {"type": "string"},
            "created_at": {"type": "string", "format": "date-time"},
            "python_artifact": {
                "type": "object",
                "required": ["path", "sha256"],
                "properties": {
                    "path": {"type": "string"},
                    "sha256": {
                        "type": "string",
                        "pattern": "^[0-9a-f]{64}$",
                    },
                },
            },
            "rust_artifact": {
                "type": "object",
                "required": ["path", "sha256", "status"],
                "properties": {
                    "path": {"type": "string"},
                    "sha256": {
                        "type": "string",
                        "pattern": "^[0-9a-f]{64}$",
                    },
                    "status": {
                        "enum": ["pending", "built", "parity-passed"],
                    },
                },
            },
        },
    }


def _write_synthetic_schema(
    tmp_path: Path, *, variant: str = "ok"
) -> tuple[Path, str]:
    schema = _synthetic_draft2020_schema()
    if variant == "ok":
        path = tmp_path / "SYNTHETIC-TEST-ONLY-draft2020-schema.json"
    else:
        schema["title"] = (
            f"SYNTHETIC TEST-ONLY wrong variant {variant} (never original J)"
        )
        path = tmp_path / f"SYNTHETIC-TEST-ONLY-wrong-{variant}.json"
    data = _json_bytes(schema)
    path.write_bytes(data)
    return path, _sha(data)


@pytest.fixture(autouse=True)
def synthetic_frozen_j(tmp_path, monkeypatch, request):
    """TEST-ONLY double: point the module's frozen fingerprint at a synthetic schema.

    Production code hard-codes the real SDD frozen SHA-256 and exposes no
    override/gap parameter.  pytest monkeypatch only mutates this test process.
    """

    if request.node.name.startswith("test_real_"):
        yield None
        return
    schema_path, schema_sha = _write_synthetic_schema(tmp_path)
    monkeypatch.setattr(av2, "FROZEN_J_SCHEMA_SHA256", schema_sha)
    monkeypatch.setenv(av2.J_SCHEMA_ENV, str(schema_path))
    yield schema_sha


def test_original_j_schema_must_come_from_explicit_external_input(monkeypatch):
    monkeypatch.delenv(av2.J_SCHEMA_ENV, raising=False)
    with pytest.raises(av2.ExternalInputRequired) as exc:
        av2.load_external_j_schema()
    assert exc.value.reason == "J_SCHEMA_EXTERNAL_INPUT_REQUIRED"
    # No copy is bundled next to the module under any likely artifact name.
    package_dir = Path(av2.__file__).resolve().parent
    bundled = [
        p
        for p in package_dir.rglob("*")
        if p.is_file()
        and "artifact_v2" in p.name.lower()
        and p.suffix.lower() == ".json"
    ]
    assert bundled == []


def test_external_j_schema_rejects_forged_digest(tmp_path):
    path, wrong_sha = _write_synthetic_schema(tmp_path, variant="forged")
    assert wrong_sha != av2.FROZEN_J_SCHEMA_SHA256
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.load_external_j_schema(path)
    assert exc.value.reason == "J_SCHEMA_DIGEST_MISMATCH"
    assert exc.value.code == "E01"


def test_real_frozen_fingerprint_rejects_synthetic_schema(tmp_path, monkeypatch):
    # The production constant is the SDD-frozen value; synthetic doubles are
    # rejected when the real fingerprint is in force (no override parameter).
    monkeypatch.setattr(av2, "FROZEN_J_SCHEMA_SHA256", REAL_FROZEN_J_SCHEMA_SHA256)
    schema_path, schema_sha = _write_synthetic_schema(tmp_path, variant="not-real")
    assert schema_sha != REAL_FROZEN_J_SCHEMA_SHA256
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.load_external_j_schema(schema_path)
    assert exc.value.reason == "J_SCHEMA_DIGEST_MISMATCH"
    with pytest.raises(av2.ArtifactV2Error) as exc2:
        av2.validate_j_original({}, schema_path=schema_path)
    assert exc2.value.reason == "J_SCHEMA_DIGEST_MISMATCH"


def test_original_layer_accepts_looser_j_payload_than_new_layer(tmp_path):
    schema_path, schema_sha = _write_synthetic_schema(tmp_path)
    # Old J regex accepts any 36 chars from [0-9a-f-]; sub-objects do not forbid
    # extra fields and config_version/created_at are optional in the old layer.
    loose_payload = {
        "artifact_id": "1" * 36,
        "name": "loose legacy artifact",
        "contracts_version": "1.0.0",
        "gate_status": "PENDING",
        "config_version": CONFIG_VERSION,
        "created_at": "2026-12-27T12:00:00+08:00",
        "python_artifact": {
            "path": "legacy/strategy.py",
            "sha256": "a" * 64,
            "legacy_note": "allowed in original J sub-object",
        },
    }
    old_result = av2.validate_j_original(loose_payload, schema_path=schema_path)
    assert old_result["validator"] == "jsonschema.Draft202012Validator"
    assert old_result["schema_sha256"] == schema_sha

    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_new_artifact_document(loose_payload)
    assert exc.value.reason == "NON_CANONICAL_UUID"

    # Canonical UUID + required fields, but sub-object extra field: old passes, new rejects.
    canonical_payload = {
        "artifact_id": ARTIFACT_ID,
        "name": "canonical but extra sub-object field",
        "contracts_version": "1.0.0",
        "gate_status": "PENDING",
        "config_version": CONFIG_VERSION,
        "created_at": "2026-12-27T12:00:00+08:00",
        "python_artifact": {
            "path": "python/strategy.py",
            "sha256": "a" * 64,
            "legacy_note": "allowed in original J sub-object",
        },
    }
    av2.validate_j_original(canonical_payload, schema_path=schema_path)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_new_artifact_document(canonical_payload)
    assert exc.value.reason == "EXTRA_FIELD"

    # Missing config_version/created_at: old passes, new rejects.
    missing_payload = copy.deepcopy(canonical_payload)
    missing_payload["python_artifact"].pop("legacy_note")
    missing_payload.pop("config_version")
    missing_payload.pop("created_at")
    av2.validate_j_original(missing_payload, schema_path=schema_path)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_new_artifact_document(missing_payload)
    assert exc.value.reason == "MISSING_FIELD"


def test_golden_validation_uses_original_layer_only(tmp_path, monkeypatch):
    schema_path, schema_sha = _write_synthetic_schema(tmp_path)
    golden_dir = tmp_path / "synthetic-golden"
    golden_dir.mkdir()
    loose_payload = {
        "artifact_id": "1" * 36,
        "name": "golden-style legacy fixture",
        "contracts_version": "1.0.0",
        "gate_status": "PENDING",
        "config_version": CONFIG_VERSION,
        "created_at": "2026-12-27T12:00:00+08:00",
        "python_artifact": {
            "path": "legacy/strategy.py",
            "sha256": "a" * 64,
            "legacy_note": "only original layer sees this fixture",
        },
    }
    # Non-matching entries in a mixed directory must be ignored without parsing.
    (golden_dir / "order_event.golden.json").write_bytes(b"{not-valid-json")
    (golden_dir / "strategy_artifact_v2.legacy.json").write_bytes(
        _json_bytes(loose_payload)
    )
    result = av2.validate_j_golden_fixtures(golden_dir, schema_path=schema_path)
    assert result["layer"] == "original-j-compatibility-only"
    assert result["results"] == [
        {"fixture": "strategy_artifact_v2.legacy.json", "passed": True}
    ]
    assert result["schema_sha256"] == schema_sha
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_new_artifact_document(loose_payload)
    assert exc.value.reason == "NON_CANONICAL_UUID"

    # Isolate from a real external GOLDEN_DIR: explicit None must fail closed.
    monkeypatch.delenv(av2.J_GOLDEN_DIR_ENV, raising=False)
    with pytest.raises(av2.ExternalInputRequired) as exc:
        av2.validate_j_golden_fixtures(None)
    assert exc.value.reason == "J_GOLDEN_EXTERNAL_INPUT_REQUIRED"


def test_golden_single_matching_file_and_no_match_rejected(tmp_path):
    schema_path, schema_sha = _write_synthetic_schema(tmp_path)
    single = tmp_path / "strategy_artifact_v2.single.json"
    single.write_bytes(_json_bytes({
        "artifact_id": "1" * 36,
        "name": "single legacy golden",
        "contracts_version": "1.0.0",
        "gate_status": "PENDING",
        "python_artifact": {"path": "legacy/strategy.py", "sha256": "a" * 64},
    }))
    result = av2.validate_j_golden_fixtures(single, schema_path=schema_path)
    assert result["results"] == [{"fixture": single.name, "passed": True}]
    assert result["golden_source"] == str(single.resolve())
    assert result["golden_pattern"] == av2.GOLDEN_FILE_GLOB
    assert result["schema_sha256"] == schema_sha

    # Empty directory, directory with only non-matching files, and a single
    # non-matching file all reject as empty match.
    empty = tmp_path / "empty"
    empty.mkdir()
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    (mixed / "order_event.golden.json").write_bytes(b"{bad-json")
    (mixed / "other_fixture.json").write_text("{}", encoding="utf-8")
    nonmatching_file = mixed / "order_event.golden.json"
    for source in (empty, mixed, nonmatching_file):
        with pytest.raises(av2.ArtifactV2Error) as exc:
            av2.validate_j_golden_fixtures(source, schema_path=schema_path)
        assert exc.value.reason == "J_GOLDEN_NO_MATCH"
        assert exc.value.code == "E01"


_REAL_INPUTS_MISSING = not (
    os.environ.get(av2.J_SCHEMA_ENV)
    and os.environ.get(av2.J_GOLDEN_DIR_ENV)
)
real_inputs_skip = pytest.mark.skipif(
    _REAL_INPUTS_MISSING,
    reason=(
        "real external J/golden inputs not supplied; real integration is not "
        "replaced by the synthetic test double"
    ),
)


def _real_schema_and_golden_dir() -> tuple[Path, Path]:
    schema = Path(os.environ[av2.J_SCHEMA_ENV])
    golden_dir = Path(os.environ[av2.J_GOLDEN_DIR_ENV])
    assert schema.is_file()
    assert golden_dir.is_dir()
    return schema, golden_dir


@pytest.mark.skipif(
    not (
        os.environ.get("PATH_B_ARTIFACT_V2_SCHEMA")
        and os.environ.get("PATH_B_ARTIFACT_V2_GOLDEN_DIR")
    ),
    reason=(
        "GAP: no legal local copy of original J schema / golden fixtures was "
        "supplied as explicit external inputs; synthetic double cannot substitute"
    ),
)
def test_real_external_original_j_schema_and_goldens():
    schema, digest, _ = av2.load_external_j_schema()
    assert digest == av2.FROZEN_J_SCHEMA_SHA256 == REAL_FROZEN_J_SCHEMA_SHA256
    result = av2.validate_j_golden_fixtures()
    assert result["layer"] == "original-j-compatibility-only"
    assert result["schema_sha256"] == av2.FROZEN_J_SCHEMA_SHA256
    assert result["results"] == [
        {"fixture": "strategy_artifact_v2.golden.json", "passed": True}
    ]
    assert schema  # non-empty schema object loaded from external input


@real_inputs_skip
def test_real_external_single_file_golden_validation():
    schema_path, golden_dir = _real_schema_and_golden_dir()
    single = golden_dir / "strategy_artifact_v2.golden.json"
    assert single.is_file()
    result = av2.validate_j_golden_fixtures(single, schema_path=schema_path)
    assert result["schema_sha256"] == REAL_FROZEN_J_SCHEMA_SHA256
    assert result["golden_source"] == str(single.resolve())
    assert result["results"] == [{"fixture": single.name, "passed": True}]
    payload = av2.parse_json_bytes(single.read_bytes(), path_label=str(single))
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_new_artifact_document(payload)
    assert exc.value.reason == "ARTIFACT_PATH_NOT_ALLOWED"


@real_inputs_skip
def test_real_external_mixed_directory_golden_validation():
    schema_path, golden_dir = _real_schema_and_golden_dir()
    nonmatching = [
        p.name for p in golden_dir.glob("*.json")
        if not p.name.startswith("strategy_artifact_v2") or not p.name.endswith(".json")
    ]
    assert nonmatching, "expected a mixed fixtures directory"
    result = av2.validate_j_golden_fixtures(golden_dir, schema_path=schema_path)
    assert result["schema_sha256"] == REAL_FROZEN_J_SCHEMA_SHA256
    assert result["results"] == [
        {"fixture": "strategy_artifact_v2.golden.json", "passed": True}
    ]
    returned_names = {item["fixture"] for item in result["results"]}
    assert returned_names.isdisjoint(set(nonmatching))


# ---------------------------------------------------------------------------
# New package strict artifact document
# ---------------------------------------------------------------------------


def test_new_artifact_document_rejects_extra_fields_and_bad_refs():
    good = _base_artifact(
        "sealed",
        gate_status="PENDING",
        parity_verdict="PASS",
        rust_status=None,
        python_sha="a" * 64,
        rlib=b"x",
    )
    av2.validate_new_artifact_document(good)

    cases = []
    mutated = copy.deepcopy(good)
    mutated["extra"] = 1
    cases.append((mutated, "EXTRA_FIELD"))
    mutated = copy.deepcopy(good)
    mutated["python_artifact"]["extra"] = 1
    cases.append((mutated, "EXTRA_FIELD"))
    mutated = copy.deepcopy(good)
    mutated["rust_artifact"]["extra"] = 1
    cases.append((mutated, "EXTRA_FIELD"))
    mutated = copy.deepcopy(good)
    mutated["rust_artifact"]["status"] = "pending"
    cases.append((mutated, "RUST_PENDING_REF_MUST_BE_OMITTED"))
    mutated = copy.deepcopy(good)
    mutated["python_artifact"]["path"] = "../strategy.py"
    cases.append((mutated, "PATH_TRAVERSAL"))
    mutated = copy.deepcopy(good)
    mutated["python_artifact"]["path"] = "other/strategy.py"
    cases.append((mutated, "ARTIFACT_PATH_NOT_ALLOWED"))
    mutated = copy.deepcopy(good)
    mutated["rust_artifact"]["path"] = "python/strategy.py"
    cases.append((mutated, "ARTIFACT_PATH_NOT_ALLOWED"))
    mutated = copy.deepcopy(good)
    del mutated["config_version"]
    cases.append((mutated, "MISSING_FIELD"))
    mutated = copy.deepcopy(good)
    del mutated["created_at"]
    cases.append((mutated, "MISSING_FIELD"))
    mutated = copy.deepcopy(good)
    mutated["contracts_version"] = "2.0.0"
    cases.append((mutated, "UNSUPPORTED_CONTRACTS_VERSION"))
    mutated = copy.deepcopy(good)
    mutated["gate_status"] = "UNKNOWN"
    cases.append((mutated, "INVALID_GATE_STATUS"))
    mutated = copy.deepcopy(good)
    mutated["python_artifact"]["sha256"] = "A" * 64
    cases.append((mutated, "INVALID_SHA256"))
    for payload, reason in cases:
        with pytest.raises(av2.ArtifactV2Error) as exc:
            av2.validate_new_artifact_document(payload)
        assert exc.value.reason == reason


# ---------------------------------------------------------------------------
# Happy path, byte verification, mandatory J, staged packages
# ---------------------------------------------------------------------------


def test_valid_sealed_package_has_no_gap_and_all_digests(tmp_path, synthetic_frozen_j):
    root, pkg, manifest, report = build_valid(tmp_path)
    assert report.stage == "sealed"
    assert report.gate_status == "PENDING"
    assert report.rust_status == "parity-passed"
    assert report.file_count == len(manifest["files"])
    assert report.manifest_sha256 == av2.compute_manifest_sha256(pkg)
    assert report.j_schema_sha256 == av2.FROZEN_J_SCHEMA_SHA256 == synthetic_frozen_j
    assert not hasattr(report, "gaps")
    assert "gaps" not in report.to_dict()
    # Every file is hash-verified against actual bytes.
    for entry in manifest["files"]:
        data = (pkg / entry["path"]).read_bytes()
        assert len(data) == entry["size"]
        assert _sha(data) == entry["sha256"]
    assert root == tmp_path / "e"
    assert pkg.parent.name == ARTIFACT_ID and pkg.name == RUN_ID


def test_build_requires_external_original_j_schema_fail_closed(tmp_path, monkeypatch):
    monkeypatch.delenv(av2.J_SCHEMA_ENV, raising=False)
    with pytest.raises(av2.ExternalInputRequired) as exc:
        build_package(tmp_path)
    assert exc.value.reason == "J_SCHEMA_EXTERNAL_INPUT_REQUIRED"
    final_dir = tmp_path / "e" / ARTIFACT_ID / RUN_ID
    assert not final_dir.exists()
    # No staging residue published.
    artifact_dir = tmp_path / "e" / ARTIFACT_ID
    assert artifact_dir.exists()
    assert list(artifact_dir.iterdir()) == []
    # Explicit j_schema_path=None when env is absent is still not a bypass.
    with pytest.raises(av2.ExternalInputRequired) as exc2:
        build_package(tmp_path / "en", j_schema_path=None)
    assert exc2.value.reason == "J_SCHEMA_EXTERNAL_INPUT_REQUIRED"
    assert not (
        tmp_path / "en" / "e" / ARTIFACT_ID / RUN_ID
    ).exists()


def test_missing_j_rejected_by_validate_promotion_deployment_and_checkout(
    tmp_path, monkeypatch
):
    _, pkg, _, _ = build_valid(tmp_path / "valid")
    receipt = av2.build_outer_review_receipt(
        pkg, reviewer="reviewer", verdict="PASS", reference="ref"
    )
    monkeypatch.delenv(av2.J_SCHEMA_ENV, raising=False)
    calls = [
        lambda: av2.validate_package(pkg),
        lambda: av2.validate_package(pkg, j_schema_path=None),
        lambda: av2.validate_promotion(pkg, target="paper"),
        lambda: av2.validate_deployment(pkg, target="paper"),
        lambda: av2.validate_promotion(pkg, target="live"),
        lambda: av2.validate_outer_review_receipt(receipt, pkg),
        lambda: av2.build_outer_review_receipt(
            pkg, reviewer="reviewer", verdict="PASS", reference="ref"
        ),
    ]
    for call in calls:
        with pytest.raises(av2.ExternalInputRequired) as exc:
            call()
        assert exc.value.reason == "J_SCHEMA_EXTERNAL_INPUT_REQUIRED"
    # Env path pointing nowhere is also fail-closed.
    monkeypatch.setenv(av2.J_SCHEMA_ENV, str(tmp_path / "absent-schema.json"))
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "J_SCHEMA_EXTERNAL_INPUT_MISSING"


def test_wrong_j_digest_rejected_all_formal_entrypoints(tmp_path, monkeypatch):
    _, pkg, _, _ = build_valid(tmp_path / "valid")
    receipt = av2.build_outer_review_receipt(
        pkg, reviewer="reviewer", verdict="PASS", reference="ref"
    )
    wrong_path, wrong_sha = _write_synthetic_schema(tmp_path, variant="wrong-formal")
    assert wrong_sha != av2.FROZEN_J_SCHEMA_SHA256

    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(tmp_path / "pkg-bad", j_schema_path=wrong_path)
    assert exc.value.reason == "J_SCHEMA_DIGEST_MISMATCH"
    assert not (
        tmp_path / "pkg-bad" / "e" / ARTIFACT_ID / RUN_ID
    ).exists()

    calls = [
        lambda: av2.validate_package(pkg, j_schema_path=wrong_path),
        lambda: av2.validate_promotion(pkg, target="paper", j_schema_path=wrong_path),
        lambda: av2.validate_deployment(pkg, target="paper", j_schema_path=wrong_path),
        lambda: av2.validate_outer_review_receipt(
            receipt, pkg, j_schema_path=wrong_path
        ),
        lambda: av2.build_outer_review_receipt(
            pkg,
            reviewer="reviewer",
            verdict="PASS",
            reference="ref",
            j_schema_path=wrong_path,
        ),
    ]
    for call in calls:
        with pytest.raises(av2.ArtifactV2Error) as exc:
            call()
        assert exc.value.reason == "J_SCHEMA_DIGEST_MISMATCH"

    # Env path with a mismatched digest rejects default build/validate too.
    monkeypatch.setenv(av2.J_SCHEMA_ENV, str(wrong_path))
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(tmp_path / "pkg-bad2")
    assert exc.value.reason == "J_SCHEMA_DIGEST_MISMATCH"
    assert not (
        tmp_path / "pkg-bad2" / "e" / ARTIFACT_ID / RUN_ID
    ).exists()
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "J_SCHEMA_DIGEST_MISMATCH"


def test_validator_unavailable_rejected_all_formal_entrypoints(tmp_path, monkeypatch):
    _, pkg, _, _ = build_valid(tmp_path / "valid")
    receipt = av2.build_outer_review_receipt(
        pkg, reviewer="reviewer", verdict="PASS", reference="ref"
    )
    monkeypatch.setitem(sys.modules, "jsonschema", None)
    with pytest.raises(av2.ExternalInputRequired) as exc:
        build_package(tmp_path / "pkg-bad")
    assert exc.value.reason == "J_SCHEMA_VALIDATOR_UNAVAILABLE"
    assert not (
        tmp_path / "pkg-bad" / "e" / ARTIFACT_ID / RUN_ID
    ).exists()
    calls = [
        lambda: av2.validate_package(pkg),
        lambda: av2.validate_promotion(pkg, target="paper"),
        lambda: av2.validate_deployment(pkg, target="paper"),
        lambda: av2.validate_outer_review_receipt(receipt, pkg),
        lambda: av2.build_outer_review_receipt(
            pkg, reviewer="reviewer", verdict="PASS", reference="ref"
        ),
    ]
    for call in calls:
        with pytest.raises(av2.ExternalInputRequired) as exc:
            call()
        assert exc.value.reason == "J_SCHEMA_VALIDATOR_UNAVAILABLE"


def test_formal_entrypoints_expose_no_bypass_parameters_or_gap_marker(
    tmp_path, synthetic_frozen_j
):
    forbidden = (
        "require_j_schema",
        "expected_j_schema_sha256",
        "expected_schema_sha256",
        "expected_sha256",
    )
    for fn in (
        av2.load_external_j_schema,
        av2.validate_j_original,
        av2.validate_j_golden_fixtures,
        av2.validate_package,
        av2.validate_promotion,
        av2.validate_deployment,
        av2.build_outer_review_receipt,
        av2.validate_outer_review_receipt,
        av2.ArtifactPackageBuilder.seal,
    ):
        params = inspect.signature(fn).parameters
        for name in forbidden:
            assert name not in params, f"{fn.__name__} exposes bypass param {name}"
    assert "j_schema_path" in inspect.signature(av2.ArtifactPackageBuilder.seal).parameters

    source = Path(av2.__file__).read_text(encoding="utf-8")
    assert "J_ORIGINAL_SCHEMA_NOT_VERIFIED" not in source
    for name in forbidden:
        assert name not in source
    assert REAL_FROZEN_J_SCHEMA_SHA256 in source

    _, pkg, _, _ = build_valid(tmp_path / "bypass-args")
    with pytest.raises(TypeError):
        av2.validate_package(pkg, require_j_schema=False)
    with pytest.raises(TypeError):
        av2.validate_package(pkg, expected_j_schema_sha256=REAL_FROZEN_J_SCHEMA_SHA256)
    with pytest.raises(TypeError):
        av2.validate_promotion(pkg, target="paper", require_j_schema=False)
    with pytest.raises(TypeError):
        av2.validate_deployment(pkg, target="paper", require_j_schema=False)
    schema_path, _ = _write_synthetic_schema(tmp_path)
    with pytest.raises(TypeError):
        av2.load_external_j_schema(schema_path, expected_sha256=REAL_FROZEN_J_SCHEMA_SHA256)
    with pytest.raises(TypeError):
        av2.validate_j_original({}, expected_schema_sha256=REAL_FROZEN_J_SCHEMA_SHA256)
    with pytest.raises(TypeError):
        av2.validate_j_golden_fixtures(
            None, expected_schema_sha256=REAL_FROZEN_J_SCHEMA_SHA256
        )

    builder = av2.ArtifactPackageBuilder(tmp_path / "bb", ARTIFACT_ID, RUN_ID)
    try:
        builder.add_bytes("strategy_artifact_v2.json", _json_bytes(
            _base_artifact(
                "source",
                gate_status="PENDING",
                parity_verdict="PASS",
                rust_status=None,
                python_sha="a" * 64,
                rlib=None,
            )
        ))
        with pytest.raises(TypeError):
            builder.seal({}, require_j_schema=False)
        with pytest.raises(TypeError):
            builder.seal({}, expected_j_schema_sha256=REAL_FROZEN_J_SCHEMA_SHA256)
        assert not (
            tmp_path / "bb" / ARTIFACT_ID / RUN_ID
        ).exists()
    finally:
        builder.abort()


def test_stage_progression_source_rust_built_evidence_sealed(tmp_path):
    stages = []
    for index, stage in enumerate(("source", "rust", "built")):
        root = tmp_path / f"z{index}"
        _, pkg, manifest, report = build_valid(
            root, stage=stage, gate_status="PENDING", parity_verdict="PASS"
        )
        assert report.stage == stage
        assert report.rust_status == ("built" if stage == "built" else None)
        assert manifest["fixture"] is None
        stages.append(stage)

    # Evidence stage with FAIL parity: stays built, round marked failed, not sealed.
    root = tmp_path / "ef"
    _, pkg_fail, manifest_fail, report_fail = build_valid(
        root, stage="evidence", gate_status="PENDING", parity_verdict="FAIL"
    )
    assert report_fail.stage == "evidence"
    assert report_fail.rust_status == "built"
    assert "evidence/parity.json" in report_fail.file_digests
    # Changing declared stage to sealed without a PASS parity is rejected.
    mutated = copy.deepcopy(manifest_fail)
    mutated["stage"] = "sealed"
    _write_manifest(pkg_fail, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg_fail)
    assert exc.value.reason == "SEALED_PARITY_REQUIRED"

    # Sealed PASS stage: parity-passed.
    root = tmp_path / "es"
    _, pkg_sealed, manifest_sealed, report_sealed = build_valid(
        root, stage="sealed", gate_status="PENDING", parity_verdict="PASS"
    )
    assert report_sealed.stage == "sealed"
    assert report_sealed.rust_status == "parity-passed"


@pytest.mark.parametrize("stage", ("source", "rust", "built"))
@pytest.mark.parametrize("field", ("fixture", "calendar", "tick_table"))
def test_early_stage_rejects_non_null_fixture_calendar_tick_table(
    tmp_path, stage, field
):
    values = {
        "fixture": {
            "fixture_hash": FIXTURE_HASH,
            "days": 252,
            "years": 2,
            "path": "inputs",
        },
        "calendar": {
            "calendar_id": "ashare-2025-synthetic",
            "sha256": CAL_SHA,
            "source": "synthetic-calendar",
        },
        "tick_table": {"path": "tick_table.json", "sha256": CAL_SHA},
    }

    def mutate(manifest):
        manifest[field] = copy.deepcopy(values[field])

    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(tmp_path / "s", stage=stage, manifest_mutator=mutate)
    assert exc.value.reason == "STAGE_CONTRADICTION"
    assert exc.value.path == f"protocol.{field}"
    assert exc.value.stage == stage
    assert not (
        tmp_path / "s" / "e" / ARTIFACT_ID / RUN_ID
    ).exists()


def test_state_contradictions_blocked(tmp_path):
    # Built stage claiming parity-passed without sealed/evidence parity PASS.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c1",
            stage="built",
            rust_status="parity-passed",
        )
    assert exc.value.reason == "STATE_CONTRADICTION"

    # Sealed stage with parity PASS but J claims built.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c2",
            stage="sealed",
            parity_verdict="PASS",
            rust_status="built",
        )
    assert exc.value.reason == "STATE_CONTRADICTION"

    # Sealed stage with parity FAIL cannot be sealed.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c3",
            stage="sealed",
            parity_verdict="FAIL",
            rust_status="built",
        )
    assert exc.value.reason in ("STATE_CONTRADICTION", "SEALED_PARITY_REQUIRED")

    # Built stage with Rust reference omitted.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c4",
            stage="built",
            j_mutator=lambda doc: doc.pop("rust_artifact"),
        )
    assert exc.value.reason == "RUST_REFERRED_MISSING"

    # Rust stage must omit the Rust reference until build.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c5",
            stage="rust",
            j_mutator=lambda doc: doc.__setitem__(
                "rust_artifact",
                {
                    "path": "build/engine.rlib",
                    "sha256": "0" * 64,
                    "status": "built",
                },
            ),
        )
    assert exc.value.reason == "STATE_CONTRADICTION"

    # Build evidence status failed.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c6",
            stage="built",
            build_overrides={"status": "failed"},
        )
    assert exc.value.reason == "BUILD_STATE_CONTRADICTION"

    # Build evidence bound to another library digest.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c7",
            stage="built",
            build_overrides={"rust_artifact_sha256": "f" * 64},
        )
    assert exc.value.reason == "BUILD_STATE_CONTRADICTION"

    # Build evidence bound to another trading commit.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "c8",
            stage="built",
            build_overrides={"trading_core_commit": "9" * 40},
        )
    assert exc.value.reason == "BUILD_STATE_CONTRADICTION"


def test_parity_evidence_must_bind_same_build_and_fixture(tmp_path):
    cases = [
        ({"fixture_hash": "f" * 64}, "PARITY_BINDING_MISMATCH"),
        ({"rust_artifact_sha256": "f" * 64}, "PARITY_BINDING_MISMATCH"),
        ({"strategy_artifact_sha256": "f" * 64}, "PARITY_BINDING_MISMATCH"),
        ({"days": 100}, "INVALID_TYPE"),
        ({"years": 1}, "INVALID_TYPE"),
        ({"verdict": "MAYBE"}, "INVALID_PARITY_VERDICT"),
    ]
    for index, (overrides, reason) in enumerate(cases):
        with pytest.raises(av2.ArtifactV2Error) as exc:
            build_package(
                tmp_path / f"p{index}",
                stage="sealed",
                parity_overrides=overrides,
            )
        assert exc.value.reason == reason


def test_stage_file_ordering_blocks_future_files(tmp_path):
    # A valid source package, then a later-stage build file listed at source.
    source_files = _base_files("source", parity_verdict="PASS")
    artifact_doc = _base_artifact(
        "source",
        gate_status="PENDING",
        parity_verdict="PASS",
        rust_status=None,
        python_sha=_sha(source_files["python/strategy.py"]),
        rlib=None,
    )
    artifact_bytes = _json_bytes(artifact_doc)
    mapping = {
        "artifact_id": ARTIFACT_ID,
        "strategy_id": STRATEGY_ID,
        "strategy_version": STRATEGY_VERSION,
        "config_version": CONFIG_VERSION,
        "capital_key": STRATEGY_ID,
        "prefix": "b_" + _sha(STRATEGY_ID.encode("utf-8")),
        "spec_sha256": _sha(source_files["source/spec.json"]),
        "ir_sha256": _sha(source_files["source/ir.json"]),
        "config_sha256": _sha(source_files["source/config.json"]),
    }
    manifest = {
        "manifest_version": "b.manifest.v1",
        "phase": "phase1",
        "usage": "offline-only",
        "stage": "source",
        "artifact_id": ARTIFACT_ID,
        "run_id": RUN_ID,
        "gate_bypassed": False,
        "gate_status": "PENDING",
        "gate": _default_gate("PENDING"),
        "shadow_status": "NOT_RUN",
        "strategy_config_mapping": mapping,
        "source_versions": {
            "quantstudio_commit": STUDIO_COMMIT,
            "strategy_spec_version": STRATEGY_VERSION,
            "strategy_ir_version": "1.0",
        },
        "toolchain": {"python": "3.11", "packaging": "w1"},
        "algorithm": {
            "adjustment": "same-source-pre",
            "signal_clock": "market_open",
            "rounding": "half-to-even-2dp",
        },
        "fixture": None,
        "calendar": None,
        "tick_table": None,
        "hashes": {
            "trading_core_commit": CORE_COMMIT,
            "strategy_artifact": _sha(artifact_bytes),
            "contracts_version": {
                "version": "1.0.0",
                "j_schema_sha256": av2.FROZEN_J_SCHEMA_SHA256,
            },
            "execution_binary": None,
        },
    }
    # Control: same manifest without the future build file validates.
    control = av2.ArtifactPackageBuilder(tmp_path / "st-control", ARTIFACT_ID, RUN_ID)
    control.add_bytes("strategy_artifact_v2.json", artifact_bytes)
    for rel, data in sorted(source_files.items()):
        control.add_bytes(rel, data)
    assert control.seal(manifest).stage == "source"

    builder = av2.ArtifactPackageBuilder(tmp_path / "st", ARTIFACT_ID, RUN_ID)
    builder.add_bytes("strategy_artifact_v2.json", artifact_bytes)
    for rel, data in sorted(source_files.items()):
        builder.add_bytes(rel, data)
    builder.add_bytes("build/engine.rlib", b"rlib")
    with pytest.raises(av2.ArtifactV2Error) as exc:
        builder.seal(manifest)
    assert exc.value.reason == "STAGE_CONTRADICTION"
    assert not (tmp_path / "st" / ARTIFACT_ID / RUN_ID).exists()


# ---------------------------------------------------------------------------
# Dual refs, tamper, links, collisions, omission, overwrite
# ---------------------------------------------------------------------------


def test_dual_reference_hash_mismatch_rejected_for_python_and_rust(tmp_path):
    _, pkg, manifest, _ = build_valid(tmp_path / "py")
    # Tamper python bytes and also update manifest file digest so that only the
    # J dual reference disagrees.
    tampered = b"def on_bar():\n    return 'evil'\n"
    (pkg / "python/strategy.py").write_bytes(tampered)
    mutated = _read_manifest(pkg)
    for entry in mutated["files"]:
        if entry["path"] == "python/strategy.py":
            entry["size"] = len(tampered)
            entry["sha256"] = _sha(tampered)
    _write_manifest(pkg, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "DUAL_REF_HASH_MISMATCH"

    _, pkg2, _, _ = build_valid(tmp_path / "rs")
    tampered_lib = b"EVIL-RLIB"
    (pkg2 / "build/engine.rlib").write_bytes(tampered_lib)
    mutated2 = _read_manifest(pkg2)
    for entry in mutated2["files"]:
        if entry["path"] == "build/engine.rlib":
            entry["size"] = len(tampered_lib)
            entry["sha256"] = _sha(tampered_lib)
    _write_manifest(pkg2, mutated2)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg2)
    assert exc.value.reason == "DUAL_REF_HASH_MISMATCH"


def test_tamper_hash_size_and_lock_rejected(tmp_path):
    _, pkg, manifest, _ = build_valid(tmp_path / "t1")
    py = pkg / "python/strategy.py"
    original = py.read_bytes()
    py.write_bytes(original[:-1] + b"X")
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "HASH_MISMATCH"

    _, pkg2, _, _ = build_valid(tmp_path / "t2")
    mutated = _read_manifest(pkg2)
    mutated["files"][0]["size"] += 1
    _write_manifest(pkg2, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg2)
    assert exc.value.reason in ("SIZE_MISMATCH", "HASH_MISMATCH")

    _, pkg3, _, _ = build_valid(tmp_path / "t3")
    mutated3 = _read_manifest(pkg3)
    mutated3["hashes"]["strategy_artifact"] = "0" * 64
    _write_manifest(pkg3, mutated3)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg3)
    assert exc.value.reason == "LOCK_MISMATCH"


def test_j_manifest_gate_state_mismatch_rejected(tmp_path):
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "g1",
            gate_status="PENDING",
            j_mutator=lambda doc: doc.__setitem__("gate_status", "PASS"),
        )
    assert exc.value.reason == "GATE_STATE_CONTRADICTION"

    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "g2",
            gate_status="PENDING",
            j_mutator=lambda doc: doc.__setitem__("gate_status", "BYPASS"),
        )
    assert exc.value.reason in ("GATE_STATE_CONTRADICTION", "BYPASS_STATE_CONTRADICTION")


def test_symlink_file_and_directory_rejected(tmp_path):
    _, pkg, _, _ = build_valid(tmp_path / "s1")
    py = pkg / "python/strategy.py"
    outside = tmp_path / "outside.py"
    outside.write_bytes(b"outside content\n")
    py.unlink()
    try:
        os.symlink(outside, py)
    except OSError as exc:  # pragma: no cover - platform privilege
        pytest.skip(f"symlink creation unavailable: {exc}")
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "SYMLINK_REJECTED"

    _, pkg2, _, _ = build_valid(tmp_path / "s2")
    inputs_dir = pkg2 / "inputs"
    outside_dir = tmp_path / "outside_inputs"
    outside_dir.mkdir()
    (outside_dir / "x.json").write_bytes(b"{}\n")
    import shutil

    shutil.rmtree(inputs_dir)
    try:
        os.symlink(outside_dir, inputs_dir, target_is_directory=True)
    except OSError as exc:  # pragma: no cover - platform privilege
        pytest.skip(f"directory symlink creation unavailable: {exc}")
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg2)
    assert exc.value.reason == "SYMLINK_REJECTED"


def test_unlisted_missing_empty_and_stage_required_file_rejected(tmp_path):
    _, pkg, _, _ = build_valid(tmp_path / "u1")
    (pkg / "inputs/extra.txt").write_bytes(b"extra\n")
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "UNLISTED_FILE"

    _, pkg2, _, _ = build_valid(tmp_path / "u2")
    (pkg2 / "source/spec.json").unlink()
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg2)
    assert exc.value.reason == "MISSING_FILE"

    # Remove from both the filesystem and manifest -> stage-required file missing.
    _, pkg3, manifest3, _ = build_valid(tmp_path / "u3")
    (pkg3 / "source/spec.json").unlink()
    mutated3 = _read_manifest(pkg3)
    mutated3["files"] = [e for e in mutated3["files"] if e["path"] != "source/spec.json"]
    _write_manifest(pkg3, mutated3)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg3)
    assert exc.value.reason == "STAGE_REQUIRED_FILE_MISSING"

    # Manifest entry claiming size 0 -> empty file rejected in manifest layer.
    _, pkg4, _, _ = build_valid(tmp_path / "u4")
    mutated4 = _read_manifest(pkg4)
    mutated4["files"][0]["size"] = 0
    _write_manifest(pkg4, mutated4)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg4)
    assert exc.value.reason == "EMPTY_FILE"


def test_case_and_unicode_collisions_rejected(tmp_path):
    _, pkg, manifest, _ = build_valid(tmp_path / "col1")
    mutated = copy.deepcopy(manifest)
    original = next(e for e in mutated["files"] if e["path"].startswith("inputs/"))
    clone = dict(original)
    clone_a = dict(original)
    clone_a["path"] = "inputs/Test.json"
    clone_b = dict(original)
    clone_b["path"] = "inputs/test.json"
    mutated["files"].extend([clone_a, clone_b])
    _write_manifest(pkg, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "CASE_COLLISION"

    _, pkg2, manifest2, _ = build_valid(tmp_path / "col2")
    mutated2 = copy.deepcopy(manifest2)
    original2 = next(e for e in mutated2["files"] if e["path"].startswith("inputs/"))
    nfc = dict(original2)
    nfc["path"] = "inputs/caf\u00e9.json"
    nfd = dict(original2)
    nfd["path"] = "inputs/cafe\u0301.json"
    mutated2["files"].extend([nfc, nfd])
    _write_manifest(pkg2, mutated2)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg2)
    assert exc.value.reason == "UNICODE_COLLISION"


def test_manifest_path_escape_vectors_rejected(tmp_path):
    for index, bad_path in enumerate(
        ("../outside.json", "/abs/path", "C:/drive", "a\\b", "a/./b", "CON/x")
    ):
        _, pkg, _, _ = build_valid(tmp_path / f"esc-{index}")
        mutated = _read_manifest(pkg)
        mutated["files"][0]["path"] = bad_path
        _write_manifest(pkg, mutated)
        with pytest.raises(av2.ArtifactV2Error) as exc:
            av2.validate_package(pkg)
        assert exc.value.reason in (
            "PATH_TRAVERSAL",
            "PATH_ABSOLUTE",
            "PATH_ESCAPE",
            "INVALID_PATH",
        )


def test_overwrite_duplicate_and_builder_collision_rejected(tmp_path):
    root, pkg, _, _ = build_valid(tmp_path / "ov")
    before = (pkg / "python/strategy.py").read_bytes()
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.ArtifactPackageBuilder(root, ARTIFACT_ID, RUN_ID)
    assert exc.value.reason == "OVERWRITE_REFUSED"
    assert (pkg / "python/strategy.py").read_bytes() == before

    builder = av2.ArtifactPackageBuilder(tmp_path / "ov2", ARTIFACT_ID, RUN_ID)
    try:
        builder.add_bytes("inputs/Test.json", b'{"a":1}\n')
        with pytest.raises(av2.ArtifactV2Error) as exc:
            builder.add_bytes("inputs/Test.json", b'{"a":2}\n')
        assert exc.value.reason == "DUPLICATE_PATH"
        with pytest.raises(av2.ArtifactV2Error) as exc:
            builder.add_bytes("inputs/test.json", b'{"a":3}\n')
        assert exc.value.reason == "CASE_COLLISION"
        with pytest.raises(av2.ArtifactV2Error) as exc:
            builder.add_bytes("manifest.json", b"{}")
        assert exc.value.reason == "MANIFEST_SELF_WRITE"
        with pytest.raises(av2.ArtifactV2Error) as exc:
            builder.add_bytes("python/strategy.py", b"")
        assert exc.value.reason == "EMPTY_FILE"
    finally:
        builder.abort()
    assert not (tmp_path / "ov2" / ARTIFACT_ID / RUN_ID).exists()


def test_failed_seal_does_not_publish_and_cleans_staging(tmp_path):
    builder = av2.ArtifactPackageBuilder(tmp_path / "fs", ARTIFACT_ID, RUN_ID)
    builder.add_bytes("inputs/x.json", b"{}\n")
    with pytest.raises(av2.ArtifactV2Error):
        builder.seal({"manifest_version": "b.manifest.v1"})
    artifact_dir = tmp_path / "fs" / ARTIFACT_ID
    assert not (artifact_dir / RUN_ID).exists()
    assert list(artifact_dir.iterdir()) == []


# ---------------------------------------------------------------------------
# Manifest four locks, provenance and gate negatives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mutator,reason",
    [
        (lambda m: m["hashes"].pop("trading_core_commit"), "MISSING_FIELD"),
        (lambda m: m["hashes"].__setitem__("trading_core_commit", "not-a-commit"), "INVALID_COMMIT_LOCK"),
        (lambda m: m["hashes"].pop("strategy_artifact"), "MISSING_FIELD"),
        (lambda m: m["hashes"].pop("contracts_version"), "MISSING_FIELD"),
        (lambda m: m["hashes"].__setitem__("execution_binary", "short"), "INVALID_SHA256"),
        (lambda m: m["hashes"]["contracts_version"].__setitem__("version", "9.9.9"), "CONTRACT_LOCK_MISMATCH"),
        (lambda m: m["hashes"]["contracts_version"].__setitem__("j_schema_sha256", "0" * 64), "CONTRACT_LOCK_MISMATCH"),
        (lambda m: m.pop("gate"), "MISSING_FIELD"),
        (lambda m: m["gate"].pop("source"), "MISSING_FIELD"),
        (lambda m: m.pop("toolchain"), "MISSING_FIELD"),
        (lambda m: m["toolchain"].pop("python"), "MISSING_FIELD"),
        (lambda m: m.pop("algorithm"), "MISSING_FIELD"),
        (lambda m: m["algorithm"].__setitem__("adjustment", "post-adjusted"), "ALGORITHM_MISMATCH"),
        (lambda m: m.pop("strategy_config_mapping"), "MISSING_FIELD"),
        (lambda m: m["strategy_config_mapping"].__setitem__("capital_key", "other"), "MAPPING_CONTRADICTION"),
        (lambda m: m["strategy_config_mapping"].__setitem__("prefix", "b_" + "0" * 64), "MAPPING_CONTRADICTION"),
        (lambda m: m.pop("fixture"), "MISSING_FIELD"),
        (lambda m: m["fixture"].__setitem__("days", 251), "INVALID_TYPE"),
        (lambda m: m["fixture"].__setitem__("years", 1), "INVALID_TYPE"),
        (lambda m: m.pop("calendar"), "MISSING_FIELD"),
        (lambda m: m.pop("tick_table"), "MISSING_FIELD"),
        (lambda m: m.pop("source_versions"), "MISSING_FIELD"),
        (lambda m: m.pop("usage"), "MISSING_FIELD"),
        (lambda m: m.__setitem__("usage", "online"), "USAGE_NOT_OFFLINE_ONLY"),
        (lambda m: m.__setitem__("phase", "phase2"), "UNSUPPORTED_PHASE"),
        (lambda m: m.__setitem__("manifest_version", "x"), "UNSUPPORTED_MANIFEST_VERSION"),
        (lambda m: m.__setitem__("extra", 1), "EXTRA_FIELD"),
        (lambda m: m.__setitem__("manifest_sha256", "0" * 64), "EXTRA_FIELD"),
    ],
)
def test_manifest_provenance_and_lock_negative_cases(tmp_path, mutator, reason):
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(tmp_path / "m", manifest_mutator=mutator)
    assert exc.value.reason == reason


def test_execution_binary_shadow_and_environment_locks(tmp_path):
    # null binary requires NOT_RUN
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(tmp_path / "sh1", shadow_status="PASS")
    assert exc.value.reason == "SHADOW_CONTRADICTION"

    # null binary + NOT_RUN is valid but not promotable
    _, pkg, manifest, report = build_valid(tmp_path / "sh2")
    assert report.shadow_status == "NOT_RUN"
    assert manifest["hashes"]["execution_binary"] is None

    # non-null binary + shadow FAIL is valid but not promotable
    _, pkg_fail, _, _ = build_valid(
        tmp_path / "sh3",
        execution_binary=EXEC_BINARY_SHA,
        shadow_status="FAIL",
    )
    eligible, reasons = av2.check_promotion_eligibility(
        {**_read_manifest(pkg_fail), "rust_status": "parity-passed"}, target="paper"
    )
    assert eligible is False and any("SHADOW" in reason for reason in reasons)

    # environments optional: same lock accepted, drift rejected
    def same_envs(hashes):
        hashes["environments"] = {
            "python_env": {
                "contracts_version": "1.0.0",
                "j_schema_sha256": av2.FROZEN_J_SCHEMA_SHA256,
            },
            "other_env": {
                "contracts_version": "1.0.0",
                "j_schema_sha256": av2.FROZEN_J_SCHEMA_SHA256,
            },
        }

    _, _, manifest_env, _ = build_valid(tmp_path / "env-ok", hashes_mutator=same_envs)
    assert manifest_env["hashes"]["environments"]["python_env"]["j_schema_sha256"] == (
        av2.FROZEN_J_SCHEMA_SHA256
    )

    def drift_envs(hashes):
        hashes["environments"] = {
            "python_env": {
                "contracts_version": "1.0.0",
                "j_schema_sha256": av2.FROZEN_J_SCHEMA_SHA256,
            },
            "other_env": {
                "contracts_version": "1.0.0",
                "j_schema_sha256": "0" * 64,
            },
        }

    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(tmp_path / "env-drift", hashes_mutator=drift_envs)
    assert exc.value.reason == "CONTRACT_LOCK_MISMATCH"


@pytest.mark.parametrize(
    "gate_status,gate_override,reason",
    [
        ("PENDING", {"conversion_approved": True}, "GATE_APPROVAL_INCOMPLETE"),
        (
            "PENDING",
            {
                "bypass_approval": {
                    "approved": True,
                    "approved_by": "owner",
                    "reference": "ref",
                    "scope": "paper",
                    "approval_sha256": "d" * 64,
                }
            },
            "BYPASS_STATE_CONTRADICTION",
        ),
        ("PASS", {"r5_status": "FAIL"}, "GATE_APPROVAL_INCOMPLETE"),
        ("PASS", {"r6_status": "PENDING"}, "GATE_APPROVAL_INCOMPLETE"),
        ("PASS", {"conversion_approved": False}, "GATE_APPROVAL_INCOMPLETE"),
        (
            "PASS",
            {"approval_evidence": [{"kind": "r5", "receipt_id": "r5", "sha256": "1" * 64}]},
            "GATE_APPROVAL_EVIDENCE_MISSING",
        ),
        (
            "PASS",
            {"approval_evidence": []},
            "GATE_APPROVAL_EVIDENCE_MISSING",
        ),
        (
            "PASS",
            {
                "bypass_approval": {
                    "approved": True,
                    "approved_by": "owner",
                    "reference": "ref",
                    "scope": "paper",
                    "approval_sha256": "d" * 64,
                }
            },
            "BYPASS_STATE_CONTRADICTION",
        ),
        ("BYPASS", {"bypass_approval": None}, "BYPASS_APPROVAL_REQUIRED"),
        (
            "BYPASS",
            {
                "bypass_approval": {
                    "approved": False,
                    "approved_by": "owner",
                    "reference": "ref",
                    "scope": "paper",
                    "approval_sha256": "d" * 64,
                }
            },
            "BYPASS_APPROVAL_REQUIRED",
        ),
        (
            "BYPASS",
            {
                "bypass_approval": {
                    "approved": True,
                    "approved_by": "owner",
                    "reference": "ref",
                    "scope": "live",
                    "approval_sha256": "d" * 64,
                }
            },
            "BYPASS_SCOPE_FORBIDDEN",
        ),
        (
            "BYPASS",
            {
                "approval_evidence": [
                    {"kind": "bypass", "receipt_id": "b", "sha256": "f" * 64}
                ]
            },
            "BYPASS_APPROVAL_EVIDENCE_MISSING",
        ),
    ],
)
def test_gate_negative_cases(tmp_path, gate_status, gate_override, reason):
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "g",
            gate_status=gate_status,
            gate=gate_override,
        )
    assert exc.value.reason == reason


def test_pass_gate_bypassed_flag_and_missing_evidence(tmp_path):
    # PASS accompanied by gate_bypassed=true is a bypass state contradiction.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "gb-pass",
            gate_status="PASS",
            manifest_mutator=lambda m: m.__setitem__("gate_bypassed", True),
        )
    assert exc.value.reason == "BYPASS_STATE_CONTRADICTION"

    # BYPASS with gate_bypassed=false is rejected.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "gb-bypass",
            gate_status="BYPASS",
            manifest_mutator=lambda m: m.__setitem__("gate_bypassed", False),
        )
    assert exc.value.reason == "BYPASS_STATE_CONTRADICTION"

    # PENDING with gate_bypassed=true is rejected.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "gb-pending",
            manifest_mutator=lambda m: m.__setitem__("gate_bypassed", True),
        )
    assert exc.value.reason == "BYPASS_STATE_CONTRADICTION"


def test_approval_evidence_path_missing_and_tampered(tmp_path):
    # Path references an unlisted file -> rejected before hash check.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "ae1",
            approval_evidence_path="inputs/absent.json",
        )
    assert exc.value.reason == "APPROVAL_EVIDENCE_MISSING"

    # Path references a real listed file but digest is wrong -> reject.
    _, pkg, manifest, _ = build_valid(tmp_path / "ae2", approval_evidence_path="evidence/parity.json")
    # sanity: the package itself was valid only if digest matched; rebuild tampered version.
    mutated = _read_manifest(pkg)
    for item in mutated["gate"]["approval_evidence"]:
        if item.get("path") == "evidence/parity.json":
            item["sha256"] = "0" * 64
    _write_manifest(pkg, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "APPROVAL_EVIDENCE_MISMATCH"


def test_complete_pass_gate_package_valid(tmp_path):
    _, _, manifest, report = build_valid(
        tmp_path / "pass-ok",
        gate_status="PASS",
        execution_binary=EXEC_BINARY_SHA,
        shadow_status="PASS",
    )
    assert report.gate_status == "PASS"
    assert manifest["gate"]["r5_status"] == "PASS"
    assert manifest["gate"]["r6_status"] == "PASS"
    assert len(manifest["gate"]["approval_evidence"]) == 3


# ---------------------------------------------------------------------------
# BYPASS policy, live rejection, Phase 1 no deployment, outer receipt
# ---------------------------------------------------------------------------


def test_bypass_is_paper_only_and_phase1_rejects_all_deployment(tmp_path):
    _, pkg_bypass, manifest_bypass, report = build_valid(
        tmp_path / "bypass",
        gate_status="BYPASS",
        parity_verdict="PASS",
        execution_binary=EXEC_BINARY_SHA,
        shadow_status="PASS",
    )
    assert report.gate_bypassed is True
    assert report.gate_status == "BYPASS"
    manifest_policy = {**manifest_bypass, "rust_status": "parity-passed"}
    eligible_paper, reasons_paper = av2.check_promotion_eligibility(
        manifest_policy, target="paper"
    )
    assert eligible_paper is True and reasons_paper == []
    eligible_live, reasons_live = av2.check_promotion_eligibility(
        manifest_policy, target="live"
    )
    assert eligible_live is False and "BYPASS_LIVE_FORBIDDEN" in reasons_live
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_promotion(pkg_bypass, target="live")
    assert exc.value.reason == "BYPASS_LIVE_FORBIDDEN"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_promotion(pkg_bypass, target="paper")
    assert exc.value.reason == "PHASE1_DEPLOYMENT_FORBIDDEN"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_deployment(pkg_bypass, target="paper")
    assert exc.value.reason == "PHASE1_DEPLOYMENT_FORBIDDEN"

    # PENDING sealed package: never eligible; Phase 1 deployment rejected.
    _, pkg_pending, manifest_pending, _ = build_valid(tmp_path / "pending")
    pending_policy = {**manifest_pending, "rust_status": "parity-passed"}
    assert av2.check_promotion_eligibility(pending_policy, target="paper")[0] is False
    assert av2.check_promotion_eligibility(pending_policy, target="live")[0] is False
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_promotion(pkg_pending, target="paper")
    assert exc.value.reason == "PROMOTION_BLOCKED"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_deployment(pkg_pending, target="paper")
    assert exc.value.reason == "PHASE1_DEPLOYMENT_FORBIDDEN"

    # PASS split-package with all conditions: policy says eligible, Phase 1 blocks.
    _, pkg_pass, manifest_pass, _ = build_valid(
        tmp_path / "pass-full",
        gate_status="PASS",
        execution_binary=EXEC_BINARY_SHA,
        shadow_status="PASS",
    )
    pass_policy = {**manifest_pass, "rust_status": "parity-passed"}
    assert av2.check_promotion_eligibility(pass_policy, target="paper")[0] is True
    assert av2.check_promotion_eligibility(pass_policy, target="live")[0] is True
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_promotion(pkg_pass, target="live")
    assert exc.value.reason == "PHASE1_DEPLOYMENT_FORBIDDEN"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_promotion(pkg_pass, target="paper")
    assert exc.value.reason == "PHASE1_DEPLOYMENT_FORBIDDEN"

    # Failed G1 evidence package: valid at evidence stage, Phase 1 blocks deployment.
    _, pkg_fail, _, _ = build_valid(
        tmp_path / "fail-g1",
        stage="evidence",
        gate_status="BYPASS",
        parity_verdict="FAIL",
        execution_binary=EXEC_BINARY_SHA,
        shadow_status="PASS",
    )
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_deployment(pkg_fail, target="paper")
    assert exc.value.reason == "PHASE1_DEPLOYMENT_FORBIDDEN"


def test_bypass_cannot_skip_g1_or_gate_evidence(tmp_path):
    # BYPASS package with parity FAIL cannot be sealed.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "bg1",
            stage="sealed",
            gate_status="BYPASS",
            parity_verdict="FAIL",
            execution_binary=EXEC_BINARY_SHA,
            shadow_status="PASS",
        )
    assert exc.value.reason in ("STATE_CONTRADICTION", "SEALED_PARITY_REQUIRED")

    # BYPASS package without separate approval receipt is rejected.
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "bg2",
            gate_status="BYPASS",
            gate={"bypass_approval": None},
        )
    assert exc.value.reason == "BYPASS_APPROVAL_REQUIRED"

    # Bypass with parity PASS but shadow not PASS is not promotable even in policy.
    _, _, manifest_bypass, _ = build_valid(
        tmp_path / "bg3",
        gate_status="BYPASS",
        parity_verdict="PASS",
        execution_binary=EXEC_BINARY_SHA,
        shadow_status="NOT_RUN",
    )
    eligible, reasons = av2.check_promotion_eligibility(
        {**manifest_bypass, "rust_status": "parity-passed"}, target="paper"
    )
    assert eligible is False and "BYPASS_REQUIRES_SHADOW_PASS" in reasons

    # Bypass with null binary lock is not promotable.
    _, _, manifest_bypass2, _ = build_valid(
        tmp_path / "bg4",
        gate_status="BYPASS",
        parity_verdict="PASS",
        execution_binary=None,
        shadow_status="NOT_RUN",
    )
    eligible2, reasons2 = av2.check_promotion_eligibility(
        {**manifest_bypass2, "rust_status": "parity-passed"}, target="paper"
    )
    assert eligible2 is False and "BYPASS_REQUIRES_EXECUTION_BINARY_LOCK" in reasons2


def test_outer_receipt_locks_manifest_digest_and_manifest_not_self_hashed(tmp_path):
    _, pkg, manifest, _ = build_valid(tmp_path / "rc")
    assert "manifest_sha256" not in manifest
    assert all(entry["path"] != "manifest.json" for entry in manifest["files"])
    receipt = av2.build_outer_review_receipt(
        pkg,
        reviewer="independent-reviewer",
        verdict="CONDITIONAL_PASS",
        reference="review-ref-1",
    )
    assert receipt["manifest_sha256"] == av2.compute_manifest_sha256(pkg)
    validated = av2.validate_outer_review_receipt(receipt, pkg)
    assert validated["manifest_sha256"] == receipt["manifest_sha256"]

    # Modify manifest bytes after receipt -> digest lock fails.
    mutated = _read_manifest(pkg)
    mutated["gate"]["source"] = "tampered-after-receipt"
    _write_manifest(pkg, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_outer_review_receipt(receipt, pkg)
    assert exc.value.reason == "MANIFEST_DIGEST_MISMATCH"


def test_manifest_document_extras_and_self_listed_rejected(tmp_path):
    _, pkg, manifest, _ = build_valid(tmp_path / "ms")
    mutated = copy.deepcopy(manifest)
    mutated["files"].append(
        {"path": "manifest.json", "size": 1, "sha256": "0" * 64}
    )
    _write_manifest(pkg, mutated)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.validate_package(pkg)
    assert exc.value.reason == "MANIFEST_SELF_LISTED"


def test_json_parser_rejects_duplicate_keys_nonfinite_bom_and_jsonl_crlf():
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.parse_json_bytes(b'{"a":1,"a":2}', path_label="x.json")
    assert exc.value.reason == "DUPLICATE_JSON_KEY"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.parse_json_bytes(b'{"a": NaN}', path_label="x.json")
    assert exc.value.reason == "NON_FINITE_JSON"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.parse_json_bytes(b"\xef\xbb\xbf{}", path_label="x.json")
    assert exc.value.reason == "BOM_REJECTED"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.parse_jsonl_bytes(b'{"a":1}\r\n', path_label="x.jsonl")
    assert exc.value.reason == "INVALID_JSONL"
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.parse_jsonl_bytes(b"", path_label="x.jsonl")
    assert exc.value.reason == "EMPTY_FILE"


def test_package_inside_git_repo_rejected(tmp_path):
    fake_repo = tmp_path / "repo"
    (fake_repo / ".git").mkdir(parents=True)
    with pytest.raises(av2.ArtifactV2Error) as exc:
        av2.ArtifactPackageBuilder(fake_repo, ARTIFACT_ID, RUN_ID)
    assert exc.value.reason == "PACKAGE_INSIDE_GIT_REPO"


def test_source_config_contradiction_and_mapping_hash_contradiction(tmp_path):
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "cfg",
            config_overrides={"strategy_id": "other_strategy"},
        )
    assert exc.value.reason == "MAPPING_CONTRADICTION"

    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "map",
            mapping_mutator=lambda m: m.__setitem__("spec_sha256", "0" * 64),
        )
    assert exc.value.reason == "MAPPING_CONTRADICTION"


def test_tick_table_and_fixture_path_binding(tmp_path):
    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "tt",
            tick_table_overrides={"sha256": "0" * 64},
        )
    assert exc.value.reason == "TICK_TABLE_MISMATCH"

    with pytest.raises(av2.ArtifactV2Error) as exc:
        build_package(
            tmp_path / "fx",
            fixture_overrides={"path": "inputs/does_not_exist.json"},
        )
    assert exc.value.reason == "FIXTURE_PATH_MISSING"
