#!/usr/bin/env python
"""M0-10 视觉终验：按状态抓取三页并与 GUI 参考并排。"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

VIEWPORT = {"width": 1320, "height": 820}


def _compose(gui: Path, web: Path, title: str, out: Path) -> None:
    left = Image.open(gui).convert("RGB")
    right = Image.open(web).convert("RGB")
    height = max(left.height, right.height)
    left = left.resize((int(left.width * height / left.height), height))
    right = right.resize((int(right.width * height / right.height), height))
    canvas = Image.new("RGB", (left.width + right.width + 24, height + 30), (13, 17, 23))
    canvas.paste(left, (0, 30))
    canvas.paste(right, (left.width + 24, 30))
    draw = ImageDraw.Draw(canvas)
    draw.text((8, 8), "GUI reference", fill=(139, 148, 158))
    draw.text((left.width + 32, 8), f"Web - {title}", fill=(47, 129, 247))
    canvas.save(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--gui-ref-dir", required=True)
    parser.add_argument("--run-audit", action="store_true")
    parser.add_argument("--drawer", action="store_true")
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    gui_dir = Path(args.gui_ref_dir)
    pages = ["browser", "quality", "quarantine"]

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport=VIEWPORT)
        page.add_init_script(f"localStorage.setItem('qs_token', {args.token!r});")
        for slug in pages:
            url = f"{args.base_url}/{slug}"
            if args.drawer:
                url += "?drawer=1"
            page.goto(url, wait_until="networkidle")
            if args.run_audit and slug == "quality":
                page.get_by_role("button", name="▶ 执行全部检查").click()
                page.wait_for_function(
                    "() => document.body.innerText.includes('执行') && "
                    "!document.body.innerText.includes('审计作业运行中')", timeout=90000)
            page.wait_for_timeout(600)
            shot = out / f"web-{slug}-{args.label}{'-drawer' if args.drawer else ''}.png"
            page.screenshot(path=str(shot))
            gui = gui_dir / f"gui-ref-{slug}.png"
            comp = out / f"m010-{slug}-{args.label}{'-drawer' if args.drawer else ''}.png"
            if gui.exists():
                _compose(gui, shot, f"{slug} - {args.label}", comp)
            print(f"{slug}: {shot.name} -> {comp.name}")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
