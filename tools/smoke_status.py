"""Reproduce sparse Status.json writes in the real UI, without a game or audio."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import Application, DesktopServer
from ship_monitor.storage import Settings
from ship_monitor.telemetry import engine


def main():
    directory = ROOT / "runtime" / "status-test"
    journals = directory / "journals"
    journals.mkdir(parents=True, exist_ok=True)
    status_file = journals / "Status.json"
    journal = journals / "Journal.2026-12-29T120000.01.log"
    journal.write_text(json.dumps({"event": "LoadGame", "Ship": "federation_corvette",
                                  "timestamp": datetime.fromtimestamp(time.time() - 3600, timezone.utc).isoformat()}) + "\n",
                       encoding="utf-8")

    def write_status(flags):
        previous = status_file.stat().st_mtime_ns if status_file.exists() else 0
        status_file.write_text(json.dumps({"Flags": flags, "Fuel": {"FuelMain": 30.87, "FuelReservoir": 0.42},
                                           "Pips": [8, 4, 0]}), encoding="utf-8")
        revision = max(status_file.stat().st_mtime_ns, previous + 1_000_000)
        os.utime(status_file, ns=(revision, revision))

    write_status(16)
    os.utime(status_file, (time.time() - 120, time.time() - 120))
    Settings(directory / "data").save(journal_dir=str(journals), voice_enabled=False)

    class Process:
        running = True
        exe_path = "offline-test-fixture"
        def alive(self): return self.running
        def close(self): pass

    class Reader:
        live_status = None
        def __init__(self, *_args, **_kwargs): pass
        def poll(self, *_args):
            return engine.ShieldSample(1.0, 1.0, 7195, None, 123, 456, time.monotonic())

    proc = Process()
    originals = engine.find_game_pids, engine.ProcessMemory.open, engine.sha256_file, engine.ShieldMemoryReader
    engine.find_game_pids = lambda: [123] if proc.running else []
    engine.ProcessMemory.open = lambda _pid: proc
    engine.sha256_file = lambda _path: next(iter(engine.BUILD_PROFILES))
    engine.ShieldMemoryReader = Reader
    app = Application(directory / "data", native=False)
    server = DesktopServer(app, ROOT / "web")
    errors = []
    app.start()
    server.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1420, "height": 940}, device_scale_factor=1)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(server.url)
            page.wait_for_function("() => window.shipMonitorView?.diagnostics().travelMode==='supercruise' && document.querySelector('#shield-pct').textContent==='100.0'")
            page.get_by_role("button", name="Auto-rotate", exact=True).click()
            initial_revision = status_file.stat().st_mtime_ns
            # Cross both the old five-second cutoff and the observed ten-second
            # game cadence, without writing the file even once during this wait.
            for _ in range(24):
                page.wait_for_timeout(500)
                assert page.evaluate("window.shipMonitorView.diagnostics().travelEffectsActive")
                assert page.locator("#travel-label").inner_text() == "SUPERCRUISE"
                assert page.locator("#fuel-main").inner_text() == "30.87"
                assert page.locator("#pips-sys-value").inner_text() == "4"
            assert status_file.stat().st_mtime_ns == initial_revision
            page.screenshot(path=str(directory / "steady-supercruise.png"), full_page=True)
            write_status(0)
            page.wait_for_function("() => !window.shipMonitorView.diagnostics().travelEffectsActive", timeout=3000)
            write_status(16)
            page.wait_for_function("() => window.shipMonitorView.diagnostics().travelEffectsActive", timeout=3000)
            with journal.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"event": "SupercruiseExit"}) + "\n")
            page.wait_for_function("() => !window.shipMonitorView.diagnostics().travelEffectsActive", timeout=3000)
            for _ in range(12):
                page.wait_for_timeout(500)
                assert not page.evaluate("window.shipMonitorView.diagnostics().travelEffectsActive")
            write_status(0)
            page.wait_for_timeout(300)
            write_status(16)
            page.wait_for_function("() => window.shipMonitorView.diagnostics().travelEffectsActive", timeout=3000)
            status_file.write_text("{", encoding="utf-8")
            page.wait_for_function("() => !window.shipMonitorView.diagnostics().travelEffectsActive && document.querySelector('#fuel-main').textContent==='—'", timeout=4000)
            write_status(16)
            page.wait_for_function("() => window.shipMonitorView.diagnostics().travelEffectsActive", timeout=3000)
            proc.running = False
            page.wait_for_function("() => !window.shipMonitorView.diagnostics().travelEffectsActive && document.querySelector('#shield-pct').textContent==='—'", timeout=4000)
            assert not app.snapshot()["speech"]["enabled"]
            assert not errors, errors
            result = {"ok": True, "unchanged_status_ui_test_seconds": 12, "unchanged_status_initial_age_seconds": 120,
                      "fuel_pips_and_travel_stable": True, "real_status_exit_immediate": True,
                      "journal_exit_blocks_old_flags": True, "invalid_source_clears_and_recovers": True,
                      "process_exit_clears_effect": True, "game_accessed": False, "audio_played": False,
                      "errors": errors}
            (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result, indent=2))
            browser.close()
    finally:
        server.close()
        app.close()
        engine.find_game_pids, engine.ProcessMemory.open, engine.sha256_file, engine.ShieldMemoryReader = originals


if __name__ == "__main__":
    main()
