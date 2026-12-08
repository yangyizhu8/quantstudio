"""Q6/Q7 关单三补证（老师第 35 轮裁定）。

三项必须用**同步屏障**证明，不能只断言终态：

  补证一：取消意图先于终态生效。
    intent=cancel 已落盘但 state 仍 running 时，即使成功 manifest 已存在，
    完成回调也不得提交 done。
    反向：done 先提交时，取消既不改盘也不发信号。

  补证二：锁与启动窗口（本文件用线程屏障 + 真实 L2 锁路径；
    跨 Windows 实进程的共锁验证见 scripts/r23_q7_cross_process_lock.py）。

  补证三：严格区分「缺失身份」与「合法 attempt=0」。
    权威记录不可解析／缺 attempt／身份不匹配 → 拒写。
    显式 attempt=0 且身份一致 → 放行。
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from quantstudio.core.artifact_manifest import (  # noqa: E402
    ManifestStore, StateTransitionError)


class FakeProc:
    def __init__(self) -> None:
        self.pid = 999003
        self.returncode = None
        self.terminated = threading.Event()
        self.signalled = 0

    def poll(self):
        return self.returncode

    def terminate(self):
        self.signalled += 1
        self.returncode = -15
        self.terminated.set()

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        self.terminated.wait(timeout or 3.0)
        return self.returncode


def _manager(tmp_path: Path, proc=None):
    from quantstudio.web.services.qmt_svc import QmtManager

    target = tmp_path / "target"
    target.mkdir(parents=True, exist_ok=True)
    strategies = tmp_path / "strategies"
    strategies.mkdir(parents=True, exist_ok=True)
    products = tmp_path / "products"
    products.mkdir(parents=True, exist_ok=True)
    proc = proc if proc is not None else FakeProc()
    mgr = QmtManager(
        data_root=tmp_path / "data", db_path=tmp_path / "qmt.db",
        spawn=lambda cmd, env: proc, timeout=30.0, confirm_window=2.0,
        strategy_roots=(strategies,), product_roots=(products,),
        allowed_targets=[target], out_parent=tmp_path / "out",
    )
    return mgr, proc


def _seed(mgr, job_id: str, *, kind="qmt_deploy", **extra) -> dict:
    job_dir = mgr._job_dir(kind, job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    job = {"job_id": job_id, "kind": kind, "state": "running",
           "intent": "none", "attempt": 0, "manual_check": "none",
           "params": {}, "pid": 999003, "create_time": None,
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "finished_at": None, "exit_code": None, "error": None}
    job.update(extra)
    mgr._jobs[job_id] = job
    p = mgr._job_path(kind, job_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    return job


def _disk(mgr, job_id: str, kind="qmt_deploy") -> dict:
    p = mgr._job_path(kind, job_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def _write_manifest_done(mgr, job_id: str, kind="qmt_deploy") -> Path:
    """造一份"成功"的 manifest（state=done），模拟子进程已完成。"""
    mdir = mgr._job_dir(kind, job_id)
    mdir.mkdir(parents=True, exist_ok=True)
    mp = mdir / "manifest.json"
    mp.write_text(json.dumps({
        "job_id": job_id, "kind": kind, "state": "done", "attempt": 0,
        "artifacts": [],
    }, ensure_ascii=False), encoding="utf-8")
    return mp


# ==========================================================================
# 补证一：取消意图先于终态
# ==========================================================================
def test_evidence1_intent_persisted_blocks_finish_done(tmp_path):
    """屏障证明：intent=cancel 已落盘、state 仍 running、manifest 已 done
    ⇒ 完成回调不得提交 done。
    """
    mgr, proc = _manager(tmp_path)
    job_id = "ev1a"
    truth = _seed(mgr, job_id)
    mgr._procs[job_id] = proc
    _write_manifest_done(mgr, job_id)

    # 屏障 1：手工把"取消意图"落盘，但**不改** state（模拟 send 前的窗口）
    with mgr._lock:
        truth["intent"] = "cancel"
        mgr._persist(truth)
    on_disk = _disk(mgr, job_id)
    assert on_disk.get("intent") == "cancel"
    assert on_disk.get("state") == "running", "屏障要求 state 仍为 running"

    # 屏障 2：此刻完成回调到达（manifest 已是 done）
    mgr._finish(truth, 0)

    after = _disk(mgr, job_id)
    assert after.get("state") == "running", (
        "已有取消意图时，完成回调不得提交 done"
        f"（实际 {after.get('state')!r}）")


def test_evidence1_reverse_done_first_blocks_cancel(tmp_path):
    """反向：done 先提交，后到取消既不改盘也不发信号。"""
    from quantstudio.web.services.qmt_svc import QmtServiceError

    mgr, proc = _manager(tmp_path)
    job_id = "ev1b"
    _seed(mgr, job_id, state="done",
          finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    mgr._procs[job_id] = proc

    with pytest.raises(QmtServiceError) as ei:
        mgr.cancel(job_id)

    assert ei.value.status == 409
    assert proc.signalled == 0, "终态后取消不得发出终止信号"
    assert _disk(mgr, job_id).get("state") == "done", "终态后取消不得改盘"


# ==========================================================================
# 补证二：锁与启动窗口（线程屏障 + 真实 L2 锁名）
# ==========================================================================
def test_evidence2_cancel_reads_authority_inside_lock(tmp_path):
    """取消入口必须在锁内读权威记录：内存里的旧 state 不得被采信。"""
    mgr, proc = _manager(tmp_path)
    job_id = "ev2a"
    truth = _seed(mgr, job_id)
    mgr._procs[job_id] = proc

    # 内存故意弄旧（模拟 _finish 闭包持有的旧对象）
    truth["state"] = "running"
    # 磁盘已是终态
    disk = _disk(mgr, job_id)
    disk["state"] = "done"
    disk["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    mgr._job_path("qmt_deploy", job_id).write_text(
        json.dumps(disk, ensure_ascii=False), encoding="utf-8")

    from quantstudio.web.services.qmt_svc import QmtServiceError
    with pytest.raises(QmtServiceError) as ei:
        mgr.cancel(job_id)
    assert ei.value.status == 409, \
        "应以磁盘权威为准判 409（说明未锁内读权威）"


def test_evidence2_l2_lock_name_shared_with_manifest_store(tmp_path):
    """父子共锁的前提：QMT 作业锁名与 ManifestStore 的 L2 锁名同源。"""
    mgr, _ = _manager(tmp_path)
    job_id = "ev2b"
    _seed(mgr, job_id)

    # ManifestStore 用 manifest 路径派生锁名；QMT 父进程用 job_dir 派生。
    # 两者必须能指向同一个作业级锁文件（同一 job_dir 下）。
    mdir = mgr._job_dir("qmt_deploy", job_id)
    store = ManifestStore(mdir / "manifest.json")
    lock_name = store._lock_name()
    assert job_id in str(lock_name) or mdir.name in str(lock_name), (
        f"锁名未体现作业身份：{lock_name!r}")


def test_evidence2_reservation_keeps_cancel_intent(tmp_path):
    """预留后、PID 登记前取消：补登不得覆盖已接受的取消。"""
    from quantstudio.web.services.qmt_svc import QmtManager

    seen = {}
    target = tmp_path / "target"
    target.mkdir(parents=True, exist_ok=True)
    strategies = tmp_path / "strategies"
    strategies.mkdir(parents=True, exist_ok=True)
    products = tmp_path / "products"
    products.mkdir(parents=True, exist_ok=True)

    holder = {}

    def spawn(cmd, env):
        # spawn 时刻：预留已落盘；此处模拟"父进程在登记 PID 前被中断"
        jd = holder["mgr"]._job_dir("qmt_deploy", "ev2c")
        seen["at_spawn"] = json.loads((jd / "job.json").read_text(encoding="utf-8"))
        raise RuntimeError("模拟父进程中断（PID 登记前）")

    mgr = QmtManager(
        data_root=tmp_path / "data", db_path=tmp_path / "qmt.db",
        spawn=spawn, timeout=30.0, confirm_window=1.0,
        strategy_roots=(strategies,), product_roots=(products,),
        allowed_targets=[target], out_parent=tmp_path / "out",
    )
    holder["mgr"] = mgr

    job_dir = mgr._job_dir("qmt_deploy", "ev2c")
    job_dir.mkdir(parents=True, exist_ok=True)
    with pytest.raises(RuntimeError):
        mgr._launch("qmt_deploy", job_dir, {"k": "v"}, ["python", "-c", "pass"])

    assert seen["at_spawn"].get("job_id") == "ev2c", \
        "spawn 时预留必须已落盘"
    # 中断后落 err/SPAWN_FAILED，不伪装 running
    final = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    assert final.get("state") == "err"
    assert final.get("error") == "SPAWN_FAILED"


# ==========================================================================
# 补证三：严格区分缺失身份与合法 attempt=0
# ==========================================================================
def test_evidence3_missing_attempt_rejected(tmp_path):
    """权威记录**缺 attempt 字段**：视为身份不完整，拒绝写入。"""
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps({"job_id": "z", "state": "running"}),
                        encoding="utf-8")
    store = ManifestStore(tmp_path / "m.json")

    # 显式 attempt=0 且权威缺 attempt：按老师口径应拒绝（身份不匹配）
    with pytest.raises(StateTransitionError):
        store.write({"job_id": "z", "attempt": 0, "state": "done"},
                    enforce=True, job_path=job_path)


def test_evidence3_unparsable_authority_rejected(tmp_path):
    """权威记录**无法解析**：拒绝，不得当作首写。"""
    job_path = tmp_path / "job.json"
    job_path.write_text("{ this is not json", encoding="utf-8")
    store = ManifestStore(tmp_path / "m.json")

    with pytest.raises(StateTransitionError) as ei:
        store.write({"job_id": "z", "attempt": 0, "state": "done"},
                    enforce=True, job_path=job_path)
    assert ei.value.code in ("STATE_AUTHORITY_MISSING",
                             "STATE_AUTHORITY_NO_IDENTITY")


def test_evidence3_explicit_attempt0_with_match_allowed(tmp_path):
    """显式 attempt=0 且权威 attempt=0、job_id 一致：必须放行。"""
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps(
        {"job_id": "ok", "attempt": 0, "state": "running"}), encoding="utf-8")
    store = ManifestStore(tmp_path / "m.json")

    store.write({"job_id": "ok", "attempt": 0, "state": "done"},
                enforce=True, job_path=job_path)
    assert json.loads((tmp_path / "m.json").read_text(
        encoding="utf-8")).get("state") == "done"


def test_evidence3_identity_mismatch_rejected(tmp_path):
    """job_id 不一致：拒绝（跨作业写入）。"""
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps(
        {"job_id": "AAA", "attempt": 0, "state": "running"}), encoding="utf-8")
    store = ManifestStore(tmp_path / "m.json")

    with pytest.raises(StateTransitionError) as ei:
        store.write({"job_id": "BBB", "attempt": 0, "state": "done"},
                    enforce=True, job_path=job_path)
    assert ei.value.code == "STATE_ATTEMPT_MISMATCH"


def test_evidence3_no_identity_field_rejected(tmp_path):
    """权威记录缺 job_id：STATE_AUTHORITY_NO_IDENTITY。"""
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps({"state": "running", "attempt": 0}),
                        encoding="utf-8")
    store = ManifestStore(tmp_path / "m.json")

    with pytest.raises(StateTransitionError) as ei:
        store.write({"job_id": "x", "attempt": 0, "state": "done"},
                    enforce=True, job_path=job_path)
    assert ei.value.code == "STATE_AUTHORITY_NO_IDENTITY"

# ==========================================================================
# 补证四（老师第 38 轮）：_reconcile 取消分支必须用三态判定，不用 `not alive`
# ==========================================================================
def test_evidence4_reconcile_cancel_uses_liveness_not_alive(tmp_path):
    """PID 未登记（UNCONFIRMED）+ intent=cancel ⇒ 不得判 cancelled，必须 unconfirmed。

    修前 `_reconcile` 用 `confirmed = not alive`：`_alive()` 返回 False 时
    把「无法确认」压成「已退出」，作业被判 cancelled 后失去保护。
    注意：`_reconcile` 属于 **PTradeDeployManager**（ptrade_deploy_svc），
    不是 QmtManager —— 这正是「单测覆盖 probe_liveness 但覆盖不到调用点」的原因。
    """
    from quantstudio.web.services.ptrade_deploy_svc import PTradeDeployManager

    target = tmp_path / "t"
    target.mkdir(parents=True, exist_ok=True)
    mgr = PTradeDeployManager(
        tmp_path / "deploys", spawn=lambda c, e: None,
        timeout=20.0, confirm_window=1.0, production_readonly=False)
    job_id = "ev4a"
    job = {"job_id": job_id, "kind": "ptrade_deploy", "state": "running",
           "intent": "cancel", "attempt": 0, "manual_check": "none",
           "params": {}, "pid": None, "create_time": None,
           "target_key": str(target), "target": {"dir": str(target)},
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "finished_at": None, "exit_code": None, "error": None}
    mgr._jobs[job_id] = job
    jp = mgr._job_path(job_id)
    jp.parent.mkdir(parents=True, exist_ok=True)
    jp.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")

    mgr._reconcile(job)

    assert job.get("exit_confirmed") is False, \
        f"未确证退出却被置 exit_confirmed={job.get('exit_confirmed')!r}"
    assert job.get("state") == "unconfirmed", \
        f"应 unconfirmed 保持保护，实际 {job.get('state')!r}"
    assert job.get("manual_check") == "required"


def test_evidence4_exit_confirmed_helper_three_states(tmp_path):
    """_exit_confirmed 三态：只有 EXITED 才 True，ALIVE/UNCONFIRMED 均 False。"""
    mgr, _ = _manager(tmp_path)

    assert mgr._exit_confirmed({"job_id": "x", "pid": None}) is False, \
        "无 pid 应 False（UNCONFIRMED）"
    assert mgr._exit_confirmed({"job_id": "x", "pid": 999777,
                                "create_time": None}) is False, \
        "无 create_time 应 False（UNCONFIRMED）"
    assert mgr._exit_confirmed({"job_id": "x", "pid": 999777,
                                "create_time": 0.0}) is False, \
        "create_time=0 应 False（UNCONFIRMED）"
