"""[SDD-SYNC: v1.6 SPEC-W2-CONSUME-001] 只读验真。挂载与批准摘要只由隔离启动器提供。"""
from __future__ import annotations

import datetime as dt
from contextvars import ContextVar
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from quantstudio.core.job_contract import cli_exit, gui_label
from quantstudio.core.path_policy import operator_policy
from . import handoff_manifest as hm
from .handoff_manifest import (
    ALLOWED_TRANSFORM_POLICIES, DEFAULT_CONTRACT_TABLE_PATH, _check_details,
    _decode_w5, _digest, _encoded, _inspect_w5, _instant, _read_w5, _record,
    _report, _require, _w5_name,
)
from .quickmode import build_quick_config

REPO = Path(__file__).resolve().parents[2]
BLOCKED = "HANDOFF_DEGRADED_BLOCKED"
INVALID = "ARTIFACT_INTEGRITY_FAILED"
_COMMON = set("""task_id artifact_id run_id kind approved_version expected_producer_commit
source_commit_sha inputs credential credential_sha256 managed_root contract_raw_sha256
contract_lf_sha256 inputs_sha256 source_identity source_sha256 approved_target profile keep_versions""".split())
_PASS = set("export_ref gen_ref gen_sha256 config_ref config_sha256 handoff_sha256 index_sha256 complete_sha256".split())
_KEYS = ("QS_W2_ROOT", "QS_W2_SNAPSHOT_SHA256", "QS_W2_ACTOR")
_events = {}
# 仅 Web 子进程设置，隔离不同调用的作业身份和取消状态。
job_check = ContextVar("w2_job_check", default=None)
_lock = threading.RLock()


def mounted():
    return any(key in os.environ for key in _KEYS)


def _name(value):
    _require(type(value) is str and re.fullmatch("[A-Za-z0-9-]{1,64}", value), "标识非法")
    return _w5_name(value)


def _ref(root, value):
    _require(type(value) is str and value and "\\" not in value, "引用非法")
    return root.joinpath(*(_w5_name(part) for part in value.split("/")))


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _registry():
    root = Path(os.environ[_KEYS[0]])
    _inspect_w5(root, directory=True)
    _require(root != REPO and REPO not in root.parents and root not in REPO.parents, "运行根重叠")
    _name(os.environ[_KEYS[2]])
    raw = _read_w5(root / "snapshot.json")[1]
    _require(_digest(raw) == os.environ[_KEYS[1]], "批准摘要不符")
    doc = _decode_w5(raw)
    _require(set(doc) == {"schema_version", "snapshot_id", "issued_at", "expires_at", "tasks"}
             and doc["schema_version"] == "w2/1" and type(doc["tasks"]) is list and doc["tasks"]
             and _instant(doc["issued_at"]) <= _now() < _instant(doc["expires_at"]), "登记失效")
    _name(doc["snapshot_id"])
    tasks, seen = {}, set()
    for task in doc["tasks"]:
        key = _name(task["task_id"])
        kind = task["kind"]
        _require(kind in ("PASS_PACKAGE", "DEGRADED_DIAGNOSTIC") and
                 set(task) == _COMMON | (_PASS if kind == "PASS_PACKAGE" else {"diagnostic_sha256"}),
                 "登记字段不符")
        for field in ("artifact_id", "run_id", "approved_target"):
            _w5_name(task[field])
        for field in ("inputs", "credential", "managed_root"):
            _ref(root, task[field])
        for field in ("export_ref", "gen_ref", "config_ref") if kind == "PASS_PACKAGE" else ():
            _ref(root, task[field])
        identity = task["source_identity"]
        _require(re.fullmatch("[0-9a-f]{40}", task["expected_producer_commit"])
                 and re.fullmatch("[0-9a-f]{40}", task["source_commit_sha"])
                 and type(task["inputs_sha256"]) is dict and len(task["inputs_sha256"]) == 7
                 and task["inputs_sha256"][task["artifact_id"] + "_ptrade.py"] == task["source_sha256"],
                 "登记来源缺失")
        _require(type(identity) is list and len(identity) == 2 and all(type(i) is int for i in identity)
                 and type(task["inputs_sha256"]) is dict and task["approved_version"] == "v1.5"
                 and task["profile"] in ("daily_eod_1450", "daily_open_0931", "minute_keep")
                 and (task["keep_versions"] is None or type(task["keep_versions"]) is int
                      and task["keep_versions"] in (5, 10)), "参数非法")
        for value in [v for k, v in task.items() if k.endswith("_sha256") and k != "inputs_sha256"] + list(task["inputs_sha256"].values()):
            _require(re.fullmatch("[0-9a-f]{64}", value), "摘要格式错误")
        for item in (key.casefold(), tuple(identity), task["source_sha256"]):
            _require(item not in seen, "任务或来源重复")
            seen.add(item)
        tasks[key] = task
    return root, doc["snapshot_id"], tasks


