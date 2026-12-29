"""Test the real no-console EXE/pythonw launch, not just a console test harness."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def own_window(pid):
    matches = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(handle, _param):
        owner = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and ctypes.windll.user32.IsWindowVisible(handle):
            matches.append(handle)
        return True

    ctypes.windll.user32.EnumWindows(callback_type(visit), 0)
    return matches[0] if matches else None


directory = ROOT / "runtime" / "launcher-test"
directory.mkdir(parents=True, exist_ok=True)
session_file = directory / "session.json"
if session_file.exists():
    raise SystemExit("A previous launcher test has a session file; inspect it before rerunning.")
environment = {**os.environ, "SHIP_MONITOR_TRACE_STARTUP": "1"}
launcher = subprocess.Popen([str(ROOT / "ED-Shield-Callout.exe"), "--demo", "--data-dir", str(directory)],
                            cwd=ROOT, env=environment)
assert launcher.wait(timeout=10) == 0
deadline = time.monotonic() + 35
session = None
error = "No session file"
result = {"ok": False}
healthy_since = None
try:
    while time.monotonic() < deadline:
        try:
            session = json.loads(session_file.read_text(encoding="utf-8"))
            with urllib.request.urlopen(session["url"] + "api/state", timeout=2) as response:
                state = json.load(response)
            # A working backend plus a responsive native window is required.
            handle = own_window(session["pid"])
            loaded = "Desktop page loaded" in (directory / "ship-monitor.log").read_text(encoding="utf-8")
            if (state["mode"] == "demo" and state["shield_pct"] is not None and handle and loaded
                    and not ctypes.windll.user32.IsHungAppWindow(handle)):
                if healthy_since is None:
                    healthy_since = time.monotonic()
                if time.monotonic() - healthy_since >= 2:
                    result.update(ok=True, mode=state["mode"], voice_enabled=state["speech"]["enabled"],
                                  window_responsive=True, pid=session["pid"])
                    break
            error = "Window or demo not ready"
        except (OSError, ValueError, urllib.error.URLError) as exception:
            error = str(exception)
            healthy_since = None
        time.sleep(0.1)
    else:
        result["error"] = error
finally:
    if session is not None:
        # This is the exact process launched with this test's isolated directory.
        if result["ok"]:
            ctypes.windll.user32.PostMessageW(own_window(session["pid"]), 0x10, 0, 0)
        else:
            os.kill(session["pid"], 15)
    (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
raise SystemExit(0 if result["ok"] else 1)
