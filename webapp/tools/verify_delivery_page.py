#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""交付校验页（/delivery）页面级验证（Playwright，受控假 API）。

边界（与 P4-IMPL-PLAN v2 一致）：
  1. **不启动真实后端**：全部 `/api/*` 由本脚本拦截；**未配置的 API 一律 abort 并报告**，
     绝不回落到真实 8300。
  2. **独立浏览器上下文**：不复用任何既有登录态／存储。
  3. **不使用固定 sleep**：等请求或 DOM 条件。
  4. 夹具只用虚构路径、ID、SHA。
  5. 只关闭本脚本自己启动的资源。

证据强度：只能证明「真实页面在约定响应下的渲染与请求编排」；
**不证明**真实后端连通性、真实交付包校验结果。

用法：
    python webapp/tools/verify_delivery_page.py --base-url http://127.0.0.1:9527
"""
from __future__ import annotations

import argparse
import json
import sys

FAKE_TOKEN = "fake-session-token"
FAKE_JOB_ID = "dv20261207120000abcdef"
SHA_REPORT = "c" * 64

INFO_OK = {"verify_available": True, "reason_code": None, "trusted_root_count": 2,
           "jobs_namespace": "delivery_verify", "write_lock_dir_present": False,
           "production_readonly_ok": True}
INFO_NO_ROOTS = {"verify_available": False, "reason_code": "ROOTS_NOT_CONFIGURED",
                 "trusted_root_count": 0, "jobs_namespace": "delivery_verify",
                 "write_lock_dir_present": False, "production_readonly_ok": True}

JOB_RUNNING = {"job_id": FAKE_JOB_ID, "kind": "delivery_verify", "state": "running",
               "requested_dir": "/fake/trusted/pkg", "package_dir": "/fake/trusted/pkg",
               "created_at": "2026-12-07T12:00:00", "finished_at": None,
               "exit_code": None, "error": None}

JOB_DONE = {**JOB_RUNNING, "state": "done", "exit_code": 0,
            "finished_at": "2026-12-07T12:00:05"}

REPORT = {"ok": True,
          "db": {"tables": 3, "readings": 12},
          "schema": {"state": "ok"},
          "manifest": {"version": 1},
          "integrity": {"ok": True},
          "token": "SHOULD-NOT-APPEAR"}


class Recorder:
    def __init__(self):
        self.requests: list[tuple[str, str]] = []
        self.unmatched: list[tuple[str, str]] = []
        self.console: list[str] = []
        self.pageerrors: list[str] = []


def _json(route, payload, status=200):
    route.fulfill(status=status, content_type="application/json",
                  body=json.dumps(payload, ensure_ascii=False))


def install_routes(page, rec: Recorder, *, scenario: str) -> None:
    def handler(route):
        req = route.request
        path = "/" + req.url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0]
        method = req.method
        rec.requests.append((method, path))
        if not path.startswith("/api/"):
            route.continue_()
            return

        if path == "/api/deliveries/info":
            return _json(route, INFO_NO_ROOTS if scenario == "no_roots" else INFO_OK)
        if method == "POST" and path == "/api/deliveries/verify":
            return _json(route, JOB_RUNNING)
        if method == "POST" and path.endswith("/cancel"):
            return _json(route, {**JOB_RUNNING, "state": "cancelled",
                                 "exit_confirmed": True})
        if method == "GET" and path.endswith("/report"):
            return _json(route, REPORT)
        if method == "GET" and path.startswith("/api/deliveries/"):
            state = JOB_DONE if scenario == "done" else JOB_RUNNING
            return _json(route, state)
        if path in ("/api/health", "/api/browser/tables",
                    "/api/deploys/qmt/products", "/api/deploys/qmt/target"):
            return _json(route, {"tables": [], "products": [], "ok": True})

        rec.unmatched.append((method, path))
        route.abort()

    page.route("**/*", handler)


def _text(page, sel):
    node = page.query_selector(sel)
    return node.inner_text().strip() if node else None


def _wait(page, pred, timeout_ms=10000, step=0.05):
    waited = 0.0
    while waited < timeout_ms / 1000.0:
        try:
            if pred():
                return True
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(int(step * 1000))
        waited += step
    return False


def run(base_url: str, token: str, timeout_ms: int) -> int:
    from playwright.sync_api import sync_playwright

    failures: list[str] = []
    skips: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1400, "height": 900})
            ctx.add_init_script(
                f"try{{localStorage.setItem('qs_token', {json.dumps(token)});}}catch(e){{}}")
            page = ctx.new_page()
            page.set_default_timeout(timeout_ms)
            rec = Recorder()
            page.on("console", lambda m: rec.console.append(f"{m.type}: {m.text}")
                    if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: rec.pageerrors.append(str(e)))

            # ---------- 场景 1：正常可用 + 发起校验 + 读数展示 ----------
            install_routes(page, rec, scenario="done")
            page.goto(base_url.rstrip("/") + "/delivery", wait_until="networkidle")

            if not _wait(page, lambda: page.query_selector('[data-testid="verify-available"]')):
                failures.append("S1: 未渲染 verify-available 节点")
            else:
                txt = _text(page, '[data-testid="verify-available"]')
                if "是" not in (txt or ""):
                    failures.append(f"S1: 可用状态未显示为是：{txt!r}")

            if page.query_selector('[data-testid="roots-hint"]'):
                failures.append("S1: 可信根已配置却显示了未配置提示")

            # 发起校验（真实交互）
            box = page.query_selector('[data-testid="package-dir"]')
            btn = page.query_selector('[data-testid="verify-btn"]')
            if box is None or btn is None:
                failures.append("S1: 缺少输入框或校验按钮")
            else:
                box.fill("/fake/trusted/pkg")
                btn.click()
                if not _wait(page, lambda: page.query_selector('[data-testid="job-id"]')):
                    failures.append("S1: 发起校验后未出现作业节点")
                else:
                    jid = _text(page, '[data-testid="job-id"]')
                    if jid != FAKE_JOB_ID:
                        failures.append(f"S1: 作业 ID 不符：{jid!r}")
                    # POST /verify 是「接收」不是「判定」：响应必须是 running、不得显示成功
                    tone = page.get_attribute('[data-testid="job-state"]', "data-tone")
                    if tone != "idle":
                        failures.append(
                            f"S1: 接收后应为 idle（不得提前显示成功），实际 {tone!r}")

                    # 刷新取报告
                    rb = page.query_selector('[data-testid="refresh-btn"]')
                    if rb:
                        rb.click()
                        if not _wait(page, lambda: page.query_selector(
                                '[data-testid="reading-table"]')):
                            failures.append("S1: 刷新后未出现读数表")
                        else:
                            cells = " ".join(
                                tr.inner_text() for tr in page.query_selector_all(
                                    '[data-testid="reading-table"] tr[data-reading]'))
                            if "3" not in cells:
                                failures.append(f"S1: 读数未展示 db.tables：{cells!r}")
                            if "—" not in cells:
                                skips.append("S1: 未观察到占位符（夹具字段齐备，属正常）")
                            # 刷新拿到终态后，才允许显示成功
                            tone2 = page.get_attribute('[data-testid="job-state"]',
                                                       "data-tone")
                            if tone2 != "ok":
                                failures.append(
                                    f"S1: 终态刷新后 tone 应为 ok，实际 {tone2!r}")

            body = page.inner_text("body")
            if "undefined" in body:
                failures.append("S1: 页面出现字面 undefined")
            if "SHOULD-NOT-APPEAR" in body:
                failures.append("S1: 敏感字段未被遮蔽却渲染到页面")

            # ---------- 场景 2：可信根未配置 ⇒ 入口禁用 ----------
            page.unroute("**/*")
            rec2 = Recorder()
            install_routes(page, rec2, scenario="no_roots")
            page.goto(base_url.rstrip("/") + "/delivery", wait_until="networkidle")
            if not _wait(page, lambda: page.query_selector('[data-testid="roots-hint"]')):
                failures.append("S2: 未配置时未显示提示")
            btn2 = page.query_selector('[data-testid="verify-btn"]')
            if btn2 is not None:
                if btn2.is_enabled():
                    failures.append("S2: 未配置可信根时校验按钮仍可点")
            box2 = page.query_selector('[data-testid="package-dir"]')
            if box2 is not None and box2.is_enabled():
                failures.append("S2: 未配置可信根时输入框仍可编辑")

            for name, r in (("S1", rec), ("S2", rec2)):
                if r.unmatched:
                    failures.append(f"{name}: 未配置的 API 请求 {r.unmatched}")
                if r.pageerrors:
                    failures.append(f"{name}: 页面未捕获异常 {r.pageerrors[:2]}")
                errs = [c for c in r.console if c.startswith("error:")]
                if errs:
                    failures.append(f"{name}: 控制台错误 {errs[:2]}")

            ctx.close()
        finally:
            browser.close()

    if failures:
        print("=== 失败项 ===")
        for f in failures:
            print("FAIL:", f)
    if skips:
        for s in skips:
            print("SKIP:", s)
    if failures:
        return 1
    print("PASS: 交付校验页隔离验收通过（仅证明前端在约定响应下的渲染与请求编排；"
          "不证明真实后端联调）")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--token", default=FAKE_TOKEN)
    ap.add_argument("--timeout-ms", type=int, default=15000)
    args = ap.parse_args(argv)
    if not args.base_url:
        print("FAIL: 必须显式提供 --base-url；本脚本不自起服务、不猜测端口")
        return 1
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print(f"SKIP: playwright 不可用（{type(exc).__name__}: {exc}）")
        return 2
    try:
        return run(args.base_url, args.token, args.timeout_ms)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: 脚本异常（{type(exc).__name__}: {exc}）")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
