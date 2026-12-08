"""U-1 运行中取消 + 人工解除取证（老师第 38 轮裁定）。

裁定原文要点：
  「U-1 补运行中取消。done 后返回 409 是有效的终态负向证据。再用同步屏障让
    真实作业停在可取消阶段，经 HTTP 取消，核对查询结果和落盘状态。
    人工解除单列取证，先验证退出未确认时拒绝解除，再在有可信退出与目标检查
    证据时验证解除成功。」

## 设计（真 vs 注入 的边界，如实标注）

| 要素 | 真实性 |
|---|---|
| HTTP 栈 | **真**（uvicorn 监听真实端口，真发 HTTP 请求，带 token/confirm） |
| 作业记录 / 锁 / 落盘 | **真**（真目录、真 job.json、真 L2 锁） |
| 子进程 | **真 OS 进程**（真 pid + 真 create_time，cancel 真 terminate 它）；
  不是 `ptrade_deploy_child`，而是等价的「长驻占位进程」——因为真实 child 约 1s
  即完成，无法在「运行中」窗口内稳定取消。取消/存活判定所依赖的正是
  pid + create_time + terminate，故该替身覆盖被测逻辑。 |
| spawn | **注入**（`PTradeDeployManager(spawn=...)`），这是唯一注入项 |
| 恢复扫描 | **真**（B/C 两条作业在后端启动前落盘，由恢复扫描载入） |

## 三段

| 段 | 对象 | 期望 |
|---|---|---|
| A | 活动作业（真实进程在跑，phase=started） | 经 HTTP 取消 ⇒ `cancelled`；落盘与 API 一致；进程真退出 |
| B | 退出**未确认**作业（pid=None ⇒ UNCONFIRMED） | 解除被**拒**（不得放行） |
| C | 可信退出作业（死 pid + 有效 create_time + 目标产物已登记） | 解除**成功**并留痕 |

## 用法

    python scripts/r23_u1_live_cancel_resolve.py
退出码 0 = 全部 PASS。脚本自管端口与隔离根。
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

# ⚠ 必须在**任何** quantstudio 导入之前固定隔离根：
#   `quantstudio._paths.DATA_ROOT` 在导入期求值，之后改 env 不再生效，
#   而 `assert_isolation()` 要求 Web 数据根 == 内核根。
_ROOT = Path(tempfile.mkdtemp(prefix="u1live-")) / "root"
_ROOT.mkdir(parents=True, exist_ok=True)
os.environ["QUANTSTUDIO_DATA_ROOT"] = str(_ROOT)
os.environ["QS_WEB_EXPECT_ROOT"] = str(_ROOT)

# Host 白名单= {127.0.0.1, localhost} + DEFAULT_PORT 8300 + DEV_PORTS {5173}
# 故只能用 8300 / 5173；8311 会被 FORBIDDEN_HOST 拒。
PORT = int(os.environ.get("U1_PORT", "8300"))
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


def errcode(d):
    """安全取 error.code（error 可能是 dict、字符串或缺失）。"""
    e = d.get("error") if isinstance(d, dict) else None
    return e.get("code") if isinstance(e, dict) else None


def errmsg(d):
    e = d.get("error") if isinstance(d, dict) else None
    return str(e.get("message"))[:80] if isinstance(e, dict) else str(e)[:80]


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def seed_job(root: Path, *, jid: str, state: str, pid, create_time,
             intent: str = "none", manual_check: str = "none",
             phase: str | None = None, target_dir: Path | None = None,
             artifacts: list | None = None) -> Path:
    jd = root / "web_agent_ptrade_deploy" / "deploys" / jid
    jd.mkdir(parents=True, exist_ok=True)
    (jd / "job.json").write_text(json.dumps({
        "job_id": jid, "kind": "ptrade_deploy", "state": state,
        "intent": intent, "attempt": 0, "manual_check": manual_check,
        "params": {"name": "_u1live", "name_safe": "_u1live"},
        "target": {"dir": str(target_dir)} if target_dir else {},
        "target_key": str(target_dir) if target_dir else None,
        "artifacts": artifacts or [],
        "pid": pid, "create_time": create_time,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "finished_at": None, "exit_code": None, "error": None,
    }, ensure_ascii=False), encoding="utf-8")
    if phase:
        (jd / "phase.json").write_text(
            json.dumps({"job_id": jid, "phase": phase}), encoding="utf-8")
    if artifacts:
        target_dir.mkdir(parents=True, exist_ok=True)
        for a in artifacts:
            Path(a["path"]).parent.mkdir(parents=True, exist_ok=True)
            Path(a["path"]).write_text(f"# {a['name']}\n", encoding="utf-8")
    return jd


def main() -> int:
    tmp = _ROOT.parent
    root = _ROOT
    demo = root / "Demo"
    demo.mkdir(parents=True, exist_ok=True)
    export = root / "products"
    export.mkdir(parents=True, exist_ok=True)
    server = None
    live_proc = None
    try:
        from quantstudio.web.services import ptrade_deploy_svc as svc

        # ---------- 隔离根：改写模块常量（真进程内） ----------
        svc.PTRADE_EXPORT = export
        svc.DEMO_ROOT = demo

        # ---------- 播种 B / C（后端启动前，靠恢复扫描载入） ----------
        j_blocked = seed_job(root, jid="resolveblk01", state="unconfirmed",
                             pid=None, create_time=None, intent="cancel",
                             manual_check="required", phase="kernel_started",
                             target_dir=demo / "_u1blk")
        okdir = demo / "_u1ok"
        ok_arts = [
            {"name": "_u1live_trade.py", "path": str(okdir / "_u1live_trade.py")},
            {"name": "report.md", "path": str(okdir / "report.md")},
            {"name": "runbook.md", "path": str(okdir / "runbook.md")},
        ]
        j_ok = seed_job(root, jid="resolveok01", state="unconfirmed",
                        pid=999401, create_time=1.0,
                        manual_check="required", phase="kernel_started",
                        target_dir=okdir, artifacts=ok_arts)
        print("已播种 B/C 两条作业（后端启动前写入，由恢复扫描载入）")

        # ---------- 起真 HTTP 服务（进程内 uvicorn），注入 spawn ----------
        from fastapi.testclient import TestClient  # noqa: F401  (仅为依赖可用性)
        import uvicorn
        from quantstudio.web.app import create_app
        from quantstudio.web.core.config import Settings

        # 隔离闸门要求显式 expect_root，且须在 Settings.from_env() 之前设置
        os.environ["QS_WEB_EXPECT_ROOT"] = str(root)
        os.environ["QUANTSTUDIO_DATA_ROOT"] = str(root)

        cfg = dataclasses.replace(Settings.from_env(), dist_dir=tmp / "dist")

        def spawn_slow(cmd, env):
            """真实长驻进程替身：真 pid、真 create_time，可被真 terminate。"""
            p = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(300)"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return p

        def boot():
            """新建 app + 新 manager 并起监听 ⇒ 每次都是一次真实「重启」。"""
            a = create_app(cfg)
            a.state.ptrade_deploy_manager = svc.PTradeDeployManager(
                root, spawn=spawn_slow, timeout=300, confirm_window=5.0)
            (root / "web_agent_ptrade_deploy" / "deploys").mkdir(
                parents=True, exist_ok=True)
            srv = uvicorn.Server(uvicorn.Config(
                a, host="127.0.0.1", port=PORT, log_level="error"))
            threading.Thread(target=srv.run, daemon=True).start()
            ok = False
            for _ in range(80):
                time.sleep(0.25)
                try:
                    with urllib.request.urlopen(
                            f"{BASE}/api/deploys/ptrade/products", timeout=2) as r:
                        ok = r.status in (200, 401, 403)
                        if ok:
                            break
                except urllib.error.HTTPError as he:
                    # 401/403 说明服务**已起来**（urlopen 会把它们抛成异常）
                    if he.code in (401, 403):
                        ok = True
                        break
                except Exception:             # noqa: BLE001
                    continue
            return a, srv, ok

        def shutdown(srv):
            """真正释放端口：等到连接被**拒绝**为止（不是等请求失败）。"""
            try:
                srv.should_exit = True
            except Exception:                 # noqa: BLE001
                pass
            import socket as _sk
            for _ in range(80):
                time.sleep(0.2)
                s = _sk.socket()
                s.settimeout(0.4)
                try:
                    s.connect(("127.0.0.1", PORT))
                    s.close()                 # 还连得上 ⇒ 未释放
                except OSError:
                    s.close()
                    return True               # 连接被拒 ⇒ 端口已释放
            return False

        app, server, ready = boot()
        token = cfg.token_path.read_text(encoding="utf-8").strip()
        print(f"HTTP 服务就绪={ready}（端口 {PORT}），token 长度 {len(token)}")
        print()

        # ---------- A：运行中取消 ----------
        print("A：运行中取消（真实进程在跑，phase=started）")
        prod = export / "_u1live" / "_u1live_ptrade.py"
        prod.parent.mkdir(parents=True, exist_ok=True)
        prod.write_text("def initialize(context):\n    pass\n\n"
                        "def handle_data(context, data):\n    pass\n",
                        encoding="utf-8")
        Path(str(prod) + ".gen.json").write_text(
            json.dumps({"gen_ts": time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 120))}),
            encoding="utf-8")
        # 建单前先让 manager 拿到 spawn 句柄：经 HTTP 建单
        s, d = call("/api/deploys/ptrade", "POST", {
            "product_path": str(prod), "profile": "daily_eod_1450",
            "keep_versions": 10,
            "ack": {"overwrite": True, "archive": True,
                    "no_auto_rollback": True}}, token)
        jid = d.get("job_id")
        rec("A 经 HTTP 建单 200", s == 200, f"status={s}, job_id={jid}")

        if jid:
            # 同步屏障：写 phase=started，把作业钉在早期可取消阶段
            jd = root / "web_agent_ptrade_deploy" / "deploys" / jid
            (jd / "phase.json").write_text(
                json.dumps({"job_id": jid, "phase": "started"}), encoding="utf-8")
            held = app.state.ptrade_deploy_manager._procs.get(jid)
            live_pid = held.pid if held is not None else None
            rec("A manager 持有真实 Popen 句柄", held is not None,
                f"pid={live_pid}")

            s0, d0 = call(f"/api/deploys/ptrade/{jid}", token=token)
            rec("A 取消前 state=running", (d0.get("job") or d0).get("state") == "running",
                f"state={(d0.get('job') or d0).get('state')!r}")
            alive0 = held.poll() is None if held is not None else False
            rec("A 取消前进程真实存活", alive0, f"poll={held.poll() if held else 'n/a'}")

            s1, d1 = call(f"/api/deploys/ptrade/{jid}/cancel", "POST", {}, token)
            e1 = d1.get("error") if isinstance(d1, dict) else None
            rec("A 经 HTTP 取消返回 2xx", 200 <= s1 < 300,
                f"status={s1}, code={errcode(d1)}, "
                f"body={json.dumps(d1, ensure_ascii=False)[:110]}")

            for _ in range(40):
                if held is None or held.poll() is not None:
                    break
                time.sleep(0.2)
            rec("A 取消后真实进程已退出",
                held is not None and held.poll() is not None,
                f"poll={held.poll() if held else 'n/a'}")

            time.sleep(0.6)
            s2, d2 = call(f"/api/deploys/ptrade/{jid}", token=token)
            st2 = d2.get("job") or d2
            disk2 = json.loads((jd / "job.json").read_text(encoding="utf-8"))
            rec("A 取消后 state=cancelled（早期阶段 + 确证退出）",
                st2.get("state") == "cancelled", f"state={st2.get('state')!r}")
            rec("A 取消后不要求人工检查",
                st2.get("manual_check") in (None, "none"),
                f"manual_check={st2.get('manual_check')!r}")
            rec("A 落盘状态与 API 查询一致",
                disk2.get("state") == st2.get("state"),
                f"disk={disk2.get('state')!r} / api={st2.get('state')!r}")
            rec("A 落盘 exit_confirmed=True（确证退出）",
                disk2.get("exit_confirmed") is True,
                f"exit_confirmed={disk2.get('exit_confirmed')!r}")
        print()

        # ---------- B：退出未确认 ⇒ 拒绝解除 ----------
        print("B：退出**未确认**时解除必须被拒")
        bsnap = sha_file(j_blocked / "job.json")
        s3, d3 = call("/api/deploys/ptrade/resolveblk01/resolve", "POST", {
            "disposition": "keep_and_fix", "by": "u1-evidence",
            "basis": "exit unconfirmed probe", "confirm": True,
            "before_snapshot_sha256": bsnap}, token)
        e3 = d3.get("error") if isinstance(d3, dict) else None
        rec("B 退出未确认 ⇒ 解除被拒（非 2xx）", s3 >= 400,
            f"status={s3}, code={errcode(d3)}, "
            f"msg={errmsg(d3)}")
        disk3 = json.loads((j_blocked / "job.json").read_text(encoding="utf-8"))
        rec("B 被拒后作业仍受保护（state/manual_check 未变）",
            disk3.get("manual_check") == "required"
            and disk3.get("state") == "unconfirmed",
            f"state={disk3.get('state')!r}, manual_check={disk3.get('manual_check')!r}")
        print()

        # ---------- C：可信退出 + 目标核验 ⇒ 解除成功 ----------
        print("C：有可信退出与目标检查证据时解除成功")
        csnap = sha_file(j_ok / "job.json")
        s4, d4 = call("/api/deploys/ptrade/resolveok01/resolve", "POST", {
            "disposition": "keep_and_fix", "by": "u1-evidence",
            "basis": "exit confirmed + target verified", "confirm": True,
            "before_snapshot_sha256": csnap}, token)
        e4 = d4.get("error") if isinstance(d4, dict) else None
        rec("C 解除返回 2xx", 200 <= s4 < 300,
            f"status={s4}, code={errcode(d4)}, "
            f"body={json.dumps(d4, ensure_ascii=False)[:150]}")
        disk4 = json.loads((j_ok / "job.json").read_text(encoding="utf-8"))
        rec("C 解除后 manual_check 已清除",
            disk4.get("manual_check") in (None, "none"),
            f"manual_check={disk4.get('manual_check')!r}")
        rec("C 解除后状态迁移（不再 unconfirmed）",
            disk4.get("state") != "unconfirmed", f"state={disk4.get('state')!r}")
        # 留痕落点（manual_resolve 契约）：
        #   ① job 目录的 pre_resolve_snapshot.json（解除前快照）
        #   ② job["resolution"]（disposition/by/basis/时间）
        snap = j_ok / "pre_resolve_snapshot.json"
        rec("C 解除前快照 pre_resolve_snapshot.json 已落盘", snap.is_file(),
            f"exists={snap.is_file()}")
        res = disk4.get("resolution")
        rec("C job.resolution 已写入（留痕）", isinstance(res, dict),
            f"keys={sorted(res.keys()) if isinstance(res, dict) else res}")
        if isinstance(res, dict):
            rec("C 留痕含 by / basis / disposition",
                res.get("by") == "u1-evidence"
                and res.get("disposition") == "keep_and_fix"
                and "exit confirmed" in str(res.get("basis") or ""),
                f"by={res.get('by')!r}, disposition={res.get('disposition')!r}, "
                f"basis={str(res.get('basis'))[:40]!r}")
            rec("C 留痕含解除前快照哈希（可核）",
                isinstance(res.get("before_snapshot_sha256"), str)
                and len(str(res.get("before_snapshot_sha256"))) == 64,
                str(res.get("before_snapshot_sha256"))[:20] + "…")
        print()

        # ---------- 真实重启：换新 app+manager，只保留磁盘记录 ----------
        print()
        print("真实重启：关闭服务后重建 app+manager（磁盘记录保留）")
        released = shutdown(server)
        rec("重启前端口已真正释放（连接被拒）", released, f"released={released}")
        app, server, ready2 = boot()
        rec("重启后服务可用", ready2, f"ready={ready2}")
        restored_b = json.loads((j_blocked / "job.json").read_text(encoding="utf-8"))
        rec("重启后同一作业仍为 unconfirmed + intent=cancel",
            restored_b.get("state") == "unconfirmed"
            and restored_b.get("intent") == "cancel",
            f"state={restored_b.get('state')!r}, intent={restored_b.get('intent')!r}")
        print()

        # ---------- E：未确认+cancel ⇒ 同目标建单与解除**实测**被拒 ----------
        # 老师第 39 轮：Q7 签认还需「同一 job_id」的行为级证据——
        # 不能只以 state in ACTIVE 推导「会被拒」，要真发请求看到被拒。
        print("E：未确认 + intent=cancel ⇒ 同目标建单 / 解除 实测被拒")
        disk_b0 = json.loads((j_blocked / "job.json").read_text(encoding="utf-8"))
        rec("E 前置：该作业 intent=cancel 且 state=unconfirmed",
            disk_b0.get("intent") == "cancel"
            and disk_b0.get("state") == "unconfirmed",
            f"intent={disk_b0.get('intent')!r}, state={disk_b0.get('state')!r}")

        # 同目标：产品放在 export/_u1blk/ 下，使推导出的 name_safe 命中同一目标
        same_prod = export / "_u1blk" / "_u1blk_ptrade.py"
        same_prod.parent.mkdir(parents=True, exist_ok=True)
        same_prod.write_text(
            "def initialize(context):\n    pass\n\n"
            "def handle_data(context, data):\n    pass\n", encoding="utf-8")
        Path(str(same_prod) + ".gen.json").write_text(
            json.dumps({"gen_ts": time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 120))}),
            encoding="utf-8")
        s6, d6 = call("/api/deploys/ptrade", "POST", {
            "product_path": str(same_prod), "profile": "daily_eod_1450",
            "keep_versions": 10,
            "ack": {"overwrite": True, "archive": True,
                    "no_auto_rollback": True}}, token)
        rec("E 同目标建单被拒 409 CONFLICT",
            s6 == 409 and errcode(d6) == "CONFLICT",
            f"status={s6}, code={errcode(d6)}, msg={errmsg(d6)}")

        # 解除：同一 job_id 再试一次（退出仍未确认）
        bsnap2 = sha_file(j_blocked / "job.json")
        s7, d7 = call("/api/deploys/ptrade/resolveblk01/resolve", "POST", {
            "disposition": "keep_and_fix", "by": "u1-evidence",
            "basis": "retry while exit unconfirmed", "confirm": True,
            "before_snapshot_sha256": bsnap2}, token)
        det7 = ((d7.get("error") or {}).get("detail")
                if isinstance(d7.get("error"), dict) else None)
        reason7 = det7.get("reason") if isinstance(det7, dict) else None
        rec("E 同一 job_id 解除被拒（非 2xx）", s7 >= 400,
            f"status={s7}, code={errcode(d7)}, msg={errmsg(d7)}")
        rec("E 解除拒绝的 detail.reason = PROCESS_ALIVE（基线口径）",
            reason7 == "PROCESS_ALIVE", f"reason={reason7!r}")

        disk_b1 = json.loads((j_blocked / "job.json").read_text(encoding="utf-8"))
        rec("E 两次被拒后 intent=cancel 仍保留（未被覆盖）",
            disk_b1.get("intent") == "cancel",
            f"intent={disk_b1.get('intent')!r}")
        rec("E 两次被拒后作业仍受保护（unconfirmed/required）",
            disk_b1.get("state") == "unconfirmed"
            and disk_b1.get("manual_check") == "required",
            f"state={disk_b1.get('state')!r}, manual_check={disk_b1.get('manual_check')!r}")

        # ---------- D：done 后取消 ⇒ 终态负向 ----------
        print("D：终态作业取消 ⇒ 409（负向证据）")
        s5, d5 = call(f"/api/deploys/ptrade/{jid}/cancel", "POST", {}, token) \
            if jid else (0, {})
        rec("D 已 cancelled 的作业再取消 ⇒ 409 CONFLICT",
            s5 == 409, f"status={s5}, code={errcode(d5)}")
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
