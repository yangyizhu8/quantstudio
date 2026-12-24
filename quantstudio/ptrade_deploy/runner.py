# -*- coding: utf-8 -*-
"""run_deploy 内核入口（对应设计文档 docs/ptrade-deploy-pipeline-design.md §4/§5.2）。

串联七段流水线 P0→P6：预检 → 画像 → 配置校验 → AST 变换 → 等价验证 → 平台门禁 → 交付。
任一段 FAIL 即停并保留已完成段结果；失败信息结构化可机读（DeployReport.to_dict）。

CLI（qs-compile deploy，M4）与 PyQt tab（M5）均调用本入口——单内核 + 双薄壳（§4），
对等判据为产物 SHA256 逐位一致（§7.3）。

说明：deploy.yaml 的**原始加载**（找 source 路径）发生在 P0 之前（预载 I/O，
非流水线段）；schema 校验仍在 P2 段执行——yaml 本身不可解析时流水线以
P2_config FAIL 终止（此时无从定位源码，属设计文档流水线顺序的唯一实现偏差，
在返回 notes 中显式声明）。
"""
from __future__ import annotations

import functools
import inspect
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from quantstudio.core.path_policy import PathPolicy

from . import config as config_mod
from . import deliver as deliver_mod
from . import equiv as equiv_mod
from . import gates as gates_mod
from . import handoff_manifest as handoff_mod
from . import preflight as preflight_mod
from . import profiler as profiler_mod
from . import transformer as transformer_mod

#: 仓库根（runner.py 位于 <repo>/quantstudio/ptrade_deploy/）
_REPO_ROOT = Path(__file__).resolve().parents[2]

#: 受管部署输出根目录名（与 deliver.DEFAULT_OUTPUT_ROOT_NAME 同源口径）
DEFAULT_OUTPUT_ROOT_NAME = "Demo_account_Real_account"

#: 流水线段顺序（P0→P6）
STAGE_ORDER = ("P0_preflight", "P1_profile", "P2_config", "P3_transform",
               "P4_equiv", "P5_gates", "P6_deliver")


@dataclass
class StageResult:
    """单段结果（PASS / FAIL / SKIPPED；details 结构化可机读）。"""

    stage: str
    status: str
    details: Dict[str, object] = field(default_factory=dict)
    reason: Optional[str] = None


@dataclass
class DeployReport:
    """run_deploy 汇总报告：各段结果 / 总状态 / 工件 / 附注。"""

    stage_results: Dict[str, StageResult] = field(default_factory=dict)
    status: str = "FAIL"
    artifacts: Dict[str, str] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    params: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "stages": {k: {"status": v.status, "reason": v.reason,
                           "details": v.details}
                       for k, v in self.stage_results.items()},
            "artifacts": self.artifacts,
            "notes": self.notes,
            "params": self.params,
        }


def _mark_skipped(stages: Dict[str, StageResult], failed: str) -> None:
    seen_fail = False
    for name in STAGE_ORDER:
        if name == failed:
            seen_fail = True
            continue
        if seen_fail and name not in stages:
            stages[name] = StageResult(name, "SKIPPED",
                                       reason=f"前置段 {failed} FAIL，本段跳过")


def _resolve_source(raw: dict, config_path: Path) -> Path:
    """source 路径解析：先 cwd 相对，再配置文件所在目录相对。"""
    src = str(raw.get("source", ""))
    cand = Path(src)
    if cand.exists():
        return cand
    alt = config_path.resolve().parent / src
    if alt.exists():
        return alt
    return cand  # 返回原路径由后续报错


#: 严审部署策略（operator 模式；来源=第一跳产物根，输出=仓库 Demo 根，allow_arbitrary=False）。
#: 三端生产壳（CLI / PyQt / Web 子进程）显式传入 ``default_policy()``（M3 第一刀已贯通）；
#: 仅测开放临时路径的夹具或脚本须显式传入 ``operator_policy(..., allow_arbitrary=True)``，
#: 内核不再接受省略 ``policy`` 或 ``policy=None``（OI-16 / M2-B11）。
def default_policy() -> "PathPolicy":
    from quantstudio.core.path_policy import operator_policy

    repo = _REPO_ROOT
    return operator_policy(
        source_roots=(repo / "output" / "ptrade_export",),
        output_roots=(repo / "Demo_account_Real_account",),
        allow_arbitrary=False,
    )


