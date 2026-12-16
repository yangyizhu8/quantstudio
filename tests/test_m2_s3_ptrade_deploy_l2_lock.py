# -*- coding: utf-8 -*-
"""RFP-M2-004 (M2-S3 / OI-03 / T5): ptrade_deploy_svc cross-process L2 lock & cancel ordering tests."""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from quantstudio.core.artifact_manifest import ManifestStore
from quantstudio.core.lock_scope import LockLevel, LockScope
from quantstudio.web.services import ptrade_deploy_svc as svc
from quantstudio.web.services.ptrade_deploy_svc import (
    PTradeDeployError,
    PTradeDeployManager,
)

GEN_TS_FRESH = "2099-01-01T00:00:00"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(Path(path).read_bytes())


def _mk_product(export_root: Path, sub: str = "demo", fname: str = "demo_ptrade.py",
                body: bytes | None = None) -> Path:
    d = export_root / sub
    d.mkdir(parents=True, exist_ok=True)
    p = d / fname
    p.write_bytes(body if body is not None else f"# ptrade sample {sub}/{fname}\n".encode("utf-8"))
    (d / f"{fname}.gen.json").write_text(
        json.dumps({"gen_ts": GEN_TS_FRESH}), encoding="utf-8"
    )
    return p


class ControllableProc:
    def __init__(self, pid: int = 999801, *, terminate_hook=None, kill_hook=None):
        self.pid = pid
        self.returncode = None
        self.terminate_calls = 0
        self.kill_calls = 0
        self._ev = threading.Event()
        self._terminate_hook = terminate_hook
        self._kill_hook = kill_hook

    def exit_with(self, rc: int) -> None:
        self.returncode = rc
        self._ev.set()

    def poll(self):
        return self.returncode if self._ev.is_set() else None

    def wait(self, timeout=None):
        if self._ev.wait(timeout):
            return self.returncode
        raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0)

    def terminate(self):
        self.terminate_calls += 1
        if callable(self._terminate_hook):
            self._terminate_hook(self)

    def kill(self):
        self.kill_calls += 1
        if callable(self._kill_hook):
            self._kill_hook(self)


def _setup_env(tmp_path: Path, monkeypatch, *, spawn=None, timeout: float = 999.0,
               confirm_window: float = 0.2, production_readonly: bool = False,
               lock_timeout: float = 10.0) -> dict:
    import inspect

    export_root = tmp_path / "products"
    demo_root = tmp_path / "Demo_account_Real_account"
    demo_root.mkdir(parents=True, exist_ok=True)
    product = _mk_product(export_root)
    monkeypatch.setattr(svc, "PTRADE_EXPORT", export_root, raising=True)
    monkeypatch.setattr(svc, "DEMO_ROOT", demo_root, raising=True)
    data_root = tmp_path / "data"
    kwargs = {
        "spawn": spawn or (lambda c, e: ControllableProc()),
        "timeout": timeout,
        "confirm_window": confirm_window,
        "production_readonly": production_readonly,
    }
    if "lock_timeout" in inspect.signature(PTradeDeployManager.__init__).parameters:
        kwargs["lock_timeout"] = lock_timeout
    mgr = PTradeDeployManager(data_root, **kwargs)
    return {
        "mgr": mgr,
        "product": product,
        "export_root": export_root,
        "demo_root": demo_root,
        "data_root": data_root,
    }


def _write_phase(job_dir: Path, job_id: str, phase: str) -> None:
    (job_dir / "phase.json").write_text(
        json.dumps({"job_id": job_id, "phase": phase, "at": "2026-12-16T00:00:00"}),
        encoding="utf-8",
    )


def _write_valid_target_and_manifest(job_dir: Path, demo_root: Path, job_id: str,
                                     *, sub: str = "demo", state: str = "done") -> list[dict]:
    out = demo_root / sub
    out.mkdir(parents=True, exist_ok=True)
    arts = []
    for fname, body in (
        (f"{sub}_trade.py", b"# trade\n"),
        ("report.md", b"# report\n"),
        ("runbook.md", b"# runbook\n"),
        (f"{sub}_trade.py.gen.json", b'{"gen_ts":"2099-01-01T00:00:00"}'),
    ):
        fp = out / fname
        fp.write_bytes(body)
        arts.append({"name": fp.name, "path": str(fp), "sha256": _sha256_bytes(body)})
    manifest_doc = {
        "manifest_version": 1,
        "job_id": job_id,
        "kind": "ptrade_deploy",
        "state": state,
        "stages": {f"P{i}": {"status": "PASS", "reason": None, "details": None} for i in range(7)},
        "artifacts": arts,
        "backup": None,
        "archive": None,
        "manual_check_path": None,
        "error": None if state == "done" else {"code": "DEPLOY_FAILED", "message": "err"},
    }
    (job_dir / "manifest.json").write_text(
        json.dumps(manifest_doc, ensure_ascii=False), encoding="utf-8"
    )
    return arts


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


