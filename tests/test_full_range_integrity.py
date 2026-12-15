"""SPEC-T3-FULL-001 — drive the public collector and verify real table contents."""

import ast
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sqlite3
import uuid

import duckdb
import pandas as pd
import pytest

from quantstudio.pipeline.daemon import BatchAudit, ResidentCollector
from quantstudio.pipeline.writers import DuckDBWriter
from copy import deepcopy
import json
from types import SimpleNamespace
from quantstudio._paths import DATA_ROOT
from quantstudio.pipeline import full_scope as fs
from quantstudio.pipeline.aligner import FieldAligner
from quantstudio.pipeline.validator import PreIngestValidator
from quantstudio.pipeline.quarantine import Quarantine
from quantstudio.pipeline.qfq_schema_contracts import pre_cutover_generation
from quantstudio.pipeline.sources.mcp_adapter import MCPAdapter

SPEC = "SPEC-T3-FULL-001"
CST = timezone(timedelta(hours=8))
REPO = Path(__file__).resolve().parents[1]


def _new_audit_path(folder):
    """SPEC-T3-FULL-001: prepare both complete audit tables before business init."""
    path = folder / "audit.db"
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            """CREATE TABLE batch_audit (
                batch_id TEXT PRIMARY KEY, task_name TEXT, source TEXT, table_name TEXT, freq TEXT,
                rows_raw INTEGER, rows_aligned INTEGER, rows_passed INTEGER, rows_rejected INTEGER,
                rows_written INTEGER, rows_fixed INTEGER, status TEXT, error TEXT,
                started_at TEXT, finished_at TEXT,
                rows_new INTEGER DEFAULT 0, rows_updated INTEGER DEFAULT 0
            )"""
        )
        db.execute(
            """CREATE TABLE qfq_selfcheck_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, batch_id TEXT, table_name TEXT,
                status TEXT, sampled INTEGER, bad INTEGER, skipped INTEGER,
                missing_factor_rows INTEGER, detail TEXT, unknown_rows INTEGER, anchor_source TEXT
            )"""
        )
        db.commit()
    return path


def case_id(case):
    return SPEC + "-" + case


@pytest.mark.parametrize(
    "case", ["A01", "A01-pt", "A01-alias", "A01-run", "A02", "A02-day"], ids=case_id
)
def test_original_range(case, tmp_path):
    task = dict(
        name="legacy",
        source="mcp",
        table="demo",
        freq="daily",
        start_date="2099-01-02",
        end_date="2001-01-01",
        passthrough=case.startswith("A01-"),
    )
    if case == "A02-day":
        task.update(start_date="2001-01-01")
    audit_path = _new_audit_path(tmp_path)
    c = ResidentCollector.__new__(ResidentCollector)
    c.tasks_cfg = {"tasks": [task]}
    c._qfq_cycle_id = None
    c._qfq_cfg_obj = None
    c._task_resume = None
    c._adapters = {}
    c.data_cfg = {"batch_audit_path": str(audit_path)}
    c.batch_audit = BatchAudit(audit_path)
    c._resolve_source_chain = lambda task: ["mcp"]
    c.qfq_invariant_should_block = lambda _table: False
    c._calendar_preflight = lambda: None
    c._run_full_quality_audit = lambda **k: True
    c._get_safe_watermark = lambda *a: None
    calls = []

    def reached(*args):
        calls.append("adapter")
        raise RuntimeError("test stop")

    c._get_adapter = reached
    c.sources_cfg = {"sources": {"mcp": {"enabled": True}}}
    if case == "A01-alias":
        ok = c.execute_task_with_quality(task)
    elif case == "A01-run":
        ok = c.run_once(task_name="legacy", quality_audit="none")["task_ok"]
    else:
        mode = {"A01": "full_range", "A02-day": "full_range", "A02": "incremental"}.get(case)
        ok = c.execute_task(task, mode=mode, run_quality_audit=False)
    with closing(sqlite3.connect(c.batch_audit.db_path)) as db:
        rows = db.execute("SELECT status,error FROM batch_audit").fetchall()
    if case == "A02-day":
        assert calls == ["adapter"]
    elif case == "A02":
        assert ok and not calls and rows == [("empty", None)]
    else:
        assert not ok and not calls
        assert rows == [("failed", "FULL_SCOPE_REVERSED_RANGE")]


@pytest.mark.parametrize(
    "external", [False, True], ids=[case_id("P03-autocommit"), case_id("P03-outer")]
)
def test_rebuild_interruption(external, tmp_path):
    """Inject precisely between DROP and RENAME on a disposable original branch."""
    db = tmp_path / "counterexample.duckdb"
    conn = duckdb.connect(str(db))
    conn.execute("CREATE TABLE demo(k VARCHAR PRIMARY KEY); INSERT INTO demo VALUES ('old')")
    conn.register("_pt_src", pd.DataFrame({"k": ["B"], "x": [2]}))
    if external:
        conn.execute("BEGIN")
    trace = []

    class StopRename:
        def execute(self, sql, *args):
            trace.append(sql)
            if "RENAME TO" in sql:
                raise RuntimeError("rename interrupted")
            return conn.execute(sql, *args)

    with pytest.raises(RuntimeError, match="rename interrupted"):
        DuckDBWriter.__new__(DuckDBWriter)._pt_rebuild_with_pk(StopRename(), "demo", "tmp", ["k", "x"])
    if external:
        conn.rollback()
    conn.close()
    assert "DROP TABLE" in trace[-2]
    with closing(duckdb.connect(str(db), read_only=True)) as c:
        tables = c.execute("SHOW TABLES").fetchall()
        assert tables == ([("demo",)] if external else [("tmp",)])
        if external:
            assert c.execute("SELECT * FROM demo").fetchall() == [("old",)]
        else:
            assert c.execute("SELECT * FROM tmp").fetchall() == [("B", 2)]


def ms(day):
    return int(pd.Timestamp(day, tz="Asia/Shanghai").timestamp() * 1000)


DAY = "2026-07-21"
PRE = "2026-07-20"
POST = "2026-07-22"


class Offline(MCPAdapter):
    """Only replace the external data boundary; assert exactly what was requested."""

    offline = True
    scope_version = "snapshot-1"
    enable_qfq_restore = False

    def __init__(self):
        self.calls = []
        self.response = pd.DataFrame()
        self.metadata = {}
        self.error = None
        self.shards = []
        self.qfq_aux_override = None

    def supports_task(self, table, freq):
        return True, "local fixture"

    def configure_execution(self, task):
        self.run_task = task

    def fetch_table(self, table, start, end, freq, codes):
        self.calls.append((table, start, end, freq, codes))
        if self.error:
            raise self.error
        return self.response.copy(), self.metadata

    def fetch_table_streaming(self, table, start, end, freq, codes):
        self.fetch_table(table, start, end, freq, codes)
        return self.metadata, iter(self.shards)


def _index(day=DAY, close=10.0):
    return dict(
        ts_code="000001.SH",
        trade_date=day,
        open=10.0,
        high=11.0,
        low=9.0,
        close=close,
        pre_close=10.0,
        vol=2000.0,
        amount=20000.0,
        pct_chg=0.0,
    )


@pytest.fixture
def make_collector(monkeypatch):
    monkeypatch.setenv("QS_WRITE_LOCK_DIR", str(Path(DATA_ROOT) / "locks"))
    monkeypatch.setenv("QS_WRITE_LOCK_AUDIT_LOG", str(Path(DATA_ROOT) / "locks/audit.log"))
    resources = []

    def make(table="index_daily", *, prices=False, empty_factors=False):
        folder = Path(DATA_ROOT) / uuid.uuid4().hex
        folder.mkdir()
        audit_path = _new_audit_path(folder)
        db = folder / "test.duckdb"
        if table in ("etf_daily", "etf_minutes") or prices:
            from quantstudio.pipeline.qfq_reanchor_schema import init_all_from_paths

            init_all_from_paths(main_db=db)
            with closing(sqlite3.connect(folder / "qfq_aux.db")) as aux_c:
                for name in ("fund_adj", "adj_factor"):
                    aux_c.execute(
                        f"CREATE TABLE IF NOT EXISTS {name}(code TEXT,time INTEGER,adj_factor REAL,PRIMARY KEY(code,time))"
                    )
                if not empty_factors:
                    aux_c.execute(
                        "INSERT INTO fund_adj(code,time,adj_factor) VALUES ('510999',?,1.0)", [ms(DAY)]
                    )
                aux_c.commit()
        writer = DuckDBWriter({"path": str(db)})
        resources.append(writer)
        gen, cutover = pre_cutover_generation(table, "mcp")
        snap = table == "etf_basic"
        pt = table == "demo"
        task = dict(
            name="case-" + table,
            source="mcp",
            table=table,
            enabled=True,
            profile="isolated",
            freq="1min" if table.endswith("_minutes") else "daily",
            codes=["ALL"],
            tz="Asia/Shanghai",
            generation=gen,
            cutover_id=cutover,
            start_date="2020-01-02",
            end_date="2020-01-03",
            passthrough=pt,
            skip_unchanged=snap,
            dataset_kind="snapshot" if snap else "series",
        )
        cfg = folder / "tasks.json"
        cfg.write_text(json.dumps(task), encoding="utf8")
        rules = REPO / "config/profiles/mcp_only/alignment_rules.json"
        q = Quarantine(str(folder / "quarantine.db"))
        c = ResidentCollector(
            {"batch_audit_path": str(audit_path)},
            {"sources": {"mcp": {"enabled": True}}},
            {"tasks": [task]},
            FieldAligner.from_config(rules),
            PreIngestValidator.from_config(rules, q),
            writer,
            q,
            BatchAudit(audit_path),
        )
        conn = writer.shared_conn()
        if table == "stock_daily":
            conn.execute(
                "INSERT INTO stock_namechange(code,change_date,name_after) VALUES ('600000',?,'Test')",
                [ms(PRE)],
            )
            conn.execute(
                "INSERT INTO stock_daily_valuation(code,time,circ_mv) VALUES ('600000',?,1.0)",
                [ms(DAY)],
            )
        if pt:
            conn.execute("CREATE TABLE demo(code VARCHAR PRIMARY KEY, value BIGINT)")
            conn.execute("INSERT INTO demo VALUES ('old',1)")
        if snap:
            conn.execute(
                "INSERT INTO etf_basic(code,name,data_source,etf_type,is_cross_border,classification_method,classification_version) VALUES ('510888','retained','mcp','ETF',false,'fixture','v1')"
            )
        adapter = Offline()
        adapter.main_db = db
        c._adapters["mcp"] = adapter
        audits = []

        def audit(*, tables):
            audits.append(tables)
            c._last_quality_audit = dict(incomplete=False, audit_table_ok=True, audit_global_ok=True)
            return True

        c._run_full_quality_audit = audit
        store = fs.Evidence(fs.Instance.bind(db, str(uuid.uuid4()), 1, "test-schema"), initialize=True)
        resources.append(store)

        def records():
            return conn.execute(f'SELECT * FROM "{table}" ORDER BY ALL').fetchall()

        def progress():
            return conn.execute("SELECT * FROM source_watermark ORDER BY ALL").fetchall()

        def batch():
            with closing(sqlite3.connect(c.batch_audit.db_path)) as ledger:
                return ledger.execute("SELECT status,error FROM batch_audit ORDER BY rowid").fetchall()

        def scope(**changes):
            keys = (
                ("code",)
                if snap or pt
                else (("code", "time", "freq") if task["freq"] == "1min" else ("code", "time"))
            )
            expected = (
                ({"code": "new", "value": 2},)
                if pt
                else ({"code": "510999", "name": "Test ETF"},)
                if snap
                else ({"code": "000001", "time": ms(DAY), "close": 10.0},)
            )
            values = dict(
                store=store,
                attempt_id=uuid.uuid4().hex,
                operator_ref="offline-user",
                task_name=task["name"],
                key=fs._identity(task),
                start_date=DAY,
                end_date=DAY,
                codes=("ALL",),
                basis=None if pt or snap else "time",
                keys=keys,
                expected=expected,
                schema=fs.schema_bound(conn, table),
                version="snapshot-1",
                rule_version="contract-1",
                whole_object=pt or snap,
                snapshot_day=DAY if snap else None,
                adapter=adapter,
                previous_digest=fs.rows_digest(fs._records(conn, table, 100), keys),
                contiguous=True,
                clock=lambda: datetime.fromisoformat("2026-12-14T07:05:00+08:00"),
            )
            values.update(changes)
            scope = fs.FullScope(**values)
            adapter.metadata = dict(
                ticket=scope.ticket, version=scope.version, truncated=False, transport_ok=True
            )
            return scope

        def run(scope, *, once=False):
            saved = deepcopy(c.tasks_cfg)
            snap = (cfg.stat().st_mtime_ns, cfg.read_bytes())
            try:
                if not once:
                    return c.execute_task(task, mode="full_range", full_scope=scope)
                output = c.run_once(
                    task["name"], mode="full_range", quality_audit="task", full_scope=scope
                )
                assert set(output) == {
                    "task_found",
                    "task_ok",
                    "task_deferred",
                    "audit_run",
                    "audit_ok",
                    "audit_global_ok",
                    "audit_table_ok",
                }
                return output["task_ok"]
            finally:
                assert c.tasks_cfg == saved
                assert (cfg.stat().st_mtime_ns, cfg.read_bytes()) == snap

        return SimpleNamespace(**locals())

    try:
        yield make
    finally:
        for resource in reversed(resources):
            resource.close()


