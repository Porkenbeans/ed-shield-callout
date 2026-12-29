"""Validate a change-driven official snapshot independently of its write age."""
from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path

from .journal import event_timestamp

POLL_LEASE_S = 1.5


def process_started_at(process) -> float | None:
    """Query creation time through the existing read-only handle; never open one."""
    handle = getattr(process, "handle", None)
    if os.name != "nt" or handle is None:
        return None
    values = [wintypes.FILETIME() for _ in range(4)]
    query = ctypes.windll.kernel32.GetProcessTimes
    query.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    query.restype = wintypes.BOOL
    if not query(handle, *(ctypes.byref(value) for value in values)):
        return None
    ticks = (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime
    return ticks / 10_000_000 - 11_644_473_600


class OfficialStatus:
    """Cache successful parses, but renew liveness only on successful file polls.

    Status.json can remain unchanged between writes. Its modification timestamp
    is a revision, not a heartbeat. A short polling lease still bounds failures,
    and session/process guards prevent loading a previous session's file.
    """

    def __init__(self, path: Path, *, not_before: float | None = None):
        self.path = path
        self.data = None
        self.mtime = 0.0
        self.version = None
        self._checked_at = None
        self._blocked_version = None
        self._not_before = not_before
        self._suspended = False

    def require_after(self, timestamp: float | None):
        if timestamp is not None:
            self._not_before = max(timestamp, self._not_before or timestamp)

    def poll(self, now: float):
        try:
            stat = self.path.stat()
            version = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if version != self.version:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if (not isinstance(data, dict)
                        or any(type(data.get(key, default)) is not int or data.get(key, default) < 0
                               for key, default in (("Flags", None), ("Flags2", 0)))):
                    return
                self.data, self.version, self.mtime = data, version, stat.st_mtime
            self._checked_at = now
        except (OSError, ValueError, UnicodeDecodeError):
            # Brief in-place writes/locks retain the last good parse only until
            # its polling lease expires; an error never renews that lease.
            return

    def apply(self, event: dict):
        kind = event.get("event")
        if kind in {"Shutdown", "Fileheader", "LoadGame", "Loadout", "ShipyardSwap", "Died", "Resurrect"}:
            self._blocked_version = self.version
            if kind in {"Shutdown", "Fileheader"}:
                self._suspended = True
            elif kind == "LoadGame":
                self._suspended = False
                self.require_after(event_timestamp(event))

    def disconnect(self):
        self._checked_at = None
        self._blocked_version = self.version

    def snapshot(self, now: float, *, connected: bool) -> dict | None:
        if (not connected or self._suspended or self._checked_at is None
                or not 0 <= now - self._checked_at < POLL_LEASE_S
                or self.version == self._blocked_version
                or (self._not_before is not None and self.mtime < self._not_before)):
            return None
        return self.data