# ---------------------------------------------------------------------------
# T5-01: LockScope per-job identity & same-thread reentrancy
# ---------------------------------------------------------------------------
def test_t5_01_lock_scope_identity_and_reentrant_same_thread(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch)
    mgr = ctx["mgr"]
    job = mgr.create(product_path=str(ctx["product"]))
    jid = job["job_id"]
    try:
        s1 = mgr._lock_scope_for(jid)
        s2 = mgr._lock_scope_for(jid)
        assert s1 is s2
        assert isinstance(s1, LockScope)

        with mgr._job_lock(jid):
            with mgr._job_lock(jid):
                assert s1.current_levels() == [int(LockLevel.L2)]
            assert s1.current_levels() == [int(LockLevel.L2)]
        assert s1.current_levels() == []

        store = ManifestStore(mgr._manifest_path(jid))
        assert s1.lock_root.resolve() == store.lock_scope.lock_root.resolve()
        assert mgr._job_lock_name(jid) == store._lock_name()
        with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=0.5):
            pass
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-02: Real OS cross-process FileLock mutual exclusion
# ---------------------------------------------------------------------------
def test_t5_02_cross_process_os_filelock_mutual_exclusion(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch)
    mgr = ctx["mgr"]
    job = mgr.create(product_path=str(ctx["product"]))
    jid = job["job_id"]
    manifest_path = mgr._manifest_path(jid)
    job_path = mgr._job_path(jid)
    ready_file = tmp_path / "child_ready.txt"
    observed_file = tmp_path / "child_observed.json"

    try:
        child_code = (
            "import json, time\n"
            "from pathlib import Path\n"
            "from quantstudio.core.artifact_manifest import ManifestStore\n"
            "from quantstudio.core.lock_scope import LockLevel\n"
            f"mpath = Path({str(manifest_path)!r})\n"
            f"jpath = Path({str(job_path)!r})\n"
            f"ready = Path({str(ready_file)!r})\n"
            f"obs = Path({str(observed_file)!r})\n"
            "store = ManifestStore(mpath)\n"
            "with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=5.0):\n"
            "    ready.write_text('held', encoding='utf-8')\n"
            "    time.sleep(0.55)\n"
            "    cur = json.loads(jpath.read_text(encoding='utf-8'))\n"
            "    obs.write_text(json.dumps({'mark_while_held': cur.get('probe_mark'), 'released_at': time.monotonic()}), encoding='utf-8')\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", child_code],
            cwd=str(Path(__file__).resolve().parents[1]),
        )
        deadline = time.monotonic() + 5.0
        while not ready_file.is_file():
            if time.monotonic() > deadline:
                child.kill()
                pytest.fail("child process never acquired L2 lock")
            time.sleep(0.02)

        t_start = time.monotonic()
        time.sleep(0.10)  # Ensure parent attempts _persist while child is holding lock
        updated = dict(job)
        updated["probe_mark"] = "parent_wrote"
        mgr._persist(updated)
        t_end = time.monotonic()

        rc = child.wait(timeout=5.0)
        assert rc == 0
        obs = json.loads(observed_file.read_text(encoding="utf-8"))
        assert obs["mark_while_held"] is None, "parent bypassed OS L2 lock while child held it"
        assert (t_end - t_start) >= 0.35
        assert json.loads(job_path.read_text(encoding="utf-8")).get("probe_mark") == "parent_wrote"
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-03: cancel() proc.wait() real window vs _finish() race
# ---------------------------------------------------------------------------
def test_t5_03_cancel_wait_window_vs_finish_race(tmp_path: Path, monkeypatch):
    observed: dict = {}

    def on_terminate(p):
        jd = observed["job_dir"]
        disk_before_wait = json.loads((jd / "job.json").read_text(encoding="utf-8"))
        observed["intent_when_terminating"] = disk_before_wait.get("intent")
        _write_phase(jd, observed["job_id"], "kernel_started")
        _write_valid_target_and_manifest(jd, observed["demo_root"], observed["job_id"], state="done")
        # Simulate _monitor/_finish racing during proc.wait() before exit_with()
        t = threading.Thread(
            target=lambda: observed["mgr"]._finish(dict(observed["job"]), 0),
            daemon=True,
        )
        t.start()
        t.join(timeout=3.0)
        disk_during_wait = json.loads((jd / "job.json").read_text(encoding="utf-8"))
        observed["state_after_racing_finish"] = disk_during_wait.get("state")
        p.exit_with(0)

    proc = ControllableProc(terminate_hook=on_terminate)
    ctx = _setup_env(tmp_path, monkeypatch, spawn=lambda c, e: proc)
    mgr = ctx["mgr"]
    try:
        job = mgr.create(product_path=str(ctx["product"]))
        jid = job["job_id"]
        jd = mgr._job_dir(jid)
        observed.update({
            "mgr": mgr,
            "job": job,
            "job_id": jid,
            "job_dir": jd,
            "demo_root": ctx["demo_root"],
        })

        res = mgr.cancel(jid)
        assert observed["intent_when_terminating"] == "cancel"
        assert observed["state_after_racing_finish"] != "done"
        assert res.get("intent") == "cancel"
        assert res.get("state") == "unconfirmed"
        assert res.get("manual_check") == "required"

        disk_final = json.loads((jd / "job.json").read_text(encoding="utf-8"))
        assert disk_final.get("state") != "done"
        assert disk_final.get("intent") == "cancel"
        events = _read_jsonl(jd / "late_completion.jsonl")
        assert events and events[0].get("rejected_by") == "reject_intent"
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-04: done already committed -> cancel() rejects 409 without terminate/kill
# ---------------------------------------------------------------------------
def test_t5_04_finish_done_first_rejects_cancel_without_signals(tmp_path: Path, monkeypatch):
    proc = ControllableProc()
    ctx = _setup_env(tmp_path, monkeypatch, spawn=lambda c, e: proc)
    mgr = ctx["mgr"]
    try:
        job = mgr.create(product_path=str(ctx["product"]))
        jid = job["job_id"]
        jd = mgr._job_dir(jid)
        _write_valid_target_and_manifest(jd, ctx["demo_root"], jid, state="done")
        mgr._finish(dict(job), 0)
        assert mgr.status(jid)["state"] == "done"

        with pytest.raises(PTradeDeployError) as exc:
            mgr.cancel(jid)
        assert exc.value.code == "CONFLICT"
        assert exc.value.status == 409
        assert proc.terminate_calls == 0
        assert proc.kill_calls == 0
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-05: attempt mismatch rejected and logged to late_completion.jsonl
# ---------------------------------------------------------------------------
def test_t5_05_attempt_mismatch_rejected_and_logged(tmp_path: Path, monkeypatch):
    proc = ControllableProc()
    ctx = _setup_env(tmp_path, monkeypatch, spawn=lambda c, e: proc)
    mgr = ctx["mgr"]
    try:
        job = mgr.create(product_path=str(ctx["product"]))
        jid = job["job_id"]
        jd = mgr._job_dir(jid)
        disk = json.loads((jd / "job.json").read_text(encoding="utf-8"))
        disk["attempt"] = 1
        (jd / "job.json").write_text(json.dumps(disk), encoding="utf-8")
        _write_valid_target_and_manifest(jd, ctx["demo_root"], jid, state="done")

        mgr._finish({**job, "attempt": 0}, 0)
        after = json.loads((jd / "job.json").read_text(encoding="utf-8"))
        assert after.get("state") == "running"
        assert after.get("attempt") == 1
        events = _read_jsonl(jd / "late_completion.jsonl")
        assert events and events[0].get("rejected_by") == "reject_attempt"
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-06a & T5-06b: P3-2 phase_guard fidelity + new unconfirmed _procs keep
# ---------------------------------------------------------------------------
def test_t5_06a_p3_2_phase_guard_fidelity(tmp_path: Path, monkeypatch):
    procs = [
        ControllableProc(pid=999811, terminate_hook=lambda p: p.exit_with(-15)),
        ControllableProc(pid=999812, terminate_hook=lambda p: p.exit_with(-15)),
        ControllableProc(pid=999813, terminate_hook=lambda p: p.exit_with(-15)),
    ]
    idx = {"i": 0}

    def spawn(_c, _e):
        p = procs[idx["i"]]
        idx["i"] += 1
        return p

    ctx = _setup_env(tmp_path, monkeypatch, spawn=spawn)
    mgr = ctx["mgr"]
    try:
        # 1. Early phase + confirmed exit -> cancelled + manual_check=none + popped
        p_early = _mk_product(ctx["export_root"], "early", "e_ptrade.py")
        j1 = mgr.create(product_path=str(p_early))
        _write_phase(mgr._job_dir(j1["job_id"]), j1["job_id"], "backup_done")
        r1 = mgr.cancel(j1["job_id"])
        assert r1["state"] == "cancelled"
        assert r1["manual_check"] == "none"
        assert j1["job_id"] not in mgr._procs

        # 2. Kernel phase + confirmed exit -> unconfirmed + manual_check=required
        p_kernel = _mk_product(ctx["export_root"], "kern", "k_ptrade.py")
        j2 = mgr.create(product_path=str(p_kernel))
        _write_phase(mgr._job_dir(j2["job_id"]), j2["job_id"], "kernel_started")
        r2 = mgr.cancel(j2["job_id"])
        assert r2["state"] == "unconfirmed"
        assert r2["manual_check"] == "required"

        # 3. Unknown (no phase.json) + confirmed exit -> unconfirmed + manual_check=required
        p_unk = _mk_product(ctx["export_root"], "unk", "u_ptrade.py")
        j3 = mgr.create(product_path=str(p_unk))
        r3 = mgr.cancel(j3["job_id"])
        assert r3["state"] == "unconfirmed"
        assert r3["manual_check"] == "required"
    finally:
        mgr.shutdown()


