"""Strategy Compiler orchestrator (PR6b-1, CP7).

End-to-end pipeline entry point: strategy_spec.json → build_strategy_ir →
render (QS + PTrade) → 7 validators → run_card.json.

Design principle (handoff §1 关键决策): the orchestrator is the SINGLE writer
of run_card.json + variant_consistency_report.json. Validators are pure
functions that return result tuples; the orchestrator collects them and maps
each to the run_card schema fields in one place (single source of truth for
field mapping, documented in handoff §2 CP7).

Stage machine (run_card.schema.json `stage` enum):
    SPEC_ONLY → STATIC_VALIDATED → SMOKE_EXECUTED
The `stage` field records which pipeline STEP was reached (not pass/fail — that
is the `status` field). Advancement rules:
  - SPEC_ONLY: schema/contracts validation failed → IR never built, stop here.
  - STATIC_VALIDATED: IR + render + static validators all RAN. Reached whether
    the static validators PASS or BLOCK — the static step executed, so the
    stage reflects that. (A static BLOCK is recorded in `validation.*` and
    `status`; the stage is not rolled back to SPEC_ONLY, which would falsely
    imply IR/render never happened.)
  - SMOKE_EXECUTED: the smoke step RAN. Reached only when static validators
    PASS (a static-failing strategy is not engine-worthy, so smoke is NOT
    attempted). If the capability gate blocks, stage is SMOKE_EXECUTED with
    smoke status BLOCKED (R6: code generated + static passed + execution
    blocked honestly recorded).

Golden protection (contract §6): render() raises on protected IDs; the
orchestrator surfaces this as a top-level error (not a silent run_card).

CLI:
    python -m quantstudio.strategy_compiler.orchestrator <spec.json> [--start <date>] [--end <date>] [--out-dir <dir>]
"""

from __future__ import annotations

import datetime
import hashlib
import json
import platform
import sys
from pathlib import Path
from typing import Any

from .build_strategy_ir import build_strategy_ir
from .contracts import ContractValidationError, validate_strategy_spec
from .ir_nodes import StrategyIR
from .portability_rules import validate_qmt_portability
from .render import GoldenProtectionError, output_filename, render_ptrade, render_quantstudio
from .render_qmt import render_qmt
from .validators.check_hard_filters import check_hard_filters
from .validators.compare_strategy_variants import compare_strategy_variants


def _write_gen_sidecar(product_path, strategy_id=None):
    """PD-2026-0019 IMPORT-FRESHNESS：写第一跳产物的**旁挂**生成时刻戳。

    形态＝`<product>.gen.json`（**不进产物本体**）：
      - 产物本体零污染 ⇒ 第一跳产物哈希跨次可复现（黄金对照文化不可弃）；
      - 第二跳 AST 往返会丢弃注释 ⇒ 内嵌注释形活不到交付产物（2026-11-07 实测）。
    deploy 前置闸门（`preflight.check_import_freshness`）读该 sidecar 判「假重转」。
    """
    side = Path(str(product_path) + ".gen.json")
    payload = {
        "strategy_id": strategy_id,
        "product": Path(product_path).name,
        "gen_ts": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    }
    side.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return side
from .validators.run_smoke_backtest import run_smoke_backtest
from .validators.scan_lookahead import scan_lookahead
from .validators.validate_local_strategy import validate_local_strategy
from .validators.validate_ptrade_portability import validate_ptrade_portability


class StrategyPipelineError(RuntimeError):
    """QMT 产物写盘 fail-closed 错误（M2a：gbk 转码失败，不静默替换）。

    依据：M1-rev2 风险清单 3（gbk 不可编码字符 fail-closed——BLOCK 报错不静默
    替换；转写册实测 gbk-only 支持）。CLI 以独立退出码（5）面上报。
    """

# Stages (run_card.schema.json `stage` enum subset for PR6b-1; FIDELITY_COMPARED
# is PR6b-2/PR7 scope — never produced here).
_STAGE_SPEC_ONLY = "SPEC_ONLY"
_STAGE_SOURCE_IMPORTED = "SOURCE_IMPORTED"  # T4: source entry 阶段
_STAGE_STATIC_VALIDATED = "STATIC_VALIDATED"
_STAGE_SMOKE_EXECUTED = "SMOKE_EXECUTED"

# checkStatus values (run_card.schema.json definitions.checkStatus enum).
_CHECK_PASS = "PASS"
_CHECK_BLOCKED = "BLOCKED"
_CHECK_NOT_RUN = "NOT_RUN"
_CHECK_FAILED = "FAILED"

# Skill version for run_card contract_versions.skill_version.
# G4: bumped to 0.3.2-mvp (G1-I basket + G2 CP3 reference + G3 package + G4 CLI release).
_SKILL_VERSION = "0.3.2-mvp"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _check_status_from_ok(ok: bool, ran: bool = True) -> str:
    """Map a validator ok flag to run_card checkStatus."""
    if not ran:
        return _CHECK_NOT_RUN
    return _CHECK_PASS if ok else _CHECK_BLOCKED


def _collect_violation_strs(violations: list) -> list[str]:
    """Flatten Violation objects to readable strings for run_card evidence."""
    return [str(v) for v in violations]


