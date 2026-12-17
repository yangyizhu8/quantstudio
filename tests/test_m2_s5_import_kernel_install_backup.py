# -*- coding: utf-8 -*-
"""RFP-M2-006 (M2-S5 / OI-04 / T6): import_kernel 安装模式预存文件备份测试（T6-V1..T6-V6）。"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from quantstudio.delivery import import_kernel as I
from quantstudio.delivery import journal as J
from quantstudio.delivery import manifest as M
from quantstudio.delivery import probe as P
from quantstudio.delivery.constants import Exit
from tests.fixtures.delivery import Env, build_aux_db


def _setup_client_env(tmp_path: Path, monkeypatch, mode: str, *, disk_free: int = 10**12):
    server = Env(tmp_path / "server", monkeypatch)
    bundle = server.make_package()
    client = server.make_client(mode)
    monkeypatch.setattr("quantstudio._paths.DATA_ROOT", client, raising=False)
    monkeypatch.setattr(I, "_acquire_lock", lambda **kw: {"task_id": "m2-s5-test"})
    monkeypatch.setattr(I, "_release_lock", lambda: None)
    monkeypatch.setattr(P, "daemon_running", lambda *a, **k: P.DaemonState(False, {}))
    monkeypatch.setattr(P, "write_lock_holder", lambda *a, **k: None)
    monkeypatch.setattr(P, "disk_free_bytes", lambda *a, **k: disk_free)
    return server, bundle, client


def _run_import(client: Path, bundle: Path, config_root: Path, **kwargs):
    return I.import_bundle(
        import_dir=bundle.parent,
        config_dir=config_root,
        data_root=client,
        **kwargs,
    )


def test_t6_v1_pure_empty_install_keeps_zero_backup(tmp_path: Path, monkeypatch):
    """T6-V1: 纯空安装（无任何 WHITELIST 预存件，含 snapshots/.gitkeep/README.md）不建空备份目录。"""
    server, bundle, client = _setup_client_env(tmp_path, monkeypatch, "install")
    for w in I.WHITELIST:
        assert not (client / w).exists()

    result = _run_import(client, bundle, server.config_root)

    assert result.ok is True, result.reasons
    assert result.mode == "install"
    assert result.exit_code == Exit.OK
    assert result.backup == {"dir": None, "bytes": 0, "method": "none"}
    assert list(client.glob("backup_import_*")) == []
    assert all(f["action"] == "created" for f in result.files)
    assert len(result.files) == 3
    for name in ("snapshots", ".gitkeep", "README.md"):
        assert (client / name).exists()


def test_t6_v2_install_with_preexisting_aux_backs_up_and_marks_replaced(tmp_path: Path, monkeypatch):
    """T6-V2: 安装模式含预存 qfq_aux.db（成功路径）执行备份并标记 replaced/created。"""
    server, bundle, client = _setup_client_env(tmp_path, monkeypatch, "install")
    pre_aux = client / "qfq_aux.db"
    build_aux_db(pre_aux, rows=3)
    pre_aux.write_bytes(pre_aux.read_bytes() + b"\n--preexisting-aux-tag--")
    before_sha = M.sha256_path(pre_aux)

    result = _run_import(client, bundle, server.config_root)

    assert result.ok is True, result.reasons
    assert result.mode == "install"
    assert result.exit_code == Exit.OK
    assert result.backup["dir"] is not None
    backup_dir = Path(result.backup["dir"])
    assert backup_dir.is_dir()
    assert (backup_dir / I.RESTORE_README_NAME).is_file()
    assert (backup_dir / "qfq_aux.db").is_file()
    assert M.sha256_path(backup_dir / "qfq_aux.db") == before_sha
    assert not (backup_dir / "quantstudio.db").exists()

    actions = {f["name"]: f["action"] for f in result.files}
    assert actions["qfq_aux.db"] == "replaced"
    assert actions["quantstudio.db"] == "created"
    assert actions["qfq_aux_mcp_gen1.db"] == "created"

    manifest_files = {
        f["path"]: f["sha256"]
        for f in json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))["files"]
    }
    assert M.sha256_path(client / "quantstudio.db") == manifest_files["quantstudio.db"]
    assert M.sha256_path(client / "qfq_aux.db") == manifest_files["qfq_aux.db"]


def test_t6_v3_install_with_preexisting_aux_rollback_restores_original(tmp_path: Path, monkeypatch):
    """T6-V3: 安装模式含预存 qfq_aux.db 在覆盖失败后回滚，逐字节还原原件并清理新建库。"""
    server, bundle, client = _setup_client_env(tmp_path, monkeypatch, "install")
    pre_aux = client / "qfq_aux.db"
    build_aux_db(pre_aux, rows=2)
    pre_aux.write_bytes(pre_aux.read_bytes() + b"\n--preexisting-aux-rollback-guard--")
    before_sha = M.sha256_path(pre_aux)

    def _boom(replaced_count: int) -> None:
        if replaced_count == 1:
            raise RuntimeError("injected overwrite failure after first replace")

    monkeypatch.setattr(I, "_hook_after_replace", _boom)

    result = _run_import(client, bundle, server.config_root)

    assert result.ok is False
    assert result.exit_code == Exit.ROLLED_BACK
    assert result.rollback_ok is True
    assert pre_aux.is_file(), "预存 qfq_aux.db 在回滚后必须被恢复而非删除"
    assert M.sha256_path(pre_aux) == before_sha
    assert not (client / "quantstudio.db").exists(), "本次新建的 quantstudio.db 必须已被清理"
    assert not (client / "qfq_aux_mcp_gen1.db").exists()
    assert not J.journal_path(client).exists()


def test_t6_v4_update_and_repair_modes_unchanged(tmp_path: Path, monkeypatch):
    """T6-V4: update 与 repair 既有路径回归无退化。"""
    server_u, bundle_u, client_u = _setup_client_env(tmp_path / "u", monkeypatch, "update")
    res_u = _run_import(client_u, bundle_u, server_u.config_root)
    assert res_u.ok is True, res_u.reasons
    assert res_u.mode == "update"
    assert res_u.backup["dir"] is not None
    actions_u = {f["name"]: f["action"] for f in res_u.files}
    assert actions_u["quantstudio.db"] == "replaced"
    assert actions_u["qfq_aux.db"] == "replaced"
    assert actions_u["qfq_aux_mcp_gen1.db"] == "created"

    server_r, bundle_r, client_r = _setup_client_env(tmp_path / "r", monkeypatch, "repair")
    res_r = _run_import(client_r, bundle_r, server_r.config_root)
    assert res_r.ok is True, res_r.reasons
    assert res_r.mode == "repair"
    assert res_r.forensic is not None
    assert (Path(res_r.backup["dir"]) / "quantstudio.db").exists()


def test_t6_v5_dry_run_with_preexisting_makes_no_backup_or_write(tmp_path: Path, monkeypatch):
    """T6-V5: dry_run=True 含预存 qfq_aux.db 时零建备份目录、零改动原件。"""
    server, bundle, client = _setup_client_env(tmp_path, monkeypatch, "install")
    pre_aux = client / "qfq_aux.db"
    build_aux_db(pre_aux, rows=1)
    before_sha = M.sha256_path(pre_aux)

    result = _run_import(client, bundle, server.config_root, dry_run=True)

    assert result.ok is True, result.reasons
    assert result.mode == "install"
    assert result.reverify == {"dry_run": True}
    assert list(client.glob("backup_import_*")) == []
    assert M.sha256_path(pre_aux) == before_sha
    assert not (client / "quantstudio.db").exists()


def test_t6_v6_same_volume_inode_collision_and_cross_volume_space_stub(tmp_path: Path, monkeypatch):
    """T6-V6: 安装模式同卷 inode 保留 + REG-J3-07 同秒防撞 + C6 跨卷空间公式桩测。"""
    # 1) 同卷 inode 保护 + 同秒连续两次带预存件安装防撞
    server, bundle, client = _setup_client_env(tmp_path / "same_vol", monkeypatch, "install")
    pre_aux = client / "qfq_aux.db"
    build_aux_db(pre_aux, rows=2)
    ino_before = pre_aux.stat().st_ino
    monkeypatch.setattr(I, "_now", lambda: datetime(2026, 12, 17, 3, 15, 0))

    res1 = _run_import(client, bundle, server.config_root)
    assert res1.ok is True, res1.reasons
    assert res1.backup["method"] == "rename"
    bdir1 = Path(res1.backup["dir"])
    assert bdir1.name == "backup_import_20261217_031500"
    assert (bdir1 / "qfq_aux.db").stat().st_ino == ino_before

    # 删掉 quantstudio.db 使第二次仍为 install 模式且保留 qfq_aux.db，同秒再次导入触发 _1 防撞
    (client / "quantstudio.db").unlink()
    res2 = _run_import(client, bundle, server.config_root)
    assert res2.ok is True, res2.reasons
    bdir2 = Path(res2.backup["dir"])
    assert bdir2.name == "backup_import_20261217_031500_1"
    assert (bdir1 / "qfq_aux.db").is_file()
    assert (bdir2 / "qfq_aux.db").is_file()

    # 2) C6：monkeypatch 将 P.same_volume 桩置为 False，验证跨卷分支正确计入 preexisting_bytes
    bundle_bytes = sum(
        int(f["bytes"])
        for f in json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))["files"]
    )
    server_c, bundle_c, client_c = _setup_client_env(tmp_path / "cross_vol", monkeypatch, "install")
    pre_aux_c = client_c / "qfq_aux.db"
    build_aux_db(pre_aux_c, rows=4)
    pre_aux_c.write_bytes(pre_aux_c.read_bytes() + os.urandom(4096))
    preexisting_bytes = pre_aux_c.stat().st_size

    captured_calls: list[dict[str, object]] = []
    orig_req = P.required_import_bytes

    def _spy_required(b_bytes: int, *, same_volume: bool, backup_bytes: int = 0) -> int:
        captured_calls.append(
            {
                "bundle_bytes": b_bytes,
                "same_volume": same_volume,
                "backup_bytes": backup_bytes,
            }
        )
        return orig_req(b_bytes, same_volume=same_volume, backup_bytes=backup_bytes)

    monkeypatch.setattr(P, "same_volume", lambda *a, **k: False)
    monkeypatch.setattr(P, "required_import_bytes", _spy_required)
    same_vol_only_need = orig_req(bundle_bytes, same_volume=True, backup_bytes=0)
    # 故意把可用空间设在「纯同卷门槛」之上、「含跨卷 preexisting_bytes 门槛」之下
    monkeypatch.setattr(P, "disk_free_bytes", lambda *a, **k: same_vol_only_need + 1024)

    res_cross = _run_import(client_c, bundle_c, server_c.config_root)
    assert res_cross.ok is False
    assert res_cross.exit_code == Exit.REFUSED
    assert len(captured_calls) == 1
    assert captured_calls[0]["same_volume"] is False
    assert captured_calls[0]["backup_bytes"] == preexisting_bytes