def _commit(oid):
    _require(re.fullmatch("[0-9a-f]{40}", oid), "非完整提交")
    _require(not any(k in os.environ for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR",
             "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")), "对象库覆盖")
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_OPTIONAL_LOCKS="0", GIT_ALLOW_PROTOCOL="")
    def read(*args):
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(REPO), *args],
                                       env=env, timeout=5, stderr=subprocess.DEVNULL)
    _require(not read("replace", "-l", oid).strip() and read("cat-file", "-t", oid).strip() == b"commit",
             "不是原始提交")
    raw = read("cat-file", "commit", oid)
    _require(hashlib.sha1(b"commit %d\0" % len(raw) + raw).hexdigest() == oid, "提交内容不符")


@dataclass(frozen=True)
class Verified:
    root: Path
    snapshot: str
    task: dict
    config: Path | None
    source: Path | None
    identities: dict
    detail: dict

    def policy(self):
        return operator_policy(source_roots=(self.root / "export",), output_roots=(self.root / "delivery",))

    def delivery_lock(self):
        from quantstudio.core.lock_scope import LockLevel, LockScope
        locks = self.root / "locks"
        locks.mkdir(exist_ok=True)
        _inspect_w5(locks, directory=True)
        return LockScope(locks).hold(LockLevel.L2, self.task["approved_target"].casefold(), timeout=0.5)

    def recheck(self):
        _require(self == verify(self.task["task_id"]), "验真后变动")


def diagnostic_digest(task):
    data = {k: task[k] for k in ("artifact_id", "run_id", "credential_sha256", "inputs_sha256")}
    return _digest(_encoded(dict(data, producer_commit=task["expected_producer_commit"])))