def _write_qmt_product(code: str, path: Path) -> None:
    """Write a QMT product as gbk bytes (M2a write point; fail-closed).

    纯 unicode -> gbk 转码在此执行（M1 §2.1 render_qmt 行：渲染层返回 unicode，
    写盘点集中转码）。转码失败 raise StrategyPipelineError——不静默替换字符
    （M1 风险清单 3）。LF 行尾直写（write_bytes，跨进程确定性与 byte-diff 稳定）。

    D-33 件 D（2026-10-16，②审边界表 B1 照准）：本函数即「GBK 写前拦截」的**实效位置**
    （写盘点单点；非独立脚本可独立达成）——失败消息带库条目指针 QD-2026-0001
    （knowledge/qmt/）；B1 属**不可豁免**类（编码契约不可协商，无 QS_KB_ACK 通道）；
    成功/失败各留一行 QS_KB_WRITEGATE 审计（纯增益：不改变写盘结果与转码语义）。
    """
    try:
        data = code.encode("gbk")
    except UnicodeEncodeError as e:
        bad = code[e.start:e.start + 1]
        print("[QS-QMT log.info] QS_KB_WRITEGATE path=%s verdict=BLOCK "
              "qd=QD-2026-0001 off=%d char=%r" % (path, e.start, bad))
        raise StrategyPipelineError(
            f"QMT product contains non-gbk-encodable characters "
            f"(fail-closed, no silent substitution): {path} — {e}; "
            f"库条目 QD-2026-0001（knowledge/qmt/，B1 不可豁免）"
        ) from e
    path.write_bytes(data)
    print("[QS-QMT log.info] QS_KB_WRITEGATE path=%s verdict=PASS gbk=1 bytes=%d"
          % (path, len(data)))


