"""QMT 取消/完成竞态复现（R-3 / Q7 修前基线）。

缺陷：`QmtManager.cancel()` 与 `_finish()` 操作**不同的对象**。

调用链（`quantstudio/web/services/qmt_svc.py`）：

    cancel(job_id):
        L441  job = self.status(job_id)          # -> {**真身, ...} 浅拷贝
        L450  job["exit_code"] = rc              # 改副本
        L451  job["state"] = "cancelled"         # 改副本
        L457  self._persist(job)                 # 副本写盘

    _finish(job, rc):                            # 持有 self._jobs 里的【真身】
        L340  if job.get("state") in TERMINAL:   # 真身仍是 running -> 守卫不拦
              ...
              self._persist(job)                 # 把 done 写盘，覆盖 cancelled

⇒ 取消已落盘为 cancelled 后，迟到的完成回调仍能把磁盘改成 done。

本脚本用受控进程替身 + 隔离磁盘复现该窗口，输出修前基线。
**不启动真实 QMT 客户端、不写生产目录。**

用法：
    python scripts/r23_qmt_cancel_race_repro.py
退出码 0 = 复现成功（即缺陷存在）；1 = 未能复现（守卫已生效）。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


class FakeProc:
    """受控进程替身：terminate 后立即"退出"，但回调被延迟触发。"""

    def __init__(self, rc: int = 0) -> None:
        self.pid = 999001
        self.returncode = None
        self._rc = rc
        self._terminated = threading.Event()

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self._terminated.set()

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        self._terminated.wait(timeout or 5.0)
        return self.returncode


def _make_manager(tmp: Path):
    """构造隔离的 QmtManager（受控 spawn + 隔离盘）。"""
    from quantstudio.web.services.qmt_svc import QmtManager

    data_root = tmp / "data"
    db_path = tmp / "qmt.db"
    target = tmp / "target"
    target.mkdir(parents=True, exist_ok=True)
    proc = FakeProc()

    mgr = QmtManager(
        data_root=data_root,
        db_path=db_path,
        spawn=lambda cmd, env: proc,
        timeout=30.0,
        confirm_window=5.0,
        strategy_roots=(tmp / "strategies",),
        product_roots=(tmp / "products",),
        allowed_targets=[target],
        out_parent=tmp / "out",
    )
    return mgr, proc, target


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="r23-qmt-race-"))
    print("临时根:", tmp)
    print()

    try:
        from quantstudio.web.services.qmt_svc import QmtServiceError

        mgr, proc, target = _make_manager(tmp)

        # ---- 构造一个 running 作业（直接注入 self._jobs，等价于建单后刚登记） ----
        job_id = "raceqmt01"
        job_dir = mgr._job_dir("qmt_deploy", job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        truth = {
            "job_id": job_id, "kind": "qmt_deploy", "state": "running",
            "intent": "none", "manual_check": "none",
            "params": {}, "pid": proc.pid,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "finished_at": None, "exit_code": None, "error": None,
            "target": {"path": str(target / "demo.py")},
        }
        mgr._jobs[job_id] = truth
        mgr._procs[job_id] = proc
        (job_dir / "job.json").write_text(
            json.dumps(truth, ensure_ascii=False), encoding="utf-8")

        # 让 _finish 拿到的是"真身"（与线上一致：回调闭包持有建单时的对象）
        finish_holder = mgr._jobs[job_id]

        print("初始状态:")
        print("  self._jobs[job_id] is _persist 目标?  同一对象")
        print("  state =", truth.get("state"))
        print()

        # ---- 步骤 1：取消（把磁盘写成 cancelled） ----
        cancelled_view = mgr.cancel(job_id)
        on_disk_after_cancel = json.loads(
            (job_dir / "job.json").read_text(encoding="utf-8"))
        print("步骤 1 取消后:")
        print("  cancel() 返回视图 state =", cancelled_view.get("state"))
        print("  磁盘 job.json      state =", on_disk_after_cancel.get("state"))
        print("  真身 self._jobs    state =", finish_holder.get("state"))
        print("  ⇒ 真身未被同步为 cancelled:",
              finish_holder.get("state") != "cancelled")
        print()

        # ---- 步骤 2：迟到的完成回调（持有真身） ----
        print("步骤 2 触发迟到 _finish(rc=0) ...")
        try:
            mgr._finish(finish_holder, 0)
        except Exception as exc:  # noqa: BLE001
            print("  _finish 抛错:", type(exc).__name__, exc)

        on_disk_after_finish = json.loads(
            (job_dir / "job.json").read_text(encoding="utf-8"))
        final_state = on_disk_after_finish.get("state")
        print("  磁盘 job.json state =", final_state)
        print()

        # ---- 裁决 ----
        reproduced = (on_disk_after_cancel.get("state") == "cancelled"
                      and final_state != "cancelled")
        print("=" * 60)
        if reproduced:
            print("REPRODUCED —— 缺陷存在")
            print(f"  取消已落盘 cancelled，迟到回调把磁盘改成 {final_state!r}")
            print("  期望（修复后）：终态不可改写，迟到结果应记 late_completion 审计事件")
            return 0
        print("NOT REPRODUCED —— 守卫已生效")
        print(f"  取消后状态 {on_disk_after_cancel.get('state')!r}，"
              f"迟到回调后仍为 {final_state!r}")
        return 1
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        print("(临时根已清理)")


if __name__ == "__main__":
    raise SystemExit(main())
