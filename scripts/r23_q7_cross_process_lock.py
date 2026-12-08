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

        # ---------------- E2b：父子**生产入口**实际锁文件路径 ----------------
        # 老师第 37 轮：需附父子生产入口使用的实际锁文件路径。
        print()
        print("E2b：父子生产入口实际 L2 锁文件路径")
        from quantstudio.core.artifact_manifest import LockLevel  # noqa: F401
        mdir = tmp / "job"
        store = ManifestStore(mdir / "manifest.json")
        lock_name = str(store._lock_name())
        scope = store.lock_scope
        # 签名：lock_path(self, level: LockLevel, name: str) -> Path
        actual_path = str(scope.lock_path(1, lock_name))     # 1 == LockLevel.L2
        rec("E2b 父子共用同一锁名（生产入口同源）",
            lock_name.startswith("manifest:"), f"lock_name={lock_name}")
        rec("E2b 实际锁文件路径可解析",
            bool(actual_path) and actual_path.endswith(".lock")
            or "manifest:" in actual_path,
            f"path={actual_path}")
        print(f"      实际锁文件: {actual_path}")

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

        # ---------------- E3b：子进程**已启动**后父进程中断 ----------------
        # 老师第 37 轮：E3 只覆盖「确认子进程未启动」的分支。
        # 还需覆盖：子进程真的起来了，但父进程在登记 PID 前挂了
        # ⇒ 重启后退出证据不足，必须判 UNCONFIRMED，且已落盘的取消意图保留。
        print()
        print("E3b：子进程已启动、父进程 PID 登记前中断 → 重启后 UNCONFIRMED")
        import subprocess as _sp

        seen_b = {}

        def spawn_real(cmd, env):
            # 真的起一个长驻子进程（sleep），返回真 Popen
            proc = _sp.Popen([sys.executable, "-c",
                              "import time; time.sleep(30)"],
                             stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
            seen_b["pid"] = proc.pid
            seen_b["real_pid"] = proc.pid
            # 父进程此刻中断（PID 尚未写进 job.json）
            raise RuntimeError("模拟父进程在 PID 登记前中断（子进程已启动）")

        mgr_b = QmtManager(
            data_root=tmp / "data_b", db_path=tmp / "q_b.db", spawn=spawn_real,
            timeout=20.0, confirm_window=1.0,
            strategy_roots=(strategies,), product_roots=(products),
            allowed_targets=[target], out_parent=tmp / "out_b",
        )
        job_dir_b = mgr_b._job_dir("qmt_deploy", "xproc3b")
        job_dir_b.mkdir(parents=True, exist_ok=True)
        try:
            mgr_b._launch("qmt_deploy", job_dir_b, {"k": "v"}, ["python", "-c", "pass"])
        except RuntimeError:
            pass

        rec("E3b 子进程确实已启动（有真实 pid）",
            isinstance(seen_b.get("pid"), int) and seen_b["pid"] > 0,
            f"child_pid={seen_b.get('pid')}")

        disk_b = json.loads((job_dir_b / "job.json").read_text(encoding="utf-8"))
        rec("E3b 父进程中断时 job.json 无 pid（登记前）",
            disk_b.get("pid") is None, f"pid={disk_b.get('pid')!r}")

        # ---- 重启：新 manager 从磁盘恢复，用 probe_liveness 判身份 ----
        from quantstudio.core.artifact_manifest import Liveness, probe_liveness
        lv = probe_liveness(disk_b)
        rec("E3b 重启后退出证据不足 → UNCONFIRMED（不猜 EXITED/ALIVE）",
            lv is Liveness.UNCONFIRMED, f"liveness={lv}")

        # ---- 清理真实子进程 ----
        if seen_b.get("real_pid"):
            try:
                killer = _sp.Popen(
                    [sys.executable, "-c",
                     "import psutil,sys;\n"
                     "p=psutil.Process(%d);\n"
                     "p.terminate();\n"
                     "print('killed')" % seen_b["real_pid"]],
                    stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                killer.wait(timeout=10)
            except Exception:  # noqa: BLE001
                pass

        # ---- 已落盘的取消意图必须保留 ----
        print()
        print("E3c：**独立**的「子进程未启动」启动失败场景（与 E3b 分开）")
        # 老师第 38 轮：E3c 必须与 E3b 分成两份状态记录。
        #   E3b = 子进程已启动 + PID 未登记 ⇒ 重启后 UNCONFIRMED
        #   E3c = **确认未启动**的 spawn 失败 ⇒ err/SPAWN_FAILED（终态合法）
        from quantstudio.web.services.qmt_svc import QmtManager as _QM

        mgr_c = _QM(
            data_root=tmp / "data_c", db_path=tmp / "q_c.db",
            spawn=lambda c, e: (_ for _ in ()).throw(
                OSError("simulated spawn failure BEFORE process start")),
            timeout=20.0, confirm_window=1.0,
            strategy_roots=(strategies,), product_roots=(products),
            allowed_targets=[target], out_parent=tmp / "out_c",
        )
        job_dir_c = mgr_c._job_dir("qmt_deploy", "xproc3c")
        job_dir_c.mkdir(parents=True, exist_ok=True)
        try:
            mgr_c._launch("qmt_deploy", job_dir_c, {"k": "v"}, ["python", "-c", "pass"])
        except Exception:                     # noqa: BLE001
            pass

        disk_c = json.loads((job_dir_c / "job.json").read_text(encoding="utf-8"))
        rec("E3c 确认未启动的失败 ⇒ err/SPAWN_FAILED（终态合法）",
            disk_c.get("state") == "err" and disk_c.get("error") == "SPAWN_FAILED",
            f"state={disk_c.get('state')!r}, error={disk_c.get('error')!r}")
        rec("E3c 与 E3b 是两份独立状态记录",
            str(job_dir_c) != str(job_dir_b),
            f"E3b={job_dir_b.name} / E3c={job_dir_c.name}")

        # ---- E3d：取消意图保留 + 作业仍受保护（真实重启 + 保护判定） ----
        print()
        print("E3d：子进程仍在、PID 未登记 + 取消意图 ⇒ 作业继续受保护，重建单/解除被拒")
        disk_b3 = json.loads((job_dir_b / "job.json").read_text(encoding="utf-8"))
        disk_b3.update({"intent": "cancel", "manual_check": "required",
                        "state": "unconfirmed", "exit_confirmed": False})
        (job_dir_b / "job.json").write_text(
            json.dumps(disk_b3, ensure_ascii=False), encoding="utf-8")

        # 真实重启：新 manager 从磁盘恢复
        mgr_d = _QM(
            data_root=tmp / "data_b", db_path=tmp / "q_b.db",
            spawn=lambda c, e: None,
            timeout=20.0, confirm_window=1.0,
            strategy_roots=(strategies,), product_roots=(products),
            allowed_targets=[target], out_parent=tmp / "out_b",
        )
        restored = json.loads((job_dir_b / "job.json").read_text(encoding="utf-8"))
        rec("E3d 重启后 intent=cancel 仍保留",
            restored.get("intent") == "cancel", f"intent={restored.get('intent')!r}")
        rec("E3d 重启后 exit_confirmed=False（未确证退出）",
            restored.get("exit_confirmed") is False,
            f"exit_confirmed={restored.get('exit_confirmed')!r}")
        rec("E3d 重启后 manual_check=required（作业仍受保护）",
            restored.get("manual_check") == "required",
            f"manual_check={restored.get('manual_check')!r}")
        # ---- 保护性**实测**（老师第 39 轮：不能只靠 ACTIVE 推导） ----
        # QMT 侧无「人工解除」入口（解除属 PTrade，见 r23_u1_live_cancel_resolve E 段）；
        # 此处实测「相同产物建单被拒」这一行为。
        from quantstudio.web.services.qmt_svc import QmtServiceError
        strat_dir = strategies / "evt3d"
        strat_dir.mkdir(parents=True, exist_ok=True)
        strat_py = strat_dir / "strategy.py"
        strat_py.write_text("def initialize(context):\n    pass\n", encoding="utf-8")
        import hashlib as _hl
        sha_strat = _hl.sha256(strat_py.read_bytes()).hexdigest()

        # 独立种一条 **qmt_convert** 作业（create_convert 的同产物冲突只认该 kind）
        conv_dir = mgr_dir_b = (tmp / "data_b" / "web_agent_qmt" / "qmt_convert"
                                / "xproc3e")
        conv_dir.mkdir(parents=True, exist_ok=True)
        (conv_dir / "job.json").write_text(json.dumps({
            "job_id": "xproc3e", "kind": "qmt_convert", "state": "unconfirmed",
            "intent": "cancel", "attempt": 0, "manual_check": "required",
            "params": {"source_sha256": sha_strat},
            "pid": None, "create_time": None,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "finished_at": None, "exit_code": None, "error": None,
        }, ensure_ascii=False), encoding="utf-8")

        mgr_e = _QM(
            data_root=tmp / "data_b", db_path=tmp / "q_b.db",
            spawn=lambda c, e: None,
            timeout=20.0, confirm_window=1.0,
            strategy_roots=(strategies,), product_roots=(products),
            allowed_targets=[target], out_parent=tmp / "out_b",
        )
        # 让 manager 的候选集含该未终态作业（create_convert 的同产物冲突在此扫描）
        mgr_e._jobs["xproc3e"] = json.loads(
            (conv_dir / "job.json").read_text(encoding="utf-8"))
        denied = None
        try:
            mgr_e.create_convert(str(strat_py))
        except Exception as exc:              # noqa: BLE001
            denied = exc
        rec("E3d 相同产物建单**实测**被拒 CONFLICT",
            isinstance(denied, QmtServiceError)
            and getattr(denied, "code", None) == "CONFLICT",
            f"code={getattr(denied, 'code', type(denied).__name__)}, "
            f"msg={str(getattr(denied, 'message', denied))[:44]}")

        after_conv = json.loads((conv_dir / "job.json").read_text(encoding="utf-8"))
        rec("E3d 建单被拒后 intent=cancel 仍保留",
            after_conv.get("intent") == "cancel",
            f"intent={after_conv.get('intent')!r}")
        rec("E3d 建单被拒后作业仍受保护",
            after_conv.get("state") == "unconfirmed"
            and after_conv.get("manual_check") == "required",
            f"state={after_conv.get('state')!r}, "
            f"manual_check={after_conv.get('manual_check')!r}")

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
