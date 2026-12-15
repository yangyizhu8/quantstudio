"""SPEC-T3-FULL-001: bounded, explicitly isolated inventory and full-range checks.

This module has no collection loop or business writer. A caller must supply an
isolated instance registration and independent source expectations. Evidence is
append-only and never a cursor for the daily collector.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

_ZONE = ZoneInfo("Asia/Shanghai")
_KEY = ("profile", "source", "table", "freq", "generation", "cutover_id", "tz")
_MAX_PAYLOAD = 64 * 1024
_BUSY_MS = 100
_HOLD_NS = 250_000_000


class ScopeError(RuntimeError):
    """Only a finite, non-sensitive reason is exposed to the batch audit."""


def _require(ok, reason="UNBOUND"):
    if not ok:
        raise ScopeError(reason)


def _timestamp_json(value):
    if isinstance(value, (date, datetime)):
        return {"type": type(value).__name__, "value": value.isoformat()}
    raise TypeError("Unsupported evidence field")


def _json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=_timestamp_json,
    )


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _identity(task):
    key = tuple(task.get(k) for k in _KEY)
    _require(all(key[:4]) and key[-1] == "Asia/Shanghai" and task.get("name"))
    return key


def _inside(path, root):
    path = Path(path)
    _require(path.is_absolute() and path.resolve().is_relative_to(root), "ROOT")
    return path.resolve()


@dataclass(frozen=True)
class Instance:
    """The external registrar must change epoch on restore, even in place."""

    main: Path
    instance_id: str
    epoch: int
    contract: str
    file_id: tuple

    @classmethod
    def bind(cls, main, instance_id, epoch, contract):
        from quantstudio._paths import DATA_ROOT

        root = Path(DATA_ROOT).resolve()
        _require(root == Path(os.environ["QUANTSTUDIO_DATA_ROOT"]).resolve(), "ROOT")
        _require(root.is_relative_to(Path(tempfile.gettempdir()).resolve()), "ROOT")
        main = _inside(main, root)
        _require(
            main.is_file() and not main.is_symlink() and contract and type(epoch) is int and epoch >= 0
        )
        stat = main.stat()
        _require(stat.st_ino and stat.st_nlink == 1, "INSTANCE")
        return cls(main, str(uuid.UUID(instance_id)), epoch, contract, (stat.st_dev, stat.st_ino))

    def check(self):
        _require(self == self.bind(self.main, self.instance_id, self.epoch, self.contract), "INSTANCE")
        _inside(self.evidence, self.main.parent)
        return _digest([str(self.main), self.instance_id, self.epoch, self.contract, self.file_id])

    @property
    def evidence(self):
        return self.main.parent / "full_scope" / "evidence.sqlite3"


# No business or BatchAudit schema changes. Only a new, exclusive file is initialized.
_EVENTS = """CREATE TABLE scope_events(
seq INTEGER PRIMARY KEY AUTOINCREMENT, scope_id TEXT NOT NULL, unit_id TEXT NOT NULL,
attempt_id TEXT NOT NULL, check_no INTEGER NOT NULL, phase TEXT NOT NULL,
request_event_id TEXT NOT NULL UNIQUE, prev_seq INTEGER NOT NULL, binding TEXT NOT NULL,
observed_ns INTEGER NOT NULL, detail TEXT NOT NULL,
UNIQUE(scope_id,unit_id,attempt_id,check_no,phase))"""
_HEADS = """CREATE TABLE scope_heads(
scope_id TEXT NOT NULL, unit_id TEXT NOT NULL, head_seq INTEGER NOT NULL REFERENCES scope_events(seq),
PRIMARY KEY(scope_id,unit_id))"""
_INDEX = "CREATE INDEX scope_attempt ON scope_events(attempt_id,unit_id,seq)"
_SELECT = """SELECT e.seq,e.scope_id,e.unit_id,e.attempt_id,e.check_no,e.phase,
e.request_event_id,e.prev_seq,e.binding,e.observed_ns,e.detail FROM scope_events e """


def _schema(conn):
    rows = conn.execute("SELECT sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    _require({r[0] for r in rows} == {_EVENTS, _HEADS, _INDEX}, "EVIDENCE_SCHEMA")


def _event(row, binding):
    if row is None:
        return None
    event = dict(row)
    _require(event["binding"] == binding, "INSTANCE")
    event["detail"] = json.loads(event["detail"])
    return event


def _head(conn, binding, scope, unit):
    pair = (scope, unit)
    ptr = conn.execute(
        "SELECT head_seq FROM scope_heads WHERE scope_id=? AND unit_id=?", pair
    ).fetchone()
    row = conn.execute(
        _SELECT + "WHERE scope_id=? AND unit_id=? ORDER BY seq DESC LIMIT 1", pair
    ).fetchone()
    _require((ptr is None and row is None) or (ptr and row and ptr[0] == row[0]), "CORRUPT_HEAD")
    return _event(row, binding)


@contextmanager
def _db(binding, *, readonly, timeout_ms=_BUSY_MS):
    key = binding.check()
    path = binding.evidence
    _require(path.is_file() and path.stat().st_nlink == 1, "NOT_PREPARED")
    for suffix in ("-wal", "-shm"):
        aux = Path(str(path) + suffix)
        _inside(aux, path.parent.resolve())
        if readonly:
            _require(aux.is_file(), "NO_READ_SNAPSHOT")
    uri = path.as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    with closing(
        sqlite3.connect(uri, uri=True, timeout=min(_BUSY_MS, timeout_ms) / 1000, isolation_level=None)
    ) as conn:
        conn.row_factory = sqlite3.Row
        if readonly:
            conn.execute("PRAGMA query_only=ON")
        else:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA foreign_keys=ON")
        _schema(conn)
        _require(conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal", "EVIDENCE_SCHEMA")
        first = conn.execute("SELECT binding FROM scope_events ORDER BY seq LIMIT 1").fetchone()
        _require(first and first[0] == key, "INSTANCE")
        yield conn
        binding.check()


class Evidence:
    """One short transaction per immutable event and compare-and-set head."""

    def __init__(self, instance, *, initialize=False):
        self.instance = instance
        self.binding = instance.check()
        path = instance.evidence
        self.last_hold_ns = 0
        self.last_wait_ns = 0
        self.last_bytes = 0
        if initialize:
            path.parent.mkdir(exist_ok=True)
            instance.check()
            _require(
                not any(Path(str(path) + s).exists() for s in ("-wal", "-shm", "-journal")),
                "STALE_FILE",
            )
            path.touch(exist_ok=False)
        _require(path.is_file() and path.stat().st_nlink == 1, "NOT_PREPARED")
        # Keep the WAL read view available until the owning instance closes.
        self._owner = sqlite3.connect(
            path.as_uri() + "?mode=rw", uri=True, timeout=0.1, isolation_level=None
        )
        try:
            if initialize:
                _require(self._owner.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal", "WAL")
                self._owner.execute("PRAGMA synchronous=FULL")
                self._owner.execute("BEGIN IMMEDIATE")
                for ddl in (_EVENTS, _HEADS, _INDEX):
                    self._owner.execute(ddl)
                self._owner.execute(
                    "INSERT INTO scope_events VALUES(NULL,'@instance','@instance','@init',0,'BOUND','@init',0,?,?, '{}')",
                    (self.binding, time.time_ns()),
                )
                self._owner.execute(
                    "INSERT INTO scope_heads VALUES('@instance','@instance',last_insert_rowid())"
                )
                self._owner.commit()
            _schema(self._owner)
            with _db(instance, readonly=False):
                pass
        except BaseException:
            self.close()
            raise

    def close(self):
        self._owner.close()

    def head(self, scope, unit):
        with _db(self.instance, readonly=True) as c:
            return _head(c, self.binding, scope, unit)

    def overlapping_write(self, key, start, end):
        """All aliases of a physical target share the same invalidation frontier."""
        with _db(self.instance, readonly=True) as c:
            row = c.execute(
                """SELECT max(e.seq) FROM scope_heads h JOIN scope_events e ON e.seq=h.head_seq
                    WHERE json_extract(e.detail,'$.key[2]')=? AND
                    (json_extract(e.detail,'$.whole_object')=1 OR
                    (json_extract(e.detail,'$.start')<=? AND json_extract(e.detail,'$.end')>=?))""",
                (key[2], end, start),
            ).fetchone()
            return row[0] or 0

    def release_reader(self, scope, unit, *, observed_seq, cancelled_attempt, release_ref):
        """Only after the controller has confirmed termination of this exact reader."""
        head = self.head(scope, unit)
        _require(
            release_ref
            and head
            and head["phase"] == "STARTED"
            and head["seq"] == observed_seq
            and head["attempt_id"] == cancelled_attempt,
            "STALE_REPLY",
        )
        return self.append(
            scope,
            unit,
            cancelled_attempt,
            "INTERRUPTED",
            {"release_ref": release_ref},
            previous=observed_seq,
        )

    def append(self, scope, unit, attempt, phase, detail, *, previous, event_id=None, deadline_ns=None):
        """An old reply never becomes current merely because it arrived last."""
        _require(scope and scope != "@instance" and unit and attempt and phase)
        data = _json(detail)
        event_id = event_id or _digest([scope, unit, attempt, previous, phase])
        self.last_bytes = len(
            _json(
                [
                    scope,
                    unit,
                    attempt,
                    phase,
                    event_id,
                    previous,
                    self.binding,
                    time.time_ns(),
                    previous + 1,
                    scope,
                    unit,
                    previous + 1,
                ]
            ).encode()
        ) + len(data.encode())
        _require(self.last_bytes <= _MAX_PAYLOAD, "PAYLOAD")
        t0 = time.monotonic_ns()
        self.last_wait_ns = None
        self.last_hold_ns = None
        remaining = _BUSY_MS if deadline_ns is None else min(_BUSY_MS, (deadline_ns - t0) // 1_000_000)
        _require(remaining > 0, "BUDGET")
        # Windows busy handlers can overshoot their sleep budget. Never wait
        # for a competing writer; any retry requires a new admission decision.
        with _db(self.instance, readonly=False, timeout_ms=0) as c:
            wait_start = time.perf_counter_ns()
            try:
                c.execute("BEGIN IMMEDIATE")
                acquired = time.monotonic_ns()
                self.last_wait_ns = time.perf_counter_ns() - wait_start
                _require(
                    self.last_wait_ns <= _BUSY_MS * 1_000_000
                    and (deadline_ns is None or acquired < deadline_ns),
                    "BUDGET",
                )
                old = c.execute(_SELECT + "WHERE request_event_id=?", (event_id,)).fetchone()
                if old:
                    _require(
                        (
                            old["scope_id"],
                            old["unit_id"],
                            old["attempt_id"],
                            old["phase"],
                            old["prev_seq"],
                            old["detail"],
                        )
                        == (scope, unit, attempt, phase, previous, data),
                        "EVENT_CONFLICT",
                    )
                    c.rollback()
                    return old["seq"]
                head = _head(c, self.binding, scope, unit)
                _require((head["seq"] if head else 0) == previous, "STALE_REPLY")
                check_no = head["check_no"] if head else 0
                if phase in ("STARTED", "INTENT"):
                    _require(
                        not head
                        or head["phase"]
                        not in (
                            "STARTED",
                            "INTENT",
                            "DATA_COMMITTED",
                            "READBACK",
                            "AUDIT",
                            "PROGRESS",
                            "IN_DOUBT",
                        ),
                        "IN_FLIGHT",
                    )
                    check_no += 1
                else:
                    _require(head and head["attempt_id"] == attempt, "STALE_REPLY")
                    allowed = {
                        "STARTED": {"VERIFIED", "FAILED", "PENDING", "GAP", "INTERRUPTED"},
                        "INTENT": {"DATA_COMMITTED", "READBACK", "FAILED", "IN_DOUBT"},
                        "DATA_COMMITTED": {"READBACK", "IN_DOUBT"},
                        "READBACK": {"AUDIT", "IN_DOUBT"},
                        "AUDIT": {"PROGRESS", "FINAL", "IN_DOUBT"},
                        "PROGRESS": {"FINAL", "IN_DOUBT"},
                    }
                    allowed["IN_DOUBT"] = {"RECONCILED"}
                    _require(phase in allowed.get(head["phase"], ()), "INVALID_TRANSITION")
                seq = c.execute(
                    "INSERT INTO scope_events VALUES(NULL,?,?,?,?,?,?,?,?,?,?)",
                    (
                        scope,
                        unit,
                        attempt,
                        check_no,
                        phase,
                        event_id,
                        previous,
                        self.binding,
                        time.time_ns(),
                        data,
                    ),
                ).lastrowid
                if head:
                    cas = c.execute(
                        "UPDATE scope_heads SET head_seq=? WHERE scope_id=? AND unit_id=? AND head_seq=?",
                        (seq, scope, unit, previous),
                    )
                    _require(cas.rowcount == 1, "STALE_REPLY")
                else:
                    c.execute("INSERT INTO scope_heads VALUES(?,?,?)", (scope, unit, seq))
                self.instance.check()
                now = time.monotonic_ns()
                _require(
                    now - acquired <= _HOLD_NS and (deadline_ns is None or now < deadline_ns), "BUDGET"
                )
                c.commit()
                self.last_hold_ns = time.monotonic_ns() - acquired
                _require(
                    self.last_hold_ns <= _HOLD_NS
                    and (deadline_ns is None or time.monotonic_ns() < deadline_ns),
                    "COMMIT_UNCERTAIN",
                )
                return seq
            except BaseException:
                if self.last_wait_ns is None:
                    self.last_wait_ns = time.perf_counter_ns() - wait_start
                if c.in_transaction:
                    c.rollback()
                raise


def read_full_scope_result(instance_binding, attempt_id, *, unit_id=None):
    """Read without constructing a collector, a writer or an audit database."""
    try:
        binding = instance_binding.check()
        with _db(instance_binding, readonly=True) as c:
            c.execute("BEGIN")  # read all unit heads and events at one snapshot
            sql = _SELECT + "WHERE attempt_id=?"
            params = [attempt_id]
            if unit_id is not None:
                sql += " AND unit_id=?"
                params.append(unit_id)
            found = {}
            for row in c.execute(sql + " ORDER BY seq", params):
                found[(row["scope_id"], row["unit_id"])] = _event(row, binding)
            for pair, event in found.items():
                event["current"] = _head(c, binding, *pair)["seq"] == event["seq"]
            return {"state": "FOUND" if found else "UNKNOWN", "units": list(found.values())}
    except (sqlite3.Error, OSError, ScopeError, ValueError, KeyError):
        return {"state": "UNKNOWN", "units": []}


def _window(now, *, heavy_io=True, heavy_write=True, shared=False, reserve_s=0, scheduled=False):
    """Return the next permitted instant or None. No sleeping or rescheduling."""
    _require(isinstance(now, datetime) and now.utcoffset() is not None, "CLOCK")
    at = now.astimezone(_ZONE)
    _require(math.isfinite(reserve_s) and 0 <= reserve_s < 86400, "BUDGET")
    blocked = []
    if heavy_io or heavy_write:
        blocked.append((75, 165))
    if heavy_write:
        blocked.append((540, 900))
    if shared:
        blocked.extend([(945, 1320), (1345, 1395), (175, 210), (295, 330), (530, 560)])
    if scheduled:
        blocked.extend([(0, 360), (520, 1440)])
    origin = at.replace(hour=0, minute=0, second=0, microsecond=0)
    cursor = at
    for day in range(3):
        for start, end in sorted(blocked):
            lo = origin + timedelta(days=day, minutes=start)
            hi = origin + timedelta(days=day, minutes=end)
            if cursor < hi and (cursor >= lo or cursor + timedelta(seconds=reserve_s) > lo):
                cursor = hi
    if cursor >= origin + timedelta(days=2):
        raise ScopeError("NO_WINDOW")
    return cursor if cursor != at else None


@dataclass(frozen=True)
class Partition:
    task: str
    start: str
    end: str
    version: str | None
    expected_digest: str
    source_version: str
    rule_version: str
    codes: tuple = ()
    basis: str = "time"
    precision: str = "day"


def inspect_existing(
    store,
    *,
    tasks,
    policy,
    latest,
    as_of,
    budget,
    partitions,
    reader,
    attempt_id,
    max_units,
    should_yield=lambda: False,
    clock=None,
):
    """Read the catalogue first. The reader returns a materialized, closed batch.

    A partition version is a trusted local change witness, never the file mtime.
    Reader(unit, deadline_ns=..., byte_limit=...) reports digest, bytes_read,
    version_before, version_after, scope_id and unit_id via the supplied ticket.
    """
    import duckdb
    from quantstudio.delivery.stats import diagnose_sync

    _require(type(max_units) is int and max_units >= 0 and attempt_id)
    begin = time.monotonic_ns()
    deadline = begin + int(budget["timeout_s"] * 1e9)
    tasks = list(tasks)
    _require(budget["max_bytes"] > 0 and budget["max_requests"] > 0 and begin < deadline, "BUDGET")
    retry = _window(
        clock() if clock else datetime.now(_ZONE), heavy_write=False, reserve_s=budget["read_timeout_s"]
    )
    if retry:
        return {
            "items": [],
            "scope": {"catalogue": "UNKNOWN"},
            "scan": {"stopped": "TIME_WINDOW", "retry_at": retry.isoformat()},
            "history": [],
            "unplanned": [t["name"] for t in tasks],
            "unresolved": [],
        }
    report = diagnose_sync(tasks, read_facts=latest, as_of=as_of, policy=policy, budget=budget)
    inventory = report["scope"]
    excluded = set(policy.get("excluded", ()))
    for group in inventory["by_source"]:
        if group["source_table"] in excluded:
            group["state"] = "EXCLUDED"
    inventory["excluded"] = sorted(excluded)
    meter = report["reads"]
    spent = meter["measured_bytes"]
    available = budget["max_requests"] - meter["attempts"]
    _require(
        time.monotonic_ns() < deadline
        and available >= 1
        and spent < budget["max_bytes"]
        and not meter["stopped"],
        "BUDGET",
    )
    available -= 1
    store.instance.check()
    try:
        with closing(duckdb.connect(str(store.instance.main), read_only=True)) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='main' LIMIT 4097"
                ).fetchall()
            }
        spent += len(_json(sorted(tables)).encode())
        _require(
            time.monotonic_ns() < deadline and len(tables) <= 4096 and spent <= budget["max_bytes"],
            "BUDGET",
        )
        inventory["local_tables"] = sorted(tables)
        inventory["local_only"] = sorted(tables - {t["table"] for t in tasks})
        inventory["missing_local"] = sorted({t["table"] for t in tasks} - tables)
        inventory["catalogue"] = "ENUMERATED"
    except duckdb.Error:
        inventory.update(catalogue="UNKNOWN", local_tables=None, local_only=None)
    store.instance.check()
    by_name = {t["name"]: t for t in tasks}
    _require(len(by_name) == len(tasks), "AMBIGUOUS")
    queue = []
    result = report["history"] = []
    seen = set()
    for part in partitions:
        task = by_name[part.task]
        sid = _digest([store.binding, _identity(task), part.task, "inventory", task.get("mode")])
        uid = _digest([part.start, part.end, part.basis, part.precision, sorted(part.codes)])
        _require((sid, uid) not in seen and part.start <= part.end, "AMBIGUOUS")
        seen.add((sid, uid))
        rev = [part.version, part.rule_version, part.source_version, part.expected_digest]
        _require(
            available >= 2 and spent < budget["max_bytes"] and time.monotonic_ns() < deadline, "BUDGET"
        )
        available -= 2
        old = store.head(sid, uid)
        frontier = store.overlapping_write(_identity(task), part.start, part.end)
        spent += len(_json([old, frontier]).encode())
        _require(time.monotonic_ns() < deadline and spent <= budget["max_bytes"], "BUDGET")
        rev.append(str(frontier))
        seq = old["seq"] if old else 0
        item = dict(
            task=part.task,
            scope_id=sid,
            unit_id=uid,
            start=part.start,
            end=part.end,
            versions=rev,
            state="PENDING",
            previous=seq,
        )
        result.append(item)
        if (
            not task.get("enabled", True)
            or task["table"] not in policy["tables"]
            or task["table"] in excluded
            or policy.get("aliases", {}).get(task["table"]) in excluded
        ):
            item["reason"] = "EXCLUDED"
            continue
        if inventory["catalogue"] != "ENUMERATED" or task["table"] not in tables:
            item["reason"] = "CATALOGUE_UNAVAILABLE"
            continue
        if old and old["phase"] == "STARTED":
            item["reason"] = "IN_FLIGHT_UNKNOWN"
            continue
        if (
            old
            and all(rev)
            and old["detail"].get("versions") == rev
            and old["phase"] in ("VERIFIED", "GAP")
        ):
            item.update(state=old["phase"], reused=True)
            continue
        queue.append((seq, part, item))
    report["scan"] = scan = dict(
        attempts=0,
        bytes_read=0,
        metadata_requests=budget["max_requests"] - meter["attempts"] - available,
        metadata_bytes=spent - meter["measured_bytes"],
        stopped=meter["stopped"],
        unvisited=len(queue),
    )
    report["unplanned"] = sorted(set(by_name) - {item["task"] for item in result})
    for seq, part, item in sorted(queue, key=lambda x: x[0]):
        if scan["stopped"] or should_yield():
            scan["stopped"] = scan["stopped"] or "YIELD"
            break
        start = time.monotonic_ns()
        limit = budget["max_bytes"] - spent
        if start >= deadline or limit <= 0 or scan["attempts"] >= max_units or available < 2:
            scan["stopped"] = "BUDGET"
            break
        retry = _window(
            clock() if clock else datetime.now(_ZONE),
            heavy_write=False,
            reserve_s=budget["read_timeout_s"],
        )
        if retry:
            scan.update(stopped="TIME_WINDOW", retry_at=retry.isoformat())
            break
        if not getattr(reader, "supports_limits", False) or getattr(reader, "in_flight", False):
            scan["stopped"] = "IN_FLIGHT_OR_UNBOUNDED"
            break
        sid, uid = item["scope_id"], item["unit_id"]
        available -= 2
        start_seq = store.append(
            sid, uid, attempt_id, "STARTED", item, previous=seq, deadline_ns=deadline
        )
        stop = min(deadline, start + int(budget["read_timeout_s"] * 1e9))
        scan["attempts"] += 1
        scan["unvisited"] -= 1
        try:
            _require(time.monotonic_ns() < stop, "BUDGET")
            proof = reader(part, scope_id=sid, unit_id=uid, deadline_ns=stop, byte_limit=limit)
            size = proof["bytes_read"]
            _require(type(size) is int and 0 <= size <= limit and time.monotonic_ns() < stop, "BUDGET")
            spent += size
            scan["bytes_read"] += size
            _require(
                proof["scope_id"] == sid
                and proof["unit_id"] == uid
                and proof["digest"]
                and all(item["versions"])
                and proof["version_before"] == proof["version_after"] == part.version,
                "UNVERIFIED",
            )
            version = store.overlapping_write(_identity(by_name[part.task]), part.start, part.end)
            scan["metadata_requests"] += 1
            _require(str(version) == item["versions"][-1], "DRIFT")
            item.update(
                actual_digest=proof["digest"],
                state="VERIFIED" if proof["digest"] == part.expected_digest else "GAP",
            )
        except TimeoutError as exc:
            scan["stopped"] = item["reason"] = (
                "TIMEOUT" if getattr(exc, "cancel_confirmed", False) is True else "IN_FLIGHT_UNKNOWN"
            )
            scan["bytes_read"] = None
        except ScopeError as exc:
            item["reason"] = str(exc)
            if str(exc) == "BUDGET":
                scan.update(stopped="BUDGET", bytes_read=None)
        except Exception:
            item["reason"] = "READ_ERROR"
            scan.update(stopped="READ_ERROR", bytes_read=None)
        if item.get("reason") != "IN_FLIGHT_UNKNOWN":
            store.append(sid, uid, attempt_id, item["state"], item, previous=start_seq)
    report["unresolved"] = [row for row in result if row["state"] != "VERIFIED"]
    scan["elapsed_ns"] = time.monotonic_ns() - begin
    return report


def _ident(name):
    _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name), "SCHEMA")
    return '"' + name + '"'


def _scalar(v):
    if v is None or pd.isna(v):
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    _require(type(v) in (int, float, str, bool), "TYPE")
    return v


def _indexed(rows, keys):
    ans = {}
    for row in rows:
        clean = {k: _scalar(v) for k, v in row.items()}
        key = tuple(clean[k] for k in keys)
        _require(None not in key and key not in ans, "DUPLICATE")
        ans[key] = clean
    return ans


def _day(value):
    if type(value) is int:
        return datetime.fromtimestamp(value / 1000, _ZONE).date()
    return date.fromisoformat(value)


def _records(conn, table, limit):
    cursor = conn.execute(f"SELECT * FROM {_ident(table)} LIMIT ?", [limit + 1])
    names = [col[0] for col in cursor.description]
    rows = cursor.fetchall()
    _require(len(rows) <= limit, "BUDGET")
    return [dict(zip(names, row)) for row in rows]


def schema_bound(conn, table):
    """Bind column order, declared types, defaults and constraints, not just names."""
    columns = conn.execute(f"PRAGMA table_info({_ident(table)})").fetchall()
    constraints = conn.execute(
        """SELECT constraint_type, constraint_text FROM duckdb_constraints()
                                WHERE schema_name='main' AND table_name=? ORDER BY 1,2""",
        [table],
    ).fetchall()
    _require(columns, "SCHEMA")
    return _digest([columns, constraints])


_occupied = set()
_occupied_lock = threading.Lock()


@dataclass(frozen=True)
class EmptyEvidence:
    """Independent zero-key observation supplied by the trusted test authority."""

    reference: str
    key: tuple
    start: str
    end: str
    codes: tuple
    snapshot: str
    rule: str
    count: int
    complete: bool
    whole_object: bool


class _Task(dict):
    """Call-local, never serialized to the task configuration."""


@dataclass
class FullScope:
    """Single-attempt context. Only for independently provisioned isolated data.

    expected contains the exact pre-approved columns of each business row.
    Use complete objects for snapshots/passthrough. Never infer coverage from
    the response. For replay, submit a fresh id with independently pinned data.
    """

    store: Evidence
    attempt_id: str
    operator_ref: str
    task_name: str
    key: tuple
    start_date: str
    end_date: str
    codes: tuple
    basis: str | None
    keys: tuple
    expected: tuple
    schema: str
    version: str
    rule_version: str
    adapter: object
    whole_object: bool = False
    empty_proof: EmptyEvidence | None = None
    revision_proof: dict = field(default_factory=dict)
    factor_expectations: tuple = ()
    previous_digest: str | None = None
    contiguous: bool = False
    snapshot_day: str | None = None
    dependency_proof: dict = field(default_factory=dict)
    cycle_proof: dict = field(default_factory=dict)
    shared_resources: bool = False
    clock: object = field(default=lambda: datetime.now(_ZONE))
    timeout_s: float = 30
    max_rows: int = 4096
    result: dict = field(default_factory=dict, init=False)

    def __post_init__(self):
        _require(self.attempt_id and self.operator_ref and self.version and self.rule_version)
        _require(len(self.key) == 7 and self.key[1] == "mcp" and self.key[-1] == "Asia/Shanghai")
        _require(self.keys and self.codes and len(set(self.keys)) == len(self.keys))
        _require(
            type(self.max_rows) is int
            and 0 < self.max_rows <= 10000
            and len(self.expected) <= self.max_rows,
            "BUDGET",
        )
        _require(math.isfinite(self.timeout_s) and 0 < self.timeout_s <= 120, "BUDGET")
        self.table = self.key[2]
        for k in (self.table, *self.keys):
            _ident(k)
        self.wanted = _indexed(self.expected, self.keys)
        self.seen = set()
        self.sid = _digest(
            [self.store.binding, self.key, self.task_name, "full_range", sorted(self.codes)]
        )
        self.unit = _digest([self.start_date, self.end_date, self.basis, self.whole_object])
        self.ticket = self._request_digest()
        self._lease = None
        self._seq = 0
        self.raw = self.written = self.passed = self.rejected = 0
        self.candidate = None
        self._writing = False
        self._audit_done = False
        self.started = False
        self._batch_id = None
        self.result.update(
            attempt_id=self.attempt_id,
            task=self.task_name,
            key=self.key,
            scope_id=self.sid,
            unit_id=self.unit,
            operator_ref=self.operator_ref,
            start=self.start_date,
            end=self.end_date,
            codes_digest=_digest(sorted(self.codes)),
            whole_object=self.whole_object,
            expected_digest=rows_digest(self.wanted.values(), self.keys),
            version=self.version,
            rule_version=self.rule_version,
            evidence=self.ticket,
            expected_keys=len(self.wanted),
            audit_recorded=False,
            complete=False,
            state="PENDING",
            progress="UNKNOWN",
            gate="UNKNOWN",
            cancel_confirmed=None,
        )

    def _record(self, phase):
        self.result.update(
            rows_raw=self.raw,
            rows_written=self.written,
            verified_keys=len(self.seen),
            candidate=self.candidate,
            unresolved=[] if self.result["complete"] else [[self.start_date, self.end_date]],
        )
        self._seq = self.store.append(
            self.sid,
            self.unit,
            self.attempt_id,
            phase,
            self.result.copy(),
            previous=self._seq,
            deadline_ns=self.deadline,
        )
        self.result["seq"] = self._seq

    def _request_digest(self):
        return _digest(
            [
                self.store.binding,
                self.attempt_id,
                self.operator_ref,
                self.key,
                self.task_name,
                self.start_date,
                self.end_date,
                self.basis,
                self.codes,
                self.keys,
                self.version,
                self.rule_version,
                self.schema,
                self.previous_digest,
                self.whole_object,
                self.contiguous,
                self.snapshot_day,
                self.factor_expectations,
                rows_digest(self.wanted.values(), self.keys),
            ]
        )

    @contextmanager
    def exclusive(self, collector):
        from .snapshot_lock import acquire_write_lock

        self.guard_path(collector)
        instance = self.store.binding
        with _occupied_lock:
            _require(instance not in _occupied, "IN_FLIGHT")
            _occupied.add(instance)
        try:
            self._lease = acquire_write_lock(
                "full_scope:" + self.attempt_id, timeout_s=0.1, poll_s=0.02
            )
            yield
        finally:
            if self._lease is not None:
                self._lease.release()
                self._lease = None
            with _occupied_lock:
                _occupied.discard(instance)

    def guard(self):
        from .snapshot_lock import assert_lock_owner

        _require(self._lease is not None, "LOCK")
        assert_lock_owner()
        _require(self.store.instance.check() == self.store.binding, "INSTANCE")
        _require(self.ticket == self._request_digest(), "REQUEST_DRIFT")
        _require(getattr(self.adapter, "scope_version", None) == self.version, "VERSION_DRIFT")
        # Only small, fully synthetic fixtures may simulate a different clock.
        physical = _window(
            datetime.now(_ZONE), heavy_write=len(self.wanted) > 100, reserve_s=self.timeout_s
        )
        if physical:
            self.result["retry_at"] = physical.isoformat()
            raise ScopeError("TIME_WINDOW")
        _require(time.monotonic_ns() < self.deadline, "BUDGET")
        retry = _window(self.clock(), shared=self.shared_resources, reserve_s=self.timeout_s)
        if retry:
            self.result["retry_at"] = retry.isoformat()
            raise ScopeError("TIME_WINDOW")

    def _watermark(self, collector):
        conn = collector.writer.shared_conn()
        cursor = conn.execute(
            "SELECT * FROM source_watermark WHERE source=? AND table_name=? AND freq=?",
            list(self.key[1:4]),
        )
        names = [c[0] for c in cursor.description]
        rows = cursor.fetchall()
        _require(len(rows) <= 1, "WATERMARK")
        if not rows:
            return None
        row = dict(zip(names, rows[0]))
        _require(
            row.get("source_generation") == self.key[4]
            and row.get("cutover_id") == self.key[5]
            and type(row["last_date"]) is int,
            "WATERMARK",
        )
        return row

    def _audit(self, collector, status, reason=None):
        self.guard_path(collector)
        _require(not self._audit_done, "AUDIT")
        row = (self._batch_id, self.task_name, "mcp", self.table, self.key[3])
        # No implicit creation. BatchAudit was initialized by the caller.
        collector.batch_audit.record(
            *row,
            self.raw,
            self.passed,
            self.passed,
            self.rejected,
            self.written,
            status,
            reason,
            self.started_at,
            rows_new=None,
            rows_updated=None,
            rows_fixed=0,
            full_scope=self,
        )
        self._audit_done = True
        self.result.update(batch_status=status, audit_recorded=True)

    def guard_path(self, collector):
        root = self.store.instance.main.parent
        _require(Path(collector.writer.db_path).resolve() == self.store.instance.main, "ROOT")
        self.store.instance.check()
        audit = _inside(collector.batch_audit.db_path, root)
        _require(
            audit.is_file() and audit not in (self.store.instance.main, self.store.instance.evidence),
            "ROOT",
        )
        for key in ("QS_WRITE_LOCK_DIR", "QS_WRITE_LOCK_AUDIT_LOG"):
            _inside(os.environ[key], Path(tempfile.gettempdir()).resolve())
        for owner in (
            collector.quarantine,
            collector.validator.quarantine if hasattr(collector.validator, "quarantine") else None,
        ):
            if owner is not None and getattr(owner, "db_path", None):
                _inside(owner.db_path, root)
        _require(os.environ.get("QS_AUDIT_SCOPE", "").lower() != "all", "AUDIT_SCOPE")
        _require(
            collector.tasks_cfg.get("health_check", {}).get("full_quality_after_run", True),
            "AUDIT_SCOPE",
        )

    def _verify_aux_input(self, adapter):
        """Pin the actual, bounded Parquet projection before the factor pass.

        Only the approved isolated adapter can supply these ready, immutable
        artifacts. A day-filtered second pass is not evidence about the first.
        """
        from .sources.mcp_adapter import normalize_mcp_adj_factor_df

        manifest = self.cycle_proof.get("shards")
        _require(
            self.cycle_proof.get("shards_bound") == self.ticket
            and manifest
            and tuple(getattr(adapter, "verified_shards", ())) == tuple(manifest),
            "AUX_SCOPE",
        )
        approved = {(code, stamp): factor for code, stamp, factor in self.factor_expectations}
        _require(
            len(approved) == len(self.factor_expectations)
            and set(approved) == {(r["code"], r["time"]) for r in self.wanted.values()},
            "AUX_SCOPE",
        )
        seen = set()
        consumed = 0
        for file, expected_hash in manifest:
            path = _inside(file, self.store.instance.main.parent)
            _require(path.suffix == ".parquet" and path.stat().st_size <= 4 * 1024 * 1024, "AUX_SCOPE")
            _require(hashlib.sha256(path.read_bytes()).hexdigest() == expected_hash, "AUX_SCOPE")
            import pyarrow.parquet as pq

            pf = pq.ParquetFile(path)
            try:
                consumed += pf.metadata.num_rows
                _require(consumed <= self.max_rows, "BUDGET")
                raw = pf.read(
                    columns=[
                        "ts_code",
                        "adj_factor",
                        "trade_date" if self.key[3] == "daily" else "trade_time",
                    ]
                ).to_pandas()
            finally:
                pf.close()
            _require("adj_factor" in raw and raw["adj_factor"].notna().all(), "AUX_SCOPE")
            for i in range(len(raw)):
                point = normalize_mcp_adj_factor_df(raw.iloc[i : i + 1], self.key[3])
                _require(len(point) == 1, "AUX_SCOPE")
                code, stamp, factor = point.iloc[0][["code", "time", "adj_factor"]]
                _require(self.lo <= _day(int(stamp)) <= self.hi, "AUX_SCOPE")
                _require(approved.get((code, int(stamp))) == float(factor), "AUX_SCOPE")
                _require((code, int(stamp)) not in seen, "AUX_SCOPE")
                seen.add((code, int(stamp)))
            self.guard()
        _require(len(seen) == len(self.wanted), "AUX_SCOPE")
        self.result["factor_shards"] = [pair[1] for pair in manifest]

    def prepare(self, collector, task, mode):
        self.guard_path(collector)
        _require(not self.started, "REPLAY")
        self.started = True
        self.started_at = datetime.now().isoformat()
        self.deadline = time.monotonic_ns() + int(self.timeout_s * 1e9)
        self._batch_id = "full_" + uuid.uuid4().hex
        self.result["batch_id"] = self._batch_id
        _require(
            mode == "full_range" and self.task_name == task["name"] and task.get("enabled", True),
            "MODE",
        )
        _require(_identity(task) == self.key and self.key[4] and self.key[5])
        self.pt = task.get("passthrough") is True
        self.snapshot = task.get("dataset_kind") == "snapshot"
        _require(not (self.pt and self.snapshot))
        self.guard()
        self.lo, self.hi = date.fromisoformat(self.start_date), date.fromisoformat(self.end_date)
        _require(self.lo <= self.hi, "REVERSED_RANGE")
        _require(
            self.table != "etf_minutes_archive_20261207" and self.table != "index_constituents",
            "PARTIAL",
        )
        if self.pt or self.snapshot:
            _require(self.whole_object and self.codes == ("ALL",), "PARTIAL")
        if self.snapshot:
            _require(
                self.snapshot_day and self.lo <= date.fromisoformat(self.snapshot_day) <= self.hi,
                "PARTIAL",
            )
        if not (self.snapshot or self.pt):
            _require(self.basis and self.basis in self.keys, "PARTIAL")
        _require(
            self.adapter is not None
            and getattr(self.adapter, "offline", False) is True
            and collector._adapters.get("mcp") is self.adapter
            and getattr(self.adapter, "scope_version", None) == self.version,
            "UNBOUND_SOURCE",
        )
        _require(self.codes == ("ALL",) or "ALL" not in self.codes, "PARTIAL")
        _require(self.table == task["table"] and self.table == self.key[2])
        _require(task.get("data_source_label", "mcp") == "mcp", "SOURCE")
        if self.table in ("etf_daily", "etf_minutes", "stock_daily", "stock_minutes"):
            _inside(collector._qfq_aux_path(), self.store.instance.main.parent)
        self._task = run = _Task(deepcopy(task))
        run.update(
            mode="full_range",
            start_date=self.start_date,
            end_date=self.end_date,
            codes=list(self.codes),
        )
        run.full_scope = self
        self._coordinated = collector._needs_manual_qfq_cycle(run)
        _require(getattr(collector, "_qfq_cycle_id", None) is None, "IN_FLIGHT")
        if self.table == "stock_daily":
            _require(
                collector.writer.execute_read("SELECT 1 FROM stock_namechange LIMIT 1"), "DEPENDENCY"
            )
            _require(
                self.dependency_proof.get("ticket") == self.ticket
                and self.dependency_proof.get("valuation_since", "~")
                <= (self.lo - timedelta(days=30)).isoformat()
                and self.dependency_proof.get("namechange_verified") is True,
                "DEPENDENCY",
            )
        if getattr(self.adapter, "enable_qfq_restore", False) and self.adapter._requires_qfq_restore(
            self.table, self.key[3]
        ):
            _inside(self.adapter._qfq_aux_path(), self.store.instance.main.parent)
            self._verify_aux_input(self.adapter)
        conn = collector.writer.shared_conn()
        if self._coordinated:
            _require(
                self.cycle_proof.get("exclusive") == self.ticket
                and self.cycle_proof.get("no_external_changes") is True
                and not collector._qfq_config().factor_refresh_enabled,
                "QFQ_SCOPE",
            )
            _require(
                not conn.execute(
                    "SELECT 1 FROM qfq_watermark_intent WHERE status='pending' LIMIT 1"
                ).fetchone(),
                "IN_FLIGHT",
            )
            aux = _inside(collector._qfq_aux_path(), self.store.instance.main.parent)
            orch = collector._qfq_orch
            _require(
                orch is not None and Path(orch.aux_db).resolve() == aux and aux.is_file(), "QFQ_SCOPE"
            )
            _require(
                not conn.execute("SELECT 1 FROM qfq_trigger_queue LIMIT 1").fetchone(), "QFQ_SCOPE"
            )
            _require(
                not conn.execute("SELECT 1 FROM qfq_reanchor_event LIMIT 1").fetchone(), "QFQ_SCOPE"
            )
            _require(
                not conn.execute("SELECT 1 FROM qfq_pending_backfill LIMIT 1").fetchone(), "QFQ_SCOPE"
            )
            # This isolated proof permits only a closed universe of price rows.
            for name in ("stock_daily", "stock_minutes", "etf_daily", "etf_minutes"):
                rows = _records(conn, name, self.max_rows)
                if rows:
                    _require(
                        name == self.table and _indexed(rows, self.keys).keys() <= self.wanted.keys(),
                        "QFQ_SCOPE",
                    )
            self._factor_hash = self._factor_version(aux)
            _require(self.cycle_proof.get("factor_version") == self._factor_hash, "QFQ_SCOPE")
        _require(schema_bound(conn, self.table) == self.schema, "SCHEMA")
        self._before = None if self.pt else self._watermark(collector)
        self.result["progress_before"] = _digest(self._before)
        head = self.store.head(self.sid, self.unit)
        with _db(self.store.instance, readonly=True) as c:
            _require(
                not c.execute(
                    "SELECT 1 FROM scope_events WHERE attempt_id=? LIMIT 1", [self.attempt_id]
                ).fetchone(),
                "REPLAY",
            )
        self._seq = head["seq"] if head else 0
        _require(not head or head["attempt_id"] != self.attempt_id, "REPLAY")
        self.result["kind"] = "passthrough" if self.pt else "snapshot" if self.snapshot else "ordinary"
        self._record("INTENT")
        return run

    @staticmethod
    def _factor_version(aux):
        with closing(
            sqlite3.connect(Path(aux).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)
        ) as c:
            observations = []
            for name in ("fund_adj", "adj_factor"):
                factors = c.execute(
                    f"SELECT code,time,adj_factor FROM {name} ORDER BY code,time LIMIT 4097"
                ).fetchall()
                _require(len(factors) <= 4096, "QFQ_SCOPE")
                observations.append(factors)
        return _digest(observations)

    def _subset(self, rows):
        active = {}
        for k, row in rows.items():
            if not (self.pt or self.snapshot):
                if not self.lo <= _day(row[self.basis]) <= self.hi:
                    continue
                if self.codes != ("ALL",) and row.get("code") not in self.codes:
                    continue
            active[k] = row
        return active

    def _check_values(self, rows):
        _require(rows.keys() <= self.wanted.keys(), "EXTRA_KEYS")
        for k, row in rows.items():
            expected = self.wanted[k]
            for col, value in expected.items():
                _require(col in row and _json(row[col]) == _json(value), "CONTENT")
            if "data_source" in row:
                _require(row["data_source"] == "mcp", "SOURCE")
            if "freq" in row:
                _require(row["freq"] == self.key[3], "FREQUENCY")

    def observe(self, df):
        """Check the validated projection before any deduplication or type coercion."""
        self.guard()
        rows = _indexed(df.to_dict("records"), self.keys)
        _require(not self.seen.intersection(rows), "DUPLICATE")
        _require(self._subset(rows).keys() == rows.keys(), "OUT_OF_RANGE")
        self._check_values(rows)
        if self.pt:
            _require(rows == self.wanted, "INCOMPLETE")
        self.seen.update(rows)
        self.passed += len(rows)
        if not (self.pt or self.snapshot):
            for row in rows.values():
                val = row[self.basis]
                if self.key[3] == "1min":
                    stamp = datetime.fromtimestamp(val / 1000, _ZONE)
                    hm = stamp.hour * 60 + stamp.minute
                    _require(
                        (571 <= hm <= 690 or 781 <= hm <= 900)
                        and not (stamp.second or stamp.microsecond),
                        "OUTSIDE_SESSION",
                    )
                self.candidate = max(self.candidate, val) if self.candidate is not None else val

    def receive(self, meta):
        self.guard()
        _require(
            isinstance(meta, dict)
            and meta.get("version") == self.version
            and meta.get("ticket") == self.ticket
            and meta.get("truncated") is False,
            "INCOMPLETE",
        )
        _require(meta.get("transport_ok") is True, "FETCH")

    def before_write(self, conn, table, df, *, passthrough):
        self.guard()
        _require(table == self.table and passthrough == self.pt, "SCOPE")
        _require(schema_bound(conn, table) == self.schema, "SCHEMA")
        rows = _indexed(df.to_dict("records"), self.keys)
        self._check_values(rows)
        _require(rows.keys() <= self.seen, "UNBOUND")
        info = conn.execute(f"PRAGMA table_info({_ident(table)})").fetchall()
        if passthrough:
            # Compare the DuckDB projection of incoming types before TRUNCATE.
            columns = [(c[1], c[2]) for c in info]
            projection = conn.execute("DESCRIBE SELECT * FROM df").fetchall()
            _require(columns == [(c[0], c[1]) for c in projection] and rows == self.wanted, "SCHEMA")
        else:
            _require({c[1] for c in info if c[5]} == set(self.keys), "SCHEMA")
        current = _indexed(_records(conn, table, self.max_rows), self.keys)
        touched = current if passthrough else {k: current[k] for k in rows if k in current}
        if passthrough:
            _require(self.previous_digest == rows_digest(current.values(), self.keys), "PREIMAGE")
        else:
            for k, row in touched.items():
                _require(row.get("data_source", "mcp") == "mcp", "SOURCE")
                if any(
                    _json(row[col]) != _json(val)
                    for col, val in rows[k].items()
                    if col != "update_time"
                ):
                    _require(
                        self.previous_digest is not None
                        and rows_digest(current.values(), self.keys) == self.previous_digest,
                        "PREIMAGE",
                    )
                    proof = self.revision_proof
                    _require(
                        proof.get("ticket") == self.ticket
                        and proof.get("authority")
                        and type(proof.get("incoming")) is int
                        and type(proof.get("stored")) is int
                        and proof["incoming"] > proof["stored"],
                        "REVISION_UNVERIFIED",
                    )
        self._pending = rows
        self._writing = True

    def verify_write(self, conn):
        self.guard()
        stored = _indexed(_records(conn, self.table, self.max_rows), self.keys)
        _require(self._pending.keys() <= stored.keys(), "READBACK")
        for k, values in self._pending.items():
            _require(
                all(
                    col in stored[k] and _json(stored[k][col]) == _json(value)
                    for col, value in values.items()
                ),
                "READBACK",
            )
        if self.pt:
            _require(stored == self.wanted, "READBACK")
        _require(schema_bound(conn, self.table) == self.schema, "SCHEMA")

    def committed(self):
        self.written += len(self._pending)
        self._writing = False

    def verify_result(self, collector):
        self.guard()
        _require(self.seen == self.wanted.keys() and not self.rejected, "INCOMPLETE")
        conn = collector.writer.shared_conn()
        _require(schema_bound(conn, self.table) == self.schema, "SCHEMA")
        rows = _indexed(_records(conn, self.table, self.max_rows), self.keys)
        current = self._subset(rows)
        if not self.seen:
            proof = self.empty_proof
            _require(
                self.raw == 0
                and isinstance(proof, EmptyEvidence)
                and proof.reference
                and proof.reference not in (self.ticket, self.attempt_id)
                and (
                    proof.key,
                    proof.start,
                    proof.end,
                    proof.codes,
                    proof.snapshot,
                    proof.rule,
                    proof.whole_object,
                )
                == (
                    self.key,
                    self.start_date,
                    self.end_date,
                    self.codes,
                    self.version,
                    self.rule_version,
                    self.whole_object,
                )
                and proof.complete is True
                and type(proof.count) is int
                and proof.count == 0,
                "UNVERIFIED_EMPTY",
            )
            self.result["empty_reference"] = proof.reference
            _require(not current, "RETAINED_CONFLICT")
        elif self.snapshot:
            _require(self.wanted.keys() <= current.keys(), "READBACK")
            current = {k: current[k] for k in self.wanted}
            self.candidate = int(collector._snapshot_watermark(self.snapshot_day))
        else:
            _require(current.keys() == self.wanted.keys(), "INCOMPLETE")
        self._check_values(current)
        self.result["observed_digest"] = rows_digest(current.values(), self.keys)
        if self.written:
            self._record("DATA_COMMITTED")
        self._record("READBACK")
        self._audit(collector, "success" if self.raw else "empty")
        self._record("AUDIT")

    def _advance(self, collector):
        self.guard()
        self.result["progress"] = "NOT_APPLICABLE" if self.pt else "NO_ADVANCE"
        if self.candidate is None:
            return
        before = self._watermark(collector)
        _require(before == self._before, "WATERMARK_CHANGED")
        if before and self.candidate <= before["last_date"]:
            return
        _require(self.contiguous and self.codes == ("ALL",), "CONTINUITY")
        from .qfq_schema_contracts import pre_cutover_generation

        if self._coordinated:
            orch = collector._qfq_orchestrator()
            generation = (orch._ident["source_generation"], orch._ident["cutover_id"])
        else:
            generation = pre_cutover_generation(self.table, "mcp")
        _require(tuple(generation) == self.key[4:6], "WATERMARK")
        collector._advance_or_defer_watermark(
            "mcp", self.table, self.key[3], str(self.candidate), self._batch_id
        )
        self.result["progress"] = "DEFERRED" if self._coordinated else "ADVANCED"

    def finalize(self, collector):
        self._advance(collector)
        self.result["gate"] = "NOT_APPLICABLE"
        if self._coordinated:
            self.guard()
            _require(self._watermark(collector) == self._before, "WATERMARK_CHANGED")
            _require(self._factor_version(collector._qfq_aux_path()) == self._factor_hash, "QFQ_SCOPE")
            summary = collector.qfq_run_post_ingest(self._batch_id)
            collector._last_qfq_cycle_summary = summary
            self.result["gate"] = getattr(summary, "status", "UNKNOWN")
            if self.result["progress"] == "DEFERRED" and self.result["gate"] == "finalized":
                self.result["progress"] = "ADVANCED"
        if not self.pt:
            after = self._watermark(collector)
            self.result["progress_after"] = _digest(after)
            if self.result["progress"] == "ADVANCED":
                _require(after and after["last_date"] == self.candidate, "PROGRESS_PENDING")
            else:
                _require(after == self._before, "PROGRESS_PENDING")
        self._record("PROGRESS")

    def quality(self, collector):
        self.result["audit_run"] = True
        quality_ok = collector._run_full_quality_audit(tables=[self.table])
        report = getattr(collector, "_last_quality_audit", None) or {}
        self.result.update(
            audit_ok=bool(quality_ok),
            audit_table_ok=report.get("audit_table_ok"),
            audit_global_ok=report.get("audit_global_ok"),
        )
        if not quality_ok or not report or report.get("incomplete"):
            state = "AUDIT_INCOMPLETE"
        elif self.result["gate"] not in ("NOT_APPLICABLE", "finalized"):
            state = "HELD"
        else:
            state = "VERIFIED"
        self.result.update(
            state=state, complete=state == "VERIFIED", reason=None if state == "VERIFIED" else state
        )
        self._record("FINAL")
        return quality_ok

    def fail(self, collector, exc):
        self.result.setdefault("error_type", type(exc).__name__)
        reason = str(exc) if isinstance(exc, ScopeError) else "INCOMPLETE"
        self.result.update(state="PENDING", reason=reason, complete=False)
        if not self._audit_done and self._batch_id:
            try:
                self._audit(collector, "failed", "FULL_SCOPE_" + reason)
            except Exception:
                self.result["audit_failure"] = "AUDIT_UNAVAILABLE"
        if self._seq:
            try:
                phase = (
                    "IN_DOUBT"
                    if self._writing
                    or self.written
                    or self._audit_done
                    and self.result.get("batch_status") != "failed"
                    else "FAILED"
                )
                self._record(phase)
            except Exception:
                self.result["evidence_failure"] = "EVIDENCE_PENDING"
        return False

    def reconcile(self, collector, *, release_ref):
        """Recover evidence only. Never reissue the original request or promote progress.

        The controller must first confirm termination of the earlier writer. Require
        the same independently provisioned scope. An unverifiable partial commit
        remains in doubt, with its range available for an explicit later review.
        """
        _require(release_ref and not self.started, "IN_FLIGHT")
        with self.exclusive(collector):
            self.started = True
            self.deadline = time.monotonic_ns() + int(self.timeout_s * 1e9)
            self.guard()
            old = self.store.head(self.sid, self.unit)
            _require(
                old
                and old["attempt_id"] == self.attempt_id
                and old["detail"]["evidence"] == self.ticket,
                "UNBOUND",
            )
            if old["phase"] in ("FINAL", "RECONCILED"):
                return old
            _require(
                old["phase"]
                in ("INTENT", "DATA_COMMITTED", "READBACK", "AUDIT", "PROGRESS", "IN_DOUBT"),
                "NO_RECOVERY",
            )
            detail = dict(old["detail"])
            self._seq = old["seq"]
            self.lo = date.fromisoformat(self.start_date)
            self.hi = date.fromisoformat(self.end_date)
            self.snapshot = detail["kind"] == "snapshot"
            self.pt = detail["kind"] == "passthrough"
            conn = collector.writer.shared_conn()
            _require(schema_bound(conn, self.table) == self.schema, "SCHEMA")
            rows = _indexed(_records(conn, self.table, self.max_rows), self.keys)
            current = self._subset(rows)
            matches = (
                self.wanted.keys() <= current.keys()
                if self.snapshot
                else self.wanted.keys() == current.keys()
            )
            if matches:
                try:
                    self._check_values({k: current[k] for k in self.wanted})
                except ScopeError:
                    matches = False
            db = Path(collector.batch_audit.db_path).resolve()
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as audit:
                receipt = audit.execute(
                    "SELECT status,task_name,source,table_name,freq FROM batch_audit WHERE batch_id=?",
                    (detail["batch_id"],),
                ).fetchone()
            after = None if self.pt else self._watermark(collector)
            untouched = _digest(after) == detail["progress_before"]
            linked = (
                after
                and after["last_batch_id"] == detail["batch_id"]
                and after["last_date"] == detail["candidate"]
            )
            expected_status = "success" if self.wanted else "empty"
            batch_ok = receipt == (expected_status, self.task_name, "mcp", self.table, self.key[3])
            detail.update(
                release_ref=release_ref,
                observed_digest=rows_digest(current.values(), self.keys),
                audit_recorded=bool(receipt),
                progress_after=_digest(after),
                complete=False,
                state="PENDING",
                reason="IN_DOUBT",
                unresolved=[[self.start_date, self.end_date]],
            )
            if old["phase"] != "IN_DOUBT":
                self._seq = self.store.append(
                    self.sid,
                    self.unit,
                    self.attempt_id,
                    "IN_DOUBT",
                    detail,
                    previous=self._seq,
                    deadline_ns=self.deadline,
                )
            if (
                matches
                and batch_ok
                and (untouched or linked)
                and (self.wanted or detail.get("empty_reference"))
            ):
                self.guard()
                detail.update(
                    state="RECONCILED",
                    reason="QUALITY_REVIEW_REQUIRED",
                    progress="NO_ADVANCE" if untouched else "ADVANCED",
                )
                self.store.append(
                    self.sid,
                    self.unit,
                    self.attempt_id,
                    "RECONCILED",
                    detail,
                    previous=self._seq,
                    deadline_ns=self.deadline,
                )
            return self.store.head(self.sid, self.unit)

    @property
    def coordinated(self):
        return self._coordinated

    outer_audit = False
    cancel_check = None

    def check_cancel(self):
        self.guard()
        if self.cancel_check and self.cancel_check():
            from .task_resume import TaskCancelled

            raise TaskCancelled("controlled full scope cancelled")

    def interrupted(self, reason="INTERRUPTED"):
        self.result.update(state=reason, reason=reason, complete=False)
        if self._seq:
            self._record("IN_DOUBT" if self._writing or self.written else "FAILED")

    def source_chain(self, collector, task):
        self.guard()
        _require(collector.sources_cfg["sources"]["mcp"].get("enabled", False), "UNBOUND_SOURCE")
        supported, _ = self.adapter.supports_task(self.table, self.key[3])
        _require(supported, "UNBOUND_SOURCE")
        return ["mcp"]

    def check_adapter(self, adapter):
        self.guard()
        _require(adapter is self.adapter and adapter.scope_version == self.version, "UNBOUND_SOURCE")
        if self.result.get("factor_shards"):
            self._verify_aux_input(adapter)
        if self.table in ("etf_daily", "etf_minutes", "stock_daily", "stock_minutes"):
            _inside(adapter.qfq_aux_override, self.store.instance.main.parent)

    def observe_validated(self, frame, n, rejected):
        _require(not rejected and len(frame) == n, "INCOMPLETE")
        current = frame.copy()
        if "data_source" in current.columns:
            current["data_source"] = self._task.get("data_source_label", "mcp")
        self.observe(current)

    def classify_error(self, exc):
        from .daemon import _WriteScopeDeferred

        if isinstance(exc, (ScopeError, _WriteScopeDeferred)):
            raise exc
        self.result["error_type"] = type(exc).__name__
        raise ScopeError("WRITE" if self._writing else "FETCH") from exc

    def run_once(self, collector, task_name, mode, quality_audit):
        from .daemon import _WriteScopeDeferred

        self.guard_path(collector)
        tasks = [t for t in collector.tasks_cfg["tasks"] if t["name"] == task_name]
        ok = False
        deferred = 0
        if len(tasks) == 1 and quality_audit == "task" and not self.started:
            self.outer_audit = True
            try:
                ok = collector.execute_task(
                    tasks[0], mode=mode, run_quality_audit=False, full_scope=self
                )
                if ok:
                    try:
                        self.quality(collector)
                    except Exception as exc:
                        ok = self.fail(collector, exc)
            except _WriteScopeDeferred:
                deferred = 1
            finally:
                self.outer_audit = False
        else:
            self.result.update(state="PENDING", reason="REQUEST_SCOPE", complete=False)
        return dict(
            task_found=len(tasks) == 1,
            task_ok=ok,
            task_deferred=deferred,
            audit_run=self.result.get("audit_run", False),
            audit_ok=self.result.get("audit_ok", False),
            audit_table_ok=self.result.get("audit_table_ok"),
            audit_global_ok=self.result.get("audit_global_ok"),
        )


def rows_digest(rows, keys):
    """Stable content comparison independent of the order in a response."""
    indexed = _indexed(rows, keys)
    return _digest(sorted(_json(row) for row in indexed.values()))