def test_t5_06b_unconfirmed_cancel_keeps_proc_handle(tmp_path: Path, monkeypatch):
    # terminate & kill both hang -> exit_code is None -> NEW behavior keeps _procs[job_id]
    proc = ControllableProc(pid=999814)
    ctx = _setup_env(tmp_path, monkeypatch, spawn=lambda c, e: proc, confirm_window=0.05)
    mgr = ctx["mgr"]
    try:
        job = mgr.create(product_path=str(ctx["product"]))
        jid = job["job_id"]
        _write_phase(mgr._job_dir(jid), jid, "started")
        res = mgr.cancel(jid)
        assert res["state"] == "unconfirmed"
        assert res["manual_check"] == "required"
        assert jid in mgr._procs
        assert mgr._procs[jid] is proc
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-07: _monitor() timeout three-phase + yields to concurrent cancel()
# ---------------------------------------------------------------------------
def test_t5_07_monitor_timeout_persists_intent_and_yields_to_cancel(tmp_path: Path, monkeypatch):
    # Case A: Normal timeout persists intent="timeout" BEFORE terminate/wait
    seen: dict = {}

    def on_term_a(p):
        disk = json.loads((seen["jd"] / "job.json").read_text(encoding="utf-8"))
        seen["intent_at_term"] = disk.get("intent")
        seen["ev"].set()
        p.exit_with(-9)

    proc_a = ControllableProc(pid=999821, terminate_hook=on_term_a)
    ctx_a = _setup_env(tmp_path / "a", monkeypatch, spawn=lambda c, e: proc_a,
                       timeout=0.15, confirm_window=0.1)
    mgr_a = ctx_a["mgr"]
    try:
        seen["ev"] = threading.Event()
        job_a = mgr_a.create(product_path=str(ctx_a["product"]))
        seen["jd"] = mgr_a._job_dir(job_a["job_id"])
        assert seen["ev"].wait(timeout=3.0)
        assert seen["intent_at_term"] == "timeout"
    finally:
        mgr_a.shutdown()

    # Case B: Cancel intent already on disk before _monitor hits deadline -> monitor yields
    proc_b = ControllableProc(pid=999822)
    ctx_b = _setup_env(tmp_path / "b", monkeypatch, spawn=lambda c, e: proc_b,
                       timeout=0.35, confirm_window=0.1)
    mgr_b = ctx_b["mgr"]
    try:
        job_b = mgr_b.create(product_path=str(ctx_b["product"]))
        jid_b = job_b["job_id"]
        jd_b = mgr_b._job_dir(jid_b)
        store_b = ManifestStore(mgr_b._manifest_path(jid_b))
        with store_b.lock_scope.hold(LockLevel.L2, store_b._lock_name(), timeout=3.0):
            disk_b = json.loads((jd_b / "job.json").read_text(encoding="utf-8"))
            disk_b["intent"] = "cancel"
            (jd_b / "job.json").write_text(json.dumps(disk_b), encoding="utf-8")
        time.sleep(0.55)
        after_b = json.loads((jd_b / "job.json").read_text(encoding="utf-8"))
        assert after_b.get("intent") == "cancel"
        assert proc_b.terminate_calls == 0
    finally:
        mgr_b.shutdown()


