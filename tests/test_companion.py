from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ship_monitor.journal import ShipMetadata, finite, ship_label, status_details
from ship_monitor.server import DesktopServer
from ship_monitor.storage import Settings
from ship_monitor.telemetry import TelemetryController, demo_sample, engine


class SilentSpeech:
    def __init__(self):
        self.live = False
        self.spoken = []
        self.discarded = 0

    def set_live(self, value):
        self.live = value

    def discard_combat(self):
        self.discarded += 1

    def speak(self, text, category):
        self.spoken.append((text, category))


def wait_until(predicate, timeout=3):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        threading.Event().wait(0.01)
    raise AssertionError("Expected condition did not become true")


def test_settings_are_isolated_atomic_and_validated(tmp_path):
    original = tmp_path / "original"
    original.mkdir()
    sentinel = original / "config.json"
    sentinel.write_text('{"hud":{"x":320}}')
    settings = Settings(tmp_path / "companion")
    assert settings.values["voice_enabled"] is False
    settings.save(always_on_top=True)
    assert Settings(tmp_path / "companion").values["always_on_top"] is True
    assert sentinel.read_text() == '{"hud":{"x":320}}'
    assert not list(settings.directory.glob("*.tmp"))
    with pytest.raises(ValueError):
        settings.save(always_on_top="yes")


def test_settings_ignore_bad_types_and_corrupt_json(tmp_path):
    (tmp_path / "settings.json").write_text('{"voice_enabled":"true","voice":"af_bella"}')
    assert Settings(tmp_path).values["voice_enabled"] is False
    (tmp_path / "settings.json").write_text("not json")
    assert Settings(tmp_path).values["always_on_top"] is False


@pytest.mark.parametrize("value", [None, "bad", float("nan"), float("inf"), -1, True])
def test_nonfinite_and_invalid_values_are_not_shown(value):
    assert finite(value) is None


def test_metadata_seeds_existing_loadout_without_replaying_alerts(tmp_path):
    events = [
        {"event": "Loadout", "Ship": "krait_mkii", "ShipName": "Asteria", "ShipIdent": "AS-01", "FuelCapacity": {"Main": 32}},
        {"event": "Location", "StarSystem": "Sol", "StationName": "Galileo"},
        {"event": "HullDamage", "Health": 0.2},
    ]
    path = tmp_path / "Journal.2026-12-29T120000.01.log"
    path.write_text("\n".join(json.dumps(event) for event in events) + "\nnot json\n")
    metadata = ShipMetadata()
    metadata.seed(tmp_path)
    assert metadata.data == {"code": "krait_mkii", "name": "Asteria", "type": "Krait Mk II", "ident": "AS-01",
                             "system": "Sol", "location": "Galileo", "fuel_capacity": 32}
    metadata.apply({"event": "ShipyardSwap", "ShipType": "python"})
    assert metadata.data["name"] == "Your vessel"
    assert metadata.data["code"] == "python"
    assert metadata.data["fuel_capacity"] is None
    assert ship_label("future_ship") == "Future Ship"


def test_official_status_has_correct_pips_and_staleness():
    status = {"Fuel": {"FuelMain": 15.25, "FuelReservoir": 0.6}, "Flags": 4 | 64, "Pips": [4, 2, 6]}
    detail = status_details(status, 0.5)
    assert detail["pips"] == [2, 1, 3]
    assert detail["flags"]["gear"] is True
    assert detail["flags"]["cargo_scoop"] is False
    assert status_details(status, 6)["fuel_main"] is None
    assert status_details({"Pips": [8, "oops", 4]}, 0)["pips"] is None


@pytest.mark.parametrize("elapsed", [0, 9, 24, 31, 37, 60, 65, 66, 130])
def test_demo_values_are_bounded(elapsed):
    shield, hull, maximum = demo_sample(elapsed)
    assert 0 <= shield <= 1 and 0 <= hull <= 1 and maximum > 0


