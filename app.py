"""ED Shield Callout 2 — 3D desktop successor, developed as Ship Monitor.

Copyright (C) 2026 Porkenbeans. GPL-3.0-or-later; see LICENSE and NOTICE.
This successor replaces the main interface while retaining the verified reader.
"""
from __future__ import annotations

import argparse
import ctypes
import faulthandler
import json
import logging
import os
import sys
import threading
from pathlib import Path

# Ready-to-run releases vendor UI dependencies here; source installs use .venv.
ROOT = Path(__file__).resolve().parent
if (ROOT / "lib").is_dir():
    sys.path.insert(0, str(ROOT / "lib"))

# This applies to shared, read-only voice libraries too: no __pycache__ writes
# in the original installation, including in the child voice process.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from ship_monitor import __version__
from ship_monitor.migration import prepare_user_data
from ship_monitor.server import DesktopServer
from ship_monitor.speech import SpeechService
from ship_monitor.storage import Settings, data_directory
from ship_monitor.telemetry import TelemetryController

LOG = logging.getLogger(__name__)


class Application:
    def __init__(self, directory: Path, *, demo=False, native=True):
        self.directory = directory
        self.settings = Settings(directory)
        self.native = native
        self.window = None
        self._actions = threading.RLock()
        self.closed = threading.Event()
        self.speech = SpeechService(directory, assets=self.settings.values["voice_assets"],
                                    voice=self.settings.values["voice"])
        self.monitor = TelemetryController(self.speech, journal_dir=self.settings.values["journal_dir"], demo=demo,
                                           reader_overrides=self.settings.values["reader_overrides"])
        if self.settings.values["voice_enabled"]:
            try:
                self.speech.set_enabled(True)
            except ValueError:
                LOG.warning("Saved voice preference could not start; voice assets missing")

    def start(self):
        self.monitor.start()

    def snapshot(self):
        result = self.monitor.snapshot()
        result.update(version=__version__, speech=self.speech.snapshot(), native_window=self.native,
                      always_on_top=self.settings.values["always_on_top"],
                      travel_effects=self.settings.values["travel_effects"],
                      shield_ripples=self.settings.values["shield_ripples"],
                      shield_transitions=self.settings.values["shield_transitions"])
        return result

    def action(self, payload: dict):
        with self._actions:
            action = payload.get("action")
            if action == "mode":
                self.monitor.set_mode(payload.get("value"))
            elif action == "demo_ship":
                self.monitor.set_demo_ship(payload.get("value"))
            elif action == "demo_travel":
                self.monitor.set_demo_travel(payload.get("value"))
            elif action in {"voice", "topmost", "travel_effects", "shield_ripples", "shield_transitions"}:
                enabled = payload.get("value")
                if type(enabled) is not bool:
                    raise ValueError("Expected a boolean")
                if action == "voice":
                    self.speech.set_enabled(enabled)
                    self.settings.save(voice_enabled=enabled)
                elif action != "topmost":
                    self.settings.save(**{action: enabled})
                elif self.window is not None:
                    set_native_topmost(self.window, enabled)
                    self.settings.save(always_on_top=enabled)
                else:
                    raise ValueError("Pinning is available in the desktop window")
            elif action == "test_voice":
                if self.speech.snapshot()["status"] != "ready":
                    raise ValueError("Enable voice and wait for it to be ready first")
                from vendor.ed_shield_callout import ANNOUNCE_MANUAL
                self.speech.speak("Shield callout online. Shields are at ninety percent.", ANNOUNCE_MANUAL, manual=True)
            else:
                raise ValueError("Unknown action")

    def close(self):
        self.closed.set()
        self.monitor.close()
        self.speech.close()


class InstanceLock:
    """A lock unique to this companion; never acquire the original app's mutex."""
    def __init__(self, directory: Path):
        self.file = (directory / "instance.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                if self.file.read(1) == b"":
                    self.file.write(b"0")
                    self.file.flush()
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        except Exception:
            self.file.close()
            raise

    def close(self):
        self.file.close()


def message(text: str):
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, text, "ED Shield Callout", 0x40)
    elif sys.stderr:
        print(text, file=sys.stderr)