# ---------------------------------------------------------------------------
# T5-08: create() concurrent mutex + pid backfill preserves concurrent cancel
# ---------------------------------------------------------------------------
def test_t5_08_create_concurrent_conflict_and_pid_backfill_preserves_cancel(
    tmp_path: Path, monkeypatch
):
    # Subcase A: Two concurrent create() calls race on barrier -> 1 ok, 1 CONFLICT(409)
    ctx_a = _setup_env(tmp_path / "race", monkeypatch)
    mgr_a = ctx_a["mgr"]
    barrier = threading.Barrier(2)
    results = []
    errors = []

    def worker():
        barrier.wait(timeout=3.0)
        try:
            results.append(mgr_a.create(product_path=str(ctx_a["product"])))
        except PTradeDeployError as exc:
            errors.append(exc)

    try:
        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        assert len(results) == 1
        assert len(errors) == 1 and errors[0].code == "CONFLICT" and errors[0].status == 409
    finally:
        mgr_a.shutdown()

    # Subcase B: During spawn(), concurrent cancel marks disk; backfill must NOT wipe intent/state
    holder: dict = {}

    def spawn_with_race(cmd, env):
        # Extract --job-dir from cmd
        jd = Path(cmd[cmd.index("--job-dir") + 1])
        jpath = jd / "job.json"
        store = ManifestStore(jd / "manifest.json")
        with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=3.0):
            disk = json.loads(jpath.read_text(encoding="utf-8"))
            disk["intent"] = "cancel"
            disk["state"] = "unconfirmed"
            disk["manual_check"] = "required"
            jpath.write_text(json.dumps(disk), encoding="utf-8")
        return ControllableProc(pid=424242)

    ctx_b = _setup_env(tmp_path / "backfill", monkeypatch, spawn=spawn_with_race)
    mgr_b = ctx_b["mgr"]
    holder["mgr"] = mgr_b
    try:
        job = mgr_b.create(product_path=str(ctx_b["product"]))
        disk_after = json.loads((mgr_b._job_dir(job["job_id"]) / "job.json").read_text(encoding="utf-8"))
        assert disk_after["pid"] == 424242
        assert disk_after["intent"] == "cancel"
        assert disk_after["state"] == "unconfirmed"
        assert disk_after["manual_check"] == "required"
    finally:
        mgr_b.shutdown()


