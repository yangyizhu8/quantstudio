"""SPEC-T3-FULL-001. Evidence collection is isolated from business progress."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import time
import uuid

import duckdb
import pytest

from quantstudio._paths import DATA_ROOT
from quantstudio.pipeline.full_scope import (
    Instance,
    Evidence,
    ScopeError,
    Partition,
    inspect_existing,
    read_full_scope_result,
    _window,
)


def tag(value):
    return "SPEC-T3-FULL-001-" + value


@pytest.fixture
def registered():
    root = Path(DATA_ROOT) / uuid.uuid4().hex
    root.mkdir()
    main = root / "demo.db"
    with closing(duckdb.connect(str(main))) as c:
        c.execute("CREATE TABLE existing(k INT PRIMARY KEY)")
        c.execute("INSERT INTO existing VALUES (1)")
    return Instance.bind(main, str(uuid.uuid4()), 1, "isolated-v1")


@pytest.fixture
def store(registered):
    with closing(Evidence(registered, initialize=True)) as ledger:
        yield ledger


@pytest.mark.parametrize("case", ["R01", "R01-conflict", "R06-pointers"], ids=tag)
def test_latest_check(store, case):
    def add(state, seq, event_id=None):
        return store.append("scope", "A", "op", state, {"revision": 1}, previous=seq, event_id=event_id)

    a = add("STARTED", 0)
    b = add("VERIFIED", a, "first")
    c = add("STARTED", b)
    assert store.head("scope", "A")["phase"] == "STARTED"
    d = add("GAP", c)
    assert add("VERIFIED", a, "first") == b
    row = store.head("scope", "A")
    assert row["phase"] == "GAP" and row["check_no"] == 2 and row["seq"] == d
    if case == "R01":
        with pytest.raises(ScopeError, match="STALE_REPLY"):
            add("VERIFIED", a, "late")
    elif case == "R01-conflict":
        with pytest.raises(ScopeError, match="EVENT_CONFLICT"):
            add("FAILED", a, "first")
    else:
        with closing(sqlite3.connect(store.instance.evidence)) as db:
            db.execute("UPDATE scope_heads SET head_seq=10000 WHERE scope_id='scope'")
            db.commit()
        assert read_full_scope_result(store.instance, "op")["state"] == "UNKNOWN"


@pytest.mark.parametrize("case", ["R06", "R06-epoch", "R06-replace", "R06-old"], ids=tag)
def test_unreadable(registered, case):
    inst = registered
    if case == "R06-epoch":
        with closing(Evidence(inst, initialize=True)):
            changed = Instance.bind(inst.main, inst.instance_id, 2, inst.contract)
            with pytest.raises(ScopeError, match="INSTANCE"):
                Evidence(changed)
    elif case == "R06-replace":
        with closing(Evidence(inst, initialize=True)):
            inst.main.rename(inst.main.with_suffix(".old"))
            inst.main.touch()
            with pytest.raises(ScopeError, match="INSTANCE"):
                inst.check()
    elif case == "R06-old":
        inst.evidence.parent.mkdir()
        with closing(sqlite3.connect(inst.evidence)) as c:
            c.execute("CREATE TABLE old(x INT)")
    before = {p.name: p.read_bytes() for p in inst.main.parent.rglob("*") if p.is_file()}
    assert read_full_scope_result(inst, "absent") == {"state": "UNKNOWN", "units": []}
    assert before == {p.name: p.read_bytes() for p in inst.main.parent.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    "case", ["R04-audit-first", "R04-evidence-first", "R05", "R05-other", "R05-payload"], ids=tag
)
def test_contention(store, case):
    audit = store.instance.main.parent / "disposable.db"
    with closing(sqlite3.connect(audit)) as a:
        a.execute("CREATE TABLE batch_audit(i INT)")
        a.execute("CREATE TABLE fake_evidence(i INT)")
        first, second = (
            ("fake_evidence", "batch_audit")
            if case == "R04-evidence-first"
            else ("batch_audit", "fake_evidence")
        )
        log_mode = a.execute("PRAGMA journal_mode").fetchone()[0]
        started = time.monotonic_ns()
        a.execute("BEGIN IMMEDIATE")
        a.execute(f"INSERT INTO {first} VALUES(1)")
        held = time.perf_counter_ns()
        contention_ns = None
        if case.startswith("R04"):
            with (
                closing(sqlite3.connect(audit, timeout=0.025)) as b,
                pytest.raises(sqlite3.OperationalError, match="locked"),
            ):
                waiting = time.perf_counter_ns()
                b.execute(f"INSERT INTO {second} VALUES(1)")
            contention_ns = time.perf_counter_ns() - waiting
        elif case == "R05":
            store.append("S", "U", "A", "STARTED", {}, previous=0)
            assert store.last_bytes <= 65536 and store.last_hold_ns <= 250_000_000
        elif case == "R05-other":
            a.rollback()
            store._owner.execute("BEGIN IMMEDIATE")
            a.execute("INSERT INTO batch_audit VALUES(2)")
            a.commit()
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                store.append("s", "u", "a", "STARTED", {}, previous=0)
            store._owner.rollback()
            assert store.last_wait_ns <= 100_000_000
            assert store.head("s", "u") is None
        else:
            with pytest.raises(ScopeError, match="PAYLOAD"):
                store.append("s", "u", "a", "STARTED", {"x": "a" * 65536}, previous=0)
        a.rollback()
        record_metric(
            case,
            side_mode=log_mode,
            competing_call_ns=contention_ns,
            first_write_elapsed_ns=time.perf_counter_ns() - held,
            synthetic_payload_bytes=1,
            evidence_mode=store._owner.execute("PRAGMA journal_mode").fetchone()[0],
            total_ns=time.monotonic_ns() - started,
            attempt_bytes=store.last_bytes,
            hold_ns=store.last_hold_ns,
            wait_ns=store.last_wait_ns,
            released=not a.in_transaction,
        )


def _scan(store, units, *, limit=9, yield_now=lambda: False, names=None, observations=None):
    tasks = names or [
        dict(
            name="A",
            profile="isolated",
            table="existing",
            source="mcp",
            freq="daily",
            tz="Asia/Shanghai",
        )
    ]
    policy = {"tables": {t["table"]: {} for t in tasks}, "max_age_s": 180}
    if names is not None:
        # Frozen, non-secret source projections from the audited card01 inventory.
        aliases = {
            "index_constituents": "index_weight",
            "balance_statement": "stock_balancesheet",
            "cashflow_statement": "stock_cashflow",
            "stock_daily_valuation": "stock_daily_basic",
            "fin_indicator": "stock_fina_indicator",
            "income_statement": "stock_income",
            "industry_classification": "sw_classify",
            "trade_calendar": "trade_cal",
            "stock_dividend": "stock_dividend_full",
            "stock_float_share": "stock_daily_basic",
        }
        cloud = {aliases.get(t["table"], t["table"]) for t in tasks}
        cloud.update(
            "daily_evolution_reviews decision_log etl_date_sync_state evolution_candidates feedback_log llm_ingest_runs llm_label_audit_runs llm_reextract_runs moneyflow_hsgt moneyflow_mkt_dc opt_basic opt_daily qfq_checkpoint sentiment_factor_shadow stock_suspend_d strategy_performance_daily ws_chip ws_etf_nav ws_exdiv ws_shareholder_count ws_shareholder_top10 ws_technical".split()
        )
        excluded = "test_as test_ilp_simple test_imp tmp_latest_adj tmp_latest_adj_cmp".split()
        policy.update(aliases=aliases, cloud_tables=cloud.union(excluded), excluded=excluded)
    samples = observations if observations is not None else []

    def reader(part, **req):
        samples.append(part.start)
        with closing(duckdb.connect(str(store.instance.main), read_only=True)) as c:
            assert c.execute("SELECT k FROM existing WHERE k=1").fetchone() == (1,)
        return dict(
            scope_id=req["scope_id"],
            unit_id=req["unit_id"],
            version_before=part.version,
            version_after=part.version,
            bytes_read=8,
            digest="rows-v1",
        )

    reader.supports_limits = True
    now = datetime.fromisoformat("2026-12-14T07:00:00+08:00")
    return inspect_existing(
        store,
        tasks=tasks,
        latest={},
        policy=policy,
        as_of=now,
        budget=dict(timeout_s=3, read_timeout_s=1, max_requests=256, max_bytes=65536),
        partitions=units,
        reader=reader,
        attempt_id="inspect",
        max_units=limit,
        should_yield=yield_now,
        clock=lambda: now,
    )


def _unit(day, v="v1"):
    return Partition("A", day, day, v, "rows-v1", "source", "rule")


@pytest.mark.parametrize("case", ["I01", "I02", "R02"], ids=tag)
def test_inventory(store, case):
    if case == "I01":
        import json

        tasks = json.loads(
            (
                Path(__file__).resolve().parents[1] / "config/profiles/mcp_only/collector_tasks.json"
            ).read_text(encoding="utf-8")
        )["tasks"]
        tasks = [
            dict(
                name=t["name"],
                source="mcp",
                table=t["table"],
                enabled=t.get("enabled", True),
                freq=t.get("freq", "daily"),
                tz="Asia/Shanghai",
                profile="isolated",
                mode=t.get("mode"),
            )
            for t in tasks
        ]
        report = _scan(store, [], names=tasks)
        assert len(report["items"]) == len(report["unplanned"]) == 89
        from collections import Counter

        groups = report["scope"]["by_source"]
        assert Counter(r["state"] for r in groups) == dict(
            ENABLED=73, DISABLED_ONLY=14, NO_DIRECT_TASK=22, EXCLUDED=5
        )
        assert len(groups) == 114 and sum(bool(r["temporary_full"]) for r in groups) == 1
        assert "existing" in report["scope"]["local_only"]
        assert report["scope"]["inventory_status"] == "UNRESOLVED"
        return
    history = [_unit(x) for x in "ABC"]
    calls = []
    if case == "I02":

        def independent(k):
            start = time.monotonic_ns()
            with closing(duckdb.connect(str(store.instance.main))) as c:
                c.execute("INSERT INTO existing VALUES (?)", [k])
            return time.monotonic_ns() - start

        plain = independent(0)
        rep = _scan(store, history, observations=calls, yield_now=lambda: len(calls) == 1)
        assert calls == ["A"] and rep["scan"]["stopped"] == "YIELD"
        yielded = independent(2)
        record_metric(
            case,
            plain_update_ns=plain,
            yielded_update_ns=yielded,
            history_before_update=len(calls),
            hold_ns=store.last_hold_ns,
            wait_ns=store.last_wait_ns,
        )
        store.close()
        with closing(Evidence(store.instance)) as reopened:
            rep = _scan(reopened, history, observations=calls)
        assert calls == list("ABC") and not rep["unresolved"]
    else:
        _scan(store, history)
        history[1] = _unit("B", "v2")
        history.append(_unit("D"))
        rep = _scan(store, history, observations=calls)
        assert sorted(calls) == ["B", "D"] and not rep["unresolved"]
        rep = _scan(store, [_unit("A", None)])
        assert rep["unresolved"][0]["state"] == "PENDING"


@pytest.mark.parametrize(
    "hm,expected",
    [
        ("01:14", "02:45"),
        ("01:15", "02:45"),
        ("02:45", None),
        ("09:00", "15:00"),
        ("09:10", "15:00"),
        ("09:20", "15:00"),
        ("15:00", None),
        ("15:45", "22:00"),
        ("20:55", "22:00"),
    ],
    ids=[tag("H02-" + str(i)) for i in range(9)],
)
def test_windows(hm, expected):
    now = datetime.fromisoformat("2026-12-14T" + hm + ":00+08:00")
    retry = _window(now, shared=True, reserve_s=65)
    assert (retry.strftime("%H:%M") if retry else None) == expected


@pytest.mark.parametrize("case", ["started", "stale", "alias"], ids=tag)
def test_shared_partition_invalidation(store, case):
    calls = []
    part = _unit("A")
    item = _scan(store, [part], observations=calls)["history"][0]
    sid, uid = item["scope_id"], item["unit_id"]
    if case == "started":
        prior = store.head(sid, uid)
        n = store.append(sid, uid, "busy", "STARTED", item, previous=prior["seq"])
        rep = _scan(store, [part], observations=calls)
        assert rep["history"][0]["reason"] == "IN_FLIGHT_UNKNOWN" and len(calls) == 1
        store.release_reader(
            sid, uid, observed_seq=n, cancelled_attempt="busy", release_ref="cancelled"
        )
    else:
        # A different alias of the same physical table publishes a write intent.
        info = dict(
            key=["isolated", "mcp", "existing", "daily", None, None, "Asia/Shanghai"],
            start="A",
            end="A",
        )
        store.append("alias", "same", "job", "INTENT", info, previous=0)
    _scan(store, [part], observations=calls)
    assert len(calls) == 2


def record_metric(key, **values):
    """Emit synthetic fixture readings only when the isolated runner opts in."""
    import os
    import tempfile
    import json

    path = os.environ.get("QS02_PROOF")
    if path:
        p = Path(path)
        assert p.parent == Path(tempfile.gettempdir()).parent and p.name == "result.json"
        report = json.loads(p.read_text(encoding="utf8")) if p.exists() else {}
        report[key] = values
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")


@pytest.mark.parametrize("case", ["before", "at", "after"], ids=lambda x: tag("R05-boundary-" + x))
def test_measured_budgets(store, case, monkeypatch):
    from quantstudio.pipeline import full_scope as fs
    from types import SimpleNamespace

    delta = {"before": -1, "at": 0, "after": 1}[case]
    # The wall clock and measured SQLite contention are tested separately.
    now = 1_000_000_000
    q = [now, now, now + 250_000_000 + delta, now + 250_000_000 + delta]
    clock = SimpleNamespace(
        time_ns=lambda: now, monotonic_ns=lambda: q.pop(0), perf_counter_ns=lambda: now
    )
    monkeypatch.setattr(fs, "time", clock)
    if delta > 0:
        with pytest.raises(ScopeError, match="BUDGET"):
            store.append("A", "U", "try", "STARTED", {}, previous=0)
    else:
        store.append("A", "U", "try", "STARTED", {}, previous=0)
    assert (store.head("A", "U") is not None) == (delta <= 0)
    # Derive overhead from the actual serializer without committing a dummy event.
    q[:] = [now]
    with pytest.raises(ScopeError, match="BUDGET"):
        store.append("B", "U", "try", "STARTED", {"a": ""}, previous=0, deadline_ns=now)
    size = 65536 - store.last_bytes + delta
    q[:] = [now] * 4
    if delta > 0:
        with pytest.raises(ScopeError, match="PAYLOAD"):
            store.append("B", "U", "try", "STARTED", {"a": "a" * size}, previous=0)
    else:
        store.append("B", "U", "try", "STARTED", {"a": "a" * size}, previous=0)
    assert store.last_bytes == 65536 + delta
    with fs._db(store.instance, readonly=False, timeout_ms=100 + delta) as db:
        timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
        assert timeout == min(100, 100 + delta)
    record_metric(
        "boundary-" + case,
        simulated_hold_ns=250_000_000 + delta,
        logical_bytes=store.last_bytes,
        sqlite_timeout_ms=timeout,
        accepted=delta <= 0,
    )


@pytest.mark.parametrize(
    "case",
    ["start", "before_end", "end", "too_long", "light", "io", "shared"],
    ids=lambda x: tag("H02-" + x),
)
def test_time_admission(case):
    values = {
        "start": ("06:00", {"scheduled": True}, None),
        "before_end": ("08:39", {"scheduled": True, "reserve_s": 60}, None),
        "end": ("08:40", {"scheduled": True}, "06:00"),
        "too_long": ("08:39", {"scheduled": True, "reserve_s": 61}, "06:00"),
        "light": ("09:01", {"heavy_write": False, "heavy_io": False}, None),
        "io": ("02:44", {"heavy_write": False}, "02:45"),
        "shared": ("02:55", {"shared": True}, "03:30"),
    }
    at, opts, expected = values[case]
    now = datetime.fromisoformat("2026-12-14T" + at + ":00+08:00")
    retry = _window(now, **opts)
    assert (retry.strftime("%H:%M") if retry else None) == expected
    if expected == "06:00":
        assert retry.day == 15
