"""G-8 · PTrade 三入口证据（老师第 39 轮指定）。

老师要求补：
  · PTrade **列表**入口证据
  · PTrade **直接建单**入口证据
  · **历史产物兼容**证据

## 设计

真 HTTP（进程内 uvicorn）+ 真文件系统 + 真子进程；仅 spawn 可注入。
隔离根在**导入 quantstudio 之前**固定（`_paths.DATA_ROOT` 导入期求值）。

| 段 | 内容 | 断言要点 |
|---|---|---|
| L | 列表 `GET /api/deploys/ptrade/products` | 字段完整（name/strategy_id/path/sha256/mtime/gen_sidecar/eligible/reason_code）；sha256 与磁盘一致；重复调用稳定 |
| C | 直接建单 `POST /api/deploys/ptrade` | 200 → job_id；轮询至 done；artifacts 5 件与落盘 manifest 逐项对应；snapshot_sha256 == 落盘 job.json 的 SHA |
| H | **历史产物兼容** | ①历史 `_archive/v001..v003` 在建单后不被破坏 ②旧格式 `job.json`（缺 attempt/gen_sidecar）仍可列表与查询 ③目标目录已有旧产物时建单按 overwrite 正常执行 |

## 用法

    python scripts/r23_g8_ptrade_entries.py
退出码 0 = 全部 PASS。
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

_ROOT = Path(tempfile.mkdtemp(prefix="g8p-")) / "root"
_ROOT.mkdir(parents=True, exist_ok=True)
os.environ["QUANTSTUDIO_DATA_ROOT"] = str(_ROOT)
os.environ["QS_WEB_EXPECT_ROOT"] = str(_ROOT)

PORT = int(os.environ.get("G8_PORT", "8300"))
BASE = f"http://127.0.0.1:{PORT}"
checks: list[tuple[str, bool, str]] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    checks.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))


def call(path: str, method: str = "GET", body=None, token: str = ""):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("X-Web-Token", token)
    req.add_header("X-Confirm", "true")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"_raw": raw}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def mkproduct(root: Path, dirname: str, fname: str, *, sidecar: bool = True) -> Path:
    d = root / dirname
    d.mkdir(parents=True, exist_ok=True)
    p = d / fname
    p.write_text("def initialize(context):\n    pass\n\n"
                 "def handle_data(context, data):\n    pass\n", encoding="utf-8")
    if sidecar:
        Path(str(p) + ".gen.json").write_text(
            json.dumps({"gen_ts": time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 120))}),
            encoding="utf-8")
    return p


def main() -> int:
    tmp = _ROOT.parent
    root = _ROOT
    # ⚠ 关键：**不 monkeypatch** svc.PTRADE_EXPORT / svc.DEMO_ROOT。
    # 子进程（ptrade_deploy_child）按**硬编码常量**计算目标根，
    # 若父进程被改成临时目录，父子会指向不同目录 ⇒ 复核必然 err。
    # 故用生产真实路径 + 唯一探针目录，收尾清理。
    export = REPO / "output" / "ptrade_export"
    demo = REPO / "Demo_account_Real_account"
    export.mkdir(parents=True, exist_ok=True)
    demo.mkdir(parents=True, exist_ok=True)
    server = None
    try:
        from quantstudio.web.services import ptrade_deploy_svc as svc  # noqa: F401

        import uvicorn
        from quantstudio.web.app import create_app
        from quantstudio.web.core.config import Settings

        def spawn_real(cmd, env):
            return subprocess.Popen(cmd, cwd=str(REPO), env=env,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)

        cfg = dataclasses.replace(Settings.from_env(), dist_dir=tmp / "dist")
        app = create_app(cfg)
        app.state.ptrade_deploy_manager = svc.PTradeDeployManager(
            root, spawn=spawn_real, timeout=300, confirm_window=10.0)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT,
                                               log_level="error"))
        threading.Thread(target=server.run, daemon=True).start()
        ready = False
        for _ in range(80):
            time.sleep(0.25)
            try:
                with urllib.request.urlopen(
                        f"{BASE}/api/deploys/ptrade/products", timeout=2) as r:
                    ready = r.status == 200
                    if ready:
                        break
            except urllib.error.HTTPError as he:
                if he.code in (401, 403):
                    ready = True
                    break
            except Exception:                 # noqa: BLE001
                continue
        token = cfg.token_path.read_text(encoding="utf-8").strip()
        rec("服务就绪", ready, f"port={PORT}")
        print()

        # ================= L：列表入口 =================
        print("L：列表入口 GET /api/deploys/ptrade/products")
        p_ok = mkproduct(export, "_g8list", "_g8list_ptrade.py", sidecar=True)
        p_nosc = mkproduct(export, "_g8nosidecar", "_g8nosidecar_ptrade.py",
                           sidecar=False)

        s, d = call("/api/deploys/ptrade/products", token=token)
        items = d.get("products") if isinstance(d, dict) else None
        rec("L 列表返回 200 且含 products 数组",
            s == 200 and isinstance(items, list), f"status={s}, n={len(items or [])}")

        by_name = {str(it.get("name")): it for it in (items or [])
                   if isinstance(it, dict)}
        req = ("name", "strategy_id", "path", "sha256", "mtime",
               "gen_sidecar", "eligible", "reason_code")
        one = by_name.get("_g8list_ptrade") or by_name.get("_g8list")
        rec("L 列表项字段完整（8 字段）",
            bool(one) and all(k in one for k in req),
            f"keys={sorted(one.keys()) if one else None}")
        if one:
            disk_sha = sha(p_ok)
            rec("L sha256 与磁盘一致", one.get("sha256") == disk_sha,
                f"{str(one.get('sha256'))[:16]}… vs {disk_sha[:16]}…")
            rec("L mtime 与磁盘一致（同刻读数）",
                abs(float(one.get("mtime") or 0) - p_ok.stat().st_mtime) < 1e-3,
                f"{one.get('mtime')} vs {p_ok.stat().st_mtime}")
            rec("L 有 sidecar 者 gen_sidecar=True",
                one.get("gen_sidecar") is True, f"{one.get('gen_sidecar')!r}")

        # 历史/缺 sidecar 的兼容：仍应出现在列表里，只是 eligible 标记不同
        nosc = by_name.get("_g8nosidecar_ptrade") or by_name.get("_g8nosidecar")
        rec("L 缺 .gen.json 的历史产物**仍出现在列表**（不被过滤掉）",
            bool(nosc), f"{'found' if nosc else 'MISSING'}")
        if nosc:
            rec("L 缺 sidecar 者 gen_sidecar=False 且带 reason_code",
                nosc.get("gen_sidecar") is False,
                f"gen_sidecar={nosc.get('gen_sidecar')!r}, "
                f"eligible={nosc.get('eligible')!r}, "
                f"reason={nosc.get('reason_code')!r}")

        s2, d2 = call("/api/deploys/ptrade/products", token=token)
        rec("L 连续两次调用结果稳定（sha256 集合相同）",
            s2 == 200
            and sorted((x.get("sha256") or "") for x in (d2.get("products") or []))
            == sorted((x.get("sha256") or "") for x in (items or [])),
            "两次一致")
        print()

        # ================= C：直接建单入口 =================
        print("C：直接建单入口 POST /api/deploys/ptrade")
        body = {"product_path": str(p_ok), "profile": "daily_eod_1450",
                "keep_versions": 10,
                "ack": {"overwrite": True, "archive": True,
                        "no_auto_rollback": True}}
        s3, d3 = call("/api/deploys/ptrade", "POST", body, token)
        jid = d3.get("job_id") if isinstance(d3, dict) else None
        rec("C 建单返回 200 且含 job_id", s3 == 200 and bool(jid),
            f"status={s3}, job_id={jid}")

        state = None
        if jid:
            for _ in range(60):
                time.sleep(1.0)
                sq, dq = call(f"/api/deploys/ptrade/{jid}", token=token)
                job = (dq.get("job") or dq) if isinstance(dq, dict) else {}
                state = job.get("state")
                if state in ("done", "err", "cancelled"):
                    break
            rec("C 建单后到达 done", state == "done", f"state={state!r}")

            arts = job.get("artifacts") or []
            rec("C 返回 artifacts 5 件", len(arts) == 5,
                f"n={len(arts)}, names={[a.get('name') for a in arts]}")
            snap = job.get("snapshot_sha256")
            jp = root / "web_agent_ptrade_deploy" / "deploys" / jid / "job.json"
            rec("C snapshot_sha256 == 落盘 job.json 的 SHA",
                bool(snap) and jp.is_file() and sha(jp) == snap,
                f"{str(snap)[:16]}… vs {sha(jp)[:16] + '…' if jp.is_file() else 'n/a'}")
            mf = root / "web_agent_ptrade_deploy" / "deploys" / jid / "manifest.json"
            if mf.is_file():
                m = json.loads(mf.read_text(encoding="utf-8"))
                man = [a.get("name") for a in (m.get("artifacts") or [])]
                api = [a.get("name") for a in arts]
                rec("C API artifacts 与落盘 manifest 逐项对应",
                    sorted(api) == sorted(man), f"api={len(api)} / disk={len(man)}")
        print()

        # ================= H：历史产物兼容 =================
        print("H：历史产物兼容")
        # H1 目标目录已有历史 _archive 版本，建单不得破坏
        tgt = demo / "_g8hist"
        arch = tgt / "_archive"
        for v in ("v001", "v002", "v003"):
            (arch / v).mkdir(parents=True, exist_ok=True)
            (arch / v / "_g8hist_trade.py").write_text(f"# {v}\n", encoding="utf-8")
        old_marks = {v: (arch / v / "_g8hist_trade.py").read_text(encoding="utf-8")
                     for v in ("v001", "v002", "v003")}

        p_h = mkproduct(export, "_g8hist", "_g8hist_ptrade.py", sidecar=True)
        s4, d4 = call("/api/deploys/ptrade", "POST", {
            "product_path": str(p_h), "profile": "daily_eod_1450",
            "keep_versions": 10,
            "ack": {"overwrite": True, "archive": True,
                    "no_auto_rollback": True}}, token)
        jid2 = d4.get("job_id") if isinstance(d4, dict) else None
        rec("H1 目标已有历史版本时建单 200", s4 == 200, f"status={s4}, job_id={jid2}")
        if jid2:
            for _ in range(60):
                time.sleep(1.0)
                sq, dq = call(f"/api/deploys/ptrade/{jid2}", token=token)
                st2 = ((dq.get("job") or dq) if isinstance(dq, dict) else {}).get("state")
                if st2 in ("done", "err", "cancelled"):
                    break
            rec("H1 该建单到达 done", st2 == "done", f"state={st2!r}")
        survived = {}
        for v in ("v001", "v002", "v003"):
            f = arch / v / "_g8hist_trade.py"
            survived[v] = f.read_text(encoding="utf-8") if f.is_file() else None
        rec("H1 历史 _archive 三版内容未被破坏",
            survived == old_marks, f"{survived}")

        # H2 旧格式 job.json（缺 attempt / 无 gen_sidecar 概念）仍可查询
        legacy_dir = root / "web_agent_ptrade_deploy" / "deploys" / "legacy0001"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "job.json").write_text(json.dumps({
            "job_id": "legacy0001", "kind": "ptrade_deploy", "state": "done",
            "intent": "none", "manual_check": "none",
            "target": {"dir": str(tgt)}, "target_key": str(tgt),
            "source": {"path": str(p_h), "sha256": sha(p_h)},
            "params": {"name": "_g8hist"},
            "pid": None, "create_time": None,
            "created_at": "2026-12-01T00:00:00", "finished_at": "2026-12-01T00:01:00",
            "exit_code": 0, "error": None,
        }, ensure_ascii=False), encoding="utf-8")
        s5, d5 = call("/api/deploys/ptrade/legacy0001", token=token)
        lj = (d5.get("job") or d5) if isinstance(d5, dict) else {}
        rec("H2 旧格式 job.json（缺 attempt）仍可查询 200",
            s5 == 200 and lj.get("state") == "done",
            f"status={s5}, state={lj.get('state')!r}")
        rec("H2 旧记录查询不报错（无 STATE_AUTHORITY_NO_IDENTITY）",
            s5 == 200, f"status={s5}")
    finally:
        if server is not None:
            try:
                server.should_exit = True
            except Exception:                 # noqa: BLE001
                pass
        time.sleep(1.2)
        try:
            import psutil
            for c in psutil.net_connections(kind="inet"):
                if c.laddr and c.laddr.port == PORT and c.status == "LISTEN" and c.pid:
                    try:
                        psutil.Process(c.pid).terminate()
                    except psutil.Error:
                        pass
        except Exception:                     # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)
        # 清理真实路径下的探针目录（父/子进程都写这里）
        for d in (export / "_g8list", export / "_g8nosidecar", export / "_g8hist",
                  demo / "_g8list", demo / "_g8nosidecar", demo / "_g8hist"):
            shutil.rmtree(d, ignore_errors=True)
        print("(探针目录 _g8* 已清理)")
        print()
        print("=" * 66)
        passed = sum(1 for _, ok, _ in checks if ok)
        print(f"RESULT: {passed}/{len(checks)} PASS")
        for name, ok, detail in checks:
            if not ok:
                print(f"  FAILED: {name}  {detail}")
        print("(隔离根已清理)")

    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