# ---------------------------------------------------------------------------
# T5-09: resolve() holds self._lock -> L2 and preserves pre-resolve snapshot
# ---------------------------------------------------------------------------
def test_t5_09_resolve_holds_l2_lock_and_preserves_contract(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch)
    mgr = ctx["mgr"]
    try:
        job = mgr.create(product_path=str(ctx["product"]))
        jid = job["job_id"]
        jd = mgr._job_dir(jid)
        arts = _write_valid_target_and_manifest(jd, ctx["demo_root"], jid, state="err")

        # Mark unconfirmed + manual_check=required + dead pid with create_time > 0 -> EXITED
        store = ManifestStore(mgr._manifest_path(jid))
        with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=3.0):
            disk = json.loads((jd / "job.json").read_text(encoding="utf-8"))
            disk.update({
                "state": "unconfirmed",
                "manual_check": "required",
                "error": "CANCELLED_UNCONFIRMED",
                "pid": 999899,
                "create_time": 1.0,
                "artifacts": arts,
            })
            (jd / "job.json").write_text(json.dumps(disk), encoding="utf-8")
            mgr._jobs[jid] = disk
            mgr._procs.pop(jid, None)

        before_sha = mgr.status(jid)["snapshot_sha256"]

        ext_ready = threading.Event()
        ext_release_at = {}

        def ext_holder():
            with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=5.0):
                ext_ready.set()
                time.sleep(0.30)
                ext_release_at["t"] = time.monotonic()

        t_ext = threading.Thread(target=ext_holder, daemon=True)
        t_ext.start()
        assert ext_ready.wait(timeout=3.0)

        t0 = time.monotonic()
        resolved = mgr.resolve(
            jid,
            disposition="keep_and_fix",
            by="reviewer",
            basis="verified target outputs are intact and safe",
            before_snapshot_sha256=before_sha,
            confirm=True,
        )
        t1 = time.monotonic()
        t_ext.join(timeout=3.0)

        assert (t1 - t0) >= 0.20
        assert (jd / "pre_resolve_snapshot.json").is_file()
        assert resolved["state"] == "err"
        assert resolved["manual_check"] == "none"
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-10: Multithread concurrent stress -> zero deadlock / LockOrderError
# ---------------------------------------------------------------------------
def test_t5_10_multithread_concurrent_stress_no_deadlock(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch, confirm_window=0.05)
    mgr = ctx["mgr"]
    exc_list: list[BaseException] = []
    lock = threading.Lock()

    try:
        jids = []
        for idx in range(4):
            prod = _mk_product(ctx["export_root"], f"s{idx}", f"s{idx}_ptrade.py")
            j = mgr.create(product_path=str(prod))
            jids.append(j["job_id"])
            _write_phase(mgr._job_dir(j["job_id"]), j["job_id"], "kernel_started")
            _write_valid_target_and_manifest(
                mgr._job_dir(j["job_id"]), ctx["demo_root"], j["job_id"], sub=f"s{idx}", state="done"
            )

        def stress_worker(jid: str, i: int):
            try:
                for _ in range(5):
                    mgr.status(jid)
                    if i % 2 == 0:
                        try:
                            mgr.cancel(jid)
                        except PTradeDeployError:
                            pass
                    else:
                        mgr._finish({"job_id": jid, "attempt": 0}, 0)
            except BaseException as exc:  # noqa: BLE001
                with lock:
                    exc_list.append(exc)

        threads = [
            threading.Thread(target=stress_worker, args=(jids[i % len(jids)], i))
            for i in range(12)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)
            assert not t.is_alive(), "stress thread deadlocked"
        assert not exc_list, f"unexpected stress errors: {exc_list!r}"
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-11: Legacy job without attempt field compatibility (C3)
# ---------------------------------------------------------------------------
def test_t5_11_legacy_job_without_attempt_compatibility(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch)
    mgr = ctx["mgr"]
    try:
        # 1. Legacy record (no attempt) with intent="cancel", passed attempt=0 -> still rejected by guard 4
        jd1 = mgr.deploys_dir / "leg01"
        jd1.mkdir(parents=True, exist_ok=True)
        (jd1 / "job.json").write_text(json.dumps({
            "job_id": "leg01", "kind": "ptrade_deploy", "state": "running", "intent": "cancel",
        }), encoding="utf-8")
        _write_valid_target_and_manifest(jd1, ctx["demo_root"], "leg01", sub="leg01", state="done")
        mgr._finish({"job_id": "leg01", "attempt": 0}, 0)
        assert json.loads((jd1 / "job.json").read_text(encoding="utf-8"))["state"] == "running"
        assert _read_jsonl(jd1 / "late_completion.jsonl")[0]["rejected_by"] == "reject_intent"

        # 2. Legacy record (no attempt) with intent="none", passed attempt=1 -> rejected by step 2
        jd2 = mgr.deploys_dir / "leg02"
        jd2.mkdir(parents=True, exist_ok=True)
        (jd2 / "job.json").write_text(json.dumps({
            "job_id": "leg02", "kind": "ptrade_deploy", "state": "running", "intent": "none",
        }), encoding="utf-8")
        _write_valid_target_and_manifest(jd2, ctx["demo_root"], "leg02", sub="leg02", state="done")
        mgr._finish({"job_id": "leg02", "attempt": 1}, 0)
        assert json.loads((jd2 / "job.json").read_text(encoding="utf-8"))["state"] == "running"
        assert _read_jsonl(jd2 / "late_completion.jsonl")[0]["rejected_by"] == "reject_attempt"

        # 3. Legacy record (no attempt) with state="running", intent="none", attempt=0 -> commits done
        jd3 = mgr.deploys_dir / "leg03"
        jd3.mkdir(parents=True, exist_ok=True)
        (jd3 / "job.json").write_text(json.dumps({
            "job_id": "leg03", "kind": "ptrade_deploy", "state": "running", "intent": "none",
        }), encoding="utf-8")
        _write_valid_target_and_manifest(jd3, ctx["demo_root"], "leg03", sub="leg03", state="done")
        mgr._finish({"job_id": "leg03", "attempt": 0}, 0)
        assert json.loads((jd3 / "job.json").read_text(encoding="utf-8"))["state"] == "done"
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-12: production_readonly=True zero writes & zero .manifest_locks (C4)
# ---------------------------------------------------------------------------
def test_t5_12_production_readonly_zero_writes_and_zero_lock_dirs(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch, production_readonly=True)
    mgr = ctx["mgr"]
    try:
        assert not mgr.deploy_dir.exists()
        mgr._recover()
        assert not mgr.deploy_dir.exists()

        with pytest.raises(PTradeDeployError) as exc_c:
            mgr.create(product_path=str(ctx["product"]))
        assert exc_c.value.status == 403 and exc_c.value.code == "FORBIDDEN"

        with pytest.raises(PTradeDeployError) as exc_x:
            mgr.cancel("job_ro_1")
        assert exc_x.value.status == 403 and exc_x.value.code == "FORBIDDEN"

        with pytest.raises(PTradeDeployError) as exc_r:
            mgr.resolve(
                "job_ro_1",
                disposition="keep_and_fix",
                by="op",
                basis="readonly should fail",
                before_snapshot_sha256="0" * 64,
                confirm=True,
            )
        assert exc_r.value.status == 403 and exc_r.value.code == "FORBIDDEN"

        with pytest.raises(PTradeDeployError) as exc_s:
            mgr.status("job_ro_1")
        assert exc_s.value.status == 404

        mgr._persist({"job_id": "job_ro_1", "state": "running"})
        assert not mgr.deploy_dir.exists()
        assert list(ctx["data_root"].rglob(".manifest_locks")) == []
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-13: _recover() holds job L2 lock and production_readonly early-returns
# ---------------------------------------------------------------------------
def test_t5_13_recover_holds_l2_lock_and_readonly_early_returns(tmp_path: Path, monkeypatch, caplog):
    export_root = tmp_path / "products"
    demo_root = tmp_path / "Demo_account_Real_account"
    demo_root.mkdir(parents=True, exist_ok=True)
    product = _mk_product(export_root)
    monkeypatch.setattr(svc, "PTRADE_EXPORT", export_root, raising=True)
    monkeypatch.setattr(svc, "DEMO_ROOT", demo_root, raising=True)

    data_root = tmp_path / "data"
    jid = "recjob01"
    jd = data_root / "web_agent_ptrade_deploy" / "deploys" / jid
    jd.mkdir(parents=True, exist_ok=True)
    (jd / "job.json").write_text(json.dumps({
        "job_id": jid,
        "kind": "ptrade_deploy",
        "state": "running",
        "intent": "none",
        "attempt": 0,
        "manual_check": "none",
        "pid": 999998,
        "create_time": 1.0,
        "params": {"product_path": str(product), "name": "demo"},
    }), encoding="utf-8")

    # 1. readonly manager must early-return without touching lock dir or job.json
    ro_mgr = PTradeDeployManager(data_root, production_readonly=True)
    ro_mgr.shutdown()
    assert not (jd / ".manifest_locks").exists()
    assert json.loads((jd / "job.json").read_text(encoding="utf-8"))["state"] == "running"

    # 2. rw manager _recover() must wait for external L2 lock before persisting recovery_pending
    store = ManifestStore(jd / "manifest.json")
    ext_ready = threading.Event()

    def hold_lock():
        with store.lock_scope.hold(LockLevel.L2, store._lock_name(), timeout=5.0):
            ext_ready.set()
            time.sleep(0.40)

    t = threading.Thread(target=hold_lock, daemon=True)
    t.start()
    assert ext_ready.wait(timeout=3.0)
    t0 = time.monotonic()
    mgr = PTradeDeployManager(data_root)
    t1 = time.monotonic()
    try:
        t.join(timeout=3.0)
        assert (t1 - t0) >= 0.25
        assert mgr.status(jid)["state"] == "recovery_pending"
    finally:
        mgr.shutdown()

    # 3. _recover() must catch LockTimeoutError per job, log warning, keep locked job intact, and still recover unlocked jobs
    data_root2 = tmp_path / "data_lock_timeout"
    jd_locked = data_root2 / "web_agent_ptrade_deploy" / "deploys" / "recjob_locked"
    jd_unlocked = data_root2 / "web_agent_ptrade_deploy" / "deploys" / "recjob_unlocked"
    jd_locked.mkdir(parents=True, exist_ok=True)
    jd_unlocked.mkdir(parents=True, exist_ok=True)
    for j_id, j_dir, p_id in (("recjob_locked", jd_locked, 999997), ("recjob_unlocked", jd_unlocked, 999996)):
        (j_dir / "job.json").write_text(json.dumps({
            "job_id": j_id,
            "kind": "ptrade_deploy",
            "state": "running",
            "intent": "none",
            "attempt": 0,
            "manual_check": "none",
            "pid": p_id,
            "create_time": 1.0,
            "params": {"product_path": str(product), "name": "demo"},
        }), encoding="utf-8")

    before_locked_bytes = (jd_locked / "job.json").read_bytes()
    store2 = ManifestStore(jd_locked / "manifest.json")
    ext2_ready = threading.Event()
    ext2_done = threading.Event()

    def hold_lock_long():
        with store2.lock_scope.hold(LockLevel.L2, store2._lock_name(), timeout=5.0):
            ext2_ready.set()
            ext2_done.wait(timeout=5.0)

    t2 = threading.Thread(target=hold_lock_long, daemon=True)
    t2.start()
    assert ext2_ready.wait(timeout=3.0)
    init_kw = {}
    if "lock_timeout" in inspect.signature(PTradeDeployManager.__init__).parameters:
        init_kw["lock_timeout"] = 0.15
    mgr2 = None
    try:
        with caplog.at_level(logging.WARNING):
            mgr2 = PTradeDeployManager(data_root2, **init_kw)
        assert (jd_locked / "job.json").read_bytes() == before_locked_bytes
        assert mgr2.status("recjob_unlocked")["state"] == "recovery_pending"
        assert any(
            "recjob_locked" in rec.getMessage() and "lock timeout" in rec.getMessage().lower()
            for rec in caplog.records
        )
    finally:
        ext2_done.set()
        t2.join(timeout=3.0)
        if mgr2 is not None:
            mgr2.shutdown()


