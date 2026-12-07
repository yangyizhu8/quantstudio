"""P4 verify-only 操作面契约测试。

设计正本：`P4-IMPL-PLAN-v1.md`（v2）

覆盖：
- 六条端点状态码矩阵
- 围栏（相对路径/符号链接/越根/不存在/可信根空 ⇒ fail-closed 且不建作业）
- 包目录二次断言
- 报告结构 + scrub
- 运行时写入白名单（不留写在交付目录内）
- 取消语义（未确认退出不谎报停止）
- 输入不变性（验证前后包目录逐字节一致）

不启真实服务、不碰生产库。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from quantstudio.web.services import delivery_svc as svc


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def snapshot_tree(root: Path) -> dict[str, str]:
    """递归 size/SHA 快照，用于输入不变性断言。"""
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = _sha(p)
    return out


@pytest.fixture
def root(tmp_path, monkeypatch):
    trusted = tmp_path / "trusted"
    trusted.mkdir()
    monkeypatch.setenv(svc.ROOTS_ENV, str(trusted))
    jobs = tmp_path / "jobs"
    return {"trusted": trusted, "jobs": jobs, "tmp": tmp_path}


def mk_bundle(trusted: Path, name="pkg") -> Path:
    pkg = trusted / name
    pkg.mkdir()
    (pkg / "manifest.json").write_text('{"version": 1}', encoding="utf-8")
    (pkg / "quantstudio.db").write_bytes(b"fake-db")
    return pkg


def mk_mgr(root) -> svc.DeliveryManager:
    return svc.DeliveryManager(root["jobs"], spawn=lambda *a, **k: None)


# ---------------------------------------------------------------------------
# 围栏
# ---------------------------------------------------------------------------

def test_roots_not_configured_fails_closed(root, monkeypatch):
    monkeypatch.delenv(svc.ROOTS_ENV, raising=False)
    with pytest.raises(svc.DeliveryError) as ei:
        svc.fence_input(str(root["trusted"] / "x"))
    assert ei.value.code == "PATH_ARBITRARY_TARGET"
    assert ei.value.status == 403
    assert ei.value.detail.get("reason_code") == "ROOTS_NOT_CONFIGURED"


def test_relative_path_rejected(root):
    with pytest.raises(svc.DeliveryError) as ei:
        svc.fence_input("pkg")
    assert ei.value.code == "PATH_OUTSIDE_ALLOWED"


def test_outside_root_rejected(root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(svc.DeliveryError) as ei:
        svc.fence_input(str(outside))
    assert ei.value.code == "PATH_OUTSIDE_ALLOWED"
    assert ei.value.status == 403


def test_missing_dir_rejected(root):
    with pytest.raises(svc.DeliveryError) as ei:
        svc.fence_input(str(root["trusted"] / "nope"))
    assert ei.value.code == "PATH_NOT_FOUND"
    assert ei.value.status == 404


def test_symlink_escape_rejected(root, tmp_path):
    """符号链接分量即判逃逸（不跟随到根外）。"""
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root["trusted"] / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("本机不允许创建符号链接")
    with pytest.raises(svc.DeliveryError) as ei:
        svc.fence_input(str(link))
    assert ei.value.code == "PATH_SYMLINK_ESCAPE"


def test_start_fails_closed_without_roots_and_creates_no_job(root, monkeypatch):
    """可信根为空 ⇒ 拒绝且**不建作业目录**。"""
    monkeypatch.delenv(svc.ROOTS_ENV, raising=False)
    mgr = mk_mgr(root)
    before = list(mgr.root.iterdir())
    with pytest.raises(svc.DeliveryError):
        mgr.start(str(root["trusted"] / "pkg"))
    after = list(mgr.root.iterdir())
    assert after == before, "拒绝时不得创建作业目录"


# ---------------------------------------------------------------------------
# 包定位与二次断言
# ---------------------------------------------------------------------------

def test_locate_package_direct(root):
    pkg = mk_bundle(root["trusted"])
    assert svc.locate_package(pkg) == pkg


def test_locate_package_single_child(root):
    outer = root["trusted"] / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    (inner / "manifest.json").write_text("{}", encoding="utf-8")
    assert svc.locate_package(outer) == inner


def test_locate_package_ambiguous_rejected(root):
    outer = root["trusted"] / "outer"
    for n in ("a", "b"):
        d = outer / n
        d.mkdir(parents=True)
        (d / "manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(svc.DeliveryError) as ei:
        svc.locate_package(outer)
    assert ei.value.status == 404


def test_start_records_both_requested_and_package_dir(root):
    outer = root["trusted"] / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    (inner / "manifest.json").write_text("{}", encoding="utf-8")
    mgr = mk_mgr(root)
    out = mgr.start(str(outer))
    doc = mgr.status(out["job_id"])
    assert Path(doc["requested_dir"]) == outer
    assert Path(doc["package_dir"]) == inner
    assert doc["requested_dir"] != doc["package_dir"]


# ---------------------------------------------------------------------------
# 端点面（服务层）
# ---------------------------------------------------------------------------

def test_info_reports_unavailable_without_roots(root, monkeypatch):
    monkeypatch.delenv(svc.ROOTS_ENV, raising=False)
    mgr = mk_mgr(root)
    info = mgr.info()
    assert info["verify_available"] is False
    assert info["reason_code"] == "ROOTS_NOT_CONFIGURED"
    assert info["trusted_root_count"] == 0


def test_info_does_not_disclose_absolute_paths(root):
    mgr = mk_mgr(root)
    info = mgr.info()
    blob = json.dumps(info, ensure_ascii=False)
    assert str(root["trusted"]) not in blob, "不得披露可信根绝对路径"
    assert info["trusted_root_count"] == 1


def test_status_unknown_job_404(root):
    mgr = mk_mgr(root)
    with pytest.raises(svc.DeliveryError) as ei:
        mgr.status("nosuchjob0001")
    assert ei.value.status == 404


def test_status_invalid_job_id_422(root):
    mgr = mk_mgr(root)
    with pytest.raises(svc.DeliveryError) as ei:
        mgr.status("../evil")
    assert ei.value.status == 422


def test_report_not_finished_409(root, monkeypatch):
    mgr = mk_mgr(root)
    out = mgr.start(str(mk_bundle(root["trusted"])))
    with pytest.raises(svc.DeliveryError) as ei:
        mgr.report(out["job_id"])
    assert ei.value.status == 409
    assert ei.value.detail.get("reason") == "NOT_FINISHED"


def test_report_available_after_child_writes(root):
    mgr = mk_mgr(root)
    out = mgr.start(str(mk_bundle(root["trusted"])))
    jd = mgr._job_dir(out["job_id"])
    (jd / "report.json").write_text(
        json.dumps({"ok": True, "db": {"tables": 3}, "token": "SECRET-SHOULD-SCRUB"},
                   ensure_ascii=False), encoding="utf-8")
    doc = mgr._read(out["job_id"])
    doc["state"] = "done"
    mgr._write(out["job_id"], doc)
    body = mgr.report(out["job_id"])
    assert body["ok"] is True
    assert body["db"]["tables"] == 3
    assert body["token"] == "***", "敏感键必须落盘前 scrub"


def test_report_download_hash_matches_bytes(root):
    mgr = mk_mgr(root)
    out = mgr.start(str(mk_bundle(root["trusted"])))
    jd = mgr._job_dir(out["job_id"])
    (jd / "report.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    doc = mgr._read(out["job_id"])
    doc["state"] = "done"
    mgr._write(out["job_id"], doc)
    data, sha = mgr.report_bytes(out["job_id"])
    assert hashlib.sha256(data).hexdigest() == sha, "摘要必须对应实际发送字节"


# ---------------------------------------------------------------------------
# 取消语义（B4）
# ---------------------------------------------------------------------------

def test_cancel_terminal_job_409(root):
    mgr = mk_mgr(root)
    out = mgr.start(str(mk_bundle(root["trusted"])))
    jd = mgr._job_dir(out["job_id"])
    doc = mgr._read(out["job_id"])
    doc["state"] = "done"
    mgr._write(out["job_id"], doc)
    with pytest.raises(svc.DeliveryError) as ei:
        mgr.cancel(out["job_id"])
    assert ei.value.detail.get("reason") == "ALREADY_TERMINAL"


def test_cancel_records_exit_confirmation(root):
    mgr = mk_mgr(root)
    out = mgr.start(str(mk_bundle(root["trusted"])))
    doc = mgr.cancel(out["job_id"])
    assert doc["state"] == "cancelled"
    assert doc["intent"] == "cancel"
    assert doc["exit_confirmed"] is True, "无子进程时可确认退出"


def test_cancel_does_not_lie_when_kill_ineffective(root):
    """kill 也无效时 exit_confirmed 必须为 False（不得谎报停止）。"""
    import subprocess

    class HangProc:
        returncode = None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("x", timeout or 0)

        def poll(self):
            return None

    mgr = svc.DeliveryManager(root["jobs"])
    out = mgr.start(str(mk_bundle(root["trusted"])))
    mgr._procs[out["job_id"]] = HangProc()
    doc = mgr.cancel(out["job_id"])
    assert doc["exit_confirmed"] is False
    assert doc["state"] == "cancelled"


# ---------------------------------------------------------------------------
# 运行时写入白名单（B3）与输入不变性（B1）
# ---------------------------------------------------------------------------

def test_no_write_outside_job_namespace(root):
    """作业只写 jobs_dir/delivery_verify/，不碰交付包。"""
    pkg = mk_bundle(root["trusted"])
    before = snapshot_tree(pkg)
    mgr = mk_mgr(root)
    out = mgr.start(str(pkg))
    mgr.status(out["job_id"])
    after = snapshot_tree(pkg)
    assert after == before, "交付包必须逐字节不变（B1）"
    assert mgr.root.name == svc.NAMESPACE
    assert list(mgr.root.iterdir()), "作业应落在 delivery_verify/ 命名空间"


def test_jobs_never_written_into_package_dir(root):
    pkg = mk_bundle(root["trusted"])
    mgr = mk_mgr(root)
    out = mgr.start(str(pkg))
    leaks = [p.name for p in pkg.iterdir()
             if p.name in ("job.json", "report.json", "child.log", "locks")]
    assert leaks == [], f"不得把作业文件写进交付包：{leaks}"


# ---------------------------------------------------------------------------
# scrub（敏感字段）
# ---------------------------------------------------------------------------

def test_scrub_masks_sensitive_keys():
    obj = {"token": "x", "API_KEY": "y", "nested": {"password": "z"},
           "ok": True, "db": {"tables": 3}}
    out = svc.scrub_report(obj)
    assert out["token"] == "***"
    assert out["API_KEY"] == "***"
    assert out["nested"]["password"] == "***"
    assert out["ok"] is True
    assert out["db"]["tables"] == 3


def test_scrub_masks_username_in_absolute_path():
    out = svc.scrub_report({"p": "C:/Users/alice/proj/pkg/manifest.json"})
    assert "alice" not in out["p"]
    assert out["p"].endswith("/pkg/manifest.json"), "不得抹掉交付对象身份路径"


def test_scrub_preserves_package_relative_identity():
    """交付对象身份路径必须保留（parity 依赖它）。"""
    out = svc.scrub_report({"manifest_path": "quantstudio.db", "sha256": "a" * 64})
    assert out["manifest_path"] == "quantstudio.db"
