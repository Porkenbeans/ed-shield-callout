"""Exercise model switching, GPU disposal, and journal-to-view updates in Edge."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASE_CODES = {"federation_corvette", *json.loads((ROOT / "artwork/base-hulls/catalog.json").read_text(encoding="utf-8"))}

from app import Application, DesktopServer
from ship_monitor.journal import SHIP_NAMES
from ship_monitor.storage import Settings
from ship_monitor.telemetry import engine


def expect_model(page, code):
    page.wait_for_function("code => {const d=window.shipMonitorView?.diagnostics(); return d && d.shipCode===code && d.renderedShipCode===code && !d.modelLoading && d.renderedModelSwitches===d.modelSwitches;}", arg=code, timeout=10000)
    page.wait_for_function("() => window.shipMonitorView.diagnostics().triangles > 0")
    return page.evaluate("window.shipMonitorView.diagnostics()")


def main():
    directory = ROOT / "runtime" / "ship-model-test"
    directory.mkdir(parents=True, exist_ok=True)
    app = Application(directory / "demo", demo=True, native=False)
    server = DesktopServer(app, ROOT / "web")
    errors = []
    apps = [(app, server)]
    old_find = engine.find_game_pids
    try:
        app.start()
        server.start()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1420, "height": 940}, device_scale_factor=1)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda event: errors.append(event.text) if event.type == "error" else None)
            page.goto(server.url)
            expect_model(page, "federation_corvette")
            page.get_by_role("button", name="Auto-rotate", exact=True).click()
            page.get_by_role("button", name="Reset camera", exact=True).click()
            page.wait_for_function("() => document.querySelector('#toast').hidden")
            page.get_by_role("button", name="Wireframe", exact=True).click()
            codes = list(SHIP_NAMES)
            captures = BASE_CODES | {"type9", "sidewinder", "orca"}
            for code in codes:
                page.get_by_role("combobox", name="Demo ship model").select_option(code)
                diagnostics = expect_model(page, code)
                assert diagnostics["matchedModel"] and diagnostics["wireframe"]
                assert diagnostics["autoRotate"] is False
                assert diagnostics["camera"] == [.62, .57, 12.7]
                expected = "BASE HULL · PROTOTYPE" if code in BASE_CODES else "STYLIZED · AUTO-MATCHED"
                assert page.locator("#model-label").inner_text() == expected
                if code in captures:
                    page.get_by_role("button", name="Wireframe", exact=True).click()
                    page.screenshot(path=str(directory / f"{code}.png"), full_page=True)
                    page.get_by_role("button", name="Wireframe", exact=True).click()
            page.get_by_role("combobox", name="Demo ship model").select_option("federation_corvette")
            first = expect_model(page, "federation_corvette")
            page.wait_for_function("count => window.shipMonitorView.diagnostics().telemetryUpdates >= count + 3", arg=first["telemetryUpdates"])
            assert page.evaluate("window.shipMonitorView.diagnostics().modelSwitches") == first["modelSwitches"]
            for code in reversed(codes):
                page.get_by_role("combobox", name="Demo ship model").select_option(code)
                expect_model(page, code)
            page.get_by_role("combobox", name="Demo ship model").select_option("federation_corvette")
            last = expect_model(page, "federation_corvette")
            assert last["geometries"] <= first["geometries"] + 3, (first,last)

            # Unknown identity must not masquerade as the previous Corvette.
            def unknown(route):
                response = route.fetch()
                payload = response.json()
                payload["ship"].update(code="unlisted_ship", type="Unlisted Ship")
                route.fulfill(response=response, json=payload)

            page.route("**/api/state", unknown)
            assert expect_model(page, "unlisted_ship")["matchedModel"] is False
            assert page.locator("#model-label").inner_text() == "GENERIC FALLBACK"
            page.unroute("**/api/state")
            expect_model(page, "federation_corvette")

            # Real journal watcher with a fixture journal; never attach to a game.
            engine.find_game_pids = list
            journal_dir = directory / "journals"
            journal_dir.mkdir(exist_ok=True)
            journal = journal_dir / "Journal.2026-12-29T120000.01.log"
            journal.write_text(json.dumps({"event": "Loadout", "Ship": "federation_corvette", "ShipName": "Test vessel"}) + "\n", encoding="utf-8")
            Settings(directory / "journal-app").save(journal_dir=str(journal_dir))
            live_app = Application(directory / "journal-app", native=False)
            live_server = DesktopServer(live_app, ROOT / "web")
            apps.append((live_app, live_server))
            live_app.start()
            live_server.start()
            page.goto(live_server.url)
            expect_model(page, "federation_corvette")
            assert page.locator("#demo-banner").is_hidden()
            for code in ["python", "krait_mkii", "anaconda", "cutter", "cobramkiii", "sidewinder", "federation_corvette"]:
                with journal.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"event": "ShipyardSwap", "ShipType": code}) + "\n")
                expect_model(page, code)
                assert page.locator("#shield-pct").inner_text() == "—"
            assert not errors, errors
            browser.close()
        result = {"ok": True, "profiles_tested": len(codes), "journal_switches_tested": 7,
                  "base_hulls_tested": sorted(BASE_CODES),
                  "same_model_rebuilt_on_poll": False, "gpu_geometry_count_before": first["geometries"],
                  "gpu_geometry_count_after": last["geometries"], "errors": errors}
        (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
    finally:
        for instance, local_server in reversed(apps):
            local_server.close()
            instance.close()
        engine.find_game_pids = old_find


if __name__ == "__main__":
    main()
