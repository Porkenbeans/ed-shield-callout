"""Verify the actual portable bundle without a venv, old app, game or audio playback."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
import wave
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_manifest(bundle):
    manifest = json.loads((bundle / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    actual = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}
    assert actual == set(manifest) | {"MANIFEST.sha256.json"}, "Missing/unmanifested bundle files"
    for relative, expected in manifest.items():
        path = (bundle / relative).resolve()
        assert path.is_relative_to(bundle), "Manifest path escapes bundle"
        assert digest(path) == expected, f"Changed bundle file: {relative}"
    return len(manifest)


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


def check_voice(bundle, python, output, environment):
    destination = output / "bella-test.wav"
    request = json.dumps({"id": 1, "text": "Shield callout online. Shields are at ninety percent.",
                          "out": str(destination)}) + "\n__QUIT__\n"
    result = subprocess.run(
        [str(python), "-I", "-B", str(bundle / "vendor/kokoro_worker.py"),
         "--model", str(bundle / "tts/kokoro/kokoro-v1.0.onnx"),
         "--voices", str(bundle / "tts/kokoro/voices-v1.0.bin"),
         "--pylibs", str(bundle / "tts/pylibs"), "--voice", "af_bella"],
        input=request, capture_output=True, text=True, timeout=120, cwd=output, env=environment, check=False,
    )
    assert result.returncode == 0 and "READY" in result.stdout and "DONE 1" in result.stdout, (
        result.stdout + result.stderr)
    with wave.open(str(destination), "rb") as stream:
        assert stream.getnchannels() == 1 and stream.getsampwidth() == 2
        assert stream.getnframes() > 4000
        return {"synthesized": True, "played": False, "sample_rate": stream.getframerate(),
                "seconds": round(stream.getnframes() / stream.getframerate(), 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--expected-version", default="2.1.0", help="Release or local preview version to verify")
    parser.add_argument("--python", type=Path, default=Path(sys._base_executable))
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/release-test")
    args = parser.parse_args()
    bundle, output = args.bundle.resolve(), args.output.resolve()
    python = args.python.resolve()
    assert python.name.lower() == "python.exe" and python.with_name("pythonw.exe").is_file()
    output.mkdir(parents=True, exist_ok=True)
    data = output / "data"
    session_file = data / "session.json"
    assert not session_file.exists(), "Inspect the previous test session before rerunning"
    result = {"ok": False, "manifest_files": verify_manifest(bundle)}
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}}
    environment.update(ED_SHIELD_PYTHON=str(python.with_name("pythonw.exe")),
                       PYTHONDONTWRITEBYTECODE="1")
    launcher = subprocess.Popen([str(bundle / "ED-Shield-Callout.exe"), "--demo", "--data-dir", str(data)],
                                cwd=output, env=environment)
    assert launcher.wait(timeout=10) == 0
    session, handle = None, None
    try:
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            try:
                session = json.loads(session_file.read_text(encoding="utf-8"))
                with urllib.request.urlopen(session["url"] + "api/state", timeout=2) as response:
                    state = json.load(response)
                handle = own_window(session["pid"])
                loaded = "Desktop page loaded" in (data / "ship-monitor.log").read_text(encoding="utf-8")
                if (handle and loaded and state["mode"] == "demo" and state["shield_pct"] is not None
                        and not ctypes.windll.user32.IsHungAppWindow(handle)):
                    break
            except (OSError, ValueError):
                pass
            time.sleep(.1)
        else:
            raise AssertionError("Packaged native demo did not become responsive")
        assert state["version"] == args.expected_version and not state["speech"]["enabled"]
        assert state["speech"]["available"], "Bundled voice assets not discovered"
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1420, "height": 940})
            errors, external = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda request: external.append(request.url)
                    if not request.url.startswith(session["url"]) else None)
            page.goto(session["url"])
            assert page.title() == "ED Shield Callout"
            page.get_by_role("button", name="Auto-rotate", exact=True).click()
            models = []
            for code in ("federation_corvette", "python", "krait_mkii", "anaconda", "cutter", "cobramkiii"):
                page.get_by_role("combobox", name="Demo ship model").select_option(code)
                page.wait_for_function("""code => {
                  const d=window.shipMonitorView?.diagnostics();
                  return d?.renderedShipCode===code && !d.modelLoading &&
                    d.renderedModelSource==='blender-base-hull' && d.triangles>5000;
                }""", arg=code, timeout=15000)
                models.append(code)
                if code == "federation_corvette":
                    page.screenshot(path=str(output / "dashboard.png"), full_page=True)
            assert not errors and not external, (errors, external)
            browser.close()
        result.update(native_window_responsive=True, version=state["version"], bundled_models=models,
                      demo_voice_enabled=False, external_ui_requests=external, javascript_errors=errors)
        result["voice"] = check_voice(bundle, python, output, environment)
        assert verify_manifest(bundle) == result["manifest_files"], "Testing mutated the portable bundle"
        result.update(ok=True, game_accessed=False, old_installation_required=False, venv_required=False)
    finally:
        if session is not None:
            handle = own_window(session["pid"])
            if handle:
                ctypes.windll.user32.PostMessageW(handle, 0x10, 0, 0)
            deadline = time.monotonic() + 10
            while session_file.exists() and time.monotonic() < deadline:
                time.sleep(.1)
            if session_file.exists():
                os.kill(session["pid"], 15)
        (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
