"""Offline Edge checks and review captures for official-state travel effects."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import Application, DesktopServer
from ship_monitor.storage import Settings
from ship_monitor.telemetry import engine


def main():
    directory = ROOT / "runtime" / "travel-test"
    directory.mkdir(parents=True, exist_ok=True)
    Settings(directory / "data").save(voice_enabled=False, travel_effects=True)
    original_find = engine.find_game_pids

    def forbidden_game_access():
        raise AssertionError("Travel demo test attempted to access the game")

    engine.find_game_pids = forbidden_game_access
    app = Application(directory / "data", demo=True, native=False)
    server = DesktopServer(app, ROOT / "web")
    errors, external = [], []
    app.start()
    server.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1420, "height": 940}, device_scale_factor=1)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda event: errors.append(event.text) if event.type == "error" else None)
            page.on("request", lambda request: external.append(request.url) if not request.url.startswith(server.url) else None)
            page.goto(server.url)
            page.wait_for_function("() => window.shipMonitorView?.diagnostics().renderedModelSource==='blender-base-hull'")
            page.get_by_role("button", name="Auto-rotate", exact=True).click()
            camera = page.evaluate("window.shipMonitorView.diagnostics().camera")
            initial_geometries = page.evaluate("window.shipMonitorView.diagnostics().geometries")

            def select(mode):
                page.get_by_role("combobox", name="Demo travel mode").select_option(mode)
                page.wait_for_function("mode => {const d=window.shipMonitorView.diagnostics();return d.travelMode===mode && d.travelEffectsActive===(mode!=='normal')}", arg=mode)
                if mode != "normal":
                    page.wait_for_function("() => window.shipMonitorView.diagnostics().travelPhase>.65")

            for mode, label in [("supercruise", "SUPERCRUISE"), ("hyperspace", "HYPERSPACE TRANSIT"),
                                ("charging", "FSD CHARGING"), ("normal", "")]:
                select(mode)
                assert page.locator("#travel-label").inner_text() == label
                assert page.locator("#travel-indicator").is_visible() == bool(label)
                assert page.locator("#demo-banner").is_visible()
                assert page.evaluate("window.shipMonitorView.diagnostics().camera") == camera
                page.locator(".vessel-panel").screenshot(path=str(directory / f"{mode}.png"))

            # Three.js uploads each effect's geometry only on its first visible
            # frame. Compare repeated switches after all three buffers are warm.
            geometry_count = page.evaluate("window.shipMonitorView.diagnostics().geometries")
            assert geometry_count <= initial_geometries + 3
            for _ in range(4):
                for mode in ["hyperspace", "supercruise", "normal"]:
                    select(mode)
            assert page.evaluate("window.shipMonitorView.diagnostics().geometries") == geometry_count
            select("hyperspace")
            page.get_by_role("button", name="Open settings", exact=True).click()
            page.get_by_role("switch", name="Travel effects", exact=True).click()
            page.wait_for_function("() => !window.shipMonitorView.diagnostics().travelEffectsActive")
            assert app.settings.values["travel_effects"] is False
            assert page.locator("#travel-label").inner_text() == "HYPERSPACE TRANSIT"
            page.get_by_role("switch", name="Travel effects", exact=True).click()
            page.wait_for_function("() => window.shipMonitorView.diagnostics().travelEffectsActive")
            assert app.settings.values["travel_effects"] is True
            page.get_by_role("button", name="Close settings", exact=True).click()
            page.set_viewport_size({"width": 1060, "height": 740})
            assert not page.evaluate("document.documentElement.scrollWidth>innerWidth")
            page.screenshot(path=str(directory / "minimum-window.png"), full_page=True)

            # Flight state remains independently useful during a shield-reader gap.
            def missing_shields(route):
                response = route.fetch()
                payload = response.json()
                payload.update(mode="stale", requested_mode="live", shield_pct=None, hull_pct=None,
                               travel={"mode": "hyperspace", "source": "status"})
                route.fulfill(response=response, json=payload)

            page.route("**/api/state", missing_shields)
            page.wait_for_function("() => document.querySelector('#shield-pct').textContent==='—' && window.shipMonitorView.diagnostics().travelEffectsActive")
            assert page.locator("#travel-source").inner_text() == "OFFICIAL FLIGHT STATE"
            page.unroute("**/api/state", missing_shields)
            page.route("**/api/state", lambda route: route.abort())
            page.wait_for_function("() => document.querySelector('#connection-text').textContent==='DISCONNECTED'")
            assert page.evaluate("window.shipMonitorView.diagnostics().travelEffectsActive") is False
            assert page.locator("#travel-indicator").is_hidden()
            page.unroute("**/api/state")
            page.wait_for_function("() => window.shipMonitorView.diagnostics().travelEffectsActive")

            context = browser.new_context(reduced_motion="reduce", viewport={"width": 1420, "height": 940})
            reduced = context.new_page()
            reduced.goto(server.url)
            reduced.wait_for_function("() => window.shipMonitorView?.diagnostics().travelEffectsActive")
            first = reduced.evaluate("window.shipMonitorView.diagnostics()")
            reduced.wait_for_function("n => window.shipMonitorView.diagnostics().telemetryUpdates>=n+3", arg=first["telemetryUpdates"])
            last = reduced.evaluate("window.shipMonitorView.diagnostics()")
            assert last["reducedMotion"] and not last["autoRotate"]
            assert first["travelPhase"] == last["travelPhase"] == 0
            context.close()
            errors = [error for error in errors if "ERR_FAILED" not in error]
            assert not errors, errors
            assert not external, external
            assert app.snapshot()["speech"]["enabled"] is False
            result = {"ok": True, "modes_tested": ["normal", "charging", "supercruise", "hyperspace"],
                      "camera_preserved": True, "geometry_count_stable": True, "settings_toggle": True,
                      "shield_gap_keeps_official_travel": True, "disconnect_clears_effect": True,
                      "reduced_motion_static": True, "game_accessed": False, "errors": errors,
                      "external_requests": external}
            (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result, indent=2))
            browser.close()
    finally:
        server.close()
        app.close()
        engine.find_game_pids = original_find


if __name__ == "__main__":
    main()
