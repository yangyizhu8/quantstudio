"""受控 CLI：``recovery_pending`` 人工核实（R2=C）。

用法::

    python -m quantstudio.web.jobs.verify --list
    python -m quantstudio.web.jobs.verify --job <id> --action status
    python -m quantstudio.web.jobs.verify --job <id> --action confirm-dead \\
        --confirm --reason "..."

安全边界（硬约束）：
- **不杀进程、不发信号**；不删除任何 jobs/log/manifest/report/error/verify 文件；
- 不读取、不打印 token/secret/配置凭据（只解析 data_config 的 ``path``/``quarantine.path``
  字段用于根校验与生产识别，不输出任何凭据）；
- 根校验 fail-closed（R-C6）：data_config 的父目录与 ``resolve_data_root()`` 必须
  **规范化后完全一致**且存在；``--jobs-root`` 必须落在该数据根之内；任一不满足 ⇒ 退出码 5。
  该检查**不再要求**数据根位于系统临时目录（非临时 fixture 根同样放行）；
- 生产确认闸门（R-C8）：``confirm-dead``/``confirm-alive`` 在**生产数据根**上实际写盘前，
  必须同时具备 ``--confirm``、``--reason`` 与 ``--ack-production-recovery``；
  缺 ``--ack-production-recovery`` ⇒ 退出码 5，且不写 verify 文件、不改任何状态。
  只读 ``--list``、``status`` 与 ``--dry-run`` 不要求该参数。
  生产根识别以规范化后的 canonical ``PRODUCTION_DATA_CONFIG`` 主库/隔离区为事实源，
  允许副本配置识别同一组路径；**无法判定时按生产根处理**（fail-closed）。
  R-C9 加强：canonical 可解析且主库/隔离区均一致 ⇒ 生产根；canonical 缺失/不可解析或
  候选配置不可解析 ⇒ 生产根；与 canonical 不一致但**位于系统临时目录**才可作为 fixture 根；
  与 canonical 不一致且**不在临时目录** ⇒ 按生产根处理（非临时根不得因"非 canonical"绕过 ack）。
  只读动作（``--list``/``status``/``--dry-run``）对任何根类型均不要求 ack。
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
import tempfile
import time
from pathlib import Path

from ..core.config import (PRODUCTION_DATA_CONFIG, load_production_paths,
                           repo_root, resolve_data_root)
from ..core.jobs import TERMINAL_STATES, JobManager, verify_three

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_NOT_APPLICABLE = 3
EXIT_INCONCLUSIVE = 4
EXIT_REFUSED = 5
EXIT_IO = 6

ACTIONS = ("status", "confirm-dead", "confirm-alive")
MIN_REASON = 8


class Refused(RuntimeError):
    """路径/安全检查不通过（退出码 5）。"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="quantstudio.web.jobs.verify",
                                description="recovery_pending 受控人工核实")
    p.add_argument("--job")
    p.add_argument("--action", choices=ACTIONS)
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--reason", default="")
    p.add_argument("--json", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--list", action="store_true")
    p.add_argument("--jobs-root", default=None)
    p.add_argument("--data-config", default=None)
    p.add_argument("--ack-production-recovery", action="store_true")
    return p


def _config_path(args) -> Path:
    return Path(args.data_config).expanduser() if args.data_config else PRODUCTION_DATA_CONFIG


# ----------------------------------------------------------------- 根校验
def resolve_roots(args) -> Path:
    """双路径 fail-closed：data_config 父目录 == resolve_data_root()，且均存在。"""
    cfg_path = _config_path(args)
    try:
        if not cfg_path.is_file():
            raise Refused(f"data_config 缺失：{cfg_path}")
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        path_field = raw.get("path")
        if not path_field:
            raise Refused("data_config 缺少 path 字段")
        cfg_root = Path(path_field).expanduser().resolve().parent
    except Refused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Refused(f"data_config 无法解析：{type(exc).__name__}") from exc

    try:
        settings_root = Path(resolve_data_root()).resolve()
    except Exception as exc:  # noqa: BLE001
        raise Refused(f"Settings.data_root 无法解析：{type(exc).__name__}") from exc

    if cfg_root != settings_root:
        raise Refused("data_config 父目录与 Settings.data_root 不一致")
    if not cfg_root.is_dir():
        raise Refused(f"数据根不存在或不是目录：{cfg_root}")

    jobs_root = (Path(args.jobs_root).expanduser().resolve()
                 if args.jobs_root else settings_root / "web_agent_audit")
    if jobs_root != settings_root and settings_root not in jobs_root.parents:
        raise Refused("--jobs-root 不在数据根之内")
    if not jobs_root.is_dir():
        raise Refused(f"jobs 目录不存在：{jobs_root}")
    return jobs_root


# ------------------------------------------------------- 生产根识别（R-C8）
def _resolve_cfg_path(raw) -> Path:
    """与 ``config._resolve_config_path`` 同语义：相对路径以仓库根为基准。"""
    p = Path(str(raw)).expanduser()
    return p.resolve() if p.is_absolute() else (repo_root() / p).resolve()


def _under(path: Path, base: Path) -> bool:
    """``path`` 等于 ``base`` 或位于 ``base`` 之下（均已规范化）。"""
    return path == base or base in path.parents


def production_root_check(args) -> tuple[bool, str]:
    """判定目标是否指向生产数据根；返回 ``(is_production, detail)``。

    事实源：规范化后的 canonical ``PRODUCTION_DATA_CONFIG`` 主库 + 隔离区路径。
    R-C9 判定顺序（fail-closed）::

        1. canonical 缺失/不可解析、候选配置不可解析 ⇒ 生产根
        2. 主库/隔离区均与 canonical 一致（含副本配置）⇒ 生产根
        3. 仅单侧与 canonical 一致 ⇒ 生产根（部分匹配不放行）
        4. 主库与隔离区均位于系统临时目录且不匹配 canonical ⇒ fixture 根
        5. 其余（非临时根且与 canonical 不一致）⇒ 生产根

    只比对路径，不读取/输出任何凭据。
    """
    try:
        prod_main, prod_quar = load_production_paths(PRODUCTION_DATA_CONFIG)
        prod_main = Path(prod_main).resolve()
        prod_quar = Path(prod_quar).resolve()
    except Exception as exc:  # noqa: BLE001
        return True, f"canonical 生产配置缺失或无法解析（{type(exc).__name__}），按生产根处理"

    try:
        raw = json.loads(_config_path(args).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return True, f"候选配置无法解析（{type(exc).__name__}），按生产根处理"
    if not isinstance(raw, dict):
        return True, "候选配置不是对象，按生产根处理"
    path_field = raw.get("path")
    if not path_field:
        return True, "候选配置缺少 path，无法判定，按生产根处理"
    try:
        cand_main = _resolve_cfg_path(path_field)
        quar_field = (raw.get("quarantine") or {}).get("path")
        cand_quar = _resolve_cfg_path(quar_field) if quar_field else None
    except Exception as exc:  # noqa: BLE001
        return True, f"候选配置路径无法解析（{type(exc).__name__}），按生产根处理"

    if cand_main == prod_main and cand_quar == prod_quar:
        return True, "主库/隔离区与 canonical 生产路径一致"
    if cand_main == prod_main or (cand_quar is not None and cand_quar == prod_quar):
        return True, "部分路径与 canonical 生产路径一致"

    temp_base = Path(tempfile.gettempdir()).resolve()
    candidate_paths = [cand_main] + ([cand_quar] if cand_quar is not None else [])
    if all(_under(p, temp_base) for p in candidate_paths):
        return False, "临时 fixture 根（不匹配 canonical 生产路径）"
    return True, "非临时根且与 canonical 生产路径不一致，按生产根处理"


def _production_gate(args) -> str | None:
    """写盘前的生产确认闸门；返回拒绝原因，``None`` 表示放行。"""
    is_prod, detail = production_root_check(args)
    if is_prod and not args.ack_production_recovery:
        return f"目标为生产数据根（{detail}）：写操作必须同时提供 --ack-production-recovery"
    return None


# ----------------------------------------------------------------- 读取
def _manifest_path(jobs_root: Path, job_id: str) -> Path | None:
    new = jobs_root / f"{job_id}.manifest.json"
    if new.is_file():
        return new
    legacy = jobs_root / job_id / "manifest.json"
    if legacy.is_file():
        return legacy
    return None


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def _report(jobs_root: Path, job_id: str) -> dict | None:
    for path in (jobs_root / f"{job_id}.json", jobs_root / job_id / "report.json"):
        data = _read_json(path)
        if data is not None and data.get("job_id") == job_id:
            return data
    return None


def _pending_jobs(jobs_root: Path) -> list[dict]:
    out = []
    for path in sorted(jobs_root.glob("*.manifest.json")):
        data = _read_json(path)
        if data and data.get("state") == "recovery_pending":
            out.append({"job_id": data.get("job_id") or path.name.split(".")[0],
                        "pid": data.get("pid"),
                        "state": data.get("state")})
    return out


# ----------------------------------------------------------------- 输出
def _emit(args, payload: dict) -> None:
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for key, value in payload.items():
            print(f"{key}: {value}")


def _result(args, *, job_id, state, verdict=None, action=None, decision=None,
            evidence=None, code=EXIT_OK, detail=None) -> int:
    payload = {
        "job_id": job_id,
        "state": state,
        "verify": verdict,
        "action": action,
        "decision": decision,
        "evidence_path": evidence,
        "exit_code": code,
    }
    if detail:
        payload["detail"] = detail
    _emit(args, payload)
    return code


# ----------------------------------------------------------------- 主流程
def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    try:
        jobs_root = resolve_roots(args)
    except Refused as exc:
        print(f"[refused] {exc}", file=sys.stderr)
        return EXIT_REFUSED

    if args.list:
        items = _pending_jobs(jobs_root)
        if args.json:
            print(json.dumps({"pending": items, "count": len(items)}, ensure_ascii=False))
        else:
            print(f"recovery_pending: {len(items)}")
            for item in items:
                print(f"  {item['job_id']}  pid={item['pid']}")
        return EXIT_OK

    if not args.job or not args.action:
        print("用法：--job <id> --action status|confirm-dead|confirm-alive（或 --list）",
              file=sys.stderr)
        return EXIT_USAGE

    manifest_path = _manifest_path(jobs_root, args.job)
    if manifest_path is None:
        return _result(args, job_id=args.job, state="missing",
                       decision="not_found", code=EXIT_NOT_APPLICABLE)
    manifest = _read_json(manifest_path) or {}
    state = manifest.get("state", "unknown")

    if state != "recovery_pending":
        return _result(args, job_id=args.job, state=state,
                       decision="not_applicable", code=EXIT_NOT_APPLICABLE)
    if state in TERMINAL_STATES:  # 防御性（上面已排除）
        return _result(args, job_id=args.job, state=state,
                       decision="terminal", code=EXIT_NOT_APPLICABLE)

    verdict = verify_three(manifest)
    report = _report(jobs_root, args.job)

    if args.action == "status":
        decision = "report_present" if report else "no_report"
        return _result(args, job_id=args.job, state=state, verdict=verdict,
                       action="status", decision=decision, code=EXIT_OK)

    # ---- 变更类动作 ----
    if not args.confirm:
        print("状态变更必须显式 --confirm", file=sys.stderr)
        return EXIT_USAGE
    if len((args.reason or "").strip()) < MIN_REASON:
        print(f"--reason 至少 {MIN_REASON} 个字符（写入审计证据）", file=sys.stderr)
        return EXIT_USAGE

    if args.action == "confirm-alive":
        if verdict["verdict"] != "ok":
            return _result(args, job_id=args.job, state=state, verdict=verdict,
                           action="confirm-alive", decision="inconclusive",
                           code=EXIT_INCONCLUSIVE)
        payload = _evidence(args, args.job, state, verdict, report, "confirm-alive")
        if args.dry_run:
            _emit(args, payload)
            return EXIT_OK
        refusal = _production_gate(args)
        if refusal:
            print(f"[refused] {refusal}", file=sys.stderr)
            return EXIT_REFUSED
        JobManager.atomic_write_json(jobs_root / f"{args.job}.verify.json", payload)
        return _result(args, job_id=args.job, state=state, verdict=verdict,
                       action="confirm-alive", decision="request_written",
                       evidence=str(jobs_root / f"{args.job}.verify.json"))

    # confirm-dead
    if verdict["verdict"] == "ok":
        return _result(args, job_id=args.job, state=state, verdict=verdict,
                       action="confirm-dead", decision="refused_process_alive",
                       code=EXIT_INCONCLUSIVE)
    if report is not None:
        # 合法报告优先：不写 err 请求，交由服务端按既有逻辑落 done
        return _result(args, job_id=args.job, state=state, verdict=verdict,
                       action="confirm-dead", decision="report_present",
                       detail="报告存在且 job_id 一致，等待服务端落 done")

    payload = _evidence(args, args.job, state, verdict, report, "confirm-dead")
    if args.dry_run:
        _emit(args, payload)
        return EXIT_OK
    refusal = _production_gate(args)
    if refusal:
        print(f"[refused] {refusal}", file=sys.stderr)
        return EXIT_REFUSED
    JobManager.atomic_write_json(jobs_root / f"{args.job}.verify.json", payload)
    return _result(args, job_id=args.job, state=state, verdict=verdict,
                   action="confirm-dead", decision="request_written",
                   evidence=str(jobs_root / f"{args.job}.verify.json"))


def _evidence(args, job_id, state, verdict, report, action) -> dict:
    return {
        "job_id": job_id,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "operator": getpass.getuser(),
        "action": action,
        "verify": {"verdict": verdict.get("verdict"),
                   "detail": verdict.get("detail")},
        "report_present": report is not None,
        "reason": args.reason.strip(),
        "cli": "quantstudio.web.jobs.verify",
        "decision": "request_written",
    }


if __name__ == "__main__":
    raise SystemExit(main())
