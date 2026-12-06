#!/usr/bin/env python
"""批次 1：Web 静态保真截图与 GUI 并排对照（Playwright + Edge headless + Pillow）。

四态：empty / busy / error / drawer（智能体抽屉展开）；另取 ready 作为常规对照。
并排图：左侧 GUI 参考（批次 0 隔离截图），右侧 Web 同页同态。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

PAGES = [("browser", "数据浏览"), ("quality", "质量检查"), ("quarantine", "隔离区")]
STATES = ["empty", "busy", "error", "ready"]
VIEWPORT = {"width": 1320, "height": 820}
LABEL_H = 30


def _shoot(base_url: str, out: Path) -> dict:
    from playwright.sync_api import sync_playwright

    shots: dict[tuple[str, str], Path] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        for slug, _ in PAGES:
            for state in STATES:
                page.goto(f"{base_url}/{slug}?state={state}", wait_until="networkidle")
                path = out / f"web-{slug}-{state}.png"
                page.screenshot(path=str(path))
                shots[(slug, state)] = path
                print(f"{slug}/{state}: {path.name} ({path.stat().st_size} B)")
            page.goto(f"{base_url}/{slug}?state=ready&drawer=1", wait_until="networkidle")
            path = out / f"web-{slug}-drawer.png"
            page.screenshot(path=str(path))
            shots[(slug, "drawer")] = path
            print(f"{slug}/drawer: {path.name} ({path.stat().st_size} B)")
        browser.close()
    return shots


def _compose(gui: Path, web: Path, title: str, out: Path) -> None:
    left = Image.open(gui).convert("RGB")
    right = Image.open(web).convert("RGB")
    height = max(left.height, right.height)
    left = left.resize((int(left.width * height / left.height), height))
    right = right.resize((int(right.width * height / right.height), height))
    canvas = Image.new("RGB", (left.width + right.width + 24, height + LABEL_H), (13, 17, 23))
    canvas.paste(left, (0, LABEL_H))
    canvas.paste(right, (left.width + 24, LABEL_H))
    draw = ImageDraw.Draw(canvas)
    draw.text((8, 8), "GUI reference", fill=(139, 148, 158))
    draw.text((left.width + 32, 8), f"Web · {title}", fill=(47, 129, 247))
    canvas.save(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--gui-ref-dir", required=True)
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    gui_dir = Path(args.gui_ref_dir)

    shots = _shoot(args.base_url, out)
    for slug, label in PAGES:
        gui = gui_dir / f"gui-ref-{slug}.png"
        if not gui.exists():
            print(f"GU I reference missing: {gui}")
            continue
        for state in STATES + ["drawer"]:
            web = shots.get((slug, state))
            if web is None:
                continue
            target = out / f"side-by-side-{slug}-{state}.png"
            _compose(gui, web, f"{slug} - {state}", target)
            print(f"side-by-side {slug}/{state}: {target.name} ({target.stat().st_size} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
