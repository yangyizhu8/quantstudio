"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 同一合成输入与手工预期。"""
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from quantstudio.delivery.readonly_diagnosis import Context, identity


def sample(case="equal"):
    task = dict(profile="mcp_only", source="mcp", table="index_daily", freq="daily",
                generation="g1", cutover_id="cut1", tz="Asia/Shanghai", name="指数日线", enabled=True)
    key = identity(task)
    days = [(date(2026, 12, 7) + timedelta(days=i)).isoformat() for i in range(5)]
    rule = dict(basis="time", publication_version="pub-a", requires_universe=True,
                publication={d: d + "T16:00:00+08:00" for d in days})
    if case != "missing":
        rule["cloud_applicable"] = case == "equal"
    policy = dict(max_age_s=600, tables={"index_daily": rule},
                  calendar=dict(open_days=days, start=days[0], end="2026-12-13",
                                exchange="SSE", version="cal-a", trusted=True))
    fact = dict(key=key, evidence_id="proof-a", observed_at="2026-12-13T17:59:59+08:00",
                scope_verified=True, stable=True, version_before="w1", version_after="w1",
                file_mtime=123, audit_complete=True, audit_run_id="run-1", run_id="run-1",
                result="success", keys_verified=True, scope_id="A", expected_scope_id="A",
                truncated=False, eligibility_verified=True, suspensions_verified=True,
                expected_keys=[("A", 1)], actual_keys=[("A", 1)], db_max=days[-1],
                watermark_count=1, watermark=days[-1], has_data=True)
    if case == "equal":
        fact.update(cloud_version="snapshot", cloud_latest=days[-1], cloud_comparable=True)
    return Context([task], {key: fact}, "2026-12-13T18:00:00+08:00", policy,
                   dict(timeout_s=30, read_timeout_s=5, max_requests=100, max_bytes=2000000), "v1")


def web(factory):
    from fastapi.testclient import TestClient
    from quantstudio.web.app import create_app
    from quantstudio.web.core.config import Settings
    cfg = Settings.from_env()
    app = create_app(cfg)
    app.state.sync_diagnosis_factory = factory
    client = TestClient(app, base_url=f"http://127.0.0.1:{cfg.port}")
    return client, {"x-web-token": app.state.tokens.token}


# 首次构造后持有应用对象，避免后续用例复用已销毁的 QConfig。
_qt_apps = []


def desktop(tmp_path, factory, task):
    from PyQt6.QtWidgets import QApplication
    from quantstudio.gui.tabs.task_tab import TaskTab
    app = QApplication.instance() or QApplication([])
    if app not in _qt_apps:
        _qt_apps.append(app)
    (tmp_path / "collector_tasks.json").write_text(json.dumps({"tasks": [task]}), encoding="utf-8")
    host = SimpleNamespace(config_dir=tmp_path, app_root=tmp_path, db_helper=SimpleNamespace(),
                           current_profile="mcp_only", profile_options=lambda: [("mcp_only", "MCP")],
                           sync_diagnosis_factory=factory)
    tab = TaskTab(host)
    tab.show()
    return app, tab


def wait_display(app, tab):
    from time import monotonic
    from PyQt6.QtTest import QTest
    limit = monotonic() + 5
    while monotonic() < limit:
        app.processEvents()
        if tab._diagnosis_generation and tab._pending_diagnosis is None:
            return
        QTest.qWait(10)
    pytest.fail("诊断未及时回传")


@pytest.mark.parametrize("case", ["equal", "na", "missing"])
@pytest.mark.parametrize("surface", ["cli", "web", "pyqt"])
def test_three_end_matrix(case, surface, monkeypatch, tmp_path, capsys):
    from quantstudio.delivery import readonly_cli
    ctx = sample(case)
    raw = "EQUAL" if case == "equal" else "UNKNOWN"
    expected = ["指数日线", "index_daily", "2026-12-11", "2026-12-13T17:59:59+08:00",
                raw, "CURRENT", "COMPLETE", "NOT_APPLICABLE", "proof-a"]
    if case == "na":
        expected += ["G2_NOT_APPLICABLE_RAW_UNKNOWN", "不适用云端比较", "已原样保留"]
    if surface == "pyqt":
        app, tab = desktop(tmp_path, lambda: ctx, ctx.tasks[0])
        try:
            wait_display(app, tab)
            rendered = tab.task_table.item(0, 4).toolTip()
            assert all(word in rendered for word in expected)
            assert tab.task_table.item(0, 5).text() == "2026-12-11"
            assert tab.task_table.item(0, 6).text() == "NOT_APPLICABLE"
        finally:
            tab.close()
        return
    if surface == "cli":
        monkeypatch.setattr(readonly_cli, "context_factory", lambda: ctx)
        capsys.readouterr()
        code = readonly_cli.main(["--format", "json"])
        view = json.loads(capsys.readouterr().out)
        assert code == (3 if case == "missing" else 0)
    else:
        client, headers = web(lambda: ctx)
        response = client.get("/api/sync/diagnosis", headers=headers)
        assert response.status_code == 200
        view = response.json()
    row, = view["items"]
    assert row["key"] == list(identity(ctx.tasks[0]))
    assert row["committed_watermark"] == row["session_max"] == row["db_max_raw"] == "2026-12-11"
    assert row["comparison"] == "EQUAL" and row["cloud_comparison"] == raw
    assert row["freshness"] == row["evidence_state"] == "CURRENT"
    assert row["coverage"] == "COMPLETE" and row["quality_gate"] == "NOT_APPLICABLE"
    assert row["cloud_g2"]["raw_cloud_comparison"] == raw
    assert view["state"] == ("PARTIAL" if case == "missing" else "OK")
    assert all(word in json.dumps(view, ensure_ascii=False) for word in expected)
