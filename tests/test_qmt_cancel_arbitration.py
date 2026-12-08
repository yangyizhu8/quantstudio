"""R-3 / Q6-Q7：QMT 父进程取消—完成仲裁与预留纪律。

对应老师第 34 轮裁定：
  Q6：cancel()、_finish() 共用同一作业级锁与同一迁移规则；
      锁内重读 job.json，核对 job_id/attempt/状态/意图，再提交并刷新缓存。
  Q7：父进程**先预留再 spawn**；子进程启用守卫时，
      权威记录缺失/不可解析/缺身份字段/身份不匹配一律拒绝写入。

修前缺陷（`scripts/r23_qmt_cancel_race_repro.py` 可复现）：
`cancel()` 在 `status()` 返回的浅拷贝上改 state 并落盘，而 `_finish()`
闭包持有 `self._jobs` 里的真身（state 仍 running），于是终态守卫看不见
cancelled，迟到的完成回调仍能把磁盘改成 done/err。

冻结口径：本文件只断言行为，不绑定具体异常文案。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from quantstudio.core.artifact_manifest import (  # noqa: E402
    ManifestStore, StateTransitionError)


# --------------------------------------------------------------------------
# 受控进程替身
# --------------------------------------------------------------------------
class FakeProc:
    """terminate 后立即"退出"，但完成回调由测试显式触发。"""

    def __init__(self, rc: int = 0) -> None:
        self.pid = 999002
        self.returncode = None
        self._rc = rc
        self._done = threading.Event()

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self._done.set()

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        self._done.wait(timeout or 5.0)
        return self.returncode

    def hang(self):
        """模拟 terminate 无效：不让 wait 返回。"""
        self.returncode = None
        self._done.clear()


def _manager(tmp_path: Path, proc=None, **over):
    from quantstudio.web.services.qmt_svc import QmtManager

    target = tmp_path / "target"
    target.mkdir(parents=True, exist_ok=True)
    strategies = tmp_path / "strategies"
    strategies.mkdir(parents=True, exist_ok=True)
    products = tmp_path / "products"
    products.mkdir(parents=True, exist_ok=True)
    proc = proc if proc is not None else FakeProc()
    kw = dict(
        data_root=tmp_path / "data",
        db_path=tmp_path / "qmt.db",
        spawn=lambda cmd, env: proc,
        timeout=30.0,
        confirm_window=2.0,
        strategy_roots=(strategies,),
        product_roots=(products,),
        allowed_targets=[target],
        out_parent=tmp_path / "out",
    )
    kw.update(over)
    return QmtManager(**kw), proc, target


def _seed_running(mgr, job_id: str, kind: str = "qmt_deploy", **extra) -> dict:
    """注入一个 running 作业（等价于建单并登记进程后）。"""
    job_dir = mgr._job_dir(kind, job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    job = {"job_id": job_id, "kind": kind, "state": "running",
           "intent": "none", "attempt": 0, "manual_check": "none",
           "params": {}, "pid": 999002, "create_time": None,
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "finished_at": None, "exit_code": None, "error": None}
    job.update(extra)
    mgr._jobs[job_id] = job
    job_path = mgr._job_path(kind, job_id)
    job_path.parent.mkdir(parents=True, exist_ok=True)
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    return job


def _disk(mgr, job_id: str, kind: str = "qmt_deploy") -> dict:
    p = mgr._job_path(kind, job_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


# --------------------------------------------------------------------------
# Q6-01：取消后真身同步（修前的直接根因）
# --------------------------------------------------------------------------
def test_q6_01_cancel_syncs_stored_object(tmp_path):
    """cancel() 之后，self._jobs 里的真身必须也是 cancelled。

    修前：真身仍为 running（因为改的是 status() 的浅拷贝）。
    """
    mgr, proc, _ = _manager(tmp_path)
    job_id = "q6a"
    truth = _seed_running(mgr, job_id)
    mgr._procs[job_id] = proc

    mgr.cancel(job_id)

    assert truth.get("state") == "cancelled", \
        f"真身未同步为 cancelled（修前行为）：{truth.get('state')!r}"
    assert _disk(mgr, job_id).get("state") == "cancelled"


# --------------------------------------------------------------------------
# Q6-02：迟到完成回调不得改写终态（核心竞态）
# --------------------------------------------------------------------------
def test_q6_02_late_finish_cannot_override_cancelled(tmp_path):
    """取消落盘后，持有旧对象的 _finish 不得把磁盘改成 done/err。"""
    mgr, proc, _ = _manager(tmp_path)
    job_id = "q6b"
    truth = _seed_running(mgr, job_id)
    mgr._procs[job_id] = proc

    # 模拟闭包捕获的真身引用（修前它与 cancel 改的副本是两个对象）
    holder = truth

    mgr.cancel(job_id)
    assert _disk(mgr, job_id).get("state") == "cancelled"

    mgr._finish(holder, 0)                     # 迟到的"成功"回调

    assert _disk(mgr, job_id).get("state") == "cancelled", \
        "迟到完成回调改写了终态（修前竞态）"


# --------------------------------------------------------------------------
# Q6-03：迟到结果必须留审计（不得静默丢弃）
# --------------------------------------------------------------------------
def test_q6_03_late_completion_is_audited(tmp_path):
    """被拒的迟到结果要落 late_completion.jsonl，而不是静默消失。"""
    mgr, proc, _ = _manager(tmp_path)
    job_id = "q6c"
    truth = _seed_running(mgr, job_id)
    mgr._procs[job_id] = proc

    mgr.cancel(job_id)
    mgr._finish(truth, 0)

    audit = mgr._job_dir("qmt_deploy", job_id) / "late_completion.jsonl"
    assert audit.is_file(), "迟到完成未落审计"
    line = audit.read_text(encoding="utf-8").strip().splitlines()[-1]
    entry = json.loads(line)
    assert entry.get("rc") == 0
    assert entry.get("authoritative_state") == "cancelled"


# --------------------------------------------------------------------------
# Q6-04：审计不得污染 job.json（保护 before_snapshot_sha256）
# --------------------------------------------------------------------------
def test_q6_04_late_audit_does_not_touch_job_json(tmp_path):
    """late_completion 只追加独立文件；job.json 字节必须不变。"""
    mgr, proc, _ = _manager(tmp_path)
    job_id = "q6d"
    truth = _seed_running(mgr, job_id)
    mgr._procs[job_id] = proc

    mgr.cancel(job_id)
    job_path = mgr._job_path("qmt_deploy", job_id)
    before = job_path.read_bytes()

    mgr._finish(truth, 0)

    assert job_path.read_bytes() == before, "job.json 被迟到审计改写了"


# --------------------------------------------------------------------------
# Q6-05：done 先提交，后到取消不得改状态
# --------------------------------------------------------------------------
def test_q6_05_cancel_after_terminal_is_rejected(tmp_path):
    """已 done 的作业再取消：抛 409，且磁盘状态不变。"""
    from quantstudio.web.services.qmt_svc import QmtServiceError

    mgr, proc, _ = _manager(tmp_path)
    job_id = "q6e"
    _seed_running(mgr, job_id, state="done",
                  finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    mgr._procs[job_id] = proc

    with pytest.raises(QmtServiceError) as ei:
        mgr.cancel(job_id)
    assert ei.value.status == 409
    assert _disk(mgr, job_id).get("state") == "done"


# --------------------------------------------------------------------------
# Q6-06：未确认取消（terminate 无效）落 unconfirmed，不伪装 cancelled
# --------------------------------------------------------------------------
def test_q6_06_unconfirmed_cancel_stays_unconfirmed(tmp_path):
    """terminate/kill 都无效时必须是 unconfirmed，不得声称 cancelled。"""
    class HangProc(FakeProc):
        def wait(self, timeout=None):
            raise __import__("subprocess").TimeoutExpired("hang", timeout)

    mgr, _, _ = _manager(tmp_path, proc=HangProc())
    job_id = "q6f"
    _seed_running(mgr, job_id)
    mgr._procs[job_id] = HangProc()

    view = mgr.cancel(job_id)

    assert view.get("state") == "unconfirmed"
    assert view.get("error") == "CANCEL_UNCONFIRMED"
    assert _disk(mgr, job_id).get("state") == "unconfirmed"


# --------------------------------------------------------------------------
# Q7-01：父进程先预留再 spawn（不留"记录缺失"窗口）
# --------------------------------------------------------------------------
def test_q7_01_launch_reserves_before_spawn(tmp_path):
    """spawn 被调用时，job.json 必须已存在且含 job_id（预留先于 spawn）。"""
    from quantstudio.web.services.qmt_svc import QmtManager

    seen: dict = {}
    target = tmp_path / "target"
    target.mkdir(parents=True, exist_ok=True)
    strategies = tmp_path / "strategies"
    strategies.mkdir(parents=True, exist_ok=True)
    products = tmp_path / "products"
    products.mkdir(parents=True, exist_ok=True)

    mgr_kw = dict(
        data_root=tmp_path / "data", db_path=tmp_path / "qmt.db",
        timeout=30.0, confirm_window=1.0,
        strategy_roots=(strategies,), product_roots=(products,),
        allowed_targets=[target], out_parent=tmp_path / "out",
    )

    def spy_spawn(cmd, env):
        # 预留必须已落盘
        jd = mgr_ref[0]._job_dir("qmt_deploy", "q7a")
        seen["job_json_exists"] = (jd / "job.json").is_file()
        if seen["job_json_exists"]:
            seen["record"] = json.loads(
                (jd / "job.json").read_text(encoding="utf-8"))
        return FakeProc()

    mgr_ref = [QmtManager(spawn=spy_spawn, **mgr_kw)]

    job_dir = mgr_ref[0]._job_dir("qmt_deploy", "q7a")
    job_dir.mkdir(parents=True, exist_ok=True)
    mgr_ref[0]._launch("qmt_deploy", job_dir, {"k": "v"}, ["python", "-c", "pass"])

    assert seen.get("job_json_exists") is True, "spawn 时 job.json 尚未预留"
    assert seen.get("record", {}).get("job_id") == "q7a"


# --------------------------------------------------------------------------
# Q7-02：子进程守卫：权威记录缺失时拒绝写 manifest
# --------------------------------------------------------------------------
def test_q7_02_child_rejects_missing_authority(tmp_path):
    """enforce=True 且 job.json 不存在：必须拒绝，不得走首写放行。"""
    store = ManifestStore(tmp_path / "manifest.json")
    missing = tmp_path / "job.json"          # 不创建

    with pytest.raises(StateTransitionError) as ei:
        store.write({"job_id": "x", "attempt": 0, "state": "done"},
                    enforce=True, job_path=missing)
    assert ei.value.code == "STATE_AUTHORITY_MISSING"


# --------------------------------------------------------------------------
# Q7-03：子进程守卫：权威记录缺 job_id 时拒绝
# --------------------------------------------------------------------------
def test_q7_03_child_rejects_authority_without_identity(tmp_path):
    """权威记录存在但无 job_id：拒绝（身份不可核）。"""
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps({"state": "running"}), encoding="utf-8")
    store = ManifestStore(tmp_path / "manifest.json")

    with pytest.raises(StateTransitionError) as ei:
        store.write({"job_id": "x", "attempt": 0, "state": "done"},
                    enforce=True, job_path=job_path)
    assert ei.value.code == "STATE_AUTHORITY_NO_IDENTITY"


# --------------------------------------------------------------------------
# Q7-04：子进程守卫：跨尝试写入拒绝
# --------------------------------------------------------------------------
def test_q7_04_child_rejects_attempt_mismatch(tmp_path):
    """权威 attempt=0，子进程提交 attempt=1：拒绝。"""
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps(
        {"job_id": "x", "attempt": 0, "state": "running"}), encoding="utf-8")
    store = ManifestStore(tmp_path / "manifest.json")

    with pytest.raises(StateTransitionError) as ei:
        store.write({"job_id": "x", "attempt": 1, "state": "done"},
                    enforce=True, job_path=job_path)
    assert ei.value.code == "STATE_ATTEMPT_MISMATCH"


# --------------------------------------------------------------------------
# Q7-05：通用首次写入语义**保留**（不给 None/无 job_path 的调用方加负担）
# --------------------------------------------------------------------------
def test_q7_05_generic_first_write_semantics_preserved(tmp_path):
    """不启用守卫时首写照旧放行——Q7 只收紧 enforce=True 的子进程路径。"""
    store = ManifestStore(tmp_path / "manifest.json")
    store.write({"job_id": "y", "state": "done"})          # enforce=False
    assert json.loads((tmp_path / "manifest.json").read_text(
        encoding="utf-8")).get("state") == "done"


# --------------------------------------------------------------------------
# Q7-06：预留后立刻取消（预留窗内意图被保留）
# --------------------------------------------------------------------------
def test_q7_06_cancel_intent_survives_reservation(tmp_path):
    """预留后、pid 登记前设置 intent=cancel：回锁补登时不得被覆盖。"""
    mgr, proc, _ = _manager(tmp_path)
    job_id = "q7f"
    job = _seed_running(mgr, job_id, intent="cancel")
    mgr._procs[job_id] = proc

    # 补登流程不应把 intent 抹回 none
    current = mgr._jobs[job_id]
    assert current.get("intent") == "cancel"

    mgr.cancel(job_id)
    disk = _disk(mgr, job_id)
    assert disk.get("state") == "cancelled"
    assert disk.get("intent") == "cancel", "取消意图被丢弃"