def test_demo_never_opens_game_or_speaks(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Demo tried to access the game")
    monkeypatch.setattr(engine, "find_game_pids", forbidden)
    speech = SilentSpeech()
    monitor = TelemetryController(speech, demo=True)
    try:
        monitor.start()
        wait_until(lambda: monitor.snapshot()["shield_pct"] is not None)
        snapshot = monitor.snapshot()
        assert snapshot["mode"] == "demo"
        assert snapshot["ship"]["name"] == "Asteria"
        assert not speech.spoken and not speech.live
        assert snapshot["history"]
        assert "simulated" in snapshot["events"][0]["text"].lower()
    finally:
        monitor.close()
    assert not monitor._thread.is_alive()


def test_stale_snapshot_never_labels_frozen_data_live():
    monitor = TelemetryController(SilentSpeech())
    sample = engine.ShieldSample(0.8, 0.9, 1000, None, 1, 2, time.monotonic())
    monitor._publish(sample, ShipMetadata(), status_details(None, 0), demo=False, generation=0)
    monitor._last_received = time.monotonic() - 2
    snapshot = monitor.snapshot()
    assert snapshot["mode"] == "stale"
    assert snapshot["shield_pct"] is None
    assert snapshot["hull_pct"] is None


def test_late_old_source_cannot_overwrite_new_source():
    speech = SilentSpeech()
    monitor = TelemetryController(speech)
    sample = engine.ShieldSample(0.8, 0.9, 1000, None, 1, 2, time.monotonic())
    monitor.set_mode("demo")
    monitor._publish(sample, ShipMetadata(), status_details(None, 0), demo=False, generation=0)
    monitor._waiting("error", "old error", generation=0)
    monitor._event("old event", generation=0)
    snapshot = monitor.snapshot()
    assert snapshot["mode"] == "demo" and snapshot["shield_pct"] is None
    assert not snapshot["events"]
    assert not speech.live


def test_live_uses_copied_reader_and_fails_closed_on_unknown_build(monkeypatch, tmp_path):
    class Process:
        exe_path = "fake"
        closed = False

        def alive(self):
            return True

        def close(self):
            self.closed = True
    proc = Process()
    monkeypatch.setattr(engine, "find_game_pids", lambda: [123])
    monkeypatch.setattr(engine.ProcessMemory, "open", lambda _pid: proc)
    monkeypatch.setattr(engine, "sha256_file", lambda _path: "unknown-build")
    monitor = TelemetryController(SilentSpeech(), journal_dir=str(tmp_path))
    try:
        monitor.start()
        wait_until(lambda: monitor.snapshot()["mode"] == "unsupported")
        assert monitor.snapshot()["shield_pct"] is None
        assert not monitor.snapshot()["history"]
    finally:
        monitor.close()
    assert proc.closed


def test_live_first_sample_baselines_silently(monkeypatch, tmp_path):
    class Process:
        exe_path = "fake"
        def alive(self): return True
        def close(self): pass

    class Reader:
        live_status = None
        def __init__(self, *_args, **_kwargs): pass
        def poll(self, *_args):
            return engine.ShieldSample(0.24, 0.43, 1000, None, 123, 456, time.monotonic())

    monkeypatch.setattr(engine, "find_game_pids", lambda: [123])
    monkeypatch.setattr(engine.ProcessMemory, "open", lambda _pid: Process())
    monkeypatch.setattr(engine, "sha256_file", lambda _path: next(iter(engine.BUILD_PROFILES)))
    monkeypatch.setattr(engine, "ShieldMemoryReader", Reader)
    speech = SilentSpeech()
    monitor = TelemetryController(speech, journal_dir=str(tmp_path))
    try:
        monitor.start()
        wait_until(lambda: monitor.snapshot()["mode"] == "live")
        assert monitor.snapshot()["shield_pct"] == 24
        assert not speech.spoken
        assert speech.live
    finally:
        monitor.close()


def test_server_is_loopback_scoped_and_rejects_cross_origin_or_traversal(tmp_path):
    class App:
        def __init__(self): self.actions = []
        def snapshot(self): return {"mode": "demo"}
        def action(self, payload): self.actions.append(payload)
    (tmp_path / "index.html").write_text("<h1>Ship</h1>")
    outside = tmp_path.parent / "private.txt"
    outside.write_text("not public")
    app = App()
    server = DesktopServer(app, tmp_path)
    server.start()
    try:
        assert server.http.server_address[0] == "127.0.0.1"
        with urlopen(server.url) as response:
            assert response.read() == b"<h1>Ship</h1>"
            assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        with urlopen(server.url + "api/state") as response:
            assert json.load(response) == {"mode": "demo"}
        bad = [
            Request(server.url + "api/state", headers={"Origin": "http://evil.test"}),
            Request(server.url + "api/state", headers={"Host": "evil.test"}),
            Request(f"http://{server.authority}/api/state"),
            Request(server.url + "%2e%2e/private.txt"),
        ]
        for request in bad:
            with pytest.raises(HTTPError) as error:
                urlopen(request)
            assert error.value.code in {403, 404}
        request = Request(server.url + "api/action", data=b'{"action":"mode","value":"demo"}',
                          headers={"Content-Type": "application/json"})
        with urlopen(request) as response:
            assert json.load(response) == {"ok": True}
        assert app.actions == [{"action": "mode", "value": "demo"}]
        with pytest.raises(HTTPError) as error:
            urlopen(Request(server.url + "api/action", data=b"{}"))
        assert error.value.code == 400
    finally:
        server.close()


def test_vendored_engine_snapshot_is_unmodified():
    # When developed alongside the original, verify the copied engine is byte-identical.
    source = ROOT / "legacy" / "ed_shield_callout.py"
    if source.is_file():
        assert hashlib.sha256(source.read_bytes()).digest() == hashlib.sha256((ROOT / "vendor" / source.name).read_bytes()).digest()
    assert engine.SCRIPT_DIR == ROOT / "vendor"


def test_local_base_hull_is_served_as_binary_but_blender_sources_stay_private(tmp_path):
    class App:
        def snapshot(self): return {"mode": "demo"}

    binary = b"glTF\x02\x00\x00\x00binary-test-fixture"
    (tmp_path / "corvette.glb").write_bytes(binary)
    (tmp_path / "source.blend").write_bytes(b"not a runtime asset")
    server = DesktopServer(App(), tmp_path)
    server.start()
    try:
        with urlopen(server.url + "corvette.glb") as response:
            assert response.headers["Content-Type"] == "model/gltf-binary"
            assert response.read() == binary
            assert response.headers["Cache-Control"] == "no-store"
        with pytest.raises(HTTPError) as error:
            urlopen(server.url + "source.blend")
        assert error.value.code == 404
    finally:
        server.close()


def test_speech_uses_copied_worker_and_private_output_paths(monkeypatch, tmp_path):
    from ship_monitor import speech as module

    assets = tmp_path / "read-only-assets"
    instances = []

    class Voice:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.lines = []
            self.closed = False
            instances.append(self)

        def prewarm(self): return True
        def close(self, **_kwargs): self.closed = True
        def discard_pending_combat(self): pass
        def speak(self, text, **kwargs): self.lines.append((text, kwargs))

    monkeypatch.setattr(module, "discover_assets", lambda *_args: assets)
    monkeypatch.setattr(module.engine, "KokoroTts", Voice)
    directory = tmp_path / "companion"
    speech = module.SpeechService(directory)
    try:
        assert speech.snapshot()["enabled"] is False
        assert not instances
        speech.set_enabled(True)
        wait_until(lambda: speech.snapshot()["status"] == "ready")
        voice = instances[0]
        assert voice.kwargs["cache_dir"] == directory / "voice-cache"
        assert voice.kwargs["worker_script"] == ROOT / "vendor" / "kokoro_worker.py"
        assert voice.kwargs["model_path"].is_relative_to(assets)
        assert voice._tmp_dir == directory / "voice-temp"
        assert not assets.exists()  # The test's read-only input was never created or changed.
        speech.speak("not live", "shield_warning")
        assert not voice.lines
        speech.set_live(True)
        speech.speak("live warning", "shield_warning")
        assert voice.lines[0][0] == "live warning"
        speech.set_enabled(False)
        wait_until(lambda: voice.closed)
    finally:
        speech.close()
    assert not speech._worker.is_alive()


def test_failed_voice_start_can_retry_without_blocking_telemetry(monkeypatch, tmp_path):
    from ship_monitor import speech as module

    monkeypatch.setattr(module, "discover_assets", lambda *_args: tmp_path)
    attempts = []

    class Voice:
        def __init__(self, **_kwargs): attempts.append(self)
        def prewarm(self): return len(attempts) > 1
        def close(self, **_kwargs): pass
        def discard_pending_combat(self): pass

    monkeypatch.setattr(module.engine, "KokoroTts", Voice)
    speech = module.SpeechService(tmp_path / "companion")
    try:
        speech.set_enabled(True)
        wait_until(lambda: speech.snapshot()["status"] == "error")
        assert speech.snapshot()["enabled"] is False
        speech.set_enabled(True)
        wait_until(lambda: speech.snapshot()["status"] == "ready")
        assert len(attempts) == 2
    finally:
        speech.close()


def test_native_decoration_is_queued_without_cross_thread_window_writes(monkeypatch):
    from app import configure_native

    queued = []
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Action=lambda callback: callback))
    monkeypatch.setitem(sys.modules, "System.Drawing", SimpleNamespace(Icon=lambda path: path))

    class Native:
        def BeginInvoke(self, callback):
            queued.append(callback)

        @property
        def Icon(self):
            raise AssertionError("Native controls were accessed on the calling thread")

        @Icon.setter
        def Icon(self, _value):
            raise AssertionError("Native controls were accessed on the calling thread")

    configure_native(SimpleNamespace(native=Native()))
    assert len(queued) == 1


