from __future__ import annotations

import json
import queue
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ship_monitor.storage import Settings
from ship_monitor.telemetry import TelemetryController, engine
from ship_monitor.travel import TravelState, status_travel


@pytest.mark.parametrize(("flags", "flags2", "expected"), [
    (0, 0, "normal"), (16, 0, "supercruise"), (1 << 30, 0, "hyperspace"),
    (16 | (1 << 30), 0, "hyperspace"), (1 << 17, 0, "charging"),
    (0, 1 << 19, "charging"), (16, 1 << 20, "supercruise"),
    (1 | (1 << 30), 0, "normal"), (2 | 16, 0, "normal"),
    ((1 << 25) | 16, 0, "normal"), ((1 << 26) | 16, 0, "normal"),
    (16, 1, "normal"), (16, 2, "normal"), (16, 4, "normal"),
])
def test_official_flight_flags(flags, flags2, expected):
    assert status_travel({"Flags": flags, "Flags2": flags2}, 0.5) == expected


@pytest.mark.parametrize("status", [None, {}, {"Flags": True}, {"Flags": -1},
                                        {"Flags": "16"}, {"Flags": 16, "Flags2": True}])
def test_invalid_flags_are_not_guessed(status):
    assert status_travel(status, 0) is None


@pytest.mark.parametrize("age", [-1, 5.01, float("inf"), float("nan")])
def test_stale_or_invalid_status_age_is_not_live(age):
    assert status_travel({"Flags": 16}, age) is None


def test_countdown_needs_status_confirmation_and_arrival_blocks_old_jump_flags():
    travel = TravelState()
    travel.update({"Flags": 0}, 0, 100, connected=True, now=10)
    travel.apply({"event": "StartJump", "JumpType": "Hyperspace"}, 11)
    travel.update({"Flags": 0}, 1, 100, connected=True, now=11)
    assert travel.snapshot(11) == {"mode": "charging", "source": "journal"}
    travel.update({"Flags": 1 << 30}, 0, 101, connected=True, now=16)
    assert travel.snapshot(16)["mode"] == "hyperspace"
    travel.update(None, 20, 101, connected=True, now=30)
    assert travel.snapshot(30) == {"mode": "hyperspace", "source": "journal"}
    # A stalled loop is not permitted to keep that bounded transition alive.
    assert travel.snapshot(32)["mode"] == "unknown"
    travel.apply({"event": "FSDJump"}, 33)
    travel.update({"Flags": 1 << 30}, 0, 101, connected=True, now=33)
    assert travel.snapshot(33)["mode"] == "supercruise"
    travel.update({"Flags": 16}, 0, 102, connected=True, now=34)
    assert travel.snapshot(34)["source"] == "status"
    travel.apply({"event": "SupercruiseExit"}, 35)
    travel.update({"Flags": 16}, 0, 102, connected=True, now=35)
    assert travel.snapshot(35)["mode"] == "normal"


def test_cancelled_or_unconfirmed_jump_never_invents_a_tunnel():
    travel = TravelState()
    travel.update({"Flags": 0}, 0, 1, connected=True, now=0)
    travel.apply({"event": "StartJump", "JumpType": "Hyperspace"}, 1)
    assert travel.snapshot(7)["mode"] == "unknown"
    travel.update({"Flags": 0}, 0, 2, connected=True, now=7)
    assert travel.snapshot(7)["mode"] == "normal"
    travel.update(None, 8, 2, connected=True, now=15)
    assert travel.snapshot(15)["mode"] == "unknown"


def test_confirmed_transition_is_bounded_and_process_exit_clears_it():
    travel = TravelState()
    travel.apply({"event": "StartJump", "JumpType": "Hyperspace"}, 0)
    travel.update({"Flags": 1 << 30}, 0, 1, connected=True, now=5)
    travel.update(None, 10, 1, connected=True, now=80)
    assert travel.snapshot(80)["mode"] == "hyperspace"
    travel.update(None, 100, 1, connected=True, now=100)
    assert travel.snapshot(100)["mode"] == "unknown"
    travel.update({"Flags": 1 << 30}, 0, 2, connected=True, now=101)
    travel.update(None, 0, 2, connected=False, now=102)
    assert travel.snapshot(102)["mode"] == "unknown"


