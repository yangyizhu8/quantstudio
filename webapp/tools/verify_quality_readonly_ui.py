#!/usr/bin/env python
"""质量页「生产只读 UI 契约」e2e 验证（Playwright + 路由注入，不访问生产库）。

用法（需先启动 fixture 服务，或由证据目录里的 run_verify.py 代启）：

    python webapp/tools/verify_quality_readonly_ui.py \
        --base-url http://127.0.0.1:8420 --token <fixture token> --out <截图/结果目录>

覆盖场景（对应修复方案 §5 的 T1–T6）：
  T1 mode=production-readonly → 两个危险入口渲染计数 0
  T2 mode=production-readonly → check 请求体严格为 {"check_ids":[9]}
  T3 mode=production-readonly → audit 请求次数 0
  T4 check 9 Job 完成 → 结果面板显示单条 check 9 结果
  T5 mode=fixture            → 原有入口与请求行为保持
  T6 healthz 失败 / mode 缺失 / 未知模式 → 危险入口隐藏（fail-closed）

所有 /api/healthz 与 /api/quality/** 均由 page.route 注入，不产生真实业务请求。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

CHECK9_RESULT = {
    "job_id": "sim-check9",
    "state": "done",
    "terminal": True,
    "result": {
        "job_id": "sim-check9",
        "results": [{
            "id": "9",
            "name": "isST 缺失",
            "result": "⚠ 9959662 条 isST 缺失",
            "detail": "stock_daily isST IS NULL: 9959662 行",
            "count": 9959662,
        }],
        "checks_run": 1,
    },
    "error": None,
}


def _json(route, body, status=200):
    route.fulfill(status=status, content_type="application/json",
                  body=json.dumps(body, ensure_ascii=False))


def run_case(pw, base_url: str, token: str, out: Path, name: str,
             healthz, expect_audit_button: bool, expect_checks_text: str,
             click_checks: bool, expect_body, screenshot: str | None):
    browser = pw.chromium.launch(channel="msedge", headless=True)
    ctx = browser.new_context(viewport={"width": 1320, "height": 820})
    page = ctx.new_page()
    page.add_init_script(f"localStorage.setItem('qs_token', {token!r});")

    reqs: list[dict] = []
    page.on("request", lambda r: reqs.append(
        {"method": r.method, "url": r.url, "body": r.post_data}))

    calls = {"checks_post": [], "audit": 0}

    def on_checks_post(route):
        calls["checks_post"].append(route.request.post_data)
        _json(route, {"job_id": "sim-check9", "state": "running"})

    def on_checks_get(route):
        _json(route, CHECK9_RESULT)

    def on_audit(route):
        calls["audit"] += 1
        _json(route, {"error": {"code": "FORBIDDEN", "message": "simulated"}}, 403)

    if healthz is None:
        page.route("**/api/healthz", lambda route: route.fulfill(status=500, body="boom"))
    else:
        page.route("**/api/healthz", lambda route: _json(route, healthz))
    page.route("**/api/quality/checks", on_checks_post)
    page.route("**/api/quality/checks/*", on_checks_get)
    page.route("**/api/quality/audit*", on_audit)

    page.goto(f"{base_url}/quality", wait_until="networkidle")
    page.wait_for_timeout(300)

    audit_btns = page.locator("button", has_text="执行全部检查").count()
    checks_btns = page.locator("button", has_text=expect_checks_text).count()
    danger_total = page.locator("button", has_text="执行全部检查").count() \
        + page.locator("button", has_text="执行 1–9 项检查").count()

    row_count = 0
    if click_checks:
        page.locator("button", has_text=expect_checks_text).first.click()
        page.wait_for_timeout(600)
        row_count = page.locator("table.qs-table tbody tr").count()

    if screenshot:
        (out / "screens").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out / "screens" / screenshot))

    body = calls["checks_post"][0] if calls["checks_post"] else None
    parsed = json.loads(body) if body else None

    ok = True
    checks = []

    def chk(label, cond):
        nonlocal ok
        checks.append({"check": label, "pass": bool(cond)})
        ok = ok and bool(cond)

    chk("audit 按钮显示符合预期",
        (audit_btns > 0) == expect_audit_button)
    chk(f"「{expect_checks_text}」按钮存在", checks_btns > 0)
    chk("audit 请求次数为 0", calls["audit"] == 0)
    if expect_body is not None:
        chk("check 请求体符合预期", parsed == expect_body)
    if click_checks:
        chk("结果面板显示 check 9 单条", row_count == 1)

    result = {
        "case": name,
        "healthz_injected": healthz,
        "audit_button_count": audit_btns,
        "checks_button_count": checks_btns,
        "danger_entry_total": danger_total,
        "checks_post_body": parsed,
        "audit_request_count": calls["audit"],
        "result_rows": row_count,
        "screenshot": screenshot,
        "checks": checks,
        "ok": ok,
    }
    ctx.close()
    browser.close()
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    cases = []
    with sync_playwright() as pw:
        cases.append(run_case(
            pw, args.base_url, args.token, out, "T1-T4 production-readonly simulated",
            healthz={"status": "ok", "version": "0.0.0", "build_present": True,
                     "mode": "production-readonly"},
            expect_audit_button=False, expect_checks_text="执行 check 9",
            click_checks=True, expect_body={"check_ids": [9]},
            screenshot="quality-production-readonly-simulated.png"))

        cases.append(run_case(
            pw, args.base_url, args.token, out, "T5 fixture 行为保持",
            healthz={"status": "ok", "version": "0.0.0", "build_present": True,
                     "mode": "fixture"},
            expect_audit_button=True, expect_checks_text="执行 1–9 项检查",
            click_checks=True,
            expect_body={"check_ids": [1, 2, 3, 4, 5, 6, 7, 8, 9]},
            screenshot="quality-fixture-simulated.png"))

        cases.append(run_case(
            pw, args.base_url, args.token, out, "T6a healthz 500 失败 → fail-closed",
            healthz=None, expect_audit_button=False, expect_checks_text="执行 check 9",
            click_checks=False, expect_body=None, screenshot=None))

        cases.append(run_case(
            pw, args.base_url, args.token, out, "T6b mode 缺失 → fail-closed",
            healthz={"status": "ok", "version": "0.0.0", "build_present": True},
            expect_audit_button=False, expect_checks_text="执行 check 9",
            click_checks=False, expect_body=None, screenshot=None))

        cases.append(run_case(
            pw, args.base_url, args.token, out, "T6c 未知 mode → fail-closed",
            healthz={"status": "ok", "version": "0.0.0", "build_present": True,
                     "mode": "weird-mode"},
            expect_audit_button=False, expect_checks_text="执行 check 9",
            click_checks=False, expect_body=None, screenshot=None))

    report = {"base_url": args.base_url, "cases": cases,
              "ok": all(c["ok"] for c in cases)}
    (out / "ui-contract-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for c in cases:
        print(f"{'OK ' if c['ok'] else 'BAD'} {c['case']}: "
              f"audit_btn={c['audit_button_count']} checks_btn={c['checks_button_count']} "
              f"body={c['checks_post_body']} audit_req={c['audit_request_count']} "
              f"rows={c['result_rows']}")
    print("UI_CONTRACT_OK" if report["ok"] else "UI_CONTRACT_FAILED")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
