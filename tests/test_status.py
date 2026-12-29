from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ship_monitor.journal import ShipMetadata, event_timestamp, status_details
from ship_monitor.status import OfficialStatus, process_started_at
from ship_monitor.travel import TravelState


def write_status(path, flags=16):
    previous = path.stat().st_mtime_ns if path.exists() else 0
    path.write_text(json.dumps({"Flags": flags, "Fuel": {"FuelMain": 30.87, "FuelReservoir": 0.42},
                                "Pips": [8, 4, 0]}), encoding="utf-8")
    # These fixture writes can share a Windows clock tick. Give each intended
    # game revision a distinct timestamp instead of relying on test execution speed.
    revision = max(path.stat().st_mtime_ns, previous + 1_000_000)
    os.utime(path, ns=(revision, revision))


def test_unchanged_file_keeps_all_official_readouts_and_effects_for_ten_minutes(tmp_path, monkeypatch):
    path = tmp_path / "Status.json"
    write_status(path)
    os.utime(path, (100, 100))  # Deliberately very old: mtime is not our heartbeat.
    feed = OfficialStatus(path)
    travel = TravelState()
    feed.poll(0)
    initial_version = feed.version

    def unexpected_read(*_args, **_kwargs):
        pytest.fail("An unchanged status file was unnecessarily reparsed")

    monkeypatch.setattr(Path, "read_text", unexpected_read)
    for tick in range(2401):
        now = tick / 4
        feed.poll(now)
        status = feed.snapshot(now, connected=True)
        details = status_details(status, now + 1000, observed=True)
        travel.update(status, now + 1000, feed.version, connected=True, now=now, observed=True)
        assert details["fuel_main"] == 30.87
        assert details["pips"] == [4, 2, 0]
        assert details["flags"]["supercruise"] is True
        assert travel.snapshot(now)["mode"] == "supercruise"
        assert feed.version == initial_version


def test_real_exit_updates_immediately_without_waiting_for_a_timeout(tmp_path):
    path = tmp_path / "Status.json"
    write_status(path)
    feed, travel = OfficialStatus(path), TravelState()
    for now, flags in [(0, 16), (10, 0), (20, 1 << 30), (21, 16)]:
        write_status(path, flags)
        feed.poll(now)
        travel.update(feed.snapshot(now, connected=True), 0, feed.version,
                      connected=True, now=now, observed=True)
        expected = {16: "supercruise", 0: "normal", 1 << 30: "hyperspace"}[flags]
        assert travel.snapshot(now)["mode"] == expected


def test_missing_file_stalled_polling_and_process_exit_do_not_keep_a_snapshot_live(tmp_path):
    path = tmp_path / "Status.json"
    write_status(path)
    feed = OfficialStatus(path)
    feed.poll(0)
    assert feed.snapshot(0, connected=True)
    assert feed.snapshot(0, connected=False) is None
    assert feed.snapshot(2, connected=True) is None
    path.unlink()
    feed.poll(3)
    assert feed.snapshot(3, connected=True) is None


@pytest.mark.parametrize("bad", ["{", "[]", '{"Flags":true}', '{"Flags":-1}', '{"Flags":"16"}',
                                  '{"Flags":16,"Flags2":false}', '{"Flags":null}'])
def test_partial_or_invalid_writes_do_not_refresh_a_last_good_lease(tmp_path, bad):
    path = tmp_path / "Status.json"
    write_status(path)
    feed = OfficialStatus(path)
    feed.poll(0)
    old_version = feed.version
    path.write_text(bad, encoding="utf-8")
    feed.poll(0.25)
    assert feed.snapshot(0.25, connected=True)  # Brief in-place writes do not flash.
    feed.poll(2)
    assert feed.snapshot(2, connected=True) is None
    assert feed.version == old_version
    write_status(path)
    feed.poll(3)
    assert feed.snapshot(3, connected=True)


def test_previous_process_or_commander_status_is_rejected(tmp_path):
    path = tmp_path / "Status.json"
    write_status(path)
    os.utime(path, (100, 100))
    feed = OfficialStatus(path, not_before=101)
    feed.poll(0)
    assert feed.snapshot(0, connected=True) is None
    feed.require_after(200)
    write_status(path)
    os.utime(path, (201, 201))
    feed.poll(1)
    assert feed.snapshot(1, connected=True)


def test_shutdown_and_ship_changes_block_the_previous_revision(tmp_path):
    path = tmp_path / "Status.json"
    write_status(path)
    feed = OfficialStatus(path)
    feed.poll(0)
    feed.apply({"event": "Shutdown"})
    write_status(path, 0)
    feed.poll(1)
    assert feed.snapshot(1, connected=True) is None
    feed.apply({"event": "LoadGame"})
    assert feed.snapshot(1, connected=True) is None
    write_status(path, 1)
    feed.poll(2)
    assert feed.snapshot(2, connected=True)
    feed.apply({"event": "ShipyardSwap"})
    feed.poll(3)
    assert feed.snapshot(3, connected=True) is None
    write_status(path, 0)
    feed.poll(4)
    assert feed.snapshot(4, connected=True)
    feed.disconnect()
    feed.poll(5)
    assert feed.snapshot(5, connected=True) is None


def test_metadata_recovers_only_a_session_cutoff_not_historic_flight_state(tmp_path):
    event = {"event": "LoadGame", "timestamp": "2026-12-29T12:00:00Z", "Ship": "federation_corvette"}
    (tmp_path / "Journal.2026-12-29T120000.01.log").write_text(json.dumps(event) + "\n", encoding="utf-8")
    metadata = ShipMetadata()
    metadata.seed(tmp_path)
    assert metadata.session_started == event_timestamp(event)
    assert metadata.data["code"] == "federation_corvette"
    assert "travel" not in metadata.data
    assert event_timestamp({"timestamp": "not a timestamp"}) is None
    assert event_timestamp({"timestamp": "2026-12-29T12:00:00"}) is None
    assert process_started_at(object()) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows process creation time")
def test_creation_time_query_uses_a_borrowed_handle_without_game_access():
    current = ctypes.windll.kernel32.GetCurrentProcess
    current.restype = wintypes.HANDLE
    started = process_started_at(SimpleNamespace(handle=current()))
    assert started is not None and 0 <= time.time() - started < 300
