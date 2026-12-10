"""隔离区受控 status 写入 · 验收（Q1-Q10，老师第 32 轮裁定口径）。

背景：`web/app.py` 在模块加载时导入隔离区 API，缺 `QuarantineStatusError`
导致 **整个 Web 服务无法启动**（生产阻断）。本文件验收补齐后的真实行为：

| # | 判据 |
|---|---|
| Q1 | 合法转换成功，时间戳正确落库 |
| Q2 | 非法状态 → 422 |
| Q3 | 记录缺失 → 404 |
| Q4 | 非法转换（archived→fixed、archived→replayed）→ 409 |
| Q5 | 空 ids → 422 |
| Q6a | 业务拒绝原子性：2 合法 + 1 非法 ⇒ 全批无变化 |
| Q6b | 写入中途故障回滚：另一连接读回逐条比对 |
| Q6c | 前像不一致 → 409 PREIMAGE_MISMATCH |
| Q7 | restore_status 按备份原样恢复（含时间戳、含 NULL） |
| Q7b | 损坏备份整批拒绝，库中数据无变化 |
| Q8 | rows_for_status 只读不改库 |
| Q9 | Web 应用可正常启动 |
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantstudio.pipeline.quarantine import Quarantine, QuarantineStatusError


@pytest.fixture()
def q(tmp_path: Path) -> Quarantine:
    obj = Quarantine(str(tmp_path / "q.db"))
    for qid in (1, 2, 3):
        _insert(obj, qid, "pending_repair")
    return obj


def _insert(obj: Quarantine, qid: int, status: str) -> None:
    import sqlite3
    with sqlite3.connect(obj.db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO quarantine "
            "(quarantine_id, batch_id, table_name, source, original_payload, "
            " failed_rules, error_values, contract_version, status, ingested_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (qid, "b1", "t1", "s1", "{}", "[]", "{}", "v1", status,
             "2026-12-08T00:00:00"))
        conn.commit()


def _status_map(obj: Quarantine) -> dict:
    """用**另一连接**读回（老师 Q6b 要求）。"""
    import sqlite3
    with sqlite3.connect(obj.db_path) as conn:
        rows = conn.execute(
            "SELECT quarantine_id, status, fixed_at, replayed_at FROM quarantine"
        ).fetchall()
    return {int(r[0]): (r[1], r[2], r[3]) for r in rows}


# ---------------------------------------------------------------- Q1-Q5


def test_Q1_valid_transition_records_timestamp(q: Quarantine):
    out = q.set_status([1], "fixed")
    assert out["updated"] == 1
    st = _status_map(q)
    assert st[1][0] == "fixed"
    assert st[1][1] is not None, "fixed_at 应被写入"


def test_Q2_illegal_status_rejected(q: Quarantine):
    with pytest.raises(QuarantineStatusError) as ei:
        q.set_status([1], "bogus")
    assert ei.value.http_status == 422


def test_Q3_missing_record_rejected(q: Quarantine):
    with pytest.raises(QuarantineStatusError) as ei:
        q.set_status([999], "fixed")
    assert ei.value.http_status == 404


def test_Q4_terminal_states_are_terminal(q: Quarantine):
    _insert(q, 10, "archived")
    _insert(q, 11, "replayed")
    for qid in (10, 11):
        for target in ("fixed", "replayed", "archived"):
            with pytest.raises(QuarantineStatusError) as ei:
                q.set_status([qid], target)
            assert ei.value.http_status == 409, f"{qid}->{target} 应 409"


def test_Q4b_widened_table_allows_oi14_moves(q: Quarantine):
    """OI-14 用户裁定（「1、选他线（宽）。2、路线 A。」）：
    pending_repair→{fixed,replayed,archived}；fixed→{replayed,archived}；同态仍拒绝 409。
    """
    assert q.set_status([1], "fixed")["updated"] == 1
    assert q.set_status([2], "archived")["updated"] == 1
    assert q.set_status([1], "replayed")["updated"] == 1
    # OI-14 放宽两条边：pending_repair→replayed 与 fixed→archived
    _insert(q, 20, "pending_repair")
    assert q.set_status([20], "replayed")["updated"] == 1
    _insert(q, 21, "fixed")
    assert q.set_status([21], "archived")["updated"] == 1
    # 未放宽路径（如同态 fixed→fixed）仍应返回 409
    _insert(q, 22, "fixed")
    with pytest.raises(QuarantineStatusError) as ei:
        q.set_status([22], "fixed")
    assert ei.value.http_status == 409, "同态 fixed→fixed 应拒绝"


def test_Q5_empty_ids_rejected(q: Quarantine):
    with pytest.raises(QuarantineStatusError) as ei:
        q.set_status([], "fixed")
    assert ei.value.http_status == 422


# ---------------------------------------------------------------- Q6a/Q6b/Q6c


def test_Q6a_business_rejection_leaves_batch_unchanged(q: Quarantine):
    """2 条合法 + 1 条非法转换 ⇒ 全批无变化。"""
    _insert(q, 30, "archived")          # archived → fixed 非法
    before = _status_map(q)
    with pytest.raises(QuarantineStatusError):
        q.set_status([1, 2, 30], "fixed")
    assert _status_map(q) == before, "业务拒绝时不得有任何行被改"


def test_Q6b_midwrite_failure_rolls_back(q: Quarantine, monkeypatch):
    """写入中途故障 ⇒ 已执行的 UPDATE 也回滚（老师追加用例）。"""
    before = _status_map(q)
    import sqlite3

    real_connect = sqlite3.connect
    state = {"n": 0}

    class FlakyConn:
        """第 2 次 UPDATE 抛错，验证前 1 次已执行的也被回滚。"""

        def __init__(self, conn):
            self._c = conn

        def execute(self, sql, *a):
            if sql.strip().upper().startswith("UPDATE"):
                state["n"] += 1
                if state["n"] == 2:
                    raise sqlite3.OperationalError("injected mid-write failure")
            return self._c.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(self._c, name)

        def __enter__(self):
            self._c.__enter__()
            return self

        def __exit__(self, *exc):
            return self._c.__exit__(*exc)

    def fake_connect(*a, **kw):
        return FlakyConn(real_connect(*a, **kw))

    monkeypatch.setattr(sqlite3, "connect", fake_connect)
    with pytest.raises(Exception):
        q.set_status([1, 2], "fixed")
    monkeypatch.undo()

    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert _status_map(q) == before, "中途故障必须回滚已执行的 UPDATE"


def test_Q6c_preimage_mismatch_rejected(q: Quarantine):
    """前像被他人改动 ⇒ PREIMAGE_MISMATCH 409（老师追加用例）。"""
    pre = q.rows_for_status([1, 2])
    # 另一连接改动 2 号行
    import sqlite3
    with sqlite3.connect(q.db_path) as conn:
        conn.execute("UPDATE quarantine SET status='archived' WHERE quarantine_id=2")
        conn.commit()
    with pytest.raises(QuarantineStatusError) as ei:
        q.set_status([1, 2], "fixed", expect_preimage=pre)
    assert ei.value.http_status == 409
    assert ei.value.code == "PREIMAGE_MISMATCH"


def test_Q6c_preimage_match_allows_write(q: Quarantine):
    pre = q.rows_for_status([1, 2])
    out = q.set_status([1, 2], "fixed", expect_preimage=pre)
    assert out["updated"] == 2


# ---------------------------------------------------------------- Q7/Q7b/Q8


def test_Q7_restore_brings_back_original_status_and_nulls(q: Quarantine):
    import sqlite3
    with sqlite3.connect(q.db_path) as conn:
        conn.execute("UPDATE quarantine SET fixed_at=NULL, replayed_at=NULL "
                     "WHERE quarantine_id=1")
        conn.commit()
    backup = q.rows_for_status([1, 2])
    q.set_status([1, 2], "fixed")
    assert _status_map(q)[1][0] == "fixed"
    assert q.restore_status(backup) == 2
    after = _status_map(q)
    assert after[1][0] == "pending_repair"
    assert after[1][1] is None, "NULL 必须原样保留"
    assert after[2][0] == "pending_repair"


def test_Q7b_corrupt_backup_rejected_whole_batch(q: Quarantine):
    before = _status_map(q)
    # 含不存在的行 ⇒ 整批拒绝
    bad = [{"quarantine_id": 1, "status": "pending_repair",
            "fixed_at": None, "replayed_at": None},
           {"quarantine_id": 999, "status": "pending_repair",
            "fixed_at": None, "replayed_at": None}]
    with pytest.raises(QuarantineStatusError) as ei:
        q.restore_status(bad)
    assert ei.value.http_status == 404
    assert _status_map(q) == before, "坏备份必须整批拒绝，库中无变化"


def test_Q7b_duplicate_ids_rejected(q: Quarantine):
    before = _status_map(q)
    bad = [{"quarantine_id": 1, "status": "pending_repair"},
           {"quarantine_id": 1, "status": "archived"}]
    with pytest.raises(QuarantineStatusError) as ei:
        q.restore_status(bad)
    assert ei.value.http_status == 422
    assert _status_map(q) == before


def test_Q7b_malformed_record_rejected(q: Quarantine):
    with pytest.raises(QuarantineStatusError) as ei:
        q.restore_status([{"status": "fixed"}])       # 缺 quarantine_id
    assert ei.value.http_status == 422


def test_Q8_rows_for_status_is_readonly(q: Quarantine):
    before = _status_map(q)
    rows = q.rows_for_status([1, 2, 3])
    assert len(rows) == 3
    assert set(rows[0]) == {"quarantine_id", "status", "fixed_at", "replayed_at"}
    assert _status_map(q) == before, "只读快照不得改库"


# ---------------------------------------------------------------- Q9


def test_Q9_web_app_importable():
    """Web 应用可正常启动 —— 这是本补丁解除的生产阻断。"""
    from quantstudio.web.app import create_app
    assert callable(create_app)
