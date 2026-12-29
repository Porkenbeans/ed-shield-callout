"""Download only visual reference pictures to ignored runtime/, never ship meshes.

Optional authoring aid, not used by the app or offline model build. No artwork is
traced automatically, packed into Blender, copied into textures or redistributed.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT / "artwork/base-hulls/catalog.json").read_text(encoding="utf-8"))
OUTPUT = ROOT / "runtime/fleet-references"


def download(item):
    code, ship = item
    for field, extension in [("overview_image", "jpg"), ("anatomy_reference", "svg")]:
        if (OUTPUT / f"{code}.{extension}").exists():
            continue
        request = Request(ship[field], headers={"User-Agent": "EDShipMonitor-PrivateVisualReview/0.5"})
        with urlopen(request, timeout=30) as response:
            content = response.read(10_000_001)
        if len(content) > 10_000_000:
            raise ValueError("Reference image exceeds the review size limit")
        (OUTPUT / f"{code}.{extension}").write_bytes(content)
    return code


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        print("Reference pictures saved:", list(pool.map(download, CATALOG.items())), flush=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
        for code in CATALOG:
            page.goto((OUTPUT / f"{code}.svg").as_uri())
            page.evaluate("document.documentElement.style.cssText='stroke:#c6d8e6;background:#102030'")
            page.locator("svg").screenshot(path=str(OUTPUT / f"{code}-plan.png"))
        browser.close()
    print("SVG references rendered for visual inspection only.")


if __name__ == "__main__":
    main()
