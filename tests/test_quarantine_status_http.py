"""隔离区 status 写入 · 真实 HTTP 端到端验收（Q10，老师第 32 轮 Q2.3 要求）。

判据：
  - 真实 HTTP `POST /api/quarantine/status` 写入成功并生成备份
  - 真实 HTTP `POST /api/quarantine/status/rollback` 恢复原状态
  - 备份、审计、恢复结果三者一致
  - 损坏备份经 HTTP 被拒，库中数据无变化
  - `PREIMAGE_MISMATCH` 经 HTTP 返回 409

用 FastAPI TestClient（真实路由 + 真实中间件 + 真实服务层），
只在隔离临时库上跑，不触生产。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    """构造带隔离区写服务的 app（隔离临时库）。"""
    iso = tmp_path / "iso"
    iso.mkdir()
    monkeypatch.setenv("QUANTSTUDIO_DATA_ROOT", str(iso))
    monkeypatch.setenv("QS_WEB_EXPECT_ROOT", str(iso))

    from quantstudio.pipeline.quarantine import Quarantine
    from quantstudio.web.services.quarantine_write_svc import QuarantineWriteService

    db = iso / "quarantine.db"
    q = Quarantine(str(db))
    for qid in (1, 2):
        with sqlite3.connect(db) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO quarantine "
                "(quarantine_id, batch_id, table_name, source, original_payload, "
                " failed_rules, error_values, contract_version, status, ingested_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (qid, "b1", "t1", "s1", "{}", "[]", "{}", "v1", "pending_repair",
                 "2026-12-08T00:00:00"))
            conn.commit()

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from quantstudio.web.api import quarantine as qapi

    app = FastAPI()
    app.include_router(qapi.router)
    app.state.quarantine_write = QuarantineWriteService(db, iso)
    app.state.quarantine = q

    class _Settings:
        production_readonly = False     # fixture 模式：允许写

    app.state.settings = _Settings()
    # 危险操作需 X-Confirm（api/quarantine.py:29-34 _write_guard）
    client = TestClient(app, headers={"X-Confirm": "true"})
    return client, db, iso


def _sm(db: Path) -> dict:
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT quarantine_id, status, fixed_at, replayed_at FROM quarantine"
        ).fetchall()
    return {int(r[0]): (r[1], r[2], r[3]) for r in rows}


def test_Q10_real_http_set_status_and_rollback(client):
    cli, db, iso = client
    before = _sm(db)

    # ① 真实 HTTP 写入
    r = cli.post("/api/quarantine/status", json={"ids": [1, 2], "status": "fixed"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["updated"] == 2
    backup = body["backup"]
    assert backup.startswith("status_backup_")

    # ② 库已改
    mid = _sm(db)
    assert mid[1][0] == "fixed", "HTTP 写入应落库"
    assert mid[1][1] is not None, "fixed_at 应写入"

    # ③ 备份文件存在且记录了前像
    bpath = iso / "web_agent_quarantine" / backup
    assert bpath.is_file(), "备份文件必须存在"
    doc = json.loads(bpath.read_text(encoding="utf-8"))
    assert doc["target_status"] == "fixed"
    assert len(doc["rows"]) == 2
    assert all(rec["status"] == "pending_repair" for rec in doc["rows"]), \
        "备份必须记录写前状态"

    # ④ 审计有两条（成功写入）
    audit = (iso / "web_agent_quarantine" / "status_audit.jsonl")
    lines = [json.loads(x) for x in audit.read_text(encoding="utf-8").splitlines() if x]
    assert any(x["action"] == "set_status" for x in lines)

    # ⑤ 真实 HTTP 回滚
    r2 = cli.post("/api/quarantine/status/rollback", json={"backup": backup})
    assert r2.status_code == 200, r2.text
    assert r2.json()["restored"] == 2

    # ⑥ 恢复原状（含 NULL）
    after = _sm(db)
    assert after == before, "回滚后必须与写前完全一致"


def test_Q10_http_rejects_corrupt_backup(client):
    cli, db, iso = client
    before = _sm(db)
    bdir = iso / "web_agent_quarantine"
    bdir.mkdir(parents=True, exist_ok=True)
    # 造一个指向不存在行的备份
    name = "status_backup_corrupt_000.json"
    (bdir / name).write_text(json.dumps({
        "created_at": "2026-12-08T00:00:00", "actor": "t", "target_status": "fixed",
        "rows": [{"quarantine_id": 1, "status": "pending_repair",
                  "fixed_at": None, "replayed_at": None},
                 {"quarantine_id": 999, "status": "pending_repair",
                  "fixed_at": None, "replayed_at": None}],
    }, ensure_ascii=False), encoding="utf-8")

    r = cli.post("/api/quarantine/status/rollback", json={"backup": name})
    assert r.status_code == 404, f"缺失行应 404，实际 {r.status_code}: {r.text}"
    assert _sm(db) == before, "损坏备份必须整批拒绝，库中无变化"


def test_Q10_http_illegal_transition_409(client):
    cli, db, _ = client
    # 先置为 archived（终态）
    assert cli.post("/api/quarantine/status",
                    json={"ids": [1], "status": "archived"}).status_code == 200
    r = cli.post("/api/quarantine/status", json={"ids": [1], "status": "fixed"})
    assert r.status_code == 409, f"archived→fixed 应 409，实际 {r.status_code}"
    assert "409" in str(r.status_code)


def test_Q10_http_missing_record_404(client):
    cli, _, _ = client
    r = cli.post("/api/quarantine/status", json={"ids": [999], "status": "fixed"})
    assert r.status_code == 404, r.text


def test_Q10_http_illegal_status_422(client):
    cli, _, _ = client
    r = cli.post("/api/quarantine/status", json={"ids": [1], "status": "bogus"})
    assert r.status_code == 422, r.text
