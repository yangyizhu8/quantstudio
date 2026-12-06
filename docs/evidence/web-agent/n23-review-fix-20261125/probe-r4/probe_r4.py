# -*- coding: utf-8 -*-
"""节点 23 R4 只读探测：量 P3 / J3 / P4 三件方案里「修前 / 内核现状」的实际读数。

仓库零写入：脚本放在仓库外运行，全部写入落在系统临时目录，用后删除。
隔离与审计照 tests/conftest.py 的做法：数据根与锁目录在导入 quantstudio 之前强制绑定到临时目录；
对 duckdb.connect / builtins.open / os.open / sqlite3.connect 四个通道审计「仓库 data 目录零接触」。

用法：python probe_r4.py <仓库根> <输出 JSON>
退出码：0=探测完成且零接触；97=数据根未隔离（中止）；1=探测完成但触碰了仓库 data 目录。
"""
from __future__ import annotations

import atexit
import builtins
import dataclasses
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(REPO))
os.chdir(REPO)

TMP = Path(tempfile.mkdtemp(prefix="qs_n23_probe_"))
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
EXPECT_ROOT = TMP / "data_root"
os.environ["QUANTSTUDIO_DATA_ROOT"] = str(EXPECT_ROOT)            # 强制赋值，不用 setdefault
os.environ["QS_WRITE_LOCK_DIR"] = str(TMP / "locks")
os.environ["QS_WRITE_LOCK_AUDIT_LOG"] = str(TMP / "locks" / "reclaim.log")
os.environ["QS_WEB_EXPECT_ROOT"] = str(EXPECT_ROOT.resolve())
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

PROD_DATA_DIR = (REPO / "data").resolve()
TOUCHES: list = []


def _is_prod(raw) -> bool:
    if isinstance(raw, int):
        return False
    try:
        p = Path(str(raw)).resolve()
    except Exception:
        return False
    return p == PROD_DATA_DIR or PROD_DATA_DIR in p.parents


import duckdb  # noqa: E402

_ORIG_DUCK = duckdb.connect
_ORIG_OPEN = builtins.open
_ORIG_OS_OPEN = os.open
_ORIG_SQLITE = sqlite3.connect


def _first_arg(args, kwargs, names):
    if args:
        return args[0]
    for n in names:
        if n in kwargs:
            return kwargs[n]
    return None


def _audited(channel, fn, kw_names):
    def wrapper(*args, **kwargs):
        raw = _first_arg(args, kwargs, kw_names)
        if raw is not None and _is_prod(raw):
            TOUCHES.append((channel, str(raw)))
        return fn(*args, **kwargs)
    return wrapper


duckdb.connect = _audited("duckdb.connect", _ORIG_DUCK, ["database"])
builtins.open = _audited("open", _ORIG_OPEN, ["file"])
os.open = _audited("os.open", _ORIG_OS_OPEN, ["path"])
sqlite3.connect = _audited("sqlite3.connect", _ORIG_SQLITE, ["database"])

from quantstudio import _paths  # noqa: E402

_BOUND = Path(str(_paths.DATA_ROOT)).resolve()
if _BOUND != EXPECT_ROOT.resolve():
    print(json.dumps({"ABORT": "DATA_ROOT 未隔离，硬停止", "actual": str(_BOUND), "expected": str(EXPECT_ROOT)}))
    sys.exit(97)
EXPECT_ROOT.mkdir(parents=True, exist_ok=True)                   # 隔离断言要求隔离根存在

from pytest import MonkeyPatch  # noqa: E402

R = {"env": {"repo": str(REPO), "tmp": str(TMP), "data_root": str(_BOUND), "lock_dir": os.environ["QS_WRITE_LOCK_DIR"],
             "prod_data_dir": str(PROD_DATA_DIR)}, "probes": {}}
SEQUENCE: list = []


def probe(key):
    """只登记，不执行；全部探测在文末按定义顺序执行。单例失败记为一条读数，不中断其余探测。"""
    def deco(fn):
        fn._probe_key = key
        SEQUENCE.append(fn)
        return fn
    return deco


def wait_until(pred, timeout=8.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return bool(pred())


def sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rows_of(path: Path) -> int:
    con = sqlite3.connect(str(path))
    try:
        return con.execute("SELECT count(*) FROM qfq_price_adj").fetchone()[0]
    finally:
        con.close()


def backup_dirs(root: Path):
    root = Path(root)
    return sorted(p.name for p in root.iterdir() if p.is_dir() and p.name.startswith("backup_import_")) if root.is_dir() else []


def tree(root: Path):
    root = Path(root)
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) if root.is_dir() else None


# ══════════════════════════════ P4：校验内核现状 ══════════════════════════════
from tests.fixtures.delivery import Env, delete_package_part, rewrite_manifest  # noqa: E402
from quantstudio.delivery import manifest as M  # noqa: E402


def vsnap(r):
    return {"ok": r.ok, "exit_code": r.exit_code, "failure_kind": r.failure_kind, "message": r.message,
            "reasons": r.reasons, "warnings": r.warnings, "manifest_schema_version": r.manifest_schema_version,
            "package_dir_set": r.package_dir is not None, "files_checked": r.files_checked,
            "route": r.route, "tables_len": len(r.tables), "state_counts": r.state_counts,
            "attention_len": len(r.attention), "elapsed_sec": r.elapsed_sec}


P4_ENV = {}


@probe("P4.setup")
def _p4_setup():
    mp = MonkeyPatch()
    P4_ENV["mp"] = mp
    P4_ENV["env"] = Env(TMP / "p4", mp)
    return {"ok": True}


@probe("P4.ok_path")
def _p4_ok():
    env = P4_ENV["env"]
    bundle = env.make_package("pkg_ok")
    P4_ENV["bundle_ok"] = bundle
    return vsnap(env.verify(bundle.parent, data_root=env.make_client("update", name="update")))


@probe("P4.version_too_new")
def _p4_new():
    env = P4_ENV["env"]
    bundle = env.make_package("pkg_v2")
    rewrite_manifest(bundle, lambda d: d.__setitem__("manifest_schema_version", 2))
    read = M.read_manifest(bundle / "manifest.json")
    r = env.verify(bundle.parent, data_root=env.make_client("update", name="update2"))
    out = vsnap(r)
    out["read_manifest"] = {"ok": read.ok, "failure_kind": read.failure_kind, "doc_is_none": read.doc is None,
                            "reasons": read.reasons}
    return out


