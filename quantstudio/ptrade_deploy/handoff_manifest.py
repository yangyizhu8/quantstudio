# -*- coding: utf-8 -*-
"""W5 -> W2 17-field Handoff Manifest validation & builder (spec v1.0 §5.1 / RFP-M2-002).

Strictly implements:
- All 17 required fields in spec §5.1 + controlled optional db_fallback_reason & source_strategy_path
- Audit rules 1/2/3 (UNKNOWN blocked, single-source LF contract_table sha256, ABSENT_COMPAT toggle)
- Audit conditions G1-G8 (fail-closed in strict_gate=True mode)
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from quantstudio.core.path_policy import PathPolicy, PathPolicyError, is_within
from quantstudio.strategy_compiler.design_metadata import VALID_PROFILES
from quantstudio.strategy_compiler.render import _PROFILE_TEMPLATE_MAP

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONTRACT_TABLE_PATH = Path(__file__).resolve().parent / "contract_table.yaml"
SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "w5_w2_handoff_manifest.schema.json"
HANDOFF_SIDECAR_SUFFIX = ".handoff.json"

ACTIVE_SPEC_VERSION = "v1.0"
ACTIVE_SPEC_SECTIONS = frozenset({"§4.5", "§5.1"})

ALLOWED_VERDICTS = frozenset({"PASS", "DEGRADED", "FAIL", "UNKNOWN"})
BLOCKED_VERDICTS = frozenset({"FAIL", "UNKNOWN"})

_PTRADE_PROFILE_ID = "ptrade-default"
if _PTRADE_PROFILE_ID not in _PROFILE_TEMPLATE_MAP:  # pragma: no cover
    raise RuntimeError(f"Missing {_PTRADE_PROFILE_ID!r} in _PROFILE_TEMPLATE_MAP")

#: G6: Derived directly from compiler registry (_PROFILE_TEMPLATE_MAP + design_metadata.VALID_PROFILES).
ALLOWED_TRANSFORM_POLICIES = frozenset(
    {_PTRADE_PROFILE_ID, *(f"{_PTRADE_PROFILE_ID}/{prof}" for prof in VALID_PROFILES)}
)

#: G7: Controlled whitelist for db fallback explanation.
ALLOWED_DB_FALLBACK_REASONS = frozenset({
    "ISOLATED_SLICE_DB",
    "TEMP_DATA_ROOT_OVERRIDE",
    "READONLY_REPLICA_MIRROR",
    "PROJECT_DATA_DB_FALLBACK",
})

REQUIRED_FIELDS = (
    "artifact_id",
    "ptrade_backtest_path",
    "ptrade_backtest_sha256",
    "alignment_report_path",
    "alignment_verdict",
    "spec_ref",
    "source_commit_sha",
    "alignment_basis",
    "equiv_report_path",
    "equiv_report_sha256",
    "contract_table_sha256",
    "transform_policy",
    "source_strategy_sha256",
    "db_path_requested",
    "db_path_used",
    "producer_commit",
    "created_at",
)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_SPEC_REF_RE = re.compile(r"^spec\s+(§[0-9]+(?:\.[0-9]+)*)\s+(v\d+\.\d+)$")


@dataclass
class HandoffValidationResult:
    passed: bool
    status: str  # VALID_PASS | VALID_DEGRADED | FAIL
    manifest_path: Optional[str] = None
    error_codes: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)


def compute_contract_table_sha256(contract_path: Path | str | None = None) -> str:
    """Single source of truth for contract_table.yaml SHA-256 (LF normalized)."""
    p = Path(contract_path) if contract_path else DEFAULT_CONTRACT_TABLE_PATH
    raw = p.read_bytes()
    norm = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(norm).hexdigest()


def compute_raw_file_sha256(path: Path | str) -> str:
    """Raw file content SHA-256 (64 lowercase hex)."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _norm_whitespace(text: str) -> str:
    return " ".join(str(text).split())


def _norm_db_path(value: str) -> str:
    return os.path.normcase(str(value).replace("\\", "/").strip())


def _is_same_file_or_path(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(str(a.resolve(strict=False))) == os.path.normcase(
        str(b.resolve(strict=False))
    )


def _resolve_ref_path(raw_val: str, manifest_dir: Path, repo_root: Path) -> Path:
    p = Path(raw_val).expanduser()
    if p.is_absolute():
        return p
    cand_manifest = manifest_dir / p
    if cand_manifest.exists():
        return cand_manifest
    cand_repo = repo_root / p
    if cand_repo.exists():
        return cand_repo
    return cand_manifest


def _check_no_symlink(p: Path) -> None:
    if p.is_symlink():
        raise PathPolicyError("PATH_SYMLINK_ESCAPE", "路径包含符号链接", path=p)
    for parent in p.parents:
        if parent.is_symlink():
            raise PathPolicyError("PATH_SYMLINK_ESCAPE", "路径包含符号链接", path=p)


def _verify_git_commit(
    sha: str,
    repo_root: Path,
    *,
    strict_gate: bool,
    allow_no_git_repo: bool,
) -> Tuple[bool, str, Optional[str]]:
    if not _HEX40_RE.match(sha):
        return False, "INVALID_FORMAT", f"commit SHA 须为 40 位小写 hex: {sha!r}"
    git_marker = repo_root / ".git"
    if not git_marker.exists():
        if not strict_gate and allow_no_git_repo:
            return True, "SKIPPED_NO_REPO", None
        return False, "NO_GIT_REPO", f"缺少 Git 仓库目录，strict_gate 下拒绝跳过校验: {repo_root}"
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "-t", sha],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception as exc:
        return False, "GIT_EXEC_FAILED", f"git cat-file 执行失败: {exc}"
    if proc.returncode != 0 or proc.stdout.strip() != "commit":
        return False, "NOT_A_COMMIT", f"commit 对象不存在或非 commit ({sha}): {proc.stderr.strip()}"
    return True, "GIT_COMMIT_VERIFIED", None


def _run_schema_check(payload: Dict[str, Any]) -> Optional[str]:
    if not SCHEMA_PATH.is_file():
        return f"Schema 文件缺失: {SCHEMA_PATH}"
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    try:
        import jsonschema  # type: ignore

        jsonschema.validate(instance=payload, schema=schema)
        return None
    except ImportError:
        return None
    except Exception as exc:
        return f"Schema 校验失败: {getattr(exc, 'message', str(exc))}"


def resolve_manifest_path(
    config_path: Path,
    cfg_handoff_manifest: str,
    explicit_handoff_manifest: Optional[str],
    source_path: Path,
) -> Tuple[Optional[Path], str]:
    """Resolve handoff manifest path by priority: explicit > config > sidecar > absent."""
    if explicit_handoff_manifest is not None and str(explicit_handoff_manifest).strip():
        p = Path(str(explicit_handoff_manifest).strip()).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        return p, "explicit"
    if cfg_handoff_manifest and str(cfg_handoff_manifest).strip():
        p = Path(str(cfg_handoff_manifest).strip()).expanduser()
        if not p.is_absolute():
            cand = config_path.resolve(strict=False).parent / p
            p = cand if cand.exists() else (Path.cwd() / p)
        return p, "config"
    sidecar = Path(str(source_path) + HANDOFF_SIDECAR_SUFFIX)
    if sidecar.exists() or sidecar.is_symlink():
        return sidecar, "sidecar"
    return None, "absent"