#: 保留旧名字供既有引用（Web 接线与测试注入均显式引用）。
DEFAULT_DEPLOY_POLICY = default_policy()


def _p3_input_errors(raw: dict, source_path: Path, policy: PathPolicy) -> list[str]:
    """统一严格输入闸门：PathPolicy containment + 固定输出根 + legacy 拒绝 + keep_versions。

    五项契约（G1/G3）：
      1. 来源必须落在 policy.source_roots（resolve + symlink 检查）；
      2. output.root 必须落在 policy.output_roots；
      3. keep_versions 仅 null/10/5（0 拒绝）；
      4. legacy（无 `.gen.json` sidecar）拒绝——判定范围=受管来源根内的第一跳产物
         （默认策略的受管根即 `output/ptrade_export`；`allow_arbitrary=True` 时在 run_deploy 外层已跳过本段）；
      5. L2 确认在壳层（CLI/GUI/Web），内核不重复。

    说明（OI-28）：本函数仅在 ``run_deploy`` 中 ``strict_gate=True``（即 ``allow_arbitrary=False``）
    分支调用；原非受管判断与分支（dead branch）已移除，空根严审策略（如 ``operator_policy()`` /
    ``web_policy()``）将直接触发 ``PathPolicy.ensure_source`` / ``ensure_output`` 抛出
    ``PATH_ARBITRARY_TARGET``。
    """
    from quantstudio.core.path_policy import PathPolicyError

    errors: list[str] = []
    out = raw.get("output") if isinstance(raw.get("output"), dict) else {}

    # ① 来源 containment（resolve + symlink + 根白名单/空根拒任意）；相对路径先解析为绝对
    resolved = Path(source_path).expanduser()
    if not resolved.is_absolute():
        resolved = resolved.resolve()
    try:
        policy.ensure_source(resolved, suffix=".py")
    except PathPolicyError as exc:
        errors.append(f"P3 source {exc.code}: {exc}")

    # ② 输出根 containment（含空根拒任意）
    raw_root = str(out.get("root") or DEFAULT_OUTPUT_ROOT_NAME)
    root = Path(raw_root)
    if not root.is_absolute():
        root = _REPO_ROOT / root
    try:
        policy.ensure_output(root)
    except PathPolicyError as exc:
        errors.append(f"P3 output.root {exc.code}: {exc}")

    # ③ keep_versions（受管契约：仅 null/10/5，0 拒绝）
    kv = out.get("keep_versions", None)
    if kv is not None:
        try:
            kv_int = int(kv)
        except (TypeError, ValueError):
            errors.append("P3 keep_versions 非法")
        else:
            if kv_int == 0 or kv_int not in (5, 10):
                errors.append("P3 keep_versions 仅允许 null/10/5")
    # ④ legacy（受管来源根内无 `.gen.json` sidecar 即拒）
    side = Path(str(resolved) + ".gen.json")
    if not side.is_file():
        errors.append("P3 legacy 无 GEN sidecar：默认拒绝")
    return errors


_POLICY_REQUIRED_MSG = (
    "run_deploy() 缺少有效的 policy 参数：请显式传入 policy，"
    "例如 default_policy() 或 operator_policy(...)（见 OI-16 / M2-B11）"
)


def _is_managed_policy(policy: PathPolicy) -> bool:
    """判定 policy 是否启用严格闸门：只要 allow_arbitrary=False 即严审（OI-28）。

    空根 + allow_arbitrary=False（如 ``operator_policy()`` / ``web_policy()``）
    同样视为严审并进入 P0，由 ``PathPolicy`` 抛出 ``PATH_ARBITRARY_TARGET`` 拒绝，严禁跳过 P0。
    """
    return not bool(policy.allow_arbitrary)