def test_startup_does_not_replay_historical_travel_or_infer_it_from_location():
    travel = TravelState()
    assert travel.snapshot(1)["mode"] == "unknown"
    travel.apply({"event": "FSDTarget", "StarSystem": "Sol"}, 2)
    travel.apply({"event": "Location", "StarSystem": "Sol"}, 2)
    assert travel.snapshot(2)["mode"] == "unknown"
    # Fresh status can recover a launch already in supercruise without journal replay.
    travel.update({"Flags": 16}, 0, 1, connected=True, now=3)
    assert travel.snapshot(3)["mode"] == "supercruise"
    assert travel.snapshot(9)["mode"] == "unknown"


def test_shutdown_cannot_be_overridden_by_old_status_until_a_new_session():
    travel = TravelState()
    travel.update({"Flags": 1 << 30}, 0, 1, connected=True, now=0)
    travel.apply({"event": "Shutdown"}, 1)
    travel.update({"Flags": 1 << 30}, 0, 2, connected=True, now=2)
    assert travel.snapshot(2)["mode"] == "unknown"
    travel.apply({"event": "LoadGame"}, 3)
    travel.update({"Flags": 0}, 0, 3, connected=True, now=3)
    assert travel.snapshot(3)["mode"] == "normal"


@pytest.mark.parametrize("event", [
    {"event": "StartJump", "JumpType": "Supercruise"},
    {"event": "StartJump", "JumpType": "Hyperspace", "Taxi": True},
    {"event": "StartJump", "JumpType": "Hyperspace", "Multicrew": True},
    {"event": "StartJump", "JumpType": "unknown"},
])
def test_other_jumps_are_not_hyperspace(event):
    travel = TravelState()
    travel.apply(event, 0)
    assert travel.snapshot(0)["mode"] != "hyperspace"


def test_demo_travel_selection_is_explicit_and_live_cannot_be_overridden():
    class Silent:
        def set_live(self, _value): pass
        def discard_combat(self): pass

    monitor = TelemetryController(Silent())
    with pytest.raises(ValueError, match="follows your commander"):
        monitor.set_demo_travel("hyperspace")
    monitor.set_mode("demo")
    monitor.set_demo_travel("hyperspace")
    assert monitor.snapshot()["demo_travel"] == "hyperspace"
    with pytest.raises(ValueError, match="Unknown"):
        monitor.set_demo_travel("invalid")
    monitor.set_mode("live")
    assert monitor.snapshot()["travel"]["mode"] == "unknown"


def test_travel_effect_setting_does_not_disable_saved_voice(tmp_path):
    settings = Settings(tmp_path)
    settings.save(voice_enabled=True, voice="af_bella")
    settings.save(travel_effects=False)
    saved = Settings(tmp_path).values
    assert saved["voice_enabled"] is True and saved["voice"] == "af_bella"
    assert saved["travel_effects"] is False


@pytest.mark.parametrize("kind", ["shield", "hull"])
def test_travel_state_changes_preserve_all_threshold_callout_phrases(kind):
    class Recorder:
        def __init__(self): self.lines = []
        def speak(self, text, _category): self.lines.append(text)

    speech = Recorder()
    monitor = TelemetryController(speech)
    state = engine.make_state(monitor.config)
    state.baseline(1.0, hull_ratio=1.0)
    levels = list(range(90, 0, -10))
    for index, pct in enumerate(levels):
        flags = [0, 16, 1 << 30][index % 3]
        monitor._travel.update({"Flags": flags}, 0, index, connected=True, now=index)
        sample = engine.ShieldSample(pct / 100 if kind == "shield" else 1.0,
                                     pct / 100 if kind == "hull" else 1.0,
                                     1000, None, 1, 2, time.monotonic())
        for _ in range(monitor.config.confirm_samples):
            monitor._announcements(sample, state, 0, demo=False)
    prefix = "Shields are at" if kind == "shield" else "Hull is at"
    assert speech.lines == [f"{prefix} {pct} percent" for pct in levels]


