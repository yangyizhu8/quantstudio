"""[SDD-SYNC: v1.6 SPEC-W2-CONSUME-001] 受控第一跳、批二生产与独立登记。"""
import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.test_m2_s1_handoff_manifest import _offline, _get_json, _put_json, _raw_sha, _refresh
from quantstudio.core.path_policy import operator_policy
from quantstudio.ptrade_deploy import handoff_manifest as hm, runner
from quantstudio.ptrade_deploy.quickmode import build_quick_config
from quantstudio.strategy_compiler import orchestrator
from quantstudio.strategy_compiler.source_import import convert_source

REPO = Path(__file__).resolve().parents[1]


def oid(repo, rev="HEAD"):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(repo), "rev-parse", rev],
                                   text=True).strip()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def register(base, tasks, patch):
    doc = dict(schema_version="w2/1", snapshot_id="offline-1", tasks=tasks,
               issued_at="2025-02-10T12:00:00+08:00",
               expires_at=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat())
    path = base / "snapshot.json"
    _put_json(path, doc)
    patch.setenv("QS_W2_ROOT", str(base))
    patch.setenv("QS_W2_SNAPSHOT_SHA256", _raw_sha(path))
    patch.setenv("QS_W2_ACTOR", "offline-auditor")


def sample(base, patch, degraded=False, producer=None):
    producer = producer or REPO
    base.mkdir(parents=True, exist_ok=True)
    for sub in ("inputs", "credentials", "db", "configs", "export/demo", "delivery", "audit"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    verdict = "DEGRADED" if degraded else "PASS"
    fixture = base / "fixture"
    fixture.mkdir()
    req = _offline(fixture, verdict)
    inp = req["inputs"] = req["inputs"].rename(base / "inputs/run01")
    cred = req["credential"] = req["credential"].rename(base / "credentials/run01.json")
    root = req["managed_root"] = req["managed_root"].rename(base / "packages")
    req["policy"] = operator_policy(source_roots=(root,))
    db = (fixture / "slice.db").rename(base / "db/slice.db")
    original = inp / "original.py"
    original.write_bytes(b"# offline\ndef initialize(context):\n    g.max_hold = 5\n\ndef handle_data(context, data):\n    pass\n")
    converted = convert_source(str(original), strategy_id="demo", verbose=False)
    assert converted.converted_code
    bt = inp / "demo_ptrade.py"
    bt.write_bytes(converted.converted_code.encode())
    sir = inp / "source_import_report.json"
    report = _get_json(sir)
    report["design_metadata_resolution"]["source_sha256"] = _raw_sha(original)
    _put_json(sir, report)
    card = _get_json(inp / "run_card.json")
    for row in card["artifacts"]:
        p = inp / row["name"]
        row.update(path=str(p), sha256=_raw_sha(p))
    _put_json(inp / "run_card.json", card)
    common = dict(source_strategy_sha256=_raw_sha(original), ptrade_backtest_sha256=_raw_sha(bt))
    for name in ("evidence.json", "alignment.json", "equiv.json"):
        path = inp / name
        obj = dict(_get_json(path), **common)
        if degraded and "daily" in obj:
            obj["daily"][0]["ptrade"]["nav"] = "0.999"
        if name != "evidence.json":
            obj["evidence_sha256"] = _raw_sha(inp / "evidence.json")
        _put_json(path, obj)
    _refresh(req, **common, db_path_used=str(db), db_path_requested=str(db),
             source_commit_sha=oid(REPO, "HEAD^"))
    with patch.context() as local:
        # 仅夹具选择真实本地生产仓，未改任何仓的 HEAD 或 Git 返回值。
        local.setattr(hm, "_REPO_ROOT", producer)
        result = orchestrator.run_managed_w5(**req)
        assert result["handoff"] == "VALID_" + verdict
        if not degraded:
            assert hm.verify_w5_receipt(**req)["status"] == "VALID_PASS"
    if not degraded and oid(producer) != oid(REPO):
        with pytest.raises(ValueError):
            hm.verify_w5_receipt(**req)
    c = _get_json(cred)
    task = dict(task_id="task-1", artifact_id="demo", run_id="run01",
                kind="DEGRADED_DIAGNOSTIC" if degraded else "PASS_PACKAGE",
                approved_version="v1.5", expected_producer_commit=oid(producer),
                source_commit_sha=c["source_commit_sha"], inputs="inputs/run01",
                credential="credentials/run01.json", credential_sha256=_raw_sha(cred),
                managed_root="packages", contract_raw_sha256=c["contract_sha256"],
                contract_lf_sha256=hm.compute_contract_table_sha256(), inputs_sha256=c["hashes"],
                source_sha256=_raw_sha(bt), approved_target="demo", profile="daily_eod_1450", keep_versions=5)
    source = bt
    if degraded:
        task["diagnostic_sha256"] = _sha(_canonical(dict(
            artifact_id="demo", run_id="run01", producer_commit=oid(producer),
            credential_sha256=_raw_sha(cred), inputs_sha256=c["hashes"])))
    else:
        source = base / "export/demo/demo_ptrade.py"
        source.write_bytes(bt.read_bytes())
        gen = orchestrator._write_gen_sidecar(source, "demo")
        cfg = base / "configs/deploy.yaml"
        cfg.write_bytes(build_quick_config("demo", str(source), output_root=str(base / "delivery"),
                                           dir_name="demo", keep_versions=5).encode())
        task.update(export_ref="export/demo/demo_ptrade.py", gen_ref="export/demo/demo_ptrade.py.gen.json",
                    gen_sha256=_raw_sha(gen), config_ref="configs/deploy.yaml", config_sha256=_raw_sha(cfg))
        for name in ("handoff", "index", "complete"):
            task[name + "_sha256"] = _raw_sha(root / "demo/run01" / (name + ".json"))
    task["source_identity"] = [source.stat().st_dev, source.stat().st_ino]
    register(base, [task], patch)
    return task


def test_managed_pass(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    sample(tmp_path, monkeypatch)
    v = m.verify("task-1")
    Path(str(v.source) + ".handoff.json").write_bytes(b"broken")
    monkeypatch.setattr(hm, "resolve_manifest_path", lambda *a: pytest.fail("不可发现旁件"))
    out = runner.run_deploy(str(v.config), policy=v.policy(), managed_task="task-1")
    assert out.status == "PASS" and out.params["require_handoff_manifest"] is True, out
    assert out.params["handoff_manifest_status"] == "VALID_PASS"
    assert all(row.status == "PASS" for row in out.stage_results.values())
    assert runner.run_deploy(str(v.config), policy=v.policy()).params["exit_code"] == 9
    for override in (dict(compat=True), dict(handoff_manifest="x")):
        assert runner.run_deploy(str(v.config), **m.deploy_options(v), **override).params["exit_code"] == 9
    copy = v.source.with_name("copy.py")
    copy.write_bytes(v.source.read_bytes())
    with pytest.raises(ValueError):
        m.guard_history(copy, v.policy())
    (tmp_path / "snapshot.json").write_bytes(b"{}")
    assert runner.run_deploy(str(v.config), policy=v.policy()).params["exit_code"] == 9


def test_commits_and_external_anchors(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    t = sample(tmp_path, monkeypatch)
    for key in ("expected_producer_commit", "source_commit_sha"):
        for value in ("0" * 40, oid(REPO, "HEAD^{tree}"), oid(REPO)[:8], oid(REPO).upper(),
                      oid(REPO, "HEAD^^"), t["source_commit_sha" if key.startswith("expected") else "expected_producer_commit"]):
            register(tmp_path, [dict(t, **{key: value})], monkeypatch)
            assert m.inspect_task("task-1", "cli")["exit_code"] == 9
    for key in ("contract_raw_sha256", "contract_lf_sha256", "credential_sha256", "handoff_sha256",
                "index_sha256", "complete_sha256", "gen_sha256", "source_sha256", "config_sha256"):
        register(tmp_path, [dict(t, **{key: "1"*64})], monkeypatch)
        assert m.inspect_task("task-1", "cli")["code"] == m.INVALID
    register(tmp_path, [t], monkeypatch)
    folder = tmp_path / "packages/demo/run01"
    for name in ("handoff", "index", "complete"):
        p = folder / (name + ".json")
        original = p.read_bytes()
        p.write_bytes(original + b" ")
        assert m.inspect_task("task-1", "web")["exit_code"] == 9
        p.write_bytes(original)
    hand, index, done = (folder / (name + ".json") for name in ("handoff", "index", "complete"))
    other = oid(REPO, "HEAD^^")
    hand.write_bytes((json.dumps(dict(_get_json(hand), producer_commit=other),
                                 ensure_ascii=False, indent=2) + "\n").replace("\n", os.linesep).encode())
    idx = dict(_get_json(index), producer_commit=other)
    idx["files"]["handoff.json"] = dict(size=hand.stat().st_size, sha256=_raw_sha(hand))
    index.write_bytes(_canonical(idx))
    done.write_bytes(_canonical(dict(_get_json(done), index_sha256=_raw_sha(index))))
    assert m.inspect_task("task-1", "web")["exit_code"] == 9
    for path in (hand, index, done):
        t[path.stem + "_sha256"] = _raw_sha(path)
    register(tmp_path, [t], monkeypatch)
    assert m.inspect_task("task-1", "web")["exit_code"] == 9


def test_diagnostic_no_package_access(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    t = sample(tmp_path, monkeypatch, True)
    root = tmp_path / "packages"
    assert not (root / "demo/run01").exists()
    for attr in ("open", "iterdir", "stat", "lstat", "glob", "rglob"):
        method = getattr(Path, attr)
        def check(path, *args, original=method, **kwargs):
            if root == path or root in path.parents:
                pytest.fail("诊断不得探测包")
            return original(path, *args, **kwargs)
        monkeypatch.setattr(Path, attr, check)
    for attr in ("verify_w5_receipt", "_managed_w5", "_freeze_w5", "resolve_manifest_path"):
        monkeypatch.setattr(hm, attr, lambda *a, **kw: pytest.fail("禁止回读生产入口"))
    for channel in ("cli", "pyqt", "web"):
        first = m.inspect_task("task-1", channel)
        assert first["code"] == m.BLOCKED and first["exit_code"] == 3
        assert first["detail"]["ack_state"] == "absent"
        event = first["detail"]["event_id"]
        assert m.inspect_task("task-1", channel, "wrong")["exit_code"] == 9
        for _ in range(2):
            result = m.inspect_task("task-1", channel, event)
            assert result["detail"]["ack_state"] == "recorded"
        with monkeypatch.context() as local:
            def denied(*args):
                raise PermissionError
            local.setattr(m, "_audit", denied)
            failed = m.inspect_task("task-1", channel, event)
            assert failed["exit_code"] == 3 and failed["detail"]["ack_state"] == "write_failed"
    audit = m._audit_io_path(tmp_path / "audit")
    assert len(list(audit.rglob("*.json"))) == 3
    assert not list((tmp_path / "delivery").iterdir())
    for name in [*t["inputs_sha256"], None]:
        p = tmp_path / t["inputs"] / name if name else tmp_path / t["credential"]
        data = p.read_bytes()
        p.write_bytes(data + b" ")
        assert m.inspect_task("task-1", "web", event)["exit_code"] == 9
        p.write_bytes(data)


@pytest.mark.skipif(os.name != "nt", reason="仅 Windows 扩展路径")
def test_windows_long_audit(tmp_path, monkeypatch, caplog):
    from quantstudio.ptrade_deploy import managed_consumer as m

    base = tmp_path
    if len(str(base)) < 166:
        base /= "w" * (166 - len(str(base)))
    task = sample(base, monkeypatch, True)
    shown = m.inspect_task("task-1", "cli")
    event = shown["detail"]["event_id"]
    logical = (base / "audit/w2/ack/offline-1/task-1" / task["diagnostic_sha256"] / (event + ".json"))
    assert len(str(logical)) > 285
    path = Path("\\\\?\\" + str(logical))
    recorded = m.inspect_task("task-1", "cli", event)
    assert recorded["detail"]["ack_state"] == "recorded"
    data = path.read_bytes()
    body = json.loads(data)
    assert set(body) == set("schema_version event_id snapshot_id task_id artifact_id run_id producer_commit "
                            "diagnostic_sha256 credential_sha256 actor_id channel acknowledged_at "
                            "acknowledged code deployment".split())
    assert body["event_id"] == event and body["acknowledged"] is True
    assert body["deployment"] == "NOT_RUN" and body["code"] == m.BLOCKED
    before = path.stat()
    replay = m.inspect_task("task-1", "cli", event)
    assert replay == recorded and path.read_bytes() == data
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert list(path.parent.iterdir()) == [path]

    other = m.inspect_task("task-1", "cli")["detail"]["event_id"]
    with monkeypatch.context() as local:
        def deny(fd):
            raise PermissionError(str(path))
        local.setattr(os, "fsync", deny)
        failed = m.inspect_task("task-1", "cli", other)
    assert failed["detail"]["ack_state"] == "write_failed"
    assert not path.with_name(other + ".json").exists()
    for result in (shown, recorded, replay, failed):
        assert result["code"] == m.BLOCKED and result["exit_code"] == 3
        assert result["detail"]["deployment"] == "NOT_RUN"
    for text in (str(body), str(shown), str(recorded), str(failed), caplog.text):
        assert "\\\\?" not in text and base.drive not in text and base.as_posix() not in text
    assert not list((base / "delivery").iterdir())


def test_snapshot_and_request_bounds(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    t = sample(tmp_path, monkeypatch, True)
    for change in ({"inputs": "../escape"}, {"credential": "C:/tmp"}, {"managed_root": "ads:x"},
                   {"approved_version": "v1.0"}, {"keep_versions": True}, {"extra": True},
                   {"task_id": ".."}, {"diagnostic_sha256": "0"*64}, {"kind": "PASS_PACKAGE"}):
        register(tmp_path, [dict(t, **change)], monkeypatch)
        assert m.inspect_task("task-1", "cli")["code"] == m.INVALID
    register(tmp_path, [t, dict(t, task_id="second")], monkeypatch)
    assert m.inspect_task("task-1", "cli")["code"] == m.INVALID


def test_cross_commit_and_pre_publish(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    producer = Path(os.environ.get("QS_W2_TEST_PRODUCER", REPO))
    t = sample(tmp_path, monkeypatch, producer=producer)
    v = m.verify(t["task_id"])
    assert v.detail["producer_commit"] == oid(producer)
    if "QS_W2_TEST_PRODUCER" in os.environ:
        assert oid(producer) != oid(REPO)
    original = runner.gates_mod.run_gates
    def change_after_gates(*args):
        result = original(*args)
        assert result.passed
        (tmp_path / t["gen_ref"]).write_bytes(b"{}")
        return result
    monkeypatch.setattr(runner.gates_mod, "run_gates", change_after_gates)
    monkeypatch.setattr(runner.deliver_mod, "deliver", lambda *a: pytest.fail("变动后禁止交付"))
    result = runner.run_deploy(str(v.config), **m.deploy_options(v))
    assert result.params["exit_code"] == 9
    assert not list((tmp_path / "delivery").iterdir())


def test_unknown_fail_and_recomputed_diagnostic(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    t = sample(tmp_path, monkeypatch, True)
    for verdict in ("UNKNOWN", "FAIL", "PASS"):
        for name, key in (("alignment.json", "alignment_verdict"), ("equiv.json", "verdict")):
            path = tmp_path / t["inputs"] / name
            _put_json(path, dict(_get_json(path), **{key: verdict}))
            t["inputs_sha256"][name] = _raw_sha(path)
        cred = tmp_path / t["credential"]
        _put_json(cred, dict(_get_json(cred), alignment_verdict=verdict,
                             equiv_verdict=verdict, hashes=t["inputs_sha256"]))
        t.update(credential_sha256=_raw_sha(cred))
        t["diagnostic_sha256"] = m.diagnostic_digest(t)
        register(tmp_path, [t], monkeypatch)
        result = m.inspect_task("task-1", "web")
        assert result == {"code": "ARTIFACT_INTEGRITY_FAILED", "exit_code": 9,
                          "message": "产物完整性失败", "detail": {}}


def test_missing_receipt_and_corrupt_mount(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    t = sample(tmp_path, monkeypatch)
    v = m.verify(t["task_id"])
    receipt = tmp_path / "packages/demo/run01/complete.json"
    receipt.rename(tmp_path / "withheld.json")
    assert m.inspect_task(t["task_id"], "web")["code"] == m.INVALID
    assert not list((tmp_path / "audit").iterdir())
    monkeypatch.delenv("QS_W2_SNAPSHOT_SHA256")
    assert runner.run_deploy(str(v.config), policy=v.policy()).params["exit_code"] == 9
    assert not list((tmp_path / "delivery").iterdir())


def test_delivery_exception_requires_manual_check(tmp_path, monkeypatch):
    from quantstudio.ptrade_deploy import managed_consumer as m
    sample(tmp_path, monkeypatch)
    v = m.verify("task-1")
    def interrupted(*args):
        raise OSError("模拟发布中断")
    monkeypatch.setattr(runner.deliver_mod, "deliver", interrupted)
    result = runner.run_deploy(str(v.config), **m.deploy_options(v))
    assert result.status == "FAIL"
    assert result.params["deployment"] == "unconfirmed" and result.params["manual_check"] == "required"