def verify(task_id):
    base, snapshot, tasks = _registry()
    t = tasks[_name(task_id)]
    producer = t["expected_producer_commit"]
    _commit(producer)
    _commit(t["source_commit_sha"])
    inp, cred, root = (_ref(base, t[k]) for k in ("inputs", "credential", "managed_root"))
    _require(inp.parent == base / "inputs" and cred.parent == base / "credentials"
             and root == base / "packages", "根映射错误")
    ids = {inp: _inspect_w5(inp, directory=True)}
    credential_sha256 = t["credential_sha256"]
    # 双报告与运行卡按批二冻结规则独立核对，不从包中提取输入引用。
    ids[cred], raw = _read_w5(cred)
    _require(_digest(raw) == credential_sha256, "运行凭据摘要不符")
    c = _decode_w5(raw)
    aid, rid = _w5_name(c["artifact_id"]), _w5_name(c["run_id"])
    _require(c["target"] == "dual" and c["approved_rule"] == "exact/1", "缺批准依据或非 dual")
    _require("db_fallback_reason" not in c and c["db_path_requested"] == c["db_path_used"],
             "受管路径禁止库回落")
    db = Path(c["db_path_used"])
    _require(db.parent == base / "db" and str(db) == c["db_path_used"] and root not in db.parents, "库位置不规范")
    ids[db] = _inspect_w5(db)
    with db.open("rb") as opened:
        st = os.fstat(opened.fileno())
        _require((st.st_dev, st.st_ino) == ids[db] and list(ids[db]) == c["db_identity"]
                 and all(type(i) is int for i in c["db_identity"]), "打开库身份不符")
    ids[DEFAULT_CONTRACT_TABLE_PATH], table = _read_w5(DEFAULT_CONTRACT_TABLE_PATH)
    _require(c["contract_sha256"] == _digest(table), "契约表原字节漂移")
    bt = aid + "_ptrade.py"
    names = ["original.py", bt, "source_import_report.json", "alignment.json", "equiv.json",
             "run_card.json", "evidence.json"]
    files = {}
    for name in names:
        path = inp / name
        _require(path not in ids, "文件自指")
        ids[path], files[name] = _read_w5(path)
        _require(files[name] and _digest(files[name]) == c["hashes"][name], "输入与凭据不符")
    _require(len(set(ids.values())) == len(ids) and set(c["hashes"]) == set(names), "文件串件")
    card, sir, proof = (_decode_w5(files[n]) for n in ("run_card.json", "source_import_report.json",
                                                       "evidence.json"))
    a, b = _report(files["alignment.json"], 0), _report(files["equiv.json"], 1)
    for key in ("artifact_id", "run_id", "source_strategy_sha256", "ptrade_backtest_sha256"):
        _require(a[key] == b[key] == proof[key] == c[key], "不同批次或源码")
    _require(a["evidence_sha256"] == b["evidence_sha256"] == c["hashes"]["evidence.json"]
             and c["source_strategy_sha256"] == c["hashes"]["original.py"]
             and c["ptrade_backtest_sha256"] == c["hashes"][bt], "独立指纹不符")
    _require(a["alignment_verdict"] == b["verdict"] == c["alignment_verdict"] == c["equiv_verdict"]
             and a["alignment_verdict"] in ("PASS", "DEGRADED"), "判定冲突或阻断")
    _require(card["strategy_id"] == sir["strategy_id"] == aid and card["run_id"] == rid
             and card["qmt_target"] is None and card["status"] in ("PASS", "PARTIAL")
             and card["validation"]["source_import"] == card["validation"]["api_portability"] == "PASS"
             and card["profile"]["ptrade_profile_id"] == c["transform_policy"] in ALLOWED_TRANSFORM_POLICIES
             and sir["status"] == "PASS" and sir["source_path"] == "original.py"
             and sir["design_metadata_resolution"]["source_sha256"] == c["source_strategy_sha256"]
             and all(card["data_window"][k] == proof["basis"][k] for k in ("start", "end")),
             "非受管导入或导入记录不符")
    for name in (bt, "source_import_report.json"):
        rows = [row for row in card["artifacts"] if row["name"] == name]
        _require(len(rows) == 1 and rows[0]["path"] == str(inp / name)
                 and rows[0]["sha256"] == c["hashes"][name], "运行卡产物未绑定")
    issued = _instant(c["issued_at"])
    for obj in (a, b):
        _require(_instant(card["created_at"]) == _instant(sir["created_at"])
                 <= _instant(obj["completed_at"]) <= issued <= _now(),
                 "运行时序错误")
    _check_details(proof, a, b)
    _require((aid, rid, c["source_commit_sha"]) == (t["artifact_id"], t["run_id"], t["source_commit_sha"])
             and c["hashes"] == t["inputs_sha256"] and c["contract_sha256"] == t["contract_raw_sha256"]
             and hm.compute_contract_table_sha256() == t["contract_lf_sha256"]
             and c["ptrade_backtest_sha256"] == t["source_sha256"]
             and db.parent == base / "db", "独立锚点不符")
    before = {inp / n: data for n, data in files.items()}
    before.update({cred: raw, DEFAULT_CONTRACT_TABLE_PATH: table})
    config = source = None
    if t["kind"] == "DEGRADED_DIAGNOSTIC":
        _require(c["alignment_verdict"] == "DEGRADED" and diagnostic_digest(t) == t["diagnostic_sha256"]
                 and list(ids[inp / bt]) == t["source_identity"], "无效诊断")
        detail = dict(status="VALID_DEGRADED", scope="限本次双报告诊断，禁止部署",
                      differences=sum(row["local"] != row["ptrade"] for row in b["daily"] + b["metrics"]),
                      days=len(b["daily"]), deployment="NOT_RUN")
    else:
        _require(c["alignment_verdict"] == "PASS", "非通过件")
        delivery = base / "delivery"
        ids[delivery] = _inspect_w5(delivery, directory=True)
        destination = delivery / t["approved_target"]
        if os.path.lexists(destination):
            ids[destination] = _inspect_w5(destination, directory=True)
        source = _ref(base, t["export_ref"])
        config = _ref(base, t["config_ref"])
        gen = _ref(base, t["gen_ref"])
        _require(source == base / "export" / aid / bt and gen == Path(str(source) + ".gen.json")
                 and config.parent == base / "configs" and t["approved_target"] == aid, "原件路径不符")
        for path, field in ((source, "source_sha256"), (config, "config_sha256"), (gen, "gen_sha256")):
            ids[path], before[path] = _read_w5(path)
            _require(_digest(before[path]) == t[field], "导出或配置漂移")
        from .preflight import check_import_freshness
        meta = _decode_w5(before[gen])
        _require(list(ids[source]) == t["source_identity"] and before[source] == files[bt]
                 and meta["strategy_id"] == aid and meta["product"] == bt
                 and not check_import_freshness(source, before[source].decode()), "第一跳未通过")
        expected = build_quick_config(aid, str(source), profile=t["profile"], dir_name=aid,
                                      output_root=str(base / "delivery"), keep_versions=t["keep_versions"])
        _require(before[config] == expected.encode(), "配置覆盖")
        detail = _package(root, cred, inp, files, c, t, a, issued, ids, before)
    _require(len(set(ids.values())) == len(ids), "身份重复")
    for path, data in before.items():
        _require(_read_w5(path) == (ids[path], data), "原件变化")
    for directory in (inp, *(() if config is None else (delivery,))):
        _require(_inspect_w5(directory, directory=True) == ids[directory], "目录变化")
    _require(_inspect_w5(db) == ids[db] and _registry() == (base, snapshot, tasks), "登记变化")
    return Verified(base, snapshot, t, config, source, ids, detail)


