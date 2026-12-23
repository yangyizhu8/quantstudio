"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 入口、访问控制和窗口调度。"""
import json
from unittest.mock import Mock

import pytest

from quantstudio.delivery import readonly_cli, readonly_diagnosis as service
from tests.test_w3_readonly_parity import desktop, sample, wait_display, web
from tests.test_w3_readonly_limits import bounded


def test_cli_readonly(monkeypatch, capsys):
    factory = Mock(return_value=sample("na"))
    monkeypatch.setattr(readonly_cli, "context_factory", factory)
    for args, code in [(["--help"], 0), (["--sql", "select"], 2), (["--daemon"], 2)]:
        with pytest.raises(SystemExit) as exc:
            readonly_cli.main(args)
        assert exc.value.code == code
    factory.assert_not_called()
    capsys.readouterr()
    assert readonly_cli.main([]) == 0
    assert "G2_NOT_APPLICABLE_RAW_UNKNOWN" in capsys.readouterr().out
    factory.return_value = None
    assert readonly_cli.main(["--format", "json"]) == 3
    assert json.loads(capsys.readouterr().out)["reason"] == "PROVIDER_NOT_READY"
    factory.side_effect = RuntimeError("do-not-disclose")
    assert readonly_cli.main([]) == 4
    assert "do-not-disclose" not in capsys.readouterr().err


def test_web_full_auth():
    factory = Mock(return_value=sample())
    client, headers = web(factory)
    path = "/api/sync/diagnosis"
    for bad, expected in [({}, 401), ({"x-web-token": "invalid"}, 401),
                          ({"host": "invalid.example"}, 403), ({"origin": "https://invalid.example"}, 403)]:
        assert client.get(path, headers=bad).status_code == expected
    for method in ("post", "put", "delete", "patch"):
        assert getattr(client, method)(path, headers=headers).status_code == 405
    assert client.get(path + "?sql=select", headers=headers).status_code == 400
    factory.assert_not_called()
    for ctx, state, code in [(sample(), "OK", 200), (sample("missing"), "PARTIAL", 200),
                             (None, "UNAVAILABLE", 503)]:
        factory.return_value = ctx
        response = client.get(path, headers=headers)
        assert response.status_code == code and response.json()["state"] == state
        assert response.headers["Cache-Control"] == "no-store"
    for index, code in [(1, 503), (2, 200)]:
        factory.return_value, reader = bounded(BlockingIOError(), index)
        response = client.get(path, headers=headers)
        assert response.status_code == code and response.json()["reason"] == "BUSY"
        assert len(reader.calls) == index
    assert factory.call_count == 5
    for url, fields in [("/api/tasks", {"tasks", "jobs"}), ("/api/daemon/status", {"daemon", "identity", "holder"})]:
        assert client.get(url).status_code == 401
        response = client.get(url, headers=headers)
        assert response.status_code == 200 and fields <= response.json().keys()
    assert factory.call_count == 5


def test_pyqt_display(tmp_path, monkeypatch):
    ctx = sample("na")
    factory = Mock(return_value=ctx)
    for name in ("diagnose_sync", "project_diagnose_sync_result"):
        monkeypatch.setattr(service, name, Mock(wraps=getattr(service, name)))
    app, tab = desktop(tmp_path, factory, ctx.tasks[0])
    try:
        tab.refresh()
        tab.refresh()
        wait_display(app, tab)
        tab._render_tasks()
        tab._apply_all_task_buttons_state()
        tab._schedule_degraded_retry()
        assert tab.task_table.columnCount() == 9
        assert tab.task_table.cellWidget(0, 8)
        assert "已原样保留" in tab.task_table.item(0, 4).toolTip()
        tab._accept_diagnosis(0, service.unavailable())
        assert tab.task_table.item(0, 4).text() == "2026-12-11"
        assert factory.call_count == service.diagnose_sync.call_count == service.project_diagnose_sync_result.call_count == 1
        tab.tasks[0]["generation"] = "other"
        tab._render_tasks()
        assert tab.task_table.item(0, 4).text() == "待核"
        tab.mw.sync_diagnosis_factory = None
        tab.refresh()
        assert service.diagnose_sync.call_count == 1
    finally:
        tab.close()