def orchestrate(
    spec: dict[str, Any],
    *,
    start: str | None = None,
    end: str | None = None,
    out_dir: Path | None = None,
    run_smoke: bool = True,
    target: str = "dual",
) -> dict[str, Any]:
    """Run the full pipeline for a strategy spec and write run_card.json.

    Args:
        spec: parsed strategy_spec.json dict.
        start, end: backtest window passed to the smoke engine.
        out_dir: output directory (default: output/generated_strategies/<id>).
        run_smoke: if False, skip the smoke step (stage stays STATIC_VALIDATED).
        target: 'dual' (default; QuantStudio+PTrade 双平台，既有行为零改变) or
            'qmt' (M2a：只渲染 QMT 平台——单产物 qmt/<id>_qmt.py，gbk 写盘；
            api_portability 走 QMT 白名单面；smoke 不适用本地引擎)。

    Returns:
        The run_card dict that was written.

    Raises:
        GoldenProtectionError: if strategy_id is golden-protected (render aborts).
        ContractValidationError: if the spec fails schema validation (stage
            stays SPEC_ONLY; still writes a run_card recording the failure).
        StrategyPipelineError: target='qmt' 且产物含 gbk 不可编码字符（fail-closed）。
    """
    if target not in ("dual", "qmt"):
        raise ValueError(
            f"unsupported target {target!r}; expected 'dual' or 'qmt' (M2a)"
        )
    strategy_id = spec["strategy_id"]
    profile_id = spec.get("engine_profile", {}).get("profile_id", "daily-bar-v1")
    ptrade_profile_id = spec.get("ptrade_profile", {}).get("profile_id", "ptrade-default")

    # Output dir
    if out_dir is None:
        out_dir = Path("output/generated_strategies") / strategy_id
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    created_at = datetime.datetime.now().astimezone().isoformat()
    run_id = f"{strategy_id}-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
    build_id = hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]

    artifacts: list[dict[str, Any]] = []
    known_limitations: list[str] = []
    warnings_all: list[str] = []

    # ------------------------------------------------------------------
    # Stage 1: SPEC_ONLY — schema + contracts timing validation
    # ------------------------------------------------------------------
    validation: dict[str, str] = {
        "schema": _CHECK_NOT_RUN, "timing": _CHECK_NOT_RUN,
        "hard_filters": _CHECK_NOT_RUN, "api_portability": _CHECK_NOT_RUN,
        "variant_consistency": _CHECK_NOT_RUN,
    }
    stage = _STAGE_SPEC_ONLY
    schema_ok = True

    try:
        validate_strategy_spec(spec)
        validation["schema"] = _CHECK_PASS
    except ContractValidationError as e:
        validation["schema"] = _CHECK_BLOCKED
        schema_ok = False
        known_limitations.append(f"schema/timing validation BLOCKED: {e}")

    # If schema fails, we cannot trust the spec to build IR — write a minimal
    # run_card and stop. (build_strategy_ir on an invalid spec is undefined.)
    if not schema_ok:
        run_card = _build_run_card(
            run_id=run_id, strategy_id=strategy_id, build_id=build_id,
            created_at=created_at, stage=stage, status="BLOCKED",
            spec=spec, ir=None, profile_id=profile_id,
            ptrade_profile_id=ptrade_profile_id, execution_status="BLOCKED",
            artifacts=[], validation=validation, smoke_result=None,
            known_limitations=known_limitations, warnings=warnings_all,
            start=start, end=end,
        )
        _write_run_card(run_card, out_dir)
        return run_card

    # ------------------------------------------------------------------
    # Stage 2: build IR + render (SPEC_ONLY → advancing)
    # ------------------------------------------------------------------
    ir = build_strategy_ir(spec)

    # Persist spec + IR artifacts
    spec_path = out_dir / "strategy_spec.json"
    spec_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False), encoding="utf-8")
    ir_path = out_dir / "strategy_ir.json"
    ir_path.write_text(json.dumps(ir.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    artifacts.append({"name": "strategy_spec.json", "path": str(spec_path), "sha256": _sha256_file(spec_path)})
    artifacts.append({"name": "strategy_ir.json", "path": str(ir_path), "sha256": _sha256_file(ir_path)})

    # Render platforms (may raise GoldenProtectionError — surfaced to caller).
    # M2a additive branch: target='qmt' renders ONLY the QMT platform (single
    # product qmt/<id>_qmt.py, gbk fail-closed write); the dual branch below is
    # byte-identical to the pre-M2a behavior.
    if target == "qmt":
        qmt_code = render_qmt(ir)  # may also raise ValueError (minute deny)
        qmt_dir = out_dir / "qmt"
        qmt_dir.mkdir(parents=True, exist_ok=True)
        qmt_path = qmt_dir / output_filename(strategy_id, "qmt")
        _write_qmt_product(qmt_code, qmt_path)
        artifacts.append({"name": qmt_path.name, "path": str(qmt_path),
                          "sha256": _sha256_file(qmt_path)})
    else:
        qs_code = render_quantstudio(ir)
        pt_code = render_ptrade(ir)
        qs_path = out_dir / f"{strategy_id}_quantstudio.py"
        pt_path = out_dir / f"{strategy_id}_ptrade.py"
        qs_path.write_text(qs_code, encoding="utf-8")
        pt_path.write_text(pt_code, encoding="utf-8")
        artifacts.append({"name": f"{strategy_id}_quantstudio.py", "path": str(qs_path), "sha256": _sha256_file(qs_path)})
        artifacts.append({"name": f"{strategy_id}_ptrade.py", "path": str(pt_path), "sha256": _sha256_file(pt_path)})

    validation["schema"] = _CHECK_PASS  # contracts.validate_strategy_spec ran above

    # ------------------------------------------------------------------
    # Stage 3: static validators (→ STATIC_VALIDATED)
    # ------------------------------------------------------------------
    # timing = scan_lookahead (lookahead/timing high-risk items)
    # M2a qmt target: scan the QMT product (AST detectors key on local lifecycle
    # names; IR-based checks are product-agnostic) — E1 wrapper semantics audited here.
    ok_look, v_look, w_look = scan_lookahead(
        ir, qmt_code if target == "qmt" else qs_code
    )
    validation["timing"] = _check_status_from_ok(ok_look)
    warnings_all.extend(w_look)
    known_limitations.extend(_collect_violation_strs(v_look))

    # hard_filters
    ok_hf, v_hf, w_hf = check_hard_filters(ir, spec)
    validation["hard_filters"] = _check_status_from_ok(ok_hf)
    warnings_all.extend(w_hf)
    known_limitations.extend(_collect_violation_strs(v_hf))

    # api_portability: dual = validate_local_strategy QS+PTrade + ptrade
    # portability (既有行为零改变)；qmt target = QMT 白名单面（M2a：对产物跑
    # validate_qmt_portability 而非 PTrade 面——PTrade 面对单目标 qmt 产物不适用）。
    if target == "qmt":
        ok_port, v_port, w_port = validate_qmt_portability(qmt_code)
        port_ok = ok_port
        validation["api_portability"] = _check_status_from_ok(port_ok)
        warnings_all.extend(w_port)
        known_limitations.extend(_collect_violation_strs(v_port))
    else:
        ok_qs, v_qs, w_qs = validate_local_strategy(spec, ir, qs_code, "quantstudio")
        ok_pt, v_pt, w_pt = validate_local_strategy(spec, ir, pt_code, "ptrade-default")
        ok_port, v_port, w_port = validate_ptrade_portability(pt_code, ir, spec)
        port_ok = ok_qs and ok_pt and ok_port
        validation["api_portability"] = _check_status_from_ok(port_ok)
        warnings_all.extend([*w_qs, *w_pt, *w_port])
        known_limitations.extend(_collect_violation_strs([*v_qs, *v_pt, *v_port]))

    # variant_consistency (14-dimension) — dual only: qmt 单目标构建无双产物
    # 变体可比（NOT_RUN 诚实登记；下方 status 汇总只计入实际运行的校验项，
    # 与 orchestrate_source 同款语义）。
    ok_var = True
    variant_report = None
    if target == "qmt":
        known_limitations.append(
            "variant_consistency NOT_RUN: single-target qmt build (no dual variants to compare)"
        )
    else:
        ok_var, v_var, w_var, variant_report = compare_strategy_variants(spec, ir, qs_code, pt_code)
        validation["variant_consistency"] = _check_status_from_ok(ok_var)
        warnings_all.extend(w_var)
        known_limitations.extend(_collect_violation_strs(v_var))

    static_ok = ok_look and ok_hf and port_ok and ok_var
    # Stage advances to STATIC_VALIDATED once the static validators have RUN,
    # regardless of pass/block — the step executed. (status reflects pass/block.)
    stage = _STAGE_STATIC_VALIDATED

    # Write variant_consistency_report.json (single writer rule; dual only —
    # qmt target does not run the 14-dimension compare)
    if variant_report is not None:
        vc_path = out_dir / "variant_consistency_report.json"
        vc_path.write_text(json.dumps(variant_report, indent=2, ensure_ascii=False), encoding="utf-8")
        artifacts.append({"name": "variant_consistency_report.json", "path": str(vc_path), "sha256": _sha256_file(vc_path)})

    # ------------------------------------------------------------------
    # Stage 4: capability inspection + smoke (→ SMOKE_EXECUTED)
    # ------------------------------------------------------------------
    smoke_result: dict[str, Any] | None = None
    overall_status = "BLOCKED"
    execution_status_for_card = "BLOCKED"

    if static_ok and run_smoke and target == "dual":
        try:
            capability_report = _inspect_capabilities(strategy_id, profile_id)
        except Exception as e:  # pragma: no cover — env-dependent
            capability_report = {"overall_execution_status": "BLOCKED",
                                 "blockers": [f"capability inspection failed: {e}"]}
            warnings_all.append(f"capability inspection error: {e}")

        exec_status = capability_report.get("overall_execution_status", "BLOCKED")
        execution_status_for_card = exec_status

        cap_path = out_dir / "capability_report.json"
        cap_path.write_text(json.dumps(capability_report, indent=2, ensure_ascii=False), encoding="utf-8")
        artifacts.append({"name": "capability_report.json", "path": str(cap_path), "sha256": _sha256_file(cap_path)})

        smoke_status, smoke_result, w_smoke = run_smoke_backtest(
            qs_path, capability_report, start=start, end=end, profile_id=profile_id,
        )
        warnings_all.extend(w_smoke)
        # Stage advances to SMOKE_EXECUTED regardless of PASS/BLOCKED/FAILED —
        # the smoke step RAN (or was honestly blocked by capability), which is
        # the SMOKE_EXECUTED contract.
        stage = _STAGE_SMOKE_EXECUTED
    elif not static_ok:
        # Static failure: smoke intentionally NOT attempted (no point hitting
        # the engine for a strategy that already failed static checks).
        known_limitations.append(
            "smoke backtest skipped: static validation BLOCKED (strategy not engine-worthy)"
        )
    elif target == "qmt":
        # M2a: QMT product (QMT innerApi init(C)/handlebar(C)) targets the QMT
        # client runtime — not local-engine runnable. Verification belongs to
        # the M5 user-domain QMT client checklist (M1 路线 M5).
        known_limitations.append(
            "smoke backtest skipped: qmt target product (QMT innerApi lifecycle) "
            "is not local-engine runnable; M5 user-domain QMT client verification"
        )

    # ------------------------------------------------------------------
    # Assemble run_card.json
    # ------------------------------------------------------------------
    # Overall status: PASS only if all checks PASS AND smoke PASS.
    # Only checks that RAN are judged (NOT_RUN 不计入失败)——与 orchestrate_source
    # 同款语义；dual 路径五个校验键此刻必然全部置位（schema-fail 已提前返回），
    # 故该过滤对 dual 为逐行为等价（M2a qmt: variant_consistency=NOT_RUN）。
    checks_run = {k: v for k, v in validation.items() if v != _CHECK_NOT_RUN}
    all_checks_pass = all(v == _CHECK_PASS for v in checks_run.values())
    if not all_checks_pass:
        overall_status = "BLOCKED"
    elif smoke_result is None:
        overall_status = "PARTIAL"  # static passed, smoke not run
    elif smoke_result.get("status") == "PASS":
        overall_status = "PASS"
    elif smoke_result.get("status") == "BLOCKED":
        overall_status = "BLOCKED"
    else:
        overall_status = "FAILED"

    run_card = _build_run_card(
        run_id=run_id, strategy_id=strategy_id, build_id=build_id,
        created_at=created_at, stage=stage, status=overall_status,
        spec=spec, ir=ir, profile_id=profile_id,
        ptrade_profile_id=ptrade_profile_id, execution_status=execution_status_for_card,
        artifacts=artifacts, validation=validation, smoke_result=smoke_result,
        known_limitations=known_limitations, warnings=warnings_all,
        start=start, end=end,
        qmt_target={"target": "qmt", "encoding": "gbk"} if target == "qmt" else None,
    )
    _write_run_card(run_card, out_dir)
    return run_card


def _read_source_code_same_as_converter(path: Path) -> str:
    """Read source with the same utf-8-sig -> gbk fallback as source converters."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return path.read_text(encoding="gbk")


def orchestrate_source(
    source_path: str | Path,
    *,
    start: str | None = None,
    end: str | None = None,
    out_dir: Path | None = None,
    run_smoke: bool = True,
    strict: bool = True,
    etf_pool_start_date: str | None = None,   # 07 规格：ETF 静态池固化起始日 "YYYY-MM-DD"
    db_path: str | Path | None = None,        # 07 规格：查 etf_basic 的库路径（默认 data/quantstudio.db）
    exclude_bse: bool = False,                # P-D13 C1b：北交所过滤（对齐平台口径）
    engine_profile: str | None = None,        # 2026-09-09 转换门禁：get_index_day_bar 生命周期/profile 判定输入
    target: str = "dual",                     # M2b 块3：'dual'（PTrade 面，缺省）或 'qmt'（QMT 转换面）
    deploy_qmt: bool = False,                 # M5.2 件4 层2：QMT 产物落盘后自动部署到 config 部署目录
) -> dict[str, Any]:
    """Source entry 全流程：源码 → 转换 → 门禁 → round-trip 冒烟 → run_card（T4）。

    与 orchestrate(spec) 平行：同样的校验器与单一 writer 原则（run_card 只由
    本函数写）。stage 序列：SOURCE_IMPORTED → STATIC_VALIDATED → SMOKE_EXECUTED。
    run_card_version = "1.1"（stage 枚举新增 SOURCE_IMPORTED，1.0 消费者不兼容）。

    Args:
        source_path: 本地策略 .py 路径（quantstudio/backtest/strategies/*.py）。
        start, end: round-trip 冒烟回测窗口（YYYY-MM-DD）。
        out_dir: 输出目录（默认 output/ptrade_export/<strategy_id>）。
        run_smoke: False 时跳过冒烟（stage 停在 STATIC_VALIDATED）。
        strict: True 时 BLOCK 动作即失败（一期固定 True）。
        target: 'dual'（缺省；PTrade 转换面——既有行为与产物零改变）或 'qmt'
            （M2b 块3：convert_source_qmt 转换面；产物 qmt/<id>_qmt.py 经
            _write_qmt_product 以 gbk fail-closed 写盘；api_portability 走
            validate_qmt_portability QMT 白名单面，不调 PTrade 双校验器；
            smoke 不适用——stage 停在 STATIC_VALIDATED、smoke_result=None，
            照 M2a orchestrate(target='qmt') 口径）。

    Returns:
        run_card dict（已写盘）。

    Raises:
        ValueError: target 非 'dual'/'qmt'。
        GoldenProtectionError: strategy_id 命中 golden-protected 清单。
        FileNotFoundError: source_path 不存在或不是 .py。
        ContractValidationError: source_import_report 校验失败（BLOCK actions）。
        StrategyPipelineError: target='qmt' 且产物含 gbk 不可编码字符（fail-closed）。
    """
    if target not in ("dual", "qmt"):
        raise ValueError(
            f"unsupported target {target!r}; expected 'dual' or 'qmt' (M2b 块3 source 路径)"
        )

    path = Path(source_path)
    if not path.is_file() or path.suffix != ".py":
        raise FileNotFoundError(f"source_path 必须是存在的 .py 文件: {source_path}")
    try:
        source_pre = _read_source_code_same_as_converter(path)
    except UnicodeDecodeError:
        # Converter will surface the encoding error through result.errors.
        source_pre = None

    created_at = datetime.datetime.now().astimezone().isoformat()
    run_id = f"{path.stem}-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"

    # 1) 转换（07 规格：ETF FREEZE 参数透传；P-D13 C1b exclude_bse 透传）——
    #    target='qmt'（M2b 块3）：QMT 转换面 convert_source_qmt（独立模块，不触
    #    PTrade 侧 convert_source；不写盘——写盘在步骤 3 gbk fail-closed 落盘）
    if target == "qmt":
        from .source_import_qmt import convert_source_qmt
        result = convert_source_qmt(
            path, strategy_id=path.stem.replace("_quantstudio", ""), verbose=True,
            engine_profile=engine_profile)
    else:
        from .source_import import convert_source
        result = convert_source(path, etf_pool_start_date=etf_pool_start_date,
                                db_path=db_path, exclude_bse=exclude_bse,
                                engine_profile=engine_profile)
    strategy_id = path.stem.replace("_quantstudio", "")
    build_id = hashlib.sha256(result.converted_code.encode("utf-8")).hexdigest()[:12]

    # Golden protection：写盘前检查（复用 render 的清单）
    from .render import _assert_not_protected
    _assert_not_protected(strategy_id)

    # 输出目录：--out 视为父目录，内部拼 strategy_id（与 build_strategy_package 语义一致）
    base_out = Path(out_dir) if out_dir else Path("output/ptrade_export")
    out_dir = base_out / strategy_id
    out_dir.mkdir(parents=True, exist_ok=True)

    artifacts: list[dict[str, Any]] = []
    known_limitations: list[str] = []
    warnings_all = list(result.warnings)
    validation: dict[str, str] = {
        "schema": _CHECK_NOT_RUN, "timing": _CHECK_NOT_RUN,
        "hard_filters": _CHECK_NOT_RUN, "api_portability": _CHECK_NOT_RUN,
        "variant_consistency": _CHECK_NOT_RUN, "source_import": _CHECK_NOT_RUN,
    }
    stage = _STAGE_SOURCE_IMPORTED

    # 2) 转换失败（BLOCK）→ 写最小 run_card，不产出半成品
    if result.errors:
        validation["source_import"] = _CHECK_BLOCKED
        known_limitations.extend(result.errors)
        # （与 dual 同构：早退路径组装 report 但不落盘——不产半成品）
        if target == "qmt":
            report = _assemble_source_report_qmt(path, strategy_id, created_at, result, "BLOCKED")
        else:
            report = _assemble_source_report(path, strategy_id, created_at, result, "BLOCKED")
        run_card = _build_run_card(
            run_id=run_id, strategy_id=strategy_id, build_id=build_id,
            created_at=created_at, stage=stage, status="BLOCKED",
            spec={"strategy_id": strategy_id, "contract_versions": {}}, ir=None,
            profile_id="daily-bar-v1", ptrade_profile_id="ptrade-default",
            execution_status="BLOCKED", artifacts=artifacts, validation=validation,
            smoke_result=None, known_limitations=known_limitations,
            warnings=warnings_all, start=start, end=end,
        )
        _write_run_card(run_card, out_dir)
        return run_card

    # 2.5) GAP-CONV-09 source 前视门：在任何产物写盘（524）之前，检查 source
    # 原文与真实转换产物；先按转换器同一编码读取并核同一输入，漂移即停。
    if source_pre is None:
        source_post = None
    else:
        try:
            source_post = _read_source_code_same_as_converter(path)
        except UnicodeDecodeError as exc:
            raise StrategyPipelineError(
                f"source input drift/unreadable during conversion: {path} — {exc}"
            ) from exc
        if source_post != source_pre:
            raise StrategyPipelineError(
                f"source input drift detected during conversion (same input required): {path}"
            )

    source_profile = engine_profile or "daily-bar-v1"
    source_context = {
        "origin": "source_import" if target == "dual" else "source_import_qmt",
        "profile": source_profile,
        "lifecycle": (
            "handle_data+close_run_daily"
            if target == "dual"
            else "init+handlebar"
        ),
    }
    look_inputs: list[tuple[str, str]] = []
    if source_pre is not None:
        look_inputs.append(("source", source_pre))
    look_inputs.append(("converted", result.converted_code))
    look_ok = True
    look_violations = []
    for _label, _code in look_inputs:
        _ok, _violations, _warnings = scan_lookahead(
            None, _code, source_context=source_context
        )
        look_ok = look_ok and _ok
        look_violations.extend(_violations)
        warnings_all.extend(_warnings)
    validation["timing"] = _check_status_from_ok(look_ok)
    if not look_ok:
        known_limitations.extend(_collect_violation_strs(look_violations))
        run_card = _build_run_card(
            run_id=run_id, strategy_id=strategy_id, build_id=build_id,
            created_at=created_at, stage=stage, status="BLOCKED",
            spec={"strategy_id": strategy_id, "contract_versions": {}}, ir=None,
            profile_id="daily-bar-v1", ptrade_profile_id="ptrade-default",
            execution_status="BLOCKED", artifacts=artifacts, validation=validation,
            smoke_result=None, known_limitations=known_limitations,
            warnings=warnings_all, start=start, end=end,
        )
        _write_run_card(run_card, out_dir)
        return run_card

    # 3) 落盘转换产物 + 报告（dual：PTrade 产物 utf-8；qmt：QMT 产物 gbk fail-closed）
    if target == "qmt":
        qmt_dir = out_dir / "qmt"  # out_dir 仍为 base_out/<strategy_id>（与 dual 同构）
        qmt_dir.mkdir(parents=True, exist_ok=True)
        qmt_path = qmt_dir / f"{strategy_id}_qmt.py"
        _write_qmt_product(result.converted_code, qmt_path)  # :102-116 gbk fail-closed 复用
        artifacts.append({"name": qmt_path.name, "path": str(qmt_path),
                          "sha256": _sha256_file(qmt_path)})
        # M5.2 件4 层2：--deploy-qmt 末端钩子——产物落盘后自动部署（目录未设置则告警跳过，不 BLOCK）
        if deploy_qmt:
            try:
                from .qmt_deploy import deploy_file, resolve_deploy_dir
                _dep_dir = resolve_deploy_dir()
                if _dep_dir is None:
                    warnings_all.append(
                        "[deploy-qmt] 部署跳过：部署目录未设置"
                        "（scripts/qmt_deploy.py --qmt-path <dir> --save 或界面设置）")
                else:
                    _dep = deploy_file(qmt_path, _dep_dir, strategy_id=strategy_id,
                                       origin="convert-hook")
                    artifacts.append({"name": _dep["dst"].rsplit("/", 1)[-1].rsplit("\\", 1)[-1],
                                      "path": _dep["dst"], "sha256": _dep["sha256"],
                                      "deployed": True})
            except (FileNotFoundError, AssertionError) as _exc:
                warnings_all.append(f"[deploy-qmt] 部署失败（转换产物不受影响）: {_exc}")
        report = _assemble_source_report_qmt(path, strategy_id, created_at, result, "PASS")
    else:
        pt_path = out_dir / f"{strategy_id}_ptrade.py"
        pt_path.write_text(result.converted_code, encoding="utf-8")
        _write_gen_sidecar(pt_path, strategy_id)
        artifacts.append({"name": pt_path.name, "path": str(pt_path),
                          "sha256": _sha256_file(pt_path)})
        report = _assemble_source_report(path, strategy_id, created_at, result, "PASS")
    from .contracts import ContractValidationError, validate_source_import_report
    try:
        validate_source_import_report(report)
        validation["source_import"] = _CHECK_PASS
    except ContractValidationError as e:
        validation["source_import"] = _CHECK_BLOCKED
        known_limitations.append(f"source_import_report 校验失败: {e}")
    report_path = out_dir / "source_import_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    artifacts.append({"name": "source_import_report.json", "path": str(report_path),
                      "sha256": _sha256_file(report_path)})

    # 4) 静态校验（dual：复用现有 PTrade 双校验器——既有行为零改变；
    #    qmt：validate_qmt_portability QMT 白名单面，不调 PTrade 双校验器）
    if target == "qmt":
        ok_port, v_port, w_port = validate_qmt_portability(result.converted_code)
        port_ok = ok_port
        validation["api_portability"] = _check_status_from_ok(port_ok)
        warnings_all.extend(w_port)
        known_limitations.extend(_collect_violation_strs(v_port))
    else:
        from .validators.validate_local_strategy import validate_local_strategy
        from .validators.validate_ptrade_portability import validate_ptrade_portability
        ok_qs, v_qs, w_qs = validate_local_strategy(
            None, None, result.converted_code, "ptrade-default")
        ok_port, v_port, w_port = validate_ptrade_portability(
            result.converted_code, None, None)
        port_ok = ok_qs and ok_port
        validation["api_portability"] = _check_status_from_ok(port_ok)
        warnings_all.extend([*w_qs, *w_port])
        known_limitations.extend(_collect_violation_strs([*v_qs, *v_port]))
    stage = _STAGE_STATIC_VALIDATED

    # 5) capability + round-trip 冒烟（dual 专属；qmt 不适用——照 M2a 口径）
    # [SDD-SYNC: v2.1 SPEC-W4-BASE-001] M6: capability/smoke share one
    # normalized profile and the explicit db_path (default only when None).
    profile_for_gate = engine_profile or "daily-bar-v1"
    smoke_result: dict[str, Any] | None = None
    execution_status_for_card = "BLOCKED"
    if target == "qmt":
        # M2b 块3：QMT 产物（innerApi init(C)/handlebar(C)）面向 QMT 客户端运行时，
        # 不入本地引擎冒烟（stage 停在 STATIC_VALIDATED、smoke_result=None；
        # M5 用户域 QMT 客户端核验清单承接——与 orchestrate(target='qmt') 同款文案）。
        known_limitations.append(
            "smoke backtest skipped: qmt target product (QMT innerApi lifecycle) "
            "is not local-engine runnable; M5 user-domain QMT client verification"
        )
    elif port_ok and run_smoke:
        try:
            capability_report = _inspect_capabilities(
                strategy_id, profile_for_gate, db_path=db_path)
        except Exception as e:
            capability_report = {"overall_execution_status": "BLOCKED",
                                 "blockers": [f"capability inspection failed: {e}"]}
            warnings_all.append(f"capability inspection error: {e}")
        execution_status_for_card = capability_report.get("overall_execution_status", "BLOCKED")
        cap_path = out_dir / "capability_report.json"
        cap_path.write_text(json.dumps(capability_report, indent=2, ensure_ascii=False),
                            encoding="utf-8")
        artifacts.append({"name": "capability_report.json", "path": str(cap_path),
                          "sha256": _sha256_file(cap_path)})
        smoke_status, smoke_result, w_smoke = run_smoke_backtest(
            pt_path, capability_report, start=start, end=end,
            profile_id=profile_for_gate, db_path=db_path)
        warnings_all.extend(w_smoke)
        stage = _STAGE_SMOKE_EXECUTED
    elif not port_ok:
        known_limitations.append("smoke backtest skipped: static validation BLOCKED")

    # 6) status 汇总（只检查实际运行的校验项；NOT_RUN 不计入失败）
    checks_run = {k: v for k, v in validation.items() if v != _CHECK_NOT_RUN}
    all_checks_pass = all(v == _CHECK_PASS for v in checks_run.values())
    if not all_checks_pass:
        overall_status = "BLOCKED"
    elif smoke_result is None:
        overall_status = "PARTIAL"
    elif smoke_result.get("status") == "PASS":
        overall_status = "PASS"
    elif smoke_result.get("status") == "BLOCKED":
        overall_status = "BLOCKED"
    else:
        overall_status = "FAILED"

    run_card = _build_run_card(
        run_id=run_id, strategy_id=strategy_id, build_id=build_id,
        created_at=created_at, stage=stage, status=overall_status,
        spec={"strategy_id": strategy_id, "contract_versions": {}}, ir=None,
        profile_id="daily-bar-v1", ptrade_profile_id="ptrade-default",
        execution_status=execution_status_for_card, artifacts=artifacts,
        validation=validation, smoke_result=smoke_result,
        known_limitations=known_limitations, warnings=warnings_all,
        start=start, end=end,
        design_metadata_resolution=getattr(result, "design_metadata_resolution", None),
        # M2b 块3：qmt 单目标构建登记（顶层新键，schema 已支持；dual 恒 None）
        qmt_target={"target": "qmt", "encoding": "gbk"} if target == "qmt" else None,
    )
    _write_run_card(run_card, out_dir)
    return run_card


# [SDD-SYNC: v1.5 SPEC-W5-HANDOFF-001] 只接受显式提交的离线 dual 导入凭据。
def finalize_w5_handoff(*, inputs: Path, credential: Path, credential_sha256: str,
                        managed_root: Path, policy, approved_version: str, cancelled) -> dict[str, Any]:
    """调用方从可信登记取得凭据摘要，转换与两份报告均完成后方可调用。"""
    from quantstudio.ptrade_deploy.handoff_manifest import publish_managed_w5

    return publish_managed_w5(
        inputs=inputs, credential=credential, credential_sha256=credential_sha256,
        managed_root=managed_root, policy=policy, approved_version=approved_version,
        cancelled=cancelled,
    )


def run_managed_w5(**completed_import) -> dict[str, Any]:
    """显式受管编排，缺件或校验失败直接阻断，降级由调用方单独呈裁。"""
    return finalize_w5_handoff(**completed_import)


def _assemble_source_report(
    source_path: Path, strategy_id: str, created_at: str,
    result, status: str,
) -> dict[str, Any]:
    """把 SourceImportResult 组装为 source_import_report.schema.json 契约 dict。"""
    return {
        "report_version": "1.0",
        "source_path": str(source_path),
        "strategy_id": strategy_id,
        "created_at": created_at,
        "status": status,
        "actions": [
            {
                "action_type": a.action_type, "rule_id": a.rule_id,
                "api_name": a.api_name, "line": a.line, "severity": a.severity,
                "old_text": a.old_text, "new_text": a.new_text, "message": a.message,
            }
            for a in result.actions
        ],
        "coverage": result.coverage,
        "warnings": result.warnings,
        "errors": result.errors,
        # 2026-09-09 设计元数据解析（终审阻断 C：结构化记录，转换证据可追溯）
        "design_metadata_resolution": getattr(result, "design_metadata_resolution", None),
    }


# QmtAction 内部动作分类 → source_import_report.schema.json action_type 枚举映射
# （M2b 块3）。QmtAction 六字段（action_type/rule_id/api_name/line/severity/message）
# 与 schema actions[].required 逐一同构；old_text/new_text QMT 侧不承载 → 省略
# （该二键为 schema 可选项且非 nullable，不得传 None）。
_QMT_ACTION_TYPE_MAP: dict[str, str] = {
    "coding_header": "REWRITE",      # (e) PEP263 编码声明替换为 #coding:gbk
    "code_normalized": "NORMALIZE",  # (d) 证券代码字面量归一（.SS→.SH）
    "deny_removed": "REMOVE",        # (f) DENY API 调用剥除（留审计行）
    "semantic_diff": "DEGRADE",      # (i) run_daily 时间坍缩等语义差登记
    "lifecycle_rename": "REWRITE",   # (h) initialize→init / handle_data→handlebar
    "lifecycle_move": "REWRITE",     # (h) before/after 迁移至 handlebar 前后段
    "wrapper_wired": "SHIM",         # (m2) 机制②同名遮蔽接线审计
}


def _assemble_source_report_qmt(
    source_path: Path, strategy_id: str, created_at: str,
    result, status: str,
) -> dict[str, Any]:
    """把 QmtSourceResult 组装为 source_import_report.schema.json 契约 dict（M2b 块3）。

    与 PTrade 侧 _assemble_source_report 同构、差异显式登记：
    - actions：内部动作分类经 _QMT_ACTION_TYPE_MAP 映射到契约枚举（未知类型回退
      REWRITE 并在 message 标注原值——新内部类型须补映射，不静默）；severity
      info/warn → INFO/WARN（契约枚举大写）；line=0（接线审计不落行号）→ 夹取
      为 1（schema minimum:1）。
    - coverage：QmtSourceResult 无 coverage 承载 → 现场统计（api_calls_seen=源码
      Name 调用 AST 计数；denylist_hits/normalized_params 按 rule_id f/d 计数；
      injected_helpers=机制②接线面 _WIRED_WRAPPER_NAMES——EXT/ZONE 组装恒全量注入）。
    - design_metadata_resolution：dict 透传（find_design_for_strategy 与 PTrade 侧
      同源）；None 省略（schema 该键可缺省、非 nullable）。
    """
    from .source_import_qmt import _WIRED_WRAPPER_NAMES
    actions: list[dict[str, Any]] = []
    for a in result.actions:
        mapped = _QMT_ACTION_TYPE_MAP.get(a.action_type)
        message = a.message
        if mapped is None:
            mapped = "REWRITE"
            message = "%s（action_type=%r 未入映射表，回退 REWRITE）" % (
                message, a.action_type)
        actions.append({
            "action_type": mapped, "rule_id": a.rule_id, "api_name": a.api_name,
            "line": max(1, int(a.line or 0)), "severity": str(a.severity).upper(),
            "message": message,
        })
    # coverage 现场统计（防御式：早退/编码异常路径不因统计失败二次崩溃）
    api_calls_seen = 0
    try:
        import ast as _ast
        try:
            text = source_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = source_path.read_text(encoding="gbk")
        api_calls_seen = sum(
            1 for n in _ast.walk(_ast.parse(text))
            if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name)
        )
    except Exception:
        api_calls_seen = 0
    report: dict[str, Any] = {
        "report_version": "1.0",
        "source_path": str(source_path),
        "strategy_id": strategy_id,
        "created_at": created_at,
        "status": status,
        "actions": actions,
        "coverage": {
            "api_calls_seen": api_calls_seen,
            "denylist_hits": sum(1 for a in result.actions if a.rule_id == "f"),
            "normalized_params": sum(1 for a in result.actions if a.rule_id == "d"),
            "injected_helpers": sorted(_WIRED_WRAPPER_NAMES),
        },
        "warnings": result.warnings,
        "errors": result.errors,
    }
    if result.design_metadata_resolution is not None:
        report["design_metadata_resolution"] = result.design_metadata_resolution
    return report


def _inspect_capabilities(strategy_id: str, profile_id: str,
                          db_path: str | Path | None = None) -> dict[str, Any]:
    """Run inspect_capabilities (Skill script) in-process to get capability_report.

    The inspector lives under skills/.../scripts/ (not in the quantstudio
    package). We import it by path to keep it the single capability source.
    [SDD-SYNC: v2.1 SPEC-W4-BASE-001] M6: explicit db path wins; None keeps
    the existing quantstudio._paths.db_path() fallback.
    """
    import importlib.util
    # The inspector lives under skills/.../scripts/ (not in the quantstudio
    # package). Resolve relative to this file: package is under quantstudio/,
    # skills is a sibling at the repo root.
    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "skills" / "quantstudio-strategy-compiler" / "scripts" / "inspect_capabilities.py"
    if not script.exists():
        raise FileNotFoundError(f"inspect_capabilities.py not found at {script}")
    spec = importlib.util.spec_from_file_location("inspect_capabilities", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)  # type: ignore[union-attr]

    from quantstudio._paths import db_path as _default_db_path
    resolved_db = Path(db_path) if db_path is not None else _default_db_path()
    return mod.inspect(resolved_db, profile_id, strategy_id)


def _build_run_card(
    *, run_id, strategy_id, build_id, created_at, stage, status,
    spec, ir, profile_id, ptrade_profile_id, execution_status,
    artifacts, validation, smoke_result, known_limitations, warnings,
    start, end, design_metadata_resolution=None, qmt_target=None,
) -> dict[str, Any]:
    """Assemble the run_card.json dict (run_card.schema.json-conformant)."""
    cv = spec.get("contract_versions", {})
    # data_window: use spec-declared window if present, else the passed start/end.
    dw_start = start or spec.get("data_window", {}).get("start")
    dw_end = end or spec.get("data_window", {}).get("end")
    as_of = spec.get("data_window", {}).get("as_of")
    # Fold warnings into approximations as human-readable notes (schema has no
    # top-level warnings array; approximations captures soft notices).
    approximations = list(dict.fromkeys(warnings))  # dedupe preserving order

    import quantstudio
    return {
        "run_card_version": "1.1",
        "run_id": run_id,
        "strategy_id": strategy_id,
        "build_id": build_id,
        "created_at": created_at,
        "stage": stage,
        "status": status,
        "contract_versions": {
            "strategy_spec_version": cv.get("strategy_spec_version", "1.0.0"),
            "engine_semantics_version": cv.get("engine_semantics_version", "1.0.0"),
            "provider_contract_version": cv.get("provider_contract_version", "1.0.0"),
            "security_code_rules_version": cv.get("security_code_rules_version", "1.0.0"),
            "ptrade_profile_version": cv.get("ptrade_profile_version", "1.0.0"),
            "renderer_version": cv.get("renderer_version", "1.0.0"),
            "skill_version": cv.get("skill_version", _SKILL_VERSION),
        },
        "profile": {
            "engine_profile_id": profile_id,
            "ptrade_profile_id": ptrade_profile_id,
            "execution_status": execution_status,
        },
        # M2a qmt 单目标构建登记（顶层新键，不动 profile 对象结构；dual 恒 None）
        "qmt_target": qmt_target,
        # 2026-09-09 设计元数据解析（终审阻断 C：run_card 记录解析状态与证据链）
        "design_metadata_resolution": design_metadata_resolution,
        "data_window": {"start": dw_start, "end": dw_end, "as_of": as_of},
        "artifacts": artifacts,
        "validation": validation,
        "smoke_backtest": smoke_result,
        "fidelity": None,  # PR7 scope (R7 PTrade fidelity compare)
        "approximations": approximations,
        "known_limitations": known_limitations,
        "reproducibility": {
            "python_version": platform.python_version(),
            "quantstudio_version": getattr(quantstudio, "__version__", "0.0.0"),
            "random_seed": None,
            "data_fingerprint": None,
        },
    }


def _write_run_card(run_card: dict, out_dir: Path) -> None:
    path = out_dir / "run_card.json"
    path.write_text(json.dumps(run_card, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="Strategy Compiler orchestrator: spec → IR → render → validate → run_card"
    )
    parser.add_argument("spec", help="Path to strategy_spec.json")
    parser.add_argument("--start", default=None, help="Smoke backtest start date (YYYY-MM-DD)")
    parser.add_argument("--end", default=None, help="Smoke backtest end date (YYYY-MM-DD)")
    parser.add_argument("--out-dir", default=None, help="Output directory (default: output/generated_strategies/<id>)")
    parser.add_argument("--no-smoke", action="store_true", help="Skip the smoke backtest step")
    args = parser.parse_args(argv)

    spec_path = Path(args.spec)
    if not spec_path.exists():
        print(f"ERROR: spec file not found: {spec_path}", file=sys.stderr)
        return 1
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"ERROR: invalid JSON in {spec_path}: {e}", file=sys.stderr)
        return 1

    try:
        run_card = orchestrate(
            spec,
            start=args.start, end=args.end,
            out_dir=Path(args.out_dir) if args.out_dir else None,
            run_smoke=not args.no_smoke,
        )
    except GoldenProtectionError as e:
        print(f"ERROR: golden protection — {e}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else Path("output/generated_strategies") / spec["strategy_id"]
    print(f"run_card written: {out_dir / 'run_card.json'}")
    print(f"  stage={run_card['stage']} status={run_card['status']}")
    print(f"  validation={run_card['validation']}")
    if run_card.get("smoke_backtest"):
        print(f"  smoke={run_card['smoke_backtest']['status']}")
    return 0 if run_card["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