def configure_native(window):
    """Give this window its own icon and a dark Windows title bar."""
    try:
        from System import Action
        from System.Drawing import Icon

        def apply():
            try:
                window.native.Icon = Icon(str(ROOT / "ship-monitor.ico"))
                handle = window.native.Handle.ToInt64()
                enabled = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
            except Exception:
                LOG.debug("Native decoration could not be applied", exc_info=True)

        window.native.BeginInvoke(Action(apply))
    except Exception:
        LOG.debug("Native window decoration was not available", exc_info=True)


def set_native_topmost(window, enabled):
    """Marshal WinForms writes instead of blocking an HTTP/worker thread."""
    if os.name != "nt":
        window.on_top = enabled
        return
    from System import Action

    def apply():
        try:
            window.on_top = enabled
        except Exception:
            LOG.exception("Could not change the native window pin state")

    # pywebview's WinForms setter writes TopMost directly, unlike its queued
    # decoration path. Calling it off the UI thread can deadlock Python/.NET.
    window.native.BeginInvoke(Action(apply))


def main(argv=None):
    parser = argparse.ArgumentParser(description="ED Shield Callout — live callouts and an interactive 3D ship window")
    parser.add_argument("--demo", action="store_true", help="explicitly simulated ship data; never attaches to the game")
    parser.add_argument("--browser", action="store_true", help="serve the UI for browser testing instead of opening a native window")
    parser.add_argument("--port", type=int, default=0, help="loopback test port; 0 chooses a free port")
    parser.add_argument("--data-dir", type=Path, default=data_directory(), help="this app's settings/log/cache directory")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--version", action="version", version=f"ED Shield Callout {__version__}")
    args = parser.parse_args(argv)
    directory = args.data_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if directory == data_directory().resolve() and not args.demo:
        prepare_user_data(directory, legacy_config=Path.home() / "Desktop" / "ED-Shield-Callout" / "config.json",
                          companion_settings=directory.parent / "EDShipMonitor" / "settings.json")
    logging.basicConfig(filename=directory / "ship-monitor.log", level=logging.DEBUG if args.debug else logging.INFO,
                        encoding="utf-8", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    LOG.info("Starting ED Shield Callout %s (demo=%s, native=%s)", __version__, args.demo, not args.browser)
    try:
        lock = InstanceLock(directory)
    except OSError:
        message("ED Shield Callout is already running. Use its existing window.\n\nDo not run the legacy app alongside it with voice enabled in both.")
        return 0
    trace = None
    if os.environ.get("SHIP_MONITOR_TRACE_STARTUP") == "1":
        trace = (directory / "startup-trace.log").open("w", encoding="utf-8")
        faulthandler.dump_traceback_later(15, file=trace)
    app = None
    server = None
    try:
        app = Application(directory, demo=args.demo, native=not args.browser)
        server = DesktopServer(app, ROOT / "web", port=args.port)
        app.start()
        server.start()
        LOG.info("Monitoring and local UI server started")
        # Useful for local diagnostics; capability URL is never sent off-machine.
        (directory / "session.json").write_text(json.dumps({"url": server.url, "pid": os.getpid()}), encoding="utf-8")
        if args.browser:
            if sys.stdout:
                print(f"ED Shield Callout: {server.url}", flush=True)
            while not app.closed.wait(0.25):
                pass
        else:
            import webview
            webview.settings["ALLOW_FILE_URLS"] = False
            if os.name == "nt":
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EDShieldCallout.Desktop3D")
            app.window = webview.create_window(
                "ED Shield Callout", server.url, width=1420, height=940, min_size=(1060, 740),
                background_color="#080d14", on_top=app.settings.values["always_on_top"],
            )
            app.window.events.closed += lambda: app.closed.set()
            app.window.events.shown += lambda: configure_native(app.window)
            app.window.events.loaded += lambda: LOG.info("Desktop page loaded")
            LOG.info("Opening native WebView2 window")
            webview.start(gui="edgechromium", debug=args.debug, private_mode=True,
                          storage_path=str(directory / "webview"), icon=str(ROOT / "ship-monitor.ico"))
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception:
        LOG.exception("Application failed")
        message(f"ED Shield Callout could not start.\n\nDetails: {directory / 'ship-monitor.log'}\n\nYour preserved legacy installation has not been changed.")
        return 1
    finally:
        if server is not None:
            server.close()
        if app is not None:
            app.close()
        (directory / "session.json").unlink(missing_ok=True)
        lock.close()
        if trace is not None:
            faulthandler.cancel_dump_traceback_later()
            trace.close()


if __name__ == "__main__":
    raise SystemExit(main())
