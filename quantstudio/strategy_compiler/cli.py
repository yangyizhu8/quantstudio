"""G4 Strategy Compiler CLI: end-to-end Spec → IR → dual Renderer → strategy package.

Provides the `qs-compile` / `python -m quantstudio.strategy_compiler.cli` entry point.
The `package` subcommand wires the G3 package builder into a CLI flow that:
- reads + validates a strategy_spec;
- builds the dual-rendered strategy package (QuantStudio + Strict-PTrade);
- retains G3 manifest/digest verification;
- propagates Golden Protection and invalid-spec failures honestly (non-zero exit);
- optionally links G2 frozen closure (data_digest_status recorded honestly, never faked).

M2a additive: `package --target qmt` renders a single QMT product via the
orchestrator (gbk fail-closed; exit 5 on StrategyPipelineError).

M4 additive (qs-deploy): `deploy <deploy.yaml>` converts a PTrade backtest
strategy to a sim/live deployment artifact via the ptrade_deploy kernel
(P0-P6 pipeline; thin shell only — see docs/ptrade-deploy-pipeline-design.md).

Boundaries (G4 release): no real market data / live QMT / resident daemon; no faked
data digest; real Fidelity/Reference stays deferred.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from .contracts import validate_strategy_spec
from .package.builder import build_strategy_package
from .package.manifest import G2ReferenceError
from .render import GoldenProtectionError


def _load_spec(spec_path: Path) -> dict:
    """Load + JSON-parse a strategy_spec; raise ValueError on bad JSON."""
    try:
        return json.loads(spec_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON in {spec_path}: {e}") from e


def _g2_reference_from_dir(g2_frozen_dir: Optional[Path]) -> Optional[dict]:
    """Build a g2_reference dict from a frozen-closure dir (4 artifacts), or None."""
    if g2_frozen_dir is None:
        return None
    return {
        "reference_signals_path": str(g2_frozen_dir / "reference_signals.json"),
        "reference_orders_path": str(g2_frozen_dir / "reference_orders.json"),
        "reference_nav_path": str(g2_frozen_dir / "reference_nav.json"),
        "source_digest_path": str(g2_frozen_dir / "source_digest.json"),
    }


def cmd_package(args: argparse.Namespace) -> int:
    """`package <spec> --out <dir> [--g2-frozen-dir <dir>] [--package-version <v>] [--target dual|qmt]`."""
    spec_path = Path(args.spec)
    if not spec_path.exists():
        print(f"ERROR: spec file not found: {spec_path}", file=sys.stderr)
        return 2
    try:
        spec = _load_spec(spec_path)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    # Schema-validate the spec (fail closed on invalid). validate_strategy_spec
    # raises ContractValidationError on invalid; we catch + surface honestly.
    from .contracts import ContractValidationError
    try:
        validate_strategy_spec(spec)
    except ContractValidationError as e:
        print(f"ERROR: spec failed schema validation: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # other contract errors (missing keys, etc.)
        print(f"ERROR: spec validation error: {e}", file=sys.stderr)
        return 2

    # M2a qmt 单目标：直通 orchestrator（dual 走 build_strategy_package，既有
    # 行为零改变）。QMT 产物不是本地引擎可跑件（QMT innerApi 生命周期），smoke
    # 恒不适用（M5 用户域 QMT 客户端验收承接）。
    if args.target == "qmt":
        if args.g2_frozen_dir:
            print("NOTE: --g2-frozen-dir applies to dual packages only; ignored for --target qmt",
                  file=sys.stderr)
        from .orchestrator import StrategyPipelineError, orchestrate
        try:
            run_card = orchestrate(
                spec, out_dir=Path(args.out), target="qmt", run_smoke=False,
            )
        except GoldenProtectionError as e:
            print(f"ERROR: golden protection — {e}", file=sys.stderr)
            return 3
        except StrategyPipelineError as e:
            # gbk fail-closed（M2a）：产物含 gbk 不可编码字符 → 不落盘、稳定退出码 5。
            print(f"ERROR: QMT pipeline failure — {e}", file=sys.stderr)
            return 5
        out_dir = Path(args.out)
        print(f"qmt package built: {out_dir}")
        print(f"  strategy_id={run_card['strategy_id']}")
        print(f"  run_card: {out_dir / 'run_card.json'}")
        print(f"  stage={run_card['stage']} status={run_card['status']}")
        print(f"  validation={run_card['validation']}")
        return 0 if run_card["status"] in ("PASS", "PARTIAL") else 1

    g2_ref = _g2_reference_from_dir(Path(args.g2_frozen_dir) if args.g2_frozen_dir else None)

    try:
        pkg_dir = build_strategy_package(
            spec, out_dir=args.out,
            package_version=args.package_version,
            g2_reference=g2_ref,
        )
    except GoldenProtectionError as e:
        # Honest propagation: golden-protected IDs are not packageable.
        print(f"ERROR: golden protection — {e}", file=sys.stderr)
        return 3
    except G2ReferenceError as e:
        # G2 reference linkage incomplete (missing frozen artifact) — fail closed
        # with a stable user-level message + deterministic exit code (no traceback).
        print(f"ERROR: G2 reference closure incomplete — {e}", file=sys.stderr)
        return 4

    print(f"package built: {pkg_dir}")
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    print(f"  strategy_id={manifest['strategy_id']} version={manifest['package_version']}")
    print(f"  platforms={manifest['target_platforms']}")
    if manifest.get("g2_reference_closure"):
        g2 = manifest["g2_reference_closure"]
        print(f"  g2_reference_closure: data_digest_status={g2['data_digest_status']}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    """`import <strategy.py> [--out <dir>] [--start <date>] [--end <date>] [--no-smoke] [--target dual|qmt]`."""
    source_path = Path(args.strategy)
    if not source_path.exists():
        print(f"ERROR: strategy file not found: {source_path}", file=sys.stderr)
        return 2
    if source_path.suffix != ".py":
        print(f"ERROR: strategy file must be .py: {source_path}", file=sys.stderr)
        return 2
    # [SDD-SYNC: v2.1 SPEC-W4-BASE-001] M4: qmt import PARTIAL→0 / 异常映射 2/5。
    from .contracts import ContractValidationError
    from .orchestrator import StrategyPipelineError, orchestrate_source
    try:
        run_card = orchestrate_source(
            source_path,
            start=args.start, end=args.end,
            out_dir=Path(args.out) if args.out else None,
            run_smoke=not args.no_smoke,
            strict=True,
            etf_pool_start_date=args.etf_pool_start_date,
            db_path=Path(args.db_path) if args.db_path else None,
            exclude_bse=getattr(args, 'exclude_bse', False),  # P-D13 C1b
            engine_profile=getattr(args, 'engine_profile', None),
            target=getattr(args, 'target', 'dual'),  # M2b 块3：--target dual|qmt 透传
            deploy_qmt=getattr(args, 'deploy_qmt', False),  # M5.2 件4 层2：--deploy-qmt 末端钩子
        )
    except GoldenProtectionError as e:
        print(f"ERROR: golden protection — {e}", file=sys.stderr)
        return 3
    except StrategyPipelineError as e:
        print(f"ERROR: QMT pipeline failure — {e}", file=sys.stderr)
        return 5
    except ContractValidationError as e:
        print(f"ERROR: spec/source contract validation failed: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    base_out = Path(args.out) if args.out else Path("output/ptrade_export")
    out_dir = base_out / run_card["strategy_id"]
    print(f"run_card written: {out_dir / 'run_card.json'}")
    print(f"  stage={run_card['stage']} status={run_card['status']}")
    print(f"  validation={run_card['validation']}")
    if run_card.get("smoke_backtest"):
        print(f"  smoke={run_card['smoke_backtest']['status']}")
    if getattr(args, "target", "dual") == "qmt":
        return 0 if run_card["status"] in ("PASS", "PARTIAL") else 1
    return 0 if run_card["status"] == "PASS" else 1


def _ack_answer(prompt):
    try:
        return input(prompt) == "YES"
    except (EOFError, KeyboardInterrupt):
        return False


def cmd_deploy(args: argparse.Namespace) -> int:
    """`deploy <deploy.yaml>` — PTrade 回测策略 → 模拟盘/实盘部署转换（qs-deploy M4 薄壳）。

    薄壳职责仅参数收集与结果展示；转换全部在 quantstudio.ptrade_deploy 内核
    （run_deploy 绝不抛异常，失败结构化返回——exit 1；本层仅对用户输入错 exit 2）。
    """
    import json
    from quantstudio.ptrade_deploy import managed_consumer as managed
    task = getattr(args, "managed_task", None)
    ack = getattr(args, "ack_degraded", False)
    confirm = getattr(args, "confirm_managed", False)
    if task is None and (ack or confirm) or task is not None and args.config != "@registered":
        return 2
    if task is not None:
        v = managed.inspect_task(task, "cli")
        if isinstance(v, dict):
            print(json.dumps(v, ensure_ascii=False), file=sys.stderr, flush=True)
            if v["code"] == managed.BLOCKED and ack and sys.stdin.isatty():
                if _ack_answer("仅知悉本次差异，禁止部署。输入 YES 确认："):
                    event = v["detail"]["event_id"]
                    while True:
                        v = managed.inspect_task(task, "cli", event)
                        print(json.dumps(v, ensure_ascii=False), file=sys.stderr, flush=True)
                        if v["detail"].get("ack_state") != "recorded":
                            break
                        if not _ack_answer("已知悉。回车结束，输入 YES 复核原记录："):
                            break
            return v["exit_code"]
        if not confirm:
            print("请显式确认覆盖、归档且不自动回滚", file=sys.stderr)
            return 2
        config_path = v.config
    else:
        config_path = Path(args.config)
    if not config_path.exists():
        print(f"ERROR: deploy.yaml not found: {config_path}", file=sys.stderr)
        return 2
    if config_path.suffix not in (".yaml", ".yml"):
        print(f"ERROR: deploy config must be .yaml: {config_path}", file=sys.stderr)
        return 2

    from quantstudio.ptrade_deploy import run_deploy
    from quantstudio.ptrade_deploy.runner import default_policy
    options = managed.deploy_options(v) if task is not None else {"policy": default_policy()}
    d = run_deploy(str(config_path), **options).to_dict()
    if d.get("params", {}).get("code") in (managed.INVALID, managed.BLOCKED):
        print(json.dumps(d["params"], ensure_ascii=False), file=sys.stderr)
        return d["params"]["exit_code"]

    for stage, payload in d["stages"].items():
        status = payload.get("status") if isinstance(payload, dict) else payload
        reason = payload.get("reason") if isinstance(payload, dict) else None
        line = f"  {stage}: {status}"
        if reason:
            line += f" — {reason}"
        print(line)
    for note in d.get("notes") or []:
        print(f"  note: {note}")
    if d["status"] == "PASS":
        for key, p in (d.get("artifacts") or {}).items():
            print(f"  artifact[{key}]: {p}")
        return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qs-compile",
        description="Strategy Compiler CLI: Spec → IR → dual Renderer → strategy package",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pkg = sub.add_parser("package", help="Build a dual-rendered strategy package from a spec")
    p_pkg.add_argument("spec", help="Path to strategy_spec.json")
    p_pkg.add_argument("--out", required=True, help="Output directory for the package")
    p_pkg.add_argument("--g2-frozen-dir", default=None,
                       help="Directory with G2 frozen reference artifacts (4 files)")
    p_pkg.add_argument("--package-version", default="0.3.2-mvp", help="Package semver (default 0.3.2-mvp)")
    p_pkg.add_argument("--target", choices=("dual", "qmt"), default="dual",
                       help="dual (default): QuantStudio+PTrade 双平台包；qmt: M2a 单目标 QMT 产物"
                            "（qmt/<id>_qmt.py，gbk；经 orchestrator，不跑本地 smoke）")  # M2a
    p_pkg.set_defaults(func=cmd_package)

    p_imp = sub.add_parser(
        "import",
        help="Convert a local strategy .py to PTrade or QMT (source entry; --target dual|qmt)")
    p_imp.add_argument("strategy", help="Path to local strategy .py (quantstudio/backtest/strategies/*.py)")
    p_imp.add_argument("--out", default=None, help="Output directory (default: output/ptrade_export/<strategy_id>)")
    p_imp.add_argument("--start", default=None, help="Round-trip smoke backtest start (YYYY-MM-DD)")
    p_imp.add_argument("--end", default=None, help="Round-trip smoke backtest end (YYYY-MM-DD)")
    p_imp.add_argument("--no-smoke", action="store_true", help="Skip the round-trip smoke backtest step")
    p_imp.add_argument("--etf-pool-start-date", default=None,
                       help="ETF 静态池固化起始日 YYYY-MM-DD（策略含 get_etf_list_local 时必填，见 07 规格）")
    p_imp.add_argument("--db-path", default=None,
                       help="查 etf_basic 的库路径（默认 data/quantstudio.db；T5 staging 副本场景传副本路径）")
    p_imp.add_argument("--exclude-bse", action="store_true", default=False,
                       help="北交所过滤（对齐平台 get_Ashares 不含 920xxx 口径；P-D13 C1b）")  # P-D13
    p_imp.add_argument("--engine-profile", default=None,
                       help="回测引擎周期（daily-bar-v1/minute-bar-v1/daily-open-close-proxy-v1；"
                            "get_index_day_bar 重写门禁判定输入，缺失→BLOCK 禁默认）")  # 2026-09-09
    p_imp.add_argument("--target", choices=("dual", "qmt"), default="dual",
                       help="dual (default): PTrade 转换面（既有行为）；qmt: M2b 块3 QMT 产物"
                            "（qmt/<id>_qmt.py，gbk fail-closed 写盘；QMT 白名单面校验；"
                            "不跑本地冒烟）")  # M2b 块3
    p_imp.add_argument("--deploy-qmt", action="store_true", default=False,
                       help="M5.2 件4 层2：--target qmt 产物落盘后自动部署到 config 部署目录"
                            "（config/qmt_deploy.json；目录未设置时告警跳过，不 BLOCK）")
    p_imp.set_defaults(func=cmd_import)

    p_dep = sub.add_parser(
        "deploy",
        help="PTrade 回测策略 → 模拟盘/实盘部署转换（qs-deploy；deploy.yaml 驱动 P0-P6 内核）")
    p_dep.add_argument("config", help="Path to deploy.yaml (qs-deploy 部署配置)")
    p_dep.add_argument("--managed-task")
    group = p_dep.add_mutually_exclusive_group()
    group.add_argument("--confirm-managed", action="store_true")
    group.add_argument("--ack-degraded", action="store_true")
    p_dep.set_defaults(func=cmd_deploy)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # ensure --out is a Path（None → 由 cmd_import 使用默认 output/ptrade_export/<strategy_id>）
    if hasattr(args, "out") and args.out is not None:
        args.out = Path(args.out)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