def build_handoff_manifest(
    *,
    artifact_id: str,
    ptrade_backtest_path: str,
    alignment_report_path: str,
    alignment_verdict: str,
    spec_ref: str,
    source_commit_sha: str,
    alignment_basis: str,
    equiv_report_path: str,
    transform_policy: str,
    source_strategy_sha256: str,
    db_path_requested: str,
    db_path_used: str,
    producer_commit: str,
    created_at: str,
    db_fallback_reason: Optional[str] = None,
    source_strategy_path: Optional[str] = None,
    contract_path: Path | str | None = None,
) -> Dict[str, Any]:
    """Build a spec §5.1 compliant handoff manifest dictionary."""
    payload: Dict[str, Any] = {
        "artifact_id": artifact_id,
        "ptrade_backtest_path": ptrade_backtest_path,
        "ptrade_backtest_sha256": compute_raw_file_sha256(ptrade_backtest_path),
        "alignment_report_path": alignment_report_path,
        "alignment_verdict": alignment_verdict,
        "spec_ref": spec_ref,
        "source_commit_sha": source_commit_sha,
        "alignment_basis": alignment_basis,
        "equiv_report_path": equiv_report_path,
        "equiv_report_sha256": compute_raw_file_sha256(equiv_report_path),
        "contract_table_sha256": compute_contract_table_sha256(contract_path),
        "transform_policy": transform_policy,
        "source_strategy_sha256": source_strategy_sha256,
        "db_path_requested": db_path_requested,
        "db_path_used": db_path_used,
        "producer_commit": producer_commit,
        "created_at": created_at,
    }
    if db_fallback_reason:
        payload["db_fallback_reason"] = db_fallback_reason
    if source_strategy_path:
        payload["source_strategy_path"] = source_strategy_path
    return payload