def _empty(b):
    return fs.EmptyEvidence(
        "independent-key-register",
        fs._identity(b.task),
        DAY,
        DAY,
        ("ALL",),
        "snapshot-1",
        "contract-1",
        0,
        True,
        b.pt or b.snap,
    )


def _response(b):
    if b.pt:
        return pd.DataFrame([{"code": "new", "value": 2}])
    if b.snap:
        from tests.test_etf_basic_pipeline import _raw

        return _raw().assign(index_code="000300.SH", list_status="L")
    return pd.DataFrame([_index()])


@pytest.mark.parametrize("case", [f"T{i:02}" for i in range(1, 16)], ids=case_id)
def test_task_matrix(make_collector, case, monkeypatch):
    index = int(case[1:]) - 1
    b = make_collector(["demo", "etf_basic", "index_daily"][index // 5])
    action = index % 5
    if b.snap and action != 0:
        b.writer.advance_watermark("mcp", b.table, "daily", str(ms(PRE)), "prior")
    if action == 0 and (b.pt or b.snap):
        b.conn.execute(f'DELETE FROM "{b.table}"')
    before = b.records(), b.progress()
    scope = b.scope(expected=()) if action < 2 else b.scope()
    if action == 0:
        scope.empty_proof = _empty(b)
    if action == 2:
        b.adapter.error = ConnectionError("offline")
    if action >= 3:
        b.adapter.response = _response(b)
    if action == 3:

        def reject_readback(conn):
            assert conn.execute(f'SELECT COUNT(*) FROM "{b.table}"').fetchone()[0] > 0
            raise fs.ScopeError("READBACK")

        monkeypatch.setattr(scope, "verify_write", reject_readback)
    ok = b.run(scope, once=True)
    assert len(b.adapter.calls) == 1, str(scope.result)
    if action == 4:
        assert ok and scope.result["complete"], str(scope.result)
        assert b.batch() == [("success", None)]
        after = b.records(), b.progress()
        assert after[0] != before[0]
        if b.pt:
            assert after[0] == [("new", 2)] and after[1] == []
        else:
            assert after[1][0][3] == ms(DAY)
        if b.snap:
            assert len(after[0]) == 2
        again = b.scope()
        assert b.run(again) and again.result["complete"], again.result
        assert (b.records(), b.progress()) == after
        assert b.audits == [[b.table], [b.table]]
    else:
        assert ok == (action == 0), str(scope.result)
        assert (b.records(), b.progress()) == before
        expected = [
            ("empty", None),
            ("failed", "FULL_SCOPE_UNVERIFIED_EMPTY"),
            ("failed", "FULL_SCOPE_FETCH"),
            ("failed", "FULL_SCOPE_READBACK"),
        ][action]
        assert b.batch() == [expected], str(scope.result)
        if case == "T07":
            assert len(before[0]) == 1 and before[1][0][3] == ms(PRE)
        if action == 0 and b.pt:
            b.conn.execute("INSERT INTO demo VALUES ('old',1)")
            retained = b.scope(expected=())
            retained.empty_proof = _empty(b)
            assert not b.run(retained) and b.records() == [("old", 1)]
            assert retained.result["reason"] == "RETAINED_CONFLICT"


@pytest.mark.parametrize("case", ["F01", "F02", "H01", "H03", "V04"], ids=case_id)
def test_scope_contract(make_collector, case):
    if case == "V04":

        def writes(source):
            return [
                n.lineno
                for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "write"
                and (
                    (isinstance(n.func.value, ast.Name) and n.func.value.id == "writer")
                    or (isinstance(n.func.value, ast.Attribute) and n.func.value.attr == "writer")
                )
            ]

        assert writes("writer.write(data)\nx.writer.write(data)") == [1, 2]
        assert not writes("writer.read_df(query)")
        assert writes(Path(fs.__file__).read_text(encoding="utf8")) == []
        assert len(writes((REPO / "quantstudio/pipeline/daemon.py").read_text(encoding="utf-8"))) == 2
        return
    b = make_collector()
    if case == "F02":
        scope = b.scope(start_date=POST, end_date=DAY)
        assert not b.run(scope) and not b.adapter.calls
        assert scope.result["reason"] == "REVERSED_RANGE"
        invalid = b.scope(start_date="2026-02-30")
        assert not b.run(invalid) and not b.adapter.calls
    scope = b.scope()
    b.adapter.response = _response(b)
    if case == "H03":
        b.adapter.response.loc[0, "close"] = 10.1
        assert not b.run(scope) and scope.result["reason"] == "CONTENT"
        assert not b.records() and not b.progress()
    elif case == "H01":
        b.adapter.metadata["truncated"] = True
        assert not b.run(scope)
        proof = fs.read_full_scope_result(b.store.instance, scope.attempt_id)
        event = proof["units"][0]
        assert event["current"] and event["detail"]["unresolved"] == [[DAY, DAY]]
        assert event["detail"]["reason"] == "INCOMPLETE"
        assert event["detail"]["batch_id"] == scope.result["batch_id"]
        assert not b.records() and not b.progress()
    else:
        for day in (PRE, POST):
            b.conn.execute(
                "INSERT INTO index_daily(code,time,close,data_source) VALUES (?,?,10,'mcp')",
                ["000001", ms(day)],
            )
        outside = b.records()
        assert b.run(scope), str(scope.result)
        assert b.adapter.calls == [("index_daily", DAY, DAY, "daily", ["ALL"])]
        assert [row for row in b.records() if row in outside] == outside
        assert len(b.records()) == 3


@pytest.mark.parametrize(
    "case", ["earlier", "equal", "higher", "raced", "foreign"], ids=lambda v: case_id("F04-" + v)
)
def test_compare_all_columns(make_collector, case, monkeypatch):
    b = make_collector()
    start = {"higher": PRE, "raced": PRE, "earlier": POST}.get(case, DAY)
    b.writer.advance_watermark("mcp", b.table, "daily", str(ms(start)), "existing")
    if case == "foreign":
        b.conn.execute("UPDATE source_watermark SET source_generation='alien'")
    old = b.progress()
    advance = b.writer.advance_watermark
    calls = []

    def count(*a, **kw):
        calls.append(1)
        return advance(*a, **kw)

    monkeypatch.setattr(b.writer, "advance_watermark", count)
    b.adapter.response = _response(b)
    scope = b.scope()
    if case == "raced":
        verify = scope.verify_result

        def race(c):
            verify(c)
            advance("mcp", b.table, "daily", str(ms(DAY)), "other")

        monkeypatch.setattr(scope, "verify_result", race)
    ok = b.run(scope)
    if case == "higher":
        assert ok and calls == [1] and b.progress()[0][3] == ms(DAY)
    elif case == "raced":
        assert not ok and not calls and b.progress()[0][4] == "other"
    else:
        assert ok == (case != "foreign"), str(scope.result)
        assert b.progress() == old and not calls
        if case == "foreign":
            assert not b.adapter.calls


@pytest.mark.parametrize(
    "case",
    ["P01", "P02-add", "P02-drop", "P02-order", "P02-type", "P02-drift", "P04", "T03-budget"],
    ids=case_id,
)
def test_pt_preflight(make_collector, case, monkeypatch):
    b = make_collector("demo")
    b.conn.execute("CREATE TABLE _pt_tmp_demo AS SELECT 7 AS saved")
    df = _response(b)
    if case == "P02-add":
        df["more"] = 1
    if case == "P02-drop":
        df = df[["code"]]
    if case == "P02-order":
        df = df[["value", "code"]]
    if case == "P02-type":
        df["value"] = df["value"].astype("int32")
    b.adapter.response = df
    scope = b.scope(whole_object=case != "P01", expected=tuple(df.to_dict("records")))
    if case == "P02-drift":
        b.conn.execute("CREATE OR REPLACE TABLE demo AS SELECT * FROM demo")
    if case == "P04":
        monkeypatch.setattr(b.writer, "_pt_begin", lambda conn: False)
    if case == "T03-budget":
        from quantstudio.pipeline.mcp.client import MCPExportBudgetError

        b.adapter.error = MCPExportBudgetError.__new__(MCPExportBudgetError)
    before = b.records()
    assert not b.run(scope), str(scope.result)
    assert b.records() == before and not b.progress()
    assert b.conn.execute("SELECT * FROM _pt_tmp_demo").fetchall() == [(7,)]
    assert len(b.adapter.calls) == (0 if case in ("P01", "P02-drift") else 1)
    if case == "T03-budget":
        assert scope.result["error_type"] == "MCPExportBudgetError"


@pytest.mark.parametrize(
    "case", ["S01-missing", "S01-ok", "S01-short", "S04", "S05", "V01"], ids=case_id
)
def test_side_effects(make_collector, case, monkeypatch):
    b = make_collector(
        "stock_daily" if case.startswith("S01") else "etf_daily" if case == "S04" else "index_daily"
    )
    if case.startswith("S01"):
        for name in ["stock_namechange", "stock_daily_valuation"]:
            b.c.tasks_cfg["tasks"].append(dict(name=name, table=name, enabled=True, source="mcp"))
        scope = b.scope(expected=())
        scope.empty_proof = _empty(b)
        if case != "S01-missing":
            scope.dependency_proof.update(
                ticket=scope.ticket,
                valuation_since="2026-07-20" if case == "S01-short" else "2026-06-01",
                namechange_verified=True,
            )
        ok = b.run(scope)
        assert not any(t[0] != b.table for t in b.adapter.calls)
        if case == "S01-ok":
            assert ok and len(b.adapter.calls) == 1, str(scope.result)
        else:
            assert not ok and scope.result["reason"] == "DEPENDENCY" and not b.adapter.calls
        assert not b.progress()
        return
    if case == "V01":
        monkeypatch.setenv("QUANTSTUDIO_DATA_ROOT", str(b.folder))
        with pytest.raises(fs.ScopeError, match="ROOT"):
            b.store.instance.check()
        from quantstudio.pipeline import minutes_gap_store

        assert minutes_gap_store.DEFAULT_DB.is_relative_to(Path(DATA_ROOT))
        assert not b.adapter.calls
        return
    if case == "S04":
        b.adapter.enable_qfq_restore = True
        b.adapter.qfq_aux_override = b.folder / "synthetic.db"
        scope = b.scope()
        assert not b.run(scope) and scope.result["reason"] == "AUX_SCOPE", str(scope.result)
        assert not b.adapter.calls and not b.adapter.qfq_aux_override.exists()
        return

    def interrupted(*, tables):
        b.c._last_quality_audit = {"incomplete": True}
        return False

    monkeypatch.setattr(b.c, "_run_full_quality_audit", interrupted)
    b.adapter.response = _response(b)
    scope = b.scope()
    assert b.run(scope, once=True)
    assert scope.result["state"] == "AUDIT_INCOMPLETE" and not scope.result["complete"]


def prices(b):
    from tests.test_mcp_streaming import _make_daily_df

    b.adapter.shards = [
        _make_daily_df(["510999.SH"], [pd.Timestamp(DAY)]).assign(amount=1000.0, pre_close=10.0)
    ]
    return ({"code": "510999", "time": ms(DAY), "close": 10.0},)


def coordinate(b):
    from tests.test_gui_manual_qfq_cycle import _Calendar
    from quantstudio.pipeline.qfq_fresh_capture import FakeFreshFetcher
    from quantstudio.pipeline.qfq_resident_orchestrator import QFQResidentOrchestrator
    from quantstudio.pipeline.qfq_orchestrator_types import QFQOrchestratorConfig

    cfg = {
        "enabled": True,
        "require_bootstrap": False,
        "factor_refresh_enabled": False,
        "price_source": "mcp",
    }
    b.c.tasks_cfg["qfq_orchestrator"] = cfg
    cfg = QFQOrchestratorConfig.from_dict(cfg)
    b.c._qfq_cfg_obj = cfg
    aux = b.folder / "qfq_aux.db"
    b.c._qfq_orch = QFQResidentOrchestrator(
        cfg,
        main_db=str(b.db),
        aux_db=str(aux),
        fetcher=FakeFreshFetcher({}),
        calendar=_Calendar(),
        watermark_advancer=b.writer.advance_watermark,
    )
    return b.c._qfq_orch


@pytest.mark.parametrize("case", ["S02", "S03", "F03", "F05", "F05-equal", "F05-lower"], ids=case_id)
def test_prices(make_collector, case, tmp_path):
    if case == "S02":
        from tests import test_qfq_reanchor_batch2 as a

        control = make_collector("stock_daily", prices=True)
        calendar = a.CalendarService(
            main_db=control.db, calendar_provider=a._FakeCalendarProvider(a.OPEN_DAYS)
        )
        a._persist_full_window(calendar, a.OPEN_DAYS)
        env = SimpleNamespace(conn=control.conn, calendar=calendar)
        try:
            code = "600875"
            preclose = dict(a.PRECLOSE_EXD5)
            preclose[a.D5] = 9.8
            a._seed_security(env.conn, code, preclose=preclose)
            a._seed_security(env.conn, "000001", preclose=a.PRECLOSE_EXD5)
            scale = a._scales_exd5(a.F_600875)
            initial = a._snap(env.conn, "stock_daily")
            result = a.apply_reanchor_for_security(
                env.conn,
                asset_type="STOCK",
                code=code,
                fresh_daily=a._fresh_daily(code, scale),
                calendar=env.calendar,
                freqs=("1min",),
                golden_minutes=a._golden_minutes(scale),
                ex_dates_ms=(a.D5,),
                list_date_ms=a.D1,
            )
            assert result.status == "committed"
            after = a._snap(env.conn, "stock_daily")
            a._assert_nonfront_unchanged(initial, after)
            mask = (initial.code == code) & (initial.time != a.D5)
            assert not initial[mask].equals(after[mask])
            assert initial[initial.code != code].equals(after[after.code != code])
            from tests.test_full_scope import record_metric

            difference = (
                after.loc[mask, "close_front"].to_numpy() - initial.loc[mask, "close_front"].to_numpy()
            )
            record_metric(
                "S02",
                control_window="D5",
                outside_close_front_deltas=difference.tolist(),
                control_status=result.status,
                other_security_unchanged=True,
            )
            # Same two securities with identical pre-window contents in a second disposable root.
            protected = make_collector("stock_daily", prices=True)
            a._seed_security(protected.conn, code, preclose=preclose)
            a._seed_security(protected.conn, "000001", preclose=a.PRECLOSE_EXD5)
            pd.testing.assert_frame_equal(initial, a._snap(protected.conn, "stock_daily"))
            previous_minutes = a._snap(protected.conn, "stock_minutes")
            coordinate(protected)
            window = protected.scope(
                start_date=a.DAYS5[-1],
                end_date=a.DAYS5[-1],
                expected=({"code": code, "time": a.D5, "close": 9.9},),
            )
            window.dependency_proof = dict(
                ticket=window.ticket, valuation_since="2026-06-01", namechange_verified=True
            )
            window.cycle_proof = dict(
                exclusive=window.ticket,
                no_external_changes=True,
                factor_version=window._factor_version(protected.folder / "qfq_aux.db"),
            )
            assert not protected.run(window)
            assert window.result["reason"] == "QFQ_SCOPE" and not protected.adapter.calls
            pd.testing.assert_frame_equal(initial, a._snap(protected.conn, "stock_daily"))
            pd.testing.assert_frame_equal(previous_minutes, a._snap(protected.conn, "stock_minutes"))
            assert (
                protected.progress() == []
                and not protected.conn.execute("SELECT * FROM qfq_watermark_intent").fetchall()
            )

        finally:
            env.conn.close()
    b = make_collector("etf_daily")
    expected = prices(b)
    if case == "F03":
        scope = b.scope(expected=expected + ({"code": "510998", "time": ms(DAY), "close": 10.0},))
        assert not b.run(scope)
        assert scope.result["reason"] == "INCOMPLETE" and scope.written == 1, str(scope.result)
        assert not b.progress() and len(b.records()) == 1
        return
    orch = coordinate(b)
    if case.startswith("F05-"):
        b.writer.advance_watermark(
            "mcp", b.table, "daily", str(ms(DAY if case == "F05-equal" else POST)), "old"
        )
    before = b.progress()
    scope = b.scope(expected=expected)
    scope.cycle_proof = dict(
        exclusive=scope.ticket,
        no_external_changes=case != "S02",
        factor_version=scope._factor_version(b.folder / "qfq_aux.db"),
    )
    if case == "F05":
        orch.watermark_advancer = None
    ok = b.run(scope)
    if case == "S02":
        assert not ok and scope.result["reason"] == "QFQ_SCOPE" and not b.adapter.calls
        assert not b.records() and not b.progress()
        return
    assert ok and scope.result["complete"], str(scope.result)
    assert scope.result["gate"] == "finalized"
    if case.startswith("F05-"):
        assert b.progress() == before
        assert not b.conn.execute("SELECT * FROM qfq_watermark_intent").fetchall()
    else:
        assert b.progress()[0][3] == ms(DAY)


@pytest.mark.parametrize(
    "case",
    ["intent", "written", "audit", "progress", "final", "busy"],
    ids=lambda c: case_id("R03-" + c),
)
def test_recovery_without_reissue(make_collector, case, monkeypatch):
    b = make_collector()
    b.adapter.response = _response(b)
    scoped = b.scope()
    seq = {
        "intent": "INTENT",
        "written": "DATA_COMMITTED",
        "audit": "AUDIT",
        "progress": "PROGRESS",
        "final": "FINAL",
    }
    append = b.store.append

    class Crash(BaseException):
        pass

    def interrupt(*args, **kw):
        if args[3] == seq[case]:
            raise Crash()
        return append(*args, **kw)

    if case == "busy":
        with scoped.exclusive(b.c):
            blocked = b.scope()
            assert not b.run(blocked) and blocked.result["reason"] == "IN_FLIGHT"
            assert not b.adapter.calls
        return
    monkeypatch.setattr(b.store, "append", interrupt)
    with pytest.raises(Crash):
        b.run(scoped)
    monkeypatch.setattr(b.store, "append", append)
    if case == "intent":
        assert not b.adapter.calls and not b.records()
        return
    previous = b.progress(), b.records(), b.batch()
    assert len(previous[1]) == 1 and len(b.adapter.calls) == 1
    retry = b.scope(attempt_id=scoped.attempt_id, previous_digest=scoped.previous_digest)
    result = retry.reconcile(b.c, release_ref="fixture-process-exited")
    assert result["phase"] == ("IN_DOUBT" if case == "written" else "RECONCILED"), str(result)
    assert result["detail"]["complete"] is False
    assert (b.progress(), b.records(), b.batch()) == previous and len(b.adapter.calls) == 1


@pytest.mark.parametrize(
    "case",
    ["self", "changed", "invalid", "version", "wrong-scope", "truncated"],
    ids=lambda c: case_id("T07-" + c),
)
def test_unknown_never_clears(make_collector, case):
    from dataclasses import replace

    b = make_collector("etf_basic")
    before = b.records()
    scope = b.scope(expected=())
    proof = _empty(b)
    scope.empty_proof = {
        "self": scope.ticket,
        "changed": replace(proof, count=1),
        "invalid": replace(proof, complete=False),
        "version": replace(proof, snapshot="other"),
        "wrong-scope": replace(proof, start=PRE),
        "truncated": proof,
    }[case]
    if case == "truncated":
        b.adapter.metadata["truncated"] = True
    assert not b.run(scope)
    assert b.records() == before and not b.progress()
    assert b.batch()[0][0] == "failed"


@pytest.mark.parametrize("relation", [-1, 0, 1], ids=lambda r: case_id("F03-revision-" + str(r)))
def test_existing_revision(make_collector, relation):
    b = make_collector()
    b.conn.execute(
        "INSERT INTO index_daily(code,time,close,data_source) VALUES ('000001',?,11.0,'mcp')", [ms(DAY)]
    )
    b.adapter.response = _response(b)
    scope = b.scope()
    scope.revision_proof = dict(
        ticket=scope.ticket, authority="isolated-independent", stored=2, incoming=2 + relation
    )
    ok = b.run(scope)
    assert ok == (relation > 0), str(scope.result)
    assert b.conn.execute("SELECT close FROM index_daily").fetchone()[0] == (
        10.0 if relation > 0 else 11.0
    )


@pytest.mark.parametrize(
    "case", ["newer-first", "duplicate", "cancel", "prior", "held"], ids=lambda c: case_id("S03-" + c)
)
def test_stream_outcomes(make_collector, case, monkeypatch):
    from quantstudio.pipeline.task_resume import TaskCancelled

    b = make_collector("etf_daily")
    target = prices(b)
    later = b.adapter.shards[0].copy()
    later["trade_date"] = pd.Timestamp(POST)
    if case in ("newer-first", "duplicate", "cancel"):
        b.adapter.shards.insert(0, later if case != "duplicate" else b.adapter.shards[0].copy())
        scope = b.scope(
            expected=target + ({"code": "510999", "time": ms(POST), "close": 10.0},), end_date=POST
        )
        if case == "cancel":
            with pytest.raises(TaskCancelled):
                b.c.execute_task(
                    b.task, mode="full_range", full_scope=scope, cancel_check=lambda: scope.written == 1
                )
            assert not b.progress() and scope.result["state"] == "INTERRUPTED"
        elif case == "duplicate":
            assert not b.run(scope) and not b.progress() and scope.result["reason"] == "DUPLICATE"
        else:
            assert b.run(scope), str(scope.result)
            assert b.progress()[0][3] == ms(POST) and len(b.records()) == 2
        return
    orch = coordinate(b)
    scope = b.scope(expected=target)
    scope.cycle_proof = dict(
        exclusive=scope.ticket,
        no_external_changes=True,
        factor_version=scope._factor_version(b.folder / "qfq_aux.db"),
    )
    if case == "prior":
        b.c._qfq_cycle_id = "foreign"
        assert not b.run(scope) and not b.adapter.calls
        assert b.c._qfq_cycle_id == "foreign"
    else:
        monkeypatch.setattr(
            orch, "_qfq_gate", lambda *args, **kwargs: (False, {"passed": False, "reasons": ["held"]})
        )
        assert b.run(scope)
        assert not scope.result["complete"] and scope.result["state"] == "HELD" and not b.progress()


@pytest.mark.parametrize("case", ["index", "pt", "snap"], ids=lambda c: case_id("S05-real-" + c))
def test_real_quality_report(make_collector, case):
    b = make_collector({"index": "index_daily", "pt": "demo", "snap": "etf_basic"}[case])
    b.c._run_full_quality_audit = ResidentCollector._run_full_quality_audit.__get__(b.c)
    b.adapter.response = _response(b)
    scope = b.scope()
    ok = b.run(scope, once=case != "pt")
    assert ok and scope.result["audit_run"], str(scope.result)
    assert b.c._last_quality_audit["scope"] == "task"
    assert b.c._last_quality_audit["tables_audited"] == 1
    if b.c._last_quality_audit["incomplete"] or not scope.result["audit_ok"]:
        assert not scope.result["complete"]
    else:
        assert scope.result["complete"]


@pytest.mark.parametrize(
    "case", ["all", "disabled", "table", "global", "strict", "none"], ids=lambda c: case_id("S05-" + c)
)
def test_audit_controls(make_collector, case, monkeypatch):
    b = make_collector()
    b.adapter.response = _response(b)
    sc = b.scope()
    if case == "none":
        response = b.c.run_once(b.task["name"], mode="full_range", quality_audit="none", full_scope=sc)
        assert not response["task_ok"] and not response["audit_run"]
        assert not b.adapter.calls
        return
    if case in ("all", "disabled"):
        if case == "all":
            monkeypatch.setenv("QS_AUDIT_SCOPE", "all")
        else:
            b.c.tasks_cfg["health_check"] = {"full_quality_after_run": False}
        assert not b.run(sc) and not b.adapter.calls and not b.records()
        return

    def fail_audit(*, tables):
        b.audits.append(tables)
        b.c._last_quality_audit = {
            "audit_table_ok": case == "global",
            "audit_global_ok": case != "global",
            "incomplete": False,
        }
        return False

    b.c._run_full_quality_audit = fail_audit
    if case == "strict":
        monkeypatch.setenv("QS_AUDIT_STRICT_FAIL", "1")
    assert b.run(sc) == (case != "strict")
    assert not sc.result["complete"] and sc.result["audit_table_ok"] == (case == "global")
    assert len(b.audits) == 1


@pytest.mark.parametrize(
    "case", ["bad-code", "date", "interrupted", "legacy"], ids=lambda c: case_id("S04-" + c)
)
def test_first_pass(make_collector, case):
    from tests.test_mcp_streaming import _make_daily_df

    b = make_collector("etf_daily")
    adapter = b.adapter
    raw = _make_daily_df(
        ["510998.SH" if case == "bad-code" else "510999.SH"],
        [pd.Timestamp(POST if case == "date" else DAY)],
    )
    raw["amount"] = 1000.0
    raw["pre_close"] = 10.0
    raw["adj_factor"] = 1.1
    file = b.folder / "one.parquet"
    raw.to_parquet(file, index=False)
    import hashlib

    adapter.enable_qfq_restore = True
    adapter.enable_adj_coldstart = False
    adapter.export_cache = False
    adapter._coldstart_done = set()
    adapter._adj_latest_cache = {}
    adapter._landing_root = b.folder
    adapter.endpoint = "offline"
    adapter.qfq_aux_override = None if case == "legacy" else b.folder / "qfq_aux.db"
    manifest = ((str(file), hashlib.sha256(file.read_bytes()).hexdigest()),)
    adapter.verified_shards = manifest
    adapter._resolve_shard_paths = lambda *args: ([file], "offline-job")
    sc = b.scope(
        expected=({"code": "510999", "time": ms(DAY), "close": 10.0},),
        factor_expectations=(("510999", ms(DAY), 1.1),),
    )
    sc.cycle_proof.update(shards_bound=sc.ticket, shards=manifest)

    def first(table, start, end, **kw):
        adapter.calls.append((table, start, end))
        meta, it = MCPAdapter.fetch_table_streaming(adapter, table, start, end, **kw)
        if case == "interrupted":
            raise ConnectionError("after first pass")
        return dict(meta, **adapter.metadata), it

    adapter.fetch_table_streaming = first

    def factors():
        with closing(sqlite3.connect(b.folder / "qfq_aux.db")) as db:
            return db.execute("SELECT code,time,adj_factor FROM fund_adj ORDER BY code,time").fetchall()

    old = factors()
    ok = b.run(sc)
    if case in ("bad-code", "date"):
        assert not ok and sc.result["reason"] == "AUX_SCOPE", str(sc.result)
        assert not adapter.calls and factors() == old
    elif case == "interrupted":
        assert not ok and factors() == [("510999", ms(DAY), 1.1)], str(sc.result)
        assert not b.records() and not b.progress()
    else:
        assert ok and sc.result["complete"], str(sc.result)
        assert b.progress()[0][3] == ms(DAY) and factors() == [("510999", ms(DAY), 1.1)]


@pytest.mark.parametrize("strategy", ["pre", "fallback", "dynamic"], ids=case_id)
@pytest.mark.parametrize("day", [PRE, DAY, POST], ids=lambda x: case_id("F05-" + x))
def test_generation_routes(make_collector, monkeypatch, strategy, day):
    if strategy == "dynamic":
        monkeypatch.setenv("QS_QFQ_NEW_DB_SCHEMA", "2.2")
    b = make_collector("etf_daily")
    expected = prices(b)
    orch = coordinate(b)
    conn = b.conn
    if strategy == "dynamic":
        from quantstudio.pipeline.qfq_orchestrator_types import QFQOrchestratorConfig
        from quantstudio.pipeline.qfq_resident_orchestrator import QFQResidentOrchestrator
        from quantstudio.pipeline.qfq_fresh_capture import FakeFreshFetcher
        from tests.test_gui_manual_qfq_cycle import _Calendar

        cut = "cut-fixture"
        aux = b.folder / "qfq_aux.db"
        conn.execute(
            """INSERT INTO qfq_source_cutover
            (cutover_id,price_source,source_generation,cutover_time,baseline_version,
             schema_version,config_hash,aux_db_path,status,evidence_path,created_at,updated_at)
            VALUES (?,'mcp','mcp-gen1',now(),'b1','reanchor-2.2','cfg',?,'active','ev',now(),now())""",
            [cut, str(aux)],
        )
        conn.execute("INSERT INTO qfq_active_cutover VALUES('mcp',?,now())", [cut])
        route = b.folder / "qfq_aux_paths.json"
        route.write_text(
            json.dumps(dict(released=True, default=str(aux), generations={"mcp-gen1": str(aux)}))
        )
        cfg = dict(
            b.c.tasks_cfg["qfq_orchestrator"],
            generation_mode="dynamic",
            source_generation="mcp-gen1",
            cutover_id=cut,
        )
        b.c._qfq_cfg_obj = QFQOrchestratorConfig.from_dict(cfg)
        b.c.qfq_aux_paths_config = route
        b.c.tasks_cfg["qfq_orchestrator"] = cfg
        b.task.update(generation="mcp-gen1", cutover_id=cut)
        orch = QFQResidentOrchestrator(
            b.c._qfq_cfg_obj,
            main_db=str(b.db),
            aux_db=str(aux),
            fetcher=FakeFreshFetcher({}),
            calendar=_Calendar(),
            watermark_advancer=lambda *a: pytest.fail("dynamic path used injected writer"),
        )
        orch.qfq_aux_paths_config = route
        b.c._qfq_orch = orch
    if strategy == "fallback":
        orch.watermark_advancer = None
    conn.execute(
        """INSERT INTO source_watermark(source,table_name,freq,last_date,last_batch_id,updated_at,
      source_generation,cutover_id) VALUES ('mcp','etf_daily','daily',?,'prior',now(),?,?)""",
        [ms(day), b.task["generation"], b.task["cutover_id"]],
    )
    before = b.progress()
    calls = []
    for name in ("defer_watermark", "_advance_watermark"):
        orig = getattr(orch, name)

        def track(*args, prior=orig, method=name, **kwargs):
            calls.append(method)
            return prior(*args, **kwargs)

        monkeypatch.setattr(orch, name, track)
    sc = b.scope(expected=expected)
    sc.cycle_proof = dict(
        exclusive=sc.ticket,
        no_external_changes=True,
        factor_version=sc._factor_version(b.folder / "qfq_aux.db"),
    )
    assert b.run(sc) and sc.result["complete"], str(sc.result)
    if day == PRE:
        assert calls == ["defer_watermark", "_advance_watermark"]
        assert b.progress()[0][3] == ms(DAY)
        if strategy == "dynamic":
            assert len(b.progress()[0]) == 9 and b.progress()[0][-1] == sc.result["batch_id"]
    else:
        assert not calls and before == b.progress()


@pytest.mark.parametrize(
    "case", ["missing", "insert-error", "audit-busy", "schema-pk"], ids=lambda v: case_id("P04-" + v)
)
def test_replacement_edges(make_collector, case):
    b = make_collector("demo")
    if case == "insert-error":
        b.conn.execute(
            "CREATE OR REPLACE TABLE demo(code VARCHAR PRIMARY KEY,value BIGINT CHECK(value<2))"
        )
        b.conn.execute("INSERT INTO demo VALUES ('old',1)")
    sc = b.scope()
    b.adapter.response = _response(b)
    if case == "missing":
        b.conn.execute("DROP TABLE demo")
    if case == "schema-pk":
        b.conn.execute("CREATE OR REPLACE TABLE demo AS SELECT * FROM demo")
    if case == "audit-busy":
        with closing(sqlite3.connect(b.c.batch_audit.db_path)) as c:
            c.execute("BEGIN IMMEDIATE")
            ok = b.run(sc)
            c.rollback()
        assert not ok and sc.result["audit_failure"] == "AUDIT_UNAVAILABLE"
        assert not sc.result["complete"] and not b.progress()
    else:
        assert not b.run(sc) and not b.progress()
        if case == "missing":
            assert not b.conn.execute(
                "SELECT 1 FROM duckdb_tables() WHERE table_name='demo'"
            ).fetchall()
        else:
            assert b.records() == [("old", 1)], str(sc.result)


@pytest.mark.parametrize(
    "case",
    ["mutation", "drift", "keys", "outside", "codes", "suspended"],
    ids=lambda v: case_id("F01-" + v),
)
def test_scope_provenance(make_collector, case):
    b = make_collector()
    b.adapter.response = _response(b)
    sc = b.scope(codes=("000002",) if case == "codes" else ("ALL",))
    if case == "mutation":
        sc.end_date = POST
    elif case == "drift":
        b.adapter.scope_version = "v2"
    elif case == "keys":
        b.adapter.response["ts_code"] = "000002.SZ"
    elif case == "outside":
        b.adapter.response["trade_date"] = POST
    elif case == "suspended":
        sc.clock = lambda: datetime.fromisoformat("2026-12-14T09:30:00+08:00")
    assert not b.run(sc) and b.records() == [] and b.progress() == [], str(sc.result)
    if case in ("mutation", "drift", "suspended"):
        assert not b.adapter.calls


@pytest.mark.parametrize(
    "case", ["stale-attempt", "wrong-instance", "cancelled"], ids=lambda v: case_id("H01-" + v)
)
def test_query_boundaries(make_collector, case):
    from quantstudio.pipeline.task_resume import TaskCancelled

    b = make_collector("demo")
    sc = b.scope()
    b.adapter.response = _response(b)
    if case == "cancelled":
        with pytest.raises(TaskCancelled):
            b.c.execute_task(b.task, mode="full_range", full_scope=sc, cancel_check=lambda: True)
        assert not b.adapter.calls and not b.progress()
        assert (
            fs.read_full_scope_result(b.store.instance, sc.attempt_id)["units"][0]["phase"] == "FAILED"
        )
    else:
        assert b.run(sc)
        if case == "stale-attempt":
            assert b.run(b.scope())
            old = fs.read_full_scope_result(b.store.instance, sc.attempt_id)
            assert not old["units"][0]["current"]
        else:
            other = make_collector("demo")
            assert fs.read_full_scope_result(other.store.instance, sc.attempt_id)["state"] == "UNKNOWN"


@pytest.mark.parametrize(
    "case", ["QFQ_SCOPE", "IN_FLIGHT", "NO_CYCLE", "FAIL", "CANCEL"], ids=lambda c: case_id("S03-" + c)
)
def test_cycle_admission(make_collector, case, monkeypatch):
    from quantstudio.pipeline.task_resume import TaskCancelled

    b = make_collector("etf_daily")
    expected = prices(b)
    orch = coordinate(b)
    scope = b.scope(expected=expected)
    scope.cycle_proof = dict(
        exclusive=scope.ticket,
        no_external_changes=True,
        factor_version=scope._factor_version(b.folder / "qfq_aux.db"),
    )
    if case == "IN_FLIGHT":
        orch.defer_watermark(
            b.conn,
            cycle_id="prior",
            source="mcp",
            table=b.table,
            freq="daily",
            candidate_watermark=ms(PRE),
        )
    elif case == "QFQ_SCOPE":
        from dataclasses import replace

        b.c._qfq_cfg_obj = replace(b.c._qfq_cfg_obj, factor_refresh_enabled=True)
    elif case == "NO_CYCLE":
        monkeypatch.setattr(b.c, "qfq_begin_cycle", lambda: None)
    elif case == "FAIL":
        b.adapter.error = ConnectionError("fixture disconnected")
    before = b.conn.execute("SELECT * FROM qfq_watermark_intent").fetchall()
    if case == "CANCEL":
        with pytest.raises(TaskCancelled):
            b.c.execute_task(b.task, mode="full_range", full_scope=scope, cancel_check=lambda: True)
    else:
        assert not b.run(scope), str(scope.result)
    assert len(b.adapter.calls) == int(case == "FAIL")
    assert not b.records() and not b.progress()
    assert b.conn.execute("SELECT * FROM qfq_watermark_intent").fetchall() == before
    assert b.c._last_qfq_cycle_summary is None


@pytest.mark.parametrize(
    "case", ["same-day", "out-of-session"], ids=lambda c: case_id("T15-minute-" + c)
)
def test_minute_replay(make_collector, case, monkeypatch):
    from test_mcp_streaming import _make_daily_df

    b = make_collector("etf_minutes")
    rows = []
    b.adapter.shards = []
    for minute in ("09:31", "09:32" if case == "same-day" else "15:30"):
        instant = DAY + " " + minute + ":00"
        df = _make_daily_df(["510999.SH"], [pd.Timestamp(instant)]).rename(
            columns={"trade_date": "trade_time"}
        )
        df["amount"] = 10000.0
        df["freq"] = "1min"
        b.adapter.shards.append(df)
        rows.append(dict(code="510999", time=ms(instant), freq="1min", close=10.0))
    b.writer.advance_watermark("mcp", b.table, "1min", str(ms(POST)), "previous")
    previous = b.progress()

    def fail(*a, **kw):
        pytest.fail("unexpected watermark advance")

    monkeypatch.setattr(b.writer, "advance_watermark", fail)
    sc = b.scope(expected=tuple(rows))
    ok = b.run(sc)
    if case == "same-day":
        assert ok and sc.result["complete"], str(sc.result)
        actual = b.records()
        assert len(actual) == 2
        repeat = b.scope(expected=tuple(rows))
        assert b.run(repeat) and repeat.result["complete"], str(repeat.result)
        # Volatile audit timestamps are not business columns.
        names = [col[0] for col in b.conn.execute("SELECT * FROM etf_minutes LIMIT 0").description]
        for col, old, new in zip(names, zip(*actual), zip(*b.records())):
            if col != "update_time":
                assert old == new, col
    else:
        assert not ok and sc.result["reason"] == "OUTSIDE_SESSION", str(sc.result)
        assert len(b.records()) == 1
    assert b.progress() == previous


@pytest.mark.parametrize("case", ["mask", "empty", "scope"], ids=lambda c: case_id("S01-" + c))
def test_dependency_boundary(make_collector, case):
    b = make_collector("stock_daily")
    if case == "empty":
        b.conn.execute("DELETE FROM stock_namechange")
    scope = b.scope(expected=())
    scope.dependency_proof = dict(
        ticket="foreign" if case == "scope" else scope.ticket,
        valuation_since="2026-06-01",
        namechange_verified=case != "mask",
    )
    assert not b.run(scope)
    assert scope.result["reason"] == "DEPENDENCY" and not b.adapter.calls
    assert not b.records() and not b.progress()


@pytest.mark.parametrize("case", ["scope", "lower"], ids=lambda c: case_id("F01-code-" + c))
def test_requested_subset(make_collector, case):
    b = make_collector()
    b.writer.advance_watermark("mcp", b.table, "daily", str(ms(POST)), "already-current")
    b.conn.execute(
        "INSERT INTO index_daily(code,time,close,data_source) VALUES ('000002',?,20,'mcp')", [ms(DAY)]
    )
    b.adapter.response = _response(b)
    sc = b.scope(codes=("000001",))
    if case == "lower":
        b.adapter.response["trade_date"] = PRE
    ok = b.run(sc)
    assert ok == (case == "scope"), str(sc.result)
    assert b.adapter.calls[0][-1] == ["000001"]
    assert b.conn.execute("SELECT close FROM index_daily WHERE code='000002'").fetchone() == (20.0,)
    assert b.progress()[0][4] == "already-current"


def _no_snapshot_price(make_collector, *, with_factor=False):
    b = make_collector("etf_daily", empty_factors=True)
    expected = prices(b)
    if not with_factor:
        b.adapter.shards[0] = b.adapter.shards[0].drop(columns=["adj_factor"])
    assert ("adj_factor" in b.adapter.shards[0]) == with_factor
    coordinate(b)
    scope = b.scope(expected=expected)
    scope.cycle_proof = dict(
        exclusive=scope.ticket,
        no_external_changes=True,
        factor_version=scope._factor_version(b.folder / "qfq_aux.db"),
    )
    return b, scope


@pytest.mark.parametrize("with_factor", [False, True], ids=[
    case_id("U4-02e-skip"), case_id("U4-02e-reject-before-selfcheck")
])
def test_u4_missing_snapshot(make_collector, with_factor, monkeypatch, caplog):
    """An empty factor table and no input factor must reach the real self-check."""
    b, scope = _no_snapshot_price(make_collector, with_factor=with_factor)
    hits = []
    snapshot = b.c._qfq_snapshot_kwargs
    fallback = b.c._load_qfq_global_snapshot

    def observe(table, batch):
        values = snapshot(table, batch)
        hits.append(("initial" if not hits else "refresh", values["adj_latest_map"]))
        return values

    def reload_snapshot(table):
        values = fallback(table)
        hits.append(("fallback", values[0]))
        return values

    monkeypatch.setattr(b.c, "_qfq_snapshot_kwargs", observe)
    monkeypatch.setattr(b.c, "_load_qfq_global_snapshot", reload_snapshot)
    assert b.c.batch_audit.db_path == Path(b.c.data_cfg["batch_audit_path"]) == b.audit_path
    ok = b.run(scope)
    assert b.adapter.calls and hits[:2] == [("initial", {}), ("refresh", {})]
    with closing(sqlite3.connect(b.audit_path.as_uri() + "?mode=ro", uri=True)) as audit:
        checks = audit.execute(
            "SELECT table_name, status, sampled, bad, skipped, unknown_rows, anchor_source "
            "FROM qfq_selfcheck_log WHERE batch_id=?", [scope.result["batch_id"]]
        ).fetchall()
    if with_factor:
        assert not ok and not b.records() and not b.progress()
        assert len(hits) == 2 and not checks
        assert "_apply_qfq" in caplog.text or scope.result.get("error_type") == "ValueError"
    else:
        assert hits[2:] == [("fallback", {})]
        assert checks == [("etf_daily", "skipped_no_snapshot", 0, 0, 0, 0, "caller")]
        assert scope.passed == scope.written == 1 and scope.rejected == 0
        assert len(b.records()) == 1
        assert b.conn.execute("SELECT code,time,close FROM etf_daily").fetchall() == [
            ("510999", ms(DAY), 10.0)
        ]
        assert ok, scope.result


# SPEC-T3-FULL-001: keep the actual resolver, adapter, watermark read and transport
# serialization. Only the last, offline transport hop is synthetic.
@pytest.fixture
def u2_local(make_collector, monkeypatch, caplog, tmp_path):
    import base64
    import hashlib
    import io
    import logging
    from quantstudio.pipeline import daemon
    from quantstudio.pipeline.sources import mcp_adapter
    from quantstudio.pipeline.mcp import client

    caplog.set_level(logging.INFO, logger=daemon.logger.name)
    monkeypatch.setenv("QUANTSTUDIO_RESUME_DIR", str(tmp_path / "resume"))
    log = []
    options = SimpleNamespace(
        local="2026-12-14", shanghai="2026-12-14", midnight=False, stop=False,
        pages=[[]], updates=[], artifacts={}, tick=0,
    )

    def note(tag, *data):
        log.append((tag, *data))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            day = options.shanghai if tz else options.local
            if options.midnight:
                day = "2026-12-14" if options.tick == 0 else "2026-12-15"
            options.tick += 1
            note("clock", day, str(tz))
            hour = ("T23:59:59" if options.tick==1 else "T00:00:01") if options.midnight else "T12:00:00"
            return cls.fromisoformat(day + hour).replace(tzinfo=tz)

    monkeypatch.setattr(daemon, "datetime", Clock)

    def offline_key(*args, **kwargs):
        note("key_boundary")
        if options.stop:
            raise PermissionError("offline denial before credential access")
        return "local-fixture"

    monkeypatch.setattr(mcp_adapter, "load_mcp_api_key", offline_key)
    monkeypatch.setattr(client, "load_mcp_api_key", offline_key)

    def transport(session, endpoint, *, headers, json, timeout, stream):
        import json as codec
        assert endpoint == "https://example.invalid/mcp"
        method = json["method"]
        note("rpc", method, json.get("id"))
        if method == "initialize":
            result = {"serverInfo": {"name": "offline", "version": "1"}}
        elif method == "notifications/initialized":
            return SimpleNamespace(status_code=202, headers={})
        else:
            assert method == "tools/call"
            tool, args = json["params"]["name"], json["params"]["arguments"]
            note("tool", tool, dict(args), json.get("id"))
            if tool == "query_updated_since":
                result = {"updates": options.updates}
            elif tool == "fetch_page":
                idx = int(args["cursor"] or 0)
                result = dict(rows=options.pages[idx],
                              next_cursor=str(idx+1) if idx+1 < len(options.pages) else "")
            elif tool == "create_export_job":
                ref = "local-" + str(len(options.artifacts))
                day = args["time_start"][:10]
                if args["dataset_id"] == "stock_daily_basic":
                    # A4 and the main window must be distinguishable on disk.
                    dates = ["20261204"] if day == "2026-12-04" else [
                        v for v in ("20261208", "20261209", "20261210", "20261211", "20261214")
                        if v >= day.replace("-", "")
                    ]
                    rows = [dict(ts_code="600000.SH", trade_date=v, float_share=10000.,
                                 total_share=20000., circ_mv=500., total_mv=1000.) for v in dates]
                else:
                    assert args["dataset_id"] == "llm_text_events_enriched"
                    rows = [dict(ts_code="600000.SH", trade_date=max(day.replace("-", ""), "20261208"), score=8)]
                buf = io.BytesIO()
                pd.DataFrame(rows).to_parquet(buf, index=False)
                options.artifacts[ref] = (len(rows), buf.getvalue())
                result = {"manifest_ref": ref}
            elif tool in {"get_manifest", "get_artifact"}:
                ref = args["job_id"]
                count, data = options.artifacts[ref]
                sha = hashlib.sha256(data).hexdigest()
                if tool == "get_manifest":
                    result = dict(job_id=ref, status="ready", total_rows=count, shards=[
                        dict(shard_id="0", parquet_uri=f"artifact://{ref}/0", rows=count, sha256=sha)
                    ])
                else:
                    result = dict(job_id=ref, content_base64=base64.b64encode(data).decode(),
                                  sha256=sha, size_bytes=len(data))
            else:
                raise AssertionError(tool)
        return SimpleNamespace(
            status_code=200, headers={"Mcp-Session-Id": "fixture"},
            content=codec.dumps(dict(jsonrpc="2.0", id=json["id"], result=result)).encode()
        )

    monkeypatch.setattr(client.requests.Session, "post", transport)

    def observe(owner, attr, tag, fields=lambda args, kw: ()):
        original = getattr(owner, attr)
        def tracked(self, *args, **kw):
            note(tag, *fields(args, kw))
            return original(self, *args, **kw)
        monkeypatch.setattr(owner, attr, tracked)

    prop = MCPAdapter.client
    def access(self):
        note("client_property")
        return prop.fget(self)
    monkeypatch.setattr(MCPAdapter, "client", property(access))
    observe(MCPAdapter, "__init__", "adapter")
    observe(client.MCPClient, "__init__", "client")
    observe(client.MCPClient, "handshake_bounded", "handshake")
    observe(client.MCPClient, "export_dataset", "export",
            lambda a, k: (k.get("time_start"), k.get("time_end")))
    for method in ("fetch_table", "fetch_table_streaming"):
        observe(MCPAdapter, method, method,
                lambda a, k: (*a[:3], k["freq"], k.get("codes")))
    observe(ResidentCollector, "_resolve_source_chain", "resolve")
    observe(ResidentCollector, "_check_cloud_updates_and_repull", "A4")
    observe(ResidentCollector, "qfq_begin_cycle", "cycle")
    old_safe = ResidentCollector._get_safe_watermark
    def safe(self, source, table, freq):
        last = old_safe(self, source, table, freq)
        note("safe", source, table, freq, last)
        return last
    monkeypatch.setattr(ResidentCollector, "_get_safe_watermark", safe)
    old_resume = ResidentCollector._open_day_resume
    def resume(self, task, source, table, freq, start, end):
        note("outer", start, end)
        new = old_resume(self, task, source, table, freq, start, end)
        note("resume", new, end)
        return new
    monkeypatch.setattr(ResidentCollector, "_open_day_resume", resume)

    def create(table="llm_text_events_enriched", *, pt=True):
        b = make_collector(table)
        b.c._adapters.clear()
        b.c.sources_cfg["sources"]["mcp"].update(
            endpoint="https://example.invalid/mcp", enable_qfq_injection=False,
            enable_qfq_restore=False, landing_subdir="isolated-" + b.folder.name,
        )
        b.task.update(name="mcp_"+table+("_pt" if pt else ""), passthrough=pt,
                      source_priority=["mcp"], start_date="2026-12-01")
        b.task.pop("end_date", None)
        b.c._calendar_preflight = lambda: note("calendar")
        b.log, b.options = log, options
        check_range = b.c._date_range_empty

        def observe_range(start, end):
            note("compared", start, end)
            return check_range(start, end)
        monkeypatch.setattr(b.c, "_date_range_empty", observe_range)
        b.items = lambda tag: [row[1:] for row in log if row[0] == tag]
        def invoke(mode=None, entry="direct", cancel_check=None):
            saved = deepcopy(b.c.tasks_cfg)
            original = b.cfg.read_bytes()
            if entry == "alias":
                outcome = b.c.execute_task_with_quality(b.task)
            elif entry == "once":
                result = b.c.run_once(task_name=b.task["name"], quality_audit="none")
                assert len(result) == 7 and result["task_found"] and not result["task_deferred"]
                note("once", result)
                outcome = result["task_ok"]
            elif entry == "internal":
                outcome = b.c._execute_task(b.task)
            else:
                outcome = b.c.execute_task(b.task, mode=mode, run_quality_audit=False,
                                           cancel_check=cancel_check)
            assert b.c.tasks_cfg == saved and b.cfg.read_bytes() == original
            note("result", outcome, b.batch(), b.progress())
            return outcome
        b.invoke = invoke
        return b

    yield create
    print("WM02_TRACE", json.dumps(log, ensure_ascii=False, default=str))


@pytest.mark.parametrize("case", [
    "U2-01a", "U2-02a", "U2-03a", "U2-03b-once", "U2-03b-hot",
    "U2-04a", "U2-07a-alias", "U2-07a-internal", "U2-05d-reversed",
], ids=case_id)
def test_u2_reverse_before_handshake(u2_local, case, caplog):
    b = u2_local()
    outer = case.startswith(("U2-03", "U2-04"))
    entry = {"U2-03b-once": "once", "U2-07a-alias": "alias",
             "U2-07a-internal": "internal"}.get(case, "direct")
    mode = None
    if case == "U2-03b-hot":
        b.c._get_adapter("mcp", b.task)
        assert b.items("handshake")
        b.log.clear()
        mode = "incremental"
    if case == "U2-04a":
        b.options.midnight = True
        b.task.update(start_date="2026-12-13")
    elif outer:
        b.task["end_date"] = "2026-12-12"
    elif case == "U2-02a":
        b.task.update(start_date="2026-12-12", end_date="2026-12-11")
        mode = "incremental"
    else:
        b.task["start_date"] = "2026-12-15"
        if case == "U2-05d-reversed":
            b.task["passthrough"] = False
            mode = "full_range"
    if outer or case == "U2-02a":
        b.writer.advance_watermark("mcp", b.table, "daily",
                                   str(ms("2026-12-14" if outer else "2026-12-09")), "old")
    before = b.progress()
    b.options.stop = True
    assert not b.invoke(mode, entry)
    forbidden = {"resolve", "adapter", "client_property", "key_boundary", "client",
                 "handshake", "rpc", "tool", "fetch_table", "fetch_table_streaming", "A4", "cycle"}
    assert not forbidden.intersection(e[0] for e in b.log), b.log
    assert len(b.items("safe")) == int(outer)
    assert b.progress() == before
    assert b.batch() == [("failed", "FULL_SCOPE_REVERSED_RANGE")]
    with closing(sqlite3.connect(b.audit_path.as_uri()+"?mode=ro", uri=True)) as c:
        batch = c.execute("SELECT batch_id FROM batch_audit").fetchone()[0]
    lines = [r.getMessage() for r in caplog.records if "FULL_SCOPE_REVERSED_RANGE" in r.getMessage()]
    assert len(lines) == 1
    line = lines[0]
    print("WM02_TRACE", json.dumps({"rejection": line}, ensure_ascii=False))
    assert batch in line and "observed=2026-12-14" in line
    assert "configured=" + b.task["start_date"] + ".." + b.task.get("end_date","2026-12-14") in line
    assert ("outer=2026-12-15..2026-12-14" if outer else "outer=未计算") in line
    assert ("reason=outer" if outer else "reason=configured") in line
    assert "request=未发出" in line
    if case == "U2-04a":
        b.options.stop = False
        assert b.invoke()
        assert b.items("fetch_table")[0][2] == "2026-12-15"


@pytest.mark.parametrize("case", [
    "U2-01b", "U2-05a", "U2-05c", "U2-04b", "U2-05d-full",
    "U2-05b", "U2-05b-nodate", "U2-03c-other", "U2-03c-disabled", "U2-03c-unsupported",
], ids=case_id)
def test_u2_actual_transport(u2_local, case):
    page = case.startswith("U2-05b")
    b = u2_local("block_trade" if page else "llm_text_events_enriched")
    mode = "incremental"
    start, end = "2026-12-01", "2026-12-10"
    if case in ("U2-03c-disabled", "U2-03c-unsupported"):
        if case.endswith("disabled"):
            b.c.sources_cfg["sources"]["mcp"]["enabled"] = False
        else:
            b.task["freq"] = "bad-frequency"
        assert not b.invoke(mode)
        assert not b.batch() and not b.items("safe")
        return
    if case == "U2-05c":
        b.options.midnight = True
        b.task.pop("start_date")
        mode = None
        start, end = "2018-01-01", "2026-12-14"
    elif case == "U2-04b":
        b.options.local = "2026-12-13"
        start = end = b.task["start_date"] = "2026-12-14"
    else:
        if page:
            start = "2026-12-08"
            b.task["codes"] = ["600000.SH"]
            rows = [dict(ts_code="600000.SH", trade_date=f"202612{day:02}", score=day)
                    for day in (7, 8, 10, 11)]
            rows.append(dict(ts_code="600001.SH", trade_date="20261209", score=9))
            if case.endswith("nodate"):
                for row in rows:
                    row.pop("trade_date")
            b.options.pages = [rows[:2], rows[2:]]
        if case == "U2-05d-full":
            start = end = "2026-12-08"
            mode = "full_range"
        if case == "U2-01b":
            start, end = "2026-12-10", "2026-12-14"
        b.task.update(start_date=start, end_date=end)
    if case in ("U2-05a", "U2-03c-other", "U2-05d-full"):
        src = "legacy" if case == "U2-03c-other" else "mcp"
        last = "2026-12-07" if case == "U2-05a" else "2026-12-20"
        b.writer.advance_watermark(src, b.table, "daily", str(ms(last)), "seed")
    before = b.progress()
    assert not b.c._adapters
    assert b.invoke(mode)
    if case == "U2-05a":
        assert ("2026-12-08", "2026-12-14") in b.items("compared")
    if case == "U2-05c":
        assert ("2020-01-01", "2026-12-14") in b.items("compared")
    assert b.items("adapter") and b.items("key_boundary") and b.items("client_property")
    assert len(b.items("handshake")) == len(b.items("client")) == 1
    assert b.items("rpc")[0][0] == "initialize"
    assert b.items("fetch_table") == [(b.table, start, end, "daily", b.task["codes"])]
    assert b.batch() == [("success", None)] and b.progress() == before
    if page:
        requests = [a for tool, a, _ in b.items("tool") if tool == "fetch_page"]
        assert [a["cursor"] for a in requests] == ["", "1"]
        assert all("time_start" not in a and "time_end" not in a for a in requests)
        expect = [7, 8, 10, 11] if case.endswith("nodate") else [8, 10]
    else:
        compact = (start.replace("-", ""), end.replace("-", ""))
        assert b.items("export") == [compact]
        jobs = [a for tool, a, _ in b.items("tool") if tool == "create_export_job"]
        assert jobs == [dict(dataset_id=b.table, time_start=start, time_end=end, page_size=50000)]
        client = b.c._adapters["mcp"].client
        assert client.create_export_job(b.table, time_start=compact[0], time_end=compact[1]) == "local-0"
        assert sum(tool == "create_export_job" for tool, _, _ in b.items("tool")) == 1
        expect = [8]
    scores = [row[0] for row in b.conn.execute(f'SELECT score FROM "{b.table}" ORDER BY score').fetchall()]
    b.log.append(("written_scores", scores))
    assert scores == expect


@pytest.mark.parametrize("case", [
    "U2-06a", "U2-06a-default", "U2-06b-missing", "U2-06b-start", "U2-06b-current",
    "U2-06b-ahead", "U2-06c", "U2-06c-cross", "U2-06d-ordinary", "U2-05d-normal-day",
    "U2-05d-normal-span", "U2-05d-normal-open", "U2-07a-batch",
], ids=case_id)
def test_u2_ordinary(u2_local, case):
    b = u2_local("index_daily", pt=False)
    mode = "incremental"
    end = "2026-12-14"
    start = "2026-12-08"
    b.task["end_date"] = "2026-12-01"
    if case in ("U2-06b-missing", "U2-06b-start"):
        if case.endswith("missing"):
            b.task.pop("start_date")
            start = "2020-01-01"
        else:
            start = b.task["start_date"]
            b.task.pop("end_date")
    else:
        latest = "2026-12-14" if case.startswith("U2-06a") else "2026-12-07"
        b.conn.execute("INSERT INTO index_daily(code,time,close,data_source) VALUES (?,?,10,'mcp')", ["000001",ms(latest)])
        last = "2026-12-18" if case.endswith("ahead") else latest
        b.writer.advance_watermark("mcp", b.table, "daily", str(ms(last)), "seed")
    if case.startswith("U2-06a"):
        if case.endswith("default"):
            mode = None
        before = b.progress()
        assert b.invoke(mode)
        assert b.batch() == [("empty", None)] and b.progress() == before
        assert not b.items("fetch_table") and not b.items("A4")
        return
    if case.startswith("U2-06c"):
        b.task["mode"] = "full_range"
        b.options.local = end = "2026-12-13"
        if case.endswith("cross"):
            b.options.midnight = True
            end = "2026-12-15"
    if case.startswith("U2-05d-normal"):
        mode = "full_range"
        b.task["start_date"] = start
        if case.endswith("open"):
            b.task.pop("end_date")
        else:
            end = b.task["end_date"] = start if case.endswith("day") else "2026-12-12"
    b.options.pages = [[dict(ts_code="000001.SH", trade_date="20261208", open=10., high=10.1,
                             low=9.9, close=10., pct_chg=0., vol=500., amount=1000., pre_close=10.)]]
    if case == "U2-07a-batch":
        b.c.tasks_cfg["tasks"].insert(0, dict(name="bad-window", table="block_trade",
            passthrough=True, source="mcp", start_date="2026-12-15"))
        saved = deepcopy(b.c.tasks_cfg)
        got = b.c.run_once(quality_audit="none")
        assert got["task_found"] and not got["task_ok"] and len(got) == 7
        assert b.c.tasks_cfg == saved
        assert b.batch() == [("failed","FULL_SCOPE_REVERSED_RANGE"), ("success",None)]
    else:
        assert b.invoke(mode)
        assert b.batch() == [("success", None)]
    assert b.items("fetch_table") == [(b.table, start, end, "daily", ["ALL"])]
    assert not b.items("fetch_table_streaming")
    assert b.conn.execute("SELECT close FROM index_daily WHERE time=?", [ms("2026-12-08")]).fetchone() == (10.,)
    assert b.progress()[0][3] == ms("2026-12-18" if case.endswith("ahead") else "2026-12-08")
    b.log.append(("stored", b.records(), b.progress()))


@pytest.mark.parametrize("case", [
    "U2-06d-no-cursor", "U2-06d-repair", "U2-06d-resume", "U2-06d-repair-resume",
    "U2-06d-version", "U2-06d-read-error",
], ids=case_id)
def test_u2_a4_and_stream_resume(u2_local, case, monkeypatch):
    from quantstudio.pipeline.task_resume import TaskResumeCursor, UNIT_TRADE_DATE
    from quantstudio.pipeline.update_detector import save_last_sync

    b = u2_local("stock_float_share", pt=False)
    last = str(ms("2026-12-07"))
    b.writer.advance_watermark("mcp", b.table, "daily", last, "seed")
    hit = case.endswith("resume")
    for day in ([7, 8, 9, 10] if hit else [7]):
        stamp = ms(f"2026-12-{day:02}")
        b.conn.execute("INSERT INTO stock_float_share(code,end_date,ann_date,free_share,total_share,data_source) "
                       "VALUES ('600000',?,?,10000,20000,'mcp')",[stamp,stamp])
    repair = "repair" in case
    save_last_sync(b.conn,b.table,"2026-12-01T00:00:00Z")
    if repair:
        b.options.updates = [dict(table_name=b.table, update_source="repair", trade_date="2026-12-04")]
    start, end = "2026-12-08", "2026-12-14"
    if hit or case.endswith(("version", "read-error")):
        cursor = TaskResumeCursor(b.task["name"], "incremental", start, end, last)
        cursor.advance(UNIT_TRADE_DATE, str(ms("2026-12-10")))
        data = json.loads(cursor.path.read_text(encoding="utf8"))
        if case.endswith("version"):
            data["schema_version"] = -1
            cursor.path.write_text(json.dumps(data), encoding="utf8")
        if case.endswith("read-error"):
            def broken(self):
                raise OSError("synthetic cursor read")
            monkeypatch.setattr(TaskResumeCursor, "_read", broken)
        b.log.append(("cursor_before", data))
    check = None if case.endswith("no-cursor") else (lambda: False)
    assert b.invoke("incremental", cancel_check=check)
    expected = "2026-12-11" if hit else start
    assert b.items("outer") == [(start,end)]
    assert b.items("resume") == [(expected,end)]
    assert b.items("fetch_table_streaming") == [(b.table, expected, end, "daily", ["ALL"])]
    assert b.items("fetch_table") == (
        [(b.table,"2026-12-04","2026-12-04","daily",["ALL"])] if repair else []
    )
    assert [a for tool,a,_ in b.items("tool") if tool == "query_updated_since"] == [
        {"since":"2026-12-01T00:00:00Z"}
    ]
    windows = ([("2026-12-04T00:00:00","2026-12-05T00:00:00")] if repair else []) + [
        (expected+"T00:00:00","2026-12-15T00:00:00")]
    assert b.items("export") == windows
    jobs = [a for tool,a,_ in b.items("tool") if tool == "create_export_job"]
    assert [(a["time_start"],a["time_end"]) for a in jobs] == windows
    assert all(a["dataset_id"]=="stock_daily_basic" for a in jobs)
    assert b.batch() == [("success", None)]
    stored = b.conn.execute("SELECT code,end_date,free_share FROM stock_float_share ORDER BY end_date").fetchall()
    b.log.append(("stored",stored,b.progress()))
    assert [r[1] for r in stored] == [ms(f"2026-12-{v:02}") for v in
                                      (([4] if repair else [])+[7,8,9,10,11,14])]
    assert b.progress()[0][3] == ms(end)
    if check:
        assert not TaskResumeCursor(b.task["name"],"incremental",start,end,last).path.exists()


@pytest.mark.parametrize("case", ["U2-06d-short"], ids=case_id)
def test_u2_pending_short_circuit(u2_local, case):
    import time
    from quantstudio.pipeline.update_detector import save_last_sync

    b = u2_local("etf_daily", pt=False)
    coordinate(b)
    b.c._qfq_cycle_id = "active-offline-cycle"
    last = str(ms("2026-12-07"))
    b.writer.advance_watermark("mcp", b.table, "daily", last, "seed")
    b.conn.execute(
        "INSERT INTO qfq_watermark_intent "
        "(cycle_id,source,table_name,freq,source_generation,cutover_id,candidate_watermark,status) "
        "VALUES ('prior','mcp','etf_daily','daily',?,?,?,'pending')",
        [b.gen, b.cutover, str(ms("2026-12-10"))],
    )
    b.c._deferred_replay_last_pull["mcp:etf_daily:daily"] = time.time()
    save_last_sync(b.conn, b.table, "2026-12-01T00:00:00Z")
    before = b.progress()
    assert b.invoke("incremental")
    assert [tool for tool, _, _ in b.items("tool")] == ["query_updated_since"]
    assert not b.items("outer") and not b.items("fetch_table_streaming") and not b.items("fetch_table")
    assert b.batch()[0][0] == "empty" and b.batch()[0][1].startswith("deferred_replay_short_circuit")
    assert b.progress() == before and not b.records()


@pytest.mark.parametrize("case", ["U4-02d"], ids=case_id)
def test_u4_selfcheck_reaches_bound_ledger(make_collector, case):
    b = make_collector("etf_daily")
    expected = prices(b)
    coordinate(b)
    sc = b.scope(expected=expected)
    sc.cycle_proof = dict(
        exclusive=sc.ticket, no_external_changes=True,
        factor_version=sc._factor_version(b.folder / "qfq_aux.db"),
    )
    assert b.run(sc) and sc.written == 1
    with closing(sqlite3.connect(b.audit_path.as_uri()+"?mode=ro", uri=True)) as audit:
        row = audit.execute(
            "SELECT a.status, q.status, q.sampled, q.unknown_rows, q.anchor_source "
            "FROM batch_audit a JOIN qfq_selfcheck_log q USING(batch_id) "
            "WHERE a.batch_id=?", [sc.result["batch_id"]]
        ).fetchall()
        assert len(row) == 1 and row[0][:2] == ("success","checked")
        assert row[0][2] > 0 and row[0][3:] == (0,"caller")
        print("WM02_TRACE", json.dumps({"selfcheck":row}))


# SPEC-T3-FULL-001: keep preflight read failures local to their own task.
def _r2_expected(*, deferred=0, quality=False, success=False):
    return dict(task_found=True, task_ok=success, task_deferred=deferred,
                audit_run=quality, audit_ok=True,
                audit_table_ok=True if quality else None,
                audit_global_ok=True if quality else None)


def _r2_rows(b):
    with closing(sqlite3.connect(b.audit_path.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT batch_id,task_name,source,status,error FROM batch_audit ORDER BY rowid").fetchall()


def _r2_trace(**values):
    print("WM02_TRACE", json.dumps(values, ensure_ascii=False, default=str))


def _r2_inject(b, monkeypatch, fault):
    # Let get_last_date reach the actual connection boundary. Do not contend on a real lock.
    target = "_open_rw_with_backoff" if isinstance(fault, RuntimeError) else "_conn"
    original = getattr(b.writer, target)
    calls = []

    def fail_once(*a, **kw):
        if not calls:
            calls.append(target)
            raise fault
        return original(*a, **kw)

    monkeypatch.setattr(b.writer, target, fail_once)
    return calls


def _r2_no_request(events):
    assert not {e[0] for e in events}.intersection({
        "resolve", "adapter", "client", "client_property", "key_boundary", "handshake",
        "rpc", "tool", "A4", "cycle", "fetch_table", "fetch_table_streaming",
    })


@pytest.mark.parametrize("entry", ["direct", "alias", "internal"])
@pytest.mark.parametrize("error", [OSError, RuntimeError, ValueError], ids=[
    case_id("R2-READ-1-open"), case_id("R2-READ-1-exhausted"), case_id("R2-READ-1-other")
])
def test_r2_read_fault(u2_local, monkeypatch, caplog, entry, error):
    b = u2_local()
    b.task.pop("source")  # single source is established by priority, not task.source
    before = b.progress()
    calls = _r2_inject(b, monkeypatch, error("redaction-canary"))
    assert b.invoke(entry=entry) is False
    _r2_no_request(b.log)
    rows = _r2_rows(b)
    assert len(rows) == len(calls) == 1
    assert rows[0][1:] == (b.task["name"], "mcp", "failed", "FULL_SCOPE_WATERMARK_READ_FAILED")
    assert rows[0][0] in caplog.text and error.__name__ in caplog.text
    assert "redaction-canary" not in caplog.text and "FULL_SCOPE_REVERSED_RANGE" not in caplog.text
    assert b.progress() == before
    _r2_trace(entry=entry, calls=calls, rows=rows, fault=error.__name__, upstream=0)


@pytest.mark.parametrize("mode", [None, "incremental"])
@pytest.mark.parametrize("audit_error", [False, True], ids=[
    case_id("R2-READ-2-normal"), case_id("R2-READ-2-audit-unavailable")
])
def test_r2_read_batch(u2_local, monkeypatch, caplog, mode, audit_error):
    b = u2_local()
    b.task["source"] = "obsolete"
    b.c.tasks_cfg["tasks"].append(dict(b.task, name="next", table="block_trade", source="mcp"))
    b.options.pages = [[dict(trade_date="20261209", score=42)]]
    snapshot = deepcopy(b.c.tasks_cfg), b.cfg.read_bytes(), b.progress()
    calls = _r2_inject(b, monkeypatch, OSError("synthetic"))
    attempts = []
    record = b.c.batch_audit.record

    def observe(*args, **kwargs):
        attempts.append((args[:3], args[10:12], len(b.log)))
        if len(attempts) == 1 and audit_error:
            raise sqlite3.OperationalError("offline audit")
        return record(*args, **kwargs)

    monkeypatch.setattr(b.c.batch_audit, "record", observe)
    result = b.c.run_once(quality_audit="none", **({} if mode is None else {"mode": mode}))
    assert result == _r2_expected()
    assert len(calls) == 1 and len(attempts) == 2
    assert attempts[0][0][2] == "mcp" and attempts[0][1] == ("failed", "FULL_SCOPE_WATERMARK_READ_FAILED")
    _r2_no_request(b.log[:attempts[0][2]])
    assert ("AUDIT_UNAVAILABLE" in caplog.text) == audit_error
    assert "FULL_SCOPE_REVERSED_RANGE" not in caplog.text
    assert b.batch() == ([] if audit_error else [attempts[0][1]]) + [("success", None)]
    assert [x[0] for x in b.items("fetch_table")] == ["block_trade"]
    assert b.conn.execute("SELECT score FROM block_trade").fetchall() == [(42,)]
    assert snapshot == (b.c.tasks_cfg, b.cfg.read_bytes(), b.progress())
    _r2_trace(attempts=attempts, result=result, rows=_r2_rows(b), unavailable=audit_error)


@pytest.mark.parametrize("control", ["absent", "config", "outer", "cancel", "defer"],
                         ids=lambda c: case_id("R2-READ-3-" + c))
def test_r2_read_controls(u2_local, monkeypatch, control):
    from quantstudio.pipeline.daemon import TaskCancelled, _WriteScopeDeferred

    b = u2_local()
    if control == "absent":
        assert b.invoke() and b.items("safe")[0][-1] is None
        assert b.items("fetch_table")[0][1] == "2026-12-01"
    elif control in ("config", "outer"):
        if control == "config":
            b.task["start_date"] = "2026-12-15"
        else:
            b.writer.advance_watermark("mcp", b.table, "daily", str(ms("2026-12-14")), "seed")
        assert not b.invoke() and len(b.items("safe")) == int(control == "outer")
        assert b.batch() == [("failed", "FULL_SCOPE_REVERSED_RANGE")]
        _r2_no_request(b.log)
    else:
        fault = TaskCancelled() if control == "cancel" else _WriteScopeDeferred()
        calls = _r2_inject(b, monkeypatch, fault)
        if control == "cancel":
            with pytest.raises(TaskCancelled):
                b.invoke()
        else:
            result = b.c.run_once(quality_audit="none")
            assert result == _r2_expected(success=True, deferred=1)
            _r2_trace(deferred=result)
        assert calls and not b.batch()
        _r2_no_request(b.log)


@pytest.mark.parametrize("pt", [True, False])
@pytest.mark.parametrize("window", ["day", "span", "open", "reverse"],
                         ids=lambda c: case_id("R2-U2-05d-" + c))
def test_r2_explicit_full(u2_local, window, pt):
    b = u2_local("llm_text_events_enriched" if pt else "index_daily", pt=pt)
    b.writer.advance_watermark("mcp", b.table, "daily", str(ms("2026-12-20")), "future")
    before = b.progress()
    start = "2026-12-15" if window == "reverse" else "2026-12-08"
    end = {"day": start, "span": "2026-12-12"}.get(window, "2026-12-14")
    b.task["start_date"] = start
    if window != "open":
        b.task["end_date"] = end
    b.options.pages = [[dict(ts_code="000001.SH", trade_date=date, open=10., high=10.1,
                              low=9.9, close=10., pct_chg=0., vol=500., amount=1000., pre_close=10.)
                        for date in ("20261207","20261208","20261212","20261214","20261215")]]
    ok = b.invoke("full_range")
    _r2_trace(window=window, pt=pt, before=before, after=b.progress(), rows=_r2_rows(b))
    if window == "reverse":
        assert not ok and b.batch() == [("failed","FULL_SCOPE_REVERSED_RANGE")]
        assert not b.items("safe") and before == b.progress()
        _r2_no_request(b.log)
        return
    assert ok and b.progress()[0][3] == ms("2026-12-20")
    assert b.items("fetch_table") == [(b.table, start, end, "daily", ["ALL"])]
    if pt:
        assert b.progress() == before
        jobs = [a for tool,a,_ in b.items("tool") if tool == "create_export_job"]
        assert [(j["time_start"], j["time_end"]) for j in jobs] == [(start, end)]
        keys = b.conn.execute("SELECT ts_code,trade_date FROM llm_text_events_enriched").fetchall()
        assert keys == [("600000.SH", "20261208")]
    else:
        keys = b.conn.execute("SELECT code,time FROM index_daily ORDER BY time").fetchall()
        assert keys == [("000001",ms(day)) for day in ("2026-12-08","2026-12-12","2026-12-14") if day <= end]
    _r2_trace(output_keys=keys)


@pytest.mark.parametrize("mode", [None, "incremental", "full_range"])
@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("quality", [False, True], ids=[
    case_id("R2-U2-07a-none"), case_id("R2-U2-07a-task")
])
def test_r2_once_entries(u2_local, monkeypatch, mode, mixed, quality):
    from quantstudio.pipeline import db_checkpoint

    b = u2_local()
    b.task["start_date"] = "2026-12-15"
    b.options.midnight = True
    b.options.pages = [[dict(trade_date="20261215", score=15)]]
    b.c.tasks_cfg["tasks"].append(dict(b.task, name="next", table="block_trade"))
    saved = deepcopy(b.c.tasks_cfg), b.cfg.read_bytes()
    checkpoint = db_checkpoint.checkpoint_database
    calls = []

    def observe(*args, **kw):
        calls.append(str(args[0]))
        return checkpoint(*args, **kw)

    monkeypatch.setattr(db_checkpoint, "checkpoint_database", observe)
    kwargs = {} if mode is None else {"mode": mode}
    got = b.c.run_once(task_name=None if mixed else b.task["name"],
                       quality_audit="task" if quality else "none", **kwargs)
    assert got == _r2_expected(quality=quality)
    assert len(calls) == len(b.items("calendar")) == 1
    tables = [b.table] + (["block_trade"] if mixed else [])
    assert b.audits == ([tables] if quality else [])
    assert b.batch() == [("failed", "FULL_SCOPE_REVERSED_RANGE")] + ([("success", None)] if mixed else [])
    assert b.items("fetch_table") == (
        [("block_trade", "2026-12-15", "2026-12-15", "daily", ["ALL"])] if mixed else []
    )
    if mixed:
        assert b.conn.execute("SELECT score FROM block_trade").fetchall() == [(15,)]
    assert saved == (b.c.tasks_cfg, b.cfg.read_bytes()) and not b.progress()
    _r2_trace(result=got, rows=_r2_rows(b), checkpoints=calls, quality=b.audits)


@pytest.mark.parametrize("case", [case_id("R2-U2-07a-parent")])
def test_r2_internal_dependency(u2_local, monkeypatch, case):
    b = u2_local("stock_daily", pt=False)
    b.conn.execute("DELETE FROM stock_namechange")
    child = dict(b.task, table="stock_namechange", name="child", start_date="2026-12-15")
    b.c.tasks_cfg["tasks"].append(child)
    ordered = []
    original = b.c._execute_task

    def track(task):
        ordered.append(("enter", task["name"], task.get("mode")))
        ok = original(task)
        ordered.append(("exit", task["name"], ok))
        return ok

    monkeypatch.setattr(b.c, "_execute_task", track)
    # Stop the parent after real dependency dispatch and before any price fetch.
    def end_parent(*args, **kw):
        ordered.append(("parent-stream",))
        return False

    monkeypatch.setattr(b.c, "_run_with_source_streaming", end_parent)
    assert not b.invoke("full_range")
    assert ordered == [("enter", b.task["name"], "full_range"), ("enter","child","full_range"),
                       ("exit","child",False), ("parent-stream",), ("exit",b.task["name"],False)]
    assert _r2_rows(b)[0][1:] == ("child","mcp","failed","FULL_SCOPE_REVERSED_RANGE")
    assert not b.items("fetch_table") and not b.items("fetch_table_streaming") and not b.progress()
    _r2_trace(ordered=ordered, rows=_r2_rows(b))


@pytest.mark.parametrize("entry", ["direct", "alias"], ids=lambda v: case_id("R2-U2-07a-" + v))
def test_r2_entry_without_host_actions(u2_local, entry):
    b = u2_local()
    b.task.update(mode="full_range", start_date="2026-12-15")
    before = b.progress()
    assert b.invoke(entry=entry) is False
    assert b.progress() == before and b.batch() == [("failed", "FULL_SCOPE_REVERSED_RANGE")]
    _r2_no_request(b.log)
    assert not b.audits and not b.items("calendar")
    _r2_trace(entry=entry, audit_scope=b.audits, calendar=b.items("calendar"), rows=_r2_rows(b))