def test_identity_survives_renaming_and_is_canonical():
    metadata = ShipMetadata()
    metadata.apply({"event": "LoadGame", "Ship": " Federation_Corvette ", "ShipName": "Verdict"})
    assert metadata.data["code"] == "federation_corvette"
    assert metadata.data["type"] == "Federal Corvette"
    metadata.apply({"event": "SetUserShipName", "ShipName": "New name"})
    assert metadata.data["code"] == "federation_corvette"
    assert metadata.data["name"] == "New name"
    metadata.apply({"event": "Loadout", "Ship": "   "})
    assert metadata.data["code"] == "federation_corvette"
    metadata.apply({"event": "ShipyardSwap", "ShipType": "krait_mkii", "ShipType_Localised": "Krait Mk II"})
    assert metadata.data["code"] == "krait_mkii"
    assert metadata.data["name"] == "Your vessel"


def test_native_pin_changes_are_queued_without_cross_thread_writes(monkeypatch):
    from app import set_native_topmost

    queued = []
    on_ui_thread = False
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Action=lambda callback: callback))

    class Window:
        native = SimpleNamespace(BeginInvoke=queued.append)
        _on_top = False

        @property
        def on_top(self):
            return self._on_top

        @on_top.setter
        def on_top(self, enabled):
            assert on_ui_thread, "Pin setter was called from a background thread"
            self._on_top = enabled

    window = Window()
    set_native_topmost(window, True)
    assert window.on_top is False and len(queued) == 1
    on_ui_thread = True
    queued.pop()()
    assert window.on_top is True