def write_handoff_manifest(path: Path | str, payload: Dict[str, Any]) -> Path:
    out = Path(path)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def validate_handoff_manifest(
    manifest_path: Path | str,
    *,
    expected_source_path: Path | str,
    policy: PathPolicy,
    strict_gate: bool,
    repo_root: Path | str | None = None,
    contract_path: Path | str | None = None,
    expected_spec_version: str = ACTIVE_SPEC_VERSION,
    allow_no_git_repo: bool = False,
) -> HandoffValidationResult:
    """Validate handoff manifest against spec §5.1 17 fields and audit gates G1-G8."""
    errors: List[str] = []
    error_codes: List[str] = []
    warnings: List[str] = []

    def _add_err(code: str, msg: str) -> None:
        if code not in error_codes:
            error_codes.append(code)
        errors.append(f"[{code}] {msg}")

    root = Path(repo_root) if repo_root else _REPO_ROOT
    exp_src = Path(expected_source_path).expanduser()
    if not exp_src.is_absolute():
        exp_src = exp_src.resolve(strict=False)

    m_raw_path = Path(manifest_path).expanduser()
    if not m_raw_path.is_absolute():
        m_raw_path = (exp_src.parent / m_raw_path).resolve(strict=False)

    # G4: manifest file containment under strict_gate
    if strict_gate:
        try:
            m_abs = policy.ensure_source(m_raw_path, suffix=None)
        except PathPolicyError as exc:
            code = "HANDOFF_MISSING" if exc.code == "PATH_NOT_FOUND" else "HANDOFF_PATH_POLICY_VIOLATION"
            _add_err(code, f"manifest 路径校验失败 ({exc.code}): {exc}")
            return HandoffValidationResult(
                passed=False,
                status="FAIL",
                manifest_path=str(m_raw_path),
                error_codes=error_codes,
                errors=errors,
            )
    else:
        if not m_raw_path.is_file():
            _add_err("HANDOFF_MISSING", f"manifest 文件不存在: {m_raw_path}")
            return HandoffValidationResult(
                passed=False,
                status="FAIL",
                manifest_path=str(m_raw_path),
                error_codes=error_codes,
                errors=errors,
            )
        m_abs = m_raw_path.resolve(strict=False)

    manifest_dir = m_abs.parent

    try:
        payload = json.loads(m_abs.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        _add_err("HANDOFF_INVALID_JSON", f"manifest JSON 解析失败: {exc}")
        return HandoffValidationResult(
            passed=False,
            status="FAIL",
            manifest_path=str(m_abs),
            error_codes=error_codes,
            errors=errors,
        )

    if not isinstance(payload, dict):
        _add_err("HANDOFF_INVALID_JSON", f"manifest 根节点应为 JSON 对象，实际为 {type(payload).__name__}")
        return HandoffValidationResult(
            passed=False,
            status="FAIL",
            manifest_path=str(m_abs),
            error_codes=error_codes,
            errors=errors,
        )

    schema_err = _run_schema_check(payload)
    if schema_err:
        _add_err("HANDOFF_SCHEMA_INVALID", schema_err)

    for key in REQUIRED_FIELDS:
        if key not in payload or (isinstance(payload[key], str) and not payload[key].strip()):
            _add_err("HANDOFF_MISSING_FIELD", f"缺少或空置必填字段: {key}")

    # 1. artifact_id + G1 export directory check
    artifact_id = payload.get("artifact_id", "")
    if isinstance(artifact_id, str):
        aid = artifact_id.strip()
        if not aid or "/" in aid or "\\" in aid or ".." in aid or aid in (m_abs.name, m_abs.stem):
            _add_err("HANDOFF_INVALID_ARTIFACT_ID", f"artifact_id 非法或自指: {artifact_id!r}")
    else:
        aid = ""
        _add_err("HANDOFF_INVALID_ARTIFACT_ID", "artifact_id 须为字符串")

    # 2 & 3. ptrade_backtest_path + anti-swap + anti-self-ref + sha256 + G1
    bt_raw = payload.get("ptrade_backtest_path")
    bt_abs: Optional[Path] = None
    if isinstance(bt_raw, str) and bt_raw.strip():
        bt_cand = _resolve_ref_path(bt_raw.strip(), manifest_dir, root)
        if _is_same_file_or_path(bt_cand, m_abs):
            _add_err("HANDOFF_SELF_REFERENCE", "ptrade_backtest_path 不得指向 manifest 自身")
        elif strict_gate:
            try:
                bt_abs = policy.ensure_source(bt_cand, suffix=".py")
            except PathPolicyError as exc:
                _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"ptrade_backtest_path 越界 ({exc.code}): {exc}")
        elif bt_cand.is_file():
            bt_abs = bt_cand.resolve(strict=False)
        else:
            _add_err("HANDOFF_SOURCE_MISMATCH", f"ptrade_backtest_path 文件不存在: {bt_cand}")

        if bt_abs is not None:
            if not _is_same_file_or_path(bt_abs, exp_src):
                _add_err(
                    "HANDOFF_SOURCE_MISMATCH",
                    f"ptrade_backtest_path ({bt_abs}) 与 deploy source ({exp_src}) 不是同一物理文件",
                )
            bt_sha_exp = str(payload.get("ptrade_backtest_sha256") or "")
            if not _HEX64_RE.match(bt_sha_exp):
                _add_err("HANDOFF_INVALID_HASH", f"ptrade_backtest_sha256 格式非法: {bt_sha_exp!r}")
            else:
                actual_bt_sha = compute_raw_file_sha256(bt_abs)
                if actual_bt_sha != bt_sha_exp:
                    _add_err(
                        "HANDOFF_HASH_MISMATCH",
                        f"ptrade_backtest_sha256 不匹配: expected={bt_sha_exp}, actual={actual_bt_sha}",
                    )
            # G1: export directory check
            if aid:
                matched_root = None
                for r in policy.source_roots:
                    if is_within(bt_abs, (r,)):
                        matched_root = r.resolve(strict=False)
                        break
                if matched_root is not None:
                    rel_parts = bt_abs.resolve(strict=False).relative_to(matched_root).parts
                    if len(rel_parts) < 2 or aid != rel_parts[0]:
                        _add_err(
                            "HANDOFF_ARTIFACT_DIR_MISMATCH",
                            f"artifact_id ({aid!r}) 与导出目录一级名称 ({rel_parts[0] if len(rel_parts) >= 2 else '<root>'}) 不一致",
                        )
                else:
                    dir_cands = {bt_abs.parent.name, bt_abs.parent.parent.name}
                    if aid not in dir_cands:
                        _add_err(
                            "HANDOFF_ARTIFACT_DIR_MISMATCH",
                            f"artifact_id ({aid!r}) 与导出目录 ({bt_abs.parent.name}) 不一致",
                        )

    # 4 & 5 & 8. alignment_report_path + G4 + G3 + alignment_verdict (Rule 1)
    verdict = str(payload.get("alignment_verdict") or "")
    if verdict not in ALLOWED_VERDICTS:
        _add_err("HANDOFF_VERDICT_BLOCKED", f"alignment_verdict 非法枚举: {verdict!r}")
    elif verdict in BLOCKED_VERDICTS:
        _add_err("HANDOFF_VERDICT_BLOCKED", f"alignment_verdict={verdict} 阻断部署（fail-closed）")
    elif verdict == "DEGRADED":
        warnings.append(f"alignment_verdict=DEGRADED：双端对齐处于降级状态（artifact_id={aid}）")

    ar_raw = payload.get("alignment_report_path")
    ar_abs: Optional[Path] = None
    if isinstance(ar_raw, str) and ar_raw.strip():
        ar_cand = _resolve_ref_path(ar_raw.strip(), manifest_dir, root)
        if _is_same_file_or_path(ar_cand, m_abs):
            _add_err("HANDOFF_SELF_REFERENCE", "alignment_report_path 不得指向 manifest 自身")
        elif strict_gate:
            try:
                ar_abs = policy.ensure_source(ar_cand, suffix=None)
            except PathPolicyError as exc:
                code = "HANDOFF_REPORT_MISSING" if exc.code == "PATH_NOT_FOUND" else "HANDOFF_PATH_POLICY_VIOLATION"
                _add_err(code, f"alignment_report_path 校验失败 ({exc.code}): {exc}")
        elif ar_cand.is_file():
            ar_abs = ar_cand.resolve(strict=False)
        else:
            _add_err("HANDOFF_REPORT_MISSING", f"alignment_report_path 文件不存在: {ar_cand}")

    # G3: alignment_basis & verdict consistency with alignment_report
    basis_val = payload.get("alignment_basis")
    if ar_abs is not None and isinstance(basis_val, str) and basis_val.strip():
        try:
            ar_text = ar_abs.read_text(encoding="utf-8-sig")
        except Exception as exc:
            _add_err("HANDOFF_REPORT_MISSING", f"alignment_report 读取失败: {exc}")
            ar_text = ""
        if not ar_text.strip():
            _add_err("HANDOFF_ALIGNMENT_BASIS_MISMATCH", "alignment_report 内容为空")
        else:
            norm_manifest_basis = _norm_whitespace(basis_val)
            parsed_json = None
            try:
                parsed_json = json.loads(ar_text)
            except Exception:
                parsed_json = None
            if isinstance(parsed_json, dict):
                rep_basis = parsed_json.get("alignment_basis")
                if not isinstance(rep_basis, str) or _norm_whitespace(rep_basis) != norm_manifest_basis:
                    _add_err(
                        "HANDOFF_ALIGNMENT_BASIS_MISMATCH",
                        f"alignment_basis 与 JSON 对齐报告不一致: manifest={norm_manifest_basis!r}, report={rep_basis!r}",
                    )
                rep_verdict = parsed_json.get("alignment_verdict", parsed_json.get("verdict"))
                if rep_verdict is not None and str(rep_verdict) != verdict:
                    _add_err(
                        "HANDOFF_VERDICT_MISMATCH",
                        f"alignment_verdict ({verdict!r}) 与报告结论 ({rep_verdict!r}) 矛盾",
                    )
            else:
                if norm_manifest_basis not in _norm_whitespace(ar_text):
                    _add_err(
                        "HANDOFF_ALIGNMENT_BASIS_MISMATCH",
                        f"alignment_basis ({norm_manifest_basis!r}) 未出现在对齐报告正文中",
                    )

    # 9 & 10. equiv_report_path (G4) + equiv_report_sha256
    eq_raw = payload.get("equiv_report_path")
    eq_abs: Optional[Path] = None
    if isinstance(eq_raw, str) and eq_raw.strip():
        eq_cand = _resolve_ref_path(eq_raw.strip(), manifest_dir, root)
        if _is_same_file_or_path(eq_cand, m_abs):
            _add_err("HANDOFF_SELF_REFERENCE", "equiv_report_path 不得指向 manifest 自身")
        elif strict_gate:
            try:
                eq_abs = policy.ensure_source(eq_cand, suffix=None)
            except PathPolicyError as exc:
                code = "HANDOFF_REPORT_MISSING" if exc.code == "PATH_NOT_FOUND" else "HANDOFF_PATH_POLICY_VIOLATION"
                _add_err(code, f"equiv_report_path 校验失败 ({exc.code}): {exc}")
        elif eq_cand.is_file():
            eq_abs = eq_cand.resolve(strict=False)
        else:
            _add_err("HANDOFF_REPORT_MISSING", f"equiv_report_path 文件不存在: {eq_cand}")

        if eq_abs is not None:
            eq_sha_exp = str(payload.get("equiv_report_sha256") or "")
            if not _HEX64_RE.match(eq_sha_exp):
                _add_err("HANDOFF_INVALID_HASH", f"equiv_report_sha256 格式非法: {eq_sha_exp!r}")
            else:
                actual_eq_sha = compute_raw_file_sha256(eq_abs)
                if actual_eq_sha != eq_sha_exp:
                    _add_err(
                        "HANDOFF_HASH_MISMATCH",
                        f"equiv_report_sha256 不匹配: expected={eq_sha_exp}, actual={actual_eq_sha}",
                    )

    # 6. spec_ref (G2)
    spec_ref_val = str(payload.get("spec_ref") or "").strip()
    m_spec = _SPEC_REF_RE.match(spec_ref_val)
    if not m_spec or m_spec.group(1) not in ACTIVE_SPEC_SECTIONS or m_spec.group(2) != expected_spec_version:
        _add_err(
            "HANDOFF_SPEC_REF_MISMATCH",
            f"spec_ref ({spec_ref_val!r}) 与当前活跃规范 {sorted(ACTIVE_SPEC_SECTIONS)} {expected_spec_version} 不匹配",
        )

    # 7 & 16. source_commit_sha & producer_commit (G5)
    git_states: Dict[str, str] = {}
    for commit_field in ("source_commit_sha", "producer_commit"):
        sha_val = str(payload.get(commit_field) or "")
        ok_c, git_state, git_msg = _verify_git_commit(
            sha_val, root, strict_gate=strict_gate, allow_no_git_repo=allow_no_git_repo
        )
        git_states[commit_field] = git_state
        if not ok_c:
            _add_err("HANDOFF_INVALID_COMMIT", f"{commit_field}: {git_msg}")

    # 11. contract_table_sha256 (Rule 2)
    ct_sha_exp = str(payload.get("contract_table_sha256") or "")
    actual_ct_sha = compute_contract_table_sha256(contract_path)
    if not _HEX64_RE.match(ct_sha_exp) or ct_sha_exp != actual_ct_sha:
        _add_err(
            "HANDOFF_CONTRACT_MISMATCH",
            f"contract_table_sha256 不匹配: expected={ct_sha_exp!r}, actual={actual_ct_sha}",
        )

    # 12. transform_policy (G6)
    tp_val = str(payload.get("transform_policy") or "")
    if tp_val not in ALLOWED_TRANSFORM_POLICIES:
        _add_err(
            "HANDOFF_INVALID_TRANSFORM_POLICY",
            f"transform_policy ({tp_val!r}) 不在受控注册表 {sorted(ALLOWED_TRANSFORM_POLICIES)} 中",
        )

    # 13. source_strategy_sha256 (G8)
    ss_sha_exp = str(payload.get("source_strategy_sha256") or "")
    source_strategy_verify = "UNVERIFIED"
    if not _HEX64_RE.match(ss_sha_exp):
        _add_err("HANDOFF_INVALID_HASH", f"source_strategy_sha256 格式非法: {ss_sha_exp!r}")
    else:
        located_source: Optional[Path] = None
        sir_source_sha: Optional[str] = None

        raw_ss_path = payload.get("source_strategy_path")
        if isinstance(raw_ss_path, str) and raw_ss_path.strip():
            ss_cand = _resolve_ref_path(raw_ss_path.strip(), manifest_dir, root)
            if _is_same_file_or_path(ss_cand, m_abs):
                _add_err("HANDOFF_SELF_REFERENCE", "source_strategy_path 不得指向 manifest 自身")
            else:
                if strict_gate:
                    try:
                        _check_no_symlink(ss_cand)
                    except PathPolicyError as exc:
                        _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"source_strategy_path 含符号链接: {exc}")
                        ss_cand = Path("__invalid_symlink__")
                if ss_cand.is_file():
                    located_source = ss_cand.resolve(strict=False)
                else:
                    _add_err("HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE", f"source_strategy_path 不存在: {ss_cand}")

        if located_source is None and bt_abs is not None and "HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE" not in error_codes:
            sir_cand = bt_abs.parent / "source_import_report.json"
            sir_ok = True
            if sir_cand.exists() or sir_cand.is_symlink():
                if strict_gate:
                    try:
                        sir_cand = policy.ensure_source(sir_cand, suffix=".json")
                    except PathPolicyError as exc:
                        sir_ok = False
                        _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"source_import_report.json 越界: {exc}")
                if sir_ok and sir_cand.is_file():
                    try:
                        sir_data = json.loads(sir_cand.read_text(encoding="utf-8-sig"))
                    except Exception as exc:
                        sir_data = {}
                        _add_err("HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE", f"source_import_report.json 解析失败: {exc}")
                    if isinstance(sir_data, dict):
                        dmr = sir_data.get("design_metadata_resolution") or {}
                        if isinstance(dmr, dict) and dmr.get("source_sha256"):
                            sir_source_sha = str(dmr["source_sha256"])
                            if sir_source_sha != ss_sha_exp:
                                _add_err(
                                    "HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH",
                                    f"source_strategy_sha256 ({ss_sha_exp}) 与 source_import_report ({sir_source_sha}) 不一致",
                                )
                        sp = sir_data.get("source_path")
                        if isinstance(sp, str) and sp.strip():
                            sp_cand = _resolve_ref_path(sp.strip(), manifest_dir, root)
                            if strict_gate:
                                try:
                                    _check_no_symlink(sp_cand)
                                except PathPolicyError as exc:
                                    _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"source_import_report.source_path 含符号链接: {exc}")
                                    sp_cand = Path("__invalid_symlink__")
                            if sp_cand.is_file():
                                located_source = sp_cand.resolve(strict=False)

        if located_source is not None:
            actual_ss_sha = compute_raw_file_sha256(located_source)
            if actual_ss_sha != ss_sha_exp:
                _add_err(
                    "HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH",
                    f"source_strategy_sha256 实算不匹配: expected={ss_sha_exp}, actual={actual_ss_sha}",
                )
            else:
                source_strategy_verify = "RAW_FILE_MATCH"
        elif strict_gate:
            _add_err(
                "HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE",
                "strict_gate 下无法定位可读本地策略源文件以复算 source_strategy_sha256",
            )
        else:
            source_strategy_verify = "FORMAT_ONLY_NON_STRICT"

    # 14 & 15 & G7. db_path_requested / db_path_used / db_fallback_reason
    db_req = str(payload.get("db_path_requested") or "")
    db_used = str(payload.get("db_path_used") or "")
    db_fallback_used = _norm_db_path(db_req) != _norm_db_path(db_used)
    db_reason = payload.get("db_fallback_reason")
    if db_fallback_used:
        if not isinstance(db_reason, str) or not db_reason.strip():
            _add_err("HANDOFF_DB_FALLBACK_UNEXPLAINED", "db_path_used 与 db_path_requested 不一致但缺少 db_fallback_reason")
        elif db_reason not in ALLOWED_DB_FALLBACK_REASONS:
            _add_err(
                "HANDOFF_DB_FALLBACK_NOT_WHITELISTED",
                f"db_fallback_reason ({db_reason!r}) 不在白名单 {sorted(ALLOWED_DB_FALLBACK_REASONS)} 中",
            )
    elif isinstance(db_reason, str) and db_reason.strip() and db_reason not in ALLOWED_DB_FALLBACK_REASONS:
        _add_err(
            "HANDOFF_DB_FALLBACK_NOT_WHITELISTED",
            f"db_fallback_reason ({db_reason!r}) 不在白名单 {sorted(ALLOWED_DB_FALLBACK_REASONS)} 中",
        )

    # 17. created_at (ISO 8601 with tzinfo)
    created_raw = payload.get("created_at")
    if not isinstance(created_raw, str) or not created_raw.strip():
        _add_err("HANDOFF_INVALID_TIMESTAMP", "created_at 必须为非空 ISO 8601 时间戳")
    else:
        try:
            dt = _dt.datetime.fromisoformat(created_raw.strip())
            if dt.tzinfo is None or dt.utcoffset() is None:
                _add_err("HANDOFF_INVALID_TIMESTAMP", f"created_at 缺少显式时区信息 (naive): {created_raw!r}")
        except ValueError as exc:
            _add_err("HANDOFF_INVALID_TIMESTAMP", f"created_at 非合法 ISO 8601 格式: {exc}")

    passed = len(errors) == 0
    status = "FAIL" if not passed else ("VALID_DEGRADED" if verdict == "DEGRADED" else "VALID_PASS")
    details: Dict[str, Any] = {
        "artifact_id": aid,
        "alignment_verdict": verdict,
        "spec_ref": spec_ref_val,
        "contract_table_sha256": actual_ct_sha,
        "transform_policy": tp_val,
        "db_fallback_used": db_fallback_used,
        "db_fallback_reason": db_reason if db_reason else None,
        "git_verify": git_states,
        "source_strategy_verify": source_strategy_verify,
    }
    return HandoffValidationResult(
        passed=passed,
        status=status,
        manifest_path=str(m_abs),
        error_codes=error_codes,
        errors=errors,
        warnings=warnings,
        details=details,
    )