def _package(root, cred, inp, files, c, t, report, issued, ids, before):
    folder = root / c["artifact_id"] / c["run_id"]
    ids[folder] = _inspect_w5(folder, directory=True)
    producer = t["expected_producer_commit"]
    for name in ("handoff", "index", "complete"):
        p = folder / (name + ".json")
        ids[p], before[p] = _read_w5(p)
        _require(_digest(before[p]) == t[name + "_sha256"], "交接外锚不符")
    path = folder / "handoff.json"
    created = _decode_w5(before[path])["created_at"]
    completed = _decode_w5(before[folder / "complete.json"])["completed_at"]
    _require(issued <= _instant(created) <= _instant(completed) <= _now(), "时序错误")
    fields = dict(c, **hm._W5_PATHS, spec_ref="spec §5.1 v1.5", alignment_basis=report["alignment_basis"],
                  equiv_report_sha256=c["hashes"]["equiv.json"], contract_table_sha256=t["contract_lf_sha256"],
                  producer_commit=producer, created_at=created)
    manifest = {k: fields[k] for k in hm.REQUIRED_FIELDS}
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    packaged = {k: files[k] for k in ("original.py", "source_import_report.json", "alignment.json", "equiv.json")}
    packaged["backtest.py"] = files[c["artifact_id"] + "_ptrade.py"]
    packaged["handoff.json"] = text.replace("\n", os.linesep).encode()
    external = {k: {"path": str(p), **_record(before[p])} for k, p in
                (("credential", cred), ("run_card.json", inp / "run_card.json"), ("evidence.json", inp / "evidence.json"))}
    common = dict(artifact_id=c["artifact_id"], run_id=c["run_id"], version="v1.5")
    packaged["index.json"] = _encoded(dict(**common, producer_commit=producer, **external,
        contract_raw_sha256=t["contract_raw_sha256"], contract_lf_sha256=t["contract_lf_sha256"],
        files={k: _record(v) for k, v in packaged.items()}))
    packaged["complete.json"] = _encoded(dict(**common, status="VALID_PASS",
        index_sha256=_digest(packaged["index.json"]), completed_at=completed))
    _require(set(p.name for p in folder.iterdir()) == set(packaged), "包成员不符")
    for name, data in packaged.items():
        p = folder / name
        identity, actual = _read_w5(p)
        _require(actual == data and ids.get(p, identity) == identity, "包字节不符")
        ids[p], before[p] = identity, data
    result = hm.validate_handoff_manifest(path, expected_source_path=folder / "backtest.py",
        policy=operator_policy(source_roots=(root,)), strict_gate=True, allow_no_git_repo=False,
        repo_root=REPO, expected_spec_version="v1.5")
    _require(result.passed and result.status == "VALID_PASS"
             and result.details["source_strategy_verify"] == "RAW_FILE_MATCH", "严格交接失败")
    return dict(status=result.status, conversion=_decode_w5(files["run_card.json"])["status"],
                producer_commit=producer, source_strategy_verify="RAW_FILE_MATCH")