@probe("P4.version_too_old")
def _p4_old():
    env = P4_ENV["env"]
    bundle = env.make_package("pkg_v0")
    rewrite_manifest(bundle, lambda d: d.__setitem__("manifest_schema_version", 0))
    return vsnap(env.verify(bundle.parent, data_root=env.make_client("update", name="update3")))


@probe("P4.manifest_invalid_json")
def _p4_badjson():
    env = P4_ENV["env"]
    bundle = env.make_package("pkg_badjson")
    (bundle / "manifest.json").write_text("{not json", encoding="utf-8")
    return vsnap(env.verify(bundle.parent, data_root=env.make_client("update", name="update4")))


@probe("P4.locate_failed")
def _p4_locate():
    env = P4_ENV["env"]
    return vsnap(env.verify(TMP / "p4" / "no_such_dir", data_root=env.make_client("update", name="update5")))


@probe("P4.first_file_missing")
def _p4_missing_first():
    env = P4_ENV["env"]
    bundle = env.make_package("pkg_m1")
    delete_package_part(bundle, "qfq_aux.db")
    return vsnap(env.verify(bundle.parent, data_root=env.make_client("update", name="update6")))


@probe("P4.second_file_missing")
def _p4_missing_second():
    env = P4_ENV["env"]
    bundle = env.make_package("pkg_m2")
    delete_package_part(bundle, "qfq_aux_mcp_gen1.db")
    return vsnap(env.verify(bundle.parent, data_root=env.make_client("update", name="update7")))


@probe("P4.cancel")
def _p4_cancel():
    env = P4_ENV["env"]
    return vsnap(env.verify(P4_ENV["bundle_ok"].parent, data_root=env.make_client("update", name="update8"), cancel=lambda: True))


# ══════════════════════════════ J3：导入内核各运行形态 ══════════════════════════════
from quantstudio.delivery import import_kernel as I  # noqa: E402
from tests.fixtures.delivery.main_db import build_aux_db, make_client_data_root  # noqa: E402

J3 = {}


def isnap(r):
    return {"ok": r.ok, "mode": r.mode, "exit_code": r.exit_code, "failure_kind": r.failure_kind,
            "reasons": r.reasons, "rollback_ok": r.rollback_ok,
            "backup_dir": (r.backup or {}).get("dir"), "backup_method": (r.backup or {}).get("method"),
            "files": r.files, "forensic": r.forensic, "journal_finalized": r.journal_finalized,
            "warnings": r.warnings}


def data_root_state(root: Path):
    root = Path(root)
    journal = root / "import_journal.json"
    return {"exists": root.exists(), "entries": tree(root),
            "journal_present": journal.is_file(),
            "journal_phase": json.loads(journal.read_text(encoding="utf-8")).get("phase") if journal.is_file() else None,
            "backup_dirs": backup_dirs(root),
            "aux_rows": rows_of(root / "qfq_aux.db") if (root / "qfq_aux.db").is_file() else None,
            "main_sha256": sha_file(root / "quantstudio.db")[:16] if (root / "quantstudio.db").is_file() else None}


def fail_on_replace(mp2, *, when, nth):
    """故障注入：when='overwrite' ⇒ 第 nth 次「.incoming → 目标」替换抛异常；when='backup' ⇒ 第 nth 次移入备份目录抛异常。"""
    orig = I._replace
    state = {"overwrite": 0, "backup": 0}

    def fake(src, dst):
        s, d = Path(src), Path(dst)
        if s.name.endswith(".incoming"):
            state["overwrite"] += 1
            if when == "overwrite" and state["overwrite"] == nth:
                raise OSError(f"probe: 第 {nth} 次替换失败")
        elif d.parent.name.startswith("backup_import_"):
            state["backup"] += 1
            if when == "backup" and state["backup"] == nth:
                raise OSError(f"probe: 第 {nth} 次备份移动失败")
        return orig(s, d)

    mp2.setattr(I, "_replace", fake)
    return state


@probe("J3.setup")
def _j3_setup():
    mp = MonkeyPatch()
    J3["mp"] = mp
    J3["env"] = Env(TMP / "j3", mp)
    mp.setattr(I, "_acquire_lock", lambda **kw: {"task_id": "probe"})
    mp.setattr(I, "_release_lock", lambda: None)
    J3["bundle"] = J3["env"].make_package()
    return {"ok": True}


@probe("J3.dry_run_side_effects")
def _j3_dry():
    env, bundle = J3["env"], J3["bundle"]
    mp2 = MonkeyPatch()
    calls = {"heals_stale_lock": 0, "probe_dir_writable": 0}
    orig_heal, orig_probe = I.P.heals_stale_lock, I.W.probe_dir_writable

    def heal(*a, **k):
        calls["heals_stale_lock"] += 1
        return orig_heal(*a, **k)

    def probe_fn(*a, **k):
        calls["probe_dir_writable"] += 1
        return orig_probe(*a, **k)

    mp2.setattr(I.P, "heals_stale_lock", heal)
    mp2.setattr(I.W, "probe_dir_writable", probe_fn)
    root = TMP / "j3" / "dry_client"
    before = root.exists()
    try:
        r = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=root, dry_run=True)
    finally:
        mp2.undo()
    out = isnap(r)
    out.update({"root_existed_before": before, "calls": calls, "after": data_root_state(root),
                "package_entries_after": tree(bundle)})
    return out


@probe("J3.install_with_existing_aux_then_rollback")
def _j3_install():
    env, bundle = J3["env"], J3["bundle"]
    root = make_client_data_root(TMP / "j3" / "install_client", mode="install")
    build_aux_db(root / "qfq_aux.db", rows=7)                    # 数据根下预先存在的辅助库（7 行，包内是 3 行）
    before = data_root_state(root)
    mp2 = MonkeyPatch()
    state = fail_on_replace(mp2, when="overwrite", nth=3)
    try:
        r = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=root)
    finally:
        mp2.undo()
    out = isnap(r)
    out.update({"before": before, "after": data_root_state(root), "replace_calls": dict(state)})
    return out