# [SDD-SYNC: v1.5 SPEC-W5-HANDOFF-001] 仅显式受管入口使用，不改变历史消费者。
import stat
import uuid
from decimal import Decimal, localcontext


# 定稿 C1 原始 Draft 2020-12，两个分支的次序也是输入角色。
W5_REPORT_SCHEMA = json.loads(r'''{"$schema":"https://json-schema.org/draft/2020-12/schema","oneOf":[{"type":"object","required":["schema_id","artifact_id","run_id","source_strategy_sha256","ptrade_backtest_sha256","alignment_basis","completed_at","evidence_sha256","diagnostic_only","alignment_verdict","residuals"],"additionalProperties":false,"properties":{"schema_id":{"const":"w5.alignment/1"},"artifact_id":{"type":"string","pattern":"\\S"},"run_id":{"type":"string","pattern":"\\S"},"source_strategy_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"ptrade_backtest_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"alignment_basis":{"type":"string","pattern":"\\S"},"completed_at":{"type":"string","format":"date-time"},"evidence_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"diagnostic_only":{"const":false},"alignment_verdict":{"enum":["PASS","DEGRADED","FAIL","UNKNOWN"]},"residuals":{"type":"array","minItems":1,"items":{"type":"object","required":["date","metric","unit","delta"],"additionalProperties":false,"properties":{"date":{"type":"string","format":"date"},"metric":{"type":"string","pattern":"\\S"},"unit":{"type":"string","pattern":"\\S"},"delta":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}}}}},{"type":"object","required":["schema_id","artifact_id","run_id","source_strategy_sha256","ptrade_backtest_sha256","alignment_basis","completed_at","evidence_sha256","diagnostic_only","verdict","daily","metrics"],"additionalProperties":false,"properties":{"schema_id":{"const":"w5.equivalence/1"},"artifact_id":{"type":"string","pattern":"\\S"},"run_id":{"type":"string","pattern":"\\S"},"source_strategy_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"ptrade_backtest_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"alignment_basis":{"type":"string","pattern":"\\S"},"completed_at":{"type":"string","format":"date-time"},"evidence_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"diagnostic_only":{"const":false},"verdict":{"enum":["PASS","DEGRADED","FAIL","UNKNOWN"]},"daily":{"type":"array","minItems":1,"items":{"type":"object","required":["date","local","ptrade"],"additionalProperties":false,"properties":{"date":{"type":"string","format":"date"},"local":{"type":"object","required":["logic_sha256","selection","nav"],"additionalProperties":false,"properties":{"logic_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"selection":{"type":"array","uniqueItems":true,"items":{"type":"string","pattern":"\\S"}},"nav":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}},"ptrade":{"type":"object","required":["logic_sha256","selection","nav"],"additionalProperties":false,"properties":{"logic_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"selection":{"type":"array","uniqueItems":true,"items":{"type":"string","pattern":"\\S"}},"nav":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}}}}},"metrics":{"type":"array","minItems":1,"items":{"type":"object","required":["name","unit","local","ptrade"],"additionalProperties":false,"properties":{"name":{"type":"string","pattern":"\\S"},"unit":{"type":"string","pattern":"\\S"},"local":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"},"ptrade":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"}}}}}}]}''')
_W5_PATHS = {
    "ptrade_backtest_path": "backtest.py",
    "alignment_report_path": "alignment.json",
    "equiv_report_path": "equiv.json",
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _w5_name(name):
    _require(isinstance(name, str) and re.fullmatch(r"[\w-][\w.-]*", name)
             and not name.endswith(".") and ".." not in name
             and not re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]",
                                  name.split(".")[0], re.I), "非法受管标识")
    return name


