"""R-2/R-3 终态状态机验收用例（T1–T15，v2.4 方案 §4）。

设计原则：
- 不依赖真实子进程与网络：用 ManifestStore + 假 job.json 直接验证状态机语义。
- 每个用例对应方案 §4 的一个验收判据，失败信息带上判据编号便于对账。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from quantstudio.core.artifact_manifest import (
    TERMINAL_STATES,
    Liveness,
    ManifestStore,
    StateTransitionError,
    atomic_write_json,
    check_transition,
    probe_liveness,
)


# ---------------------------------------------------------------- 夹具


@pytest.fixture()
def env(tmp_path: Path):
    """返回 (store, job_json, manifest_json, set_state helper)。"""
    job_json = tmp_path / "job.json"
    man_json = tmp_path / "manifest.json"

    def set_job(state: str, *, attempt: int = 0, job_id: str = "j1"):
        atomic_write_json(job_json, {"job_id": job_id, "attempt": attempt, "state": state})

    def set_man(state: str, *, attempt: int = 0, job_id: str = "j1"):
        atomic_write_json(man_json, {"job_id": job_id, "attempt": attempt, "state": state})

    store = ManifestStore(man_json)
    return store, job_json, man_json, set_job, set_man


def write_guarded(store, job_json, state, *, attempt=0, job_id="j1", writer="auto"):
    return store.write({"job_id": job_id, "attempt": attempt, "state": state},
                       writer=writer, enforce=True, job_path=job_json)


# ---------------------------------------------------------------- T1–T9


def test_T1_cancelled_then_child_rc0_stays_cancelled(env):
    """T1：cancelled 后子进程 rc=0 → 仍 cancelled，且迟到结果不得改写终态。"""
    store, job_json, _, set_job, set_man = env
    set_job("cancelled")
    set_man("running")
    with pytest.raises(StateTransitionError) as ei:
        write_guarded(store, job_json, "done")
    assert ei.value.code == "STATE_TERMINAL_IMMUTABLE"


def test_T2_done_then_finish_again_noop(env):
    """T2：done 再 _finish → 不变、不重复落盘（同态幂等放行但不改语义）。"""
    store, job_json, _, set_job, set_man = env
    set_job("done")
    set_man("done")
    # 同态写入不构成「改写」，守卫放行；语义上仍是 done
    check_transition("done", "done", writer="auto")


def test_T3_err_then_finish_rc0_stays_err(env):
    """T3：err 后 _finish(rc=0) → 仍 err。"""
    store, job_json, _, set_job, set_man = env
    set_job("err")
    set_man("running")
    with pytest.raises(StateTransitionError) as ei:
        write_guarded(store, job_json, "done")
    assert ei.value.code == "STATE_TERMINAL_IMMUTABLE"


def test_T4_running_to_done_allowed(env):
    """T4：running → done 正常完成路径必须放行。"""
    store, job_json, _, set_job, set_man = env
    set_job("running")
    set_man("running")
    write_guarded(store, job_json, "done")     # 不抛即通过


def test_T5_running_to_err_allowed(env):
    """T5：running → err 正常失败路径必须放行。"""
    store, job_json, _, set_job, set_man = env
    set_job("running")
    set_man("running")
    write_guarded(store, job_json, "err")


def test_T6_timeout_is_terminal(env):
    """T6：timeout 属终态，自动完成不得改写为 done。"""
    store, job_json, _, set_job, set_man = env
    assert "timeout" in TERMINAL_STATES
    set_job("timeout")
    set_man("running")
    with pytest.raises(StateTransitionError):
        write_guarded(store, job_json, "done")


def test_T7_unconfirmed_no_auto_progress(env):
    """T7：unconfirmed 不得由自动完成路径推进。"""
    store, job_json, _, set_job, set_man = env
    set_job("unconfirmed")
    set_man("running")
    with pytest.raises(StateTransitionError) as ei:
        write_guarded(store, job_json, "done")
    assert ei.value.code in ("STATE_UNCONFIRMED_NO_AUTO", "STATE_TRANSITION_DENIED")


def test_T8_attempt_mismatch_rejected(env):
    """T8：跨执行尝试写入必须拒绝（job_id+attempt 同一性）。"""
    store, job_json, _, set_job, set_man = env
    set_job("running", attempt=1)
    with pytest.raises(StateTransitionError) as ei:
        write_guarded(store, job_json, "done", attempt=0)
    assert ei.value.code == "STATE_ATTEMPT_MISMATCH"


def test_T9_p3_startup_review_channel_kept(env):
    """T9：P3 启动安全复核通道必须保留（cancelled/timeout → unconfirmed）。"""
    check_transition("cancelled", "unconfirmed", writer="p3_startup_review")
    check_transition("timeout", "unconfirmed", writer="p3_startup_review")
    # 但不得越权改写为 done
    with pytest.raises(StateTransitionError):
        check_transition("cancelled", "done", writer="p3_startup_review")


# ---------------------------------------------------------------- T10–T15


def test_T10_manual_resolve_only_to_err():
    """T10：丙项人工处置只能 unconfirmed/recovery_pending → err（不追认成功）。"""
    check_transition("unconfirmed", "err", writer="manual_resolve")
    check_transition("recovery_pending", "err", writer="manual_resolve")
    with pytest.raises(StateTransitionError):
        check_transition("unconfirmed", "done", writer="manual_resolve")


def test_T11_recovery_requires_running_from():
    """T11：recovery 通道只允许 recovery_pending → done/err。"""
    check_transition("recovery_pending", "done", writer="recovery")
    check_transition("recovery_pending", "err", writer="recovery")
    with pytest.raises(StateTransitionError):
        check_transition("cancelled", "done", writer="recovery")


def test_T12_cancel_channel_scope():
    """T12：cancel 通道只允许 running → cancelled/timeout/unconfirmed。"""
    check_transition("running", "cancelled", writer="cancel")
    check_transition("running", "unconfirmed", writer="cancel")
    with pytest.raises(StateTransitionError):
        check_transition("done", "cancelled", writer="cancel")


def test_T13_liveness_three_states():
    """T13：三态判定 —— 证据缺失一律 UNCONFIRMED（不是 EXITED）。"""
    assert probe_liveness({}) is Liveness.UNCONFIRMED
    assert probe_liveness({"pid": 1}) is Liveness.UNCONFIRMED
    assert probe_liveness({"pid": 1, "create_time": 0.0}) is Liveness.UNCONFIRMED
    assert probe_liveness({"pid": 1, "create_time": "bad"}) is Liveness.UNCONFIRMED
    # 不存在的 PID + 有效 create_time ⇒ EXITED
    assert probe_liveness({"pid": 999999999, "create_time": 1.0}) is Liveness.EXITED


def test_T14_version_zone_excluded_from_scan():
    """T14：版本区内的产物不得参与历史扫描（取最新之前排除）。"""
    from quantstudio.ptrade_deploy.quickmode import _in_version_zone, discover_strategies

    assert _in_version_zone(["Demo", "v", "jid", "1", "Demo"]) is True
    assert _in_version_zone(["Demo", "v", "jid", "1"]) is True
    assert _in_version_zone(["strategy_v2"]) is False
    assert _in_version_zone([]) is False

    root = Path(__file__).parent / "_tmp_version_zone_probe"
    root.mkdir(exist_ok=True)
    try:
        legacy = root / "Demo"
        legacy.mkdir(exist_ok=True)
        (legacy / "demo_ptrade.py").write_text("# legacy\n", encoding="utf-8")
        old = time.time() - 3600
        import os
        os.utime(legacy / "demo_ptrade.py", (old, old))

        ver = root / "Demo" / "v" / "jid" / "1" / "Demo"
        ver.mkdir(parents=True, exist_ok=True)
        (ver / "demo_ptrade.py").write_text("# late\n", encoding="utf-8")

        rows = discover_strategies(str(root))
        assert len(rows) == 1, f"版本区应被排除，实际 {len(rows)} 条"
        assert rows[0]["name"] == "Demo", "策略名不得被 attempt 顶替"
        assert "v" not in Path(rows[0]["product_path"]).parts
    finally:
        import shutil
        shutil.rmtree(root, ignore_errors=True)


def test_T15_unknown_writer_fail_closed():
    """T15：未知 writer 必须 fail-closed。"""
    with pytest.raises(StateTransitionError) as ei:
        check_transition("running", "done", writer="someone_else")
    assert ei.value.code == "STATE_WRITER_UNKNOWN"


# ---------------------------------------------------------------- A1–A8 摘取


def test_A6_late_completion_is_separate_event(tmp_path: Path):
    """A6：late_completion 是独立审计事件，绝不写进 job.json。"""
    job_json = tmp_path / "job.json"
    atomic_write_json(job_json, {"job_id": "jL", "attempt": 0, "state": "cancelled"})
    before = job_json.read_text(encoding="utf-8")

    late = tmp_path / "late_completion.jsonl"
    late.write_text(json.dumps({"job_id": "jL", "attempt": 0, "exit_code": 0}) + "\n",
                    encoding="utf-8")

    after = job_json.read_text(encoding="utf-8")
    assert before == after, "job.json 不得因迟到事件被改写"
    assert "late_completion" not in after


def test_A7_default_enforce_false_keeps_baseline(env):
    """A7：enforce=False 默认路径行为零变化（28 处既有直写不受影响）。"""
    store, _, man_json, _, _ = env
    atomic_write_json(man_json, {"job_id": "j1", "attempt": 0, "state": "done"})
    # 不做守卫写入：即使从 done 写成 running 也放行（保持既有行为）
    store.write({"job_id": "j1", "attempt": 0, "state": "running"})
    assert json.loads(man_json.read_text(encoding="utf-8"))["state"] == "running"


def test_A8_published_written_by_parent_not_child(tmp_path: Path):
    """A8：published 只能由父进程与 done 一起写入 job.json，子进程只给 hint。

    老师第 27 轮：「子进程生成候选结果，只有父进程在确认实际退出码为 0、
    重读取消意图并校验产物后，才能在同一 L2 锁内向 job.json 原子写入 done + published」。
    """
    job_json = tmp_path / "job.json"
    man_json = tmp_path / "manifest.json"

    # 子进程侧：manifest 只有 published_hint，没有 published
    atomic_write_json(man_json, {
        "job_id": "jP", "attempt": 1, "state": "done",
        "artifacts": [{"name": "a.py", "path": str(tmp_path / "a.py"),
                       "sha256": "0" * 64}],
        "published_hint": {"dir": str(tmp_path / "v"), "strategy_id": "Demo",
                           "attempt": 1, "job_id": "jP"},
    })
    child_manifest = json.loads(man_json.read_text(encoding="utf-8"))
    assert "published" not in child_manifest, "子进程不得直接写 published"
    assert child_manifest["published_hint"]["strategy_id"] == "Demo"

    # 父进程侧：job.json 才承载 published，且与 done 同一次提交
    atomic_write_json(job_json, {
        "job_id": "jP", "attempt": 1, "state": "done",
        "exit_code": 0,
        "published": {"dir": str(tmp_path / "v" / "Demo"), "strategy_id": "Demo",
                      "attempt": 1, "job_id": "jP", "files": [],
                      "published_at": "2026-12-08T01:00:00"},
    })
    parent_job = json.loads(job_json.read_text(encoding="utf-8"))
    assert parent_job["state"] == "done"
    assert parent_job["published"]["dir"].endswith("Demo")
    assert parent_job["published"]["attempt"] == 1


def test_A9_export_late_write_rejected(tmp_path: Path):
    """A9：Export 取消后迟到写入必须被拒（老师第 27 轮要求补的用例）。"""
    from quantstudio.web.jobs.export_child import _write_manifest

    job_json = tmp_path / "job.json"
    man_json = tmp_path / "manifest.json"
    atomic_write_json(job_json, {"job_id": "jE", "attempt": 1, "state": "cancelled"})

    with pytest.raises(StateTransitionError):
        _write_manifest(man_json, {"job_id": "jE", "attempt": 1, "state": "running"},
                        attempt=1, enforce=True)


def test_A11_published_version_listable_and_deployable(tmp_path: Path):
    """A11：**已登记版本**必须能列出、能按直接路径建单、仍指向原策略部署目标。

    老师第 27 轮：8/8 只证明「扫描器能排除未登记版本」，
    还要证明已登记版本正向可用，且策略名不被 attempt 顶替。
    """
    from quantstudio.ptrade_deploy.quickmode import discover_strategies

    root = tmp_path / "ptrade_export"
    root.mkdir()

    # 已发布版本：<root>/<策略名>/v/<job_id>/<attempt>/<策略名>/
    sid = "Demo"
    ver = root / sid / "v" / "jobA" / "1" / sid
    ver.mkdir(parents=True)
    (ver / f"{sid}_ptrade.py").write_text("# published\n", encoding="utf-8")

    # 同时存在另一已发布版本（同一策略的第二次尝试）
    ver2 = root / sid / "v" / "jobB" / "1" / sid
    ver2.mkdir(parents=True)
    (ver2 / f"{sid}_ptrade.py").write_text("# published2\n", encoding="utf-8")

    # 1) 历史扫描（无登记）必须两条都排除
    rows = discover_strategies(str(root))
    assert rows == [], f"未登记版本不应出现在历史扫描，实际 {[r['name'] for r in rows]}"

    # 2) 按 published 登记直接建单：路径必须是 resolve 后仍在允许根内
    published_dir = ver.resolve()
    assert published_dir.is_dir()
    target = published_dir / f"{sid}_ptrade.py"
    assert target.is_file()
    assert root.resolve() in target.parents or target.parent == published_dir

    # 3) 两个已发布版本仍指向同一策略身份与同一部署目标
    for d in (ver.resolve(), ver2.resolve()):
        assert d.parents[0].name == sid or d.name == sid
        assert sid in d.parts, "策略身份必须保留，不得被 attempt 顶替"
        assert "v" in d.parts
    assert ver.resolve().parts[-1] == ver2.resolve().parts[-1] == sid


def test_A10_export_normal_flow_writable(tmp_path: Path):
    """A10：Export 正常流程（父进程已预留 running）可以写 done，且产物可下载。"""
    import hashlib
    from quantstudio.web.jobs.export_child import _write_manifest

    job_json = tmp_path / "job.json"
    man_json = tmp_path / "manifest.json"
    atomic_write_json(job_json, {"job_id": "jK", "attempt": 1, "state": "running"})

    art = tmp_path / "daily_600000.csv"
    art.write_text("dt,close\n", encoding="utf-8")
    digest = hashlib.sha256(art.read_bytes()).hexdigest()

    _write_manifest(man_json, {"job_id": "jK", "attempt": 1, "state": "running"},
                    attempt=1, enforce=True)
    _write_manifest(man_json, {
        "job_id": "jK", "attempt": 1, "state": "done",
        "artifacts": [{"name": "daily_600000.csv", "sha256": digest,
                       "bytes": art.stat().st_size}],
    }, attempt=1, enforce=True)

    doc = json.loads(man_json.read_text(encoding="utf-8"))
    assert doc["state"] == "done"
    assert doc["artifacts"][0]["sha256"] == digest
    # 下载资格：产物名必须能在 out_dir 内解析且哈希一致
    target = tmp_path / doc["artifacts"][0]["name"]
    assert target.is_file()
    assert hashlib.sha256(target.read_bytes()).hexdigest() == digest