@probe("J3.install_with_existing_aux_success")
def _j3_install_ok():
    env, bundle = J3["env"], J3["bundle"]
    root = make_client_data_root(TMP / "j3" / "install_client2", mode="install")
    build_aux_db(root / "qfq_aux.db", rows=7)
    before = data_root_state(root)
    r = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=root)
    out = isnap(r)
    out.update({"before": before, "after": data_root_state(root)})
    return out


@probe("J3.update_success")
def _j3_update_ok():
    env, bundle = J3["env"], J3["bundle"]
    client = env.make_client("update", name="client_u1")
    before = data_root_state(client)
    r = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=client)
    out = isnap(r)
    backup = (r.backup or {}).get("dir")
    out.update({"before": before, "after": data_root_state(client), "backup_entries": tree(backup) if backup else None})
    return out


@probe("J3.update_overwrite_fail_rollback")
def _j3_update_fail():
    env, bundle = J3["env"], J3["bundle"]
    client = env.make_client("update", name="client_u2")
    before = data_root_state(client)
    mp2 = MonkeyPatch()
    state = fail_on_replace(mp2, when="overwrite", nth=2)
    try:
        r = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=client)
    finally:
        mp2.undo()
    out = isnap(r)
    after = data_root_state(client)
    out.update({"before": before, "after": after, "replace_calls": dict(state),
                "main_restored": before["main_sha256"] == after["main_sha256"],
                "aux_restored": before["aux_rows"] == after["aux_rows"]})
    return out


@probe("J3.backup_stage_failure")
def _j3_backup_fail():
    env, bundle = J3["env"], J3["bundle"]
    client = env.make_client("update", name="client_u3")
    before = data_root_state(client)
    mp2 = MonkeyPatch()
    state = fail_on_replace(mp2, when="backup", nth=1)
    raised = None
    try:
        I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=client)
    except BaseException as exc:  # noqa: BLE001
        raised = f"{type(exc).__name__}: {exc}"
    finally:
        mp2.undo()
    after_fail = data_root_state(client)
    again = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=client)
    rec = I.recover_journal(action="rollback", data_root=client, config_dir=env.config_root)
    return {"before": before, "raised": raised, "after_failure": after_fail, "replace_calls": dict(state),
            "next_import": {"ok": again.ok, "exit_code": again.exit_code, "failure_kind": again.failure_kind,
                            "reasons": again.reasons},
            "recover_rollback": {"ok": rec.ok, "exit_code": rec.exit_code, "reasons": rec.reasons,
                                 "restored_files": rec.restored_files},
            "after_recover": data_root_state(client)}


@probe("J3.recover_no_journal")
def _j3_recover_none():
    env = J3["env"]
    root = make_client_data_root(TMP / "j3" / "client_r0", mode="install")
    rec = I.recover_journal(action="rollback", data_root=root, config_dir=env.config_root)
    return {"ok": rec.ok, "exit_code": rec.exit_code, "journal_found": rec.journal_found, "reasons": rec.reasons}


@probe("J3.repair_mode")
def _j3_repair():
    env, bundle = J3["env"], J3["bundle"]
    client = env.make_client("repair", name="client_rp")
    r = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=client)
    client2 = env.make_client("repair", name="client_rp2")
    r2 = I.import_bundle(import_dir=bundle, config_dir=env.config_root, data_root=client2, allow_repair=False)
    return {"repair": isnap(r), "after": data_root_state(client),
            "no_repair": isnap(r2), "after_no_repair": data_root_state(client2)}


RUNNER = REPO / "tests" / "fixtures" / "delivery" / "crash_runner.py"


def crash_import(client, config_root, bundle, replace_n=1):
    """照 tests/test_delivery_journal.py::_crash：真子进程替换 N 项后 os._exit；锁目录强制落在夹具目录。"""
    import subprocess
    lock_dir = Path(client) / "_lock_dir"
    lock_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({"QUANTSTUDIO_DATA_ROOT": str(client), "QS_WRITE_LOCK_DIR": str(lock_dir),
                "QS_DELIVERY_TEST_HOOKS": "1", "QS_DELIVERY_TEST_KILL_AFTER_REPLACES": str(replace_n),
                "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1"})
    return subprocess.run([sys.executable, str(RUNNER), str(client), str(config_root), str(bundle.parent)],
                         capture_output=True, env=env, timeout=300)


@probe("J3.crash_then_recover_continue")
def _j3_crash_continue():
    env, bundle = J3["env"], J3["bundle"]
    client = env.make_client("update", name="client_c1")
    proc = crash_import(client, env.config_root, bundle)
    after_crash = data_root_state(client)                       # 先取崩溃态，再做恢复
    r = I.recover_journal(action="continue", data_root=client, config_dir=env.config_root)
    return {"returncode": proc.returncode, "stdout_tail": proc.stdout.decode("utf-8", "replace")[-200:],
            "after_crash": after_crash,
            "recover_continue": {"ok": r.ok, "exit_code": r.exit_code, "reasons": r.reasons},
            "after_recover": data_root_state(client)}


@probe("J3.crash_then_recover_continue_overwrite_fail")
def _j3_crash_continue_fail():
    env, bundle = J3["env"], J3["bundle"]
    client = env.make_client("update", name="client_c2")
    proc = crash_import(client, env.config_root, bundle)
    after_crash = data_root_state(client)
    mp2 = MonkeyPatch()
    state = fail_on_replace(mp2, when="overwrite", nth=1)
    raised = None
    try:
        I.recover_journal(action="continue", data_root=client, config_dir=env.config_root)
    except BaseException as exc:  # noqa: BLE001
        raised = f"{type(exc).__name__}: {exc}"
    finally:
        mp2.undo()
    after_fail = data_root_state(client)
    rb = I.recover_journal(action="rollback", data_root=client, config_dir=env.config_root)
    return {"returncode": proc.returncode, "after_crash": after_crash, "raised": raised,
            "replace_calls": dict(state), "after_failed_continue": after_fail,
            "then_rollback": {"ok": rb.ok, "exit_code": rb.exit_code, "restored_files": rb.restored_files,
                             "reasons": rb.reasons},
            "after_rollback": data_root_state(client)}