def _inspect_w5(path, *, directory=False):
    """先从盘符向下检查，禁止先 resolve 再检查。低版本 Windows 另取不跟随句柄。"""
    _require(path.is_absolute() and ".." not in path.parts, "受管路径必须为绝对路径")
    for part in (*reversed(path.parents), path):
        if part.name:
            _require(not re.search(r'[:*?"<>|\x00-\x1f]', part.name)
                     and not part.name.endswith((" ", ".")), "路径别名")
        info = part.lstat()
        junction = getattr(os.path, "isjunction", None)
        _require(not stat.S_ISLNK(info.st_mode) and not part.is_symlink()
                 and not (junction and junction(part))
                 and not getattr(info, "st_reparse_tag", 0)
                 and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                 "禁止链接或重解析点")
        if os.name == "nt" and junction is None:
            import win32file

            # FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS
            handle = win32file.CreateFile(str(part), 0, 7, None, 3, 0x02200000, None)
            try:
                props = win32file.GetFileInformationByHandle(handle)
                _require(not props[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT, "句柄指向重解析点")
            finally:
                handle.Close()
        if part != path or directory:
            _require(stat.S_ISDIR(info.st_mode), "预期目录")
        else:
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "禁止硬链接或非普通文件")
    _require(info.st_ino and str(path.resolve(strict=True)) == str(path), "路径不规范或身份未知")
    return info.st_dev, info.st_ino


