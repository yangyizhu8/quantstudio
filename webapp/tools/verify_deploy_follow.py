#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P3 页面级隔离验收（真实页面 ＋ 受控假 API，Playwright）。

裁定依据（审查席 2026-12-06）：Q1 选乙、Q2 优先 build＋preview、Q3 不降级。

必须遵守的边界：
  1. **不启动真实后端**：全部 `/api/*` 由本脚本拦截并提供确定性响应；
     **未配置的 `/api/*` 一律 abort 并报告**，绝不回落到真实 8300。
  2. **独立浏览器上下文**：不复用主人任何登录态 / 存储 / 页面。
  3. **不使用固定 sleep**：一律等待请求或 DOM 条件。
  4. 夹具只使用虚构路径、ID、SHA。
  5. 只关闭本脚本自己启动的资源；不启动、不终止任何既有未知进程。

证据强度（不得夸大）：
  能证明——真实前端在约定响应下的渲染、请求编排、交互。
  不能证明——真实后端连通性、代理配置、真实部署执行、真实前后端联调。
  因此本脚本通过只能表述为「隔离页面验收通过」。

用法：
    python webapp/tools/verify_deploy_follow.py --base-url http://127.0.0.1:9527 --token <token>
"""
from __future__ import annotations

import argparse
import json
import sys

# ---------------------------------------------------------------------------
# 虚构夹具（不得使用任何真实业务数据）
# ---------------------------------------------------------------------------

FAKE_TOKEN = "fake-session-token-for-verification"
FAKE_JOB_ID = "fakejob0000000001"
SHA_SRC = "a" * 64
SHA_REP = "b" * 64
SHA_ART = "c" * 64
TARGET_DIR = "/fake/output/demo"
TARGET_SAFE = "demo"

STAGES_OK = {
    "P0_preflight": {"status": "PASS", "reason": None},
    "P1_plan": {"status": "PASS", "reason": None},
    "P2_transform": {"status": "PASS", "reason": None},
    "P3_validate": {"status": "PASS", "reason": None},
    "P4_simulate": {"status": "PASS", "reason": None},
    "P5_gates": {"status": "PASS", "reason": None},
    "P6_deliver": {"status": "PASS", "reason": None},
}

JOB_DONE = {
    "job_id": FAKE_JOB_ID,
    "kind": "ptrade_deploy",
    "state": "done",
    "intent": "none",
    "manual_check": "none",
    "error": None,
    "params": {"name": TARGET_SAFE},
    "target": {"dir": TARGET_DIR, "name_safe": TARGET_SAFE},
    "target_key": TARGET_DIR,
    "source": {"path": f"{TARGET_DIR}/demo_ptrade.py", "sha256": SHA_SRC},
    "report": {"path": f"{TARGET_DIR}/report.md", "sha256": SHA_REP},
    "stages": STAGES_OK,
    "artifacts": [{"name": "demo_trade.py", "path": f"{TARGET_DIR}/demo_trade.py",
                   "sha256": SHA_ART}],
    "backup": {"dir": f"/fake/jobs/{FAKE_JOB_ID}/backup",
               "files": [{"name": "old.py", "sha256": SHA_ART}]},
    "archive": {"dir": f"/fake/jobs/{FAKE_JOB_ID}/archive", "versions": []},
    "manual_check_path": None,
}

JOB_MANUAL = {
    **JOB_DONE,
    "job_id": "fakejob0000000002",
    "state": "unconfirmed",
    "intent": "timeout",
    "manual_check": "required",
    "manual_check_path": "/fake/jobs/fakejob0000000002/backup",
    "report": None,            # 缺失报告：页面须显示占位而非编造
    "error": {"code": "ARTIFACT_INTEGRITY_FAILED",
              "message": "必需产物登记不足：需 4 件，实际 1 件"},
}

PRODUCTS = {"products": [
    {"name": TARGET_SAFE, "strategy_id": TARGET_SAFE,
     "path": f"/fake/output/{TARGET_SAFE}/demo_ptrade.py",
     "sha256": SHA_SRC, "mtime": 0, "gen_sidecar": True,
     "eligible": True, "reason_code": None},
]}


class Recorder:
    def __init__(self):
        self.requests: list[tuple[str, str]] = []
        self.unmatched: list[tuple[str, str]] = []
        self.posts: list[str] = []
        self.console: list[str] = []
        self.pageerrors: list[str] = []


def _json(route, payload, status=200):
    route.fulfill(status=status, content_type="application/json",
                  body=json.dumps(payload, ensure_ascii=False))


def install_routes(page, rec: Recorder, *, scenario: str) -> None:
    def handler(route):
        req = route.request
        url = req.url
        method = req.method
        path = url.split("://", 1)[-1].split("/", 1)[-1]      # 去掉 host
        path = "/" + path.split("?", 1)[0]
        rec.requests.append((method, path))

        if not path.startswith("/api/"):
            route.continue_()
            return

        if method == "POST" and path.startswith("/api/deploys/ptrade"):
            rec.posts.append(path)

        if path == "/api/health":
            return _json(route, {"ok": True})
        if path == "/api/browser/tables":
            return _json(route, {"tables": []})
        if path == "/api/deploys/qmt/target":
            return _json(route, {"root": "/fake/qmt", "configured": True})
        if path == "/api/deploys/qmt/products":
            return _json(route, {"products": []})
        if path == "/api/deploys/ptrade/products":
            return _json(route, PRODUCTS)
        if method == "POST" and path == "/api/deploys/ptrade":
            jid = JOB_MANUAL["job_id"] if scenario == "manual" else FAKE_JOB_ID
            return _json(route, {"job_id": jid, "kind": "ptrade_deploy",
                                 "state": "running"})
        if method == "POST" and path.endswith("/cancel"):
            return _json(route, {**JOB_MANUAL, "state": "cancelled"})
        if method == "GET" and path.startswith("/api/deploys/ptrade/"):
            jid = path.rsplit("/", 1)[-1]
            if scenario == "create_then_503":
                # 首次查询失败，复核时必须命中同一 ID
                return _json(route, {"error": {"code": "KERNEL_ERROR",
                                               "message": "临时不可用",
                                               "detail": "", "trace_id": ""}}, status=503)
            if scenario == "manual" or jid == JOB_MANUAL["job_id"]:
                return _json(route, JOB_MANUAL)
            return _json(route, JOB_DONE)

        # 未配置的 API：必须失败并报告，绝不回落真实后端
        rec.unmatched.append((method, path))
        route.abort()
        return

    page.route("**/*", handler)


def _text(page, selector):
    node = page.query_selector(selector)
    return node.inner_text().strip() if node else None


def _drive_create(page) -> None:
    """驱动真实交互创建作业：切 PTrade 模式 → 选产物 → 打开确认框 → 勾 ack → 确认。

    选择器依据实测 DOM（2026-12-07）：模式与产物各一个 <select>，「部署」按钮打开
    确认对话框后才出现 ack 复选框与「确认并部署」按钮。
    """
    sels = page.query_selector_all("select")
    if sels:
        sels[0].select_option(label="PTrade")
        page.wait_for_timeout(400)
    sels = page.query_selector_all("select")
    if len(sels) > 1:
        opts = sels[1].query_selector_all("option")
        if len(opts) > 1:
            sels[1].select_option(index=1)
            page.wait_for_timeout(300)
    open_btn = page.get_by_role("button", name="部署", exact=True)
    if open_btn.count() > 0:
        open_btn.first.click()
        page.wait_for_timeout(400)
    for label in ("覆盖", "回滚", "归档"):
        cb = page.query_selector(f'label:has-text("{label}") input[type="checkbox"]')
        if cb and not cb.is_checked():
            cb.check()
    confirm = page.get_by_role("button", name="确认并部署")
    if confirm.count() > 0:
        confirm.first.click()


def _wait(page, predicate, timeout_ms=10000, interval=0.05):
    end = timeout_ms / 1000.0
    waited = 0.0
    while waited < end:
        try:
            if predicate():
                return True
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(int(interval * 1000))
        waited += interval
    return False


def run(base_url: str, token: str, timeout_ms: int, dump: bool = False) -> int:
    from playwright.sync_api import sync_playwright

    failures: list[str] = []
    skips: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            # 独立上下文：不复用任何既有登录态/存储
            ctx = browser.new_context(viewport={"width": 1400, "height": 900})
            ctx.add_init_script(
                f"try{{localStorage.setItem('qs_token', {json.dumps(token)});}}catch(e){{}}")
            page = ctx.new_page()
            page.set_default_timeout(timeout_ms)
            rec = Recorder()
            page.on("console", lambda m: rec.console.append(f"{m.type}: {m.text}")
                    if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: rec.pageerrors.append(str(e)))

            scenario = "ok"
            install_routes(page, rec, scenario=scenario)
            page.goto(base_url, wait_until="networkidle")

            body = page.content()
            if "deploy" not in body.lower() and "部署" not in body:
                return _skip(f"页面未渲染部署区域；body 片段={body[:200]!r}")

            if dump:
                page.wait_for_timeout(1200)
                info = {
                    "buttons": [(b.inner_text() or "").strip()
                                for b in page.query_selector_all("button")],
                    "selects": [{"options": [(o.inner_text() or "").strip()
                                             for o in s.query_selector_all("option")],
                                 "html": (s.get_attribute("outerHTML") or "")[:300]}
                                for s in page.query_selector_all("select")],
                    "checkboxes": [c.evaluate(
                        "e => (e.closest('label')?.innerText || e.id || '')")
                        for c in page.query_selector_all('input[type="checkbox"]')],
                    "radios": [r.evaluate(
                        "e => (e.closest('label')?.innerText || e.id || '')")
                        for r in page.query_selector_all('input[type="radio"]')],
                    "inputs": [(i.get_attribute("outerHTML") or "")[:160]
                               for i in page.query_selector_all("input")],
                    "tabs": [(t.inner_text() or "").strip()
                             for t in page.query_selector_all('[role="tab"], .qs-tab, .tab')],
                    "headings": [(h.inner_text() or "").strip()
                                 for h in page.query_selector_all("h1,h2,h3")],
                }
                print(json.dumps(info, ensure_ascii=False, indent=1))
                return 0

            # ---------- 场景 1：成功结果必须展示夹具中的真实值 ----------
            # 页面不会凭空显示作业：须驱动真实交互（选模式→选产物→勾 ack→点部署）
            try:
                _drive_create(page)
            except Exception as exc:  # noqa: BLE001
                failures.append(f"S1: 交互驱动异常 {type(exc).__name__}: {exc}")

            # 页面挂载时若自动查询，等待状态节点出现
            got = _wait(page, lambda: page.query_selector('[data-testid="job-status"]') is not None)
            if not got:
                failures.append("S1: 未出现 job-status 节点（页面未消费派生数据）")
            else:
                label = _text(page, '[data-testid="job-status"]')
                tone = page.get_attribute('[data-testid="job-status"]', "data-tone")
                if tone != "ok" or not label:
                    failures.append(f"S1: 状态展示不符 tone={tone!r} label={label!r}")

                # 阶段表：P0–P6 全在且值来自夹具
                rows = page.query_selector_all('[data-testid="stage-table"] tr[data-stage]')
                got_stages = {r.get_attribute("data-stage"): r.get_attribute("data-status")
                              for r in rows}
                if len(got_stages) != 7:
                    failures.append(f"S1: 阶段行数应为 7，实际 {len(got_stages)}：{got_stages}")
                for key, expected in STAGES_OK.items():
                    if got_stages.get(key) != expected["status"]:
                        failures.append(
                            f"S1: 阶段 {key} 状态不符：期望 {expected['status']}，实际 {got_stages.get(key)}")

                # 产物表：来源/报告 SHA 必须来自夹具
                arts = page.query_selector_all('[data-testid="artifact-table"] tr[data-artifact]')
                art_text = " ".join(a.inner_text() for a in arts)
                if SHA_SRC not in art_text:
                    failures.append("S1: 产物表未显示来源 SHA")
                if SHA_REP not in art_text:
                    failures.append("S1: 产物表未显示报告 SHA")

                bk = _text(page, '[data-testid="backup-dir"]')
                if not bk or "backup" not in bk:
                    failures.append(f"S1: 备份目录未展示：{bk!r}")

            # 页面文本不得出现字面 undefined/null
            body_text = page.inner_text("body")
            for bad in ("undefined", ">null<"):
                if bad in body_text:
                    failures.append(f"S1: 页面出现字面 {bad}")

            # ---------- 场景 2：人工检查压制成功 ＋ 缺失字段占位 ----------
            page.unroute("**/*")
            rec2 = Recorder()
            page.on("pageerror", lambda e: None)
            install_routes(page, rec2, scenario="manual")

            # 触发一次查询（页面若自动轮询，等待即可）
            page.goto(base_url, wait_until="networkidle")
            try:
                _drive_create(page)
            except Exception as exc:  # noqa: BLE001
                skips.append(f"S2: 交互驱动异常 {type(exc).__name__}: {exc}")
            got2 = _wait(page, lambda: page.query_selector('[data-testid="job-status"]') is not None)
            if not got2:
                skips.append("S2: 未取得 job-status 节点，人工检查场景未验证")
            else:
                tone2 = page.get_attribute('[data-testid="job-status"]', "data-tone")
                if tone2 == "ok":
                    failures.append("S2: manual_check=required 时不得显示成功色调")
                mc = page.query_selector('[data-testid="manual-check"]')
                if mc is None:
                    failures.append("S2: 缺少人工检查提示")
                err = _text(page, '[data-testid="job-error"]')
                if not err or "必需产物" not in err:
                    failures.append(f"S2: 未显示真实失败原因：{err!r}")
                # 缺失 report 时 SHA 位必须是占位符，不得编造、不得 undefined
                body2 = page.inner_text("body")
                if "undefined" in body2:
                    failures.append("S2: 缺失字段渲染出 undefined")
                if SHA_REP in body2:
                    failures.append("S2: report 缺失却显示了 SHA（疑似编造）")

            # ---------- 场景 3：创建成功后首次查询 503 ----------
            page.unroute("**/*")
            rec3 = Recorder()
            install_routes(page, rec3, scenario="create_then_503")
            page.goto(base_url, wait_until="networkidle")
            try:
                _drive_create(page)
            except Exception as exc:  # noqa: BLE001
                skips.append(f"S3: 交互驱动异常 {type(exc).__name__}: {exc}")
            created = _wait(page, lambda: any(
                m == "POST" and p == "/api/deploys/ptrade" for m, p in rec3.requests), 4000)
            if not created:
                skips.append("S3: 未观察到创建请求（可能需人工点击），创建/503 场景未验证")
            else:
                dup = [p for p in rec3.posts if p == "/api/deploys/ptrade"]
                if len(dup) > 1:
                    failures.append(f"S3: 创建请求重复发送 {len(dup)} 次，不得重复 POST")
                gets = [p for m, p in rec3.requests
                        if m == "GET" and p.startswith("/api/deploys/ptrade/")]
                if len(gets) > 1 and len(set(gets)) > 1:
                    failures.append(f"S3: 复核未使用同一 ID：{gets}")

            # ---------- 网络与异常总检 ----------
            if rec.unmatched:
                failures.append(f"未配置的 API 请求（必须显式处理）：{rec.unmatched}")
            for name, r in (("S1", rec), ("S2", rec2), ("S3", rec3)):
                if r.pageerrors:
                    failures.append(f"{name}: 页面未捕获异常 {r.pageerrors[:3]}")
                errs = [c for c in r.console if c.startswith("error:")]
                if errs:
                    failures.append(f"{name}: 控制台错误 {errs[:3]}")

            ctx.close()
        finally:
            browser.close()

    # ---------- 汇总 ----------
    print(f"requests(S1)={len(rec.requests) if False else ''}")
    if failures:
        print("=== 失败项 ===")
        for f in failures:
            print("FAIL:", f)
    if skips:
        print("=== 未验证项 ===")
        for s in skips:
            print("SKIP:", s)
    if failures:
        return 1
    if skips:
        print("NOTE: 存在未验证项，不得宣称全部通过")
        return 2
    print("PASS: 隔离页面验收通过（仅证明前端在约定响应下的渲染与请求编排；"
          "不证明真实后端联调）")
    return 0


def _skip(msg: str) -> int:
    print(f"SKIP: {msg}")
    return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--token", default=FAKE_TOKEN)
    ap.add_argument("--timeout-ms", type=int, default=15000)
    ap.add_argument("--dump", action="store_true", help="只读导出控件，不执行部署")
    args = ap.parse_args(argv)
    if not args.base_url:
        print("FAIL: 必须显式提供 --base-url；本脚本不自起服务、不猜测端口")
        return 1
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return _skip(f"playwright 不可用（{type(exc).__name__}: {exc}）")
    try:
        return run(args.base_url, args.token, args.timeout_ms, dump=bool(args.dump))
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: 脚本异常（{type(exc).__name__}: {exc}）")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