# ══════════════════════════════ P3：Web 部署壳层现状 ══════════════════════════════
from quantstudio.web.services import ptrade_deploy_svc as svc  # noqa: E402
from quantstudio.web.services.ptrade_deploy_svc import PTradeDeployManager, PTradeDeployError  # noqa: E402
from quantstudio.web.jobs import ptrade_deploy_child as child  # noqa: E402
from quantstudio.ptrade_deploy import deliver as D  # noqa: E402
from quantstudio.ptrade_deploy import runner as RN  # noqa: E402
from quantstudio.ptrade_deploy.preflight import check_import_freshness  # noqa: E402
import yaml  # noqa: E402

P3 = {}
PROD = TMP / "p3" / "ptrade_export"
DEMO = TMP / "p3" / "Demo_account_Real_account"
JOBS = TMP / "p3" / "jobs"
PROFILE = "daily_eod_1450"


class FakeProc:
    def __init__(self, terminate_works=True):
        self.pid = 999999
        self.returncode = None
        self._ev = threading.Event()
        self.terminate_works = terminate_works
        self.killed = False

    def poll(self):
        return self.returncode if self._ev.is_set() else None

    def wait(self, timeout=None):
        self._ev.wait(timeout)
        return self.returncode

    def terminate(self):
        if self.terminate_works:
            self.returncode = -15
            self._ev.set()

    def kill(self):
        self.killed = True
        self.returncode = -9
        self._ev.set()


def product(sub, stem="demo", *, gen=True, gen_ts="2099-01-01T00:00:00", marker="v1", content=None):
    d = PROD / sub
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stem}_ptrade.py"
    p.write_text(content or f"# ptrade {marker} {stem} {uuid.uuid4().hex[:8]}\n", encoding="utf-8")   # 默认内容唯一 ⇒ SHA 唯一
    if gen:
        (d / f"{stem}_ptrade.py.gen.json").write_text(json.dumps({"gen_ts": gen_ts}), encoding="utf-8")
    return p


def make_stub(variant="complete"):
    """内核替身：按内核口径把产物落在 <输出根>/<safe_dir_name>，再按变体制造缺陷。"""
    calls = []

    def stub(config_path, **kw):
        raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        sid, out_cfg = raw["strategy_id"], raw["output"]
        base = Path(out_cfg["root"])
        dir_name = D.safe_dir_name(out_cfg.get("dir_name") or sid, fallback=sid or "strategy")
        out_dir = base / dir_name
        D._archive_previous(out_dir, out_cfg.get("keep_versions"))
        out_dir.mkdir(parents=True, exist_ok=True)
        names = {"product": f"{sid}_trade.py", "report": "report.md", "runbook": "runbook.md"}
        target = out_dir
        if variant == "other_dir":
            target = base / (dir_name + "_elsewhere")
            target.mkdir(parents=True, exist_ok=True)
        arts = {}
        for k, n in names.items():
            (target / n).write_text(f"# {k}\n", encoding="utf-8")
            arts[k] = str(target / n)
        gen_src = Path(str(raw["source"]) + ".gen.json")
        gen_name = f"{sid}_trade.py.gen.json"
        if gen_src.is_file():
            (target / gen_name).write_bytes(gen_src.read_bytes())
        if variant == "no_runbook_key":
            (target / "runbook.md").unlink()
            arts.pop("runbook")
        elif variant == "report_missing":
            (target / "report.md").unlink()
        elif variant == "no_gen":
            Path(target, gen_name).unlink(missing_ok=True)
        stages = {n: {"status": "PASS", "reason": None, "details": {}} for n in RN.STAGE_ORDER}
        stages["P6_deliver"]["details"] = {"out_dir": str(target), "artifacts": dict(arts), "sensitive_hits": []}
        calls.append({"kernel_out_dir": str(out_dir), "reported_out_dir": str(target), "artifacts": dict(arts)})
        return {"status": "PASS", "stages": stages, "artifacts": arts, "notes": [],
                "params": {"compat": bool(kw.get("compat")), "policy_mode": "strict"}}

    return stub, calls


def run_child(variant, prod, name, keep=None):
    stub, calls = make_stub(variant)
    mp2 = MonkeyPatch()
    mp2.setattr(child, "_run_deploy", stub)
    job_id = "j" + uuid.uuid4().hex[:10]
    job_dir = JOBS / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    argv = ["--job-id", job_id, "--product", str(prod), "--name", name,
            "--job-dir", str(job_dir), "--manifest", str(job_dir / "manifest.json")]
    if keep is not None:
        argv += ["--keep-versions", str(keep)]
    try:
        rc = child.main(argv)
    finally:
        mp2.undo()
    doc = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    return rc, doc, job_dir, calls


def csnap(rc, doc, calls):
    return {"rc": rc, "state": doc.get("state"), "error": doc.get("error"),
            "artifact_names": sorted(a["name"] for a in doc.get("artifacts", [])),
            "backup": doc.get("backup"), "has_target": bool(doc.get("target")),
            "backup_has_source_dir": bool((doc.get("backup") or {}).get("source_dir")),
            "kernel": calls}


@probe("P3.reset_kernel_root")
def _p3_reset():
    """P4 / J3 的夹具把内核数据根指向了各自的临时目录；进 P3 之前复原，并回读核对。"""
    J3["mp"].undo()          # 后进先出：先撤 J3 的，再撤 P4 的，才能回到本轮隔离根
    P4_ENV["mp"].undo()
    actual = Path(str(_paths.DATA_ROOT)).resolve()
    return {"kernel_root_after_undo": str(actual), "isolated": actual == EXPECT_ROOT.resolve()}


@probe("P3.setup")
def _p3_setup():
    mp = MonkeyPatch()
    P3["mp"] = mp
    mp.setattr(svc, "PTRADE_EXPORT", PROD)
    mp.setattr(svc, "DEMO_ROOT", DEMO)
    mp.setattr(child, "DEMO_ROOT", DEMO)
    JOBS.mkdir(parents=True, exist_ok=True)
    return {"ok": True}


