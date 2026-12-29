"""Bounded flight-state cues from official Status.json and new journal events.

StartJump marks the countdown, not proof that hyperspace has begun. Only the
fsdJump status flag confirms the tunnel. No historic journal is replayed here.
"""
from __future__ import annotations

import math

MODES = frozenset({"normal", "charging", "supercruise", "hyperspace"})
STATUS_MAX_AGE = 5.0
JUMP_MAX_AGE = 90.0
CHARGE_MAX_AGE = 30.0
POLL_LEASE_S = 1.5


def status_travel(status: dict | None, age: float, *, observed: bool = False) -> str | None:
    if (not isinstance(status, dict)
            or (not observed and (not math.isfinite(age) or not 0 <= age <= STATUS_MAX_AGE))):
        return None
    flags, flags2 = status.get("Flags"), status.get("Flags2", 0)
    if any(type(value) is not int or value < 0 for value in (flags, flags2)):
        return None
    # Do not animate the stored main ship for a fighter, SRV, taxi or on-foot trip.
    if flags & (1 | 2 | (1 << 25) | (1 << 26)) or flags2 & (1 | 2 | 4):
        return "normal"
    if flags & (1 << 30):
        return "hyperspace"
    if flags & (1 << 17) or flags2 & (1 << 19):
        return "charging"
    return "supercruise" if flags & 16 else "normal"


class TravelState:
    def __init__(self):
        self.mode = "unknown"
        self.source = "unavailable"
        self.until = 0.0
        self._status_version = None
        self._status_mode = None
        self._transient_until = 0.0
        self._blocked_version = None
        self._jump_started = None
        self._jump_confirmed = False
        self._suspended = False

    def reset(self):
        self.mode, self.source, self.until = "unknown", "unavailable", 0.0
        self._jump_started = None
        self._jump_confirmed = False
        self._blocked_version = self._status_version

    def _set(self, mode: str, source: str, until: float):
        self.mode, self.source, self.until = mode, source, until

    def demo(self, mode: str, now: float):
        self._set(mode, "demo", now + 1.5)

    def apply(self, event: dict, now: float):
        kind = event.get("event")
        if kind in {"Shutdown", "Fileheader", "LoadGame", "Loadout", "ShipyardSwap", "Died", "Resurrect"}:
            self.reset()
            if kind in {"Shutdown", "Fileheader"}:
                self._suspended = True
            elif kind == "LoadGame":
                self._suspended = False
            return
        if self._suspended or event.get("Taxi") or event.get("Multicrew"):
            return
        mode = None
        if kind == "StartJump" and event.get("JumpType") in {"Hyperspace", "Supercruise"}:
            self._jump_started = now if event["JumpType"] == "Hyperspace" else None
            self._jump_confirmed = False
            mode = "charging"
        elif kind in {"FSDJump", "SupercruiseEntry"}:
            mode = "supercruise"
        elif kind in {"SupercruiseExit", "Docked", "Touchdown", "CarrierJump"}:
            mode = "normal"
        if mode is not None:
            if mode != "charging":
                self._jump_started = None
                self._jump_confirmed = False
            # Ignore the already-observed status revision until a new one arrives.
            # This prevents pre-arrival fsdJump flags resurrecting the tunnel.
            self._blocked_version = self._status_version
            self._set(mode, "journal", now + STATUS_MAX_AGE)

    def update(self, status: dict | None, age: float, version, *, connected: bool, now: float,
               observed: bool = False):
        if not connected:
            self.reset()
            return
        if self._suspended:
            return
        mode = status_travel(status, age, observed=observed)
        if observed and mode is None:
            self._set("unknown", "unavailable", 0.0)
            return
        if mode is not None and version != self._blocked_version:
            if version != self._status_version or mode != self._status_mode:
                self._transient_until = now + (JUMP_MAX_AGE if mode == "hyperspace" else CHARGE_MAX_AGE)
            self._status_version = version
            self._status_mode = mode
            until = now + (POLL_LEASE_S if observed else max(0.0, STATUS_MAX_AGE - age))
            if observed and mode in {"hyperspace", "charging"}:
                until = min(until, self._transient_until)
            self._set(mode, "status", until)
            if mode == "hyperspace":
                self._jump_confirmed = self._jump_started is not None
            elif mode != "charging":
                self._jump_started = None
                self._jump_confirmed = False
        elif observed and self.source == "journal" and self.mode in {"normal", "supercruise"}:
            # Entry/exit events outrank the unchanged pre-transition snapshot.
            self._set(self.mode, "journal", now + POLL_LEASE_S)
        elif (not observed and self._jump_confirmed and self._jump_started is not None
              and now < self._jump_started + JUMP_MAX_AGE):
            # Status can pause during a loading tunnel. Keep an already-confirmed
            # jump only while the game process is alive and the loop is polling.
            self._set("hyperspace", "journal", min(now + 1.5, self._jump_started + JUMP_MAX_AGE))

    def snapshot(self, now: float) -> dict:
        if now >= self.until:
            return {"mode": "unknown", "source": "unavailable"}
        return {"mode": self.mode, "source": self.source}
