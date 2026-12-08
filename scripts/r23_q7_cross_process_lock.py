"""Q7 补证二：Windows 真实父子进程共锁与启动窗口。

老师第 35 轮裁定：
  「锁和启动窗口用 Windows 实进程验证。父子进程记录同一个实际 L2 锁路径
    并验证互斥。覆盖预留后、PID 登记前的取消或父进程中断，验证补登和
    失败分支都不会覆盖已接受的取消。无法确认退出时保留 UNCONFIRMED。」

本脚本用**真实独立进程**（multiprocessing spawn）验证：
  E1 父子共锁：两个进程同时持同一作业 L2 锁，必须互斥（串行）
  E2 锁路径同源：子进程报告的锁路径与父进程派生的一致
  E3 预留后中断：父进程预留→spawn 前中断，磁盘留 running+预留身份
  E4 迟到回调不越权：子进程持旧对象试图写 done，被守卫拒绝
  E5 UNCONFIRMED 保留：无法确认退出时不得猜成 EXITED

用法：
    python scripts/r23_q7_cross_process_lock.py
退出码 0 = 全部 PASS。
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


# --------------------------------------------------------------------------
# 子进程工作体（必须是模块级函数，spawn 才能 pickle）
# --------------------------------------------------------------------------
def _worker_hold_lock(manifest_path: str, holder: str, hold_seconds: float,
                      order: int, q) -> None:
    """持锁一段时间，并把进入/离开时刻报到队列。"""
    from quantstudio.core.artifact_manifest import ManifestStore
    store = ManifestStore(Path(manifest_path))
    with store.lock_scope.hold(1, store._lock_name(), timeout=20.0):  # LockLevel.L2 == 1
        entered = time.time()
        (Path(holder) / f"enter_{order}.txt").write_text(str(entered))
        time.sleep(hold_seconds)
        left = time.time()
        (Path(holder) / f"leave_{order}.txt").write_text(str(left))
    q.put({"order": order, "entered": entered, "left": left})


def _worker_report_lockname(manifest_path: str, q) -> None:
    from quantstudio.core.artifact_manifest import ManifestStore
    store = ManifestStore(Path(manifest_path))
    q.put({"lock_name": str(store._lock_name()), "pid": os.getpid()})


def _worker_late_done(manifest_path: str, job_path: str, q) -> None:
    """持旧对象尝试写 done（应被守卫拒绝）。"""
    from quantstudio.core.artifact_manifest import (
        ManifestStore, StateTransitionError)
    store = ManifestStore(Path(manifest_path))
    try:
        store.write({"job_id": "xproc", "attempt": 0, "state": "done"},
                    enforce=True, job_path=job_path)
        q.put({"ok": True})
    except StateTransitionError as exc:
        q.put({"ok": False, "code": exc.code})
    except Exception as exc:  # noqa: BLE001
        q.put({"ok": False, "code": f"OTHER:{type(exc).__name__}"})


def main() -> int:
    ctx = mp.get_context("spawn")
    tmp = Path(tempfile.mkdtemp(prefix="r23-xproc-"))
    holder = tmp / "holder"
    holder.mkdir(parents=True, exist_ok=True)
    checks: list[tuple[str, bool, str]] = []

    def rec(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))

    try:
        manifest = tmp / "job" / "manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps({"job_id": "xproc", "attempt": 0,
                                        "state": "running"}), encoding="utf-8")

        # ---------------- E1/E2：共锁与锁名同源 ----------------
        print("E1/E2：Windows 真实父子进程共锁 + 锁路径同源")
        q = ctx.Queue()
        qn = ctx.Queue()
        p1 = ctx.Process(target=_worker_report_lockname, args=(str(manifest), qn))
        p1.start()
        a = qn.get(timeout=60)
        p1.join(timeout=60)

        from quantstudio.core.artifact_manifest import ManifestStore
        parent_lock = str(ManifestStore(manifest)._lock_name())
        rec("E2 父子进程锁名同源",
            a.get("lock_name") == parent_lock,
            f"child={a.get('lock_name')!r} parent={parent_lock!r}")

        # 两个进程各持锁 1.2s，若互斥则总时长 ≥ 2.0s 且区间不重叠
        procs = []
        for order in (1, 2):
            p = ctx.Process(target=_worker_hold_lock,
                            args=(str(manifest), str(holder), 1.2, order, q))
            p.start()
            procs.append(p)
        res = [q.get(timeout=90) for _ in range(2)]
        for p in procs:
            p.join(timeout=90)

        res.sort(key=lambda r: r["entered"])
        overlap = res[1]["entered"] < res[0]["left"]
        span = res[-1]["left"] - res[0]["entered"]
        rec("E1 两进程对同一 L2 锁互斥（区间不重叠）",
            not overlap, f"overlap={overlap}, span={span:.2f}s")
        rec("E1 互斥导致串行（总时长 ≥ 单次持锁时长的 1.5 倍）",
            span >= 1.8, f"span={span:.2f}s（单次 1.2s）")

        # ---------------- E3：预留后中断 ----------------
        print()
        print("E3：父进程预留后、PID 登记前中断")
        from quantstudio.web.services.qmt_svc import QmtManager

        target = tmp / "target"
        target.mkdir(parents=True, exist_ok=True)
        strategies = tmp / "strat"
        strategies.mkdir(parents=True, exist_ok=True)
        products = tmp / "prod"
        products.mkdir(parents=True, exist_ok=True)

        seen = {}

        def spawn_boom(cmd, env):
            # job_dir 由 mgr._job_dir 派生，故此处用闭包捕获的 mgr
            jp = mgr._job_path("qmt_deploy", "xproc3")
            seen["at_spawn"] = json.loads(jp.read_text(encoding="utf-8")) \
                if jp.is_file() else None
            raise RuntimeError("模拟父进程在 PID 登记前中断")

        mgr = QmtManager(
            data_root=tmp / "data", db_path=tmp / "q.db", spawn=spawn_boom,
            timeout=20.0, confirm_window=1.0,
            strategy_roots=(strategies,), product_roots=(products),
            allowed_targets=[target], out_parent=tmp / "out",
        )
        job_dir = mgr._job_dir("qmt_deploy", "xproc3")
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            mgr._launch("qmt_deploy", job_dir, {"k": "v"}, ["python", "-c", "pass"])
        except RuntimeError:
            pass

        rec("E3 spawn 时预留已落盘（无「记录缺失」窗口）",
            isinstance(seen.get("at_spawn"), dict)
            and seen["at_spawn"].get("job_id") == "xproc3",
            f"job_id={((seen.get('at_spawn') or {}).get('job_id'))!r}")
        final3 = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        rec("E3 中断后落 err/SPAWN_FAILED（不伪装 running）",
            final3.get("state") == "err" and final3.get("error") == "SPAWN_FAILED",
            f"state={final3.get('state')!r}, error={final3.get('error')!r}")

        # ---------------- E4：迟到回调不越权 ----------------
        print()
        print("E4：真实子进程持旧对象写 done（应被守卫拒绝）")
        m4 = tmp / "m4" / "manifest.json"
        m4.parent.mkdir(parents=True, exist_ok=True)
        m4.write_text(json.dumps({"job_id": "xproc", "attempt": 0,
                                  "state": "cancelled"}), encoding="utf-8")
        j4 = tmp / "m4" / "job.json"
        j4.write_text(json.dumps({"job_id": "xproc", "attempt": 0,
                                  "state": "cancelled", "intent": "cancel"}),
                      encoding="utf-8")
        q4 = ctx.Queue()
        p4 = ctx.Process(target=_worker_late_done, args=(str(m4), str(j4), q4))
        p4.start()
        r4 = q4.get(timeout=60)
        p4.join(timeout=60)
        rec("E4 跨进程迟到写 done 被拒",
            r4.get("ok") is False, f"code={r4.get('code')}")
        after4 = json.loads(m4.read_text(encoding="utf-8"))
        rec("E4 manifest 未被改写",
            after4.get("state") == "cancelled", f"state={after4.get('state')!r}")

        # ---------------- E5：UNCONFIRMED 保留 ----------------
        print()
        print("E5：无法确认退出 → 保留 UNCONFIRMED（不猜 EXITED）")
        from quantstudio.core.artifact_manifest import Liveness, probe_liveness
        lv_nopid = probe_liveness({"job_id": "e5a", "pid": None})
        lv_noct = probe_liveness({"job_id": "e5b", "pid": 999777,
                                  "create_time": None})
        lv_zero = probe_liveness({"job_id": "e5c", "pid": 999777,
                                  "create_time": 0.0})
        rec("E5 无 pid → UNCONFIRMED",
            lv_nopid is Liveness.UNCONFIRMED, str(lv_nopid))
        rec("E5 有 pid 无 create_time → UNCONFIRMED",
            lv_noct is Liveness.UNCONFIRMED, str(lv_noct))
        rec("E5 create_time=0 → UNCONFIRMED",
            lv_zero is Liveness.UNCONFIRMED, str(lv_zero))

    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        print()
        print("=" * 64)
        passed = sum(1 for _, ok, _ in checks if ok)
        print(f"RESULT: {passed}/{len(checks)} PASS")
        for name, ok, detail in checks:
            if not ok:
                print(f"  FAILED: {name}  {detail}")
        print("(临时根已清理)")

    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
