"""[SDD-SYNC: v1.6 SPEC-W2-CONSUME-001] 真实解释器与无作业契约，桌面和浏览器另跑。"""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_m3_w2_consumer import sample
from quantstudio.web.api.ptrade_deploy import router


def test_cli_and_api_no_job(tmp_path, monkeypatch):
    sample(tmp_path, monkeypatch, True)
    cmd = [sys.executable, "-m", "quantstudio.strategy_compiler.cli", "deploy", "@registered",
           "--managed-task", "task-1", "--ack-degraded"]
    result = subprocess.run(cmd, input="YES\n", capture_output=True, encoding="utf8", timeout=60,
                            env=dict(os.environ, PYTHONUTF8="1"))
    assert result.returncode == 3, result.stderr
    error = json.loads(result.stderr.strip().splitlines()[-1])
    assert error["detail"]["ack_state"] == "absent" and "job_id" not in error
    app = FastAPI()
    app.state.settings = SimpleNamespace(production_readonly=False)
    app.include_router(router)
    with TestClient(app) as client:
        path = "/api/deploys/ptrade"
        body = dict(managed_task="task-1", action="inspect")
        assert client.post(path, json=body).status_code == 403
        client.headers["X-Confirm"] = "true"
        for key in ("version", "source", "credential", "ack", "profile", "manifest", "job_id"):
            assert client.post(path, json=dict(body, **{key: "x"})).status_code == 422
        reply = client.post(path, json=body)
        assert reply.status_code == 409 and "job_id" not in reply.json()
        assert reply.json()["error"]["code"] == "HANDOFF_DEGRADED_BLOCKED"
        assert not list((tmp_path / "audit").iterdir())
        action = dict(body, action="deploy", confirm_managed=True,
                      ack=dict(overwrite=True, archive=True, no_auto_rollback=True))
        for key in action["ack"]:
            assert client.post(path, json=dict(action, ack=dict(action["ack"], **{key: 1}))).status_code == 422
        assert client.post(path, json=action).status_code == 409
        event = reply.json()["error"]["detail"]["event_id"]
        for _ in range(2):
            response = client.post(path, json=dict(body, action="ack_degraded", event_id=event))
            assert response.status_code == 409 and response.json()["error"]["detail"]["ack_state"] == "recorded"
        assert len(list((tmp_path / "audit").rglob("*.json"))) == 1
        assert not list((tmp_path / "delivery").iterdir())