def child_case(key, variant, stem, name=None, pre_create=None):
    @probe(key)
    def _run():
        prod = product("child", stem)
        nm = name or stem
        if pre_create:
            pre_create()
        rc, doc, job_dir, calls = run_child(variant, prod, nm)
        out = csnap(rc, doc, calls)
        out["kernel_dir_entries"] = tree(calls[0]["reported_out_dir"]) if calls else None
        if name:
            out["raw_name_dir_exists"] = (DEMO / nm).is_dir()
        return out
    return _run


child_case("P3.child.D1-07_complete", "complete", "demo_ok")
child_case("P3.child.D1-01_no_runbook_key", "no_runbook_key", "demo_a")
child_case("P3.child.D1-02_report_missing", "report_missing", "demo_b")
child_case("P3.child.D1-03_no_gen", "no_gen", "demo_c")
child_case("P3.child.D1-05_other_dir", "other_dir", "demo_d")


def _pre_long():
    (DEMO / ("n" * 40)).mkdir(parents=True, exist_ok=True)
    (DEMO / ("n" * 40) / "old_trade.py").write_text("# old\n", encoding="utf-8")


child_case("P3.child.D3-01_long_name", "complete", "demo_long", name="n" * 41, pre_create=_pre_long)
child_case("P3.child.D3-02_unsafe_chars", "complete", "demo_unsafe", name=' de:mo*?"x" ')


def settle(mgr, job_id):
    wait_until(lambda: mgr.status(job_id).get("state") != "running")
    time.sleep(0.6)
    st = mgr.status(job_id)
    return {k: st.get(k) for k in ("state", "error", "manual_check_path", "exit_code")}


