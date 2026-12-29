"""Exercise the real local UI in Edge at desktop dimensions; saves test captures."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=Path)
    parser.add_argument("--output", type=Path, default=Path("runtime/ui-test"))
    parser.add_argument("--live", action="store_true", help="also verify real read-only telemetry")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    session = json.loads(args.session.read_text(encoding="utf-8"))
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1420, "height": 940}, device_scale_factor=1)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda event: errors.append(event.text) if event.type == "error" else None)
        page.goto(session["url"])
        page.get_by_role("button", name="Demo flight", exact=True).click()
        page.wait_for_function("() => window.shipMonitorView?.diagnostics().validTelemetry === true", timeout=15000)
        page.get_by_role("button", name="Auto-rotate", exact=True).click()
        assert page.get_by_role("button", name="Auto-rotate", exact=True).get_attribute("aria-pressed") == "false"
        page.get_by_role("button", name="Wireframe", exact=True).click()
        assert page.evaluate("window.shipMonitorView.diagnostics().wireframe")
        page.get_by_role("button", name="Wireframe", exact=True).click()
        page.get_by_role("button", name="Reset camera", exact=True).click()
        page.wait_for_function("() => document.querySelector('#toast').hidden")
        page.screenshot(path=str(args.output / "demo-desktop.png"), full_page=True)
        assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
        page.get_by_role("button", name="View all events", exact=True).click()
        assert page.locator("#events-page").is_visible()
        assert page.locator("#overview-page").is_hidden()
        page.get_by_role("button", name="Overview", exact=True).click()
        page.get_by_role("button", name="Open settings", exact=True).click()
        assert page.get_by_role("dialog").is_visible()
        assert page.get_by_role("switch", name="Voice callouts", exact=True).get_attribute("aria-checked") == "false"
        page.screenshot(path=str(args.output / "settings-desktop.png"), full_page=True)
        page.get_by_role("button", name="Close settings", exact=True).click()
        page.set_viewport_size({"width": 1060, "height": 740})
        page.wait_for_function("() => {const c=document.querySelector('#ship-stage canvas'); return c.width === Math.floor(c.clientWidth * Math.min(devicePixelRatio, 1.75));}")
        page.screenshot(path=str(args.output / "minimum-window.png"), full_page=True)
        assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
        if args.live:
            page.set_viewport_size({"width": 1420, "height": 940})
            page.get_by_role("button", name="Live telemetry", exact=True).click()
            page.wait_for_function("() => document.querySelector('#connection-text').textContent === 'LIVE TELEMETRY'", timeout=45000)
            page.wait_for_function("() => document.querySelector('#shield-pct').textContent !== '—'")
            assert page.locator("#demo-banner").is_hidden()
            page.screenshot(path=str(args.output / "live-desktop.png"), full_page=True)
        else:
            page.get_by_role("button", name="Live telemetry", exact=True).click()
            page.wait_for_function("() => document.querySelector('#demo-banner').hidden")
            assert page.locator("#shield-pct").inner_text() == "—"
            page.screenshot(path=str(args.output / "waiting-desktop.png"), full_page=True)
            page.get_by_role("button", name="Demo flight", exact=True).click()
            page.wait_for_function("() => document.querySelector('#shield-pct').textContent !== '—'")
        # Check stale display through an intentional test-only network failure.
        page.route("**/api/state", lambda route: route.abort())
        page.wait_for_function("() => document.querySelector('#connection-text').textContent === 'DISCONNECTED'", timeout=10000)
        assert page.locator("#shield-pct").inner_text() == "—"
        assert page.locator("#hull-pct").inner_text() == "—"
        page.unroute("**/api/state")
        page.wait_for_function("() => document.querySelector('#connection-text').textContent !== 'DISCONNECTED'", timeout=10000)
        # Aborted requests deliberately emit a network error; exclude those only.
        errors = [error for error in errors if "ERR_FAILED" not in error]
        assert not errors, errors
        result = {"errors": errors, "scene": page.evaluate("window.shipMonitorView.diagnostics()"),
                  "live_tested": args.live, "screenshots": str(args.output)}
        (args.output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
        browser.close()


if __name__ == "__main__":
    main()