def _read_w5(path):
    identity = _inspect_w5(path)
    with path.open("rb") as f:
        opened = os.fstat(f.fileno())
        _require((opened.st_dev, opened.st_ino) == identity, "打开时被替换")
        data = f.read()
    _require(_inspect_w5(path) == identity, "读取时被替换")
    return identity, data


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _record(data):
    return {"size": len(data), "sha256": _digest(data)}


def _decode_w5(data):
    def unique(pairs):
        obj = dict(pairs)
        _require(len(obj) == len(pairs), "JSON 重复键")
        return obj

    def invalid(value):
        raise ValueError("JSON 非有限数")

    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                     parse_constant=invalid, parse_float=Decimal)
    _require(type(obj) is dict, "预期 JSON 对象")
    return obj


def _encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _instant(value):
    _require(isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
        r"(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value), "缺时区或时间格式错误")
    return _dt.datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))


def _report(data, branch):
    from jsonschema import Draft202012Validator, FormatChecker

    obj = _decode_w5(data)
    checker = FormatChecker()

    @checker.checks("date-time", raises=ValueError)
    def timestamp(value):
        return bool(_instant(value))

    schema = W5_REPORT_SCHEMA["oneOf"][branch]
    validator = Draft202012Validator(schema, format_checker=checker)
    error = next(validator.iter_errors(obj), None)
    if error:
        raise ValueError(f"双报告不符合 C1：{error.json_path}")
    for key in ("source_strategy_sha256", "ptrade_backtest_sha256", "evidence_sha256"):
        _require(_HEX64_RE.fullmatch(obj[key]), "摘要格式不符")
    return obj


def _number(value):
    _require(isinstance(value, str) and re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value),
             "十进制字符串无效")
    return Decimal(value)


def _check_details(proof, alignment, equiv):
    basis, days = proof["basis"], proof["trading_days"]
    _require(set(basis) == {"start", "end", "universe", "benchmark", "fees", "matching", "data_version"}
             and all(isinstance(basis[k], str) and basis[k].strip() for k in basis if k != "universe")
             and isinstance(basis["universe"], list) and basis["universe"]
             and all(isinstance(s, str) and s.strip() for s in basis["universe"])
             and len(set(basis["universe"])) == len(basis["universe"])
             and _encoded(basis).decode() == alignment["alignment_basis"] == equiv["alignment_basis"],
             "冻结比较口径不一致")
    _require(days == [row["date"] for row in equiv["daily"]] == sorted(set(days))
             and _dt.date.fromisoformat(basis["start"]) <= _dt.date.fromisoformat(days[0])
             and _dt.date.fromisoformat(days[-1]) <= _dt.date.fromisoformat(basis["end"]),
             "交易日重漏或区间不符")
    _require(equiv["daily"] == proof["daily"] and equiv["metrics"] == proof["metrics"],
             "报告与冻结明细不符")
    exact = True
    for row in equiv["daily"]:
        left, right = row["local"], row["ptrade"]
        for side in (left, right):
            _require(_HEX64_RE.fullmatch(side["logic_sha256"])
                     and set(side["selection"]) <= set(basis["universe"]), "逻辑摘要或选股越界")
        exact &= (left["logic_sha256"] == right["logic_sha256"]
                  and left["selection"] == right["selection"]
                  and _number(left["nav"]) == _number(right["nav"]))
    units = {}
    for row in equiv["metrics"]:
        _require(row["name"] not in units, "重复指标")
        units[row["name"]] = row["unit"]
        exact &= _number(row["local"]) == _number(row["ptrade"])
    samples = {}
    for row in proof["samples"]:
        key = row["date"], row["name"]
        _require(key not in samples and row["date"] in days and row["unit"] == units[row["name"]],
                 "冻结样本日期、指标或单位不符")
        with localcontext() as ctx:
            ctx.prec = len(row["ptrade"]) + len(row["local"]) + 2
            samples[key] = _number(row["ptrade"]) - _number(row["local"])
    _require({k[1] for k in samples} == set(units), "缺少指标样本")
    for row in alignment["residuals"]:
        key = row["date"], row["metric"]
        delta = _number(row["delta"])
        _require(key in samples and samples.pop(key) == delta and row["unit"] == units[row["metric"]],
                 "残差重复或复算不符")
        exact &= delta == 0
    _require(not samples and (alignment["alignment_verdict"] != "PASS" or exact),
             "缺少残差或存在未获准差异")


@dataclass(frozen=True)
class _W5Inputs:
    root: Path
    credential: Path
    registration: dict
    identities: dict
    files: dict
    basis: str
    issued: _dt.datetime
    producer: str