def mgr_with_done_manifest(tag, manifest_doc, prod, tamper=None):
    proc = FakeProc()
    mgr = PTradeDeployManager(TMP / "p3" / tag, spawn=lambda c, e: proc)
    job = mgr.create(product_path=str(prod), profile=PROFILE)
    job_dir = mgr._job_dir(job["job_id"])
    doc = json.loads(json.dumps(manifest_doc))
    doc["job_id"] = job["job_id"]
    (job_dir / "manifest.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    if tamper:
        tamper()
    proc.returncode = 0
    proc._ev.set()
    st = settle(mgr, job["job_id"])
    mdoc = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    return st, {"manifest_state": mdoc.get("state"), "manifest_error": mdoc.get("error")}


@probe("P3.manager.D1-06_get_after_missing_runbook")
def _m_106():
    prod = product("mgr", "demo_m1")
    rc, doc, job_dir, calls = run_child("no_runbook_key", prod, "demo_m1")
    st, m = mgr_with_done_manifest("m106", doc, prod)
    return {"child": csnap(rc, doc, calls), "get": st, "manifest": m}


@probe("P3.manager.D1-04_tamper_listed_artifact")
def _m_104():
    prod = product("mgr", "demo_m2")
    rc, doc, job_dir, calls = run_child("complete", prod, "demo_m2")
    target = Path(calls[0]["artifacts"]["product"])

    def tamper():
        with open(target, "ab") as fh:
            fh.write(b"# tampered\n")

    st, m = mgr_with_done_manifest("m104", doc, prod, tamper)
    return {"get": st, "manifest": m, "error_type": type(st["error"]).__name__}


@probe("P3.manager.D2-01_D2-09_cancel_distribution")
def _m_201():
    prod = product("mgr", "demo_m3")
    dist, immediate, restarted = {}, {}, {}
    for i in range(15):
        proc = FakeProc()
        mgr = PTradeDeployManager(TMP / "p3" / f"m201_{i}", spawn=lambda c, e: proc)
        job = mgr.create(product_path=str(prod), profile=PROFILE)
        out = mgr.cancel(job["job_id"])
        k = f"{out['state']}|{out['error']}|manual={'yes' if out.get('manual_check_path') else 'no'}"
        immediate[k] = immediate.get(k, 0) + 1
        st = settle(mgr, job["job_id"])
        k2 = f"{st['state']}|{st['error']}|manual={'yes' if st['manual_check_path'] else 'no'}"
        dist[k2] = dist.get(k2, 0) + 1
        mgr2 = PTradeDeployManager(TMP / "p3" / f"m201_{i}", spawn=lambda c, e: FakeProc())   # D2-06：同目录重建
        st2 = mgr2.status(job["job_id"])
        k3 = f"{st2.get('state')}|{st2.get('error')}|manual={'yes' if st2.get('manual_check_path') else 'no'}"
        restarted[k3] = restarted.get(k3, 0) + 1
    return {"cancel_return_distribution": immediate, "settled_distribution_n15": dist,
            "D2-06_after_manager_rebuild_n15": restarted}


@probe("P3.manager.D1-07_restart_adopts_complete_manifest")
def _m_107():
    """D1-07 的后半步：完整清单 ＋ 进程已死 ⇒ 在同一数据根上重建管理器后的 GET。"""
    prod = product("mgr", "demo_ok2")
    rc, doc, job_dir, calls = run_child("complete", prod, "demo_ok2")
    jid = "deadbeef0000107a"
    root = TMP / "p3" / "m107"
    d = root / "web_agent_ptrade_deploy" / "deploys" / jid
    _write_job(d, jid, 999999)
    doc2 = json.loads(json.dumps(doc))
    doc2["job_id"] = jid
    (d / "manifest.json").write_text(json.dumps(doc2, ensure_ascii=False), encoding="utf-8")
    mgr = PTradeDeployManager(root, spawn=lambda c, e: FakeProc())        # 模拟重启：新管理器，同一数据根
    st = mgr.status(jid)
    return {"child": csnap(rc, doc, calls),
            "after_restart": {k: st.get(k) for k in ("state", "error", "manual_check_path", "exit_code")},
            "restart_is_new_manager_over_same_root": True, "recorded_pid": 999999}


@probe("P3.manager.D2-09_finish_then_cancel")
def _m_209():
    """D2-09 的另一种先后（串行化）：进程先退出、监控线程收尾完成之后才调用取消。"""
    prod = product("mgr", "demo_m6")
    out = {}
    for label, rc in (("exit_rc0_then_cancel", 0), ("exit_rc1_then_cancel", 1)):
        proc = FakeProc()
        mgr = PTradeDeployManager(TMP / "p3" / f"m209_{label}", spawn=lambda c, e: proc)
        job = mgr.create(product_path=str(prod), profile=PROFILE)
        proc.returncode = rc
        proc._ev.set()
        st = settle(mgr, job["job_id"])
        try:
            res = mgr.cancel(job["job_id"])
            cancel_ret = {"raised": None, "state": res.get("state"), "error": res.get("error"),
                          "manual_check_path": res.get("manual_check_path")}
        except Exception as exc:                      # noqa: BLE001 —— 只为读数
            cancel_ret = {"raised": type(exc).__name__, "detail": str(exc)[:160]}
        out[label] = {"after_exit": st, "cancel_return": cancel_ret, "after_cancel": mgr.status(job["job_id"])}
    return out


@probe("P3.manager.D2-09_controlled_interleave")
def _m_209b():
    """受控交错：让取消的落盘晚于监控线程的收尾落盘（即「取消的写入最后落地」这一种先后）。"""
    prod = product("mgr", "demo_m7")
    proc = FakeProc()
    root = TMP / "p3" / "m209b"
    mgr = PTradeDeployManager(root, spawn=lambda c, e: proc)
    job = mgr.create(product_path=str(prod), profile=PROFILE)
    monitor = mgr._threads[-1]
    orig = mgr._persist
    fired = []
    keys = ("state", "error", "manual_check_path", "exit_code")

    def delayed(j):
        if j.get("error") == "CANCELLED_UNCONFIRMED" and not fired:
            fired.append(1)
            monitor.join(5.0)                # 先等监控线程把它的终态落盘
        return orig(j)

    mgr._persist = delayed                   # 只遮蔽本管理器实例
    out = mgr.cancel(job["job_id"])
    disk = json.loads(Path(mgr._job_path(job["job_id"])).read_text(encoding="utf-8"))
    mgr2 = PTradeDeployManager(root, spawn=lambda c, e: FakeProc())          # 模拟重启：同一数据根
    return {"cancel_return": {k: out.get(k) for k in keys},
            "same_manager_get": {k: mgr.status(job["job_id"]).get(k) for k in keys},
            "job_json_on_disk": {k: disk.get(k) for k in keys},
            "after_manager_rebuild": {k: mgr2.status(job["job_id"]).get(k) for k in keys},
            "interleave_fired": bool(fired), "monitor_thread_finished": not monitor.is_alive()}


@probe("P3.manager.D2-04_timeout_unconfirmed")
def _m_204():
    prod = product("mgr", "demo_m4")
    proc = FakeProc(terminate_works=False)
    mgr = PTradeDeployManager(TMP / "p3" / "m204", spawn=lambda c, e: proc, timeout=0.3, confirm_window=0.3)
    job = mgr.create(product_path=str(prod), profile=PROFILE)
    wait_until(lambda: mgr.status(job["job_id"])["state"] == "unconfirmed")
    st1 = mgr.status(job["job_id"])
    proc.returncode = 1
    proc._ev.set()
    time.sleep(0.8)
    st2 = mgr.status(job["job_id"])
    keys = ("state", "error", "manual_check_path", "exit_code")
    return {"after_timeout": {k: st1.get(k) for k in keys}, "tracked_after_timeout": job["job_id"] in mgr._procs,
            "kill_called": proc.killed, "after_late_exit": {k: st2.get(k) for k in keys}}


def _write_job(d, jid, pid):
    d.mkdir(parents=True, exist_ok=True)
    (d / "job.json").write_text(json.dumps({"job_id": jid, "kind": "ptrade_deploy", "state": "running", "params": {},
                                            "pid": pid, "create_time": 0.0, "error": None}), encoding="utf-8")


@probe("P3.manager.D2-05_pid_reuse")
def _m_205():
    import psutil
    jid = "deadbeef0000aaaa"
    root = TMP / "p3" / "m205"
    d = root / "web_agent_ptrade_deploy" / "deploys" / jid
    _write_job(d, jid, os.getpid())
    (d / "job.json").write_text(json.dumps({"job_id": jid, "kind": "ptrade_deploy", "state": "running", "params": {},
                                            "pid": os.getpid(), "create_time": 1234567890.0, "error": None}), encoding="utf-8")
    (d / "manifest.json").write_text(json.dumps({"state": "running", "error": None, "manual_check_path": None}), encoding="utf-8")

    class FakePS:
        def __init__(self, pid):
            self._pid = pid

        def is_running(self):
            return True

        def cmdline(self):
            return ["python", "-m", "quantstudio.web.jobs.ptrade_deploy_child", "--job-id", jid]

        def create_time(self):
            return time.time()

    mp2 = MonkeyPatch()
    mp2.setattr(psutil, "Process", FakePS)
    try:
        mgr = PTradeDeployManager(root, spawn=lambda c, e: FakeProc())
        st = mgr.status(jid)
    finally:
        mp2.undo()
    return {"state": st.get("state"), "error": st.get("error"),
            "recorded_create_time": 1234567890.0, "live_create_time_differs": True, "same_pid_and_cmdline": True}


@probe("P3.manager.D2-07_crash_manifest_running")
def _m_207():
    jid = "deadbeef0000b07b"
    root = TMP / "p3" / "m207"
    d = root / "web_agent_ptrade_deploy" / "deploys" / jid
    (d / "backup").mkdir(parents=True, exist_ok=True)
    (d / "backup" / "quantstudio.db").write_bytes(b"x")
    _write_job(d, jid, 999999)
    (d / "manifest.json").write_text(json.dumps({"state": "running", "error": None, "manual_check_path": None}), encoding="utf-8")
    mgr = PTradeDeployManager(root, spawn=lambda c, e: FakeProc())
    st = mgr.status(jid)
    return {k: st.get(k) for k in ("state", "error", "manual_check_path")} | {"backup_dir_exists_on_disk": True}


@probe("P3.manager.D2-08_crash_manifest_done_missing_artifact")
def _m_208():
    prod = product("mgr", "demo_m5")
    jid = "deadbeef0000c08d"
    root = TMP / "p3" / "m208"
    d = root / "web_agent_ptrade_deploy" / "deploys" / jid
    _write_job(d, jid, 999999)
    art = [{"name": "x_trade.py", "path": str(prod), "sha256": sha_file(prod), "bytes": prod.stat().st_size}]
    (d / "manifest.json").write_text(json.dumps({"state": "done", "error": None, "manual_check_path": None,
                                                 "artifacts": art}), encoding="utf-8")
    mgr = PTradeDeployManager(root, spawn=lambda c, e: FakeProc())
    st = mgr.status(jid)
    return {"state": st.get("state"), "error": st.get("error"), "listed_artifacts": [a["name"] for a in art],
            "runbook_listed": any(a["name"] == "runbook.md" for a in art)}


@probe("P3.manager.D3-03_D3-04_D3-05_target_key")
def _m_303():
    a = product("x/demo", "a")
    b = product("x/demo", "b", marker="v2")
    c = product("y/alpha", "c", marker="v3")
    e = product("y/beta", "e", marker="v4")
    d = product("x/demo", "d", marker="v5")                      # 重启后用的第三个产物：同目标、SHA 与 a/b 都不同
    same1 = product("z/gamma", "p", content="# identical\n")
    same2 = product("z/delta", "q", content="# identical\n")

    def derived(p):
        """与 svc.create 同一规则：产物不在导出根下时取所在目录名，否则取去 _ptrade 后缀的主文件名。"""
        return p.parent.name if p.parent != PROD else p.stem.replace("_ptrade", "")

    created_names = {}

    def try_create(mgr, p, tag):
        try:
            j = mgr.create(product_path=str(p), profile=PROFILE)
            created_names[tag] = j["params"]["name"]
            return "created"
        except PTradeDeployError as exc:
            return f"{exc.code}/{exc.status}"

    m1 = PTradeDeployManager(TMP / "p3" / "m303_1", spawn=lambda c, e: FakeProc())
    same_target = [try_create(m1, a, "a"), try_create(m1, b, "b")]
    same_source_again = try_create(m1, a, "a")
    m2 = PTradeDeployManager(TMP / "p3" / "m303_1", spawn=lambda c, e: FakeProc())   # 模拟重启：同一数据目录
    after_restart_same_target = try_create(m2, d, "d")
    after_restart_same_source = try_create(m2, a, "a")
    m3 = PTradeDeployManager(TMP / "p3" / "m303_3", spawn=lambda c, e: FakeProc())
    diff_target = [try_create(m3, c, "c"), try_create(m3, e, "e")]
    m4 = PTradeDeployManager(TMP / "p3" / "m303_4", spawn=lambda c, e: FakeProc())
    diff_target_same_content = [try_create(m4, same1, "same1"), try_create(m4, same2, "same2")]
    prods = {"a": a, "b": b, "d": d, "c": c, "e": e, "same1": same1, "same2": same2}
    return {"D3-03_two_sources_same_target": same_target, "same_source_twice": same_source_again,
            "D3-05_after_restart_same_target": after_restart_same_target,
            "after_restart_same_source": after_restart_same_source, "D3-04_diff_targets": diff_target,
            "diff_targets_but_identical_content": diff_target_same_content,
            "derived_name": {k: derived(p) for k, p in prods.items()},
            "projected_target_dir": {k: D.safe_dir_name(derived(p), fallback="strategy") for k, p in prods.items()},
            "created_job_param_names": created_names,
            "derived_name_matches_created_jobs": all(derived(prods[k]) == v for k, v in created_names.items()),
            "sha12": {k: sha_file(p)[:12] for k, p in prods.items()}}


# ---------- API 级 ----------
API = {}


@probe("P3.api.setup")
def _api_setup():
    from quantstudio.web.app import create_app
    from quantstudio.web.core.config import DEFAULT_PORT, Settings
    from quantstudio import _paths as _p
    P3["mp"].setenv("QS_WEB_EXPECT_ROOT", str(Path(_p.DATA_ROOT).resolve()))
    cfg = dataclasses.replace(Settings.from_env(), dist_dir=TMP / "p3" / "dist")
    app = create_app(cfg)
    token = cfg.token_path.read_text(encoding="utf-8").strip()
    from fastapi.testclient import TestClient
    c = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
    c.headers.update({"X-Web-Token": token})
    API["client"] = c
    API["app"] = app
    API["managers"] = []
    reset_mgr()
    return {"ok": True, "jobs_dir": str(cfg.jobs_dir)}


def reset_mgr():
    """换一个全新的管理器：现行实现按来源 SHA 查重，同一产物有未终态作业时后一个 POST 会 409，所以逐例隔离。"""
    spawned = []

    def spawn(cmd, env):
        spawned.append(list(cmd))
        return FakeProc()

    mgr = PTradeDeployManager(TMP / "p3" / f"api_data_{len(API['managers'])}", spawn=spawn)
    API["managers"].append(mgr)
    API["spawned"] = spawned
    API["mgr"] = mgr
    API["app"].state.ptrade_deploy_manager = mgr
    return mgr


def post(body):
    r = API["client"].post("/api/deploys/ptrade", json=body, headers={"X-Confirm": "true"})
    try:
        j = r.json()
    except Exception:  # noqa: BLE001
        j = None
    code = (j or {}).get("error", {}).get("code") if isinstance(j, dict) else None
    return r.status_code, code, j


def body(prod, **over):
    b = {"product_path": str(prod), "profile": PROFILE, "keep_versions": None,
         "ack": {"overwrite": True, "archive": True, "no_auto_rollback": True}}
    b.update(over)
    return b


@probe("P3.api.D5-01_to_D5-04_keep_versions_and_extra_fields")
def _a_5():
    prod = product("api", "demo_api")
    out = {}
    reset_mgr(); out["D5-01_keep_5.7"] = post(body(prod, keep_versions=5.7))[:2]; out["D5-01_spawned"] = len(API["spawned"])
    reset_mgr(); out["D5-02_keep_str_10"] = post(body(prod, keep_versions="10"))[:2]; out["D5-02_spawned"] = len(API["spawned"])
    reset_mgr(); out["D5-03_keep_true"] = post(body(prod, keep_versions=True))[:2]; out["D5-03_spawned"] = len(API["spawned"])
    reset_mgr(); out["D5-04_extra_fields"] = post(body(prod, output_root="x", source="y"))[:2]; out["D5-04_spawned"] = len(API["spawned"])
    reset_mgr(); post(body(prod))
    out["same_product_second_post_while_active"] = post(body(prod))[:2]      # 现行按来源 SHA 查重
    return out


@probe("P3.api.D5-05_to_D5-09_stale_gen_and_options")
def _a_stale():
    fresh = product("api2", "demo_fresh")
    stale = product("api3", "demo_stale", gen_ts="2000-01-01T00:00:00")
    legacy = product("api4", "demo_legacy", gen=False)
    out = {"freshness_fresh": check_import_freshness(fresh), "freshness_stale": check_import_freshness(stale)}
    reset_mgr()
    n0 = len(API["spawned"])
    code, err, j = post(body(stale))
    out["D5-05_stale_post"] = [code, err]
    job_id = (j or {}).get("job_id")
    out["D5-06_spawn_called"] = len(API["spawned"]) - n0
    out["D5-06_job_dir_exists"] = bool(job_id) and API["mgr"]._job_dir(job_id).is_dir()
    out["D5-06_job_state"] = API["mgr"].status(job_id).get("state") if job_id else None
    r = API["client"].get("/api/deploys/ptrade/products")
    items = r.json().get("products", []) if r.status_code == 200 else []
    by = {Path(i["path"]).stem: i for i in items}
    out["D5-07_08_option_keys"] = sorted(items[0].keys()) if items else None
    out["D5-07_stale_option"] = {k: by.get("demo_stale_ptrade", {}).get(k) for k in ("gen_sidecar", "eligible", "reason_code")}
    out["D5-08_legacy_option"] = {k: by.get("demo_legacy_ptrade", {}).get(k) for k in ("gen_sidecar", "eligible", "reason_code")}
    reset_mgr(); out["D5-09_fresh_post"] = post(body(fresh))[:2]
    reset_mgr(); out["D5-09_legacy_post"] = post(body(legacy))[:2]
    return out


@probe("P3.api.D6-01_get_contract_done")
def _a_61():
    prod = product("api5", "demo_d61")
    rc, doc, job_dir, calls = run_child("complete", prod, "demo_d61")
    reset_mgr()
    proc = FakeProc()
    API["mgr"].spawn = lambda cmd, env: proc
    job = API["mgr"].create(product_path=str(prod), profile=PROFILE)
    d = API["mgr"]._job_dir(job["job_id"])
    doc["job_id"] = job["job_id"]
    (d / "manifest.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    proc.returncode = 0
    proc._ev.set()
    settle(API["mgr"], job["job_id"])
    r = API["client"].get(f"/api/deploys/ptrade/{job['job_id']}")
    j = r.json()
    return {"status": r.status_code, "top_level_keys": sorted(j.keys()), "has_top_source": "source" in j,
            "has_top_report": "report" in j, "has_top_target": "target" in j,
            "stages_value_type": type(next(iter(j["stages"].values()))).__name__ if j.get("stages") else None,
            "error_type": type(j.get("error")).__name__, "manual_check_path": j.get("manual_check_path")}


@probe("P3.api.D6-03_get_contract_failed_at_P5")
def _a_63():
    prod = product("api6", "demo_d63")
    reset_mgr()
    proc = FakeProc()
    API["mgr"].spawn = lambda cmd, env: proc
    job = API["mgr"].create(product_path=str(prod), profile=PROFILE)
    d = API["mgr"]._job_dir(job["job_id"])
    stages = {n: {"status": "PASS", "reason": None, "details": {}} for n in RN.STAGE_ORDER}
    stages["P5_gates"] = {"status": "FAIL", "reason": "白名单外 diff 2 处", "details": {}}
    stages["P6_deliver"] = {"status": "SKIPPED", "reason": "前置段 P5_gates FAIL，本段跳过", "details": {}}
    (d / "deploy-report.json").write_text("{}", encoding="utf-8")
    (d / "manifest.json").write_text(json.dumps({
        "state": "err", "stages": stages, "artifacts": [], "backup": None, "archive": None,
        "manual_check_path": None, "source": {"path": str(prod), "sha256": sha_file(prod)},
        "report": {"path": str(d / "deploy-report.json"), "sha256": sha_file(d / "deploy-report.json")},
        "error": {"code": "DEPLOY_FAILED", "message": "stages"}}, ensure_ascii=False), encoding="utf-8")
    proc.returncode = 3
    proc._ev.set()
    settle(API["mgr"], job["job_id"])
    r = API["client"].get(f"/api/deploys/ptrade/{job['job_id']}")
    j = r.json()
    st = j.get("stages") if isinstance(j.get("stages"), dict) else {}
    err = j.get("error")
    return {"status": r.status_code, "state": j.get("state"), "has_top_source": "source" in j, "has_top_report": "report" in j,
            "source_nested_in_manifest": isinstance(j.get("manifest"), dict) and "source" in j["manifest"],
            "p5_reason": (st.get("P5_gates") or {}).get("reason"), "p6_status": (st.get("P6_deliver") or {}).get("status"),
            "error_type": type(err).__name__, "error_code": err.get("code") if isinstance(err, dict) else err}


for _fn in SEQUENCE:
    _key = _fn._probe_key
    _t0 = time.monotonic()
    try:
        R["probes"][_key] = dict(_fn())
        R["probes"][_key]["_probe"] = "ok"
    except Exception as _exc:  # noqa: BLE001
        R["probes"][_key] = {"_probe": "raised", "error": f"{type(_exc).__name__}: {_exc}",
                             "traceback": traceback.format_exc(limit=4)}
    R["probes"][_key]["_seconds"] = round(time.monotonic() - _t0, 3)

try:
    API["app"].state.ptrade_deploy_manager.shutdown()
except Exception:  # noqa: BLE001
    pass

R["audit"] = {"prod_data_dir": str(PROD_DATA_DIR), "prod_touch_count": len(TOUCHES), "prod_touches": TOUCHES[:50],
              "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
OUT.write_bytes((json.dumps(R, ensure_ascii=False, indent=1, default=str) + "\n").encode("utf-8"))
print(json.dumps({"probes": len(R["probes"]),
                  "raised": sorted(k for k, v in R["probes"].items() if v.get("_probe") == "raised"),
                  "prod_touch_count": len(TOUCHES), "out": str(OUT)}, ensure_ascii=False, indent=1))
sys.exit(1 if TOUCHES else 0)