def _enforce_policy_required(fn):
    """确保省略 policy 与非 PathPolicy 入参（如 None/False/""/{}）均抛带指引的 TypeError（OI-27）。"""
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def _wrapper(*args, **kwargs):
        if "policy" not in kwargs:
            try:
                sig.bind(*args, policy=object(), **kwargs)
            except TypeError:
                sig.bind(*args, **kwargs)
            raise TypeError(_POLICY_REQUIRED_MSG)
        if not isinstance(kwargs["policy"], PathPolicy):
            raise TypeError(_POLICY_REQUIRED_MSG)
        return fn(*args, **kwargs)

    _wrapper.__signature__ = sig
    return _wrapper


@_enforce_policy_required
def run_deploy(
    config_path: str,
    *,
    policy: PathPolicy,
    compat: bool = False,
    handoff_manifest: Optional[str] = None,
    require_handoff_manifest: bool = False,
    managed_task: Optional[str] = None,
) -> DeployReport:
    """执行 P0→P6 七段流水线（OI-16 M3 第三刀断奶版：``policy`` 为必填 PathPolicy）。

    参数
    ----
    policy : PathPolicy
        **必填（keyword-only，无默认值，严禁省略或传非 ``PathPolicy`` 实例）**。
        省略 ``policy`` 或传入 ``None`` / 非 ``PathPolicy`` 值一律抛出 ``TypeError``，引导显式传入
        ``default_policy()`` 或 ``operator_policy(...)``（见 OI-16 / M2-B11 & OI-27）。
        只要 ``allow_arbitrary=False``（如 ``default_policy()``、隔离严审策略或空根严审策略
        ``operator_policy()`` / ``web_policy()``）即 ``strict_gate=True``；显式传入开放策略
        （如 ``operator_policy(source_roots=(), output_roots=(), allow_arbitrary=True)``）
        时 ``strict_gate=False``（见 OI-28）。
    compat : bool
        迁移期文档性别名（T2）：**不放宽任何安全闸**，仅登记 ``params.compat=True``；
        且与 ``policy`` 必传正交，不可绕过 ``policy`` 校验。
    """
    if not isinstance(policy, PathPolicy):
        raise TypeError(_POLICY_REQUIRED_MSG)
    strict = _is_managed_policy(policy)
    stages: Dict[str, StageResult] = {}
    notes: List[str] = []
    _mode = getattr(policy, "mode", "")
    params: Dict[str, object] = {"compat": bool(compat),
                                 "policy_mode": getattr(_mode, "value", str(_mode)),
                                 "strict_gate": strict}
    if compat:
        notes.append("compat=true（迁移期文档性别名：不放宽任何安全闸；五项禁放宽项全部生效）")
    cfg_path = Path(config_path)
    from . import managed_consumer as managed
    verified = None

    def rejected(error=None):
        err = error or managed.failure()
        return DeployReport(notes=[err["code"]], params=dict(params, **err))

    if managed_task is not None:
        # [SDD-SYNC: v1.6 SPEC-W2-CONSUME-001] 受管件不经过历史发现流程。
        verified = managed.inspect_task(managed_task, "cli")
        if isinstance(verified, dict):
            return rejected(verified)
        if (compat or handoff_manifest is not None or cfg_path != verified.config
                or not strict or policy.allow_symlinks or policy.source_roots != verified.policy().source_roots
                or policy.output_roots != verified.policy().output_roots):
            return rejected()
        require_handoff_manifest = True
        params["require_handoff_manifest"] = require_handoff_manifest

    # ---------- 预载（I/O，非流水线段） ----------
    try:
        if verified:
            cfg_bytes = managed._read_w5(cfg_path)[1]
            if managed._digest(cfg_bytes) != verified.task["config_sha256"]:
                return rejected()
            raw = yaml.safe_load(cfg_bytes.decode())
        else:
            raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        stages["P2_config"] = StageResult(
            "P2_config", "FAIL", reason=f"deploy.yaml 加载失败: {exc}")
        _mark_skipped(stages, "P2_config")
        return DeployReport(stages, "FAIL", notes=[
            "deploy.yaml 预载失败（yaml 不可解析）——流水线在 P2_config 终止；"
            "此为设计文档流水线顺序（P0 先行）的唯一实现偏差：无配置无法定位源码"],
            params=params)
    if not isinstance(raw, dict):
        stages["P2_config"] = StageResult(
            "P2_config", "FAIL", reason="deploy.yaml 根节点应为映射（dict）")
        _mark_skipped(stages, "P2_config")
        return DeployReport(stages, "FAIL", notes=["deploy.yaml 根节点非法"], params=params)

    source_path = _resolve_source(raw, cfg_path)
    try:
        if verified:
            identity, data = managed._read_w5(source_path)
            if ("handoff_manifest" in raw or source_path != verified.source
                    or identity != verified.identities[source_path]
                    or managed._digest(data) != verified.task["source_sha256"]):
                return rejected()
        else:
            data = managed.guard_history(source_path, policy)
        source_text = data.decode() if data is not None else source_path.read_text(encoding="utf-8")
    except Exception as exc:
        if managed.mounted():
            return rejected()
        stages["P2_config"] = StageResult(
            "P2_config", "FAIL", reason=f"源策略读取失败: {source_path} ({exc})")
        _mark_skipped(stages, "P2_config")
        return DeployReport(stages, "FAIL", notes=[f"源策略不可读: {source_path}"], params=params)

    contract = preflight_mod.load_contract()

    def _stop(failed: str, reason: str) -> DeployReport:
        _mark_skipped(stages, failed)
        return DeployReport(stages, "FAIL", notes=notes, params=params)

    # ---------- P0 预检 ----------
    try:
        # strict_gate=True 时启用托管根目录严审（containment / legacy .gen.json / keep_versions）；
        # 非托管开放策略（allow_arbitrary=True）跳过此段并记 strict_gate=False。
        if strict:
            _p3 = _p3_input_errors(raw, source_path, policy)
            if _p3:
                stages["P0_preflight"] = StageResult(
                    "P0_preflight", "FAIL", reason="；".join(_p3),
                    details={"p3_input_errors": _p3})
                return _stop("P0_preflight", stages["P0_preflight"].reason)
        # PD-2026-0019 IMPORT-FRESHNESS：产物内嵌 GEN 时刻早于第一跳源码 ⇒ 假重转，
        # 拒绝部署（fail-closed）。无 GEN 标记的 legacy 产物只提示不拒。
        _fresh = preflight_mod.check_import_freshness(source_path, source_text)
        if _fresh:
            stages["P0_preflight"] = StageResult(
                "P0_preflight", "FAIL", reason="；".join(_fresh),
                details={"import_freshness": _fresh})
            return _stop("P0_preflight", stages["P0_preflight"].reason)
        # M2-S1 / RFP-M2-002：W5 -> W2 17 字段交接 manifest 校验
        if verified:
            _hm_status = verified.detail["status"]
            _hm_details = dict(verified.detail, discovery="registered")
        else:
            _cfg_hm_raw = raw.get("handoff_manifest", "")
            _cfg_hm = _cfg_hm_raw.strip() if isinstance(_cfg_hm_raw, str) else ""
            _hm_path, _hm_source = handoff_mod.resolve_manifest_path(
                cfg_path, _cfg_hm, handoff_manifest, source_path
            )
            if _hm_path is None:
                if require_handoff_manifest:
                    stages["P0_preflight"] = StageResult(
                        "P0_preflight",
                        "FAIL",
                        reason="[HANDOFF_MISSING] 强制交接契约模式缺少 handoff_manifest",
                        details={"handoff_manifest_status": "FAIL", "handoff_manifest_source": "absent"},
                    )
                    params["handoff_manifest_status"] = "FAIL"
                    return _stop("P0_preflight", stages["P0_preflight"].reason)
                _hm_status = "ABSENT_COMPAT"
                _hm_details: Dict[str, object] = {"discovery": "absent"}
                notes.append(
                    "P0 handoff_manifest 缺席（ABSENT_COMPAT 兼容放行；生产接线须提供 17 字段交接 manifest）"
                )
            else:
                _hm_res = handoff_mod.validate_handoff_manifest(
                    _hm_path,
                    expected_source_path=source_path,
                    policy=policy,
                    strict_gate=strict,
                    repo_root=_REPO_ROOT,
                )
                if not _hm_res.passed:
                    stages["P0_preflight"] = StageResult(
                        "P0_preflight",
                        "FAIL",
                        reason="；".join(_hm_res.errors),
                        details={
                            "handoff_manifest_status": "FAIL",
                            "handoff_manifest_source": _hm_source,
                            "handoff_manifest": {
                                "manifest_path": _hm_res.manifest_path,
                                "error_codes": _hm_res.error_codes,
                                "errors": _hm_res.errors,
                            },
                        },
                    )
                    params["handoff_manifest_status"] = "FAIL"
                    return _stop("P0_preflight", stages["P0_preflight"].reason)
                _hm_status = _hm_res.status
                _hm_details = dict(_hm_res.details)
                _hm_details["discovery"] = _hm_source
                notes.extend(f"P0 handoff_manifest 警告: {w}" for w in _hm_res.warnings)
        params["handoff_manifest_status"] = _hm_status
        pre = preflight_mod.run_preflight(source_text, contract)
        stages["P0_preflight"] = StageResult(
            "P0_preflight", "PASS" if pre.passed else "FAIL",
            details={"ast_ok": pre.ast_ok,
                     "reject_reasons": pre.reject_reasons,
                     "findings": pre.findings,
                     "backtest_only_calls": pre.backtest_only_calls,
                     "trading_only_calls": pre.trading_only_calls,
                     "vault_entries": len(pre.vault_entries),
                     "vault_degraded": pre.vault_degraded,
                     "vault_source": pre.vault_source,
                     "handoff_manifest_status": _hm_status,
                     "handoff_manifest": _hm_details})
        if pre.vault_degraded:
            notes.append("P0 vault 回哺降级（全部候选落点不可达，不阻塞转换，§14.6）")
        elif pre.vault_source:
            notes.append(f"P0 vault 回哺来源：{pre.vault_source}")
        if not pre.passed:
            stages["P0_preflight"].reason = "；".join(pre.reject_reasons)
            return _stop("P0_preflight", stages["P0_preflight"].reason)
    except Exception as exc:  # pragma: no cover - 防御性兜底
        stages["P0_preflight"] = StageResult("P0_preflight", "FAIL",
                                             reason=f"内部异常: {exc}")
        return _stop("P0_preflight", str(exc))

    # ---------- P1 画像 ----------
    try:
        profile = profiler_mod.build_profile(source_text, contract)
        stages["P1_profile"] = StageResult(
            "P1_profile", "PASS",
            details={"frequency": profile["frequency"],
                     "lifecycle": profile["lifecycle"],
                     "universe": profile["universe"],
                     "order_apis": profile["order_apis"],
                     "g_exempt": profile["g_exempt"],
                     "warnings": profile["warnings"]})
        notes.extend(f"P1 警告: {w}" for w in profile["warnings"])
    except Exception as exc:
        stages["P1_profile"] = StageResult("P1_profile", "FAIL",
                                           reason=f"画像失败: {exc}")
        return _stop("P1_profile", str(exc))

    # ---------- P2 配置校验（schema + 档位交叉） ----------
    try:
        cfg = config_mod.load_config(raw)
        cross_errors = config_mod.cross_validate(cfg, profile)
        stages["P2_config"] = StageResult(
            "P2_config", "PASS" if not cross_errors else "FAIL",
            details={"strategy_id": cfg.strategy_id,
                     "profile": cfg.execution.profile,
                     "persistence_enabled": cfg.persistence.enabled,
                     "save_points": list(cfg.persistence.save_points),
                     "cross_errors": cross_errors})
        if cross_errors:
            stages["P2_config"].reason = "；".join(cross_errors)
            return _stop("P2_config", stages["P2_config"].reason)
    except config_mod.ConfigError as exc:
        stages["P2_config"] = StageResult("P2_config", "FAIL",
                                          details={"errors": exc.errors},
                                          reason="；".join(exc.errors))
        return _stop("P2_config", stages["P2_config"].reason)
    except Exception as exc:  # pragma: no cover
        stages["P2_config"] = StageResult("P2_config", "FAIL",
                                          reason=f"内部异常: {exc}")
        return _stop("P2_config", str(exc))

    # ---------- P3 AST 变换 ----------
    try:
        tr = transformer_mod.transform(source_text, profile, cfg, contract)
        stages["P3_transform"] = StageResult(
            "P3_transform", "PASS",
            details={"edit_count": len(tr.edits),
                     "edits": tr.edits, "warnings": tr.warnings})
        notes.extend(f"P3 警告: {w}" for w in tr.warnings)
    except transformer_mod.TransformError as exc:
        stages["P3_transform"] = StageResult("P3_transform", "FAIL",
                                             reason=str(exc))
        return _stop("P3_transform", str(exc))
    except Exception as exc:
        stages["P3_transform"] = StageResult(
            "P3_transform", "FAIL",
            reason=f"内部异常: {exc}\n{traceback.format_exc(limit=3)}")
        return _stop("P3_transform", str(exc))

    # ---------- P4 等价验证 ----------
    try:
        ev = equiv_mod.compare_sources(source_text, tr.product_text,
                                       g_exempt=profile.get("g_exempt") or ())
        stages["P4_equiv"] = StageResult(
            "P4_equiv", "PASS" if ev.passed else "FAIL",
            details=ev.to_dict())
        if not ev.passed:
            stages["P4_equiv"].reason = (
                f"白名单外 diff {len(ev.diffs)} 处 + 标记块异常 {len(ev.anomalies)} 处")
            return _stop("P4_equiv", stages["P4_equiv"].reason)
    except Exception as exc:
        stages["P4_equiv"] = StageResult(
            "P4_equiv", "FAIL", reason=f"内部异常: {exc}\n{traceback.format_exc(limit=3)}")
        return _stop("P4_equiv", str(exc))

    # ---------- P5 平台门禁 ----------
    try:
        gr = gates_mod.run_gates(tr.product_text, contract, cfg)
        stages["P5_gates"] = StageResult(
            "P5_gates", "PASS" if gr.passed else "FAIL",
            details=gr.to_dict())
        notes.extend(f"P5 版本注记: {v}" for v in gr.version_notes)
        notes.extend(f"P5 未知 API（需人工确认）: {u}" for u in gr.unknown_apis)
        if not gr.passed:
            failed = [f"{c.name}: {c.findings}" for c in gr.checks if c.status == "FAIL"]
            stages["P5_gates"].reason = "；".join(failed)
            return _stop("P5_gates", stages["P5_gates"].reason)
    except Exception as exc:
        stages["P5_gates"] = StageResult(
            "P5_gates", "FAIL", reason=f"内部异常: {exc}\n{traceback.format_exc(limit=3)}")
        return _stop("P5_gates", str(exc))

    # ---------- P6 交付 ----------
    try:
        if verified:
            publishing = False
            try:
                with verified.delivery_lock():
                    verified.recheck()
                    check = managed.job_check.get()
                    if check is not None:
                        check()
                    publishing = True
                    dv = deliver_mod.deliver(tr.product_text, tr.edits, ev, gr, cfg, profile)
            except Exception:
                if publishing:
                    params.update(deployment="unconfirmed", manual_check="required")
                return rejected()
        else:
            dv = deliver_mod.deliver(tr.product_text, tr.edits, ev, gr, cfg, profile)
        stages["P6_deliver"] = StageResult(
            "P6_deliver", "PASS",
            details={"out_dir": dv.out_dir,
                     "artifacts": dv.artifacts,
                     "sensitive_hits": dv.sensitive_hits})
        for h in dv.sensitive_hits:
            notes.append(f"P6 敏感词命中（{h}）——相关材料路由 trading 侧处置")
        return DeployReport(stages, "PASS", dv.artifacts, notes, params)
    except Exception as exc:
        stages["P6_deliver"] = StageResult(
            "P6_deliver", "FAIL", reason=f"交付失败: {exc}\n{traceback.format_exc(limit=3)}")
        return _stop("P6_deliver", str(exc))