def test_all_known_ship_names_have_a_model_profile():
    import re

    from ship_monitor.journal import SHIP_NAMES

    source = (ROOT / "web" / "ship-models.js").read_text(encoding="utf-8")
    codes = set(re.findall(r"^  (\w+): profile\(", source, re.MULTILINE))
    assert codes == set(SHIP_NAMES)


def test_demo_switches_model_without_game_access_or_old_source_leak(monkeypatch):
    monkeypatch.setattr(engine, "find_game_pids", lambda: pytest.fail("Demo accessed the game"))
    monitor = TelemetryController(SilentSpeech(), demo=True)
    try:
        monitor.start()
        wait_until(lambda: monitor.snapshot()["ship"]["code"] == "federation_corvette")
        old_generation = monitor._generation
        monitor.set_demo_ship("type9")
        wait_until(lambda: monitor.snapshot()["ship"]["code"] == "type9")
        assert monitor.snapshot()["ship"]["type"] == "Type-9 Heavy"
        old = ShipMetadata()
        old.apply({"event": "Loadout", "Ship": "federation_corvette"})
        monitor._metadata(old, old_generation)
        assert monitor.snapshot()["ship"]["code"] == "type9"
        with pytest.raises(ValueError, match="Unknown"):
            monitor.set_demo_ship("future_ship")
    finally:
        monitor.close()