def _freeze_w5(inputs, credential, credential_sha256, managed_root, policy, approved_version):
    """credential_sha256 由授权调用方独立提供，不能从待验报告中取。"""
    _require(approved_version == "v1.5", "仅支持已批 v1.5")
    root, inp, cred = map(Path, (managed_root, inputs, credential))
    ids = {root: _inspect_w5(root, directory=True), inp: _inspect_w5(inp, directory=True)}
    _require(not policy.allow_arbitrary and not policy.allow_symlinks
             and [p for p in policy.source_roots if root == p or p in root.parents] == [root]
             and all(p == root or root not in p.parents for p in policy.source_roots),
             "受管根必须唯一且无重叠")
    _require(root != inp and root not in inp.parents and root not in cred.parents, "输入必须独立")
    ids[cred], raw = _read_w5(cred)
    _require(_digest(raw) == credential_sha256, "运行凭据摘要不符")
    c = _decode_w5(raw)
    aid, rid = _w5_name(c["artifact_id"]), _w5_name(c["run_id"])
    _require(c["target"] == "dual" and c["approved_rule"] == "exact/1", "缺批准依据或非 dual")
    _require("db_fallback_reason" not in c and c["db_path_requested"] == c["db_path_used"],
             "受管路径禁止库回落")
    db = Path(c["db_path_used"])
    _require(str(db) == c["db_path_used"] and root not in db.parents, "库位置不规范")
    ids[db] = _inspect_w5(db)
    with db.open("rb") as opened:
        st = os.fstat(opened.fileno())
        _require((st.st_dev, st.st_ino) == ids[db] and list(ids[db]) == c["db_identity"]
                 and all(type(i) is int for i in c["db_identity"]), "打开库身份不符")
    ids[DEFAULT_CONTRACT_TABLE_PATH], table = _read_w5(DEFAULT_CONTRACT_TABLE_PATH)
    _require(c["contract_sha256"] == _digest(table), "契约表原字节漂移")
    bt = aid + "_ptrade.py"
    names = ["original.py", bt, "source_import_report.json", "alignment.json", "equiv.json",
             "run_card.json", "evidence.json"]
    files = {}
    for name in names:
        path = inp / name
        _require(path not in ids, "文件自指")
        ids[path], files[name] = _read_w5(path)
        _require(files[name] and _digest(files[name]) == c["hashes"][name], "输入与凭据不符")
    _require(len(set(ids.values())) == len(ids) and set(c["hashes"]) == set(names), "文件串件")
    card, sir, proof = (_decode_w5(files[n]) for n in ("run_card.json", "source_import_report.json",
                                                       "evidence.json"))
    a, b = _report(files["alignment.json"], 0), _report(files["equiv.json"], 1)
    for key in ("artifact_id", "run_id", "source_strategy_sha256", "ptrade_backtest_sha256"):
        _require(a[key] == b[key] == proof[key] == c[key], "不同批次或源码")
    _require(a["evidence_sha256"] == b["evidence_sha256"] == c["hashes"]["evidence.json"]
             and c["source_strategy_sha256"] == c["hashes"]["original.py"]
             and c["ptrade_backtest_sha256"] == c["hashes"][bt], "独立指纹不符")
    _require(a["alignment_verdict"] == b["verdict"] == c["alignment_verdict"] == c["equiv_verdict"]
             and a["alignment_verdict"] in ("PASS", "DEGRADED"), "判定冲突或阻断")
    _require(card["strategy_id"] == sir["strategy_id"] == aid and card["run_id"] == rid
             and card["qmt_target"] is None and card["status"] in ("PASS", "PARTIAL")
             and card["validation"]["source_import"] == card["validation"]["api_portability"] == "PASS"
             and card["profile"]["ptrade_profile_id"] == c["transform_policy"] in ALLOWED_TRANSFORM_POLICIES
             and sir["status"] == "PASS" and sir["source_path"] == "original.py"
             and sir["design_metadata_resolution"]["source_sha256"] == c["source_strategy_sha256"]
             and all(card["data_window"][k] == proof["basis"][k] for k in ("start", "end")),
             "非受管导入或导入记录不符")
    for name in (bt, "source_import_report.json"):
        rows = [row for row in card["artifacts"] if row["name"] == name]
        _require(len(rows) == 1 and rows[0]["path"] == str(inp / name)
                 and rows[0]["sha256"] == c["hashes"][name], "运行卡产物未绑定")
    issued = _instant(c["issued_at"])
    for obj in (a, b):
        _require(_instant(card["created_at"]) == _instant(sir["created_at"])
                 <= _instant(obj["completed_at"]) <= issued <= _dt.datetime.now(_dt.timezone.utc),
                 "运行时序错误")
    _check_details(proof, a, b)
    producer = subprocess.check_output(
        ["git", "-c", "core.quotepath=false", "-c", "core.longpaths=true",
         "-C", str(_REPO_ROOT), "rev-parse", "--verify", "HEAD"], text=True, timeout=5).strip()
    _require(_HEX40_RE.fullmatch(c["source_commit_sha"]) and _HEX40_RE.fullmatch(producer),
             "缺少真实提交")
    files["backtest.py"] = files.pop(bt)
    return _W5Inputs(root, cred, c, ids, files, a["alignment_basis"], issued, producer)



def _sync_w5_dir(path):
    _inspect_w5(path, directory=True)
    if os.name == "nt":
        import win32file

        handle = win32file.CreateFile(str(path), 0x40000000, 7, None, 3, 0x02200000, None)
        try:
            win32file.FlushFileBuffers(handle)
        finally:
            handle.Close()
    else:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _rename_w5_exclusive(stage, final):
    """只接受同卷无覆盖改名。失败时原地保留，不清理、不重试。"""
    _require(stage.parent == final.parent and not os.path.lexists(final), "发布目标已存在或跨目录")
    if os.name == "nt":
        import win32file

        # MOVEFILE_WRITE_THROUGH，不传 REPLACE_EXISTING 或 COPY_ALLOWED。
        win32file.MoveFileEx(str(stage), str(final), 8)
    else:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        _require(hasattr(libc, "renameat2"), "没有无覆盖改名原语")
        if libc.renameat2(-100, os.fsencode(stage), -100, os.fsencode(final), 1):
            raise OSError(ctypes.get_errno(), "独占改名失败")


def _publish_w5(stage, final):
    _rename_w5_exclusive(stage, final)


def _new_bytes(path, data):
    _inspect_w5(path.parent, directory=True)
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    identity, actual = _read_w5(path)
    _require(actual == data, "独占写入复读失败")
    return identity


def _check_cancel(cancelled):
    _require(cancelled() is False, "已取消或无法确认取消状态")


def _commit_w5(temp, final, cancelled):
    _check_cancel(cancelled)
    _rename_w5_exclusive(temp, final)


def _expected_w5(frozen, created):
    c = frozen.registration
    result = {k: c[k] for k in ("artifact_id", "ptrade_backtest_sha256", "alignment_verdict",
                                 "source_commit_sha", "transform_policy", "source_strategy_sha256",
                                 "db_path_requested", "db_path_used")}
    result.update(_W5_PATHS, spec_ref="spec §5.1 v1.5", alignment_basis=frozen.basis,
                  equiv_report_sha256=c["hashes"]["equiv.json"],
                  contract_table_sha256=compute_contract_table_sha256(),
                  producer_commit=frozen.producer, created_at=created)
    _require(set(result) == set(REQUIRED_FIELDS), "交接字段数或键漂移")
    return result


def _index_w5(frozen, packaged):
    c = frozen.registration
    external = {}
    for path in frozen.identities:
        if path == frozen.credential or path.name in ("evidence.json", "run_card.json"):
            identity, raw = _read_w5(path)
            _require(identity == frozen.identities[path], "凭据身份改变")
            external["credential" if path == frozen.credential else path.name] = {
                "path": str(path), **_record(raw)}
    return dict(artifact_id=c["artifact_id"], run_id=c["run_id"], version="v1.5",
                producer_commit=frozen.producer, contract_raw_sha256=c["contract_sha256"],
                contract_lf_sha256=compute_contract_table_sha256(),
                files={name: _record(raw) for name, raw in packaged.items()}, **external)


def _match_files(directory, expected, identities):
    ids = set()
    for name, data in expected.items():
        identity, read = _read_w5(directory / name)
        _require(identity == identities[name] and identity not in ids and read == data,
                 f"文件身份或原字节变动：{name}")
        ids.add(identity)


def _strict_read(directory, policy, expected, packaged, identities, version):
    _match_files(directory, packaged, identities)
    path = directory / "handoff.json"
    _require(_decode_w5(packaged[path.name]) == expected, "交接字段逐值不符")
    for name in (*_W5_PATHS.values(), "original.py"):
        _require(_resolve_ref_path(name, directory, _REPO_ROOT) == directory / name,
                 "禁止仓根回落")
    result = validate_handoff_manifest(
        path, expected_source_path=directory / "backtest.py", policy=policy,
        strict_gate=True, allow_no_git_repo=False, repo_root=_REPO_ROOT,
        expected_spec_version=version)
    _match_files(directory, packaged, identities)
    _require(result.passed and result.status == "VALID_" + expected["alignment_verdict"]
             and result.details["source_strategy_verify"] == "RAW_FILE_MATCH",
             f"严格交接复核失败：{result.error_codes}")
    return result


