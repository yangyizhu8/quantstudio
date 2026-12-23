"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 受控读取边界。"""
from dataclasses import replace
from time import monotonic_ns
from unittest.mock import Mock

import pytest

from quantstudio.delivery import readonly_diagnosis as service
from tests.test_w3_readonly_parity import sample


class Reader:
    supports_limits = True
    in_flight = False

    def __init__(self, ctx, fail_at, error):
        self.fact = next(iter(ctx.read_facts.values()))
        self.calls = []
        self.limit = ctx.budget["max_bytes"]
        self.fail_at = fail_at
        self.error = error

    def __call__(self, key, *, deadline_ns, byte_limit):
        assert 0 < deadline_ns - monotonic_ns() <= 5_000_000_000
        assert byte_limit == self.limit - 16 * len(self.calls)
        self.calls.append(key)
        if len(self.calls) == self.fail_at:
            if isinstance(self.error, TimeoutError):
                self.in_flight = getattr(self.error, "cancel_confirmed", None) is not True
            raise self.error
        return dict(self.fact, key=key, bytes_read=16)


def bounded(error, fail_at=2):
    ctx = sample()
    tasks = [dict(ctx.tasks[0], name=name, source=name) for name in ("A", "B", "C")]
    reader = Reader(ctx, fail_at, error)
    return replace(ctx, tasks=tasks, read_facts=reader, offline_reader=True), reader


@pytest.mark.parametrize("case", ["busy", "first", "permission", "confirmed", "unknown"])
def test_cancel_and_busy(case, monkeypatch):
    error = {"busy": BlockingIOError(), "first": BlockingIOError(), "permission": PermissionError(),
             "confirmed": TimeoutError(), "unknown": TimeoutError()}[case]
    if case == "confirmed":
        error.cancel_confirmed = True
    ctx, reader = bounded(error, 1 if case == "first" else 2)
    for name in ("diagnose_sync", "project_diagnose_sync_result"):
        monkeypatch.setattr(service, name, Mock(wraps=getattr(service, name)))
    view = service.diagnose(ctx)
    assert service.diagnose_sync.call_count == service.project_diagnose_sync_result.call_count == 1
    assert len(reader.calls) == (1 if case == "first" else 2)
    assert view["reads"]["unvisited"] == 3 - len(reader.calls)
    assert view["items"][-1]["review"] == "未读取，待核"
    assert view["items"][-1]["session_max"] is None
    if case == "first":
        assert view["state"] == "UNAVAILABLE" and view["reason"] == "BUSY"
    else:
        assert view["state"] == "PARTIAL"
        assert view["items"][0]["session_max"] == "2026-12-11"
    if case == "busy":
        assert view["reason"] == "BUSY" and view["reads"]["stopped"] == "UNAVAILABLE"
        assert "UNAVAILABLE" in view["items"][1]["reason_codes"]
        assert view["items"][1]["review"] == "BUSY"
    if case == "permission":
        assert view["reason"] != "BUSY"
    if case == "unknown":
        assert service.diagnose(ctx)["reason"] == "IN_FLIGHT_UNKNOWN"
        assert len(reader.calls) == 2
    if case == "confirmed":
        assert not reader.in_flight and view["reads"]["cancel_confirmed"] is True


@pytest.mark.parametrize("value,ok", [
    ("09:30", False), ("09:31", True), ("11:30", True), ("11:31", False),
    ("13:00", False), ("13:01", True), ("15:00", True), ("15:01", False), ("15:30", False),
])
def test_minute_limits(value, ok):
    check = service.minute_valid
    dt = "2026-12-11T" + value
    assert check(dt + ":00+08:00", None, True) is ok
    assert not check(dt + ":01+08:00", None, True)
    assert not check(dt + ":00.000001+08:00", None, True)
    assert not check(dt, None, True)
    assert not check(dt + ":00+08:00", None, False)
    assert not check(123, "unknown", True)


@pytest.mark.parametrize("field,value", [
    ("stable", False), ("version_after", "w2"), ("observed_at", "2026-12-10T08:00:00+08:00"),
    ("scope_verified", False), ("key", ("wrong",)), ("evidence_id", None),
])
def test_evidence_boundary(field, value):
    ctx = sample()
    next(iter(ctx.read_facts.values()))[field] = value
    view = service.diagnose(ctx)
    assert view["state"] == "UNAVAILABLE"
    assert view["items"][0]["committed_watermark"] is None


def test_no_unlimited_calls():
    ctx, reader = bounded(BlockingIOError())
    assert service.diagnose(replace(ctx, offline_reader=False))["state"] == "UNAVAILABLE"
    for bad in (0, -1, True, 1.1):
        assert service.diagnose(replace(ctx, budget=dict(ctx.budget, max_bytes=bad)))["reason"] == "INVALID_BUDGET"
    assert not reader.calls
    reader.limit = 16
    view = service.diagnose(replace(ctx, budget=dict(ctx.budget, max_bytes=reader.limit)))
    assert len(reader.calls) == 1 and view["reads"]["measured_bytes"] == 16


def test_public_readonly_view_alias():
    from quantstudio.delivery.readonly_diagnosis import build_readonly_view, diagnose

    assert build_readonly_view is diagnose
    assert build_readonly_view(None) == diagnose(None) == service.unavailable()


def test_busy_unvisited_excludes_disabled_tail():
    ctx, reader = bounded(BlockingIOError())
    disabled = dict(ctx.tasks[0], name="D", source="D", enabled=False)
    view = service.diagnose(replace(ctx, tasks=[*ctx.tasks, disabled]))
    a, b, c, d = view["items"]
    assert [key[1] for key in reader.calls] == ["A", "B"]
    assert view["state"] == "PARTIAL" and view["reason"] == "BUSY"
    assert view["reads"]["stopped"] == "UNAVAILABLE" and view["reads"]["unvisited"] == 1
    assert a["session_max"] == "2026-12-11" and a["reason_codes"] == []
    assert b["review"] == "BUSY" and b["reason_codes"] == ["UNAVAILABLE"]
    assert c["reason_codes"] == ["UNAVAILABLE"] and d["reason_codes"] == ["DISABLED"]
    assert (c["review"], d["review"]) == ("未读取，待核", "已禁用")
    assert d["enabled"] is False and c["session_max"] is d["session_max"] is None
