"""Read-only verification of the running companion's selected ship and 3D model."""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
session = json.loads((Path(os.environ["LOCALAPPDATA"]) / "EDShipMonitor" / "session.json").read_text(encoding="utf-8"))
with urllib.request.urlopen(session["url"] + "api/state", timeout=5) as response:
    state = json.load(response)
errors = []
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1420, "height": 940})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(session["url"])
    page.wait_for_function("code => window.shipMonitorView?.diagnostics().renderedShipCode === code", arg=state["ship"]["code"], timeout=15000)
    diagnostics = page.evaluate("window.shipMonitorView.diagnostics()")
    capture = ROOT / "runtime" / "live-ship-matching.png"
    capture.parent.mkdir(exist_ok=True)
    page.screenshot(path=str(capture), full_page=True)
    assert not errors, errors
    result = {"version": state["version"], "mode": state["mode"], "ship_name": state["ship"]["name"],
              "ship_type": state["ship"]["type"], "ship_code": state["ship"]["code"],
              "model_name": diagnostics["modelName"], "matched_model": diagnostics["matchedModel"], "errors": errors}
    print(json.dumps(result, indent=2))
    (ROOT / "runtime" / "live-ship-matching.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    browser.close()