def guard_history(source, policy):
    """无挂载时不探测外部目录。挂载后只允许历史根内未登记的其他内容。"""
    if not mounted():
        return None
    base, _, tasks = _registry()
    path = Path(source).absolute()
    _require(base not in path.parents and not policy.allow_arbitrary and not policy.allow_symlinks,
             "受管路径需要任务号")
    policy.ensure_source(path, suffix=".py")
    identity, data = _read_w5(path)
    _require(all(t["source_identity"] != list(identity) and t["source_sha256"] != _digest(data)
                 for t in tasks.values()), "登记来源需要任务号")
    return data


def _audit_io_path(path):
    """仅在本地 I/O 边界扩展已验真的绝对路径，不解析链接。"""
    if os.name != "nt":
        return path
    _require(path.is_absolute() and ".." not in path.parts, "审计路径非法")
    name = os.path.normpath(path)
    if name.startswith("\\\\"):
        _require(not name.startswith(("\\\\?\\", "\\\\.\\")), "审计路径非法")
        return Path("\\\\?\\UNC\\" + name[2:])
    _require(re.fullmatch("[A-Za-z]:", path.drive), "审计盘符非法")
    return Path("\\\\?\\" + name)


def _audit(v, event, channel):
    t = v.task
    root = _audit_io_path(v.root / "audit")
    _inspect_w5(root, directory=True)
    for segment in ("w2", "ack", v.snapshot, t["task_id"], t["diagnostic_sha256"]):
        root = root / segment
        root.mkdir(exist_ok=True)
        _inspect_w5(root, directory=True)
    path = root / (event + ".json")
    body = dict(schema_version="w2-ack/1", event_id=event, snapshot_id=v.snapshot,
                task_id=t["task_id"], artifact_id=t["artifact_id"], run_id=t["run_id"],
                producer_commit=t["expected_producer_commit"], diagnostic_sha256=t["diagnostic_sha256"],
                credential_sha256=t["credential_sha256"], actor_id=_name(os.environ[_KEYS[2]]),
                channel=channel, acknowledged=True, code=BLOCKED, deployment="NOT_RUN")
    if not path.exists():
        tmp = root / (event + "." + secrets.token_hex(12) + ".tmp")
        data = _encoded(dict(body, acknowledged_at=_now().isoformat()))
        with tmp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _require(_read_w5(tmp)[1] == data, "写入不完整")
        if os.name == "nt":
            import win32file
            win32file.MoveFileEx(str(tmp), str(path), 8)
        else:
            os.link(tmp, path)
            tmp.unlink()
        _require(_read_w5(path)[1] == data, "复读不符")
    existing = _decode_w5(_read_w5(path)[1])
    _require(_instant(existing.pop("acknowledged_at")) <= _now() and existing == body, "事件不符")


def failure(code=INVALID, **detail):
    return dict(code=code, exit_code=cli_exit(code), message=gui_label(code), detail=detail)


def inspect_task(task_id, channel, event=None):
    """每次展示分配独立事件，确认时重新验真。失败不暴露本地路径。"""
    try:
        _require(channel in ("cli", "pyqt", "web"), "通道非法")
        v = verify(task_id)
        if v.config is not None:
            _require(event is None, "通过件不可知悉")
            return v
        binding = (v, channel, os.environ[_KEYS[2]], os.environ[_KEYS[1]])
        with _lock:
            if event is None:
                event = secrets.token_hex(16)
                if len(_events) >= 2048:
                    _events.pop(next(iter(_events)))
                _events[event] = binding
                state = "absent"
            else:
                _require(_events.get(_name(event)) == binding, "展示已失效")
                try:
                    _audit(v, event, channel)
                    state = "recorded"
                except Exception:
                    state = "write_failed"
        return failure(BLOCKED, **v.detail, event_id=event, ack_state=state)
    except Exception:
        return failure()


def deploy_options(v):
    return dict(policy=v.policy(), managed_task=v.task["task_id"], require_handoff_manifest=True)