def test_travel_reaches_ui_without_a_shield_reader_and_clears_on_exit(monkeypatch, tmp_path):
    events = queue.Queue()
    status_file = tmp_path / "Status.json"
    status_file.write_text(json.dumps({"Flags": 16}), encoding="utf-8")

    class Silent:
        def set_live(self, _value): pass
        def discard_combat(self): pass

    class Watcher:
        journal_dir = tmp_path
        def __init__(self, *_args): pass
        def read_status(self): pass
        def poll_journal(self):
            result = []
            while not events.empty():
                result.append(events.get_nowait())
            return result

    class Process:
        exe_path = "fake"
        running = True
        def alive(self): return self.running
        def close(self): pass

    proc = Process()
    monkeypatch.setattr(engine, "StatusWatcher", Watcher)
    monkeypatch.setattr(engine, "find_game_pids", lambda: [123] if proc.running else [])
    monkeypatch.setattr(engine.ProcessMemory, "open", lambda _pid: proc)
    monkeypatch.setattr(engine, "sha256_file", lambda _path: "unsupported-test-build")
    monitor = TelemetryController(Silent(), journal_dir=str(tmp_path))

    def wait_for(mode):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if monitor.snapshot()["travel"]["mode"] == mode:
                return
            time.sleep(0.01)
        pytest.fail(f"Travel state did not become {mode}")

    try:
        monitor.start()
        wait_for("supercruise")
        assert monitor.snapshot()["shield_pct"] is None
        events.put({"event": "StartJump", "JumpType": "Hyperspace"})
        wait_for("charging")
        status_file.write_text(json.dumps({"Flags": 1 << 30}), encoding="utf-8")
        wait_for("hyperspace")
        events.put({"event": "FSDJump"})
        wait_for("supercruise")
        proc.running = False
        wait_for("unknown")
    finally:
        monitor.close()


def test_observed_unchanged_supercruise_does_not_expire_with_file_age():
    travel = TravelState()
    for tick in range(2401):
        now = tick / 4
        travel.update({"Flags": 16}, now + 10, 1, connected=True, now=now, observed=True)
        assert travel.snapshot(now)["mode"] == "supercruise"
    # Polling must still be alive: it is not enough for an old file to exist.
    assert travel.snapshot(602)["mode"] == "unknown"


def test_observed_journal_transition_survives_unchanged_pre_transition_status():
    travel = TravelState()
    travel.update({"Flags": 0}, 0, 1, connected=True, now=0, observed=True)
    travel.apply({"event": "SupercruiseEntry"}, 1)
    for now in [1, 5, 10, 30, 60]:
        travel.update({"Flags": 0}, now, 1, connected=True, now=now, observed=True)
        assert travel.snapshot(now)["mode"] == "supercruise"
    travel.apply({"event": "SupercruiseExit"}, 61)
    travel.update({"Flags": 0}, 61, 1, connected=True, now=61, observed=True)
    assert travel.snapshot(61)["mode"] == "normal"
    travel.update({"Flags": 0}, 0, 2, connected=True, now=62, observed=True)
    assert travel.snapshot(62) == {"mode": "normal", "source": "status"}


@pytest.mark.parametrize(("flags", "timeout"), [(1 << 30, 90), (1 << 17, 30)])
def test_observed_transient_flags_have_no_five_second_blink_but_remain_bounded(flags, timeout):
    travel = TravelState()
    for now in [0, 5, 7, 10, 15]:
        travel.update({"Flags": flags}, now, 1, connected=True, now=now, observed=True)
        assert travel.snapshot(now)["mode"] != "unknown"
    travel.update({"Flags": flags}, timeout + 1, 1, connected=True, now=timeout + 1, observed=True)
    assert travel.snapshot(timeout + 1)["mode"] == "unknown"


def test_observed_source_loss_clears_travel_even_when_game_process_is_alive():
    travel = TravelState()
    travel.update({"Flags": 16}, 0, 1, connected=True, now=0, observed=True)
    travel.update(None, 0, 1, connected=True, now=2, observed=True)
    assert travel.snapshot(2)["mode"] == "unknown"
    travel.update({"Flags": 16}, 2, 1, connected=True, now=3, observed=True)
    assert travel.snapshot(3)["mode"] == "supercruise"