def _receipt(frozen, index_bytes, completed):
    c = frozen.registration
    return dict(artifact_id=c["artifact_id"], run_id=c["run_id"], version="v1.5",
                status="VALID_PASS", index_sha256=_digest(index_bytes), completed_at=completed)


def _check_directory(parent, identity, folder, folder_id):
    _require(_inspect_w5(parent, directory=True) == identity
             and _inspect_w5(folder, directory=True) == folder_id and folder_id[0] == identity[0],
             "受管目录或卷被替换")


def _file_inputs(frozen):
    return {name: data for name, data in frozen.files.items()
            if name not in ("evidence.json", "run_card.json")}


def _managed_w5(*, inputs, credential, credential_sha256, managed_root, policy,
                approved_version, cancelled, verify_only):
    def freeze():
        return _freeze_w5(inputs, credential, credential_sha256, managed_root, policy, approved_version)

    frozen = freeze()
    c = frozen.registration
    root = frozen.root
    parent = root / c["artifact_id"]
    final = parent / c["run_id"]
    packaged = _file_inputs(frozen)
    if verify_only:
        _require(c["alignment_verdict"] == "PASS", "只有通过件可验收")
        receipt_id, receipt_bytes = _read_w5(final / "complete.json")
        receipt = _decode_w5(receipt_bytes)
        manifest = _read_w5(final / "handoff.json")[1]
        created = _decode_w5(manifest)["created_at"]
        expected = _expected_w5(frozen, created)
        packaged["handoff.json"] = manifest
        packaged["index.json"] = _encoded(_index_w5(frozen, packaged))
        ids = {n: _inspect_w5(final / n) for n in packaged}
        _require(frozen.issued <= _instant(created) <= _instant(receipt["completed_at"])
                 <= _dt.datetime.now(_dt.timezone.utc), "回执时序不符")
        _require(receipt_bytes == _encoded(_receipt(frozen, packaged["index.json"], receipt["completed_at"])),
                 "回执与索引不符")
        _strict_read(final, policy, expected, packaged, ids, approved_version)
        _require(freeze() == frozen and _read_w5(final / "complete.json") == (receipt_id, receipt_bytes),
                 "复读期间发生变动")
        return receipt

    _check_cancel(cancelled)
    parent.mkdir(exist_ok=True)
    parent_id = _inspect_w5(parent, directory=True)
    _require([p.name for p in root.iterdir() if p.name.casefold() == parent.name.casefold()]
             == [parent.name], "产物名大小写冲突")
    _require(not any(p.name.casefold() == final.name.casefold() for p in parent.iterdir()),
             "运行目录已占用")
    # 永久独占运行号，失败同样保留占用事实。仅允许另行登记的新运行号。
    claim = parent / (".claim-" + final.name.casefold())
    claim_id = _new_bytes(claim, credential_sha256.encode("ascii"))
    stage = parent / f".stage-{final.name}-{uuid.uuid4().hex}"
    stage.mkdir(mode=0o700)
    folder_id = _inspect_w5(stage, directory=True)

    def guard(folder):
        _check_directory(parent, parent_id, folder, folder_id)
        _require(_inspect_w5(root, directory=True) == frozen.identities[root]
                 and _read_w5(claim) == (claim_id, credential_sha256.encode("ascii")),
                 "根或独占凭据被替换")
        _check_cancel(cancelled)

    guard(stage)
    ids = {n: _new_bytes(stage / n, data) for n, data in packaged.items()}
    created = _dt.datetime.now(_dt.timezone.utc).isoformat()
    _require(frozen.issued <= _instant(created), "交接早于运行凭据")
    expected = _expected_w5(frozen, created)
    kwargs = {k: v for k, v in expected.items()
              if k not in ("ptrade_backtest_sha256", "equiv_report_sha256", "contract_table_sha256")}
    kwargs.update({k: str(stage / name) for k, name in _W5_PATHS.items()})
    manifest = build_handoff_manifest(**kwargs)
    _require(all(manifest[k] == kwargs[k] for k in _W5_PATHS), "构造路径漂移")
    manifest.update(_W5_PATHS)
    _require(manifest == expected, "构造摘要或元数据漂移")
    path = stage / "handoff.json"
    guard(stage)
    _require(not os.path.lexists(path), "清单已存在")
    write_handoff_manifest(path, manifest)
    ids[path.name], packaged[path.name] = _read_w5(path)
    with path.open("r+b") as stream:
        os.fsync(stream.fileno())
    result = _strict_read(stage, policy, expected, packaged, ids, approved_version)
    status = dict(conversion=_decode_w5(frozen.files["run_card.json"])["status"],
                  handoff=result.status, deployment="NOT_RUN", warnings=result.warnings,
                  pending=result.status == "VALID_DEGRADED")
    if status["pending"]:
        return status
    index_bytes = _encoded(_index_w5(frozen, packaged))
    ids["index.json"] = _new_bytes(stage / "index.json", index_bytes)
    packaged["index.json"] = index_bytes
    _sync_w5_dir(stage)
    _sync_w5_dir(parent)
    _sync_w5_dir(root)
    _require(freeze() == frozen, "发布前输入变动")
    _match_files(stage, packaged, ids)
    guard(stage)
    _publish_w5(stage, final)
    _sync_w5_dir(parent)
    guard(final)
    _strict_read(final, policy, expected, packaged, ids, approved_version)
    completed = _dt.datetime.now(_dt.timezone.utc).isoformat()
    _require(_instant(created) <= _instant(completed), "回执早于生成")
    receipt = _encoded(_receipt(frozen, index_bytes, completed))
    temp = final / (".receipt-" + uuid.uuid4().hex)
    temp_id = _new_bytes(temp, receipt)
    _sync_w5_dir(final)
    _require(freeze() == frozen and _read_w5(temp) == (temp_id, receipt), "提交前证据漂移")
    _match_files(final, packaged, ids)
    guard(final)
    done = final / "complete.json"
    _commit_w5(temp, done, cancelled)
    _require(_read_w5(done) == (temp_id, receipt), "缺少完整完成回执")
    return dict(status, receipt=str(done), cancelled_after_commit=bool(cancelled()))


def _checked_w5(verify_only, **kwargs):
    try:
        return _managed_w5(verify_only=verify_only, **kwargs)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("受管输入缺项或类型无效") from exc


def publish_managed_w5(**kwargs):
    """仅供受管编排器显式调用。拒绝时抛异常，绝不调用部署。"""
    return _checked_w5(False, **kwargs)


def verify_w5_receipt(**kwargs):
    """消费者只接受完整回执，并从外部可信凭据重新核对整个包。"""
    return _checked_w5(True, **kwargs)
