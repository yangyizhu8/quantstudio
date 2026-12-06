#!/usr/bin/env python
"""批次 4 补项 e2e：CSV 导出（前端生成下载）与隔离区表/状态筛选。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"csv": {}, "filters": {}}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1320, "height": 820})
        page.add_init_script(f"localStorage.setItem('qs_token', {args.token!r});")

        page.goto(f"{args.base_url}/browser", wait_until="networkidle")
        page.get_by_text("stock_daily", exact=True).click()
        page.wait_for_selector("table.qs-table tbody tr", timeout=30000)
        rows = page.locator("table.qs-table tbody tr").count()
        headers = page.locator("table.qs-table thead th").all_inner_texts()

        with page.expect_download() as dl_info:
            page.get_by_role("button", name="导出 CSV").click()
        download = dl_info.value
        csv_path = out / "query_result.csv"
        download.save_as(str(csv_path))
        text = csv_path.read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if ln.strip()]
        report["csv"] = {
            "filename": download.suggested_filename,
            "rows_in_table": rows,
            "csv_lines": len(lines),
            "header": lines[0],
            "ok": lines[0] == ",".join(headers) and len(lines) == rows + 1,
        }

        page.goto(f"{args.base_url}/quarantine", wait_until="networkidle")
        page.wait_for_selector("text=统计:", timeout=30000)
        page.select_option("select.qs-select >> nth=0", label="stock_daily（1）")
        page.wait_for_timeout(500)
        rows_table = page.locator("table.qs-table tbody tr").count()
        page.select_option("select.qs-select >> nth=1", value="fixed")
        page.wait_for_timeout(500)
        fixed_rows = page.locator("table.qs-table tbody tr").count()
        empty_hint = page.locator("text=无隔离记录").count()
        report["filters"] = {
            "by_table_rows": rows_table,
            "fixed_rows": fixed_rows,
            "empty_hint": empty_hint,
            "ok": rows_table == 1 and fixed_rows == 0 and empty_hint >= 1,
        }
        polls: list[str] = []
        page.on("request", lambda req: polls.append(req.url))
        page.goto(f"{args.base_url}/quality", wait_until="networkidle")
        page.get_by_role("button", name="执行 1–9 项检查").click()
        page.wait_for_selector("text=逐项检查结果（1–9）", timeout=90000)
        page.wait_for_timeout(400)
        check_rows = page.locator("table.qs-table tbody tr").count()
        body_text = page.inner_text("body")
        polled_checks = any("/api/quality/checks/" in u for u in polls)
        report["checks_ui"] = {
            "rows": check_rows,
            "has_pass_or_warn": any(mark in body_text for mark in ("✅", "⚠", "❌")),
            "polled_checks_endpoint": polled_checks,
            "ok": (check_rows == 9
                   and any(mark in body_text for mark in ("✅", "⚠", "❌"))
                   and polled_checks),
        }
        page.screenshot(path=str(out / "integration-quality-checks.png"))
        browser.close()

    report["ok"] = (report["csv"]["ok"] and report["filters"]["ok"]
                    and report.get("checks_ui", {}).get("ok", False))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
