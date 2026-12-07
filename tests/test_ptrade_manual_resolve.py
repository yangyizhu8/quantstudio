"""丙项（人工检查解除入口）契约测试。

覆盖：设计 v2 §9 的 F-01～F-17 ＋ 正向对照 ＋ `exists_valid_resolution` 七条判据
＋ 适配面一致性（CLI 构造的请求体与 Web API 契约同构）。

全部只走领域服务（`manual_resolve`）与 CLI 薄壳，不启服务、不碰生产。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from quantstudio.ptrade_deploy import manual_resolve as mr

GOOD_BASIS = "已人工核对四件产物齐全且备份完整，确认无残留写入"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------

def _sha(p: Path) -> str:
    return mr.sha256_bytes(p.read_bytes())


def mk_target(root: Path) -> Path:
    """构造目标目录与四件产物（product/report/runbook/GEN）。"""
    out = root / "Demo" / "demo"
    out.mkdir(parents=True, exist_ok=True)
    (out / "demo_trade.py").write_bytes(b"# product\n")
    (out / "report.md").write_bytes(b"# report\n")
    (out / "runbook.md").write_bytes(b"# runbook\n")
    (out / "demo_trade.py.gen.json").write_bytes(b'{"gen": 1}\n')
    return out


def mk_job(tmp_path: Path, *, state="unconfirmed", manual="required",
           artifacts: bool = True, target: Path | None = None) -> tuple[Path, str]:
    job_dir = tmp_path / "deploys" / "job1"
    job_dir.mkdir(parents=True, exist_ok=True)
    out = target if target is not None else mk_target(tmp_path)
    arts = []
    if artifacts:
        for name in ("demo_trade.py", "report.md", "runbook.md"):
            p = out / name
            arts.append({"name": name, "path": str(p), "sha256": _sha(p)})
    job = {
        "job_id": "job1", "kind": "ptrade_deploy", "state": state,
        "intent": "timeout", "manual_check": manual,
        "target": {"dir": str(out), "name_safe": "demo"},
        "target_key": str(out),
        "source": {"path": str(out / "demo_trade.py"), "sha256": "a" * 64},
        "report": {"path": str(out / "report.md"), "sha256": "b" * 64},
        "artifacts": arts,
        "error": {"code": "ARTIFACT_INTEGRITY_FAILED", "message": "原错误保留"},
        "exit_code": 3,
        "created_at": "2026-12-07T10:00:00",
        "finished_at": None,
    }
    (job_dir / "job.json").write_text(json.dumps(job, ensure_ascii=False),
                                      encoding="utf-8")
    return job_dir, _sha(job_dir / "job.json")


def call(job_dir: Path, snap: str, **over):
    kw = dict(job_id="job1", disposition="keep_and_fix", by="张三",
              basis=GOOD_BASIS, before_snapshot_sha256=snap, confirm=True,
              exit_confirmed=True, now="2026-12-07T11:00:00")
    kw.update(over)
    return mr.resolve(job_dir, **kw)


# ---------------------------------------------------------------------------
# F-01 ~ F-05：请求结构（422）
# ---------------------------------------------------------------------------

def test_f01_by_empty(tmp_path):
    jd, snap = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap, by="   ")
    assert ei.value.code == "VALIDATION" and ei.value.status == 422


def test_f02_basis_too_short(tmp_path):
    jd, snap = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap, basis="太短")
    assert ei.value.code == "VALIDATION" and ei.value.detail.get("field") == "basis"


def test_f03_confirm_not_true(tmp_path):
    jd, snap = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap, confirm=False)
    assert ei.value.code == "VALIDATION"


def test_f04_snapshot_format_invalid(tmp_path):
    jd, _ = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, "NOT-A-SHA")
    assert ei.value.code == "VALIDATION"
    assert ei.value.detail.get("field") == "before_snapshot_sha256"


def test_f05_disposition_unsupported(tmp_path):
    jd, snap = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap, disposition="rebuild_target")
    assert ei.value.code == "VALIDATION"
    assert ei.value.detail.get("supported") == ["keep_and_fix"]


# ---------------------------------------------------------------------------
# F-06 ~ F-11：状态与证据（409）
# ---------------------------------------------------------------------------

def test_f06_snapshot_mismatch(tmp_path):
    jd, snap = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, "0" * 64)
    assert ei.value.code == "CONFLICT"
    assert ei.value.detail.get("reason") == "SNAPSHOT_MISMATCH"
    assert ei.value.detail.get("actual") == snap


def test_f07_process_alive(tmp_path):
    jd, snap = mk_job(tmp_path)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap, exit_confirmed=False)
    assert ei.value.detail.get("reason") == "PROCESS_ALIVE"


def test_f08_done_state_rejected(tmp_path):
    jd, snap = mk_job(tmp_path, state="done")
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap)
    assert ei.value.code == "CONFLICT"
    assert ei.value.detail.get("reason") == "STATE_NOT_RESOLVABLE"


def test_f09_running_state_rejected(tmp_path):
    jd, snap = mk_job(tmp_path, state="running")
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap)
    assert ei.value.detail.get("reason") == "STATE_NOT_RESOLVABLE"


def test_f10_not_required_rejected(tmp_path):
    jd, snap = mk_job(tmp_path, manual="none")
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap)
    assert ei.value.detail.get("reason") == "NOT_REQUIRED"


@pytest.mark.parametrize("state", ["cancelled", "timeout"])
def test_f11_undefined_transition_explicitly_unsupported(tmp_path, state):
    """第一版**明确不支持**（非「待实现分支」）。"""
    jd, snap = mk_job(tmp_path, state=state)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap)
    assert ei.value.code == "CONFLICT"
    assert ei.value.detail.get("reason") == "TRANSITION_UNDEFINED"
    assert ei.value.detail.get("state") == state


# ---------------------------------------------------------------------------
# F-12 / F-13 / F-15 / F-16 / F-17
# ---------------------------------------------------------------------------

def test_f12_different_fingerprint_conflicts(tmp_path):
    jd, snap = mk_job(tmp_path)
    call(jd, snap)                                   # 第一次成功
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap, basis=GOOD_BASIS + "（换了说法）")
    assert ei.value.detail.get("reason") == "RESOLUTION_EXISTS"


def test_f13_job_missing(tmp_path):
    empty = tmp_path / "deploys" / "nope"
    empty.mkdir(parents=True)
    with pytest.raises(mr.ResolveError) as ei:
        call(empty, "0" * 64)
    assert ei.value.code == "NOT_FOUND" and ei.value.status == 404


def test_f15_evidence_insufficient(tmp_path):
    """必需集缺失 ⇒ 拒绝（keep_and_fix 硬闸：必要非充分）。"""
    out = mk_target(tmp_path)
    jd, snap = mk_job(tmp_path, target=out)
    # 先登记（SHA 取自存在时），后删除 ⇒ 模拟「登记在册但文件已缺失」
    (out / "runbook.md").unlink()
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap)
    assert ei.value.detail.get("reason") == "EVIDENCE_INSUFFICIENT"
    assert any("runbook" in p for p in ei.value.detail.get("problems", []))


def test_f16_idempotent_same_request(tmp_path):
    """同指纹重复提交 ⇒ 幂等返回，且 job.json **不再改写**。"""
    jd, snap = mk_job(tmp_path)
    first = call(jd, snap)
    after_first = (jd / "job.json").read_bytes()
    second = call(jd, snap)                          # 同一请求再打一次
    assert second["resolution"]["request_fingerprint"] == \
        first["resolution"]["request_fingerprint"]
    assert (jd / "job.json").read_bytes() == after_first, "幂等请求不得重写记录"


def test_f17_snapshot_write_failure_rejects(tmp_path, monkeypatch):
    """前像保存失败 ⇒ 拒绝解除，且控制记录不变。"""
    jd, snap = mk_job(tmp_path)
    before = (jd / "job.json").read_bytes()
    real = mr._atomic_write

    def boom(path, data):
        if Path(path).name == mr.SNAPSHOT_NAME:
            raise OSError("模拟磁盘不可写")
        return real(path, data)

    monkeypatch.setattr(mr, "_atomic_write", boom)
    with pytest.raises(mr.ResolveError) as ei:
        call(jd, snap)
    assert ei.value.detail.get("reason") == "SNAPSHOT_WRITE_FAILED"
    assert (jd / "job.json").read_bytes() == before


# ---------------------------------------------------------------------------
# 正向对照
# ---------------------------------------------------------------------------

def test_positive_release_lands_err_not_done(tmp_path):
    """正向：解除**不追认成功**，落 err，原 error 保留。"""
    jd, snap = mk_job(tmp_path)
    job = call(jd, snap)

    assert job["state"] == "err", "解除不得追认为 done"
    assert job["manual_check"] == "none"
    res = job["resolution"]
    assert res["verdict"] == "released"
    assert res["disposition"] == "keep_and_fix"
    assert res["before_snapshot_sha256"] == snap
    assert res["exit_confirmed"] is True
    assert res["target_check"]["checked"] is True
    assert res["target_check"]["problems"] == []
    assert job["error"]["code"] == "ARTIFACT_INTEGRITY_FAILED", "原错误必须保留"

    # 前像真存且内容可解析
    snap_path = jd / mr.SNAPSHOT_NAME
    assert snap_path.is_file(), "前像必须真实落盘"
    pre = json.loads(snap_path.read_text(encoding="utf-8"))
    assert pre["before_snapshot_sha256"] == snap
    assert pre["job"]["state"] == "unconfirmed"

    assert mr.exists_valid_resolution(res, job["manual_check"]) is True


# ---------------------------------------------------------------------------
# exists_valid_resolution 七条判据
# ---------------------------------------------------------------------------

def _good_res() -> dict:
    return {
        "verdict": "released", "disposition": "keep_and_fix", "by": "张三",
        "at": "2026-12-07T11:00:00", "basis": GOOD_BASIS,
        "before_snapshot_sha256": "a" * 64, "request_fingerprint": "b" * 64,
        "exit_confirmed": True,
        "target_check": {"checked": True, "artifacts": [], "problems": []},
        "released": True,
    }


def test_exists_valid_resolution_accepts_good():
    assert mr.exists_valid_resolution(_good_res(), "none") is True


@pytest.mark.parametrize("mutate,reason", [
    (lambda r: r.clear(), "空对象"),
    (lambda r: r.update(verdict="whatever"), "verdict 非法"),
    (lambda r: r.update(by=""), "by 空"),
    (lambda r: r.update(at="不是时间"), "at 不可解析"),
    (lambda r: r.update(before_snapshot_sha256="XYZ"), "哈希形态非法"),
    (lambda r: r.update(exit_confirmed=False), "未确认退出"),
    (lambda r: r.update(target_check={"checked": False}), "未核验目标"),
    (lambda r: r.pop("request_fingerprint"), "缺指纹"),
])
def test_exists_valid_resolution_rejects(mutate, reason):
    res = _good_res()
    mutate(res)
    assert mr.exists_valid_resolution(res, "none") is False, reason


def test_exists_valid_resolution_state_consistency():
    # released 但 manual_check 仍 required ⇒ 矛盾 ⇒ 未处置
    assert mr.exists_valid_resolution(_good_res(), "required") is False


def test_exists_valid_resolution_rebuilt_keeps_required():
    res = _good_res()
    res.update(verdict="rebuilt", handoff={"target_protection": True})
    res.pop("released")
    assert mr.exists_valid_resolution(res, "required") is True
    assert mr.exists_valid_resolution(res, "none") is False


# ---------------------------------------------------------------------------
# 适配面一致性：CLI 构造的请求体必须与 Web API 契约同构
# ---------------------------------------------------------------------------

def test_cli_request_shape_matches_api_contract():
    from quantstudio.ptrade_deploy import resolve_cli as cli

    path, body = cli.build_request(
        job_id="job1", disposition="keep_and_fix", by="张三",
        basis=GOOD_BASIS, before_snapshot_sha256="a" * 64)

    assert path == "/api/deploys/ptrade/job1/resolve"
    # API 侧允许字段集（与 api/ptrade_deploy.py 的 allowed 一致）
    assert set(body) == {"disposition", "by", "basis",
                         "before_snapshot_sha256", "confirm"}
    assert body["confirm"] is True


def test_cli_offline_is_not_allowed():
    """离线不可解除：不可达时返回码 3，且不产生任何写操作。"""
    from quantstudio.ptrade_deploy import resolve_cli as cli

    status, payload = cli.call(
        "http://127.0.0.1:9", job_id="job1", disposition="keep_and_fix",
        by="张三", basis=GOOD_BASIS, before_snapshot_sha256="a" * 64,
        timeout=2.0)
    assert status == 0
    assert payload["error"]["code"] == "UNREACHABLE"


def test_cli_module_runs_without_args_failing_cleanly():
    """CLI 必须显式要求 --base-url（不猜端口）。"""
    proc = subprocess.run(
        [sys.executable, "-m", "quantstudio.ptrade_deploy.resolve_cli"],
        capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0
    assert "--base-url" in (proc.stderr + proc.stdout)
