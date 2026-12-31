"""Adapt the existing verified reader, without running or changing the old app."""
from __future__ import annotations

import copy
import logging
import threading
import time
from collections import deque
from itertools import pairwise

from vendor import ed_shield_callout as engine

from .journal import SHIP_NAMES, ShipMetadata, finite, status_details
from .recharge import ShieldRecharge
from .status import OfficialStatus, process_started_at
from .travel import MODES as TRAVEL_MODES
from .travel import TravelState

LOG = logging.getLogger(__name__)
RESET_EVENTS = {"Loadout", "ShipyardSwap", "Resurrect", "Died"}
DEMO_PERIOD = 66.0


def reader_config(journal_dir: str = "", overrides: dict | None = None) -> engine.AppConfig:
    raw = copy.deepcopy(engine.DEFAULT_CONFIG)
    if overrides:
        raw = engine._deep_merge(raw, overrides)
    raw["hud"]["enabled"] = False
    raw["tts"]["enabled"] = False
    raw["journal_dir"] = journal_dir
    return engine.validate_config(raw)


def demo_sample(elapsed: float) -> tuple[float, float, float]:
    """An explicitly labelled, repeatable shields-loss/recovery demonstration."""
    phase = elapsed % DEMO_PERIOD
    keyframes = [(0, 88.4), (9, 88.4), (24, 24.0), (31, 0.0), (37, 0.0), (60, 100.0), (66, 88.4)]
    shield = 88.4
    for (t0, p0), (t1, p1) in pairwise(keyframes):
        if t0 <= phase <= t1:
            shield = p0 + (p1 - p0) * ((phase - t0) / (t1 - t0))
            break
    hull = 96.2 if phase < 31 else (91.8 if phase < 60 else 96.2)
    return shield / 100.0, hull / 100.0, 7195.0