# ---------------------------------------------------------------------------
# T5-14: Non-existent job_id creates no dir; orphan returns 409 & never rebuilds
# ---------------------------------------------------------------------------
def test_t5_14_cancel_missing_no_dir_and_orphan_409_no_rebuild(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch)
    mgr = ctx["mgr"]
    try:
        # 1. Missing valid-format job_id -> 404, zero directories created
        with pytest.raises(PTradeDeployError) as exc1:
            mgr.cancel("missing_job_01")
        assert exc1.value.status == 404 and exc1.value.code == "NOT_FOUND"
        assert not (mgr.deploys_dir / "missing_job_01").exists()

        # 2. Invalid format -> 404
        with pytest.raises(PTradeDeployError) as exc2:
            mgr.cancel("../bad_id")
        assert exc2.value.status == 404

        # 3. Orphan manifest-only dir (even if _procs has stale handle) -> 409 NOT_FOUND, no job.json
        orphan_dir = mgr.deploys_dir / "orphan01"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        (orphan_dir / "manifest.json").write_text(
            json.dumps({"manifest_version": 1, "job_id": "orphan01", "state": "running"}),
            encoding="utf-8",
        )
        mgr._procs["orphan01"] = ControllableProc()
        with pytest.raises(PTradeDeployError) as exc3:
            mgr.cancel("orphan01")
        assert exc3.value.status == 409 and exc3.value.code == "NOT_FOUND"
        assert not (orphan_dir / "job.json").exists()

        # 4. If job.json disappears during stage 2 wait(), stage 3 must NOT rebuild from memory
        def vanish_on_term(p):
            jpath = mgr._job_path(vanish_id)
            if jpath.exists():
                jpath.unlink()
            p.exit_with(0)

        ctx["mgr"]._default_spawn = lambda c, e: ControllableProc()
        mgr.spawn = lambda c, e: ControllableProc(terminate_hook=vanish_on_term)
        j_vanish = mgr.create(product_path=str(ctx["product"]))
        vanish_id = j_vanish["job_id"]
        with pytest.raises(PTradeDeployError) as exc4:
            mgr.cancel(vanish_id)
        assert exc4.value.status == 409
        assert not mgr._job_path(vanish_id).exists()
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# T5-15: L2 LockTimeoutError maps to HTTP 409 & background _finish logs without crash
# ---------------------------------------------------------------------------
def test_t5_15_l2_lock_timeout_maps_409_and_finish_preserves_disk(tmp_path: Path, monkeypatch):
    ctx = _setup_env(tmp_path, monkeypatch, lock_timeout=0.2)
    mgr = ctx["mgr"]
    try:
        job = mgr.create(product_path=str(ctx["product"]))
        jid = job["job_id"]
        jd = mgr._job_dir(jid)
        _write_valid_target_and_manifest(jd, ctx["demo_root"], jid, state="done")

        prod2 = _mk_product(ctx["export_root"], "res2", "res2_ptrade.py")
        job2 = mgr.create(product_path=str(prod2))
        jid2 = job2["job_id"]
        jd2 = mgr._job_dir(jid2)
        arts2 = _write_valid_target_and_manifest(jd2, ctx["demo_root"], jid2, sub="res2", state="err")
        d2 = json.loads((jd2 / "job.json").read_text(encoding="utf-8"))
        d2.update({
            "state": "unconfirmed",
            "manual_check": "required",
            "error": "CANCELLED_UNCONFIRMED",
            "pid": 999898,
            "create_time": 1.0,
            "artifacts": arts2,
        })
        (jd2 / "job.json").write_text(json.dumps(d2), encoding="utf-8")
        mgr._jobs[jid2] = d2
        mgr._procs.pop(jid2, None)
        snap_sha2 = mgr.status(jid2)["snapshot_sha256"]

        store1 = ManifestStore(mgr._manifest_path(jid))
        store2 = ManifestStore(mgr._manifest_path(jid2))
        ext_ready = threading.Event()
        ext_done = threading.Event()

        def blocker():
            with store1.lock_scope.hold(LockLevel.L2, store1._lock_name(), timeout=5.0):
                with store2.lock_scope.hold(LockLevel.L2, store2._lock_name(), timeout=5.0):
                    ext_ready.set()
                    ext_done.wait(timeout=5.0)

        t = threading.Thread(target=blocker, daemon=True)
        t.start()
        assert ext_ready.wait(timeout=3.0)
        try:
            before_bytes = (jd / "job.json").read_bytes()
            before_bytes2 = (jd2 / "job.json").read_bytes()

            with pytest.raises(PTradeDeployError) as exc_cancel:
                mgr.cancel(jid)
            assert exc_cancel.value.code == "LOCK_TIMEOUT"
            assert exc_cancel.value.status == 409
            assert (jd / "job.json").read_bytes() == before_bytes

            with pytest.raises(PTradeDeployError) as exc_res:
                mgr.resolve(
                    jid2,
                    disposition="keep_and_fix",
                    by="reviewer",
                    basis="testing lock timeout handling",
                    before_snapshot_sha256=snap_sha2,
                    confirm=True,
                )
            assert exc_res.value.code == "LOCK_TIMEOUT"
            assert exc_res.value.status == 409
            assert (jd2 / "job.json").read_bytes() == before_bytes2

            # Background _finish must catch LockTimeoutError cleanly, preserve job.json, and log event
            mgr._finish(dict(job), 0)
            assert (jd / "job.json").read_bytes() == before_bytes
            events = _read_jsonl(jd / "late_completion.jsonl")
            assert any(ev.get("rejected_by") == "lock_timeout" for ev in events)
        finally:
            ext_done.set()
            t.join(timeout=3.0)
    finally:
        mgr.shutdown()