def test_live_cannot_be_overridden_by_demo_ship_selection():
    monitor = TelemetryController(SilentSpeech())
    with pytest.raises(ValueError, match="follows your commander"):
        monitor.set_demo_ship("python")


def test_ship_changes_reach_ui_while_game_reader_is_not_attached(monkeypatch, tmp_path):
    import queue
    events = queue.Queue()

    class Watcher:
        journal_dir = tmp_path
        status = None
        status_mtime = 0
        def __init__(self, *_args): pass
        def read_status(self): pass
        def poll_journal(self):
            result = []
            while not events.empty():
                result.append(events.get_nowait())
            return result

    monkeypatch.setattr(engine, "StatusWatcher", Watcher)
    monkeypatch.setattr(engine, "find_game_pids", list)
    monitor = TelemetryController(SilentSpeech(), journal_dir=str(tmp_path))
    try:
        monitor.start()
        wait_until(lambda: monitor.snapshot()["message"] == "Waiting for Elite Dangerous")
        events.put({"event": "ShipyardSwap", "ShipType": "python"})
        wait_until(lambda: monitor.snapshot()["ship"]["code"] == "python")
        assert monitor.snapshot()["shield_pct"] is None
        events.put({"event": "Loadout", "Ship": "federation_corvette"})
        wait_until(lambda: monitor.snapshot()["ship"]["code"] == "federation_corvette")
    finally:
        monitor.close()


def test_shield_ripple_epoch_changes_on_entity_or_connection_rebaseline_not_each_sample():
    monitor = TelemetryController(SilentSpeech())
    metadata = ShipMetadata()

    def publish(ratio, entity=10):
        sample = engine.ShieldSample(ratio, 1, 7000, None, entity, 2, time.monotonic())
        monitor._publish(sample, metadata, status_details(None, 0), demo=False, generation=0)
        return monitor.snapshot()["shield_epoch"]

    initial = publish(.9)
    assert publish(.8) == initial
    swapped = publish(.3, entity=11)
    assert swapped > initial
    monitor._waiting("stale", "fixture gap", 0, metadata)
    assert publish(.2, entity=11) > swapped


def test_shield_ripple_setting_is_boolean_persistent_and_independent_of_speech(monkeypatch, tmp_path):
    from app import Application
    from ship_monitor.speech import SpeechService

    monkeypatch.setattr(SpeechService, "set_enabled", lambda *_: pytest.fail("Ripple toggle changed speech"))
    app = Application(tmp_path, demo=True, native=False)
    try:
        assert app.snapshot()["shield_ripples"] is True
        for value in (False, True, False):
            app.action({"action": "shield_ripples", "value": value})
            assert Settings(tmp_path).values["shield_ripples"] is value
            assert app.snapshot()["shield_ripples"] is value
            assert app.snapshot()["speech"]["enabled"] is False
        for invalid in ("true", 1, None):
            with pytest.raises(ValueError, match="boolean"):
                app.action({"action": "shield_ripples", "value": invalid})
    finally:
        app.close()