class TelemetryController:
    def __init__(self, speech, *, journal_dir: str = "", demo: bool = False, reader_overrides: dict | None = None):
        self.speech = speech
        self.config = reader_config(journal_dir, reader_overrides)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._changed = threading.Event()
        self._generation = 0
        self._requested = "demo" if demo else "live"
        self._demo_ship = "federation_corvette"
        self._demo_travel = "normal"
        self._travel = TravelState()
        self._thread: threading.Thread | None = None
        self._events: deque[dict] = deque(maxlen=60)
        self._history: deque[dict] = deque(maxlen=120)
        self._event_id = 0
        self._last_history = 0.0
        self._last_received: float | None = None
        self._shield_epoch = 0
        self._shield_source = None
        self._recharge = ShieldRecharge()
        self._state = self._blank("demo" if demo else "waiting", "Starting ship monitor")

    @staticmethod
    def _blank(mode: str, message: str) -> dict:
        return {
            "mode": mode, "message": message, "shield_pct": None, "hull_pct": None,
            "shield_mj": None, "shield_max_mj": None, "shields_up": None,
            "shield_online": None, "shield_eta_s": None, "shield_recharging": False,
            "fuel_main": None, "fuel_reservoir": None, "pips": None, "flags": None,
            "ship": dict(ShipMetadata().data), "telemetry_hz": 20, "model": "stylized",
            "last_sample_at": None,
        }

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="ship-telemetry", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._changed.set()
        if self._thread is not None:
            self._thread.join(timeout=4.0)

    def snapshot(self) -> dict:
        with self._lock:
            result = copy.deepcopy(self._state)
            result.update(requested_mode=self._requested, demo_ship=self._demo_ship,
                          demo_travel=self._demo_travel, travel=self._travel.snapshot(time.monotonic()),
                          events=list(self._events), history=list(self._history))
            result["sample_age_ms"] = None if self._last_received is None else round((time.monotonic() - self._last_received) * 1000)
            # Even if a reader call stalls, stale numbers must not look live.
            if result["mode"] == "live" and (result["sample_age_ms"] or 0) >= 1500:
                for key in ("shield_pct", "hull_pct", "shield_mj", "shield_max_mj", "shields_up",
                            "fuel_main", "fuel_reservoir", "pips", "flags"):
                    result[key] = None
                result.update(mode="stale", message="Waiting for fresh ship telemetry",
                              shield_online=None, shield_eta_s=None, shield_recharging=False)
            return result

    def set_mode(self, mode: str) -> None:
        if mode not in {"live", "demo"}:
            raise ValueError("Mode must be live or demo")
        with self._lock:
            if mode == self._requested:
                return
            self._requested = mode
            self._generation += 1
            self._state = self._blank("demo" if mode == "demo" else "waiting", "Switching data source")
            self._history.clear()
            self._events.clear()
            self._last_received = None
            self._last_history = 0.0
            self._travel = TravelState()
            self.speech.set_live(False)
            self.speech.discard_combat()
            self._changed.set()

    def _active(self, generation: int) -> bool:
        return not self._stop.is_set() and generation == self._generation

    def set_demo_ship(self, code: str) -> None:
        with self._lock:
            if self._requested != "demo":
                raise ValueError("Ship selection is only available in demo mode; live mode follows your commander")
            if not isinstance(code, str) or code not in SHIP_NAMES:
                raise ValueError("Unknown demonstration ship")
            if self._demo_ship == code:
                return
            self._demo_ship = code
            self._generation += 1
            self._state = self._blank("demo", "Switching demonstration vessel")
            self._history.clear()
            self._last_history = 0.0
            self._last_received = None
            self.speech.set_live(False)
            self.speech.discard_combat()
            self._changed.set()

    def _metadata(self, metadata: ShipMetadata, generation: int) -> None:
        """Identity stays current even while the shield reader is relocking."""
        with self._lock:
            if self._active(generation):
                self._state["ship"] = dict(metadata.data)

    def set_demo_travel(self, mode: str) -> None:
        with self._lock:
            if self._requested != "demo":
                raise ValueError("Travel previews are only available in demo mode; live mode follows your commander")
            if not isinstance(mode, str) or mode not in TRAVEL_MODES:
                raise ValueError("Unknown demonstration travel mode")
            self._demo_travel = mode
            self._changed.set()

    def _travel_update(self, status: dict | None, version, events: list[dict], *, connected: bool,
                       generation: int) -> None:
        with self._lock:
            if self._active(generation):
                now = time.monotonic()
                for event in events:
                    self._travel.apply(event, now)
                self._travel.update(status, 0, version, connected=connected, now=now, observed=True)

    def _wait(self, seconds: float) -> None:
        self._changed.wait(max(0.0, seconds))
        self._changed.clear()

    def _event(self, message: str, kind: str = "info", *, generation: int) -> None:
        with self._lock:
            if not self._active(generation):
                return
            self._event_id += 1
            self._events.appendleft({"id": self._event_id, "text": message[:240], "kind": kind,
                                     "time": time.time()})

    def _waiting(self, mode: str, message: str, generation: int, metadata: ShipMetadata | None = None) -> None:
        with self._lock:
            if not self._active(generation):
                return
            previous = self._state["mode"]
            self._state = self._blank(mode, message)
            if metadata:
                self._state["ship"] = dict(metadata.data)
            self.speech.set_live(False)
            if previous != mode:
                self._event(message, "warning" if mode in {"stale", "unsupported", "error"} else "info",
                            generation=generation)

    def _publish(self, sample: engine.ShieldSample, metadata: ShipMetadata, details: dict,
                 *, demo: bool, generation: int, shields_up: bool | None = None) -> None:
        with self._lock:
            if not self._active(generation):
                return
            shield = min(100.0, max(0.0, sample.ratio * 100.0))
            hull = None if sample.hull_ratio is None else min(100.0, max(0.0, sample.hull_ratio * 100.0))
            maximum = finite(sample.shield_max_mj)
            now = time.monotonic()
            source = (demo, generation, sample.entity, metadata.code, metadata.data["ident"], metadata.session_started)
            mode = "demo" if demo else "live"
            last_max = self._state["shield_max_mj"]
            capacity_changed = (last_max and maximum and abs(last_max - maximum) > last_max * 0.002)
            if (source != self._shield_source or self._state["mode"] != mode or capacity_changed
                    or self._last_received is None or not 0 <= now - self._last_received < 1.5):
                self._shield_epoch += 1
                self._shield_source = source
                self._recharge = ShieldRecharge()
            eta = self._recharge.update(now, shield, shields_up)
            self._state.update(
                mode=mode, message="Simulated flight · not game data" if demo else "Receiving live ship telemetry",
                shield_pct=shield, hull_pct=hull, shield_max_mj=maximum,
                shield_mj=None if maximum is None else sample.ratio * maximum,
                shields_up=shields_up, ship=dict(metadata.data), last_sample_at=time.time(), **details,
                shield_online=self._recharge.online, shield_eta_s=eta, shield_recharging=self._recharge.recharging,
                telemetry_hz=self.config.poll_hz, shield_epoch=self._shield_epoch,
            )
            self._last_received = now
            if now - self._last_history >= 0.5:
                self._history.append({"time": time.time(), "shield": round(shield, 2),
                                      "hull": None if hull is None else round(hull, 2)})
                self._last_history = now
            self.speech.set_live(not demo)

    def _announcements(self, sample: engine.ShieldSample, state: engine.ThresholdState,
                       generation: int, *, demo: bool) -> None:
        for announcement in [*state.update_announcements(sample.ratio),
                             *state.update_hull_announcements(sample.hull_ratio)]:
            with self._lock:
                if not self._active(generation):
                    return
                recovery = announcement.category == engine.ANNOUNCE_SHIELD_RECOVERY
                self._event(announcement.text, "recovery" if recovery else "warning", generation=generation)
                if not demo:
                    self.speech.speak(announcement.text, announcement.category)

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                generation, mode = self._generation, self._requested
            try:
                if mode == "demo":
                    self._run_demo(generation)
                else:
                    self._run_live(generation)
            except Exception:
                LOG.exception("Telemetry loop failed")
                with self._lock:
                    if self._active(generation):
                        self._travel.reset()
                self._waiting("error", "Reader unavailable; retrying. See this app's log.", generation)
                self._wait(2.0)

    def _run_demo(self, generation: int) -> None:
        metadata = ShipMetadata()
        with self._lock:
            code = self._demo_ship
        metadata.apply({"event": "Loadout", "Ship": code, "ShipName": "Asteria", "ShipIdent": "SM-001",
                        "FuelCapacity": {"Main": 32.0}})
        metadata.data.update(system="Demo sector", location="Simulated flight")
        state = engine.make_state(self.config)
        state.baseline(0.884, hull_ratio=0.962)
        self._event("Demo flight started. All readings on this screen are simulated.", generation=generation)
        start = time.monotonic()
        while self._active(generation):
            elapsed = time.monotonic() - start
            phase = elapsed % DEMO_PERIOD
            ratio, hull, maximum = demo_sample(elapsed)
            sample = engine.ShieldSample(ratio, hull, maximum, None, 0, 0, time.monotonic())
            details = {
                "fuel_main": max(0.0, 25.64 - phase * 0.002), "fuel_reservoir": 0.79,
                "pips": [2.0, 2.0, 2.0], "flags": {"docked": False, "landed": False, "gear": False,
                "supercruise": False, "hardpoints": False, "cargo_scoop": False,
                "overheating": 19 <= phase < 29, "danger": ratio < 0.25},
            }
            self._publish(sample, metadata, details, demo=True, generation=generation, shields_up=ratio > 0)
            with self._lock:
                if self._active(generation):
                    self._travel.demo(self._demo_travel, time.monotonic())
            self._announcements(sample, state, generation, demo=True)
            self._wait(0.05)

    def _run_live(self, generation: int) -> None:
        watcher = engine.StatusWatcher(self.config.journal_dir)
        metadata = ShipMetadata()
        watcher.poll_journal()  # Establish EOF first, so ship events during seeding cannot be missed.
        metadata.seed(watcher.journal_dir)
        official = OfficialStatus(watcher.journal_dir / "Status.json", not_before=metadata.session_started)
        state = engine.make_state(self.config)
        freshness = engine.TelemetryFreshness.for_poll_rate(self.config.poll_hz)
        proc = None
        tracker = None
        baseline = True
        last_entity = None
        next_watch = 0.0
        next_search = 0.0
        self._waiting("waiting", "Waiting for Elite Dangerous", generation, metadata)
        try:
            while self._active(generation):
                tick = time.monotonic()
                events = []
                if tick >= next_watch:
                    next_watch = tick + 0.25
                    official.poll(tick)
                    # Keep the vendored reader's original, age-bounded fuel hint
                    # behavior. Only companion display/travel use polling leases.
                    watcher.status, watcher.status_mtime = official.data, official.mtime
                    events = watcher.poll_journal()
                    for event in events:
                        official.apply(event)
                        previous_code = metadata.code
                        metadata.apply(event)
                        self._metadata(metadata, generation)
                        identity_changed = metadata.code != previous_code
                        if identity_changed:
                            self._event(f"Active vessel: {metadata.data['type']}. Updating ship hologram.", generation=generation)
                        if (event.get("event") in RESET_EVENTS or identity_changed) and tracker is not None:
                            tracker.request_relock("journal ship/session change")
                            baseline = True
                            state.reset()
                            freshness.reset()
                            self.speech.discard_combat()
                            with self._lock:
                                if self._active(generation):
                                    self._history.clear()
                                    self._last_history = 0.0
                                    self._last_received = None
                            self._waiting("waiting", "Synchronizing your ship", generation, metadata)
                if proc is not None and not proc.alive():
                    official.disconnect()
                    proc.close()
                    proc = tracker = None
                    baseline = True
                    state.reset()
                    freshness.reset()
                    self.speech.discard_combat()
                    self._waiting("waiting", "Waiting for Elite Dangerous", generation, metadata)
                if proc is None and tick >= next_search:
                    next_search = tick + 2.0
                    pids = engine.find_game_pids()
                    if pids:
                        try:
                            proc = engine.ProcessMemory.open(pids[0])
                            official.require_after(process_started_at(proc))
                            profile = engine.BUILD_PROFILES.get(engine.sha256_file(proc.exe_path))
                            if profile is None:
                                self._waiting("unsupported", "This game build is not supported by the copied reader", generation, metadata)
                            else:
                                tracker = engine.ShieldMemoryReader(proc, profile, log_info=LOG.info, log_debug=LOG.debug)
                                tracker.fuel_check_interval_s = self.config.fuel_check_interval_s
                                self._waiting("waiting", "Synchronizing your ship", generation, metadata)
                                self._event("Game connected. Waiting for a valid ship reading.", generation=generation)
                        except OSError:
                            LOG.exception("Could not open the game read-only")
                            if proc is not None:
                                proc.close()
                            proc = None
                            self._waiting("error", "Cannot read the game. Check Windows permissions.", generation, metadata)
                status = official.snapshot(tick, connected=proc is not None)
                self._travel_update(status, official.version, events,
                                    connected=proc is not None, generation=generation)
                if tracker is not None:
                    try:
                        sample = tracker.poll(watcher.status_fuel_hint())
                    except engine.ProcessExited:
                        proc.close()
                        proc = tracker = None
                        state.reset()
                        freshness.reset()
                        baseline = True
                        self.speech.discard_combat()
                        official.disconnect()
                        self._travel_update(None, official.version, [], connected=False, generation=generation)
                        self._waiting("waiting", "Waiting for Elite Dangerous", generation, metadata)
                        continue
                    if sample is not None:
                        recovered, _ = freshness.mark_valid(time.monotonic())
                        if recovered or freshness.last_gap_long:
                            state.clear_pending()
                        changed_ship = last_entity != sample.entity
                        if baseline or changed_ship:
                            state.baseline(sample.ratio, hull_ratio=sample.hull_ratio)
                            baseline = False
                            if changed_ship:
                                self.speech.discard_combat()
                                with self._lock:
                                    if self._active(generation):
                                        self._history.clear()
                                        self._last_history = 0.0
                                self._event("Ship synchronized. Monitoring shields and hull.", generation=generation)
                            last_entity = sample.entity
                        live = tracker.live_status
                        shields_up = live.shields_up if live is not None and time.monotonic() - live.received_at <= engine.ShieldMemoryReader.STATUS_STALE_S else None
                        details = status_details(official.snapshot(time.monotonic(), connected=proc is not None),
                                                 0, observed=True)
                        self._publish(sample, metadata, details, demo=False, generation=generation, shields_up=shields_up)
                        self._announcements(sample, state, generation, demo=False)
                    else:
                        state.clear_pending()
                        just_stale, _ = freshness.check_missing(time.monotonic())
                        if just_stale:
                            self.speech.discard_combat()
                            self._waiting("stale", "Waiting for fresh ship telemetry", generation, metadata)
                self._wait(max(0.0, 1 / self.config.poll_hz - (time.monotonic() - tick)))
        finally:
            if proc is not None:
                proc.close()
