#!/usr/bin/env python
"""批次 4：三页真实接入截图（Playwright + Edge headless，隔离 fixture）。"""
from __future__ import annotations

import argparse
from pathlib import Path

VIEWPORT = {"width": 1320, "height": 820}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        page.add_init_script(
            f"localStorage.setItem('qs_token', {args.token!r});")

        page.goto(f"{args.base_url}/browser", wait_until="networkidle")
        page.get_by_text("stock_daily", exact=True).click()
        page.wait_for_timeout(600)
        path = out / "integration-browser.png"
        page.screenshot(path=str(path))
        print("browser:", path.name, path.stat().st_size)

        page.goto(f"{args.base_url}/quality", wait_until="networkidle")
        page.get_by_role("button", name="▶ 执行全部检查").click()
        page.wait_for_function(
            "() => document.body.innerText.includes('执行') && "
            "!document.body.innerText.includes('审计作业运行中')",
            timeout=90000)
        page.wait_for_timeout(400)
        path = out / "integration-quality.png"
        page.screenshot(path=str(path))
        print("quality:", path.name, path.stat().st_size)

        page.goto(f"{args.base_url}/quarantine", wait_until="networkidle")
        page.wait_for_timeout(500)
        path = out / "integration-quarantine.png"
        page.screenshot(path=str(path))
        print("quarantine:", path.name, path.stat().st_size)

        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
