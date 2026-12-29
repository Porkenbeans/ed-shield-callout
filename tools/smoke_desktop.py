"""Open, inspect and close an isolated native WebView2 window automatically."""
from __future__ import annotations

import ctypes
import faulthandler
import json
import logging
import os
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import webview

from app import Application, DesktopServer, configure_native
from ship_monitor.telemetry import engine

directory = ROOT / "runtime" / "native-test"
directory.mkdir(parents=True, exist_ok=True)
trace = (directory / "native-trace.log").open("w", encoding="utf-8")
faulthandler.dump_traceback_later(25, file=trace)
watchdog = threading.Timer(60, lambda: os._exit(2))
watchdog.daemon = True
watchdog.start()
logging.basicConfig(filename=directory / "native-test.log", level=logging.INFO, encoding="utf-8")
LOG = logging.getLogger(__name__)


def forbidden_game_access():
    raise AssertionError("Native demo test attempted to access the game")


engine.find_game_pids = forbidden_game_access
print("Creating isolated desktop test", flush=True)
app = Application(directory, demo=True)
server = DesktopServer(app, ROOT / "web")
app.start()
server.start()
app.window = webview.create_window("ED Shield Callout · native test", server.url, width=1420, height=940,
                                  min_size=(1060, 740), background_color="#080d14")
app.window.events.shown += lambda: configure_native(app.window)
result = {"ok": False}


def read_page(expression):
    raw = app.window.run_js(f"JSON.stringify({expression})")
    return json.loads(raw) if isinstance(raw, str) else raw


def wait_until(check, message, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError(message)


def checks():
    try:
        print("Native window created; waiting for page", flush=True)
        assert app.window.events.loaded.wait(20), "Desktop page did not load"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            diagnostics = read_page("window.shipMonitorView?.diagnostics() || null")
            if (diagnostics and diagnostics.get("validTelemetry")
                    and not diagnostics.get("modelLoading")
                    and diagnostics.get("modelSource") == "blender-base-hull"
                    and diagnostics.get("renderedModelSource") == "blender-base-hull"
                    and diagnostics.get("renderedModelSwitches") == diagnostics.get("modelSwitches")
                    and diagnostics.get("triangles", 0) > 5000):
                break
            time.sleep(0.1)
        else:
            raise AssertionError("3D renderer or demo data did not start")
        handle = wintypes.HWND(app.window.native.Handle.ToInt64())
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = wintypes.LONG
        user32.IsHungAppWindow.argtypes = [wintypes.HWND]
        user32.IsHungAppWindow.restype = wintypes.BOOL

        def native_pinned():
            return bool(user32.GetWindowLongW(handle, -20) & 0x00000008)

        assert app.window.on_top is False and not native_pinned()
        transitions = []
        for control in ("pin-button", "topmost-toggle"):
            if control == "topmost-toggle":
                app.window.run_js("document.querySelector('#settings-button').click()")
            for enabled in (True, False):
                app.window.run_js(f"document.getElementById('{control}').click()")
                expected = "true" if enabled else "false"
                wait_until(lambda enabled=enabled, expected=expected: app.window.on_top is enabled and native_pinned() is enabled
                           and read_page("document.querySelector('#pin-button').getAttribute('aria-pressed')") == expected,
                           f"{control} did not complete the native pin change to {enabled}")
                with urllib.request.urlopen(server.url + "api/state", timeout=2) as response:
                    snapshot = json.load(response)
                assert snapshot["always_on_top"] is enabled
                assert snapshot["mode"] == "demo" and snapshot["speech"]["enabled"] is False
                assert not user32.IsHungAppWindow(handle), "Native window froze after pinning"
                transitions.append(enabled)
            if control == "topmost-toggle":
                app.window.run_js("document.querySelector('#close-settings').click()")

        app.window.run_js("document.querySelector('#wire-button').click()")
        assert read_page("window.shipMonitorView.diagnostics().wireframe") is True
        app.window.run_js("document.querySelector('#wire-button').click()")
        wait_until(lambda: read_page("window.shipMonitorView.diagnostics().triangles") > 5000,
                   "Opaque Corvette rendering did not resume after wireframe")
        updates_after_controls = read_page("window.shipMonitorView.diagnostics().telemetryUpdates")
        wait_until(lambda: read_page("window.shipMonitorView.diagnostics().telemetryUpdates")
                   >= updates_after_controls + 2, "Telemetry stopped after pin changes")
        result.update(ok=True, diagnostics=read_page("window.shipMonitorView.diagnostics()"),
                      pin_transitions=transitions, native_topmost_verified=True,
                      page_controls_responsive=True, backend_responsive=True, game_accessed=False,
                      viewport=app.window.run_js("JSON.stringify([innerWidth,innerHeight])"))
    except Exception as error:
        LOG.exception("Native smoke test failed")
        result["error"] = str(error)
    finally:
        app.window.destroy()


try:
    print("Starting WebView2", flush=True)
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.start(checks, gui="edgechromium", private_mode=True, storage_path=str(directory / "webview"))
finally:
    server.close()
    app.close()
    watchdog.cancel()
    faulthandler.cancel_dump_traceback_later()
    trace.close()
    (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2))
raise SystemExit(0 if result["ok"] else 1)
